"""Disposable proof that a second reader receives the same archived Word bytes."""
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event, Thread
from time import sleep
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tests" / "team_delivery"))
from anonymous_document import make_document


BUSINESS = "2165c503-fd58-4cc9-bc8b-64e743995ef3"
MATERIAL = "3ba7f560-5fbc-4d18-899e-326dde26397b"
MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
CASES = ("same", "wrong-event", "wrong-reader", "absent", "same-size-change", "truncated",
         "extra", "redirect", "wrong-type", "local-change", "revoked-after-download",
         "changed-event-after-download", "local-change-on-final-receipt")
HANDOFF_CASES = ("confirmed", "lost-ack", "unknown-not-applied", "site-mismatch", "office-revoked",
                 "invalid-prior-marker", "wrong-completion-readback", "contended")


def case(tool, name):
    with TemporaryDirectory(prefix="wb-office-proof-") as folder:
        root = Path(folder).resolve(strict=True)
        original, archive = root / "source.docx", root / "archived-27.docx"
        make_document(original)
        shutil.copyfile(original, archive)
        contents = archive.read_bytes()
        digest = sha256(contents).hexdigest()
        changed = contents[:31] + bytes((contents[31] ^ 1,)) + contents[32:]
        assert len(changed) == len(contents) and changed != contents
        reads = []
        writes = []
        final_read_cases = ("same", "revoked-after-download", "changed-event-after-download",
                            "local-change-on-final-receipt")

        class Office(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def respond(self, code, payload, mime, **headers):
                self.send_response(code)
                self.send_header("Content-Type", mime)
                self.send_header("Content-Length", str(len(payload)))
                self.send_header("Cache-Control", "no-store")
                for key, value in headers.items():
                    self.send_header(key, value)
                self.end_headers()
                try:
                    self.wfile.write(payload)
                except (ConnectionResetError, BrokenPipeError):
                    pass  # Bounded reader may reject a larger body before consuming it.

            def do_GET(self):
                assert self.headers.get("Authorization") == "Bearer anonymous-office-reader-2026"
                reads.append(self.path)
                if self.path == "/fixture/code-receipt/" + BUSINESS:
                    final_read = reads.count(self.path) == 2
                    payload = dict(viewer="anonymous-code-reader", business=BUSINESS, event=27,
                                   title="Anonymous manual 27", material=MATERIAL, ready=True)
                    if name == "wrong-event" or (final_read and name == "changed-event-after-download"):
                        payload["event"] = 28
                    if name == "wrong-reader":
                        payload["viewer"] = "anonymous-other-reader"
                    if name == "absent" or (final_read and name == "revoked-after-download"):
                        payload["ready"] = False
                    if final_read and name == "local-change-on-final-receipt":
                        archive.write_bytes(changed)
                    self.respond(200, json.dumps(payload).encode(), "application/json")
                    return
                if self.path == "/fixture/manual-copy/" + BUSINESS + "/" + MATERIAL:
                    if name == "redirect":
                        self.respond(307, b"", MIME, Location="/must-not-follow")
                        return
                    if name == "local-change":
                        archive.write_bytes(changed)
                    body = {"same-size-change": changed, "truncated": contents[:-1],
                            "extra": contents+b"x"}.get(name, contents)
                    self.respond(200, body, "text/plain" if name == "wrong-type" else MIME)
                    return
                self.respond(404, b"", "text/plain")

            def do_POST(self):
                writes.append(self.path)
                self.respond(405, b"", "text/plain")

        env = {**os.environ, **dict.fromkeys(("TMP", "TEMP", "TMPDIR"), str(root.parent))}
        with ThreadingHTTPServer(("127.0.0.1",0),Office) as server:
            thread = Thread(target=server.serve_forever,daemon=True)
            thread.start()
            try:
                trial = subprocess.run([str(tool),f"http://127.0.0.1:{server.server_port}",str(root),digest],
                                       cwd=tool.parent,env=env,capture_output=True,text=True,timeout=10,check=True)
            finally:
                server.shutdown()
                thread.join(3)
        assert trial.stdout.strip() == ("verified" if name=="same" else "review"), (name,trial)
        expected=["/fixture/code-receipt/"+BUSINESS]
        if name not in ("wrong-event","wrong-reader","absent"):
            expected.append("/fixture/manual-copy/"+BUSINESS+"/"+MATERIAL)
        if name in final_read_cases:
            expected.append("/fixture/code-receipt/"+BUSINESS)
        assert reads == expected and not writes, (name,reads,writes)
        assert original.read_bytes() == contents
        local_changed = name in ("local-change", "local-change-on-final-receipt")
        assert archive.read_bytes() == (changed if local_changed else contents)


def handoff_case(tool, name, board=None):
    with TemporaryDirectory(prefix="wb-office-proof-") as folder, \
         TemporaryDirectory(prefix="wb-native-delivery-oracle-") as board_folder:
        root = Path(folder).resolve(strict=True)
        archive, marker = root / "archived-27.docx", root / "attempt-27.json"
        make_document(archive)
        contents = archive.read_bytes()
        digest = sha256(contents).hexdigest()
        office_path = "/fixture/code-receipt/" + BUSINESS
        copy_path = "/fixture/manual-copy/" + BUSINESS + "/" + MATERIAL
        state_path = "/fixture/origin/task/301"
        update_path = state_path + "/complete"
        binding = dict(task=301, account="anonymous-site-worker", revision="fixture-round-1",
                       business=BUSINESS, event=27, material=MATERIAL, digest=digest)
        calls = []
        post_proofs = []
        site_state = "working"
        post_entered, post_release = Event(), Event()
        if board:
            from delivery_transaction_reference import marker_name, readback, test_snapshot
            board_root = Path(board_folder).resolve(strict=True)
            board_token = uuid4().hex
            (board_root / marker_name).write_text(board_token, encoding="ascii")
            test_snapshot(board_root)
            reference = Path(__file__).with_name("delivery_transaction_reference.py").resolve(strict=True)
            assert board.parent == tool.parent and board.name == "delivery_transaction_bridge_test.exe"
        if name == "invalid-prior-marker":
            marker.write_text("{}", encoding="utf-8")

        class Site(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def respond(self, code, payload, mime="application/json"):
                body = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
                self.send_response(code)
                self.send_header("Content-Type", mime)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                calls.append(("GET", self.path))
                auth = self.headers.get("Authorization")
                if self.path in (office_path, copy_path):
                    assert auth == "Bearer anonymous-office-reader-2026"
                else:
                    assert auth == "Bearer anonymous-origin-fixture-2026"
                if self.path == office_path:
                    revoked = name == "office-revoked" and ("GET", state_path) in calls
                    self.respond(200, dict(viewer="anonymous-code-reader", business=BUSINESS, event=27,
                                           title="Anonymous manual 27", material=MATERIAL, ready=not revoked))
                elif self.path == copy_path:
                    self.respond(200, contents, MIME)
                elif self.path == state_path:
                    row = dict(binding, state=site_state)
                    if name == "site-mismatch" or (name == "wrong-completion-readback" and site_state == "done"):
                        row["revision"] = "fixture-other-round"
                    self.respond(200, row)
                else:
                    self.respond(404, {})

            def do_POST(self):
                nonlocal site_state
                calls.append(("POST", self.path))
                body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                valid = (self.path == update_path and
                         self.headers.get("Authorization") == "Bearer anonymous-origin-fixture-2026" and
                         json.loads(body) == binding and marker.read_bytes() == body and
                         archive.read_bytes() == contents)
                if board:
                    valid = valid and readback(board_root, board_token, 3) == {
                        "project": 3, "event": 2, "site_pending": True
                    }
                    sleep(0.23)  # Keep the worker in flight long enough to measure the UI heartbeat.
                post_proofs.append(valid)
                if not valid:
                    self.respond(400, {})
                    return
                if name != "unknown-not-applied":
                    site_state = "done"
                if name == "contended":
                    post_entered.set()
                    assert post_release.wait(3), "concurrent local process did not finish"
                self.respond(503 if name in ("lost-ack", "unknown-not-applied") else 200, {})

        env = {**os.environ, **dict.fromkeys(("TMP", "TEMP", "TMPDIR"), str(root.parent))}
        with ThreadingHTTPServer(("127.0.0.1", 0), Site) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                args = [str(tool), f"http://127.0.0.1:{server.server_port}", str(root), digest, "--fixture-handoff"]
                def run(timeout=17):
                    return subprocess.run(args, cwd=tool.parent, env=env, capture_output=True,
                                          text=True, check=True, timeout=timeout).stdout.strip()
                expectation = "confirmed" if name in ("confirmed", "lost-ack", "contended") else "review"
                if board:
                    outcome = subprocess.run(
                        [str(board), sys.executable, str(reference), str(board_root), board_token,
                         "--ui-office", str(server.server_port), str(root), digest, expectation],
                        cwd=tool.parent, env={**env, "QT_QPA_PLATFORM": "windows"},
                        capture_output=True, text=True, timeout=35)
                    assert outcome.returncode == 0 and outcome.stdout.strip() == (
                        f"proof=office-ui outcome={expectation} platform=windows"), outcome
                    assert readback(board_root, board_token, 3) == {
                        "project": 3, "event": 2, "site_pending": True
                    }
                elif name == "contended":
                    with subprocess.Popen(args, cwd=tool.parent, env=env, stdout=subprocess.PIPE,
                                          stderr=subprocess.PIPE, text=True) as writer:
                        try:
                            assert post_entered.wait(5), "writer did not reach the fixture POST"
                            held_calls = list(calls)
                            assert held_calls[-1] == ("POST", update_path)
                            assert json.loads(marker.read_text(encoding="utf-8")) == binding
                            assert run(timeout=2) == "busy"
                            assert calls == held_calls, "contender made a request while writer was active"
                        finally:
                            post_release.set()
                            try:
                                stdout, stderr = writer.communicate(timeout=6)
                            except subprocess.TimeoutExpired:
                                writer.kill()
                                writer.communicate()
                                raise
                        assert writer.returncode == 0 and stdout.strip() == expectation, (stdout, stderr, calls)
                else:
                    assert run() == expectation, (name, "first", calls)
                first = list(calls)
                marker_before = marker.read_bytes() if marker.exists() else None
                assert run() == expectation, (name, "restart", calls)
            finally:
                server.shutdown()
                thread.join(3)
        submitted = name in ("confirmed", "lost-ack", "unknown-not-applied", "wrong-completion-readback", "contended")
        verify_copy = [("GET", office_path), ("GET", copy_path), ("GET", office_path)]
        first_expected = verify_copy if name == "invalid-prior-marker" else verify_copy+[("GET", state_path)]
        if submitted or name == "office-revoked":
            first_expected += [("GET", office_path)]
        if submitted:
            first_expected += [("POST", update_path), ("GET", state_path)]
        second_expected = verify_copy+[("GET", state_path)] if submitted else (
            [("GET", office_path)] if name == "office-revoked" else first_expected)
        assert first == first_expected and calls[len(first):] == second_expected, (name, calls)
        assert post_proofs == ([True] if submitted else []), (name, post_proofs)
        assert (marker.read_bytes() if marker.exists() else None) == marker_before
        assert archive.read_bytes() == contents


if __name__ == "__main__":
    executable=Path(sys.argv[1]).resolve(strict=True)
    if len(sys.argv) == 4 and sys.argv[2] == "--board-only":
        board = Path(sys.argv[3]).resolve(strict=True)
        for name in ("confirmed", "unknown-not-applied"):
            handoff_case(executable, name, board)
        print("Two visible board outcomes verified; active project and durable replay remain isolated.")
        raise SystemExit(0)
    for name in CASES:
        case(executable,name)
    print("One exact DOCX and fresh receipt verified; twelve mismatches blocked without any submission.")
    for name in HANDOFF_CASES:
        handoff_case(executable,name)
    print("Eight isolated status handoff scenarios verified with restart and no duplicate submit, including concurrent writers.")
