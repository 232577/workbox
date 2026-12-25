"""Isolated exact-schema Qt intake harness. Actual Qt events, not Explorer gestures."""
import contextlib
import hashlib
import os
import pathlib
import sqlite3
import subprocess
import sys
import tempfile
from zipfile import ZipFile, ZIP_STORED

HERE=pathlib.Path(__file__).resolve().parent
if not __debug__:
    raise RuntimeError("Optimized Python would skip assertions in the Qt harness")
if len(sys.argv)!=2:
    raise SystemExit("Usage: run_anonymous_qt_word_drop.py <native-executable> OR --fixture-only")
exe=None if sys.argv[1]=="--fixture-only" else pathlib.Path(sys.argv[1]).resolve(strict=True)
with tempfile.TemporaryDirectory(prefix="cpp-intake-fixture-",dir=pathlib.Path.cwd()) as folder:
    root=pathlib.Path(folder).resolve()
    incoming=root/"incoming";incoming.mkdir()
    work=root/"work";work.mkdir()
    (incoming/"压测材料.docx").mkdir() # reject actual directory despite filename suffix
    names={1:"压测材料",2:"同名材料",3:"同名材料",4:"同名材料",5:"过期材料",6:"无权项目",
           7:"回执恢复",8:"独立材料",9:"候选集合变动",10:"别名候选",11:"原样替换",12:"内容变更",
           13:"取消材料",14:"后台换号",15:"关闭界面",16:"退出排空",17:"并行外层",18:"并行内层",
           19:"3.24脉匿名项目",20:"24脉匿名项目",21:"3.24千瓦匿名项目",22:"3.24独立编号",23:"3.24轮次材料",24:"24轮次材料"}
    sources={}
    for title in dict.fromkeys(names.values()):
        name=("压测材料(1)" if title=="压测材料" else title)+".docx"
        path=incoming/name
        text="Anonymous Word material "*(12000 if title in ("压测材料","取消材料","后台换号","关闭界面","退出排空","并行外层","并行内层") else 10)
        with ZipFile(path,"w",ZIP_STORED) as doc:
            doc.writestr("[Content_Types].xml",'''<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
<Default Extension="xml" ContentType="application/xml"/>
<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
</Types>''')
            doc.writestr("_rels/.rels",'''<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
</Relationships>''')
            doc.writestr("word/document.xml",f'''<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
<w:body><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:body></w:document>''')
        sources[path.name]=hashlib.sha256(path.read_bytes()).hexdigest()
    ordinal_src=incoming/"24脉匿名项目(1).docx"
    ordinal_src.write_bytes((incoming/"24脉匿名项目.docx").read_bytes())
    sources[ordinal_src.name]=hashlib.sha256(ordinal_src.read_bytes()).hexdigest()
    ordinal_only=incoming/"24独立编号.docx"
    ordinal_only.write_bytes((incoming/"3.24独立编号.docx").read_bytes())
    sources[ordinal_only.name]=hashlib.sha256(ordinal_only.read_bytes()).hexdigest()
    (root/"incoming-redrop").mkdir()
    (root/"incoming-redrop"/"回执恢复.docx").write_bytes((incoming/"回执恢复.docx").read_bytes())
    (incoming/"unsupported.zip").write_bytes(b"unsupported")
    dbpath=root/"fixture.sqlite"
    with contextlib.closing(sqlite3.connect(dbpath)) as db:
        db.execute("PRAGMA foreign_keys=ON")
        for schema in ("native_intake_python_5c4e2897.sql","native_intake_fixture_journal.sql"):
            db.executescript((HERE/schema).read_text(encoding="utf-8"))
        db.execute("INSERT INTO batches(id,name) VALUES(1,'anonymous board')")
        db.execute("INSERT INTO messages(id,batch_id,raw_text) VALUES(1,1,'anonymous board')")
        for n,title in names.items():
            directory=work/f"WB-{n}";directory.mkdir()
            db.execute("INSERT INTO projects(id,message_id,batch_id,name) VALUES(?,1,1,?)",(n,title))
            db.execute("INSERT INTO project_workspaces VALUES(?,?,?,1)",(n,str(directory),str(work)))
            db.execute("""INSERT INTO original_site_bindings(account_username,task_id,project_id,title,revision,stage)
                VALUES(?,?,?,?,'r1','待制作')""",
                ("foreign-only" if n in (4,6) else "fixture-material",f"task-{n}",n,title))
        db.execute("UPDATE original_site_bindings SET round=2,source_intake_alias='24轮次材料' WHERE project_id=23")
        db.execute("INSERT INTO wb_cpp_intake_fixture_scope VALUES(1,'anonymous-copy-redrop-v2',?,'fixture-material',1,7,1)",(str(root),))
        db.commit()
        assert db.execute("PRAGMA integrity_check").fetchone()==("ok",)
        assert not db.execute("PRAGMA foreign_key_check").fetchall()
    if exe is None:
        print("anonymous exact-schema Qt fixture creation only")
    else:
        env=os.environ.copy()
        env["QT_QPA_PLATFORM"]="offscreen"
        subprocess.run([str(exe)],cwd=root,env=env,check=True,timeout=100)
        with contextlib.closing(sqlite3.connect(dbpath)) as db:
            assert db.execute("PRAGMA integrity_check").fetchone()==("ok",)
            assert not db.execute("PRAGMA foreign_key_check").fetchall()
            files=db.execute("SELECT id,project_id,filename,size,sha256,source_path,path,mtime_ns FROM work_files ORDER BY id").fetchall()
            assert [f[:3] for f in files]==[(1,1,"压测材料(1).docx"),(2,3,"同名材料.docx"),(3,7,"回执恢复.docx"),(4,8,"独立材料.docx"),
                (5,18,"并行内层.docx"),(6,17,"并行外层.docx"),(7,19,"24脉匿名项目(1).docx")]
            for fid,pid,name,size,sha,original,path,mtime in files:
                src=incoming/name;dst=work/f"WB-{pid}"/name
                assert str(src)==original and str(dst)==path
                assert src.read_bytes()==dst.read_bytes()
                assert (size,sha,mtime)==(src.stat().st_size,sources[name],dst.stat().st_mtime_ns)
            assert db.execute("SELECT status,project_id,work_file_id,manual FROM file_intake_events ORDER BY id").fetchall()==[
                ("copied",1,1,1),("duplicate",1,1,1),("copied",3,2,1),("copied",7,3,1),("copied",8,4,1),
                ("copied",18,5,1),("copied",17,6,1),("copied",19,7,1),("duplicate",19,7,1)]
            assert db.execute("SELECT project_id,kind,phase,file_id,event_id FROM wb_cpp_ordinary_intake_ops WHERE phase='committed' ORDER BY event_id").fetchall()==[
                (1,"copied","committed",1,1),(1,"duplicate","committed",1,2),(3,"copied","committed",2,3),
                (7,"copied","committed",3,4),(8,"copied","committed",4,5),
                (18,"copied","committed",5,6),(17,"copied","committed",6,7),(19,"copied","committed",7,8),(19,"duplicate","committed",7,9)]
            assert db.execute("SELECT project_id,phase FROM wb_cpp_ordinary_intake_ops WHERE phase!='committed' ORDER BY project_id").fetchall()==[
                (13,"reserved"),(14,"reserved"),(15,"reserved"),(16,"reserved"),(20,"reserved")]
            assert db.execute("SELECT id FROM projects WHERE status='待交付' ORDER BY id").fetchall()==[(1,),(3,),(7,),(8,),(17,),(18,),(19,)]
            assert db.execute("SELECT count(*) FROM projects").fetchone()==(24,)
            for table in ("delivery_events","original_site_deliveries","document_version_commits","zips"):
                assert db.execute(f"SELECT count(*) FROM {table}").fetchone()==(0,)
            for n in (2,4,5,6,9,10,11,12,13,14,15,16,20,21,22,23,24):assert not list((work/f"WB-{n}").iterdir())
            assert not list(work.rglob("~$workbox-intake-*.partial"))
        for name,digest in sources.items():
            if name=="内容变更.docx":
                assert hashlib.sha256((incoming/"内容变更.saved").read_bytes()).hexdigest()==digest
                assert (incoming/name).stat().st_size==(incoming/"内容变更.saved").stat().st_size
                assert hashlib.sha256((incoming/name).read_bytes()).hexdigest()!=digest
            else:
                assert hashlib.sha256((incoming/name).read_bytes()).hexdigest()==digest
        assert (incoming/"原样替换.saved").read_bytes()==(incoming/"原样替换.docx").read_bytes()
        assert (root/"incoming-redrop"/"回执恢复.docx").read_bytes()==(incoming/"回执恢复.docx").read_bytes()
        print("real native Qt drop/receipt fixture verified; no project creation or website writes")
