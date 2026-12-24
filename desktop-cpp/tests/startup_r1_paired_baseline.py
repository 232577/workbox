"""Windows-only same-runner A/B of frozen original and R1 native P0 components."""
from __future__ import annotations
import argparse
from contextlib import closing
import ctypes
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import shutil
import sqlite3
import statistics
import subprocess
import time
import types

ORIGINAL="1a5c0e7fe7a3194d14b264763cb608839432f78c"
DRIVER_SHA="9c156adf054177966326df0b0c04bec1ea40fcfee5728ee510f2329f1a8f0f36"
SCALES=(5000,20000)
MODES=("list","board")
VERSIONS=("original","candidate")
TRIALS=20


def require(ok,why):
    if not ok:raise ValueError(why)


def sha(path):
    with path.open("rb") as f:return hashlib.file_digest(f,"sha256").hexdigest()


def write(path,obj):
    with path.open("x",encoding="utf-8") as f:
        json.dump(obj,f,sort_keys=True,ensure_ascii=True,allow_nan=False)
        f.write("\n")


def driver():
    file=Path(__file__).with_name("startup_perf_fixture_driver.py")
    blob=file.read_bytes().replace(b"\r\n",b"\n")
    require(hashlib.sha256(blob).hexdigest()==DRIVER_SHA,"unreviewed P0 native driver")
    mod=types.ModuleType("locked_p0_driver");mod.__file__=str(file)
    exec(compile(blob,str(file),"exec"),mod.__dict__)
    return mod


def verify_original(d,repo,original_dir):
    """Verify every extracted original desktop-cpp file to the exact Git tree."""
    root=d.plain_path(original_dir,True)
    tree=subprocess.check_output(["git","-C",str(repo),"rev-parse",ORIGINAL+":desktop-cpp"],timeout=15).decode("ascii").strip()
    require(tree=="cea5e79591e8c5d9180c5f577116ceb89a38616a","original archive Git tree mismatch")
    values=subprocess.check_output(["git","-C",str(repo),"ls-tree","-rz",ORIGINAL,"--","desktop-cpp"],timeout=15)
    expect={}
    for item in values.split(b"\x00"):
        if not item:continue
        fields,path=item.split(b"\t",1);mode,kind,oid=fields.split()
        path=path.decode("utf-8")
        require(mode in (b"100644",b"100755") and kind==b"blob" and path.startswith("desktop-cpp/") and
                not PurePosixPath(path).is_absolute() and ".." not in PurePosixPath(path).parts,
                "unexpected original archive entry")
        expect[path]=oid.decode("ascii")
    found={}
    for p in root.rglob("*"):
        if p.is_dir():
            d.plain_path(p,True)
        else:
            d.plain_path(p,False);blob=p.read_bytes()
            found[p.relative_to(root).as_posix()]=hashlib.sha1(b"blob "+str(len(blob)).encode()+b"\x00"+blob).hexdigest()
    require(len(expect)==123,"unexpected exact original file count")
    # Preserve strict raw Git blob equality. Never normalize extracted bytes.
    if found!=expect:
        missing=sorted(expect.keys()-found.keys())
        extra=sorted(found.keys()-expect.keys())
        different=sorted(k for k in expect.keys()&found.keys() if expect[k]!=found[k])
        raise ValueError(f"original extracted source differs: missing={len(missing)} {missing[:4]}, "
                         f"extra={len(extra)} {extra[:4]}, raw blob mismatch={len(different)} {different[:4]}")
    return len(found)


def listing_sql(path):
    matches=re.findall(r'constexpr const char\* listingSql = R"sql\((.*?)\)sql";',path.read_text(encoding="utf-8"),re.S)
    require(len(matches)==1,"cannot find unique production listing SQL")
    return matches[0]


