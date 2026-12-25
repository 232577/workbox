"""Only the same actual native board in a disposable exact-schema fixture."""
import contextlib
import hashlib
import os
import pathlib
import sqlite3
import stat
import subprocess
import sys
import tempfile
from zipfile import ZipFile, ZIP_STORED

HERE=pathlib.Path(__file__).resolve().parent
# Review directory can point at the exact same frozen fixture SQL without
# copying the source tree. The committed native runner uses only HERE.
SCHEMAS=HERE if (HERE/"native_intake_python_5c4e2897.sql").is_file() else HERE.parents[2]/"desktop-cpp/tests"
if not __debug__:
    raise RuntimeError("Optimized Python would skip fixture assertions")
picker_cycle=len(sys.argv)==3 and sys.argv[2]=="--picker-cycle"
folder_cycle=len(sys.argv)==3 and sys.argv[2]=="--folder-cycle"
folder_fixture_only=len(sys.argv)==2 and sys.argv[1]=="--folder-fixture-only"
material_cycle=len(sys.argv)==3 and sys.argv[2]=="--material-cycle"
material_fixture_only=len(sys.argv)==2 and sys.argv[1]=="--material-fixture-only"
annotation_cycle=len(sys.argv)==3 and sys.argv[2]=="--annotation-cycle"
annotation_fixture_only=len(sys.argv)==2 and sys.argv[1]=="--annotation-fixture-only"
two_cycle=len(sys.argv)==3 and sys.argv[2]=="--two-cycle"
two_fixture_only=len(sys.argv)==2 and sys.argv[1]=="--two-fixture-only"
if len(sys.argv)!=2 and not (picker_cycle or folder_cycle or material_cycle or annotation_cycle or two_cycle):
    raise SystemExit("Usage: run_anonymous_word_board.py <native-exe> OR --fixture-only")
