"""Actual isolated workspace files + exact source SQLite schema. No content reads by native app."""
import ast
from pathlib import Path
from tempfile import TemporaryDirectory
from contextlib import closing
from hashlib import sha256
import json,os,sqlite3,subprocess,sys
if not __debug__:
    raise RuntimeError("Optimized Python would skip fixture checks")
if len(sys.argv)!=2:raise SystemExit("native material check executable required")
exe=Path(sys.argv[1]).resolve(strict=True)
tests=Path(__file__).resolve().parent
repo=tests.parents[1]
def literal(path,var):
    tree=ast.parse(path.read_text("utf-8"))
    values=[ast.literal_eval(n.value) for n in tree.body if isinstance(n,ast.Assign)
            and any(isinstance(t,ast.Name) and t.id==var for t in n.targets)]
    assert len(values)==1 and isinstance(values[0],str)
    return values[0]
def rule(i,family,keyword,count=1):
    return dict(id=i,label=i,family=family,count=count,keywords=keyword)
with TemporaryDirectory(prefix="cpp-material-check-fixture-") as folder:
    root=Path(folder).resolve();(root/"settings").mkdir();work=root/"work";work.mkdir()
    source=root/"fixture.sqlite"
    names={1:"匿名材料甲",2:"匿名材料甲",3:"匿名归属冲突",4:"匿名目录缺失",5:"匿名损坏规则",6:"匿名可收齐",7:"匿名外账号",8:"匿名路径异常",9:"匿名复杂子目录"}
    rules={1:[rule("a","word","说明书",2),rule("b","pdf","说明书")],
           3:[rule("a","word",""),rule("b","word","说明书")],
           4:[rule("a","word","说明书")],6:[rule("a","word","软件名称 API 说明书"),rule("b","pdf","{software} 说明书")],
           8:[rule("a","word","说明书")],9:[rule("a","word","说明书")]}
    with closing(sqlite3.connect(source)) as db:
        db.executescript((tests/"native_intake_python_5c4e2897.sql").read_text("utf-8"))
        db.executescript(literal(repo/"workbox/storage/workspace_manager.py","SCHEMA"))
        db.executescript(literal(repo/"workbox/desktop/desktop_service.py","EXTENSIONS"))
        db.executescript(literal(repo/"workbox/storage/document_versions.py","SCHEMA"))
        db.executescript(literal(repo/"workbox/storage/delivery_archive.py","SCHEMA"))
        db.executescript("""CREATE TABLE wb_cpp_material_check_fixture_scope(singleton INTEGER PRIMARY KEY CHECK(singleton=1),
           kind TEXT NOT NULL, root TEXT NOT NULL, complete INTEGER NOT NULL);
        """)
        db.execute("INSERT INTO wb_cpp_material_check_fixture_scope VALUES(1,'anonymous-material-check-v1',?,1)",(str(root),))
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("INSERT INTO batches(id,name) VALUES(1,'匿名批次')")
        db.execute("INSERT INTO messages(id,batch_id,raw_text) VALUES(1,1,'anonymous')")
        for n,title in names.items():
            db.execute("INSERT INTO projects(id,message_id,batch_id,name,status) VALUES(?,1,1,?,?)",
                (n,title,"开发中" if n==2 else "待开发"))
            directory=work/f"WB-{n}"
            if n!=4:directory.mkdir()
            db.execute("INSERT INTO project_workspaces VALUES(?,?,?,1)",(n,str(directory),str(work)))
            if n in rules:db.execute("INSERT INTO desktop_settings VALUES(?,?)",(f"material_check_v1:{n}",json.dumps(dict(schema=1,rules=rules[n]),ensure_ascii=False)))
        db.execute("INSERT INTO desktop_settings VALUES('material_check_v1:5','broken-json')")
        db.execute("INSERT INTO original_site_bindings(account_username,task_id,project_id,title,revision,stage) VALUES('fixture-other','t-7',7,?,'r1','待制作')",(names[7],))
        for n,basenames in {1:["说明书.docx","说明书.pdf","旧说明书.docx","材料归档.zip"],2:["说明书.docx"],3:["说明书.docx"],5:["说明书.docx"],6:["匿名可收齐_ＡＰＩ_说明书.DOC","匿名可收齐-说明书.PDF"],7:["private-file.docx"],8:["说明书.docx"]}.items():
            for basename in basenames:
                (work/f"WB-{n}"/basename).write_bytes(b"anonymous fixture "+basename.encode())
        def register(pid,id,basename,exists=True):
            file=work/f"WB-{pid}"/basename
            data=file.read_bytes() if exists else b"missing fixture"
            db.execute("INSERT INTO work_files(id,project_id,source_path,path,filename,size,sha256,mtime_ns) VALUES(?,?,?,?,?,?,?,?)",
                (id,pid,str(file),str(file),basename,len(data),sha256(data).hexdigest(),file.stat().st_mtime_ns if exists else 1))
        register(1,11,"说明书.docx");register(1,12,"缺失说明书.docx",False);register(1,13,"旧说明书.docx")
        register(7,71,"private-file.docx")
        db.execute("INSERT INTO document_version_commits VALUES('history-1',1)")
        db.execute("INSERT INTO document_history_roots(id,path,volume_device,directory_inode) VALUES(1,?,1,'fixture')",(str(root/"history"),))
        db.execute("INSERT INTO work_file_supersessions(old_file_id,new_file_id,operation_id,history_root_id,relative_path) VALUES(13,11,'history-1',1,'旧说明书.docx')")
        z=work/"WB-1"/"材料归档.zip";b=z.read_bytes()
        db.execute("INSERT INTO zips(id,project_id,path,filename,size,sha256,mtime_ns) VALUES(1,1,?,?,?,?,?)",(str(z),z.name,len(b),sha256(b).hexdigest(),z.stat().st_mtime_ns))
        # Hard link is a portable same-file alias and must not be counted twice or trusted.
        os.link(work/"WB-7"/"private-file.docx",work/"WB-8"/"异常链接.docx")
        if os.name!="nt":(work/"WB-8"/"符号链接.docx").symlink_to(work/"WB-7"/"private-file.docx")
        (work/"WB-9"/"nested").mkdir()
        (work/"WB-9"/"nested"/"说明书.docx").write_bytes(b"anonymous nested")
        db.commit();assert db.execute("PRAGMA integrity_check").fetchone()==("ok",)
        assert not db.execute("PRAGMA foreign_key_check").fetchall()
    before=sha256(source.read_bytes()).digest()
    files={str(p.relative_to(root)):sha256(p.read_bytes()).digest() for p in work.rglob("*") if p.is_file()}
    env=os.environ.copy();env["QT_QPA_PLATFORM"]="offscreen"
    done=subprocess.run([str(exe),str(root)],cwd=root,env=env,timeout=70,capture_output=True,text=True,encoding="utf-8",errors="replace")
    assert done.returncode==0,done.stdout+done.stderr
    assert "actual ordinary Qt material check verified" in done.stdout
    assert sha256(source.read_bytes()).digest()==before
    assert files=={str(p.relative_to(root)):sha256(p.read_bytes()).digest() for p in work.rglob("*") if p.is_file()}
    print(done.stdout.strip()+"; anonymous source DB and files byte-identical")
