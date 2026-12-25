"""Disposable schema-extension fixture. No production paths, file intake, network or Qt."""
import hashlib
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from create_fixture import create_fixture


def main():
    with TemporaryDirectory(prefix="in03-readonly-") as tmp:
        root = Path(tmp)
        current, older = root / "current.db", root / "old.db"
        create_fixture(current)
        with closing(sqlite3.connect(current)) as c, c:
            # #146's Python schema may lack #195's comparison columns and rework history.
            cols = {r[1] for r in c.execute("PRAGMA table_info(original_site_bindings)")}
            if "source_copy_alias" not in cols:
                c.execute("ALTER TABLE original_site_bindings ADD COLUMN source_copy_alias TEXT")
            if "source_intake_alias" not in cols:
                c.execute("ALTER TABLE original_site_bindings ADD COLUMN source_intake_alias TEXT NOT NULL DEFAULT ''")
            c.execute("""CREATE TABLE IF NOT EXISTS original_site_reworks(
                old_id INTEGER PRIMARY KEY REFERENCES projects(id), new_id INTEGER NOT NULL UNIQUE REFERENCES projects(id),
                event_id INTEGER NOT NULL UNIQUE REFERENCES delivery_events(id), account TEXT NOT NULL, task_id TEXT NOT NULL,
                title TEXT NOT NULL, revision TEXT NOT NULL, observed TEXT NOT NULL,
                round_number INTEGER NOT NULL CHECK(round_number>=2), CHECK(old_id!=new_id), UNIQUE(account,task_id,round_number))""")
            names = [(101,"current"),(102,"current"),(103,"other-private"),(104,"also recorded"),
                     (105,"shadow"),(106,"shadow2"),(107,"merged root")]
            c.executemany("INSERT INTO projects(id,message_id,batch_id,name) VALUES (?,1,1,?)", names)
            c.execute("INSERT INTO project_merges(source_id,target_id,operation_id,snapshot_json) VALUES(107,106,'i-merge','{}')")
            c.executemany("INSERT INTO project_name_aliases(project_id,name,normalized_name,operation_id) VALUES(?,?,?,'i')",
                          [(101,"past-only","past-only"),(102,"prior spelling","prior spelling")])
            c.executemany("""INSERT INTO original_site_bindings(account_username,task_id,project_id,title,revision,stage)
                VALUES(?,?,?,?,?,'fixture')""", [("actor","t",102,"current","r7"),("other","foreign",103,"other-private","r2"),
                ("actor","x",105,"shadow","r2"),("actor","x2",106,"shadow2","r55"),("other","x3",107,"merged root","r1")])
            c.execute("INSERT INTO delivery_events(id,project_id,project_name,batch_name,kind,archive_path) VALUES(901,101,'current','fixture','legacy','anon')")
            c.execute("INSERT INTO original_site_reworks VALUES(101,102,901,'actor','t','current','r5','anon',2)")
            c.execute("INSERT INTO project_change_blocks VALUES (105,'i-block','r')")
            numbered = [
                (201,"3.24-pulse","ord-absent","a"),(202,"24-pulse","ord-absent","b"),
                (203,"3.24-confirmed","ord-known","a"),(204,"24-confirmed","ord-known","b"),
                (205,"3.24-decimal","ord-decimal","a"),
                (206,"4.25-hidden","ord-foreign","a"),(207,"25-hidden","ord-own","a"),
                (208,"３．26-wide","ord-wide","a"),(209,"26-wide","ord-wide","b"),
                (210,"3、27-marker","ord-marker","a"),(211,"27-marker","ord-marker","b"),
                (212,"24-bare","ord-bare","a"),(213,"4.25-history","ord-history","a"),
                (214,"25-history","ord-history","b"),(215,"3.24-only","ord-only","a"),
            ]
            for pid,title,actor,task_id in numbered:
                c.execute("INSERT INTO projects(id,message_id,batch_id,name) VALUES (?,1,1,?)",(pid,title))
                c.execute("""INSERT INTO original_site_bindings(account_username,task_id,project_id,title,revision,stage,source_intake_alias)
                    VALUES(?,?,?,?,?,'fixture',?)""",(actor,task_id,pid,title,"r1","24-confirmed" if pid==203 else ""))
            c.execute("UPDATE original_site_bindings SET round=2 WHERE project_id=213")
            # A real old title retained in immutable rework history, not in the
            # current observation. No numbered alias on the replacement task.
            for old_id,new_id,event,account,old_title,new_title in (
                (216,218,902,"ord-old","3.24-old-shadow","new-history-name"),
                (223,224,903,"ord-other-history","4.25-foreign-history","new-foreign-name"),
            ):
                for pid,title in ((old_id,old_title),(new_id,new_title)):
                    c.execute("INSERT INTO projects(id,message_id,batch_id,name) VALUES (?,1,1,?)",(pid,title))
                c.execute("""INSERT INTO original_site_bindings(account_username,task_id,project_id,title,revision,stage,round)
                    VALUES(?,'old-task',?,?,'r2','fixture',2)""",(account,new_id,new_title))
                c.execute("""INSERT INTO delivery_events(id,project_id,project_name,batch_name,kind,archive_path)
                    VALUES(?,?,?,'fixture','legacy','anon')""",(event,old_id,old_title))
                c.execute("""INSERT INTO original_site_reworks(old_id,new_id,event_id,account,task_id,title,revision,observed,round_number)
                    VALUES(?,?,?,?,'old-task',?,'r1','anon',2)""",(old_id,new_id,event,account,old_title))
            for pid,title,account,available in (
                (217,"24-old-shadow","ord-old",1),
                (219,"3.24-unavailable","ord-unavailable",0),
                (220,"24-unavailable","ord-unavailable",1),
                (225,"25-foreign-history","ord-own-history",1),
            ):
                c.execute("INSERT INTO projects(id,message_id,batch_id,name) VALUES (?,1,1,?)",(pid,title))
                c.execute("""INSERT INTO original_site_bindings(account_username,task_id,project_id,title,revision,stage,available)
                    VALUES(?,?,?,?,?,'fixture',?)""",(account,f"p{pid}",pid,title,"r1",available))
            for pid,title,actor,task,alias,copy_alias,round in (
                (226,"3.24-round-alias","ord-round-alias","a","24-round-alias",None,2),
                (227,"24-round-alias","ord-round-alias","b","",None,1),
                (228,"3.24-copy-only","ord-copy-only","a","","24-copy-only",1),
                (229,"24-copy-only","ord-copy-only","b","",None,1),
                (230,"3.24-local","ord-local-alias","a","",None,1),
                (231,"24-local","ord-local-alias","b","",None,1),
                (232,"3.24-Case","ord-case","a","",None,1),
                (233,"24-case","ord-case","b","",None,1),
                (234,"3.  24-space","ord-space","a","",None,1),
                (235,"24-space","ord-space","b","",None,1),
                (236,"24-account-fence","ord-fence","t","",None,1),
                (237,"24-budget","ord-superset","t","",None,1),
            ):
                c.execute("INSERT INTO projects(id,message_id,batch_id,name) VALUES (?,1,1,?)",(pid,title))
                c.execute("""INSERT INTO original_site_bindings(account_username,task_id,project_id,title,revision,stage,source_intake_alias,source_copy_alias,round)
                    VALUES(?,?,?,?,?,'fixture',?,?,?)""",(actor,task,pid,title,"r1",alias,copy_alias,round))
            c.execute("INSERT INTO project_name_aliases(project_id,name,normalized_name,operation_id) VALUES(230,'24-local','24-local','old-local')")
            for k in range(1,18):
                for pid,title,actor in ((700+k,f"{k}.24-account-fence","many-foreign"),(800+k,f"{k}x24-budget","ord-superset")):
                    c.execute("INSERT INTO projects(id,message_id,batch_id,name) VALUES (?,1,1,?)",(pid,title))
                    c.execute("""INSERT INTO original_site_bindings(account_username,task_id,project_id,title,revision,stage)
                        VALUES(?,?,?,?,?,'fixture')""",(actor,f"t{k}",pid,title,"r1"))
            for pid,title,actor,task,available in (
                (238,"3.24-Case","ord-hidden-case","a",0),(239,"24-case","ord-hidden-case","b",1),
                (241,"25-code","ord-hidden-space","b",1),
                (243,"3.24-Foreign","ord-foreign-norm","a",0),(244,"24-foreign","ord-own-norm","a",1),
                (245,"3.24-real","ord-decimal-norm","a",1),(246,"3.24-Real","ord-decimal-norm","b",0),
                (247,"３．２６－ＷＩＤＥ","ord-hidden-wide","a",0),(248,"26-wide","ord-hidden-wide","b",1),
                (9000,"large-literal","ord-large","current",1),
            ):
                c.execute("INSERT INTO projects(id,message_id,batch_id,name) VALUES (?,1,1,?)",(pid,title))
                c.execute("""INSERT INTO original_site_bindings(account_username,task_id,project_id,title,revision,stage,available)
                    VALUES(?,?,?,?,?,'fixture',?)""",(actor,task,pid,title,"r1",available))
            c.execute("INSERT INTO projects(id,message_id,batch_id,name) VALUES (240,1,1,'3.  25-code'),(242,1,1,'new-hidden-name')")
            c.execute("""INSERT INTO original_site_bindings(account_username,task_id,project_id,title,revision,stage,round)
                VALUES('ord-hidden-space','old-task',242,'new-hidden-name','r2','fixture',2)""")
            c.execute("""INSERT INTO delivery_events(id,project_id,project_name,batch_name,kind,archive_path)
                VALUES(904,240,'3.  25-code','fixture','legacy','anon')""")
            c.execute("""INSERT INTO original_site_reworks(old_id,new_id,event_id,account,task_id,title,revision,observed,round_number)
                VALUES(240,242,904,'ord-hidden-space','old-task','3.  25-code','r1','anon',2)""")
            for k in range(1100):
                pid=10000+k;title=f"3.24-unrelated-{k}"
                c.execute("INSERT INTO projects(id,message_id,batch_id,name) VALUES (?,1,1,?)",(pid,title))
                c.execute("""INSERT INTO original_site_bindings(account_username,task_id,project_id,title,revision,stage,available)
                    VALUES('ord-large',?,?,?,'r1','fixture',0)""",(f"t{k}",pid,title))
            # Both native bound cases use actual confirmed stored aliases; the
            # 17th cannot be silently truncated to an apparently complete 16.
            for limit,first in ((16,500),(17,600)):
                for k in range(1,limit+1):
                    pid=first+k;title=f"{k}.24-limit"
                    c.execute("INSERT INTO projects(id,message_id,batch_id,name) VALUES (?,1,1,?)",(pid,title))
                    c.execute("""INSERT INTO original_site_bindings(account_username,task_id,project_id,title,revision,stage,source_intake_alias)
                        VALUES(?,?,?,?,?,'fixture','24-limit')""",(f"ord-cap{limit}",f"t{k}",pid,title,"r1"))
        with closing(sqlite3.connect(current)) as c, closing(sqlite3.connect(older)) as o:
            c.backup(o)
            o.execute("DROP TABLE original_site_reworks")
        before = [hashlib.sha256(p.read_bytes()).digest() for p in (current, older)]
        subprocess.run([sys.argv[1], str(current), str(older)], check=True)
        assert before == [hashlib.sha256(p.read_bytes()).digest() for p in (current, older)]


if __name__ == "__main__":
    main()
