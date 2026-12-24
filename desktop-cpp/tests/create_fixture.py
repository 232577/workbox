"""Generate an anonymous, real WorkBox-schema database for the native prototype."""

import argparse
from contextlib import closing
from hashlib import sha256
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from workbox.projects.database import Database


def create_fixture(path: Path, extra_projects: int = 0) -> Database:
    with path.open("xb"):
        pass
    db = Database(path)
    with db.connect() as connection:
        connection.execute("INSERT INTO batches(id,name) VALUES (1,'Sample 测试批次')")
        connection.execute("INSERT INTO messages(id,batch_id,raw_text) VALUES (1,1,'匿名原型数据')")
        projects = [
            (1, "匿名测试_Alpha", "待开发", 0),
            (2, "匿名测试百分比%", "开发中", 1),
            (3, "匿名测试待交件", "待交付", 0),
            (4, "匿名测试已交件", "已交付", 0),
            (5, "匿名已归档", "待开发", 0),
            (6, "匿名已删除", "待开发", 0),
            (7, "匿名已合并", "待开发", 0),
            (8, "匿名等待恢复", "待开发", 0),
        ]
        states = ("待开发", "开发中", "待交付", "已交付")
        projects.extend(
            (number, f"匿名基准项目 {number:04}", states[number % 4], 0)
            for number in range(9, 9 + extra_projects)
        )
        connection.executemany(
            "INSERT INTO projects(id,message_id,batch_id,name,status,urgent) VALUES (?,1,1,?,?,?)",
            projects,
        )
        connection.execute("""INSERT INTO project_details(project_id,notes,due_date,archived_at) VALUES
            (1,'review note','2026-12-20',NULL),
            (3,'<b>fixture note</b>','2026-12-10',NULL),
            (5,'',NULL,'2026-11-01T00:00:00Z')""")
        connection.execute("""UPDATE projects SET created_at = CASE id
            WHEN 3 THEN '2026-11-08 16:00:00'
            WHEN 4 THEN '2026-02-30T01:00:00Z' END WHERE id IN (3, 4)""")
        connection.execute("INSERT INTO project_deletions(project_id) VALUES (6)")
        connection.execute("""INSERT INTO project_merges(source_id,target_id,operation_id,snapshot_json)
            VALUES (7,1,'prototype-merge','{}')""")
        connection.executemany("""INSERT INTO original_site_bindings
            (account_username,task_id,project_id,title,revision,stage) VALUES (?,?,?,?,?,?)""",
            [("fixture-merged", "207", 7, "匿名已合并", "fixture-r1", "进行中"),
             ("fixture-material", "202", 3, "匿名测试待交件", "fixture-r2", "进行中"),
             ("fixture-conflict", "204", 4, "匿名测试已交件", "fixture-r3", "已完成")])
        connection.execute("INSERT INTO site_task_project_links VALUES ('404',4)")
        connection.execute("""INSERT INTO project_change_blocks
            VALUES (8,'prototype-recovery','待恢复匿名目录')""")
        connection.executemany(
            """INSERT INTO zips(id,project_id,path,filename,size,sha256,mtime_ns)
               VALUES (?,4,?,'Fixture_SHARED.zip',1,?,0)""",
            [(1, "prototype-copy-a.zip", "a" * 64), (2, "prototype-copy-b.zip", "b" * 64)],
        )
        connection.execute("""UPDATE projects SET delivered_at='2026-11-01T01:00:00Z',
            delivered_zip_id=1 WHERE id=4""")
        connection.execute("""INSERT INTO delivery_events(project_id,project_name,batch_name,kind,zip_id,archive_path)
            VALUES (4,'匿名测试已交件','Sample 测试批次','manual-zip',1,'fixture-archive.zip')""")

    return db

def verify_round_trip(source: Path) -> None:
    """Compare native restart checkpoints with the existing Python status workflow."""
    expected = source.with_name("python-parity.db")
    with closing(sqlite3.connect(source)) as original, closing(sqlite3.connect(expected)) as copy:
        original.backup(copy)
    python_store = Database(expected)
    python_store.bulk_update_projects([1, 3], status="开发中", confirmed_delivered_ids=[])
    python_store.bulk_update_projects([1, 4], status="待交付", confirmed_delivered_ids=[4])

    # Compare the complete logical database, not file layout or the clock time
    # at which the two processes committed. Only the three edited rows differ in time.
    def snapshot(connection: sqlite3.Connection) -> list[str]:
        connection.execute("UPDATE projects SET updated_at=created_at WHERE id IN (1,3,4)")
        return list(connection.iterdump())

    for folder in ("native-trial-checkpoint", "native-trial-rollback"):
        checkpoint = source.parent / folder / "workbox-trial.db"
        # Use the production Python reader to reopen a disposable native save.
        if not checkpoint.is_file():
            raise AssertionError(f"Missing native checkpoint: {folder}")
        # Compare before the Python constructor can repair or migrate a missing object.
        with closing(sqlite3.connect(checkpoint)) as actual, closing(sqlite3.connect(expected)) as baseline:
            if actual.execute("PRAGMA user_version").fetchone() != baseline.execute("PRAGMA user_version").fetchone():
                raise AssertionError(f"Database version did not survive the native checkpoint: {folder}")
            if actual.execute("PRAGMA integrity_check").fetchall()[0][0] != "ok":
                raise AssertionError(f"Integrity check failed: {folder}")
            if actual.execute("PRAGMA foreign_key_check").fetchone() is not None:
                raise AssertionError(f"Foreign keys did not survive the native checkpoint: {folder}")
            # Normalize in independent in-memory copies; leave saved bytes intact.
            with closing(sqlite3.connect(":memory:")) as actual_memory, closing(
                sqlite3.connect(":memory:")
            ) as baseline_memory:
                actual.backup(actual_memory)
                baseline.backup(baseline_memory)
                if snapshot(actual_memory) != snapshot(baseline_memory):
                    raise AssertionError(f"Python and C++ disagree on the saved schema or rows: {folder}")
        with Database(checkpoint).connect() as reopened:
            if reopened.execute("SELECT status FROM projects WHERE id = 4").fetchone()[0] != "待交付":
                raise AssertionError(f"Python could not read the saved project status: {folder}")


