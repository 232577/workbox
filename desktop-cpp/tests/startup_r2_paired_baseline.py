"""One-use R2 paired native P0 evidence; same runner/fixture, not installed startup."""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import statistics
import subprocess
import time
import types

ORIGINAL="4d6db2d30f3a6121118f7769d84c743c36abe080"
ORIGINAL_DESKTOP_TREE="0b5aab9783cfbda2e7874989840eb27d31a89282"
ORIGINAL_FILE_COUNT=128
CANDIDATE_SOURCE_TREE="899ba61b9fce505d44dd6e73bcc6dfb67c217748"
CANDIDATE_CMAKE_BLOB="aba6f48aff4c96ad7384ef3a4f25e18fb73d3f90"
R1_SHA="2c3add7c6476470a0a1d5717cbc313c691a69ddb9d0e3c2a953f44ae291d50c4"
SQL_SHA="deb6f4614208b2c66b7f5dd87e0ffbd16752074a6c255ada49f356ac89b5b301"
SCALES=(5000,20000)
MODES=("list","board")
VERSIONS=("original","candidate")
TRIALS=20
PRIOR_SEALS={
    5000:dict(db_sha256="f661f9ffca770ee3be5495172c1435d79b4f8d6d66f43220c3f69671e298725f",
              logical_sha256="be235ab1d65b2fc14b24506a64e6249901330c0598187280ccde725254675068",
              marker_sha256="edbaa5cf27eee25ae86c82f89a62fc21ed594a15cbf2077158997df853324726",bytes=1523712),
    20000:dict(db_sha256="d70a67c0e4a7d3f7c17775785ba3426e9deae0ac37464297bcd985ae4c90cb70",
               logical_sha256="ce78279d474bf61336fe8650edea4c979a9e3ff667b39b120b6257c51baeabc3",
               marker_sha256="482068c62b1a9be332c8caa4183aba8a7703432c95f11e22443d716b2b98e0d0",bytes=5316608),
}

def require(ok,why):
    if not ok: raise ValueError(why)

def locked_r1():
    """Reuse only the exact, actually Windows-validated R1.1 orchestration."""
    file=Path(__file__).with_name("startup_r1_paired_baseline.py")
    blob=file.read_bytes().replace(b"\r\n",b"\n")
    require(hashlib.sha256(blob).hexdigest()==R1_SHA,"R1.1 runner not exact reviewed bytes")
    mod=types.ModuleType("locked_r1_paired")
    mod.__file__=str(file)
    exec(compile(blob,str(file),"exec"),mod.__dict__)
    require(mod.SCALES==SCALES and mod.MODES==MODES and mod.VERSIONS==VERSIONS and mod.TRIALS==TRIALS,
            "R1.1 run matrix changed")
    return mod

def git(repo,*args):
    return subprocess.check_output(["git","-C",str(repo),*args],timeout=20)

def verify_raw_tree(repo,original_dir,root_ref,plain_path):
    """Full raw archive blob equality. root_ref is a commit/tree containing desktop-cpp."""
    root=plain_path(original_dir,True)
    require(git(repo,"rev-parse",root_ref+":desktop-cpp").decode("ascii").strip()==ORIGINAL_DESKTOP_TREE,
            "original desktop-cpp tree differs")
    values=git(repo,"ls-tree","-rz",root_ref,"--","desktop-cpp")
    expect={}
    for item in values.split(b"\x00"):
        if not item: continue
        fields,rawpath=item.split(b"\t",1)
        mode,kind,oid=fields.split()
        path=rawpath.decode("utf-8")
        pure=PurePosixPath(path)
        require(mode in (b"100644",b"100755") and kind==b"blob" and path.startswith("desktop-cpp/") and
                not pure.is_absolute() and ".." not in pure.parts and path not in expect,"unexpected archive entry")
        expect[path]=oid.decode("ascii")
    require(len(expect)==ORIGINAL_FILE_COUNT,"original archive inventory differs")
    found={}
    for p in root.rglob("*"):
        if p.is_dir(): plain_path(p,True)
        else:
            plain_path(p,False)
            blob=p.read_bytes()
            found[p.relative_to(root).as_posix()]=hashlib.sha1(b"blob "+str(len(blob)).encode()+b"\x00"+blob).hexdigest()
    require(found==expect,"original extracted raw blobs differ: "+
            str(sorted(set(found)^set(expect))[:4])+" "+
            str(sorted(k for k in expect.keys()&found.keys() if expect[k]!=found[k])[:4]))
    return len(found)

