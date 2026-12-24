"""Exercise the actual C++ listing SQL against its frozen 42b91e95 contract.

SQLite VM progress calls are a deterministic work proxy, not OS timing or
native Qt performance. No real project DB, Qt, or native file I/O is used.
"""
from contextlib import closing
from pathlib import Path
import ast
import re
import sqlite3
import unittest

from startup_perf_fixture_driver import seed


ROOT = Path(__file__).resolve().parents[2]
ORIGINAL = """
    WITH RECURSIVE
    search(term) AS (SELECT lower(?)),
    intake_members(batch_id, project_id) AS (
        SELECT batch_id, id FROM projects
        UNION
        SELECT im.batch_id, pm.target_id
        FROM intake_members im JOIN project_merges pm ON pm.source_id=im.project_id
    ),
    intake_totals(batch_id, total) AS (
        SELECT im.batch_id, COUNT(*)
        FROM intake_members im JOIN projects valid ON valid.id=im.project_id
        WHERE NOT EXISTS (SELECT 1 FROM project_merges pm WHERE pm.source_id=valid.id)
          AND NOT EXISTS (SELECT 1 FROM project_deletions gone
                          WHERE gone.project_id=valid.id AND gone.deleted_at IS NOT NULL)
        GROUP BY im.batch_id
    )
    SELECT p.id, p.name, p.status, p.urgent, d.due_date, b.name, pb.project_id IS NOT NULL,
           COALESCE(bt.total, 0), b.id, p.created_at, substr(d.notes,1,121)
    FROM projects p JOIN batches b ON b.id=p.batch_id
    LEFT JOIN intake_totals bt ON bt.batch_id=b.id
    LEFT JOIN project_details d ON d.project_id=p.id
    LEFT JOIN project_deletions x ON x.project_id=p.id
    LEFT JOIN project_change_blocks pb ON pb.project_id=p.id
    CROSS JOIN search
    WHERE (d.archived_at IS NOT NULL) = ? AND x.deleted_at IS NULL
        AND NOT EXISTS (SELECT 1 FROM project_merges pm WHERE pm.source_id=p.id)
        AND (search.term=''
            OR instr(lower(p.name),search.term)>0
            OR instr(lower(b.name),search.term)>0
            OR instr(lower(COALESCE(d.notes,'')),search.term)>0
            OR EXISTS (SELECT 1 FROM zips z JOIN zip_project_links l ON l.zip_id=z.id
                       WHERE l.project_id=p.id AND instr(lower(z.filename),search.term)>0))
    ORDER BY p.urgent DESC, d.due_date IS NULL, d.due_date ASC, p.id DESC
"""


def actual_sql():
    source = (ROOT / "desktop-cpp/src/project_store.cpp").read_text(encoding="utf-8")
    matches = re.findall(r'constexpr const char\* listingSql = R"sql\((.*?)\)sql";', source, re.S)
    if len(matches) != 1:
        raise AssertionError("Cannot locate one actual project listing SQL literal")
    return matches[0]


def literal(path, name):
    tree = ast.parse((ROOT / path).read_text(encoding="utf-8"))
    values = [ast.literal_eval(node.value) for node in tree.body if isinstance(node, ast.Assign)
              and any(isinstance(t, ast.Name) and t.id == name for t in node.targets)]
    if len(values) != 1 or not isinstance(values[0], str):
        raise AssertionError("Missing schema literal")
    return values[0]


def query(conn, sql, params):
    calls = 0

    def progress():
        nonlocal calls
        calls += 1
        return 1 if calls > 500_000 else 0  # fail instead of hanging on a broken recursive cycle

    conn.set_progress_handler(progress, 100)
    try:
        rows = conn.execute(sql, params).fetchall()
    finally:
        conn.set_progress_handler(None, 0)
    return rows, calls