def verify_archive_round_trip(source: Path) -> None:
    expected = source.with_name("python-archive-parity.db")
    with closing(sqlite3.connect(source)) as original, closing(sqlite3.connect(expected)) as backup:
        original.backup(backup)
    legacy = Database(expected)
    legacy.bulk_update_projects([2, 4, 5], archived=True)
    legacy.bulk_update_projects([4], archived=False)
    actual = source.parent / "native-trial-archive" / "workbox-trial.db"
    assert actual.is_file()
    dumps = []
    for file in (expected, actual):
        with closing(sqlite3.connect(file)) as on_disk, closing(sqlite3.connect(":memory:")) as transient:
            assert on_disk.execute("PRAGMA foreign_key_check").fetchone() is None
            on_disk.backup(transient)
            # Only the new archival timestamp differs between processes.
            transient.execute(
                "UPDATE project_details SET archived_at='normalized' "
                "WHERE project_id=2 AND archived_at IS NOT NULL"
            )
            dumps.append(list(transient.iterdump()))
    assert dumps[0] == dumps[1], "Archive/restore data or delivery history changed unexpectedly"


def run_test(executable: Path, extra_projects: int, verify_native_save: bool,
             verify_original_groups: bool = False) -> None:
    with TemporaryDirectory(prefix="workbox-cpp-") as folder:
        source = Path(folder) / "匿名项目.db"
        create_fixture(source, extra_projects)
        if verify_native_save:
            from workbox.storage.workspace_manager import SCHEMA as material_schema
            with closing(sqlite3.connect(source)) as db, db:
                db.executescript(material_schema)
        incompatible = Path(folder) / "incompatible.db"
        with closing(sqlite3.connect(incompatible)) as db:
            db.execute("PRAGMA user_version=1")
        legacy = Path(folder) / "legacy.db"
        with closing(sqlite3.connect(source)) as current, closing(sqlite3.connect(legacy)) as db:
            current.backup(db)
            db.execute("DROP VIEW original_site_active_projects")
        arguments = [str(executable), str(source), str(incompatible), str(legacy)]
        if verify_native_save:
            broken = source.with_name("broken-association.db")
            with closing(sqlite3.connect(source)) as original, closing(sqlite3.connect(broken)) as copy:
                original.backup(copy)
                copy.execute("PRAGMA foreign_keys=OFF")
                with copy:
                    copy.execute("UPDATE projects SET batch_id=912345 WHERE id=1")
                assert copy.execute("PRAGMA quick_check").fetchone()[0] == "ok"
                assert copy.execute("PRAGMA foreign_key_check").fetchone() is not None
            v0 = source.with_name("unversioned-readable.db")
            future = source.with_name("future-version.db")
            for db_path, version in ((v0, 0), (future, 2)):
                with closing(sqlite3.connect(source)) as original, closing(sqlite3.connect(db_path)) as copy:
                    original.backup(copy)
                    copy.execute(f"PRAGMA user_version={version}")
            ready_site = source.with_name("ready-site-binding.db")
            with closing(sqlite3.connect(source)) as original, closing(sqlite3.connect(ready_site)) as copy:
                original.backup(copy)
                with copy:
                    copy.execute("UPDATE original_site_bindings SET stage='待制作' WHERE task_id='202'")
                    copy.execute("UPDATE projects SET name=? WHERE id=8", ("新版字符\U0001e030",))
            arguments.extend(map(str, (broken, v0, future, ready_site)))
        before = sha256(source.read_bytes()).digest()
        guarded = {path: sha256(path.read_bytes()).digest() for path in (v0, future, ready_site)} if verify_native_save else {}
        subprocess.run(arguments, check=True)
        if any(sha256(path.read_bytes()).digest() != digest for path, digest in guarded.items()):
            raise AssertionError("The prototype modified a read-only compatibility fixture.")
        if sha256(source.read_bytes()).digest() != before:
            raise AssertionError("The prototype modified its input database.")
        if verify_native_save:
            verify_round_trip(source)
            verify_archive_round_trip(source)
            exercise_receipt_contract(executable, source.parent)
            exercise_website_completion(executable, source.parent)
            if sys.platform == "win32":
                exercise_merge_evidence(executable, source)
                if sys.platform == "win32":
                    exercise_merge_file_evidence(executable, source)
            exercise_export_codes(executable, source.parent)
            exercise_zip_preflight_contract(executable, source.parent)
        if verify_native_save or verify_original_groups:
            exercise_original_batch_contract(executable, source.parent)
        if verify_original_groups:
            exercise_created_date_range(executable, source.parent)
            exercise_site_board_scope(executable, source.parent)
            exercise_website_completion(executable, source.parent, board=True)
            exercise_site_board_refresh(executable, source.parent)
            exercise_urgency_contract(executable, source.parent)
            exercise_registered_materials(executable, source.parent)
            exercise_receipt_lane_contract(executable, source.parent)
            exercise_scrolled_lane_contract(executable, source.parent)
            exercise_collaboration_status_contract(executable, source.parent)
            stress = source.with_name("scroll-and-font-876.db")
            create_fixture(stress, 871)
            stress_before = sha256(stress.read_bytes()).digest()
            subprocess.run([str(executable), "--render-timing-contract", str(stress)], check=True)
            assert sha256(stress.read_bytes()).digest() == stress_before