def verify_original(d,repo,original_dir):
    # Hosted gate must have the actual frozen commit; no alternate tree or ref.
    require(git(repo,"rev-parse",ORIGINAL).decode("ascii").strip()==ORIGINAL,"original commit is missing")
    return verify_raw_tree(repo,original_dir,ORIGINAL,d.plain_path)

def check_candidate(repo):
    for path,expected in (("desktop-cpp/src",CANDIDATE_SOURCE_TREE),
                          ("desktop-cpp/CMakeLists.txt",CANDIDATE_CMAKE_BLOB)):
        require(git(repo,"rev-parse","HEAD:"+path).decode("ascii").strip()==expected,
                "unexpected candidate source: "+path)
    subprocess.run(["git","-C",str(repo),"diff","--quiet","HEAD","--","desktop-cpp"],
                   check=True,timeout=20)

def prior_identity(rows,seal):
    prior=PRIOR_SEALS[rows]
    require(seal["logical_sha256"]==prior["logical_sha256"],"fixture logical rows differ from validated R1.1")
    # Cross-run file header/marker bytes may differ; only this-run held bytes
    # are compared. Expose the difference, never claim cross-run equivalence.
    return dict(r1_prior=prior,logical_matches=True,
                db_bytes_match=seal["db_sha256"]==prior["db_sha256"],
                marker_bytes_match=seal["marker_sha256"]==prior["marker_sha256"],
                file_size_matches=seal["bytes"]==prior["bytes"])

def phases(mode,event):
    require(mode in MODES,"unexpected view")
    result=dict(render_ms=(event["render_done"]-event["render_begin"])/1e6,
                post_query_to_frame_ms=(event["frame_ready"]-event["query_done"])/1e6,
                show_to_frame_ms=(event["frame_ready"]-event["show_requested"])/1e6)
    if mode=="board":
        require(type(event["board_begin"]) is int and type(event["board_done"]) is int,"missing board events")
        result["board_build_ms"]=(event["board_done"]-event["board_begin"])/1e6
    else:
        require(event["board_begin"] is None and event["board_done"] is None,"list must not construct board")
    require(all(v>=0 for v in result.values()),"negative stage duration")
    return result

def summarize(r1,records,stopped):
    result=r1.summary(records,stopped)
    # Preserve the R1.1 distributions (p50/p95/max and memory) unchanged.
    # Add phase-specific cells, never compute a published distribution over
    # an incomplete paired cell. Include max delta, not just medians.
    for rows in SCALES:
        for mode in MODES:
            cell=result["cells"][f"{rows}-{mode}"]
            names=("render_ms","post_query_to_frame_ms","show_to_frame_ms")
            if mode=="board": names+=("board_build_ms",)
            for version in VERSIONS:
                good=[r for r in records if r["ok"] and (r["rows"],r["mode"],r["version"])==(rows,mode,version)]
                for name in names:
                    v=sorted(r["metrics"][name] for r in good)
                    stats=dict(n=len(v),p50=None,p95=None,max=None)
                    if cell["complete"]:
                        require(len(v)==TRIALS,"stage paired observation count")
                        stats.update(p50=statistics.median(v),p95=v[18],max=v[-1])
                    cell["groups"][version]["metrics"][name]=stats
            if cell["complete"]:
                for name,old in cell["groups"]["original"]["metrics"].items():
                    new=cell["groups"]["candidate"]["metrics"][name]
                    cell["candidate_minus_original_pct"][name]={
                        stat:100*(new[stat]/old[stat]-1) if old[stat] else None
                        for stat in ("p50","p95","max")}
    result["comparison_baseline"]=ORIGINAL
    result["candidate_source_tree"]=CANDIDATE_SOURCE_TREE
    result["scope"]="R1.1+IN03+IN04 vs same plus R2; native Windows Qt offscreen component, not ordinary/installed startup"
    result["cross_run_ratio_allowed"]=False
    return result