class ListingSparseTotalsTests(unittest.TestCase):
    def assertSame(self, conn, search="", archived=0):
        baseline, old_calls = query(conn, ORIGINAL, (search, archived))
        current, new_calls = query(conn, actual_sql(), (search, archived))
        self.assertEqual(current, baseline)
        return current, old_calls, new_calls

    def test_sparse_one_merge_requires_less_sqlite_work(self):
        # Same production schema and P0 seed routine, including its archived,
        # deleted and merged rows. Do not remove the merge to make a fast path win.
        schemas = (literal("workbox/projects/database.py", "SCHEMA"),
                   literal("workbox/desktop/desktop_service.py", "EXTENSIONS"))
        with closing(sqlite3.connect(":memory:")) as conn:
            seed(conn, schemas, 5000)
            self.assertEqual(conn.execute("SELECT count(*) FROM project_merges").fetchone(), (1,))
            rows, old_calls, new_calls = self.assertSame(conn)
            self.assertEqual(len(rows), 5000)
            # Not a wall-clock assertion: exact queries, same SQLite connection,
            # same data. Require fewer VM progress intervals (100 ops each).
            self.assertLess(new_calls, old_calls)

    def test_legacy_and_corrupt_merge_graph_preserve_full_rows(self):
        # Projection-only schema intentionally permits historical holes, cycles,
        # orphan links and NULL batches/deletion markers. It does not execute
        # the separate production canonical view (which has different semantics).
        with closing(sqlite3.connect(":memory:")) as conn:
            conn.executescript("""
                CREATE TABLE batches(id INTEGER PRIMARY KEY,name TEXT);
                CREATE TABLE projects(id INTEGER PRIMARY KEY,batch_id INTEGER,name TEXT,status TEXT,
                    urgent INTEGER,created_at TEXT);
                CREATE TABLE project_details(project_id INTEGER PRIMARY KEY,notes TEXT,due_date TEXT,archived_at TEXT);
                CREATE TABLE project_merges(source_id INTEGER PRIMARY KEY,target_id INTEGER);
                CREATE TABLE project_deletions(project_id INTEGER PRIMARY KEY,deleted_at TEXT);
                CREATE TABLE project_change_blocks(project_id INTEGER PRIMARY KEY);
                CREATE TABLE zips(id INTEGER PRIMARY KEY,filename TEXT);
                CREATE TABLE zip_project_links(zip_id INTEGER,project_id INTEGER);
            """)
            conn.executemany("INSERT INTO batches VALUES (?,?)", [(i, "Same batch") for i in range(1,6)])
            assignments = [1,1,2,2,3,3,1,4,4,3,3,None,2,4,2,3,4,5,5,3]
            statuses = ("待开发", "开发中", "待交付", "已交付")
            conn.executemany("INSERT INTO projects VALUES (?,?,?,?,?,?)", [
                (i, batch, f"Anonymous {i}%", statuses[i % 4], i % 2, "2026-01-01")
                for i,batch in enumerate(assignments,1)])
            conn.executemany("INSERT INTO project_merges VALUES (?,?)", [
                (2,1),(3,2),(4,1),(5,4),(8,9),(9,8),(10,999),(999,1),
                (11,888),(12,1),(15,14),(17,17),(18,6),(20,7)])
            conn.executemany("INSERT INTO project_deletions VALUES (?,?)", [(7,"deleted"),(16,None)])
            conn.executemany("INSERT INTO project_details VALUES (?,?,?,?)", [
                (1,"Review Note","2026-01-02",None),(6,"Archived",None,"2026-01-03")])
            conn.execute("INSERT INTO project_change_blocks VALUES (13)")
            conn.execute("INSERT INTO zips VALUES (1,'sample.zip')")
            conn.execute("INSERT INTO zip_project_links VALUES (1,19)")
            for search in ("", "Anonymous", "%", "review NOTE", "sample.ZIP", "Same batch", "absent"):
                for archived in (0,1):
                    with self.subTest(search=search, archived=archived):
                        self.assertSame(conn, search, archived)
            rows, _, _ = self.assertSame(conn)
            # Explicit semantic anchor: same-source convergences deduplicate,
            # separate batch memberships survive, removed terminal rows vanish.
            self.assertEqual({r[0]:r[7] for r in rows}, {1:1,13:3,14:1,16:3,19:2})
            self.assertEqual({r[0]:r[7] for r in self.assertSame(conn, archived=1)[0]}, {6:3})
            # Same connection, changed state: no stale cache of quantities.
            conn.execute("UPDATE project_deletions SET deleted_at=NULL WHERE project_id=7")
            self.assertEqual({r[0]:r[7] for r in self.assertSame(conn)[0]}, {1:2,7:2,13:3,14:1,16:4,19:2})
            conn.execute("DELETE FROM project_merges")
            self.assertSame(conn)


if __name__ == "__main__":
    unittest.main(verbosity=2)