def exercise_website_completion(executable: Path, folder: Path, *, board=False) -> None:
    source = folder / "website-completion.db"
    create_fixture(source, 6)
    before = sha256(source.read_bytes()).digest()
    if not board:
        subprocess.run([str(executable), "--website-completion-contract", str(source), "legacy"], check=True)
        assert sha256(source.read_bytes()).digest() == before
    with closing(sqlite3.connect(source)) as db, db:
        # The binding schema matches the released Python database.
        if "website_completed_revision" not in {
            col[1] for col in db.execute("PRAGMA table_info(original_site_bindings)")
        }:
            db.execute("ALTER TABLE original_site_bindings ADD COLUMN website_completed_revision TEXT NOT NULL DEFAULT ''")
        db.execute("DELETE FROM site_task_project_links WHERE project_id BETWEEN 2 AND 3")
        db.execute("DELETE FROM original_site_bindings WHERE project_id BETWEEN 2 AND 3")
        db.executemany("UPDATE projects SET name='same title',status='待开发' WHERE id=?", [(i,) for i in (2, 3, 9, 10, 11, 12)])
        db.executemany("""INSERT INTO original_site_bindings
            (account_username,task_id,project_id,title,revision,stage,website_completed_revision)
            VALUES (?,?,?,'same title','current',?,?)""", [
            ('fixture-complete', '202', 2, '材料完成', 'current'),
            ('fixture-complete', '203', 3, '待核对', 'current'),
            ('fixture-other', '202', 9, '材料完成', 'current'),
            ('fixture-complete', '204', 10, '材料完成', 'old'),
            ('fixture-complete', '205', 11, '材料完成', ''),
            ('fixture-complete', '206', 12, '材料完成', 'current'),
        ])
        db.execute("UPDATE original_site_bindings SET available=0 WHERE project_id IN (2,9)")
        db.execute("INSERT INTO site_task_project_links(task_id,project_id) VALUES('wrong-task',12)")
        if board:
            fields = {row[1] for row in db.execute("PRAGMA table_info(original_site_bindings)")}
            if "website_observed_at" not in fields:
                db.execute("ALTER TABLE original_site_bindings ADD COLUMN website_observed_at TEXT NOT NULL DEFAULT ''")
            if "source_copy_alias" not in fields:
                db.execute("ALTER TABLE original_site_bindings ADD COLUMN source_copy_alias TEXT")
            db.execute("UPDATE original_site_bindings SET website_completed_revision='' WHERE project_id=3")
    before = sha256(source.read_bytes()).digest()
    for _ in range(2):
        arguments = ["--website-completion-board", str(source)] if board else [
            "--website-completion-contract", str(source), "verified"]
        subprocess.run([str(executable), *arguments], check=True)
        assert sha256(source.read_bytes()).digest() == before
    if not board:
        with closing(sqlite3.connect(source)) as db, db:
            if "website_observed_at" not in {r[1] for r in db.execute("PRAGMA table_info(original_site_bindings)")}:
                db.execute("ALTER TABLE original_site_bindings ADD COLUMN website_observed_at TEXT NOT NULL DEFAULT ''")
            if "source_copy_alias" not in {r[1] for r in db.execute("PRAGMA table_info(original_site_bindings)")}:
                db.execute("ALTER TABLE original_site_bindings ADD COLUMN source_copy_alias TEXT")
            db.execute("UPDATE original_site_bindings SET stage='待制作',available=1,"
                       "website_completed_revision='',website_observed_at='2026-12-01T08:00:00.000000+00:00' WHERE project_id=2")
        before = sha256(source.read_bytes()).digest()
        first = folder / "observed-complete"
        second = folder / "observed-return"
        subprocess.run([str(executable), "--website-transition-contract", str(source), str(first), "complete"], check=True)
        completed = first / "workbox-trial.db"
        with closing(sqlite3.connect(completed)) as db:
            assert db.execute("""SELECT stage,available,website_completed_revision=revision,source_copy_alias
                                 FROM original_site_bindings WHERE project_id=2""").fetchone() == ("材料完成",0,1,"")
        subprocess.run([str(executable), "--website-transition-contract", str(completed), str(second), "return"], check=True)
        with closing(sqlite3.connect(second / "workbox-trial.db")) as db, closing(sqlite3.connect(source)) as baseline:
            assert db.execute("SELECT status FROM projects WHERE id=2").fetchone() == ("待开发",)
            assert db.execute("SELECT COUNT(*) FROM delivery_events WHERE project_id=2").fetchone() == (0,)
            assert db.execute("SELECT stage,available,website_completed_revision FROM original_site_bindings WHERE project_id=2"
                              ).fetchone() == ("预审退回",1,"")
            for query in ("SELECT * FROM original_site_bindings WHERE project_id<>2 ORDER BY project_id",
                          "SELECT * FROM projects ORDER BY id", "SELECT * FROM delivery_events ORDER BY id"):
                assert db.execute(query).fetchall() == baseline.execute(query).fetchall()
        assert sha256(source.read_bytes()).digest() == before


def exercise_created_date_range(executable: Path, folder: Path) -> None:
    source = folder / "added-dates.db"
    create_fixture(source)
    with closing(sqlite3.connect(source)) as db, db:
        db.executemany("UPDATE projects SET created_at=? WHERE id=?", [
            ('2026-11-07T15:59:59Z', 1), ('2026-11-07T16:00:00Z', 2),
            ('2026-11-09T15:59:59Z', 3), ('invalid', 4), ('2026-11-09T16:00:00Z', 8),
        ])
        db.execute("""INSERT INTO original_site_bindings
            (account_username,task_id,project_id,title,revision,stage)
            SELECT 'fixture-other','205',id,name,'fixture-r5','进行中' FROM projects WHERE id=2""")
    before = sha256(source.read_bytes()).digest()
    subprocess.run([str(executable), "--created-date-contract", str(source)], check=True)
    assert sha256(source.read_bytes()).digest() == before


