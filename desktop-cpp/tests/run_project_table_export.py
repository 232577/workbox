"""Real exact-schema source, native XLSX, independent openpyxl readback."""
from pathlib import Path
import ast
from contextlib import closing
from tempfile import TemporaryDirectory
from hashlib import sha256
import os
import sqlite3
import subprocess
import sys
from openpyxl import load_workbook
if not __debug__:
    raise RuntimeError("Optimized Python would skip XLSX assertions")
qt=len(sys.argv)==3 and sys.argv[2]=="--qt"
if len(sys.argv)!=2 and not qt:
    raise SystemExit("native XLSX executable required")
exe=Path(sys.argv[1]).resolve(strict=True)
schema=Path(__file__).with_name("native_intake_python_5c4e2897.sql").read_text("utf-8")
def schema_literal(path,var):
    tree=ast.parse(path.read_text("utf-8"))
    values=[ast.literal_eval(node.value) for node in tree.body if isinstance(node,ast.Assign)
            and any(isinstance(t,ast.Name) and t.id==var for t in node.targets)]
    assert len(values)==1 and isinstance(values[0],str)
    return values[0]
repo=Path(__file__).resolve().parents[2]
receipt_schema=schema_literal(repo/"workbox/desktop/desktop_service.py","EXTENSIONS")
task_schema=schema_literal(repo/"workbox/projects/task_schema.py","SCHEMA")
with TemporaryDirectory(prefix="cpp-project-export-fixture-") as name:
    root=Path(name).resolve()
    source=root/"fixture.sqlite"
    exports=root/"exports";exports.mkdir()
    (root/"settings").mkdir()
    sentinel=exports/"existing.xlsx";sentinel.write_bytes(b"existing original bytes")
    records={1:"匿名同名项目",2:"匿名本地项目",3:"匿名外账号项目",6:"匿名已归档",7:"匿名隐藏",8:"匿名旧轮",9:"匿名新轮",9007199254740993:"匿名同名项目"}
    with closing(sqlite3.connect(source)) as db:
        db.executescript(schema)
        db.executescript(receipt_schema)
        db.executescript(task_schema)
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("INSERT INTO batches(id,name,created_at) VALUES(1,'匿名批次','2026-11-05T16:30:00Z')")
        db.execute("INSERT INTO messages(id,batch_id,raw_text) VALUES(1,1,'anonymous')")
        for pid,title in records.items():
            db.execute("INSERT INTO projects(id,message_id,batch_id,name,created_at,urgent) VALUES(?,1,1,?,?,?)",
                       (pid,title,"2026-11-06T16:30:00Z" if pid>10 else "2026-11-05T16:30:00Z",int(pid>10)))
            if pid not in (2,8):
                task="task-long" if pid>10 else f"task-{pid}"
                db.execute("""INSERT INTO original_site_bindings(account_username,task_id,project_id,title,revision,stage,round,available)
                VALUES(?,?,?,?,'r1','待制作',?,?)""",("fixture-export-b" if pid==3 else "fixture-export-a",task,pid,title,2 if pid==9 else 1,0 if pid==7 else 1))
        db.execute("INSERT INTO project_details(project_id,notes,archived_at) VALUES(6,'historical','2026-11-06T00:00:00Z')")
        db.execute("INSERT INTO project_details(project_id,notes,due_date) VALUES(9007199254740993,'=2+2  _x0041_','2026-11-08')")
        db.execute("INSERT INTO delivery_events(id,project_id,project_name,batch_name,kind,archive_path) VALUES(1,8,'匿名旧轮','匿名批次','legacy','anonymous')")
        db.execute("INSERT INTO original_site_reworks(old_id,new_id,event_id,account,task_id,title,revision,observed,round_number) VALUES(8,9,1,'fixture-export-a','task-9','匿名旧轮','r0','anonymous',2)")
        for rid,stamp in [(1,"2026-11-05T15:59:00Z"),(2,"2026-11-05T16:01:00Z")]:
            db.execute("""INSERT INTO intake_receipts(id,fingerprint,raw_text,candidates,state,batch_name,batch_id,project_ids,created_at)
                VALUES(?,?,?,'[]','committed','匿名批次',1,'[1]',?)""",(rid,f"fixture-{rid}",f"anonymous-{rid}",stamp))
        db.commit();assert db.execute("PRAGMA integrity_check").fetchone()==("ok",)
        assert not db.execute("PRAGMA foreign_key_check").fetchall()
    damaged=root/"damaged.sqlite"
    with closing(sqlite3.connect(source)) as db,closing(sqlite3.connect(damaged)) as bad:
        db.backup(bad)
        bad.execute("UPDATE intake_receipts SET project_ids='bad-json' WHERE id=1")
        bad.commit()
    os.link(source,exports/"linked.xlsx")
    db_hash=sha256(source.read_bytes()).digest()
    damaged_hash=sha256(damaged.read_bytes()).digest()
    env=os.environ.copy()
    if qt:env["QT_QPA_PLATFORM"]="offscreen"
    run=subprocess.run([str(exe),str(root)],check=True,cwd=root,env=env,timeout=55,capture_output=True,text=True,encoding="utf-8",errors="replace")
    assert ("actual ordinary Qt selected XLSX published once" if qt else "actual selected read-only XLSX published once") in run.stdout
    assert sha256(source.read_bytes()).digest()==db_hash
    assert sha256(damaged.read_bytes()).digest()==damaged_hash
    assert sentinel.read_bytes()==b"existing original bytes"
    assert sha256((exports/"linked.xlsx").read_bytes()).digest()==db_hash
    assert sorted(p.name for p in exports.iterdir())==["existing.xlsx","linked.xlsx","selected.xlsx"]
    assert not (root/"escaped.xlsx").exists()
    with (exports/"selected.xlsx").open("rb") as stream:
        wb=load_workbook(stream,data_only=False)
        assert wb.sheetnames==["项目清单","导出说明"]
        table=list(wb["项目清单"].values)
        assert table[0]==("项目名称","当前状态","项目类型","首次新增日期","收件批次编号","加急","截止日期","备注","项目范围","项目编号")
        assert table[1]==("匿名同名项目","待开发","未分类","2026-11-07","B20261106-1","是","2026-11-08","=2+2  _x0041_","日常项目","9007199254740993")
        assert table[2][0]=="匿名同名项目" and table[2][3]=="2026-11-06" and table[2][9]=="1" and table[2][4]=="R20261106-2；R20261105-1"
        assert len(table)==3 and wb["项目清单"]["J2"].data_type=="s" and wb["项目清单"]["H2"].data_type=="s"
        assert wb["项目清单"].freeze_panes=="A2" and wb["项目清单"].auto_filter.ref=="A1:J3"
        notes=dict(list(wb["导出说明"].values)[1:])
        assert notes["项目数"]==2 and notes["导出范围"]=="所选项目（2项）"
        wb.close()
    print(run.stdout.strip())
    print("actual C++ XLSX/openpyxl independent readback: two sheets, IDs as text, literal formula-looking notes, Beijing date, batch, no overwrite, source DB byte-identical")
