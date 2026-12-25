"""Run the native Qt executable against anonymous HTTP fixtures on localhost."""
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from threading import Event, Thread


MATERIAL = "\u6750\u6599"
ORIGINAL = {"account": "fixture-a", "name": "Alias", "role": MATERIAL,
            "version": 1, "mustChange": False}
TASKS = [
    {"id": "201", "name": "Shared title", "matOwner": "Fixture-A", "matOwnerName": "Alias",
     "updated": "2026-12-01", "matStatus": "\u5f85\u5236\u4f5c"},
    {"id": "202", "name": "Shared title", "matOwner": "fixture-b", "matOwnerName": "Alias",
     "updated": "2026-12-01", "matStatus": "\u5f85\u5236\u4f5c"},
    {"id": "203", "name": "Already done", "matOwner": "fixture-a", "matOwnerName": "Alias",
     "updated": "2026-12-01T00:01:20+08:00", "matStatus": "\u5df2\u5b8c\u6210"},
    {"id": "205", "name": "Material done", "matOwner": "fixture-a", "matOwnerName": "Alias",
     "updated": "2026-12-02T23:59:00.123456-02:00", "matStatus": "\u6750\u6599\u5b8c\u6210"},
    {"id": "206", "name": "Other state", "matOwner": "fixture-a", "matOwnerName": "Alias",
     "updated": "2026-12-02", "matStatus": "\u65b0\u72b6\u6001"},
    {"id": "207", "name": "Other account", "matOwner": "fixture-b", "matOwnerName": "Alias",
     "updated": "2026-12-02T12:00:30Z", "matStatus": "\u6750\u6599\u5b8c\u6210"},
    {"id": "208", "name": "Unknown time", "matOwner": "fixture-a", "matOwnerName": "Alias",
     "updated": "2026-12-02T12:00:30", "matStatus": "\u6750\u6599\u5b8c\u6210"},
    {"id": "209", "name": "Invalid time", "matOwner": "fixture-a", "matOwnerName": "Alias",
     "updated": "2026-02-29T00:00:00+08:00", "matStatus": "\u6750\u6599\u5b8c\u6210"},
    {"id": "210", "name": "Invalid midnight", "matOwner": "fixture-a", "matOwnerName": "Alias",
     "updated": "2026-12-02T24:00:00Z", "matStatus": "\u6750\u6599\u5b8c\u6210"},
]