def exercise_site_board_scope(executable: Path, folder: Path) -> None:
    source = folder / "site-scope-switch.db"
    create_fixture(source, 2)
    with closing(sqlite3.connect(source)) as db, db:
        db.execute("UPDATE original_site_bindings SET source_batch_id='same-batch', "
                   "source_batch_name='同名批次' WHERE account_username='fixture-material'")
        db.executemany("UPDATE projects SET name=?,status='待交付' WHERE id=?",
                       [("匿名同账号第二项", 9), ("匿名另账号项目", 10)])
        db.executemany("""INSERT INTO original_site_bindings
            (account_username,task_id,project_id,title,revision,stage,source_batch_id,source_batch_name)
            VALUES (?,?,?,?,?,'进行中','same-batch','同名批次')""", [
            ("fixture-material", "203", 9, "匿名同账号第二项", "a-2"),
            ("fixture-b", "202", 10, "匿名另账号项目", "b-1"),
        ])
    before = sha256(source.read_bytes()).digest()
    subprocess.run([str(executable), "--site-scope-switch-contract", str(source)], check=True)
    assert sha256(source.read_bytes()).digest() == before


def exercise_site_board_refresh(executable: Path, folder: Path) -> None:
    source = folder / "site-scope-dense-refresh.db"
    create_fixture(source, 871)
    with closing(sqlite3.connect(source)) as db, db:
        db.execute("DELETE FROM original_site_bindings")
        db.execute("DELETE FROM site_task_project_links")
        db.executemany("""INSERT INTO original_site_bindings
            (account_username,task_id,project_id,title,revision,stage,source_batch_id,source_batch_name)
            SELECT 'fixture-dense', CAST(? AS TEXT), id, name, 'dense-revision',
                '进行中', 'dense-batch', '模拟批次' FROM projects WHERE id=?""",
            [(number, number) for number in range(100, 500)])
    before = sha256(source.read_bytes()).digest()
    subprocess.run([str(executable), "--site-scope-refresh-probe", str(source)], check=True)
    assert sha256(source.read_bytes()).digest() == before


def exercise_merge_file_evidence(executable: Path, source: Path) -> None:
    fixture = source.with_name("merge-physical.db")
    work = fixture.with_name("merge-material")
    with closing(sqlite3.connect(source)) as src, closing(sqlite3.connect(fixture)) as db, db:
        src.backup(db)
        for owner in (2, 3, 4):
            folder = work / str(owner)
            folder.mkdir(parents=True)
            path = folder / "anonymous.docx"
            path.write_bytes(b"original")
            db.execute("INSERT INTO project_workspaces VALUES(?,?,?,1)", (owner, str(folder), str(work)))
            db.execute("""INSERT INTO work_files(project_id,source_path,path,filename,size,sha256,mtime_ns)
                VALUES(?,?,?,?,?,?,0)""", (owner, "anonymous-incoming", str(path), path.name, 8,
                                          sha256(b"original").hexdigest()))
    unchanged = sha256(fixture.read_bytes()).digest()

    def expect(result, authorized_root=work):
        subprocess.run([str(executable), "--merge-file-evidence", str(fixture), str(authorized_root), result], check=True)
        assert sha256(fixture.read_bytes()).digest() == unchanged

    expect("same")
    expect("changed", work / "4")
    (work / "4" / "anonymous.docx").write_bytes(b"replaced")
    expect("same")
    selected = work / "2" / "anonymous.docx"
    alias = work / "4" / "unregistered-copy.docx"
    alias.hardlink_to(selected)
    expect("changed")
    alias.unlink()
    expect("same")
    selected.write_bytes(b"replaced")
    expect("changed")
    selected.unlink()
    expect("changed")
    selected.write_bytes(b"original")
    target = work / "3" / "anonymous.docx"
    existing = target.rename(work / "3" / "different.docx")
    with closing(sqlite3.connect(fixture)) as db, db:
        db.execute("UPDATE work_files SET path=?,filename=? WHERE project_id=3", (str(existing), existing.name))
        active_id = db.execute("SELECT id FROM work_files WHERE project_id=2").fetchone()[0]
        stale = work / "2" / "stale.docx"
        old_id = db.execute("""INSERT INTO work_files(project_id,source_path,path,filename,size,sha256,mtime_ns)
            VALUES(2,?,?,?,?,?,0)""", ("anonymous-incoming", str(stale), stale.name, 8,
                                       sha256(b"original").hexdigest())).lastrowid
        db.execute("CREATE TABLE IF NOT EXISTS work_file_supersessions(old_file_id INTEGER PRIMARY KEY,new_file_id INTEGER)")
        db.execute("INSERT INTO work_file_supersessions(old_file_id,new_file_id) VALUES(?,?)", (old_id, active_id))
    unchanged = sha256(fixture.read_bytes()).digest()

    def expect_plan(result):
        subprocess.run([str(executable), "--merge-work-plan", str(fixture), str(work), result], check=True)
        assert sha256(fixture.read_bytes()).digest() == unchanged
        assert selected.read_bytes() == b"original" and existing.read_bytes() == b"original"

    expect_plan("same")
    collision = target.with_name("ANONYMOUS.docx")
    collision.write_bytes(b"other")
    expect_plan("changed")
    collision.unlink()
    expect_plan("same")
    with closing(sqlite3.connect(fixture)) as db, db:
        db.execute("UPDATE work_file_supersessions SET new_file_id=(SELECT id FROM work_files WHERE project_id=3)")
    unchanged = sha256(fixture.read_bytes()).digest()
    expect_plan("changed")
    with closing(sqlite3.connect(fixture)) as db, db:
        db.execute("UPDATE work_file_supersessions SET new_file_id=?", (active_id,))
    nested = work / "2" / "nested-project"
    nested.mkdir()
    nested_file = existing.rename(nested / "distinct.docx")
    with closing(sqlite3.connect(fixture)) as db, db:
        db.execute("UPDATE project_workspaces SET path=? WHERE project_id=3", (str(nested),))
        db.execute("UPDATE work_files SET path=?,filename=? WHERE project_id=3",
                   (str(nested_file), nested_file.name))
    unchanged = sha256(fixture.read_bytes()).digest()
    expect("changed")