def execute(a):
    r1=locked_r1();d=r1.driver()
    root=d.plain_path(a.out,True);require(not any(root.iterdir()),"stale R2 output")
    check_candidate(a.repo)
    verify_original(d,a.repo,a.original_source)
    require(a.original_exe.name.lower()==a.candidate_exe.name.lower()=="workbox_startup_perf_fixture.exe",
            "not reviewed native P0 targets")
    exes={k:d.plain_path(getattr(a,k+"_exe"),False) for k in VERSIONS}
    digests={k:getattr(a,k+"_sha256") for k in VERSIONS}
    require(exes["original"]!=exes["candidate"] and len(set(digests.values()))==2,"ambiguous paired target")
    for k,p in exes.items():require(d.hex_digest(digests[k]) and r1.sha(p)==digests[k],"binary SHA mismatch")
    lock=d.read_runtime_lock(a.runtime_lock,a.runtime_lock_sha256)
    schemas=d.read_schema(a.schema_repo)
    old_sql=r1.listing_sql(a.original_source/"desktop-cpp/src/project_store.cpp")
    new_sql=r1.listing_sql(a.repo/"desktop-cpp/src/project_store.cpp")
    require(old_sql==new_sql and hashlib.sha256(old_sql.encode()).hexdigest()==SQL_SHA,
            "R2 must keep R1.1 listing SQL exact")
    r1.write(root/"runtime.json",dict(executable_sha256=digests,runtime_lock_sha256=a.runtime_lock_sha256,
        runtime_modules=lock,schema_sources={path:sha for path,_,sha in d.SCHEMA_FILES},
        driver_sha256=r1.DRIVER_SHA,runner_r1_sha256=R1_SHA,original_commit=ORIGINAL,
        original_desktop_tree=ORIGINAL_DESKTOP_TREE,candidate_source_tree=CANDIDATE_SOURCE_TREE,
        original_cmake=git(a.repo,"rev-parse",ORIGINAL+":desktop-cpp/CMakeLists.txt").decode("ascii").strip(),
        candidate_cmake=CANDIDATE_CMAKE_BLOB))
    # Same validated R1.1 six-minute step envelope and 265 sec soft sampling
    # budget. Keep 50 sec reserve for each 45 sec bounded child.
    deadline=time.monotonic()+265
    records=[];seals={};selection={};stopped=None
    try:
        for rows in SCALES:
            r1.check_resources(root)
            cell=root/str(rows);cell.mkdir()
            native,integrity,seal=r1.prepare_fixture(d,cell,schemas,rows,old_sql,new_sql)
            seal["prior_identity"]=prior_identity(rows,seal)
            seals[str(rows)]=seal;r1.write(cell/"fixture-seal.json",seal)
            selection[str(rows)]={};expected=selection[str(rows)]
            for trial in range(1,TRIALS+1):
                for mode in (MODES if trial%2 else tuple(reversed(MODES))):
                    for version in (VERSIONS if trial%2 else tuple(reversed(VERSIONS))):
                        require(time.monotonic()+50<deadline,"sample time reserve exhausted; incomplete baseline")
                        r1.check_resources(root)
                        record=dict(rows=rows,mode=mode,trial=trial,version=version,ok=False)
                        try:
                            integrity()
                            require(r1.sha(exes[version])==digests[version] and r1.sha(a.runtime_lock)==a.runtime_lock_sha256,"binary/lock changed")
                            raw=d.run_child(exes[version],native,rows=rows,mode=mode,
                                            db_hash=seal["db_sha256"],runtime_lock=lock)
                            record["sample"]=raw
                            integrity()
                            require(r1.sha(exes[version])==digests[version],"binary changed during native child")
                            n=raw["native"]
                            identity=dict(selected_id=n["selected_id"],painted_ids=n["completed_paint_ids"],
                                          projection=n["projection"],qt=n["qt_version"],sqlite=n["sqlite_version"])
                            require(expected.setdefault(mode,identity)==identity,"paired UI/SQLite identity differs")
                            budget=512*1024**2 if rows==5000 else 1024**3
                            require(max(n["memory"]["peak_working_set_bytes"],n["memory"]["private_commit_bytes"])<=budget,
                                    "scale memory threshold")
                            event=n["events_ns"]
                            record["metrics"]=dict(frame_parent_ms=raw["frame_parent_ns"]/1e6,
                                 interaction_parent_ms=raw["interaction_parent_ns"]/1e6,
                                 input_latency_ms=raw["input_latency_child_ns"]/1e6,
                                 query_ms=(event["query_done"]-event["query_begin"])/1e6,
                                 child_frame_ms=event["frame_ready"]/1e6,**n["memory"],**phases(mode,event))
                            record["ok"]=True
                        except Exception as exc:record["error"]=str(exc)[:16000]
                        r1.write(cell/f"{trial:02}-{mode}-{version}.json",record)
                        records.append(record)
                        if not record["ok"]:raise ValueError("first native/identity failure; no retry")
            integrity()
        check_candidate(a.repo)
        verify_original(d,a.repo,a.original_source)
    except Exception as exc:stopped=str(exc)[:16000]
    report=summarize(r1,records,stopped)
    report.update(fixtures=seals,selected_identity=selection,sha256=digests)
    r1.write(root/"summary.json",report)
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
        print("Verified exact frozen R1.1+IN03+IN04 desktop-cpp files:",verify_original(locked_r1().driver(),a.repo,a.original_source))
        return 0
    return execute(a)

if __name__=="__main__":raise SystemExit(main())