@contextmanager
def serve(respond, observe=None):
    history = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def reply(self):
            history.append((self.command, self.path))
            if observe is not None:
                observe(self.path, self.headers)
            code, media, body, *headers = respond(self.command, self.path)
            self.send_response(code)
            for key, value in headers:
                self.send_header(key, value)
            if code == 302:
                self.send_header("Location", body)
                body = b""
            else:
                body = body if isinstance(body, bytes) else json.dumps(body).encode()
            self.send_header("Content-Type", media)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
                # Browser may cancel a request while closing; it remains in history.
                pass

        do_GET = do_POST = reply

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server.server_port, history
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def scenario(probe, config, mode, alternate_port):
    me_reads = 0
    state_reads = 0
    old_entered, new_entered, old_released = Event(), Event(), Event()
    media = "application/json"

    def source(method, path):
        nonlocal me_reads, state_reads
        if method != "GET":
            return 405, media, {}
        if path == "/material-fixture":
            if mode == "redirect":
                return 302, media, f"http://127.0.0.1:{alternate_port}/account"
            label = "Other account" if mode == "wrong-label" else f"Alias · {MATERIAL}"
            control = '<section id="work-items-v2">Anonymous task list</section>'
            if mode == "ambiguous":
                control *= 2
            # These attempts must not reach even the anonymous test servers.
            script = ("<script>globalThis.fixturePacket='wrong-world';"
                      "fetch('/api/me',{method:'POST'}).catch(()=>{});"
                      f"fetch('http://127.0.0.1:{alternate_port}/account').catch(()=>{{}});</script>")
            return 200, "text/html; charset=utf-8", (
                f'<!doctype html><meta charset="utf-8"><header id="who">{label}</header>{control}{script}'
            ).encode()
        if path == "/api/me":
            me_reads += 1
            if mode == "late-network" and me_reads == 2:
                assert old_entered.wait(7), "older request never reached the fixture"
            if mode == "signed-out" or (mode == "expired" and me_reads == 2):
                return 200, media, {"user": None}
            changes = ({"account": "fixture-b"} if mode == "switched" and me_reads == 2 else
                       {"version": 2} if mode == "generation" and me_reads == 2 else {})
            return 200, media, {"user": {**ORIGINAL, **changes}}
        if path == "/api/state":
            if mode == "late-network":
                state_reads += 1
                if state_reads == 1:
                    old_entered.set()
                    assert new_entered.wait(7), "reload's request never reached the fixture"
                    old_released.set()
                    return 200, media, {"projects": [{**TASKS[0], "id": "999"}]}
                new_entered.set()
                assert old_released.wait(7), "old request never reached its release point"
            projects = TASKS + TASKS[:1] if mode == "duplicate" else TASKS
            if mode in {"cross-duplicate", "foreign-duplicate", "distinct-text-id"}:
                # Only the foreign row changes. The same owned active and terminal
                # rows must survive projection, but not necessarily verification.
                foreign_id = {"cross-duplicate": 203, "foreign-duplicate": "207",
                              "distinct-text-id": "0203"}[mode]
                projects = TASKS + [{**TASKS[1], "id": foreign_id},
                                    {**TASKS[2], "id": "211", "matStatus": "预审退回"}]
            return 200, media, {"projects": projects}
        return 404, media, {}

    with serve(source) as (port, history):
        env = dict(os.environ, WORKBOX_ANONYMOUS_RELOAD_RACE="1" if mode == "reload-race" else "0",
                   WORKBOX_ANONYMOUS_LATE_NETWORK="1" if mode == "late-network" else "0")
        result = subprocess.run([probe, str(config), str(port)], capture_output=True, timeout=20, env=env)
    observed = [path for method, path in history if method == "GET"]
    assert all(method == "GET" for method, _ in history), (mode, history)
    mixed = mode in {"cross-duplicate", "foreign-duplicate", "distinct-text-id"}
    if mixed or mode in {"matching", "default", "ambiguous", "reload-race", "late-network"}:
        assert result.returncode == 0, (mode, result, history)
        assert result.stdout.startswith(b"{"), (mode, result, history)
        expected = {"account": "fixture-a", "tasks": ["201"], "listed": mixed or mode in {"matching", "reload-race", "late-network"},
                    "snapshot": {"account": {"username": "fixture-a", "name": "Alias",
                                             "role": MATERIAL, "version": 1},
                                 "rows": [{"id": "201", "title": "Shared title", "owner": "Alias",
                                           "updated": "2026-12-01", "status": TASKS[0]["matStatus"]}]}}
        actual = json.loads(result.stdout)
        if mixed:
            # Returned work remains in the owner's active list even without a verified event.
            expected["tasks"].append("211")
            expected["snapshot"]["rows"].append({
                "id": "211", "title": TASKS[2]["name"], "owner": "Alias",
                "updated": TASKS[2]["updated"], "status": "预审退回",
            })
        if mode in {"cross-duplicate", "foreign-duplicate"}:
            assert "completionSnapshot" not in actual and "returnSnapshot" not in actual, (mode, actual)
        elif expected["listed"]:
            if mixed:
                assert actual.pop("returnSnapshot", None) == {
                    "account": expected["snapshot"]["account"],
                    "rows": [{**expected["snapshot"]["rows"][-1],
                              "observedAt": "2026-11-30T16:01:20.000000+00:00"}],
                }, (mode, actual)
            completed = [{
                "id": source["id"], "title": source["name"], "owner": source["matOwnerName"],
                "updated": source["updated"], "status": source["matStatus"], "observedAt": observed_at,
            } for source, observed_at in (
                (TASKS[2], "2026-11-30T16:01:20.000000+00:00"),
                (TASKS[3], "2026-12-03T01:59:00.123456+00:00"),
            )]
            assert actual.pop("completionSnapshot", None) == {
                "account": expected["snapshot"]["account"], "rows": completed,
            }, (mode, "verified completion evidence is missing or wrong", actual)
        assert actual == expected, (mode, result)
    else:
        assert result.returncode == (4 if mode == "redirect" else 5) and not result.stdout, (
            mode, result, history)
    expected = ["/material-fixture"]
    if mode != "redirect":
        expected.append("/api/me")
    if mode not in {"redirect", "signed-out", "wrong-label"}:
        expected += ["/api/state", "/api/me"]
    if mode == "late-network":
        assert old_released.is_set() and observed.count("/material-fixture") == 2
        boundary = observed.index("/material-fixture", 1)
        assert sorted(observed[:boundary]) == sorted(expected) and observed[boundary:] == expected, history
    else:
        assert observed == expected * (2 if mode == "reload-race" else 1), (mode, history)
    print(mode)


def run(probe):
    with tempfile.TemporaryDirectory(prefix="wb-native-loopback-") as scratch, \
            serve(lambda *_: (200, "application/json", {})) as (other_port, other_requests):
        valid = Path(scratch) / "profile.json"
        valid.write_text('{"version":1,"locators":{"materialList":"work-items-v2"}}', encoding="utf-8")
        for mode in ("matching", "default", "ambiguous", "signed-out", "wrong-label",
                     "switched", "expired", "generation", "duplicate", "redirect", "reload-race", "late-network",
                     "cross-duplicate", "foreign-duplicate", "distinct-text-id"):
            scenario(probe, valid.with_name("missing.json") if mode == "default" else valid, mode, other_port)
        assert other_requests == [], other_requests
    print("15 native loopback cases; only expected GETs; no cross-origin requests")


if __name__ == "__main__":
    run(sys.argv[1])