def exercise_merge_evidence(executable: Path, source: Path) -> None:
    from workbox.storage.delivery_archive import SCHEMA as archive_schema
    baseline = source.with_name("merge-registered.db")
    changed = source.with_name("merge-changed.db")
    with closing(sqlite3.connect(source)) as src, closing(sqlite3.connect(baseline)) as db, db:
        src.backup(db)
        db.executescript(archive_schema)
        db.execute("INSERT INTO projects(id,message_id,batch_id,name,status) VALUES(900001,1,1,'past','待开发')")
        db.execute("""INSERT INTO project_merges(source_id,target_id,operation_id,snapshot_json)
                      VALUES(900001,2,'qa-evidence-merge','{}')""")
        db.execute("""INSERT INTO work_files(project_id,source_path,path,filename,size,sha256,mtime_ns)
                      VALUES(900001,'incoming','managed',?,17,?,0)""", ("anonymous.docx\x00old", "a" * 64))
        db.execute("""INSERT INTO zips(id,project_id,path,filename,size,sha256,mtime_ns)
                      VALUES(9,3,'anonymous','anonymous.zip',17,?,0)""", ("c"*64,))
        db.execute("""INSERT INTO delivery_events(project_id,project_name,batch_name,kind,archive_path)
                      VALUES(3,'anonymous','anonymous','manual-files','anon.zip')""")
        db.execute("""INSERT INTO project_delivery_archives(project_id,path,source_root,signature,manifest)
                      VALUES(3,'anon.zip','qa',?,'[]')""", ("f"*64,))
    for operation, matches in [
        ("UPDATE original_site_bindings SET revision='new-revision' WHERE account_username='fixture-material' AND task_id='202'", False),
        ("UPDATE original_site_bindings SET available=0 WHERE account_username='fixture-material' AND task_id='202'", False),
        ("INSERT INTO site_task_project_links(task_id,project_id) VALUES('202',3)", False),
        ("UPDATE original_site_bindings SET revision='unrelated-revision' WHERE task_id='204'", True),
        ("UPDATE work_files SET sha256=replace(sha256,'a','b') WHERE project_id=900001", False),
        ("UPDATE work_files SET project_id=3 WHERE project_id=900001", False),
        ("INSERT INTO delivery_event_actions(event_id,voided,reason) SELECT id,1,'QA' FROM delivery_events WHERE project_id=3", False),
        ("UPDATE work_files SET filename='anonymous.docx'||char(0)||'new' WHERE project_id=900001", False),
        ("UPDATE zips SET sha256=replace(sha256,'c','d') WHERE id=9", False),
        ("UPDATE project_delivery_archives SET signature=replace(signature,'f','e') WHERE project_id=3", False),
        ("UPDATE work_files SET filename=printf('%070000d',1) WHERE project_id=900001", False),
        ("INSERT INTO project_delivery_count_actions(project_id,included) VALUES(900001,0)", False),
        ("INSERT INTO original_site_bindings(account_username,task_id,project_id,title,revision,stage) VALUES('other','900001',900001,'anon','1','进行中')", False),
        ("DROP TABLE work_files", False),
        ("UPDATE zips SET sha256=replace(sha256,'a','b') WHERE project_id=4", True),
    ]:
        with closing(sqlite3.connect(baseline)) as src, closing(sqlite3.connect(changed)) as dst, dst:
            src.backup(dst)
            dst.execute(operation)
        before = [sha256(p.read_bytes()).digest() for p in (baseline, changed)]
        subprocess.run([str(executable), "--merge-evidence", str(baseline), str(changed),
                        "same" if matches else "changed"], check=True)
        assert before == [sha256(p.read_bytes()).digest() for p in (baseline, changed)]


def exercise_registered_materials(executable: Path, folder: Path) -> None:
    source = folder / "registered-materials.db"
    create_fixture(source)
    from workbox.storage.workspace_manager import SCHEMA
    evidence = folder / "anonymous-evidence.txt"
    evidence.write_bytes(b"isolated approved record")
    file_hash = sha256(evidence.read_bytes()).hexdigest()
    with closing(sqlite3.connect(source)) as db, db:
        db.executescript(SCHEMA)
        db.execute("UPDATE projects SET name='Anonymous title' WHERE id IN (1,3,4)")
        db.executemany(
            "INSERT INTO work_files(project_id,source_path,path,filename,size,sha256,mtime_ns) VALUES(?,?,?,?,?,?,0)",
            [(3, str(evidence), str(evidence), "anonymous-evidence.txt", evidence.stat().st_size, file_hash),
             (4, str(evidence), str(folder / "item.docx"), "anonymous-other.docx", 42, "f" * 64),
             (3, str(evidence), str(folder / "broken.docx"), "../broken.docx", 42, "f" * 64)],
        )
        db.execute("INSERT INTO zips(id,project_id,path,filename,size,sha256,mtime_ns) VALUES(9,3,?,'anonymous.zip',9,?,0)",
                   (str(folder / "anonymous.zip"), "d" * 64))
        assert db.execute("SELECT project_id FROM zip_project_links WHERE zip_id=9").fetchone() == (3,)
        db.execute("UPDATE zips SET project_id=NULL WHERE project_id=4")
    original = sha256(source.read_bytes()).digest()
    subprocess.run([str(executable), "--registered-materials-contract", str(source)], check=True)
    assert sha256(source.read_bytes()).digest() == original
    assert sha256(evidence.read_bytes()).hexdigest() == file_hash