def seed(d,db,schemas,rows,old_sql,new_sql):
    with closing(sqlite3.connect(db)) as conn:
        logical=d.seed(conn,schemas,rows)
        source,target=conn.execute("SELECT source_id,target_id FROM project_merges").fetchone()
        require((source,target)==(rows+3,1) and conn.execute("SELECT count(*) FROM project_merges").fetchone()==(1,),
                "original sparse merge not preserved")
        source_batch,source_msg=conn.execute("SELECT batch_id,message_id FROM projects WHERE id=?",(source,)).fetchone()
        target_batch=conn.execute("SELECT batch_id FROM projects WHERE id=?",(target,)).fetchone()[0]
        require(source_batch!=target_batch,"not a cross-batch merge")
        cases=[]
        for term,archived in (("",0),("",1),(f"P0-{rows:06d}",0),("匿名",0),("absent",0)):
            a=conn.execute(old_sql,(term,archived)).fetchall()
            b=conn.execute(new_sql,(term,archived)).fetchall()
            require(a==b,"original and candidate SQL full row mismatch")
            if term=="" and archived==0:
                require(len(a)==rows and {r[0] for r in a}==set(range(1,rows+1)),
                        "visible original fixture IDs differ")
            canonical=json.dumps(a,ensure_ascii=True,separators=(",",":"),allow_nan=False).encode()
            cases.append(dict(search=term,archived=archived,rows=len(a),full_rows_sha256=hashlib.sha256(canonical).hexdigest()))
        require(conn.execute("PRAGMA integrity_check").fetchall()==[("ok",)] and
                conn.execute("PRAGMA foreign_key_check").fetchall()==[],"fixture integrity")
        h=hashlib.sha256()
        for line in conn.iterdump():h.update(line.encode("utf-8"));h.update(b"\n")
    require(h.hexdigest()==logical,"original seed logical bytes changed")
    return logical,dict(merge_source=source,merge_target=target,
                         source_batch=source_batch,target_batch=target_batch,sql_full_row_cases=cases)


def prepare_fixture(d,parent,schemas,rows,old_sql,new_sql):
    # FULL original C++ admission: the actual root basename starts with
    # workbox-startup-perf-, canonical plain fixed NTFS, exact five marker
    # keys, bounded bytes, empty settings, no SQLite sidecars.
    native=parent/f"workbox-startup-perf-{rows}"
    native.mkdir()
    native=d.plain_path(native,True)
    require(native.name.startswith("workbox-startup-perf-"),"native admission prefix")
    db=native/"fixture.sqlite"
    logical,proof=seed(d,db,schemas,rows,old_sql,new_sql)
    require(d.plain_path(db,False)==db and 0<db.stat().st_size<=d.MAX_DB,"invalid sealed fixture file")
    digest=sha(db);marker=native/"fixture.json"
    settings=native/"settings";settings.mkdir()
    write(marker,dict(schema=1,fixture_kind="anonymous-startup-perf-v1",rows=rows,
                      db_sha256=digest,logical_sha256=logical))
    require(d.plain_path(marker,False)==marker and marker.stat().st_size<=2048 and
            d.plain_path(settings,True)==settings,"native marker/settings admission")
    marker_sha=sha(marker)
    def integrity():
        require(sha(db)==digest and sha(marker)==marker_sha and not any(settings.iterdir()) and
                not any(Path(str(db)+suffix).exists() or Path(str(db)+suffix).is_symlink()
                        for suffix in ("-journal","-wal","-shm")),"fixture/marker/settings changed")
    integrity()
    return native,integrity,dict(rows=rows,db_sha256=digest,logical_sha256=logical,
             marker_sha256=marker_sha,bytes=db.stat().st_size,merge_counterexample=proof)


def check_resources(root):
    class Memory(ctypes.Structure):
        _fields_=[("length",ctypes.c_uint32),("load",ctypes.c_uint32)]+[(k,ctypes.c_uint64) for k in
                  ("total","available","page_total","page_available","virtual_total","virtual_available","reserved")]
    s=Memory();s.length=ctypes.sizeof(s)
    f=ctypes.WinDLL("kernel32",use_last_error=True).GlobalMemoryStatusEx
    f.argtypes=[ctypes.POINTER(Memory)];f.restype=ctypes.c_int
    require(f(ctypes.byref(s)) and s.available>=2*1024**3 and shutil.disk_usage(root).free>=1024**3,
            "existing P0 memory/disk threshold not met")


