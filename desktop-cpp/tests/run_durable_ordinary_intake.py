"""Exact v12/22 Python schema, anonymous actual DOCX + native/reopen checks."""
import contextlib
import hashlib
import pathlib
import sqlite3
import subprocess
import sys
import tempfile
from zipfile import ZipFile, ZIP_DEFLATED, ZIP_STORED

HERE = pathlib.Path(__file__).resolve().parent
exe = pathlib.Path(sys.argv[1]).resolve(strict=True) if len(sys.argv) > 1 else None
with tempfile.TemporaryDirectory(prefix="cpp-intake-fixture-", dir=pathlib.Path.cwd()) as folder:
    root = pathlib.Path(folder).resolve()
    incoming = root / "incoming"
    incoming.mkdir()
    work = root / "work"
    work.mkdir()
    source = incoming / "anonymous.docx"
    # Actual Word OOXML package, a one-paragraph anonymous fixture. No user docs.
    with ZipFile(source, "w", ZIP_DEFLATED) as package:
        package.writestr("[Content_Types].xml", '''<?xml version="1.0" encoding="UTF-8"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
<Default Extension="xml" ContentType="application/xml"/>
<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
</Types>''')
        package.writestr("_rels/.rels", '''<?xml version="1.0" encoding="UTF-8"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
</Relationships>''')
        package.writestr("word/document.xml", '''<?xml version="1.0" encoding="UTF-8"?>
<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
<w:body><w:p><w:r><w:t>Anonymous receipt fixture</w:t></w:r></w:p></w:body></w:document>''')
    original = source.read_bytes()
    digest = hashlib.sha256(original).hexdigest()
    long_source = incoming / "long-copy.docx"
    with ZipFile(source,"r") as sample, ZipFile(long_source,"w",ZIP_STORED) as package:
        for name in sample.namelist():
            payload=sample.read(name)
            if name=="word/document.xml":
                payload=payload.replace(b"Anonymous receipt fixture",b"Anonymous long receipt fixture " * 10000)
            package.writestr(name,payload)
    long_original=long_source.read_bytes()
    assert len(long_original)>2*65536
    long_digest=hashlib.sha256(long_original).hexdigest()
    with contextlib.closing(sqlite3.connect(root / "fixture.sqlite")) as db:
        db.execute("PRAGMA foreign_keys=ON")
        db.executescript((HERE / "native_intake_python_5c4e2897.sql").read_text(encoding="utf-8"))
        db.executescript((HERE / "native_intake_fixture_journal.sql").read_text(encoding="utf-8"))
        db.execute("INSERT INTO batches(id,name) VALUES(1,'anonymous batch')")
        db.execute("INSERT INTO messages(id,batch_id,raw_text) VALUES(1,1,'anonymous batch')")
        for n in range(1, 17):
            project = work / f"WB-{n}"
            project.mkdir()
            title = f"fixture project {n}"
            db.execute("INSERT INTO projects(id,message_id,batch_id,name) VALUES(?,1,1,?)", (n,title))
            db.execute("INSERT INTO project_workspaces(project_id,path,group_path,batch_id) VALUES(?,?,?,1)",
                       (n,str(project),str(work)))
            db.execute("""INSERT INTO original_site_bindings(account_username,task_id,project_id,title,revision,stage,available)
                        VALUES('fixture-material',?,?,?,'r1',?,?)""",
                       (f"task-{n}",n,title,"材料完成" if n==5 else "待制作",int(n!=5)))
        db.execute("INSERT INTO project_deletions(project_id) VALUES(8)")
        db.execute("INSERT INTO project_details(project_id,archived_at) VALUES(9,'2026-01-01T00:00:00Z')")
        db.execute("INSERT INTO project_change_blocks(project_id,operation_id,reason) VALUES(10,'fixture-block','fixture')")
        db.execute("INSERT INTO wb_cpp_intake_fixture_scope VALUES(1,'anonymous-first-copy-v1',?,'fixture-material',1,7,1)",
                   (str(root),))
        db.executescript("""
CREATE TRIGGER fixture_fail_event BEFORE INSERT ON file_intake_events WHEN NEW.project_id IN (3,13)
BEGIN SELECT RAISE(ABORT,'anonymous write fault'); END;
CREATE TRIGGER fixture_stale_session AFTER UPDATE OF phase ON wb_cpp_ordinary_intake_ops
WHEN NEW.project_id=4 AND NEW.phase='prepared'
BEGIN UPDATE wb_cpp_intake_fixture_scope SET generation=2 WHERE singleton=1; END;
CREATE TRIGGER fixture_ignore_status BEFORE UPDATE OF status ON projects
WHEN NEW.id=11 BEGIN SELECT RAISE(IGNORE); END;
""")
        db.commit()
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
    (work / "WB-2" / source.name).write_bytes(b"unowned sentinel")
    # No executable argument: SQL-only preflight for schema authoring, not C++ test.
    if exe is None:
        print("anonymous real-schema DDL and fixture preflight only")
    else:
        for mode in ("exercise", "replay"):
            subprocess.run([str(exe),mode,digest,str(len(original)),long_digest,str(len(long_original))],
                           cwd=root,check=True,timeout=50)
        with contextlib.closing(sqlite3.connect(root / "fixture.sqlite")) as db:
            assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
            assert db.execute("PRAGMA foreign_key_check").fetchall() == []
            final = work / "WB-1" / source.name
            assert final.read_bytes() == original == source.read_bytes()
            late = work / "WB-12" / source.name
            assert late.read_bytes() == original
            outer=work/"WB-14"/long_source.name
            inner=work/"WB-15"/long_source.name
            assert outer.read_bytes()==inner.read_bytes()==long_source.read_bytes()==long_original
            assert not list((work/"WB-16").iterdir())
            assert db.execute("SELECT project_id,path,source_path,filename,size,sha256,mtime_ns FROM work_files ORDER BY id").fetchall() == [
                (1,str(final),str(source),source.name,len(original),digest,final.stat().st_mtime_ns),
                (12,str(late),str(source),source.name,len(original),digest,late.stat().st_mtime_ns),
                (15,str(inner),str(long_source),long_source.name,len(long_original),long_digest,inner.stat().st_mtime_ns),
                (14,str(outer),str(long_source),long_source.name,len(long_original),long_digest,outer.stat().st_mtime_ns)]
            assert db.execute("SELECT status,project_id,work_file_id,manual,target_path,sha256 FROM file_intake_events ORDER BY id").fetchall() == [
                ("copied",1,1,1,str(final),digest),("copied",12,2,1,str(late),digest),
                ("copied",15,3,1,str(inner),long_digest),("copied",14,4,1,str(outer),long_digest)]
            assert db.execute("SELECT project_id,phase,file_id,event_id FROM wb_cpp_ordinary_intake_ops ORDER BY project_id").fetchall() == [
                (1,"committed",1,1),(2,"prepared",None,None),(3,"prepared",None,None),(4,"prepared",None,None),
                (6,"reserved",None,None),(11,"prepared",None,None),(12,"committed",2,2),(13,"prepared",None,None),
                (14,"committed",4,4),(15,"committed",3,3),(16,"reserved",None,None)]
            assert db.execute("SELECT id FROM projects WHERE status='待交付' ORDER BY id").fetchall() == [(1,), (12,), (14,), (15,)]
            for table in ("delivery_events","original_site_deliveries","document_version_commits","work_file_supersessions",
                          "managed_copy_births","managed_copy_release_items","zips"):
                assert db.execute(f"SELECT count(*) FROM {table}").fetchone() == (0,), table
            assert db.execute("SELECT count(*) FROM projects").fetchone() == (16,)
            assert (work / "WB-2" / source.name).read_bytes() == b"unowned sentinel"
            assert (work / "WB-3" / source.name).read_bytes() == original
            assert (work / "WB-11" / source.name).read_bytes() == original
            assert (work / "WB-13" / source.name).read_bytes() == original
            assert not list((work/"WB-4").iterdir())
            assert not list((work/"WB-6").iterdir())
            assert not list(work.rglob("~$workbox-intake-*.partial")) # specifically these successful cleanup fixtures
        print("durable fixture: two-process receipt, rollback, real-copy two-connection concurrency checks passed")
