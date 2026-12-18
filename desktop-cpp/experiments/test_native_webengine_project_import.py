"""Link the native browser, checked import, and project window in a disposable test."""
from contextlib import closing
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile

from test_native_webengine_loopback import MATERIAL, ORIGINAL, TASKS, serve

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))
from create_fixture import create_fixture
from workbox.storage.workspace_manager import SCHEMA as WORKSPACE_SCHEMA


def exercise(browser, importer, window, *, same_window=False):
    new_task = {**TASKS[0], "id": "991001", "name": "Anonymous import retry"}
    switching = False
    account_reads = 0

    def respond(method, path):
        nonlocal account_reads
        if method == "GET" and path == "/material-fixture":
            html = f'<link rel="icon" href="data:,"><header id="who">Alias · {MATERIAL}</header>' \
                   '<section id="work-items-v2">Tasks</section>'
            return 200, "text/html; charset=utf-8", html.encode()
        if method == "GET" and path == "/api/me":
            account_reads += 1
            switched = (same_window and account_reads == 6) or (switching and account_reads == 2)
            account = {**ORIGINAL, "account": "fixture-b"} if switched else ORIGINAL
            return 200, "application/json", {"user": account}
        if method == "GET" and path == "/api/state":
            return 200, "application/json", {"projects": [new_task, *TASKS[1:]]}
        return 405, "application/json", {}

    with tempfile.TemporaryDirectory(prefix="wb-identity-") as directory, serve(respond) as (port, requests):
        root = Path(directory).resolve(strict=True)
        source, working, packet = (root / name for name in ("baseline.db", "anonymous-copy.db", "snapshot.json"))
        config = root / "profile.json"
        config.write_text('{"version":1,"locators":{"materialList":"work-items-v2"}}', encoding="utf-8")
        create_fixture(source)
        with closing(sqlite3.connect(source)) as db, db:
            db.executescript(WORKSPACE_SCHEMA)
            db.execute("UPDATE projects SET name='Old local title' WHERE id=2")
            db.execute("UPDATE projects SET status=? WHERE id=3", ("\u5f85\u4ea4\u4ed8",))
            existing = db.execute("SELECT id,status FROM projects ORDER BY id").fetchall()
            history = db.execute("SELECT * FROM delivery_events").fetchall()
        shutil.copy2(source, working)
        with closing(sqlite3.connect(working)) as db, db:
            db.execute("CREATE TABLE workbox_identity_test_fixture(token TEXT NOT NULL)")
            db.execute("INSERT INTO workbox_identity_test_fixture VALUES('anonymous-copy-v1')")
        before = sha256(source.read_bytes()).digest()
        env = {**os.environ, **dict.fromkeys(("TMP", "TEMP", "TMPDIR"), str(root.parent))}

        def read_browser(expect_rejected=False):
            start = len(requests)
            result = subprocess.run([browser, config, str(port)], env=env, capture_output=True, timeout=20)
            assert requests[start:] == [("GET", path) for path in
                ("/material-fixture", "/api/me", "/api/state", "/api/me")], requests[start:]
            if expect_rejected:
                assert result.returncode == 5 and not result.stdout, result
                return None
            assert result.returncode == 0, result
            return json.loads(result.stdout)

        def import_packet(receipt):
            assert receipt["listed"] is True and receipt["account"] == "fixture-a" and receipt["tasks"] == ["991001"]
            # Feed exactly what the native Chromium process returned. Do not
            # reconstruct the task, identity or revision from the test's seed.
            packet.write_text(json.dumps(receipt["snapshot"], ensure_ascii=False), encoding="utf-8")
            result = subprocess.run([importer, working, packet, "--create-fixture"],
                                    env=env, capture_output=True, timeout=15)
            assert result.returncode == 0, result
            row, = json.loads(result.stdout)
            assert row["workspace"] == "ready", row
            return int(row["project"])

        if same_window:
            visible = subprocess.run([window, "--same-window-import-contract", working, config, str(port)],
                                     env=env, cwd=root, capture_output=True, timeout=65)
            assert visible.returncode == 0, visible
            assert visible.stdout.startswith(b"Single-window asynchronous import"), visible
            assert requests == [("GET", path) for path in
                ("/material-fixture", "/api/me", "/api/state", "/api/me")] * 3, requests
            with closing(sqlite3.connect(working)) as db:
                rows = db.execute("SELECT project_id FROM original_site_bindings "
                                  "WHERE account_username='fixture-a' AND task_id='991001'").fetchall()
                assert len(rows) == 1
                first = rows[0][0]
            stable = sha256(working.read_bytes()).digest()
        else:
            first = import_packet(read_browser())
            assert import_packet(read_browser()) == first
            stable = sha256(working.read_bytes()).digest()
            account_reads = 0
            switching = True
            assert read_browser(expect_rejected=True) is None
            assert sha256(working.read_bytes()).digest() == stable
        with closing(sqlite3.connect(working)) as db:
            assert db.execute("SELECT id,status FROM projects WHERE id!=? ORDER BY id", (first,)).fetchall() == existing
            assert db.execute("SELECT * FROM delivery_events").fetchall() == history
            assert db.execute("SELECT task_id, project_id FROM original_site_bindings WHERE account_username='fixture-a'").fetchall() == [("991001", first)]
            assert db.execute("SELECT path FROM project_workspaces WHERE project_id=?", (first,)).fetchone() == (
                str(root / f"fixture-project-{first}").replace("\\", "/"),)
        if not same_window:
            visible = subprocess.run([window, "--imported-workspace-contract", working, "registered"],
                                     env=env, cwd=root, capture_output=True, timeout=20)
            assert visible.returncode == 0, visible
        assert stable == sha256(working.read_bytes()).digest()
        assert before == sha256(source.read_bytes()).digest()
        assert all(method == "GET" for method, _ in requests)
        print("Native Windows browser to imported database and Qt window: one authorized task, idempotent refresh, switched account rejected, no server writes")


if __name__ == "__main__":
    exercise(*map(Path, sys.argv[1:4]), same_window=sys.argv[4:] == ["--same-window"])
