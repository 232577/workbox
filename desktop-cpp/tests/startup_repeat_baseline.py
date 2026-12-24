"""R0.4 baseline-only: 20 fresh-process samples per scale/mode, same held bytes.
Uses the exact existing native P0 fixture, never the installed program.
"""
from __future__ import annotations
import argparse
from contextlib import closing
import hashlib
import types
import ctypes
import shutil
import json
from pathlib import Path
import sqlite3
import statistics
import time

DRIVER_SHA = "9c156adf054177966326df0b0c04bec1ea40fcfee5728ee510f2329f1a8f0f36"
TRIALS = 20
SCALES = (5000, 20000)
MODES = ("list", "board")


def require(ok, why):
    if not ok:
        raise ValueError(why)


def write(path, obj):
    with path.open("x", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=True, allow_nan=False, sort_keys=True)
        f.write("\n")


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def locked_driver():
    path = Path(__file__).with_name("startup_perf_fixture_driver.py")
    blob = path.read_bytes().replace(b"\r\n",b"\n")
    require(hashlib.sha256(blob).hexdigest()==DRIVER_SHA,"existing P0 driver differs from reviewed bytes")
    mod=types.ModuleType("locked_p0_driver")
    mod.__file__=str(path)
    exec(compile(blob,str(path),"exec"),mod.__dict__)
    return mod


