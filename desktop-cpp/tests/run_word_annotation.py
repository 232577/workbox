"""Actual released SQLite schema, exact anonymous scope and unchanged source file."""
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from contextlib import closing
import sqlite3,subprocess,sys
if not __debug__:raise RuntimeError("Optimized runner skips assertions")
if len(sys.argv)!=2:raise SystemExit("native executable required")
exe=Path(sys.argv[1]).resolve(strict=True)
here=Path(__file__).resolve().parent
records={
 1:"匿名资料系统",2:"匿名资料系统_移动端",3:"匿名资料系统_移动端_甲组",4:"匿名资料系统_移动端_甲组",5:"匿名资料系统_客户备注",
 6:"匿名版本 V1.0",7:"匿名版本 V2.0",8:"历史项目",9:"旧登记项目",10:"外部项目",11:"外部项目_移动端",12:"隐藏项目",13:"隐藏项目_移动端",
 14:"轮次项目",15:"轮次项目_新轮",16:"旧轮项目",17:"匿名其他系统",18:"冲突短名",19:"冲突短名_客户备注",
 20:"归档项目",21:"归档项目_移动端",22:"已删项目",23:"已删项目_移动端",24:"全宽项目",25:"全宽项目＿客户备注",
 26:"版本基座",27:"版本基座_V1.0",28:"版本基座_V2.0",
}
with TemporaryDirectory(prefix="cpp-intake-fixture-") as folder:
 root=Path(folder).resolve();dbpath=root/"fixture.sqlite"
 with closing(sqlite3.connect(dbpath)) as db:
  db.executescript((here/"native_intake_python_5c4e2897.sql").read_text(encoding="utf-8"))
  db.executescript((here/"native_intake_fixture_journal.sql").read_text(encoding="utf-8"))
  db.execute("PRAGMA foreign_keys=ON")
  db.execute("INSERT INTO batches(id,name) VALUES(1,'anonymous')")
  db.execute("INSERT INTO messages(id,batch_id,raw_text) VALUES(1,1,'anonymous')")
  for pid,title in records.items():
   db.execute("INSERT INTO projects(id,message_id,batch_id,name) VALUES(?,1,1,?)",(pid,title))
   if pid not in (9,16):
    owner="foreign-other" if pid in (11,19,25) else "fixture-annotation"
    db.execute("""INSERT INTO original_site_bindings(account_username,task_id,project_id,title,revision,stage,round,available)
          VALUES(?,?,?,?,'r1','待制作',?,?)""",(owner,f"task-{pid}",pid,title,2 if pid==15 else 1,0 if pid==13 else 1))
  db.execute("INSERT INTO delivery_events(id,project_id,project_name,batch_name,kind,archive_path) VALUES(1,16,'旧轮项目','anonymous','legacy','anonymous')")
  db.execute("INSERT INTO original_site_reworks(old_id,new_id,event_id,account,task_id,title,revision,observed,round_number) VALUES(16,15,1,'fixture-annotation','task-15','历史项目_移动端','r0','anonymous',2)")
  db.execute("INSERT INTO project_name_aliases(project_id,name,normalized_name,operation_id) VALUES(17,'匿名资料系统_旧别名','匿名资料系统_旧别名','anonymous-previous')")
  db.execute("INSERT INTO project_details(project_id,archived_at) VALUES(21,'2026-12-01')")
  db.execute("INSERT INTO project_deletions(project_id) VALUES(23)")
  db.execute("INSERT INTO wb_cpp_intake_fixture_scope VALUES(1,'anonymous-copy-redrop-v2',?,'fixture-annotation',7,19,1)",(str(root),))
  db.commit()
  assert db.execute("PRAGMA integrity_check").fetchone()==("ok",)
  assert not db.execute("PRAGMA foreign_key_check").fetchall()
  expected_projects=db.execute("SELECT count(*) FROM projects").fetchone()
  expected_delivery=db.execute("SELECT count(*) FROM delivery_events").fetchone()
 before=sha256(dbpath.read_bytes()).digest()
 result=subprocess.run([str(exe),str(dbpath)],capture_output=True,text=True,encoding="utf-8",errors="replace",timeout=35)
 assert result.returncode==0,result.stdout+result.stderr
 assert "actual SQLite open annotation projection passed" in result.stdout
 assert sha256(dbpath.read_bytes()).digest()==before
 with closing(sqlite3.connect(dbpath)) as db:
  assert db.execute("PRAGMA integrity_check").fetchone()==("ok",)
  assert not db.execute("PRAGMA foreign_key_check").fetchall()
  assert db.execute("SELECT count(*) FROM projects").fetchone()==expected_projects
  assert db.execute("SELECT count(*) FROM delivery_events").fetchone()==expected_delivery
  for table in ("work_files","file_intake_events","wb_cpp_ordinary_intake_ops","zips","original_site_deliveries"):
   assert db.execute(f"SELECT count(*) FROM {table}").fetchone()==(0,)
 print(result.stdout.strip()+"; DB byte-identical and no receipts, copies or new projects")
