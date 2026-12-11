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


def run_completion(board, *, switch_account=False, returned=False, stale=False):
    account_reads = 0

    def respond(method, path):
        nonlocal account_reads
        if method != "GET":
            return 405, "application/json", {}
        if path == "/material-fixture":
            return 200, "text/html; charset=utf-8", (
                f'<meta charset="utf-8"><header id="who">Alias · {MATERIAL}</header>'
                '<section id="work-items-v2">Tasks</section>').encode()
        if path == "/api/me":
            account_reads += 1
            actor = {**ORIGINAL, "account": "fixture-b"} if switch_account and account_reads == 2 else ORIGINAL
            return 200, "application/json", {"user": actor}
        if path == "/api/state":
            if returned:
                when = "2026-11-30T16:01:20Z" if stale else "2026-12-01T15:00:00Z"
                row = {**TASKS[2], "updated": when, "matStatus": "预审退回"}
                return 200, "application/json", {"projects": [*TASKS[:2], row, *TASKS[3:]]}
            return 200, "application/json", {"projects": TASKS}
        return 404, "application/json", {}

    with tempfile.TemporaryDirectory(prefix="wb-native-completion-") as scratch, serve(respond) as (port, requests):
        folder = Path(scratch)
        source = folder / "anonymous-browser-completion.db"
        create_fixture(source)
        with closing(sqlite3.connect(source)) as db, db:
            present = {r[1] for r in db.execute("PRAGMA table_info(original_site_bindings)")}
            for name in ("website_observed_at", "website_completed_revision", "source_copy_alias", "return_revision"):
                if name not in present:
                    db.execute(f"ALTER TABLE original_site_bindings ADD COLUMN {name} TEXT NOT NULL DEFAULT ''")
            db.execute("DELETE FROM original_site_bindings WHERE project_id=2")
            db.execute("""INSERT INTO original_site_bindings
                (account_username,task_id,project_id,title,revision,stage,website_observed_at)
                VALUES ('fixture-a','203',2,'Already done','before','进行中','2026-11-29T00:00:00.000000+00:00')""")
            db.execute("UPDATE projects SET status='待开发' WHERE id=2")
            if returned:
                revision = "observed-" + "a" * 64
                db.execute("""UPDATE original_site_bindings SET available=0,stage='材料完成',
                              website_observed_at='2026-11-30T16:01:20.000000+00:00',
                              revision=?,website_completed_revision=? WHERE project_id=2""",
                           (revision, revision))
        before = hashlib.sha256(source.read_bytes()).digest()
        config = folder / "profile.json"
        config.write_text('{"version":1,"locators":{"materialList":"work-items-v2"}}', encoding="utf-8")
        first = subprocess.run([board, "--return-fixture" if returned else "--completion-fixture",
                                source, config, str(port)],
                               capture_output=True, timeout=28)
        saved = folder / "completed-trial" / "workbox-trial.db"
        assert requests == [("GET", path) for path in ("/material-fixture", "/api/me", "/api/state", "/api/me")]
        if switch_account:
            assert first.returncode == 17 and not saved.parent.exists(), (first, requests)
            assert hashlib.sha256(source.read_bytes()).digest() == before
            return
        if stale:
            assert first.returncode == 21 and not saved.parent.exists(), (first, requests)
            assert hashlib.sha256(source.read_bytes()).digest() == before
            return
        assert first.returncode == 0 and b"updated-same-window" in first.stdout, (first, requests)
        with closing(sqlite3.connect(saved)) as db, closing(sqlite3.connect(source)) as baseline:
            marker = db.execute("""SELECT available,stage,website_completed_revision,revision,
                                   website_observed_at,return_revision
                                   FROM original_site_bindings WHERE project_id=2""").fetchone()
            if returned:
                assert marker[0:3] == (1, "预审退回", "") and marker[4:] == (
                    "2026-12-01T15:00:00.000000+00:00", marker[3]), marker
            else:
                assert marker[0:2] == (0, "材料完成") and marker[2] == marker[3] and marker[4] == (
                    "2026-11-30T16:01:20.000000+00:00"), marker
            for query in ("SELECT * FROM original_site_bindings WHERE project_id<>2 ORDER BY project_id",
                          "SELECT * FROM projects ORDER BY id", "SELECT * FROM delivery_events ORDER BY id"):
                assert db.execute(query).fetchall() == baseline.execute(query).fetchall()
        second = subprocess.run([board, "--return-readback" if returned else "--completion-readback", saved],
                                capture_output=True, timeout=18)
        assert second.returncode == 0 and b"reopened" in second.stdout, second
        assert hashlib.sha256(source.read_bytes()).digest() == before
    print("verified anonymous browser completion reopened in a separate native board; only expected GETs")


if __name__ == "__main__":
    run(sys.argv[1])
    run(sys.argv[1], restored=True)
    run_completion(sys.argv[1])
    run_completion(sys.argv[1], switch_account=True)
    run_completion(sys.argv[1], returned=True)
    run_completion(sys.argv[1], returned=True, stale=True)
    run_completion(sys.argv[1], returned=True, switch_account=True)
