"""Opt-in read-only anonymous native startup instrumentation, not a production runner.

Only an explicitly built fixture executable and a dedicated existing local NTFS
scratch root may be used. No network, no user DB, no real sign-in, no cache flush.
Read exact historical Git objects for fixture schema; never import WorkBox.
"""
from __future__ import annotations

import argparse
from contextlib import closing
import ast
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import threading
import time

BASE = "8231d539fd540f66de9987f6c4fe027541223ad0"
SCALES = (100, 700, 5000, 20000)
KINDS = ("list", "board")
SCHEMA_FILES = (
    ("workbox/projects/database.py", "SCHEMA",
     "628e6e9ed6b1268bb4d44d33eb79a474cd17579b11259da6b99aa86a88349980"),
    ("workbox/desktop/desktop_service.py", "EXTENSIONS",
     "e70a89fd5ad53bfd8d33a6925b8d61ecf3ce543b7d157f2b08fb026ea8fdd66e"),
)
FIXED_TIME = "2026-01-01T00:00:00.000Z"
MAX_DB = 64 * 1024 * 1024
MAX_LINE = 65536
MAX_STDERR = 8192
REQUIRED_RUNTIME = frozenset(("qt6core.dll","qt6gui.dll","qt6widgets.dll","qt6test.dll","qoffscreen.dll","winsqlite3.dll"))
MAX_NS = 120_000_000_000
EVENTS = (
    "main_entered", "qt_ready", "preflight_start", "preflight_done", "source_open_start",
    "source_open_done", "backup_done", "database_ready", "widget_begin", "query_begin",
    "query_done", "render_begin", "render_done", "board_begin", "board_done", "window_built",
    "show_requested", "paint_dispatched", "row_paint_completed", "frame_ready", "input_dispatch", "input_verified",
)

class Rejected(ValueError):
    pass

def need(ok, reason):
    if not ok:
        raise Rejected(reason)

def hex_digest(value):
    return type(value) is str and len(value) == 64 and all(c in "0123456789abcdef" for c in value)

