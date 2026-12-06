"""Verify recovery in the native C++ test board without changing its local SQLite database."""
import hashlib
import subprocess
import sqlite3
from contextlib import closing
from http.cookies import SimpleCookie
import json
import secrets
import sys
import tempfile
from pathlib import Path
from threading import local

from test_native_webengine_loopback import MATERIAL, ORIGINAL, TASKS, serve

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))
from create_fixture import create_fixture


def run(board, restored=False):
    board = Path(board)
    page_reads = 0
    cookie = secrets.token_urlsafe()
    request = local()
    issuing = restored

    def observe(_path, headers):
        received = SimpleCookie(headers.get("Cookie", ""))
        request.verified = ("workbox_fixture" in received and received["workbox_fixture"].value == cookie)

    def respond(method, path):
        nonlocal page_reads
        media = "application/json"
        if method == "GET" and path == "/material-fixture":
            page_reads += 1
            if not issuing and page_reads == 1:
                return 503, "text/html; charset=utf-8", b'<link rel="icon" href="data:,"><p>Unavailable</p>'
            page = f'<header id="who">Alias · {MATERIAL}</header><section id="work-items-v2">Tasks</section>'
            header = ("Set-Cookie", f"workbox_fixture={cookie}; Path=/; HttpOnly; Max-Age=600; SameSite=Strict")
            return (200, "text/html; charset=utf-8", page.encode(), header) if issuing else (
                200, "text/html; charset=utf-8", page.encode())
        if method == "GET" and path == "/api/me":
            account = {**ORIGINAL, "account": "fixture-b"} if page_reads == 4 else ORIGINAL
            return 200, media, {"user": account if not restored or request.verified else None}
        if method == "GET" and path == "/api/state":
            if restored and not request.verified:
                return 403, media, {}
            projects = [] if page_reads == 5 else TASKS if issuing else [*TASKS, {**TASKS[0], "id": "204"}]
            return 200, media, {"projects": projects}
        return 405, media, {}

    prefix = "wb-native-session-" if restored else "wb-native-board-"
    with tempfile.TemporaryDirectory(prefix=prefix) as folder, serve(respond, observe) as (port, requests):
        folder = Path(folder)
        database = folder / "board.db"
        create_fixture(database)
        with closing(sqlite3.connect(database)) as db, db:
            db.execute("UPDATE projects SET name = ?", ("Shared title",))
            if restored:
                db.execute("UPDATE projects SET status = ? WHERE id = 1", ("待交付",))
        baseline = hashlib.sha256(database.read_bytes()).digest()
        config = folder / "profile.json"
        config.write_text('{"version":1,"locators":{"materialList":"work-items-v2"}}', encoding="utf-8")
        sequence = [("GET", path) for path in ("/material-fixture", "/api/me", "/api/state", "/api/me")]
        if restored:
            helper = board.with_name("native_webengine_loopback" + board.suffix)
            first = subprocess.run([helper, str(config), str(port), str(folder)], capture_output=True, timeout=18)
            assert first.returncode == 0 and json.loads(first.stdout)["tasks"] == ["201"], first.returncode
            assert requests == sequence, requests
            issuing = False
            page_reads = 0
        start = len(requests)
        args = [board, str(database), str(config), str(port)]
        if restored:
            args.append(str(folder))
        result = subprocess.run(args, capture_output=True, timeout=65)
        assert result.returncode == 0 and result.stdout.startswith(b"unavailable"), (result, requests)
        assert requests[start:] == [("GET", "/material-fixture")] + sequence * 4, requests
        assert hashlib.sha256(database.read_bytes()).digest() == baseline
    print(result.stdout.decode().strip(), "| SQLite unchanged; no writes to test site")
    if restored:
        print("new task appeared after one retry in the restarted board; restored homepage issued no cookie")


if __name__ == "__main__":
    run(sys.argv[1])
    run(sys.argv[1], restored=True)