def exercise_zip_preflight_contract(executable: Path, folder: Path) -> None:
    source = folder / "zip-delivery-preflight.db"
    allowed = folder / "delivery-allowed"
    allowed.mkdir()
    create_fixture(source, 12)
    actual = []
    with closing(sqlite3.connect(source)) as db, db:
        db.execute("UPDATE projects SET status='待交付' WHERE id IN (1,2,3,5,8,10,13,14)")
        db.execute("""CREATE TABLE IF NOT EXISTS project_workspaces (
            project_id INTEGER PRIMARY KEY REFERENCES projects(id), path TEXT NOT NULL UNIQUE,
            group_path TEXT NOT NULL, batch_id INTEGER NOT NULL REFERENCES batches(id))""")
        db.execute("INSERT INTO project_workspaces VALUES (10,?,?,1)", (str(allowed / "work"), str(allowed)))
        for row, project, file, make in [
            (11, 1, allowed / "valid.zip", True),
            (12, 1, allowed / "review.zip", True),
            (13, 1, allowed / "missing.zip", False),
            (21, 2, allowed / "choice-a.zip", True),
            (22, 2, allowed / "choice-b.ZIP", True),
            (31, 3, folder / "outside.zip", True),
            (41, 14, allowed / "replaced.zip", True),
        ]:
            if make:
                with ZipFile(file, "x") as archive:
                    archive.writestr("anonymous.txt", "anonymous isolated delivery contract")
                actual.append(file)
            raw = file.read_bytes() if make else b"missing"
            size = len(raw) + (row == 41)
            db.execute("""INSERT INTO zips(id,project_id,path,filename,size,sha256,mtime_ns)
                          VALUES(?,?,?,?,?,?,0)""",
                       (row, project, str(file), file.name, size, sha256(raw).hexdigest()))
        db.execute("""INSERT INTO zip_bundles(zip_id,member_names,match_state,reason)
                      VALUES(12,'[]','needs-review','anonymous ambiguity')""")
    alternate = allowed / "same-size-replacement.zip"
    with ZipFile(alternate, "x") as archive:
        archive.writestr("anonymous.txt", "anonymous isolated delivery contracx")
    assert alternate.stat().st_size == (allowed / "valid.zip").stat().st_size
    actual.append(alternate)
    before = {file: sha256(file.read_bytes()).digest() for file in [source, *actual]}
    selected_hash = sha256((allowed / "valid.zip").read_bytes()).hexdigest()
    subprocess.run([str(executable), "--zip-preflight-contract", str(source), str(allowed), selected_hash], check=True)
    assert all(sha256(file.read_bytes()).digest() == digest for file, digest in before.items())


def exercise_original_batch_contract(executable: Path, folder: Path) -> None:
    source = folder / "original-batch.db"
    create_fixture(source)
    with closing(sqlite3.connect(source)) as db, db:
        db.execute("UPDATE original_site_bindings SET source_batch_id='orig-61', "
                   "source_batch_name='同名批次' WHERE task_id IN ('202','207')")
        db.execute("UPDATE projects SET status='已交付' WHERE id=5")
        db.executemany("""INSERT INTO original_site_bindings
            (account_username,task_id,project_id,title,revision,stage,source_batch_id,source_batch_name)
            VALUES ('fixture-batch',?,?,?,?,?,?,?)""", [
            ("205", 5, "匿名已归档", "fixture-archived", "已完成", "orig-61", "同名批次"),
            ("208", 8, "匿名等待恢复", "fixture-other", "进行中", "orig-64", "同名批次"),
            ("209", 2, "匿名测试百分比%", "fixture-name-only", "进行中", "", "同名批次"),
        ])
    deleted, restored = folder / "original-deleted.db", folder / "original-restored.db"
    with closing(sqlite3.connect(source)) as db, closing(sqlite3.connect(deleted)) as copy:
        db.backup(copy)
        with copy:
            copy.execute("INSERT INTO project_deletions(project_id) VALUES(3)")
    with closing(sqlite3.connect(deleted)) as db, closing(sqlite3.connect(restored)) as copy:
        db.backup(copy)
        with copy:
            copy.execute("DELETE FROM project_deletions WHERE project_id=3")
    snapshots = {file: sha256(file.read_bytes()).digest() for file in (source, deleted, restored)}
    subprocess.run([str(executable), "--original-site-batch-contract", *map(str, snapshots)], check=True)
    assert all(sha256(file.read_bytes()).digest() == digest for file, digest in snapshots.items())


def create_receipt_table(db: sqlite3.Connection) -> None:
    db.execute("""CREATE TABLE IF NOT EXISTS intake_receipts (
        id INTEGER PRIMARY KEY, fingerprint TEXT NOT NULL UNIQUE, raw_text TEXT NOT NULL,
        candidates TEXT NOT NULL, state TEXT NOT NULL, batch_name TEXT NOT NULL,
        project_ids TEXT NOT NULL, batch_id INTEGER, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    )""")