def file_hash(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()

def schema_objects(raw):
    """Verify exact read-only source blobs, extract literal SQL only."""
    need(type(raw) is tuple and len(raw) == len(SCHEMA_FILES), "two pinned schema sources required")
    values = []
    for content, (path, name, digest) in zip(raw, SCHEMA_FILES):
        need(type(content) is bytes and hashlib.sha256(content).hexdigest() == digest,
             "schema source differs from pinned Git object")
        tree = ast.parse(content, filename=path)
        matches = [n.value for n in tree.body if isinstance(n, ast.Assign)
                   and any(isinstance(t, ast.Name) and t.id == name for t in n.targets)]
        need(len(matches) == 1, "schema literal is not unique")
        value = ast.literal_eval(matches[0])
        need(type(value) is str, "schema not literal SQL")
        values.append(value)
    return tuple(values)

def read_schema(repo):
    blobs = tuple(subprocess.check_output(["git", "-C", str(repo), "show", f"{BASE}:{path}"],
                                        timeout=10,env={**os.environ,"GIT_NO_LAZY_FETCH":"1","GIT_OPTIONAL_LOCKS":"0"})
                  for path, _, _ in SCHEMA_FILES)
    return schema_objects(blobs)

def seed(conn, schemas, rows):
    """Deterministic data using exact old schema, not a fully migrated installed profile.

    All file paths are non-existent, anonymous metadata. No project files, credentials,
    real tasks, network or recovery journals. 3 special rows do not display.
    """
    need(type(rows) is int and rows in SCALES, "unsupported scale")
    need(isinstance(conn, sqlite3.Connection), "fresh SQLite connection required")
    need(not conn.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone(), "fixture DB must be empty")
    conn.execute("PRAGMA foreign_keys=ON")
    for schema in schemas:
        conn.executescript(schema)
    count = rows + 3
    batch_count = (count + 49) // 50
    states = ("待开发", "开发中", "待交付", "已交付")
    def name(pid):
        # Prefix unique synthetic ID; bounded long, mixed Unicode display.
        return f"P0-{pid:06d}-匿名软件工作台数据界面测试"
    def batch(pid):
        return (pid - 1) // 50 + 1
    with conn:
        conn.executemany("INSERT INTO batches(id,name,created_at) VALUES (?,?,?)",
                         ((i, f"P0-匿名批次-{i:04d}", FIXED_TIME) for i in range(1, batch_count+1)))
        conn.executemany("INSERT INTO messages(id,batch_id,raw_text,created_at) VALUES (?,?,?,?)",
                         ((i, i, f"匿名批次 {i}", FIXED_TIME) for i in range(1, batch_count+1)))
        conn.executemany("""INSERT INTO projects(id,message_id,batch_id,name,status,urgent,created_at,updated_at)
                         VALUES (?,?,?,?,?,?,?,?)""",
                         ((i,batch(i),batch(i),name(i),states[(i-1)%4],int(i%17==0),FIXED_TIME,FIXED_TIME)
                          for i in range(1,count+1)))
        conn.executemany("INSERT INTO project_details(project_id,notes,due_date) VALUES (?,?,?)",
                         ((i,"匿名备注", "2026-01-02") for i in range(7, rows+1, 7)))
        conn.execute("INSERT INTO project_details(project_id,archived_at) VALUES (?,?)", (rows+1,FIXED_TIME))
        conn.execute("INSERT INTO project_deletions(project_id,deleted_at) VALUES (?,?)", (rows+2,FIXED_TIME))
        conn.execute("""INSERT INTO project_merges(source_id,target_id,operation_id,snapshot_json,created_at)
                     VALUES (?,?,?,?,?)""",(rows+3,1,"P0-merge","{}",FIXED_TIME))
        conn.executemany("""INSERT INTO original_site_bindings(account_username,task_id,project_id,title,
                         revision,stage,source_batch_id,source_batch_name,source_urgency)
                         VALUES (?,?,?,?,?,?,?,?,?)""",
                         (("p0-anonymous",str(100000+i),i,name(i),"p0-revision-1","进行中",
                           str(batch(i)),f"P0-原站批次-{batch(i)}","")
                          for i in range(2,rows+1,8)))
        # Synthetic metadata, not a valid archive on disk. The selected project
        # detail uses normal read checks. Delivered projects don't simulate successful I/O.
        for i in range(4,rows+1,16):
            filename=f"P0-{i:06d}.zip"
            path=f"fixture-only-not-present/{filename}"
            digest=hashlib.sha256(filename.encode("ascii")).hexdigest()
            conn.execute("""INSERT INTO zips(id,project_id,path,filename,size,sha256,mtime_ns,created_at)
                          VALUES (?,?,?,?,?,?,?,?)""",(i,i,path,filename,1,digest,0,FIXED_TIME))
            conn.execute("UPDATE projects SET delivered_at=?,delivered_zip_id=? WHERE id=?",(FIXED_TIME,i,i))
            conn.execute("""INSERT INTO delivery_events(id,project_id,project_name,batch_name,kind,
                          zip_id,archive_path,occurred_at) VALUES (?,?,?,?,?,?,?,?)""",
                         (i,i,name(i),f"P0-匿名批次-{batch(i):04d}","manual-zip",i,path,FIXED_TIME))
        for i in range(1,batch_count+1):
            batch_ids=list(range((i-1)*50+1,min(i*50,rows)+1))
            if not batch_ids:
                continue
            conn.execute("""INSERT INTO intake_receipts(id,fingerprint,raw_text,candidates,state,reason,
                         batch_name,batch_id,project_ids,created_at) VALUES (?,?,?,?,?,?,?,?,?,?)""",
                         (i,hashlib.sha256(f"p0:{i}".encode()).hexdigest(),"匿名收件批次","[]","committed","",
                          f"P0-匿名批次-{i:04d}",i,json.dumps(batch_ids,separators=(",",":")),FIXED_TIME))
    need(conn.execute("PRAGMA user_version").fetchone()[0] == 1, "fixture schema version")
    need(conn.execute("PRAGMA integrity_check").fetchall() == [("ok",)], "fixture integrity")
    need(conn.execute("PRAGMA foreign_key_check").fetchone() is None, "fixture foreign key violation")
    result = conn.execute("""SELECT id,status FROM projects p
        WHERE NOT EXISTS(SELECT 1 FROM project_details d WHERE d.project_id=p.id AND d.archived_at IS NOT NULL)
          AND NOT EXISTS(SELECT 1 FROM project_deletions d WHERE d.project_id=p.id)
          AND NOT EXISTS(SELECT 1 FROM project_merges m WHERE m.source_id=p.id) ORDER BY id""").fetchall()
    need(result == [(i,states[(i-1)%4]) for i in range(1,rows+1)],"fixture visible ID/status mismatch")
    h=hashlib.sha256()
    for line in conn.iterdump():
        h.update(line.encode("utf-8")); h.update(b"\n")
    return h.hexdigest()

def json_object(line):
    need(type(line) is bytes and 0 < len(line) <= MAX_LINE, "invalid marker size")
    def unique(pairs):
        value = dict(pairs)
        need(len(pairs)==len(value),"duplicate JSON key")
        return value
    try:
        value=json.loads(line.decode("utf-8"),object_pairs_hook=unique,
                         parse_constant=lambda _: (_ for _ in ()).throw(Rejected("nonfinite JSON")))
    except (ValueError, UnicodeError) as exc:
        raise Rejected("bad JSON marker") from exc
    need(type(value) is dict,"marker must be object")
    return value

def integer(value, low=0, high=MAX_NS):
    need(type(value) is int and low<=value<=high,"bad integer")
    return value

def version(value):
    need(type(value) is str and 1<=len(value)<=40 and all(c.isascii() and
         (c.isalnum() or c in ".-") for c in value),"invalid runtime version")
    return value

def validate_projection(proof, rows, mode):
    need(type(proof) is dict and set(proof)=={"table_ids","status_counts","board_ids","lane_counts"},"projection proof missing")
    integer(proof["table_ids"],rows,rows)
    expected=[(rows+3-i)//4 for i in range(4)]
    got=proof["status_counts"]
    need(type(got) is list and len(got)==4,"status counts malformed")
    need([integer(v,0,rows) for v in got]==expected,"table status distribution differs")
    if mode=="list":
        need(proof["board_ids"] is None and proof["lane_counts"] is None,"list cannot claim board coverage")
    else:
        integer(proof["board_ids"],rows,rows)
        lane=proof["lane_counts"]
        need(type(lane) is list and len(lane)==3,"lane counts malformed")
        need([integer(v,0,rows) for v in lane]==[expected[0]+expected[1],expected[2],expected[3]],"board distribution differs")

def runtime_name(value):
    return type(value) is str and (value in REQUIRED_RUNTIME or (
        value.startswith("qt6") and value.endswith(".dll") and 8<=len(value)<=80 and
        all(c in "abcdefghijklmnopqrstuvwxyz0123456789._-" for c in value)))

def path_text(value):
    # Pure syntax only; exact path+physical file+hash checked by runner later.
    return (type(value) is str and 3<len(value)<=2048 and value[0].isascii() and value[0].isalpha() and
            value[1:3] in (":/",":\\") and ":" not in value[2:] and
            not any(c in value for c in ('\x00','*','?')))

def validate_runtime_paths(paths):
    need(type(paths) is dict and REQUIRED_RUNTIME <= paths.keys() and len(paths)<=24,"required runtime paths missing")
    for name,path in paths.items():
        need(runtime_name(name) and path_text(path) and path.replace("\\","/").rsplit("/",1)[-1].lower()==name,
             "invalid loaded module path")
    return paths

def comparison_policy(mapping):
    # Modes use different gestures and naturally different first-visible projects
    # in the real sorted/grouped models; no paired interaction deltas or ratios,
    # even if one particular scale happens to expose the same ID.
    need(type(mapping) is dict and bool(mapping) and all(mode in KINDS for mode in mapping),"bad comparison identity")
    return {"policy":"independent-mode-profiles-only", "cross_mode_delta_allowed":False,
            "same_target":len(mapping)==2 and len(set(mapping.values()))==1,
            "reason":"native visible targets and input gestures not jointly controlled"}

def validate_records(lines, times, *, rows, mode, db_hash):
    """A complete untimed integrity proof is required for a timing sample."""
    need(len(lines)==3 and len(times)==3,"expected frame, interaction, completion records")
    need(type(rows) is int and rows in SCALES and mode in KINDS and hex_digest(db_hash),"bad fixture context")
    frame, interaction, final=map(json_object,lines)
    need(set(frame)=={"kind","schema","rows","mode","completed_paint_ids","child_ns"} and frame["kind"]=="frame","bad frame marker")
    need(set(interaction)=={"kind","schema","rows","mode","selected_id","child_ns"} and interaction["kind"]=="interaction","bad verified input marker")
    need(set(final)=={"kind","schema","rows","mode","db_sha256","selected_id","qt_version","sqlite_version",
                      "events_ns","memory","completed_paint_ids","gesture","projection","runtime_paths"} and final["kind"]=="result","bad completion marker")
    for record in (frame,interaction,final):
        need(integer(record["schema"],2,2)==2 and integer(record["rows"],rows,rows)==rows and
             record["mode"]==mode,"marker context mismatch")
    need(final["db_sha256"]==db_hash,"fixture differs")
    viewports=3 if mode=="board" else 1
    for record in (frame,final):
        ids=record["completed_paint_ids"]
        need(type(ids) is list and len(ids)==viewports,"no completed selectable row in every required viewport")
        need(len(set(integer(v,1,rows) for v in ids))==viewports,"painted row identity repeated")
        if mode=="board":
            need([(v-1)%4<2 if i==0 else (v-1)%4==i+1 for i,v in enumerate(ids)]==[True]*3,
                 "painted row wrong lane")
    need(frame["completed_paint_ids"]==final["completed_paint_ids"],"paint proof changed")
    need(final["gesture"]==("qt-double-click" if mode=="board" else "qt-click"),"wrong input gesture")
    selected=integer(final["selected_id"],1,rows)
    need(integer(interaction["selected_id"],1,rows)==selected==frame["completed_paint_ids"][0],
         "input not on the observed painted row")
    need(version(final["qt_version"])=="6.8.3","unexpected Qt runtime")
    version(final["sqlite_version"])
    validate_projection(final["projection"],rows,mode)
    validate_runtime_paths(final["runtime_paths"])
    e=final["events_ns"]
    need(type(e) is dict and set(e)==set(EVENTS),"missing or extra timing marker")
    ordered=[]
    for name in EVENTS:
        if mode=="list" and name in ("board_begin","board_done"):
            need(e[name] is None,"list cannot claim native board init")
        else:
            ordered.append(integer(e[name]))
    need(e["main_entered"]==0 and ordered==sorted(ordered) and
         integer(frame["child_ns"])==e["frame_ready"] and integer(interaction["child_ns"])==e["input_verified"],
         "inconsistent monotonic child timing")
    parent=[integer(t) for t in times]
    need(parent==sorted(parent) and parent[0]>=e["frame_ready"] and parent[1]>=e["input_verified"],
         "inconsistent parent elapsed time")
    m=final["memory"]
    need(type(m) is dict and set(m)=={"working_set_bytes","peak_working_set_bytes","private_commit_bytes"},
         "whole-process memory missing")
    ws=integer(m["working_set_bytes"],1,1<<50)
    peak=integer(m["peak_working_set_bytes"],1,1<<50)
    integer(m["private_commit_bytes"],1,1<<50)
    need(peak>=ws,"invalid working set peak")
    return {"frame_parent_ns":parent[0],"interaction_parent_ns":parent[1],
            "completion_marker_parent_ns":parent[2],
            "input_latency_child_ns":e["input_verified"]-e["input_dispatch"],"native":final,
            "T0_to_T9":{"T0_parent_start_ns":0,"T1_child_main_ns":0,
                "T2_qt_ready_ns":e["qt_ready"],"T3_safety_shell":None,
                "T4_snapshot_ready_ns":e["database_ready"],"T5_query_ready_ns":e["query_done"],
                "T6_frame_and_input_ns":{"frame":e["frame_ready"],"input_verified":e["input_verified"]},
                "T7_engine":None,"T8_authoritative_site":None,"T9_idle_stable":None}}

def plain_path(path, directory):
    # Desktop native benchmark admission only; no reparse/remote or ADS path.
    need(os.name=="nt","the native performance cell is Windows-only")
    from stat import FILE_ATTRIBUTE_REPARSE_POINT
    import ctypes
    from ctypes import wintypes
    need(path.is_absolute() and path.drive and not str(path).startswith("\\\\") and
         ":" not in str(path)[2:] and path.resolve(strict=True)==path,
         "canonical local path required")
    for ancestor in (path,*path.parents):
        stat=ancestor.lstat()
        need(not (stat.st_file_attributes & FILE_ATTRIBUTE_REPARSE_POINT),"reparse path")
        need(ancestor.is_dir() if ancestor!=path or directory else ancestor.is_file(),"path kind")
    kernel=ctypes.WinDLL("kernel32",use_last_error=True)
    drive=str(path.anchor)
    kernel.GetDriveTypeW.argtypes=(wintypes.LPCWSTR,)
    kernel.GetDriveTypeW.restype=wintypes.UINT
    need(kernel.GetDriveTypeW(drive)==3,"fixed local drive required")
    fs=ctypes.create_unicode_buffer(64)
    kernel.GetVolumeInformationW.argtypes=(wintypes.LPCWSTR,wintypes.LPWSTR,wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),ctypes.POINTER(wintypes.DWORD),ctypes.POINTER(wintypes.DWORD),
        wintypes.LPWSTR,wintypes.DWORD)
    kernel.GetVolumeInformationW.restype=wintypes.BOOL
    need(kernel.GetVolumeInformationW(drive,None,0,None,None,None,fs,len(fs)) and fs.value=="NTFS",
         "NTFS required")
    return path

def read_runtime_lock(path, expected_hash):
    path=plain_path(path,False)
    with path.open("rb") as stream:
        # The same bounded raw bytes are hashed and parsed; no read/hash/parse
        # split that could accept a different lock after the SHA check.
        lock_bytes=stream.read(MAX_LINE+1)
    need(0<len(lock_bytes)<=MAX_LINE and hex_digest(expected_hash) and
         hashlib.sha256(lock_bytes).hexdigest()==expected_hash,"runtime lock SHA mismatch")
    raw=json_object(lock_bytes)
    need(set(raw)=={"schema","modules"} and integer(raw["schema"],1,1)==1,"runtime lock schema")
    modules=raw["modules"]
    need(type(modules) is dict and REQUIRED_RUNTIME <= modules.keys() and len(modules)<=24,"incomplete runtime lock")
    paths={}
    for name,record in modules.items():
        need(type(record) is dict and set(record)=={"path","sha256"} and hex_digest(record["sha256"]),
             "runtime lock entry")
        paths[name]=record["path"]
    validate_runtime_paths(paths)
    check_runtime_lock(modules)
    return modules

def check_runtime_lock(modules, actual=None):
    """Before/after whole-file locks; actual module path must match approved lock.
    Not a hostile process/loader attestation or full OS DLL closure.
    """
    if actual is not None:
        validate_runtime_paths(actual)
        need(actual.keys()==modules.keys(),"loaded Qt/SQLite modules differ from lock")
    for name,record in modules.items():
        path=plain_path(Path(record["path"]),False)
        need(file_hash(path)==record["sha256"],"runtime module bytes changed")
        if actual is not None:
            observed=plain_path(Path(actual[name]),False)
            need(os.path.normcase(str(observed))==os.path.normcase(str(path)),"loaded runtime path differs from lock")

def drain_technical_stderr(stream, retain):
    # Read entire stream to avoid a pipe stall, retain only a small bounded
    # anonymous technical prefix. No DB, input title, credentials or profile
    # are supplied to this fixture. Caller never writes an unbounded log file.
    total=0
    for chunk in iter(lambda: stream.read(2048),b""):
        total+=len(chunk)
        retain.extend(chunk[:max(0,MAX_STDERR-len(retain))])
    return total

def drain_markers(stream, limit, elapsed, lines, times, fail):
    # Continue draining overlong or extra records without retaining them.
    # Failure set remains bounded even if the child emits megabytes of junk.
    while True:
        line=stream.readline(MAX_LINE+1)
        mark=elapsed()
        if not line:
            return
        if len(line)>MAX_LINE or len(lines)>=limit:
            fail.add("oversized/extra marker")
            continue
        lines.append(line);times.append(mark)

def child_environment(runtime_lock):
    env={**os.environ,"QT_QPA_PLATFORM":"offscreen"}
    for key in ("QT_PLUGIN_PATH","QT_QPA_PLATFORM_PLUGIN_PATH","QT_QPA_PLATFORMTHEME",
                "QT_QPA_GENERIC_PLUGINS","QT_DEBUG_PLUGINS"):
        env.pop(key,None)
    # Only the child loader path is narrowed. The parent still needs its
    # already-installed git/python tools to read exact historical objects.
    qt_bin=Path(runtime_lock["qt6core.dll"]["path"]).parent
    qt_plugin=Path(runtime_lock["qoffscreen.dll"]["path"]).parent
    win=Path(os.environ["WINDIR"])
    need(all(Path(record["path"]).parent==qt_bin for name,record in runtime_lock.items()
             if name.startswith("qt6")),"Qt module directories differ")
    env["PATH"]=os.pathsep.join(map(str,(qt_bin,win/"System32",win)))
    env["QT_QPA_PLATFORM_PLUGIN_PATH"]=str(qt_plugin)
    return env

def capture_native(executable, root, argv, marker_limit, runtime_lock):
    env=child_environment(runtime_lock)
    check_runtime_lock(runtime_lock)
    start=time.perf_counter_ns()
    with subprocess.Popen([str(executable),*argv],cwd=root,env=env,stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE,creationflags=subprocess.CREATE_NO_WINDOW) as child:
        lines,times,fail=[],[],set()
        stderr_prefix=bytearray()
        stderr_size=[]
        def observe():
            try:
                drain_markers(child.stdout,marker_limit,lambda:time.perf_counter_ns()-start,lines,times,fail)
            except OSError:
                fail.add("stdout failed")
        def observe_stderr():
            try:
                stderr_size.append(drain_technical_stderr(child.stderr,stderr_prefix))
            except OSError:
                fail.add("stderr failed")
        reader=threading.Thread(target=observe,daemon=True)
        diagnostic=threading.Thread(target=observe_stderr,daemon=True)
        reader.start();diagnostic.start()
        timed_out=False
        try:
            status=child.wait(timeout=45)
            exit_observed=time.perf_counter_ns()-start
        except subprocess.TimeoutExpired:
            timed_out=True
            child.kill();status=child.wait()
            exit_observed=time.perf_counter_ns()-start
        finally:
            reader.join(timeout=3);diagnostic.join(timeout=3)
        log={"prefix":bytes(stderr_prefix).decode("utf-8",errors="replace"),
             "captured_bytes":len(stderr_prefix),"total_bytes":stderr_size[0] if stderr_size else None,
             "truncated":bool(stderr_size and stderr_size[0]>len(stderr_prefix))}
        need(not timed_out and not reader.is_alive() and not diagnostic.is_alive() and not fail and
             status==0 and len(lines)==marker_limit,
             f"native fixture incomplete timeout={timed_out} exit={status}, markers={len(lines)}, "
             f"errors={sorted(fail)}, stderr={json.dumps(log,ensure_ascii=True)}")
        return lines,times,exit_observed,log

def run_child(executable, root, *, rows, mode, db_hash, runtime_lock):
    lines,times,exit_observed,log=capture_native(executable,root,[str(root),mode],3,runtime_lock)
    try:
        value=validate_records(lines,times,rows=rows,mode=mode,db_hash=db_hash)
        check_runtime_lock(runtime_lock,value["native"]["runtime_paths"])
    except Rejected as exc:
        raise Rejected(f"{exc}; stderr={json.dumps(log,ensure_ascii=True)}") from exc
    need(exit_observed>=value["native"]["events_ns"]["input_verified"],"exit before child input marker")
    value["exit_parent_ns"]=exit_observed
    value["final_marker_received_after_exit_observed"]=times[2]>exit_observed
    value["technical_stderr"]=log
    return value

def validate_paint_contract(record):
    proof=json_object(record)
    need(set(proof)=={"kind","schema","empty_paint_rejected","layout_only_rejected",
                     "completed_visible_row","qt_version","sqlite_version","runtime_paths"} and
         proof["kind"]=="paint-contract" and integer(proof["schema"],2,2)==2 and
         proof["empty_paint_rejected"] is True and proof["layout_only_rejected"] is True and
         integer(proof["completed_visible_row"],1,1)==1 and version(proof["qt_version"])=="6.8.3",
         "paint-contract proof missing or wrong")
    version(proof["sqlite_version"]);validate_runtime_paths(proof["runtime_paths"])
    return proof

def run_paint_contract(executable, root, runtime_lock, expected_exe_hash):
    need(file_hash(executable)==expected_exe_hash,"paint contract executable changed before launch")
    lines,times,exit_observed,log=capture_native(executable,root,["--paint-contract-only"],1,runtime_lock)
    try:
        proof=validate_paint_contract(lines[0])
        check_runtime_lock(runtime_lock,proof["runtime_paths"])
        need(file_hash(executable)==expected_exe_hash,"paint contract executable changed during launch")
    except Rejected as exc:
        raise Rejected(f"{exc}; stderr={json.dumps(log,ensure_ascii=True)}") from exc
    # This regression is separate from the startup timing samples.
    return {"native":proof,"receipt_parent_ns":times[0],"exit_parent_ns":exit_observed,"technical_stderr":log}

def remember_selection(mapping,mode,selected,rows):
    need(type(mapping) is dict and mode in KINDS,"invalid selected-project comparison")
    integer(selected,1,rows)
    need(mapping.setdefault(mode,selected)==selected,"same-mode fixture selected a different project")


def benchmark(exe, expected_exe_hash, scratch, repo, rows, modes, trials, cache_mode, runtime_path, runtime_sha256, paint_contract=False):
    need(exe.name.lower()=="workbox_startup_perf_fixture.exe","only named perf fixture allowed")
    exe=plain_path(exe,False)
    need(hex_digest(expected_exe_hash) and file_hash(exe)==expected_exe_hash,"fixture executable SHA mismatch")
    scratch=plain_path(scratch,True)
    runtime_lock=read_runtime_lock(runtime_path,runtime_sha256)
    schemas=read_schema(repo)
    with tempfile.TemporaryDirectory(prefix="workbox-startup-perf-",dir=scratch) as temp:
        root=plain_path(Path(temp),True)
        need(root.parent==scratch,"fixture root is not the dedicated direct child")
        db=root/"fixture.sqlite"
        need(not db.exists(),"fixture already exists")
        with closing(sqlite3.connect(db)) as conn:
            logical=seed(conn,schemas,rows)
        need(0<db.stat().st_size<=MAX_DB,"fixture too large")
        digest=file_hash(db)
        marker={"schema":1,"fixture_kind":"anonymous-startup-perf-v1","rows":rows,
                "db_sha256":digest,"logical_sha256":logical}
        with (root/"fixture.json").open("x",encoding="ascii") as out:
            json.dump(marker,out,sort_keys=True,separators=(",",":"))
        (root/"settings").mkdir()
        samples=[]
        selected_by_mode={}
        marker_digest=file_hash(root/"fixture.json")
        # Explicit extra anonymous regression in an empty separate cwd, never
        # included in timing samples. This can also warm Qt/loader caches.
        paint_proof=None
        if paint_contract:
            paint_root=root/"paint-only"
            paint_root.mkdir()
            paint_proof=run_paint_contract(exe,paint_root,runtime_lock,expected_exe_hash)
            need(not any(paint_root.iterdir()),"paint-only regression created files")
        def once(mode):
            need(file_hash(db)==digest and file_hash(root/"fixture.json")==marker_digest,"fixture changed before launch")
            need(file_hash(exe)==expected_exe_hash,"fixture executable changed before launch")
            need(not any((root/"settings").iterdir()),"settings not pristine")
            value=run_child(exe,root,rows=rows,mode=mode,db_hash=digest,runtime_lock=runtime_lock)
            need(file_hash(exe)==expected_exe_hash,"fixture executable changed during launch")
            need(file_hash(db)==digest and file_hash(root/"fixture.json")==marker_digest and not any(Path(str(db)+s).exists()
                 for s in ("-wal","-shm","-journal")),"fixture changed or journal appeared")
            selected=value["native"]["selected_id"]
            remember_selection(selected_by_mode,mode,selected,rows)
            return value
        if cache_mode=="warm-repeat":
            # Explicit uncounted fresh process on the SAME sealed bytes/path. Still no
            # claim about OS-wide caches. Preflight SHA reads all bytes in either group.
            for mode in modes:
                once(mode)
        for trial in range(trials):
            order=modes if trial%2==0 else tuple(reversed(modes))
            for mode in order:
                result=once(mode)
                samples.append({"trial":trial+1,"mode":mode,**result})
        summary={}
        for mode in modes:
            values=sorted(x["frame_parent_ns"] for x in samples if x["mode"]==mode)
            summary[mode]={"samples":len(values),"frame_median_ns":statistics.median(values),
                           # For small samples report max; nearest-rank p95 is only useful with >=20 repeats.
                           "frame_p95_ns":values[(95*len(values)+99)//100-1] if len(values)>=20 else None,
                           "frame_max_ns":values[-1]}
        return {"schema":2,"status":"anonymous-native-fixture-only","base":BASE,"rows":rows,
                "fixture_db_sha256":digest,"fixture_logical_sha256":logical,
                "schema_source_blobs":{path:sha for path,_,sha in SCHEMA_FILES},
                "executable_sha256":expected_exe_hash,"platform":sys.platform,
                "cache_state":cache_mode+"; fresh process; fixture hash preflight; no OS cache flush"+
                    ("; separate paint regression before samples" if paint_contract else ""),
                "qt_platform":"offscreen","memory_scope":"current whole native process only; no WebEngine",
                "selected_project_by_mode":selected_by_mode,"comparison":comparison_policy(selected_by_mode),
                "runtime_lock_sha256":runtime_sha256,"runtime_modules":runtime_lock,"paint_contract":paint_proof,
                "untimed_projection_gate":"all table IDs + per-state counts; board nonheaders unique union + lanes",
                "samples":samples,"summary":summary}

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe",required=True,type=Path)
    parser.add_argument("--exe-sha256",required=True,help="independently approved exact fixture executable digest")
    parser.add_argument("--private-root",required=True,type=Path)
    parser.add_argument("--repo",required=True,type=Path)
    parser.add_argument("--runtime-lock",required=True,type=Path)
    parser.add_argument("--runtime-lock-sha256",required=True)
    parser.add_argument("--paint-contract",action="store_true",help="run separate locked native empty-paint regression first")
    parser.add_argument("--rows",type=int,choices=SCALES,default=100)
    parser.add_argument("--mode",choices=("list","board","both"),default="both")
    parser.add_argument("--trials",type=int,choices=range(1,21),default=1)
    parser.add_argument("--cache-mode",choices=("fresh-process-cache-unknown","warm-repeat"),
                        default="fresh-process-cache-unknown")
    args=parser.parse_args()
    modes=KINDS if args.mode=="both" else (args.mode,)
    print(json.dumps(benchmark(args.exe,args.exe_sha256,args.private_root,args.repo,args.rows,modes,args.trials,args.cache_mode,args.runtime_lock,args.runtime_lock_sha256,args.paint_contract),
                     ensure_ascii=True,allow_nan=False),flush=True)

if __name__=="__main__":
    main()
