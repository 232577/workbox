"""Check anonymous native WebEngine reads through the ordinary app window."""
import hashlib
import json
import sqlite3
import subprocess
import sys
import tempfile
import time
from contextlib import closing
from pathlib import Path

from test_native_webengine_loopback import serve

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))
from create_fixture import create_fixture


def api_response(scenario, path, me_reads):
    if path == "/api/me":
        user = {"account": "Fixture-A", "name": "Alias", "role": "材料", "mustChange": False}
        if scenario == "api-expired":
            user["mustChange"] = True
        if scenario == "api-switch" and me_reads == 2:
            user["account"] = "fixture-b"
        return 200, "application/json", {"user": user}
    assert path == "/api/state", path
    if scenario == "api-redirect":
        return 302, "application/json", "/account"
    own = {"id": 203, "name": "Already done", "matOwner": " Fixture-A ", "matOwnerName": "Alias",
           "matStatus": "材料完成", "lastOperatedAt": "2026-12-12T13:00:00.000002+0800",
           "updatedAt": "2026-12-12T05:00:00Z", "updated": "ignore this preprocessed field"}
    if scenario == "api-secondary":
        own["lastOperatedAt"] = None
        own.pop("matOwnerName")
    if scenario == "api-invalid-time":
        own["lastOperatedAt"] = "invalid"
    if scenario == "api-foreign":
        own.update(matOwner="fixture-b", ownerAccount="fixture-a")
    other = {**own, "id": "203" if scenario == "api-duplicate" else "0203", "matOwner": "fixture-b"}
    state = {"projects": [other, own]}
    if scenario == "api-partial":
        state["total"] = 3
    return 200, "text/html" if scenario == "api-html" else "application/json", state


def run(binary, scenario):
    probes = 0
    lists = 0
    me_reads = 0
    api = scenario.startswith("api-")
    owner = {"username": "fixture-a", "name": "Alias", "role": "材料", "version": 1}

    def respond(method, path):
        nonlocal probes, lists, me_reads
        if method != "GET":
            return 405, "application/json", {}
        if path == "/account":
            probes += 1
            actor = {**owner, "username": "fixture-b"} if scenario == "switch" and probes == 2 else owner
            if scenario == "rename" and probes == 4:
                actor = {**owner, "name": "Alias B"}
            if scenario == "api-visible" and probes == 2:
                actor = {**owner, "version": 2}
            return 200, "application/json", actor
        if api:
            me_reads += int(path == "/api/me")
            return api_response(scenario, path, me_reads)
        if path == "/board":
            lists += 1
            if scenario == "refresh" and lists == 2:
                time.sleep(0.35)
            if scenario == "timeout" and lists == 2:
                time.sleep(4.8)
            rows = [{"id": "203", "title": "Already done", "owner": "Alias",
                     "ownerAccount": "fixture-b" if scenario == "foreign" else "fixture-a",
                     "updated": "2026-12-12T05:00:00Z", "status": "材料完成"}]
            if scenario == "compact-offset":
                rows[0]["updated"] = "2026-12-12T13:00:00+0800"
            if scenario == "refresh" and lists > 1:
                when = {2: "2026-12-12T04:00:00Z", 3: "2026-12-12T06:00:00Z", 4: "2026-12-12T07:00:00Z"}[lists]
                rows[0].update(updated=when, status="预审退回")
            if scenario == "cross-duplicate":
                rows.append({**rows[0], "id": 203, "ownerAccount": "fixture-b"})
            partial = scenario == "partial" or scenario == "refresh" and lists == 3
            return 200, "application/json", {"account": owner, "rows": rows, "total": len(rows) + int(partial)}
        return 404, "application/json", {}

    cache = []
    with tempfile.TemporaryDirectory(prefix="wb-main-board-") as temp, serve(
            respond, lambda _, headers: cache.append(headers.get("Cache-Control", ""))) as (port, requests):
        source = Path(temp) / ("anonymous-browser-board-api.db" if api else
                               "anonymous-browser-board-refresh.db" if scenario in ("refresh", "timeout", "rename")
                               else "anonymous-browser-board.db")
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
        report_path = source.with_name("result.json")
        assert report_path.is_file(), (scenario, result, requests)
        report = json.loads(report_path.read_text(encoding="utf-8"))
        rejection = {
            "partial": ("incomplete", 3),
            "cross-duplicate": ("incomplete", 3),
            "foreign": ("owner", 3),
            "switch": ("identity", 3),
            "rename": ("identity", 6),
            "timeout": ("timeout", 5),
            "api-expired": ("identity", 2),
            "api-switch": ("identity", 4),
            "api-visible": ("identity", 5),
            "api-duplicate": ("incomplete", 5),
            "api-partial": ("incomplete", 5),
            "api-redirect": ("invalid", 3),
            "api-html": ("invalid", 3),
        }.get(scenario)
        assert result.returncode == (9 if rejection else 0), (scenario, result, requests, report)
        if rejection:
            assert (report.get("rejection"), report.get("read")) == rejection, (scenario, report)
            del report["rejection"], report["read"]
        if scenario == "refresh":
            assert report.pop("uiTicksWhileReading") >= 5, report
            assert report == {"websiteCompletedCards": 0, "rounds": [
                {"accepted": True, "cards": 1}, {"accepted": True, "cards": 1},
                {"accepted": False, "cards": 1}, {"accepted": True, "cards": 0},
            ]}, report
        elif scenario in ("timeout", "rename"):
            ticks = report.pop("uiTicksWhileReading")
            if scenario == "timeout":
                assert ticks >= 20, report
            assert report == {"websiteCompletedCards": 0, "rounds": [
                {"accepted": True, "cards": 1}, {"accepted": False, "cards": 0},
            ]}, report
        else:
            success = scenario in ("good", "compact-offset", "api-good", "api-secondary")
            assert report == {"websiteCompletedCards": int(success)}, (scenario, report)
        cycle = [("GET", route) for route in ("/account", "/board", "/account")]
        expected = cycle * 4 if scenario == "refresh" else cycle + cycle[:2] if scenario == "timeout" else cycle
        if scenario == "rename":
            expected = cycle * 2
        if api:
            routes = ("/account", "/api/me", "/api/state", "/api/me", "/account")
            expected = [("GET", route) for route in routes[:rejection[1] if rejection else None]]
            assert all("no-store" in value for value in cache), (scenario, cache)
        assert requests == expected, requests
        assert hashlib.sha256(source.read_bytes()).digest() == snapshot
        assert not any(path.exists() for path in sidecars)


if __name__ == "__main__":
    for name in ("good", "compact-offset", "partial", "foreign", "switch", "rename", "refresh", "timeout",
                 "cross-duplicate", "api-good", "api-secondary", "api-invalid-time", "api-foreign",
                 "api-duplicate", "api-partial", "api-switch", "api-visible", "api-expired",
                 "api-redirect", "api-html"):
        run(Path(sys.argv[1]), name)