def stats(values, complete, divisor):
    # Exact observations, including failures in separate accounting. Never
    # compute the headline distribution over a partial or selectively retried cell.
    v = sorted(values)
    require(len(v) <= TRIALS, "unexpected observations")
    out = dict(n=len(v), p50=None, p95=None, maximum=None)
    if complete:
        require(len(v) == TRIALS, "complete cell missing samples")
        out.update(p50=statistics.median(v)/divisor,
                   p95=v[(95*len(v)+99)//100-1]/divisor, maximum=v[-1]/divisor)
    return out


def summary(records, stopped):
    output = {}
    keys = ("frame_parent_ns", "interaction_parent_ns", "input_latency_child_ns")
    for n in SCALES:
        for mode in MODES:
            cell = [r for r in records if r["rows"] == n and r["mode"] == mode]
            good = [r["sample"] for r in cell if r["ok"]]
            complete = len(good) == TRIALS and len(cell) == TRIALS
            require(len({r["trial"] for r in cell}) == len(cell), "duplicate trial")
            measures = {k.removesuffix("_ns")+"_ms":stats([s[k] for s in good],complete,1e6) for k in keys}
            for k in ("working_set_bytes","peak_working_set_bytes","private_commit_bytes"):
                measures[k] = stats([s["native"]["memory"][k] for s in good],complete,1)
            output[f"{n}-{mode}"] = dict(complete=complete, good=len(good),
                failed=len(cell)-len(good), unattempted=TRIALS-len(cell), metrics=measures)
    return dict(cells=output, complete=all(x["complete"] for x in output.values()) and stopped is None,
                stopped=stopped, attempts=len(records),
                scope="anonymous Qt 6.8.3 Windows offscreen component, not ordinary or installed startup",
                timing="parent process launch to completed visible-row marker/input; independent per-mode profiles",
                memory_scope="current whole native process only; private commit and WS after verified input; OS peak WS, NOT peak private bytes",
                cache_state="same-run P0 smoke prewarmed; fresh child each sample; hash preflight reads exact bytes; OS cache unknown",
                not_measured=["ordinary startup","real login/WebEngine","cold disk","process-tree peak private bytes","end-to-end file I/O","product speedup"])


def check_resources(root):
    class Memory(ctypes.Structure):
        _fields_=[("length",ctypes.c_uint32),("load",ctypes.c_uint32)]+[(k,ctypes.c_uint64) for k in
                  ("total","available","page_total","page_available","virtual_total","virtual_available","reserved")]
    status=Memory();status.length=ctypes.sizeof(status)
    query=ctypes.WinDLL("kernel32",use_last_error=True).GlobalMemoryStatusEx
    query.argtypes=[ctypes.POINTER(Memory)];query.restype=ctypes.c_int
    require(query(ctypes.byref(status)) and status.available>=2*1024**3 and shutil.disk_usage(root).free>=1024**3,
            "existing scale resource threshold not met")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for key in ("exe","out","repo","runtime-lock"):
        p.add_argument("--"+key,required=True,type=Path)
    p.add_argument("--exe-sha256",required=True)
    p.add_argument("--runtime-lock-sha256",required=True)
    a = p.parse_args()
    d = locked_driver()
    require(a.exe.name.lower()=="workbox_startup_perf_fixture.exe",
            "not the existing native P0 target")
    exe = d.plain_path(a.exe,False)
    root = d.plain_path(a.out,True)
    require(not any(root.iterdir()), "stale repeat output")
    require(d.hex_digest(a.exe_sha256) and sha(exe)==a.exe_sha256,"wrong smoke executable")
    lock=d.read_runtime_lock(a.runtime_lock,a.runtime_lock_sha256)
    schemas=d.read_schema(a.repo)
    # 205s soft deadline within existing 4 minute step; never start the
    # driver's bounded 45s child without a 50s finish/save reserve.
    deadline=time.monotonic()+205
    records=[]; fixtures={}; stopped=None; selected={}
    event_receipt=dict(source_driver_sha256=DRIVER_SHA, executable_sha256=a.exe_sha256,
                       runtime_lock_sha256=a.runtime_lock_sha256,runtime_modules=lock,
                       schema_source_blobs={path:sha for path,_,sha in d.SCHEMA_FILES}, trials_per_cell=TRIALS)
    write(root/"runtime.json",event_receipt)
    try:
        for rows in SCALES:
            check_resources(root)
            cell=root/str(rows)
            cell.mkdir()
            # Native fixture requires exact names, empty settings, no sidecars.
            native=cell/"input";native.mkdir();d.plain_path(native,True)
            db=native/"fixture.sqlite"
            with closing(sqlite3.connect(db)) as conn:
                logical=d.seed(conn,schemas,rows)
            require(0<db.stat().st_size<=d.MAX_DB,"fixture size")
            digest=sha(db)
            marker=native/"fixture.json"
            write(marker,dict(schema=1,fixture_kind="anonymous-startup-perf-v1",rows=rows,
                              db_sha256=digest,logical_sha256=logical))
            marker_sha=sha(marker)
            settings=native/"settings";settings.mkdir()
            fixtures[str(rows)]=dict(rows=rows,db_sha256=digest,logical_sha256=logical,
                                     fixture_marker_sha256=marker_sha,bytes=db.stat().st_size)
            write(cell/"fixture-seal.json",fixtures[str(rows)])
            sel={};selected[str(rows)]=sel
            def integrity():
                require(sha(exe)==a.exe_sha256 and sha(a.runtime_lock)==a.runtime_lock_sha256,
                        "same-run executable/runtime lock changed")
                require(sha(db)==digest and sha(marker)==marker_sha and not any(settings.iterdir()) and
                        not any(Path(str(db)+x).exists() for x in ("-wal","-shm","-journal")),"fixture/settings changed")
            for i in range(1,TRIALS+1):
                for mode in (MODES if i%2 else tuple(reversed(MODES))):
                    require(time.monotonic()+50<deadline,"same-job time reserve exhausted; no retry")
                    check_resources(root)
                    record=dict(rows=rows,mode=mode,trial=i,ok=False)
                    try:
                        integrity()
                        result=d.run_child(exe,native,rows=rows,mode=mode,db_hash=digest,runtime_lock=lock)
                        record["sample"]=result
                        integrity()
                        d.remember_selection(sel,mode,result["native"]["selected_id"],rows)
                        budget=512*1024**2 if rows==5000 else 1024**3
                        require(max(result["native"]["memory"][k] for k in
                                ("peak_working_set_bytes","private_commit_bytes"))<=budget,
                                "existing per-scale memory threshold exceeded")
                        record.update(ok=True,sample=result)
                    except Exception as exc:
                        record["error"]=str(exc)[:16000]
                    write(cell/f"{i:02}-{mode}.json",record)
                    records.append(record)
                    if not record["ok"]:raise ValueError("first failed native trial; no retry")
            integrity()
    except Exception as exc:
        stopped=str(exc)[:16000]
    report=summary(records,stopped)
    report.update(fixtures=fixtures,selected_project_by_scale_and_mode=selected,
                  source_driver_sha256=DRIVER_SHA)
    write(root/"summary.json",report)
    print(json.dumps(report,ensure_ascii=True,allow_nan=False),flush=True)
    return 0 if report["complete"] else 1

if __name__=="__main__":
    raise SystemExit(main())
