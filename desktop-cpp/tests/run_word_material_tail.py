"""Anonymous actual SQLite binding universe; no writes by native comparison."""
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from contextlib import closing
import sqlite3
import subprocess
import sys
if not __debug__:
    raise RuntimeError("Optimized Python skips fixture assertions")
if len(sys.argv)!=2:raise SystemExit("native executable required")
exe=Path(sys.argv[1]).resolve(strict=True)
schema=Path(__file__).with_name("native_intake_python_5c4e2897.sql").read_text(encoding="utf-8")
records={1:"匿名巡检 V1.0",2:"匿名巡检 V2.0",3:"完整项目",4:"完整项目_操作手册",5:"完整项目_操作手册(2)",
         6:"同名材料",7:"同名材料",8:"外部全名",9:"外部全名_操作手册",10:"历史项目",11:"匿名旧登记",12:"匿名新轮",
         14:"外部短名",15:"外部短名",17:"匿名巡检 V1.0（2）",18:"隐藏项目",19:"隐藏项目_申请表",
         20:"全宽项目",21:"全宽项目＿操作手册"}
with TemporaryDirectory(prefix="wb-material-tail-") as folder:
    dbpath=Path(folder)/"anonymous.db"
    with closing(sqlite3.connect(dbpath)) as db:
        db.executescript(schema)
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("INSERT INTO batches(id,name) VALUES(1,'anonymous')")
        db.execute("INSERT INTO messages(id,batch_id,raw_text) VALUES(1,1,'anonymous')")
        for pid,title in records.items():
            db.execute("INSERT INTO projects(id,message_id,batch_id,name) VALUES(?,1,1,?)",(pid,title))
            if pid!=11:
                owner="foreign-other" if pid in (9,15,21) else "fixture-material"
                db.execute("""INSERT INTO original_site_bindings(account_username,task_id,project_id,title,revision,stage,round,available)
                    VALUES(?,?,?,?,'r1','待制作',?,?)""",(owner,f"task-{pid}",pid,title,2 if pid==12 else 1,0 if pid==19 else 1))
        db.execute("INSERT INTO delivery_events(id,project_id,project_name,batch_name,kind,archive_path) VALUES(1,11,'匿名旧登记','anonymous','legacy','anonymous')")
        db.execute("INSERT INTO original_site_reworks(old_id,new_id,event_id,account,task_id,title,revision,observed,round_number) VALUES(11,12,1,'fixture-material','task-12','历史项目_申请书','r0','anonymous',2)")
        db.commit()
        assert db.execute("PRAGMA integrity_check").fetchone()==("ok",)
        assert not db.execute("PRAGMA foreign_key_check").fetchall()
    before=sha256(dbpath.read_bytes()).digest()
    result=subprocess.run([str(exe),str(dbpath)],capture_output=True,text=True,encoding="utf-8",errors="replace",timeout=30)
    assert result.returncode==0,result.stdout+result.stderr
    assert "actual SQLite ordered material tails passed" in result.stdout
    assert sha256(dbpath.read_bytes()).digest()==before
    print(result.stdout.strip()+"; source DB byte-identical")
