"""Real disposable historical schema. Native executables must not write source DBs."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from contextlib import closing
from tempfile import TemporaryDirectory

if not __debug__:
    raise RuntimeError("Optimized Python would skip history assertions")
if len(sys.argv)!=3 or sys.argv[1] not in ("--store","--qt"):
    raise SystemExit("usage: run_delivery_history.py --store|--qt <native executable>")
mode,exe=sys.argv[1],Path(sys.argv[2]).resolve(strict=True)
schema=Path(__file__).with_name("native_intake_python_5c4e2897.sql").read_text(encoding="utf-8")

def seed(path):
    with closing(sqlite3.connect(path)) as db:
        db.executescript(schema)
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("INSERT INTO batches(id,name) VALUES(1,'匿名批次')")
        db.execute("INSERT INTO messages(id,batch_id,raw_text) VALUES(1,1,'匿名历史')")
        names={1:"同名项目",2:"同名项目",3:"无历史",4:"旧名称",5:"原站绑定",6:"混合历史",7:"外部历史"}
        db.executemany("INSERT INTO projects(id,message_id,batch_id,name) VALUES(?,1,1,?)",names.items())
        db.executemany("INSERT INTO project_merges(source_id,target_id,operation_id,snapshot_json) VALUES(?,?,?,'{}')",
                       [(4,1,"merge-local"),(7,6,"merge-bound")])
        db.executemany("INSERT INTO original_site_bindings(account_username,task_id,project_id,title,revision,stage) VALUES('fixture-other',?,?,?,'r1','待制作')",
                       [("task-5",5,names[5]),("task-7",7,names[7])])
        inputs=[
            (101,1,"2026-12-23T15:59:59Z","fixture-old.zip"),
            (102,1,"2026-12-23T16:00:00Z","fixture-new.zip"),
            (103,4,"2026-12-24T08:00:00+08:00",""),
            (104,1,"not-recorded",""),
            (105,2,"2026-12-24T03:00:00Z","same-name-separate.zip"),
            (106,5,"2026-12-24T03:00:00Z","private-bound.zip"),
            (107,7,"2026-12-24T03:00:00Z","private-merged.zip")]
        db.executemany("INSERT INTO delivery_events(id,project_id,project_name,batch_name,kind,occurred_at,archive_path) VALUES(?,?,?,'匿名批次','legacy',?,?)",
                       [(eid,pid,names[pid],time,path) for eid,pid,time,path in inputs])
        db.executemany("INSERT INTO delivery_event_actions(id,event_id,voided,reason) VALUES(?,?,?,?)",
                       [(1,102,1,"已撤销"),(2,103,1,"旧撤销"),(3,103,0,"已恢复")])
        db.commit()
        assert db.execute("PRAGMA integrity_check").fetchone()==("ok",)
        assert not db.execute("PRAGMA foreign_key_check").fetchall()

with TemporaryDirectory(prefix="cpp-history-fixture-") as folder:
    root=Path(folder)
    paths=[root/name for name in ("current.db","legacy.db","broken.db")]
    seed(paths[0])
    for p in paths[1:]:
        with closing(sqlite3.connect(paths[0])) as source,closing(sqlite3.connect(p)) as target:
            source.backup(target)
            target.execute("DROP TABLE delivery_event_actions")
            if p==paths[2]:
                target.execute("CREATE TABLE delivery_event_actions(id INTEGER PRIMARY KEY,event_id INTEGER)")
            target.commit()
    checksums=[hashlib.sha256(p.read_bytes()).digest() for p in paths]
    env=os.environ.copy();env["QT_QPA_PLATFORM"]="offscreen"
    for _ in range(2): # independent process, not merely opening the same dialog twice
        done=subprocess.run([str(exe),*map(str,paths)],env=env,cwd=root,check=False,
                            timeout=35,capture_output=True,text=True,encoding="utf-8",errors="replace")
        if done.returncode:
            raise RuntimeError(f"native history check failed ({done.returncode}): {done.stderr.strip()}")
        assert "actual "+("local project delivery history contract passed" if mode=="--store" else "ordinary Qt delivery history passed") in done.stdout
        assert checksums==[hashlib.sha256(p.read_bytes()).digest() for p in paths]
    print("actual "+mode+" two processes: current/legacy/error, unchanged source databases")
