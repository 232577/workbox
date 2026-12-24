"""Isolated malformed and valid merge graph contract for real ProjectStore."""
from contextlib import closing
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import sqlite3
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from workbox.projects.database import SCHEMA

def fixture(db, n, edges, *, custom=False, no_view=False, legacy=False, orphan=False, self_loop=False):
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("PRAGMA foreign_keys=ON")
        conn.executescript(SCHEMA)
        # Explicitly malformed anonymous file only, never adjust a real library.
        if custom:
            conn.execute("PRAGMA foreign_keys=OFF")
            conn.executescript("""DROP TABLE project_merges;
                CREATE TABLE project_merges(source_id INTEGER,target_id,operation_id TEXT,snapshot_json TEXT,
                    created_at TEXT DEFAULT '2026-01-01T00:00:00Z');
                CREATE INDEX fixture_merge_source ON project_merges(source_id);""")
        if orphan:
            conn.execute("PRAGMA foreign_keys=OFF")
        if self_loop:
            conn.execute("PRAGMA ignore_check_constraints=ON")
        if no_view:
            conn.executescript("DROP VIEW original_site_active_projects; DROP VIEW project_canonical;")
        if legacy:
            conn.execute("PRAGMA user_version=0")
        fixed="2026-01-01T00:00:00Z"
        with conn:
            conn.executemany("INSERT INTO batches(id,name,created_at) VALUES(?,?,?)",
                [(i,f"匿名批次{i}",fixed) for i in range(1,n+1)])
            conn.executemany("INSERT INTO messages(id,batch_id,raw_text,created_at) VALUES(?,?,?,?)",
                [(i,i,f"匿名收件{i}",fixed) for i in range(1,n+1)])
            conn.executemany("INSERT INTO projects(id,message_id,batch_id,name,status,created_at,updated_at) VALUES(?,?,?,?,?,?,?)",
                [(i,i,i,f"匿名项目{i}","待开发",fixed,fixed) for i in range(1,n+1)])
            conn.executemany("""INSERT INTO original_site_bindings(account_username,task_id,project_id,title,revision,stage,source_batch_id)
                VALUES(?,?,?,?,?,?,?)""",[("anonymous",str(i),i,f"匿名项目{i}","r1","进行中",str(i)) for i in (1,n)])
            conn.executemany("INSERT INTO project_merges(source_id,target_id,operation_id,snapshot_json,created_at) VALUES(?,?,?,?,?)",
                [(a,b,f"qa-{i}","{}",fixed) for i,(a,b) in enumerate(edges)])
        # Integrity/foreign key checks can pass even with a true 2-cycle.
        if not custom and not orphan and not self_loop:
            assert conn.execute("PRAGMA quick_check").fetchall()==[("ok",)]
            assert conn.execute("PRAGMA foreign_key_check").fetchall()==[]
        return ",".join(str(row[0]) for row in conn.execute(
            "SELECT p.id FROM projects p WHERE NOT EXISTS(SELECT 1 FROM project_merges m WHERE m.source_id=p.id) ORDER BY p.id"))

def bounded_run(executable, db, expected):
    before=sha256(db.read_bytes()).hexdigest()
    def cap():
        if sys.platform.startswith("linux"):
            import resource
            resource.setrlimit(resource.RLIMIT_AS,(512*1024*1024,512*1024*1024))
            resource.setrlimit(resource.RLIMIT_CPU,(10,12))
            resource.setrlimit(resource.RLIMIT_CORE,(0,0))
    proc=subprocess.run([str(executable),str(db),expected],capture_output=True,timeout=20,
                        preexec_fn=cap if sys.platform.startswith("linux") else None)
    assert sha256(db.read_bytes()).hexdigest()==before,db.name
    assert not any(Path(str(db)+suffix).exists() for suffix in ("-wal","-shm","-journal"))
    assert proc.returncode==0,(db.name,proc.returncode,proc.stderr.decode(errors="replace"),proc.stdout.decode(errors="replace"))
    return proc.stdout.decode(errors="strict")

def main(executable, old=None):
    cases = [
        ("clean", 4, [], {}),
        ("valid-chain", 4, [(1,2),(2,3)], {}),
        ("legacy-v0", 4, [(1,2),(2,3)], {"legacy":True}),
        ("long-valid-chain", 385, [(i,i+1) for i in range(1,384)], {}),
        ("disconnected-orphan-cycle", 4, [(99,100),(100,99)], {"orphan":True}),
        ("dangling-tail", 4, [(1,99)], {"orphan":True}),
        ("legacy-no-canonical-view", 4, [(1,2),(2,1)], {"no_view":True,"legacy":True}),
        ("duplicate-branch-convergence", 4, [(1,2),(1,2),(1,3),(2,4),(3,4)], {"custom":True}),
        ("null-and-unresolved-target", 4, [(None,1),(1,None),(2,"3oops"),(3,1)], {"custom":True}),
        ("unknown-unmatched-text-is-not-ID", 4, [(1,"2oops"),(2,1)], {"custom":True}),
        ("disconnected-unknown-source",4,[("unknown-source",None)],{"custom":True}),
        ("reachable-unsupported-source",4,[(1,"unknown-source"),("unknown-source",2)],
         {"custom":True,"invalid_source":True}),
        ("cycle-two", 4, [(1,2),(2,1)], {"reject":True}),
        ("cycle-three", 4, [(1,2),(2,3),(3,1)], {"reject":True}),
        ("self-cycle", 4, [(1,1)], {"self_loop":True,"reject":True}),
        ("reachable-orphan-cycle", 4, [(1,99),(99,100),(100,99)], {"orphan":True,"reject":True}),
        ("duplicate-branch-cycle", 4, [(1,3),(1,2),(2,1)], {"custom":True,"reject":True}),
        ("numeric-text-real-SQL-edge", 4, [(1,"2"),(2,1)], {"custom":True,"reject":True}),
    ]
    with TemporaryDirectory(prefix="workbox-merge-cycle-") as directory:
        root=Path(directory)
        for name,n,edges,opts in cases:
            options=opts.copy();reject=options.pop("reject",False);invalid=options.pop("invalid_source",False)
            path=root/(name+".sqlite")
            expected=fixture(path,n,edges,**options)
            if reject: expected="cycle"
            elif invalid: expected="invalid-source"
            result=bounded_run(executable,path,expected)
            if old and not (reject or invalid):
                # Independent actual baseline projection byte equality, only
                # noncyclic cases. Never intentionally re-hang the old process.
                before=bounded_run(old,path,expected)
                assert [s for s in result.splitlines() if s.startswith(("P:","COUNTS"))]==[
                    s for s in before.splitlines() if s.startswith(("P:","COUNTS"))],name
            print(name, result.splitlines()[-1], "sha256="+sha256(path.read_bytes()).hexdigest())
        print(f"PASS {len(cases)}/{len(cases)} actual native cases; original projections matched={bool(old)}; immutable source bytes/sidecars checked")

if __name__=="__main__":
    main(Path(sys.argv[1]).resolve(strict=True),
         Path(sys.argv[2]).resolve(strict=True) if len(sys.argv)>2 else None)
