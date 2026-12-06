"""Verify recovery in the native C++ test board without changing its local SQLite database."""
import hashlib
import subprocess
import sqlite3
from contextlib import closing
import sys
import tempfile
from pathlib import Path

from test_native_webengine_loopback import MATERIAL, ORIGINAL, TASKS, serve

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))
from create_fixture import create_fixture


def run(board):
    page_reads = 0
    def respond(method, path):
        nonlocal page_reads
        media = "application/json"
        if method == "GET" and path == "/material-fixture":
            page_reads += 1
            if page_reads == 1:
                return 503, media, {}
            page = f'<header id="who">Alias · {MATERIAL}</header><section id="work-items-v2">Tasks</section>'
            return 200, "text/html; charset=utf-8", page.encode()
        if method == "GET" and path == "/api/me":
            account = {**ORIGINAL, "account": "fixture-b"} if page_reads == 4 else ORIGINAL
            return 200, media, {"user": account}
        if method == "GET" and path == "/api/state":
            projects = [] if page_reads == 5 else [*TASKS, {**TASKS[0], "id": "204"}]
            return 200, media, {"projects": projects}
        return 405, media, {}

    with tempfile.TemporaryDirectory(prefix="wb-native-board-") as folder, serve(respond) as (port, requests):
        folder = Path(folder)
        database = folder / "board.db"
        create_fixture(database)
        with closing(sqlite3.connect(database)) as db, db:
            db.execute("UPDATE projects SET name = ?", ("Shared title",))
        baseline = hashlib.sha256(database.read_bytes()).digest()
        config = folder / "profile.json"
        config.write_text('{"version":1,"locators":{"materialList":"work-items-v2"}}', encoding="utf-8")
        result = subprocess.run([board, str(database), str(config), str(port)], capture_output=True, timeout=80)
        assert result.returncode == 0 and result.stdout.startswith(b"unavailable"), (result, requests)
        assert requests == [("GET", "/material-fixture")] + [
            ("GET", path) for path in ("/material-fixture", "/api/me", "/api/state", "/api/me")
        ] * 4, requests
        assert hashlib.sha256(database.read_bytes()).digest() == baseline
    print(result.stdout.decode().strip(), "| SQLite unchanged; no writes to test site")


if __name__ == "__main__":
    run(sys.argv[1])
