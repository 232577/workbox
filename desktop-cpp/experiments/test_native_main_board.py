"""Check anonymous native WebEngine reads through the ordinary app window."""
import hashlib
import json
import sqlite3
import subprocess
import sys
import tempfile
from contextlib import closing
from pathlib import Path

from test_native_webengine_loopback import serve

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))
from create_fixture import create_fixture


def run(binary, scenario):
    probes = 0
    owner = {"username": "fixture-a", "name": "Alias", "role": "材料", "version": 1}

    def respond(method, path):
        nonlocal probes
        if method != "GET":
            return 405, "application/json", {}
        if path == "/account":
            probes += 1
            actor = {**owner, "username": "fixture-b"} if scenario == "switch" and probes == 2 else owner
            return 200, "application/json", actor
        if path == "/board":
            rows = [{"id": "203", "title": "Already done", "owner": "Alias",
                     "ownerAccount": "fixture-b" if scenario == "foreign" else "fixture-a",
                     "updated": "2026-12-12T05:00:00Z", "status": "材料完成"}]
            return 200, "application/json", {"account": owner, "rows": rows,
                                               "total": 2 if scenario == "partial" else 1}
        return 404, "application/json", {}

    with tempfile.TemporaryDirectory(prefix="wb-main-board-") as temp, serve(respond) as (port, requests):
        source = Path(temp) / "anonymous-browser-board.db"
        create_fixture(source)
        with closing(sqlite3.connect(source)) as db, db:
            cols = {col[1] for col in db.execute("PRAGMA table_info(original_site_bindings)")}
            for col in ("website_observed_at", "website_completed_revision", "source_copy_alias", "return_revision"):
                if col not in cols:
                    db.execute(f"ALTER TABLE original_site_bindings ADD COLUMN {col} TEXT NOT NULL DEFAULT ''")
            db.execute("DELETE FROM original_site_bindings WHERE project_id=2")
            db.execute("UPDATE projects SET name='Already done',status='待开发' WHERE id=2")
            db.execute("""INSERT INTO original_site_bindings
                (account_username,task_id,project_id,title,revision,stage)
                VALUES ('fixture-a','203',2,'Already done','before','进行中')""")
        # The fixture source is single-file and immutable in this probe. Do
        # not mistake inherited WAL housekeeping for a business-data write.
        with closing(sqlite3.connect(source)) as db:
            assert db.execute("PRAGMA journal_mode=DELETE").fetchone() == ("delete",)
        sidecars = [source.with_name(source.name + suffix) for suffix in ("-wal", "-shm", "-journal")]
        assert not any(path.exists() for path in sidecars)
        snapshot = hashlib.sha256(source.read_bytes()).digest()
        result = subprocess.run([binary, "--native-board-fixture", str(port), source],
                                capture_output=True, timeout=18)
        assert result.returncode == (0 if scenario == "good" else 9), (scenario, result, requests)
        report = json.loads(source.with_name("result.json").read_text(encoding="utf-8"))
        assert report == {"websiteCompletedCards": int(scenario == "good")}, (scenario, report)
        assert requests == [("GET", route) for route in ["/account", "/board", "/account"]], requests
        assert hashlib.sha256(source.read_bytes()).digest() == snapshot
        assert not any(path.exists() for path in sidecars)


if __name__ == "__main__":
    for name in ("good", "partial", "foreign", "switch"):
        run(Path(sys.argv[1]), name)