exe=None if sys.argv[1] in ("--fixture-only","--folder-fixture-only","--material-fixture-only","--annotation-fixture-only","--two-fixture-only") else pathlib.Path(sys.argv[1]).resolve(strict=True)
with tempfile.TemporaryDirectory(prefix="cpp-intake-fixture-",dir=pathlib.Path.cwd()) as folder:
    root=pathlib.Path(folder).resolve()
    incoming=root/"incoming";incoming.mkdir()
    work=root/"work";work.mkdir()
    (root/"settings").mkdir()
    (incoming/"folder.docx").mkdir()
    (incoming/"unsupported.zip").write_bytes(b"unsupported")
    titles={1:"长材料",2:"同名材料",3:"同名材料",4:"外部项目",5:"换号材料",6:"待查回执",7:"未收件",8:"同名材料",10:"并行甲材料",11:"并行乙材料"}
    if material_cycle or material_fixture_only or annotation_cycle or annotation_fixture_only:
        # For this cycle two same-name IDs are visible in the same account.
        # Foreign namesakes are explicitly tested by the projection fixture;
        # keep the separate foreign full-spelling refusal below in this GUI.
        titles[8]="外部另项目"
        titles.update({12:"长材料_操作手册",13:"版本系统 V1.0",14:"版本系统 V2.0",15:"版本系统 V1.0（2）",16:"未收件_申请书"})
    if annotation_cycle or annotation_fixture_only:
        titles.update({17:"长材料_移动端",18:"未收件_移动端",19:"长材料_客户备注"})
    if two_cycle or two_fixture_only:
        # Two visible same-name IDs; keep foreign namesake as a separate task.
        titles[8]="外部另项目"
    sources={}
    for title in dict.fromkeys(titles.values()):
        src=incoming/(("长材料(1)" if title=="长材料" else title)+".docx")
        text="Anonymous Word material "*(12000 if title in ("长材料","换号材料") else 10)
        with ZipFile(src,"w",ZIP_STORED) as doc:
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
        sources[src.name]=(hashlib.sha256(src.read_bytes()).hexdigest(),src.stat().st_size,src.stat().st_mtime_ns)
    ack_source=incoming/"24回执序号.docx"
    ack_source.write_bytes((incoming/"外部项目.docx").read_bytes())
    sources[ack_source.name]=(hashlib.sha256(ack_source.read_bytes()).hexdigest(),ack_source.stat().st_size,ack_source.stat().st_mtime_ns)
    if material_cycle or material_fixture_only:
        for name,original in {
            "长材料_操作手册(1).docx":"长材料_操作手册.docx",
            "版本系统 V1.0_操作手册(1).docx":"版本系统 V1.0.docx",
            "版本系统 V1.0（2）_申请表（1）.docx":"版本系统 V1.0（2）.docx",
            "同名材料_用户手册.docx":"同名材料.docx"}.items():
            dest=incoming/name;dest.write_bytes((incoming/original).read_bytes())
            sources[dest.name]=(hashlib.sha256(dest.read_bytes()).hexdigest(),dest.stat().st_size,dest.stat().st_mtime_ns)
    if annotation_cycle or annotation_fixture_only:
        for name,original in {
            "长材料_移动端_任意附注.docx":"长材料_移动端.docx",
            "版本系统 V1.0_备注_代码（C#+Python）_v2.0 (2).docx":"版本系统 V1.0.docx",
            "版本系统 V2.0＿全角下划线.docx":"版本系统 V2.0.docx",
            "版本系统 V1.0（2）_客户备注.docx":"版本系统 V1.0（2）.docx",
            "未收件_移动端_客户备注.docx":"未收件_移动端.docx",
            "未收件_申请书_随意附注.docx":"未收件_申请书.docx",
            "同名材料_任意附注.docx":"同名材料.docx"}.items():
            dest=incoming/name;dest.write_bytes((incoming/original).read_bytes())
            sources[dest.name]=(hashlib.sha256(dest.read_bytes()).hexdigest(),dest.stat().st_size,dest.stat().st_mtime_ns)
    if two_cycle or two_fixture_only:
        first=incoming/"同名材料.docx"
        second=incoming/"同名材料_用户手册.docx"
        third=incoming/"同名材料_申请表.docx"
        with ZipFile(first,"r") as reference,ZipFile(second,"w",ZIP_STORED) as doc:
            for name in reference.namelist():
                data=reference.read(name)
                if name=="word/document.xml":data=data.replace(b"Anonymous Word material ",b"Second independent manual ")
                doc.writestr(name,data)
        third.write_bytes(first.read_bytes())
        assert second.read_bytes()!=first.read_bytes()==third.read_bytes()
        for material in (second,third):
            sources[material.name]=(hashlib.sha256(material.read_bytes()).hexdigest(),material.stat().st_size,material.stat().st_mtime_ns)
    folder_sources={}
    if folder_cycle or folder_fixture_only:
        folders=root/"incoming-folders";folders.mkdir()
        cases={"同名材料":["同名材料.docx"],"长材料":["同名材料.docx"],
               "换号材料":["换号材料.docx","second.docx"],
               "待查回执":["待查回执.docx","unsupported.zip"],"未收件":["未收件.docx"],
               "外部项目":["外部项目.docx"]}
        for name,members in cases.items():
            directory=folders/name;directory.mkdir()
            for member in members:
                source=incoming/(member if member!="second.docx" else "换号材料.docx")
                dest=directory/member;dest.write_bytes(source.read_bytes())
                folder_sources[dest]=(hashlib.sha256(dest.read_bytes()).hexdigest(),dest.stat().st_size,dest.stat().st_mtime_ns)
        (folders/"未收件"/"nested").mkdir()
        # Actual directory-level Windows junction, pointing only into this
        # disposable fixture. The native scanner must refuse the root itself.
        alternate=root/"alternate-input";alternate.mkdir()
        alternate_word=alternate/"同名材料.docx"
        alternate_word.write_bytes((incoming/"同名材料.docx").read_bytes())
        folder_sources[alternate_word]=(hashlib.sha256(alternate_word.read_bytes()).hexdigest(),
                                         alternate_word.stat().st_size,alternate_word.stat().st_mtime_ns)
        link=folders/"链接目录"
        if os.name=="nt":
            subprocess.run(["cmd.exe","/d","/c","mklink","/J",str(link),str(alternate)],check=True)
            assert link.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT
        else:
            link.symlink_to(alternate,target_is_directory=True)
            assert link.is_symlink()
    dbfile=root/"fixture.sqlite"
    schema=("native_intake_python_5c4e2897.sql","native_intake_fixture_journal.sql")
    with contextlib.closing(sqlite3.connect(dbfile)) as db:
        db.execute("PRAGMA foreign_keys=ON")
        for filename in schema:
            db.executescript((SCHEMAS/filename).read_text(encoding="utf-8"))
        db.execute("INSERT INTO batches(id,name) VALUES(1,'anonymous native same board')")
        db.execute("INSERT INTO messages(id,batch_id,raw_text) VALUES(1,1,'anonymous native same board')")
        for n,title in titles.items():
            directory=work/f"WB-{n}";directory.mkdir()
            db.execute("INSERT INTO projects(id,message_id,batch_id,name) VALUES(?,1,1,?)",(n,title))
            db.execute("INSERT INTO project_workspaces VALUES(?,?,?,1)",(n,str(directory),str(work)))
            db.execute("""INSERT INTO original_site_bindings(account_username,task_id,project_id,title,revision,stage)
                VALUES(?,?,?,?,'r1','待制作')""",("fixture-other" if n in (4,8,16,18) else "fixture-concurrent" if n in (10,11) else "fixture-material",f"task-{n}",n,title))
        db.execute("INSERT INTO project_details(project_id,notes) VALUES(1,'anonymous old account notes')")
        db.execute("INSERT INTO wb_cpp_intake_fixture_scope VALUES(1,'anonymous-copy-redrop-v2',?,'fixture-material',1,7,1)",(str(root),))
        db.commit()
        assert db.execute("PRAGMA integrity_check").fetchone()==("ok",)
        assert not db.execute("PRAGMA foreign_key_check").fetchall()
    if two_cycle:
        assert exe is not None
        env=os.environ.copy();env["QT_QPA_PLATFORM"]="offscreen"
        subprocess.run([str(exe),"--two-write"],cwd=root,env=env,check=True,timeout=100)
        before=hashlib.sha256(dbfile.read_bytes()).digest()
        subprocess.run([str(exe),"--two-reopen"],cwd=root,env=env,check=True,timeout=35)
        assert hashlib.sha256(dbfile.read_bytes()).digest()==before
        with contextlib.closing(sqlite3.connect(dbfile)) as db:
            assert db.execute("PRAGMA integrity_check").fetchone()==("ok",)
            assert not db.execute("PRAGMA foreign_key_check").fetchall()
            expected=[first,second,third]
            files=db.execute("SELECT id,project_id,filename,source_path,path,size,sha256,mtime_ns FROM work_files ORDER BY id").fetchall()
            assert len(files)==3
            for index,(row,source) in enumerate(zip(files,expected),1):
                target=work/"WB-3"/source.name
                assert row[:5]==(index,3,source.name,str(source),str(target))
                assert row[5:]==(sources[source.name][1],sources[source.name][0],sources[source.name][2])
                assert target.read_bytes()==source.read_bytes() and target.stat().st_mtime_ns==sources[source.name][2]
            assert db.execute("SELECT project_id,work_file_id,status FROM file_intake_events ORDER BY id").fetchall()==[
                (3,1,"copied"),(3,2,"copied"),(3,3,"copied"),(3,1,"duplicate"),(3,2,"duplicate")]
            assert db.execute("SELECT project_id,file_id,event_id,phase FROM wb_cpp_ordinary_intake_ops ORDER BY event_id").fetchall()==[
                (3,1,1,"committed"),(3,2,2,"committed"),(3,3,3,"committed"),(3,1,4,"committed"),(3,2,5,"committed")]
            for table in ("delivery_events","original_site_deliveries","document_version_commits","work_file_supersessions","zips"):
                assert db.execute(f"SELECT count(*) FROM {table}").fetchone()==(0,)
        for name,proof in sources.items():
            src=incoming/name
            assert (hashlib.sha256(src.read_bytes()).hexdigest(),src.stat().st_size,src.stat().st_mtime_ns)==proof
        assert sorted(p.relative_to(work).as_posix() for p in work.rglob("*") if p.is_file())==sorted("WB-3/"+p.name for p in expected)
        print("actual ordinary Qt stable-ID sequential multi-material copy, lost receipt recovery, duplicate and independent reopen verified")
    elif picker_cycle or folder_cycle or material_cycle or annotation_cycle:
        if exe is None: raise SystemExit("picker cycle requires the native executable")
        env=os.environ.copy();env["QT_QPA_PLATFORM"]="offscreen"
        kind="annotation" if annotation_cycle else "material" if material_cycle else "folder" if folder_cycle else "picker"
        subprocess.run([str(exe),f"--{kind}-write"],cwd=root,env=env,check=True,timeout=75 if annotation_cycle else 55 if folder_cycle or material_cycle else 40)
        before=hashlib.sha256(dbfile.read_bytes()).digest()
        subprocess.run([str(exe),f"--{kind}-reopen"],cwd=root,env=env,check=True,timeout=35)
        assert hashlib.sha256(dbfile.read_bytes()).digest()==before
        with contextlib.closing(sqlite3.connect(dbfile)) as db:
            assert db.execute("PRAGMA integrity_check").fetchone()==("ok",)
            assert not db.execute("PRAGMA foreign_key_check").fetchall()
            expected_events=[(3,1,"copied"),(3,1,"duplicate")] if material_cycle or annotation_cycle else [(3,1,"copied")]
            expected_ops=[(3,1,1,"committed"),(3,1,2,"committed")] if material_cycle or annotation_cycle else [(3,1,1,"committed")]
            assert db.execute("SELECT project_id, work_file_id, status FROM file_intake_events ORDER BY id").fetchall()==expected_events
            assert db.execute("SELECT project_id,file_id,event_id,phase FROM wb_cpp_ordinary_intake_ops ORDER BY event_id").fetchall()==expected_ops
            basename="同名材料_任意附注.docx" if annotation_cycle else "同名材料_用户手册.docx" if material_cycle else "同名材料.docx"
            source=folders/"同名材料"/basename if folder_cycle else incoming/basename
            target=work/"WB-3"/basename
            assert db.execute("SELECT project_id,source_path,path FROM work_files").fetchall()==[(3,str(source),str(target))]
            assert source.read_bytes()==target.read_bytes()
            for table in ("delivery_events","original_site_deliveries"):
                assert db.execute(f"SELECT count(*) FROM {table}").fetchone()==(0,)
        for name,proof in sources.items():
            src=incoming/name
            assert (hashlib.sha256(src.read_bytes()).hexdigest(),src.stat().st_size,src.stat().st_mtime_ns)==proof
        for src,proof in folder_sources.items():
            assert (hashlib.sha256(src.read_bytes()).hexdigest(),src.stat().st_size,src.stat().st_mtime_ns)==proof
        assert not list(work.rglob("~$workbox-intake-*.partial"))
        assert [p.relative_to(work).as_posix() for p in work.rglob("*") if p.is_file()]==["WB-3/"+basename]
        print(f"single-Word {kind}, zero-write refusals, explicit ID, bytes and independent process readback verified")
    elif exe is None:
        print("native same-board "+("sequential multiple Word " if two_fixture_only else "open annotation " if annotation_fixture_only else "known material tail " if material_fixture_only else "single-word folder " if folder_fixture_only else "")+
              "exact-schema fixture creation only, not Qt execution")
    else:
        env=os.environ.copy();env["QT_QPA_PLATFORM"]="offscreen"
        subprocess.run([str(exe)],cwd=root,env=env,check=True,timeout=135)
        with contextlib.closing(sqlite3.connect(dbfile)) as db:
            assert db.execute("PRAGMA integrity_check").fetchone()==("ok",)
            assert not db.execute("PRAGMA foreign_key_check").fetchall()
            files=db.execute("SELECT id,project_id,filename,size,sha256,source_path,path,mtime_ns FROM work_files ORDER BY id").fetchall()
            assert [f[:3] for f in files]==[(1,1,"长材料(1).docx"),(2,3,"同名材料.docx"),(3,6,"待查回执.docx"),(4,7,"未收件.docx"),(5,10,"并行甲材料.docx"),(6,11,"并行乙材料.docx"),(7,8,"24回执序号.docx")]
            for _,pid,name,size,sha,original,target,mtime in files:
                src=incoming/name;dst=work/f"WB-{pid}"/name
                assert str(src)==original and str(dst)==target
                assert src.read_bytes()==dst.read_bytes()
                assert sources[name]==(sha,size,mtime)
                assert dst.stat().st_mtime_ns==mtime
            assert db.execute("SELECT status,project_id,work_file_id,manual FROM file_intake_events ORDER BY id").fetchall()==[
                ("copied",1,1,1),("duplicate",1,1,1),("copied",3,2,1),("copied",6,3,1),("copied",7,4,1),("copied",10,5,1),("copied",11,6,1),("duplicate",10,5,1),("duplicate",11,6,1),("copied",8,7,1)]
            assert db.execute("SELECT project_id,kind,phase,file_id,event_id FROM wb_cpp_ordinary_intake_ops WHERE phase='committed' ORDER BY event_id").fetchall()==[
                (1,"copied","committed",1,1),(1,"duplicate","committed",1,2),(3,"copied","committed",2,3),(6,"copied","committed",3,4),(7,"copied","committed",4,5),(10,"copied","committed",5,6),(11,"copied","committed",6,7),(10,"duplicate","committed",5,8),(11,"duplicate","committed",6,9),(8,"copied","committed",7,10)]
            assert db.execute("SELECT project_id,phase FROM wb_cpp_ordinary_intake_ops WHERE phase!='committed'").fetchall()==[(5,"reserved")]
            assert db.execute("SELECT id FROM projects WHERE status='待交付' ORDER BY id").fetchall()==[(1,),(3,),(6,),(7,),(8,),(10,),(11,)]
            assert db.execute("SELECT count(*) FROM projects").fetchone()==(11,) # one explicit read-isolation fault
            assert db.execute("SELECT account,generation,serial FROM wb_cpp_intake_fixture_scope").fetchall()==[("fixture-concurrent",10,22)]
            for table in ("delivery_events","original_site_deliveries","document_version_commits","zips"):
                assert db.execute(f"SELECT count(*) FROM {table}").fetchone()==(0,)
            for n in (2,4,5):assert not list((work/f"WB-{n}").iterdir())
            assert not list(work.rglob("~$workbox-intake-*.partial"))
        for filename,proof in sources.items():
            source=incoming/filename
            assert (hashlib.sha256(source.read_bytes()).hexdigest(),source.stat().st_size,source.stat().st_mtime_ns)==proof
        print("actual native board + durable SQL/physical material fixture verified; zero site delivery writes")