def metrics(records,complete):
    result={}
    for name in ("frame_parent_ms","interaction_parent_ms","input_latency_ms","query_ms",
                 "child_frame_ms","working_set_bytes","peak_working_set_bytes","private_commit_bytes"):
        v=sorted(r["metrics"][name] for r in records)
        result[name]=dict(n=len(v),p50=None,p95=None,max=None)
        if complete:
            require(len(v)==TRIALS,"missing samples")
            result[name].update(p50=statistics.median(v),p95=v[18],max=v[-1])
    return result


def summary(records,stopped):
    out={}
    for rows in SCALES:
        for mode in MODES:
            groups={}
            maps={}
            for version in VERSIONS:
                trials=[r for r in records if (r["rows"],r["mode"],r["version"])==(rows,mode,version)]
                good=[r for r in trials if r["ok"]]
                require(len({r["trial"] for r in trials})==len(trials),"duplicate trial")
                maps[version]={r["trial"]:r for r in good}
                groups[version]=dict(good=len(good),failed=len(trials)-len(good),unattempted=TRIALS-len(trials))
            complete=all(g["good"]==TRIALS and g["failed"]==0 for g in groups.values())
            pairs=set(maps["original"])&set(maps["candidate"])
            for version in VERSIONS:
                # No headline stats from incomplete paired cells.
                groups[version]["metrics"]=metrics(list(maps[version].values()),complete)
            changes={}
            if complete:
                require(len(pairs)==TRIALS,"incomplete pairing")
                for k,old in groups["original"]["metrics"].items():
                    new=groups["candidate"]["metrics"][k]
                    changes[k]={measure:(100*(new[measure]/old[measure]-1) if old[measure] else None)
                                for measure in ("p50","p95")}
            out[f"{rows}-{mode}"]=dict(complete=complete,completed_pairs=len(pairs),groups=groups,
                                       candidate_minus_original_pct=changes)
    return dict(cells=out,attempts=len(records),complete=stopped is None and all(v["complete"] for v in out.values()),
                stopped=stopped,scope="same-runner Windows Qt native offscreen component, not installed or ordinary launch",
                cache="same paths/bytes, fresh process, P0 smoke/first-pair priming and preflight; OS cache unknown",
                memory="root native process only; OS peak working set; private commit measured only after verified input",
                comparisons="same scale and mode only; negative change in latency/bytes means lower; no product-wide speed claim")