def exercise_scrolled_lane_contract(executable: Path, folder: Path) -> None:
    source = folder / "scrolled-lanes.db"
    create_fixture(source, 80)
    with closing(sqlite3.connect(source)) as db, db:
        db.executemany("UPDATE projects SET name=? WHERE id=?", [
            ("项目设备控制联动监测与设备状态复核运行记录台账" * 2 + str(pid), pid)
            for pid in range(12, 89, 8)
        ])
    before = sha256(source.read_bytes()).digest()
    subprocess.run([str(executable), "--scrolled-lane-contract", str(source)], check=True)
    assert sha256(source.read_bytes()).digest() == before


def exercise_collaboration_status_contract(executable: Path, folder: Path) -> None:
    for status in ('pending','applied','review','stale','missing-entry','wrong-revision','pending-with-receipt','noninteger-event'):
        path = folder / f'collaboration-{status}.db'
        create_fixture(path)
        with closing(sqlite3.connect(path)) as db, db:
            event, = db.execute('SELECT id FROM delivery_events WHERE project_id=4').fetchone()
            db.executescript("""CREATE TABLE collaboration_deliveries(
                request TEXT PRIMARY KEY,state TEXT, expected_revision INTEGER,
                service_revision INTEGER,service_event INTEGER);
                CREATE TABLE collaboration_zip_deliveries(event_id INTEGER, request TEXT);
                CREATE TABLE collaboration_delivery_review(request TEXT);
            """)
            applied = status in ('applied','stale','wrong-revision','noninteger-event')
            if status != 'missing-entry':
                db.execute('INSERT INTO collaboration_deliveries VALUES (?,?,?,?,?)',
                           ('anonymous', 'applied' if applied else 'pending', 1,
                            3 if status == 'wrong-revision' else 2 if applied else None,
                            'not-a-number' if status == 'noninteger-event' else
                            99 if applied or status == 'pending-with-receipt' else None))
            db.execute('INSERT INTO collaboration_zip_deliveries VALUES (?,?)',(event,'anonymous'))
            if status == 'review':
                db.execute('INSERT INTO collaboration_delivery_review VALUES (?)',('anonymous',))
            if status == 'stale':
                db.execute("""INSERT INTO delivery_events(project_id,project_name,batch_name,kind,archive_path)
                    SELECT project_id,project_name,batch_name,kind,archive_path FROM delivery_events WHERE id=?""",
                           (event,))
        snapshot = sha256(path.read_bytes()).digest()
        figure = folder / f'collaboration-{status}.png'
        expected = status if status in ('pending','applied','stale') else 'review'
        subprocess.run([str(executable),'--collaboration-state-contract',str(path),expected,str(figure)], check=True)
        assert sha256(path.read_bytes()).digest() == snapshot
        assert figure.read_bytes().startswith(b'\x89PNG\r\n\x1a\n')


def exercise_urgency_contract(executable: Path, folder: Path) -> None:
    source = folder / "urgency.db"
    legacy = folder / "urgency-legacy.db"
    create_fixture(source)
    with closing(sqlite3.connect(source)) as db, db:
        db.execute("UPDATE original_site_bindings SET source_urgency='　非常紧急　' WHERE task_id='207'")
        db.execute("UPDATE original_site_bindings SET source_urgency='比较紧急' WHERE task_id='202'")
        db.execute("UPDATE original_site_bindings SET source_urgency='非常紧急' WHERE task_id='204'")
        db.execute("""INSERT INTO original_site_bindings
            (account_username,task_id,project_id,title,revision,stage,source_urgency)
            VALUES ('fixture-normal','208',8,'anonymous','fixture-r4','进行中',' 正常 ')""")
        db.execute("UPDATE projects SET urgent=1 WHERE id=8")
    with closing(sqlite3.connect(source)) as db, closing(sqlite3.connect(legacy)) as old:
        db.backup(old)
        old.execute("DROP VIEW original_site_active_projects")
        old.execute("""CREATE VIEW original_site_active_projects AS
            SELECT project_id AS active_project_id, task_id, account_username,
            source_batch_id, source_batch_name FROM original_site_bindings""")
    before = [sha256(path.read_bytes()).digest() for path in (source, legacy)]
    subprocess.run([str(executable), "--urgency-contract", str(source)], check=True)
    subprocess.run([str(executable), "--legacy-urgency-contract", str(legacy)], check=True)
    assert [sha256(path.read_bytes()).digest() for path in (source, legacy)] == before


def exercise_receipt_lane_contract(executable: Path, folder: Path) -> None:
    source = folder / "receipt-lanes.db"
    create_fixture(source)
    with closing(sqlite3.connect(source)) as db, db:
        db.execute("DELETE FROM original_site_bindings WHERE task_id='207'")
        db.execute("UPDATE original_site_bindings SET source_batch_id='site-202', "
                   "source_batch_name='Verified site' WHERE task_id='202'")
        create_receipt_table(db)
        db.executemany("""INSERT INTO intake_receipts
                          (id,fingerprint,raw_text,candidates,state,batch_name,project_ids,batch_id,created_at)
                          VALUES (?,?,?,'[]','committed','Anonymous fixture',?,1,?)""", [
            (1, "receipt-recent", "recent", "[7, 1, 2, 3]", "2026-12-04T16:00:00Z"),
            (2, "receipt-older", "older", "[7]", "2026-12-04T17:00:00+02:00"),
            (3, "receipt-invalid", "malformed", "[false, 8]", "2026-12-05T12:00:00Z"),
        ])
    before = sha256(source.read_bytes()).digest()
    subprocess.run([str(executable), "--receipt-lane-contract", str(source)], check=True)
    assert sha256(source.read_bytes()).digest() == before


