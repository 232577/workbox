"""Real ordinary native Qt read-only no-file review; intentional fixture-only race changes."""
import ast
from contextlib import closing
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import os,sqlite3,subprocess,sys
if not __debug__:raise RuntimeError("Optimized driver would disable assertions")
if len(sys.argv)!=2:raise SystemExit("native executable required")
exe=Path(sys.argv[1]).resolve(strict=True); tests=Path(__file__).resolve().parent; repo=tests.parents[1]
def literal(path,var):
    tree=ast.parse(path.read_text("utf-8"))
    items=[ast.literal_eval(n.value) for n in tree.body if isinstance(n,ast.Assign)
           and any(isinstance(t,ast.Name) and t.id==var for t in n.targets)]
    assert len(items)==1 and isinstance(items[0],str);return items[0]
with TemporaryDirectory(prefix="cpp-material-check-fixture-") as tmp:
    root=Path(tmp).resolve();(root/"settings").mkdir();work=root/"work";work.mkdir();source=root/"fixture.sqlite"
    titles={1:"匿名同名",2:"匿名同名",3:"匿名丢失ZIP",4:"匿名已有文件",5:"匿名无目录",
            6:"匿名外账号",7:"匿名晚到材料",8:"匿名改派",9:"匿名旧确认",10:"匿名旧轮",11:"匿名后继",12:"匿名关联ZIP",13:"匿名ZIP旧审批"}
    with closing(sqlite3.connect(source)) as db:
        db.executescript((tests/"native_intake_python_5c4e2897.sql").read_text("utf-8"))
        for path,name in [("workbox/storage/workspace_manager.py","SCHEMA"),("workbox/desktop/desktop_service.py","EXTENSIONS"),
                          ("workbox/storage/document_versions.py","SCHEMA"),("workbox/storage/delivery_archive.py","SCHEMA")]:
            db.executescript(literal(repo/path,name))
        db.executescript("CREATE TABLE wb_cpp_material_check_fixture_scope(singleton INTEGER PRIMARY KEY CHECK(singleton=1),kind TEXT NOT NULL,root TEXT NOT NULL,complete INTEGER NOT NULL)")
        db.execute("INSERT INTO wb_cpp_material_check_fixture_scope VALUES(1,'anonymous-material-check-v1',?,1)",(str(root),))
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("INSERT INTO batches(id,name) VALUES(1,'匿名批次')");db.execute("INSERT INTO messages(id,batch_id,raw_text) VALUES(1,1,'anonymous')")
        for n,title in titles.items():
            db.execute("INSERT INTO projects(id,message_id,batch_id,name,status) VALUES(?,1,1,?,?)",(n,title,"开发中" if n==2 else "待开发"))
            folder=work/f"WB-{n}"
            if n!=5:folder.mkdir()
            db.execute("INSERT INTO project_workspaces VALUES(?,?,?,1)",(n,str(folder),str(work)))
        missing=work/"WB-2"/"missing.docx"
        db.execute("INSERT INTO work_files(id,project_id,source_path,path,filename,size,sha256,mtime_ns) VALUES(22,2,?,?,?,?,?,1)",
                   (str(missing),str(missing),missing.name,1,sha256(b"x").hexdigest()))
        zip_path=work/"WB-3"/"missing.zip"
        db.execute("INSERT INTO zips(id,project_id,path,filename,size,sha256,mtime_ns) VALUES(3,3,?,?,?,?,1)",
                   (str(zip_path),zip_path.name,1,sha256(b"x").hexdigest()))
        bundled=work/"WB-12"/"bundle.zip"
        db.execute("INSERT INTO zips(id,project_id,path,filename,size,sha256,mtime_ns) VALUES(12,NULL,?,?,?,?,1)",
                   (str(bundled),bundled.name,1,sha256(b"x").hexdigest()))
        db.execute("INSERT INTO zip_bundles(zip_id,member_names,match_state) VALUES(12,'anonymous','needs-review')")
        db.execute("INSERT INTO zip_bundle_members VALUES(12,12)")
        db.execute("INSERT INTO zip_project_approvals VALUES(13,12)")
        (work/"WB-4"/"existing.docx").write_bytes(b"anonymous existing")
        db.execute("INSERT INTO original_site_bindings(account_username,task_id,project_id,title,revision,stage) VALUES('fixture-other','t-6',6,?,'r1','待制作')",(titles[6],))
        db.execute("INSERT INTO local_empty_deliveries(project_id,previous_status) VALUES(9,'开发中')")
        db.commit();assert db.execute("PRAGMA integrity_check").fetchone()==("ok",);assert not db.execute("PRAGMA foreign_key_check").fetchall()
    before=source.read_bytes();before_files={str(p.relative_to(root)):p.read_bytes() for p in work.rglob("*") if p.is_file()}
    def run(mode):
        env=os.environ.copy();env["QT_QPA_PLATFORM"]="offscreen"
        p=subprocess.run([str(exe),str(root),mode],cwd=root,env=env,timeout=25,capture_output=True,text=True,encoding="utf-8",errors="replace")
        assert p.returncode==0,p.stdout+p.stderr
        expected=f"actual ordinary no-file review: {mode} verified, not delivered";assert expected in p.stdout;p.stdout and print(p.stdout.strip())
    run("first");assert source.read_bytes()==before
    late=str((work/"WB-7"/"new.docx").relative_to(root));before_files[late]=b"anonymous late material"
    assert {str(p.relative_to(root)):p.read_bytes() for p in work.rglob("*") if p.is_file()}==before_files
    run("reopen");assert source.read_bytes()==before
    run("assignment")
    with closing(sqlite3.connect(source)) as db:
        assert db.execute("SELECT id,status,delivered_at,delivered_zip_id FROM projects ORDER BY id").fetchall()==[(i,"开发中" if i==2 else "待开发",None,None) for i in titles]
        assert db.execute("SELECT project_id,previous_status FROM local_empty_deliveries").fetchall()==[(9,"开发中")]
        assert db.execute("SELECT project_id,account_username FROM original_site_bindings ORDER BY project_id").fetchall()==[(6,"fixture-other"),(8,"fixture-injected")]
        for table in ("delivery_events","delivery_event_actions","project_delivery_archives","project_delivery_count_actions"):
            assert db.execute(f"SELECT count(*) FROM {table}").fetchone()==(0,),table
        assert db.execute("PRAGMA integrity_check").fetchone()==("ok",)
    assert {str(p.relative_to(root)):p.read_bytes() for p in work.rglob("*") if p.is_file()}==before_files
    # Genuine previous-round association has a PRE-EXISTING historical event;
    # fixture setup inserts it only after the zero-event scenarios.
    with closing(sqlite3.connect(source)) as db:
        db.execute("INSERT INTO delivery_events(id,project_id,project_name,batch_name,kind,archive_path) VALUES(100,10,'anonymous','anonymous','manual-files','anonymous-history')")
        db.execute("INSERT INTO original_site_reworks VALUES(10,11,100,'fixture-prior','old-task','anonymous','r2','2026-01-01',2)")
        db.commit();assert not db.execute("PRAGMA foreign_key_check").fetchall()
    historic=source.read_bytes();run("old-round");assert source.read_bytes()==historic
    with closing(sqlite3.connect(source)) as db:
        assert db.execute("SELECT id,project_id FROM delivery_events").fetchall()==[(100,10)]
        assert db.execute("SELECT count(*) FROM project_delivery_archives").fetchone()==(0,)
    print("No delivery/status/archive/workload change; only explicit test-fixture race injections.")
