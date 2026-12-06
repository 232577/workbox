"""Verify previously bound WorkBox projects against an isolated copy of the stable schema."""
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))
from create_fixture import create_fixture
from workbox.storage.workspace_manager import SCHEMA as WORKSPACE_SCHEMA


def run(probe, board=None):
    with tempfile.TemporaryDirectory(prefix="wb-identity-") as directory:
        # Resolve Windows 8.3 aliases (as used by hosted runners) before passing
        # the fixture to Qt, which canonicalizes its own temp directory.
        root = Path(directory).resolve(strict=True)
        source = root / "baseline.db"
        copy = root / "anonymous-copy.db"
        packet = root / "snapshot.json"
        create_fixture(source)
        owned = root / "Existing anonymous project"
        owned.mkdir()
        content = owned / "original.txt"
        content.write_text("anonymous existing material", encoding="utf-8")
        with closing(sqlite3.connect(source)) as db, db:
            db.executescript(WORKSPACE_SCHEMA)
            db.execute("UPDATE projects SET name='Old local title' WHERE id=2")
            db.execute("UPDATE projects SET name='Duplicate title' WHERE id IN (1,3)")
            db.execute("INSERT INTO original_site_bindings "
                       "(account_username,task_id,project_id,title,revision,stage) VALUES (?,?,?,?,?,?)",
                       ("fixture-a", "201", 2, "Old site title", "r1", "待制作"))
            db.execute("INSERT INTO original_site_bindings "
                       "(account_username,task_id,project_id,title,revision,stage) VALUES (?,?,?,?,?,?)",
                       ("fixture-a", "208", 8, "Blocked local project", "r1", "待制作"))
            db.execute("INSERT INTO original_site_bindings "
                       "(account_username,task_id,project_id,title,revision,stage) VALUES (?,?,?,?,?,?)",
                       ("fixture-a", "209", 1, "Conflicted by a merged binding", "r1", "待制作"))
            db.execute("INSERT INTO project_workspaces(project_id,path,group_path,batch_id) VALUES (?,?,?,1)",
                       (2, str(owned), str(root)))
            db.execute("INSERT INTO delivery_events(project_id,project_name,batch_name,kind,archive_path) "
                       "VALUES (2,'Old local title','Anonymous','manual-zip','fixture-sample.zip')")
        shutil.copy2(source, copy)
        hash_before = {file: hashlib.sha256(file.read_bytes()).digest() for file in (source, copy, content)}
        # Python and Qt use different temp-environment precedence on Windows.
        # Use the already selected parent for both, including on hosted CI.
        temp_root = str(root.parent.resolve())
        env = {**os.environ, "TMPDIR": temp_root, "TMP": temp_root, "TEMP": temp_root}
        account = {"username": " FIXTURE-A ", "name": "Alias", "role": "材料", "version": 1}
        data = [{"id": task, "title": title, "owner": "Alias", "updated": "", "status": state}
                for task, title, state in (
                    ("201", "Renamed at site", "待制作"), ("205", "Duplicate title", "待制作"),
                    ("206", "New unmatched", "待制作"), ("202", "Duplicate title", "待制作"),
                    ("208", "Blocked local project", "待制作"), ("209", "Conflicted by a merged binding", "待制作"),
                    ("203", "Completed", "已完成"))]
        def attempt(expected, identity=account, rows=data):
            packet.write_text(json.dumps({"account": identity, "rows": rows}), encoding="utf-8")
            result = subprocess.run([probe, copy, packet], env=env, capture_output=True, timeout=15)
            if expected is None:
                assert result.returncode != 0 and not result.stdout, result
            else:
                assert result.returncode == 0 and json.loads(result.stdout) == expected, result

        expected = [
            {"task": "201", "disposition": "existing", "project": "2"},
            {"task": "205", "disposition": "review"},
            {"task": "206", "disposition": "unmatched"},
            {"task": "202", "disposition": "review"},
            {"task": "208", "disposition": "review"},
            {"task": "209", "disposition": "review"},
        ]
        attempt(expected)
        attempt(expected, rows=[{**data[0], "title": "Another title"}, *data[1:]])
        attempt([{"task": "201", "disposition": "review"}],
                {**account, "username": "fixture-b"}, data[:1])
        attempt(None, rows=data + data[:1])
        attempt(None, {**account, "role": "代码"}, data)

        proof = {"scope": "all-account-tasks", "transport": "ok",
                 "accountBefore": "fixture-a", "accountAfter": "FIXTURE-A",
                 "versionBefore": 1, "versionAfter": 1, "expectedPages": 1, "receivedPages": 1}

        def plan_attempt(expected, rows, *, identity=account, overrides=None, evidence=True):
            username = (identity or {}).get("username", "")
            reply = {"account": identity,
                     "rows": [{"fixtureOwnerAccount": username, **row} for row in rows]}
            if evidence:
                reply["fixtureListEvidence"] = {**proof, "expectedRows": len(rows), **(overrides or {})}
            packet.write_text(json.dumps(reply), encoding="utf-8")
            result = subprocess.run([probe, copy, packet, "--plan-fixture-absence"],
                                    env=env, capture_output=True, timeout=15)
            if expected is None:
                assert result.returncode != 0 and not result.stdout, result
            else:
                assert result.returncode == 0 and json.loads(result.stdout) == [
                    {"task": identifier, "disposition": "would-check-absence"} for identifier in expected
                ], result

        present = [{**data[0], "status": "已完成"}, {**data[5], "status": "其他状态"}]
        plan_attempt(["208"], present)
        plan_attempt(["208"], present, overrides={"expectedPages": 2, "receivedPages": 2})
        plan_attempt(["201", "208", "209"], [])
        plan_attempt(["202"], [], identity={**account, "username": "fixture-material"},
                     overrides={"accountBefore": "fixture-material", "accountAfter": "fixture-material"})
        plan_attempt(None, [], evidence=False)
        plan_attempt(None, [], identity=None)
        plan_attempt(None, [], identity={**account, "role": "代码"})
        plan_attempt(None, [present[0]] * 2)
        plan_attempt(None, [{**present[0], "fixtureOwnerAccount": "fixture-b"}])
        for bad in ({"scope": "active-only"}, {"transport": "timeout"}, {"transport": "offline"},
                    {"accountAfter": "fixture-b"}, {"versionAfter": 2},
                    {"expectedPages": 2}, {"receivedPages": 0}, {"expectedRows": 1}):
            plan_attempt(None, [], overrides=bad)
        assert hash_before == {file: hashlib.sha256(file.read_bytes()).digest() for file in (source, copy, content)}
        with closing(sqlite3.connect(copy)) as db:
            assert db.execute("SELECT id,name FROM projects WHERE id=2").fetchone() == (2, "Old local title")
            assert db.execute("SELECT path FROM project_workspaces WHERE project_id=2").fetchone() == (str(owned),)
            assert db.execute("SELECT project_id,archive_path FROM delivery_events WHERE project_id=2").fetchall() == [
                (2, "fixture-sample.zip")]
        def write_packet(rows, identity=account):
            packet.write_text(json.dumps({"account": identity, "rows": rows}), encoding="utf-8")

        cmd = [probe, copy, packet, "--apply-fixture", "r1"]

        def write_attempt(outcome=None, args=cmd):
            result = subprocess.run(args, env=env, capture_output=True, timeout=15)
            if outcome is None:
                assert result.returncode != 0 and not result.stdout, result
            else:
                assert result.returncode == 0 and json.loads(result.stdout)[0]["observation"] == outcome, result

        write_packet(data[:1])
        write_attempt()  # An ordinary database (without the fixture marker) is never modified.
        assert hashlib.sha256(copy.read_bytes()).digest() == hash_before[copy]
        with closing(sqlite3.connect(copy)) as db, db:
            db.execute("CREATE TABLE workbox_identity_test_fixture(token TEXT NOT NULL)")
            db.execute("INSERT INTO workbox_identity_test_fixture VALUES('anonymous-copy-v1')")
            baseline = db.execute("SELECT * FROM original_site_bindings ORDER BY account_username,task_id").fetchall()
            columns = [row[1] for row in db.execute("PRAGMA table_info(original_site_bindings)")]

        unchanged = hashlib.sha256(copy.read_bytes()).digest()
        write_packet(data[:1], {**account, "username": "fixture-b"})
        write_attempt("ignored")
        for row in (data[1], data[4], data[5]):
            write_packet([row])
            write_attempt("ignored")
        for rows in (data[:2], data[:1] * 2, data[-1:]):
            write_packet(rows)
            write_attempt()
        assert hashlib.sha256(copy.read_bytes()).digest() == unchanged

        # A same-number web row is not proof it still belongs to this operator
        # or that a newer/reopened round can reuse the old release.
        for changes in (
            {"owner": "Different assignee"}, {"owner": " "},
            {"status": "进行中"}, {"status": "预审退回"},
            {"updated": "2026-12-06 12:00"}, {"title": "Old site title"},
        ):
            write_packet([{**data[0], **changes}])
            write_attempt("review")
            assert hashlib.sha256(copy.read_bytes()).digest() == unchanged
        write_packet([{**data[0], "owner": ""}])
        write_attempt()  # Invalid source packet is rejected before touching SQLite.
        assert hashlib.sha256(copy.read_bytes()).digest() == unchanged
        with closing(sqlite3.connect(copy)) as db, db:
            db.execute("UPDATE original_site_bindings SET round=2,return_revision='previous-round' WHERE task_id='201'")
        second_round = hashlib.sha256(copy.read_bytes()).digest()
        write_packet(data[:1])
        write_attempt("review")
        assert hashlib.sha256(copy.read_bytes()).digest() == second_round
        with closing(sqlite3.connect(copy)) as db, db:
            db.execute("UPDATE original_site_bindings SET round=1,return_revision='' WHERE task_id='201'")
            assert db.execute("SELECT * FROM original_site_bindings ORDER BY account_username,task_id").fetchall() == baseline
        unchanged = hashlib.sha256(copy.read_bytes()).digest()

        write_packet(data[:1])
        with closing(sqlite3.connect(copy)) as db:
            db.execute("BEGIN IMMEDIATE")
            write_attempt()
            db.rollback()
        assert hashlib.sha256(copy.read_bytes()).digest() == unchanged

        with subprocess.Popen(cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as p1, \
             subprocess.Popen(cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as p2:
            results = [p.communicate(timeout=15) for p in (p1, p2)]
            assert p1.returncode == p2.returncode == 0, results
            assert sorted(json.loads(stdout)[0]["observation"] for stdout, _ in results) == ["unchanged", "updated"]

        after = hashlib.sha256(copy.read_bytes()).digest()
        write_attempt("unchanged")
        write_packet([{**data[0], "title": "Stale name update"}])
        write_attempt("stale")
        assert hashlib.sha256(copy.read_bytes()).digest() == after
        with closing(sqlite3.connect(copy)) as db:
            results = db.execute("SELECT * FROM original_site_bindings ORDER BY account_username,task_id").fetchall()
            expected = list(baseline)
            idx = next(i for i, row in enumerate(expected)
                       if row[columns.index("account_username")] == "fixture-a" and row[columns.index("task_id")] == "201")
            row = list(expected[idx])
            row[columns.index("title")] = "Renamed at site"
            revision = results[idx][columns.index("revision")]
            assert revision and revision != "r1"
            row[columns.index("revision")] = revision
            expected[idx] = tuple(row)
            assert results == expected
            assert db.execute("SELECT id,name FROM projects WHERE id=2").fetchone() == (2, "Old local title")
            assert db.execute("SELECT path FROM project_workspaces WHERE project_id=2").fetchone() == (str(owned),)
            assert db.execute("SELECT project_id,archive_path FROM delivery_events WHERE project_id=2").fetchall() == [
                (2, "fixture-sample.zip")]
        assert all(hashlib.sha256(file.read_bytes()).digest() == hash_before[file] for file in (source, content))

        with closing(sqlite3.connect(copy)) as db, db:
            # Deliberately duplicate an existing title; only an exact local ID can be used.
            batch = db.execute("SELECT batch_id FROM projects WHERE id=2").fetchone()[0]
            message = db.execute("INSERT INTO messages(batch_id,raw_text) VALUES (?,?)",
                                 (batch, "Duplicate title")).lastrowid
            target = db.execute("INSERT INTO projects(message_id,batch_id,name) VALUES (?,?,?)",
                                (message, batch, "Duplicate title")).lastrowid
        proposal = dict(action="rebind", account="fixture-a", task="201", source="2",
                        destination=str(target), revision=revision, confirm=True)

        def preview(intent, expected, row=data[0]):
            before = hashlib.sha256(copy.read_bytes()).digest()
            packet.write_text(json.dumps({"account": account, "rows": [row],
                                          "fixtureRelinkIntent": intent}), encoding="utf-8")
            p = subprocess.run([probe, copy, packet, "--preview-fixture-relink"],
                               env=env, capture_output=True, timeout=15)
            assert p.returncode == 0 and json.loads(p.stdout) == [expected], p
            assert hashlib.sha256(copy.read_bytes()).digest() == before

        safe = dict(state="preview", action="rebind", source="2", destination=str(target),
                    task="201", preserveLocalArchive=True, writes=False)
        preview(proposal, safe)
        preview({**proposal, "action": "detach", "destination": ""},
                {**safe, "action": "detach", "destination": ""})
        preview({**proposal, "confirm": False}, {"state": "unconfirmed"})
        preview({**proposal, "destination": "Duplicate title"}, {"state": "review", "reason": "invalid-intent"})
        preview({**proposal, "account": "fixture-b"}, {"state": "review", "reason": "invalid-intent"})
        preview({**proposal, "source": "3"}, {"state": "review", "reason": "local-binding-changed"})
        preview({**proposal, "destination": "1"}, {"state": "review", "reason": "destination-not-eligible"})
        preview({**proposal, "revision": "previous"}, {"state": "review", "reason": "web-identity-changed"})
        preview(proposal, {"state": "review", "reason": "web-identity-changed"}, {**data[0], "owner": "Other user"})
        with closing(sqlite3.connect(copy)) as db, db:
            existing_event = db.execute("SELECT id FROM delivery_events WHERE project_id=2").fetchone()[0]
            db.execute("INSERT INTO original_site_deliveries(event_id,project_id,title,round,status) VALUES (?,?,?,?,?)",
                       (existing_event, 2, "Anonymous history", 1, "pending"))
        preview(proposal, {"state": "review", "reason": "site-delivery-history"})
        with closing(sqlite3.connect(copy)) as db, db:
            db.execute("DELETE FROM original_site_deliveries WHERE event_id=?", (existing_event,))
            assert db.execute("SELECT project_id,archive_path FROM delivery_events WHERE project_id=2").fetchall() == [
                (2, "fixture-sample.zip")]

        new_task = {**data[0], "id": "991001", "title": "Anonymous import retry"}
        create = [probe, copy, packet, "--create-fixture"]
        with closing(sqlite3.connect(copy)) as db, db:
            next_id = db.execute("SELECT COALESCE(MAX(id),0)+1 FROM projects").fetchone()[0]
            project_count = db.execute("SELECT COUNT(*) FROM projects").fetchone()[0]
            db.execute("CREATE TRIGGER fail_fixture_import BEFORE INSERT ON original_site_bindings "
                       "WHEN NEW.task_id='991001' BEGIN SELECT RAISE(ABORT,'fixture rejection'); END")

        def creation(outcome=None):
            result = subprocess.run(create, env=env, capture_output=True, timeout=15)
            if outcome is None:
                assert result.returncode != 0 and not result.stdout, result
            else:
                expected = {"workspace": outcome}
                if outcome != "review":
                    expected["project"] = str(next_id)
                assert result.returncode == 0 and json.loads(result.stdout) == [expected], result

        write_packet([new_task])
        during_failure = hashlib.sha256(copy.read_bytes()).digest()
        creation()  # With a fault after prior inserts, the entire import must roll back.
        assert hashlib.sha256(copy.read_bytes()).digest() == during_failure
        with closing(sqlite3.connect(copy)) as db, db:
            db.execute("DROP TRIGGER fail_fixture_import")
        write_packet([{**new_task, "title": "Duplicate title"}])
        creation("review")
        write_packet([new_task], {**account, "username": "fixture-b"})
        creation()
        write_packet([new_task])
        path = root / f"fixture-project-{next_id}"
        path.write_bytes(b"unrelated file")
        creation("directory-pending")
        def show_board(state):
            if board is None:
                return
            gui_env = {**env, "QT_QPA_PLATFORM": "windows" if os.name == "nt" and
                       env.get("WORKBOX_CPP_IDENTITY_NATIVE") == "1" else "offscreen"}
            saved = hashlib.sha256(copy.read_bytes()).digest()
            result = subprocess.run([board, "--imported-workspace-contract", copy, state],
                                    env=gui_env, capture_output=True, timeout=15)
            assert result.returncode == 0, result
            print(result.stdout.decode().strip())
            assert hashlib.sha256(copy.read_bytes()).digest() == saved

        show_board("pending")
        assert path.read_bytes() == b"unrelated file"
        with closing(sqlite3.connect(copy)) as db:
            assert db.execute("SELECT project_id FROM original_site_bindings "
                              "WHERE account_username='fixture-a' AND task_id='991001'").fetchone() == (next_id,)
            assert db.execute("SELECT COUNT(*) FROM projects").fetchone() == (project_count + 1,)
            assert not db.execute("SELECT path FROM project_workspaces WHERE project_id=?", (next_id,)).fetchone()
        path.unlink()
        path.mkdir()
        creation("directory-pending")  # Never adopt a directory the experiment did not create.
        path.rmdir()

        with subprocess.Popen(create, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as p1, \
             subprocess.Popen(create, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as p2:
            results = [p.communicate(timeout=15) for p in (p1, p2)]
            assert p1.returncode == p2.returncode == 0, results
            assert all(json.loads(stdout) == [{"project": str(next_id), "workspace": "ready"}]
                       for stdout, _ in results), results
        assert path.is_dir()
        generated = path / "keep.txt"
        generated.write_bytes(b"keep completed work")
        final_hash = hashlib.sha256(copy.read_bytes()).digest()
        creation("ready")
        show_board("registered")
        assert generated.read_bytes() == b"keep completed work"
        assert hashlib.sha256(copy.read_bytes()).digest() == final_hash
        with closing(sqlite3.connect(copy)) as db:
            assert db.execute("SELECT COUNT(*) FROM projects").fetchone() == (project_count + 1,)
            assert db.execute("SELECT project_id FROM site_task_project_links WHERE task_id='991001'").fetchone() == (next_id,)
            assert db.execute("SELECT COUNT(*) FROM batches WHERE name='Anonymous retry fixture #991001'").fetchone() == (1,)
            stored = db.execute("SELECT path FROM project_workspaces WHERE project_id=?", (next_id,)).fetchone()
            assert Path(stored[0]) == path
            assert db.execute("SELECT project_id,archive_path FROM delivery_events WHERE project_id=2").fetchall() == [
                (2, "fixture-sample.zip")]
        assert all(hashlib.sha256(file.read_bytes()).digest() == hash_before[file] for file in (source, content))
    print("Anonymous identity trials passed: one binding, one workspace, no lost files on retry")


if __name__ == "__main__":
    run(*sys.argv[1:])
