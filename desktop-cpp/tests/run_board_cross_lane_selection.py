"""Actual Qt ordinary board; independent anonymous SQLite source, no website."""
from pathlib import Path
from tempfile import TemporaryDirectory
from contextlib import closing
from hashlib import sha256
import os,sqlite3,subprocess,sys
if not __debug__:
    raise RuntimeError("Optimized Python would skip selection assertions")
if len(sys.argv)!=2:
    raise SystemExit("native selection executable required")
exe=Path(sys.argv[1]).resolve(strict=True)
schema=Path(__file__).with_name("native_intake_python_5c4e2897.sql").read_text("utf-8")
with TemporaryDirectory(prefix="cpp-board-selection-fixture-") as folder:
    root=Path(folder).resolve();(root/"settings").mkdir()
    source=root/"fixture.sqlite"
    records={1:("匿名甲材料","待开发"),2:("匿名乙材料","开发中"),3:("匿名同名材料","待交付"),4:("匿名同名材料","已交付"),
             5:("外账号材料","待开发"),6:("隐藏材料","待开发"),7:("未授权材料","待开发")}
    for n in range(10,90):
        records[n]=(f"匿名完成材料{n:03d}","已交付")
    with closing(sqlite3.connect(source)) as db:
        db.executescript(schema)
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("INSERT INTO batches(id,name) VALUES(1,'匿名批次')")
        db.execute("INSERT INTO messages(id,batch_id,raw_text) VALUES(1,1,'anonymous')")
        for n,(title,status) in records.items():
            db.execute("INSERT INTO projects(id,message_id,batch_id,name,status) VALUES(?,1,1,?,?)",(n,title,status))
            db.execute("""INSERT INTO original_site_bindings(account_username,task_id,project_id,title,revision,stage,available)
                          VALUES(?,?,?,?,'r1','待制作',?)""",
                       ("fixture-select-b" if n==5 else "fixture-select-a",f"task-{n}",n,title,int(n!=6)))
        db.commit()
        assert db.execute("PRAGMA integrity_check").fetchone()==("ok",)
        assert not db.execute("PRAGMA foreign_key_check").fetchall()
    before=sha256(source.read_bytes()).digest()
    env=os.environ.copy();env["QT_QPA_PLATFORM"]="offscreen"
    run=subprocess.run([str(exe),str(root)],cwd=root,env=env,timeout=55,capture_output=True,text=True,encoding="utf-8",errors="replace")
    assert run.returncode==0,run.stdout+run.stderr
    assert "actual ordinary Qt board cross-lane selection verified" in run.stdout
    assert sha256(source.read_bytes()).digest()==before
    print(run.stdout.strip()+"; DB bytes unchanged")