def exercise_export_codes(executable: Path, folder: Path) -> None:
    from workbox.projects.project_batches import read_project_batch_index
    from workbox.projects.task_schema import SCHEMA
    src = folder / 'export-code-parity.db'
    database = create_fixture(src)
    with closing(sqlite3.connect(src)) as db, db:
        db.row_factory = sqlite3.Row
        create_receipt_table(db)
        db.executescript(SCHEMA)
        moment = '2026-12-09T16:10:01.120000Z'
        db.execute("UPDATE batches SET created_at='2026-12-09T16:10:01.120001Z' WHERE id=1")
        for g in (9, 10, 11):
            db.execute('INSERT INTO task_groups(id,code,received_day,day_sequence,color,created_at) VALUES (?,?,?,?,?,?)',
                       (g, f'G20261210-{g}', '20261210', g, '#ababab', moment))
        db.execute("INSERT INTO task_items(id,code,original_group_id,sequence,project_id,project_name,created_at,delivery_floor) VALUES (1,'T',9,1,7,'fixture',?,0)", (moment,))
        db.executemany("INSERT INTO task_actions(task_id,kind,target_group_id,created_at) VALUES (1,'move',?,?)", [(10,moment), (11,moment)])
        original = db.execute('SELECT raw_text FROM messages WHERE id=1').fetchone()[0]
        for rid, raw, members, state, stamp in [
                (20,'direct','[2]','committed',moment), (21,original,'[2]','committed',moment),
                (22,'new','[7,7]','committed','2026-12-10T01:10:01.12+09:00'),
                (23,'bad','[2,true]','committed',moment), (24,'draft','[2]','draft',moment),
                (26,'unknown','[8]','committed','invalid'),
                (27,'other-account-only','[3]','committed',moment)]:
            db.execute("INSERT INTO intake_receipts(id,fingerprint,raw_text,candidates,state,batch_name,project_ids,batch_id,created_at) VALUES (?,?,?,'[]',?,'fixture',?,1,?)",
                       (rid,str(rid),raw,state,members,stamp))
        db.execute("INSERT INTO task_group_messages(group_id,receipt_id,raw_text,fingerprint,received_at,sequence,history_message_id) VALUES (11,20,'link','f',?,1,1)",(moment,))
        db.commit()
    before_oracle = sha256(src.read_bytes()).digest()
    with database.connect() as reader:
        reader.execute('BEGIN')
        index = read_project_batch_index(reader)['by_project']
        expected = ['|'.join(m['code'] for m in index[i]) for i in (1,2,8)]
        assert expected == ['B20261210-1|R20261210-22|G20261210-11','B20261210-1','R未知-26']
    assert sha256(src.read_bytes()).digest() == before_oracle
    before = sha256(src.read_bytes()).digest()
    subprocess.run([str(executable),'--export-batch-contract',str(src),*expected], check=True)
    assert sha256(src.read_bytes()).digest() == before

    # Merge an alias owned by another account, with the same upstream task ID,
    # into canonical 1. Its raw receipt and creation batch must not leak.
    with closing(sqlite3.connect(src)) as db, db:
        db.execute("INSERT INTO batches(id,name,created_at) VALUES (29,'fixture private batch','2026-12-10T00:00Z')")
        db.execute("UPDATE projects SET batch_id=29 WHERE id=3")
        db.execute("UPDATE original_site_bindings SET task_id='207' WHERE project_id=3")
        db.execute("INSERT INTO project_merges(source_id,target_id,operation_id,snapshot_json) VALUES (3,1,'cross-account-fixture','{}')")
    conflicted = sha256(src.read_bytes()).digest()
    subprocess.run([str(executable),'--export-cross-account-alias-contract',str(src)], check=True)
    assert sha256(src.read_bytes()).digest() == conflicted


def exercise_receipt_contract(executable: Path, folder: Path) -> None:
    source = folder / "intake-receipt-memberships.db"
    create_fixture(source)
    with closing(sqlite3.connect(source)) as db, db:
        create_receipt_table(db)
        db.executemany("""INSERT INTO intake_receipts
                          (id,fingerprint,raw_text,candidates,state,batch_name,project_ids,batch_id)
                          VALUES (?,?,?,'[]',?,'Anonymous fixture',?,1)""", [
            (1, "receipt-one", "anonymous text 1", "committed", "[7, 1, 7]"),
            (2, "receipt-two", "anonymous text 2", "committed", "[7, 3]"),
            (3, "bad-bool", "anonymous text 3", "committed", "[false, 2]"),
            (4, "bad-comma", "anonymous text 4", "committed", "[2,]"),
            (5, "ignored", "anonymous text 5", "dismissed", "[2]"),
            (6, "missing-reference", "anonymous text 6", "committed", "[999, 3]"),
        ])
    before = sha256(source.read_bytes()).digest()
    subprocess.run([str(executable), "--receipt-batch-contract", str(source)], check=True)
    assert sha256(source.read_bytes()).digest() == before


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path, nargs="?")
    parser.add_argument("--extra-projects", type=int, default=0)
    parser.add_argument("--test", type=Path)
    parser.add_argument("--verify-native-save", action="store_true")
    parser.add_argument("--verify-original-groups", action="store_true")
    args = parser.parse_args()
    if args.test and args.path is None and args.extra_projects >= 0:
        run_test(args.test, args.extra_projects, args.verify_native_save, args.verify_original_groups)
    elif (args.path and args.test is None and not args.verify_native_save and
          not args.verify_original_groups and args.extra_projects >= 0):
        create_fixture(args.path, args.extra_projects)
    else:
        parser.error("Specify a fresh fixture path or --test with a C++ test executable.")
