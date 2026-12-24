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
        with closing(sqlite3.connect(current)) as c, closing(sqlite3.connect(older)) as o:
            c.backup(o)
            o.execute("DROP TABLE original_site_reworks")
        before = [hashlib.sha256(p.read_bytes()).digest() for p in (current, older)]
        subprocess.run([sys.argv[1], str(current), str(older)], check=True)
        assert before == [hashlib.sha256(p.read_bytes()).digest() for p in (current, older)]


if __name__ == "__main__":
    main()