def execute(a):
    d=driver()
    root=d.plain_path(a.out,True);require(not any(root.iterdir()),"stale output")
    require(a.original_exe.name.lower()==a.candidate_exe.name.lower()=="workbox_startup_perf_fixture.exe",
            "not the reviewed native P0 targets")
    exes={k:d.plain_path(getattr(a,k+"_exe"),False) for k in VERSIONS}
    digests={k:getattr(a,k+"_sha256") for k in VERSIONS}
    require(exes["original"]!=exes["candidate"] and len(set(digests.values()))==2,"original/candidate executable identity ambiguous")
    for k,p in exes.items():require(d.hex_digest(digests[k]) and sha(p)==digests[k],"executable SHA mismatch")
    lock=d.read_runtime_lock(a.runtime_lock,a.runtime_lock_sha256)
    schemas=d.read_schema(a.schema_repo)
    old_sql=listing_sql(a.original_source/"desktop-cpp/src/project_store.cpp")
    new_sql=listing_sql(a.repo/"desktop-cpp/src/project_store.cpp")
    require(old_sql!=new_sql,"no candidate SQL difference")
    write(root/"runtime.json",dict(executable_sha256=digests,runtime_lock_sha256=a.runtime_lock_sha256,
          runtime_modules=lock,schema_sources={path:sha for path,_,sha in d.SCHEMA_FILES},driver_sha256=DRIVER_SHA))
    # 265 sec total sample budget within a six-minute build+test step;
    # reserve >=50 sec before launching the original 45-sec bounded child.
    deadline=time.monotonic()+265
    records=[];seals={};selection={};stopped=None
    try:
        for rows in SCALES:
            check_resources(root)
            cell=root/str(rows);cell.mkdir()
            native,integrity,seal=prepare_fixture(d,cell,schemas,rows,old_sql,new_sql)
            seals[str(rows)]=seal;write(cell/"fixture-seal.json",seal)
            selection[str(rows)]={};expected=selection[str(rows)]
            for trial in range(1,TRIALS+1):
                for mode in (MODES if trial%2 else tuple(reversed(MODES))):
                    for version in (VERSIONS if trial%2 else tuple(reversed(VERSIONS))):
                        require(time.monotonic()+50<deadline,"sample time reserve exhausted; incomplete baseline")
                        check_resources(root)
                        record=dict(rows=rows,mode=mode,trial=trial,version=version,ok=False)
                        try:
                            integrity()
                            require(sha(exes[version])==digests[version] and sha(a.runtime_lock)==a.runtime_lock_sha256,"binary/lock changed")
                            raw=d.run_child(exes[version],native,rows=rows,mode=mode,
                                            db_hash=seal["db_sha256"],runtime_lock=lock)
                            record["sample"]=raw
                            integrity()
                            require(sha(exes[version])==digests[version],"binary changed during native child")
                            n=raw["native"]
                            # Every same-mode sample, both original and candidate,
                            # must match the same actual painted/selected target.
                            identity=dict(selected_id=n["selected_id"],painted_ids=n["completed_paint_ids"],
                                          projection=n["projection"],qt=n["qt_version"],sqlite=n["sqlite_version"])
                            require(expected.setdefault(mode,identity)==identity,"paired UI/SQLite identity differs")
                            budget=512*1024**2 if rows==5000 else 1024**3
                            require(max(n["memory"]["peak_working_set_bytes"],n["memory"]["private_commit_bytes"])<=budget,"scale memory threshold")
                            event=n["events_ns"]
                            record["metrics"]=dict(frame_parent_ms=raw["frame_parent_ns"]/1e6,
                                 interaction_parent_ms=raw["interaction_parent_ns"]/1e6,
                                 input_latency_ms=raw["input_latency_child_ns"]/1e6,
                                 query_ms=(event["query_done"]-event["query_begin"])/1e6,
                                 child_frame_ms=event["frame_ready"]/1e6,**n["memory"])
                            record["ok"]=True
                        except Exception as exc:record["error"]=str(exc)[:16000]
                        write(cell/f"{trial:02}-{mode}-{version}.json",record)
                        records.append(record)
                        if not record["ok"]:raise ValueError("first native/identity failure; no retry")
            integrity()
    except Exception as exc:stopped=str(exc)[:16000]
    report=summary(records,stopped)
    report.update(fixtures=seals,selected_identity=selection,sha256=digests)
    write(root/"summary.json",report)
    print(json.dumps(report,ensure_ascii=True,allow_nan=False),flush=True)
    return int(not report["complete"])


def main():
    p=argparse.ArgumentParser(description=__doc__)
    sub=p.add_subparsers(dest="command",required=True)
    v=sub.add_parser("verify-original")
    r=sub.add_parser("run")
    for parser in (v,r):
        for key in ("repo","original-source"):parser.add_argument("--"+key,required=True,type=Path)
    for key in ("out","original-exe","candidate-exe","schema-repo","runtime-lock"):
        r.add_argument("--"+key,required=True,type=Path)
    for key in ("original-sha256","candidate-sha256","runtime-lock-sha256"):
        r.add_argument("--"+key,required=True)
    a=p.parse_args()
    if a.command=="verify-original":
        print("Verified exact original extracted desktop-cpp files:",verify_original(driver(),a.repo,a.original_source))
        return 0
    return execute(a)


if __name__=="__main__":raise SystemExit(main())
