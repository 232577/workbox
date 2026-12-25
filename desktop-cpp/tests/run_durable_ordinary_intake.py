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
two = len(sys.argv)==3 and sys.argv[2]=="--two-materials"
two_fixture_only = len(sys.argv)==2 and sys.argv[1]=="--two-fixture-only"
exe = pathlib.Path(sys.argv[1]).resolve(strict=True) if len(sys.argv) > 1 and not two_fixture_only else None
if len(sys.argv)>2 and not two: raise SystemExit("unknown native durable test mode")
if not __debug__: raise RuntimeError("fixture assertions must not be disabled")
with tempfile.TemporaryDirectory(prefix="cpp-intake-fixture-", dir=pathlib.Path.cwd()) as folder:
    root = pathlib.Path(folder).resolve()
    incoming = root / "incoming"
    incoming.mkdir()
    (root/"incoming-redrop").mkdir()
    (root/"incoming-conflict").mkdir()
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
    redrop=root/"incoming-redrop"/source.name
    redrop.write_bytes(original)
    (incoming/"late-event.docx").write_bytes(original)
    if two or two_fixture_only: (incoming/"Änonyme.docx").write_bytes(original)
    late_event_source=root/"incoming-redrop"/"late-event.docx"
    late_event_source.write_bytes(original)
    # Legitimate same-byte drop can have a different source mtime.
    import os
    os.utime(redrop,ns=(source.stat().st_atime_ns,source.stat().st_mtime_ns-2_000_000_000))
    conflict=root/"incoming-conflict"/source.name
    with ZipFile(source,"r") as sample, ZipFile(conflict,"w",ZIP_DEFLATED) as package:
        for name in sample.namelist():
            payload=sample.read(name)
            if name=="word/document.xml":
                payload=payload.replace(b"Anonymous receipt fixture",b"Distinct content conflict")
            package.writestr(name,payload)
    conflict_bytes=conflict.read_bytes()
    conflict_digest=hashlib.sha256(conflict_bytes).hexdigest()
    assert conflict_digest!=digest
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
        for n in range(1, 22):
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
        db.execute("INSERT INTO wb_cpp_intake_fixture_scope VALUES(1,'anonymous-copy-redrop-v2',?,'fixture-material',1,7,1)",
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
    elif two:
        tracked=(source,redrop,conflict,long_source,incoming/"Änonyme.docx",late_event_source)
        proofs={p:(hashlib.sha256(p.read_bytes()).hexdigest(),p.stat().st_size,p.stat().st_mtime_ns) for p in tracked}
        for mode in ("two-exercise","two-replay"):
            if mode=="two-replay": frozen=hashlib.sha256((root/"fixture.sqlite").read_bytes()).digest()
            subprocess.run([str(exe),mode,digest,str(len(original)),long_digest,str(len(long_original)),conflict_digest,str(len(conflict_bytes))],
                           cwd=root,check=True,timeout=80)
        assert hashlib.sha256((root/"fixture.sqlite").read_bytes()).digest()==frozen
        with contextlib.closing(sqlite3.connect(root/"fixture.sqlite")) as db:
            assert db.execute("PRAGMA integrity_check").fetchone()==("ok",)
            assert not db.execute("PRAGMA foreign_key_check").fetchall()
            files=db.execute("SELECT id,project_id,filename,size,sha256,path,source_path,mtime_ns FROM work_files ORDER BY id").fetchall()
            assert [(i,p,n) for i,p,n,*_ in files]==[(1,1,source.name),(2,1,long_source.name),(3,1,"Änonyme.docx"),
                (4,7,source.name),(5,16,source.name),(6,17,source.name),(7,18,source.name),(8,19,source.name)]
            for _,pid,name,n,digest_,path,src,mtime in files:
                target=work/f"WB-{pid}"/name;origin=incoming/name
                assert str(target)==path and str(origin)==src
                assert (digest_,n,mtime)==proofs[origin]
                if pid!=17: assert target.read_bytes()==origin.read_bytes()
                if pid!=19: assert target.stat().st_mtime_ns==mtime
            events=db.execute("SELECT project_id,work_file_id,status FROM file_intake_events ORDER BY id").fetchall()
            assert events==[(1,1,"copied"),(1,2,"copied"),(1,3,"copied"),(1,1,"duplicate"),(1,2,"duplicate"),
                (7,4,"copied"),(16,5,"copied"),(17,6,"copied"),(18,7,"copied"),(19,8,"copied")]
            assert db.execute("SELECT project_id,phase FROM wb_cpp_ordinary_intake_ops WHERE phase!='committed' ORDER BY project_id").fetchall()==[
                (7,"prepared"),(16,"reserved"),(17,"reserved"),(18,"reserved"),(19,"reserved")]
            assert db.execute("SELECT file_id,event_id FROM wb_cpp_ordinary_intake_ops WHERE phase='committed' ORDER BY event_id").fetchall()==[
                (f,i) for i,(_,f,_) in enumerate(events,1)]
            for table in ("delivery_events","original_site_deliveries","document_version_commits","work_file_supersessions","zips"):
                assert db.execute(f"SELECT count(*) FROM {table}").fetchone()==(0,)
            assert db.execute("SELECT count(*) FROM projects").fetchone()==(21,)
        assert (work/"WB-7"/long_source.name).read_bytes()==long_original # real rename, unregistered on purpose
        for pid in (16,17,18,19): assert not (work/f"WB-{pid}"/long_source.name).exists()
        corrupt=bytearray(original);corrupt[-1]^=1
        assert (work/"WB-17"/source.name).read_bytes()==bytes(corrupt)
        assert pathlib.Path(str(work/"WB-19"/source.name)+":late_sibling").read_bytes()==b"late"
        for path,proof in proofs.items():
            assert (hashlib.sha256(path.read_bytes()).hexdigest(),path.stat().st_size,path.stat().st_mtime_ns)==proof
        print("actual three independent Word anchors, first/second duplicate, late fault, scope and restart checks passed")
    else:
        for mode in ("exercise", "replay"):
            subprocess.run([str(exe),mode,digest,str(len(original)),long_digest,str(len(long_original)),conflict_digest,str(len(conflict_bytes))],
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
            corrupt=bytearray(original); corrupt[-1]^=1
            assert (work/"WB-17"/source.name).read_bytes()==bytes(corrupt)
            assert (work/"WB-18"/source.name).read_bytes()==original
            assert (work/"WB-19"/source.name).read_bytes()==original
            assert pathlib.Path(str(work/"WB-19"/source.name)+":external").read_bytes()==b"keep"
            assert redrop.read_bytes()==original and conflict.read_bytes()==conflict_bytes
            assert (work/"WB-20"/source.name).read_bytes()==original
            assert pathlib.Path(str(work/"WB-20"/source.name)+":during_hash").read_bytes()==b"late"
            late_event_target=work/"WB-21"/late_event_source.name
            assert late_event_target.read_bytes()==late_event_source.read_bytes()==original
            assert pathlib.Path(str(late_event_source)+":after_event").read_bytes()==b"late"
            assert pathlib.Path(str(late_event_target)+":after_event").read_bytes()==b"late"
            files=db.execute("SELECT id,project_id,path,source_path,filename,size,sha256,mtime_ns FROM work_files ORDER BY id").fetchall()
            assert [row[:2] for row in files]==[(1,1),(2,12),(3,15),(4,14),(5,17),(6,18),(7,19),(8,20),(9,21)]
            for fid,pid,path,source_path,filename,size,sha,mtime in files:
                original_source=long_source if pid in (14,15) else (incoming/"late-event.docx" if pid==21 else source)
                baseline=long_original if pid in (14,15) else original
                assert path==str(work/f"WB-{pid}"/original_source.name)
                assert source_path==str(original_source) and filename==original_source.name
                assert (size,sha)==(len(baseline),hashlib.sha256(baseline).hexdigest())
                if pid not in (19,20,21): # rejected named stream mutations can alter mtime
                    assert mtime==pathlib.Path(path).stat().st_mtime_ns
            assert db.execute("""SELECT id,status,project_id,work_file_id,manual,source_path FROM file_intake_events
                ORDER BY id""").fetchall()==[
                (1,"copied",1,1,1,str(source)),(2,"copied",12,2,1,str(source)),
                (3,"copied",15,3,1,str(long_source)),(4,"copied",14,4,1,str(long_source)),
                (5,"duplicate",1,1,1,str(redrop)),(6,"copied",17,5,1,str(source)),
                (7,"copied",18,6,1,str(source)),(8,"copied",19,7,1,str(source)),
                (9,"copied",20,8,1,str(source)),(10,"duplicate",14,4,1,str(long_source)),
                (11,"copied",21,9,1,str(incoming/"late-event.docx"))]
            assert db.execute("SELECT project_id,phase,kind,file_id,event_id FROM wb_cpp_ordinary_intake_ops ORDER BY project_id,kind,op_id").fetchall()==[
                (1,"committed","copied",1,1),(1,"committed","duplicate",1,5),(2,"prepared","copied",None,None),
                (3,"prepared","copied",None,None),(4,"prepared","copied",None,None),(6,"reserved","copied",None,None),
                (11,"prepared","copied",None,None),(12,"committed","copied",2,2),(13,"prepared","copied",None,None),
                (14,"committed","copied",4,4),(14,"committed","duplicate",4,10),
                (15,"committed","copied",3,3),(15,"reserved","duplicate",None,None),(16,"reserved","copied",None,None),
                (17,"committed","copied",5,6),(17,"reserved","duplicate",None,None),
                (18,"committed","copied",6,7),(18,"reserved","duplicate",None,None),
                (19,"committed","copied",7,8),(19,"reserved","duplicate",None,None),
                (20,"committed","copied",8,9),(20,"reserved","duplicate",None,None),
                (21,"committed","copied",9,11),(21,"prepared","duplicate",None,None)]
            assert db.execute("SELECT id FROM projects WHERE status='待交付' ORDER BY id").fetchall() == [
                (1,),(12,),(14,),(15,),(17,),(18,),(19,),(20,),(21,)]
            for table in ("delivery_events","original_site_deliveries","document_version_commits","work_file_supersessions",
                          "managed_copy_births","managed_copy_release_items","zips"):
                assert db.execute(f"SELECT count(*) FROM {table}").fetchone() == (0,), table
            assert db.execute("SELECT count(*) FROM projects").fetchone() == (21,)
            assert (work / "WB-2" / source.name).read_bytes() == b"unowned sentinel"
            assert (work / "WB-3" / source.name).read_bytes() == original
            assert (work / "WB-11" / source.name).read_bytes() == original
            assert (work / "WB-13" / source.name).read_bytes() == original
            assert not list((work/"WB-4").iterdir())
            assert not list((work/"WB-6").iterdir())
            assert not list(work.rglob("~$workbox-intake-*.partial")) # specifically these successful cleanup fixtures
        print("durable fixture: actual copied/duplicate receipt, identity/bytes/ADS, rollback and two-connection checks passed")
