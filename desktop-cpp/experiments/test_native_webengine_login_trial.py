"""Exercise an isolated native login form without any real account or stored credentials."""
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from urllib.parse import parse_qs
import subprocess
import sys


START = "/fixture-saved-login"
POST = "/fixture-login-submit"
FINISH = "/fixture-established"
EXPECTED = {"fixture_user": ["fixture-material"], "fixture_pass": ["fixture-password-not-real"]}


@contextmanager
def fixture(kind, alternate_port=None):
    calls = []
    received = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def page(self, html):
            payload = ('<!doctype html><meta charset="utf-8"><link rel="icon" href="data:,">' + html).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def do_GET(self):
            calls.append(("GET", self.path))
            if self.path == FINISH and "fixture-signed=1" in self.headers.get("Cookie", ""):
                who = "fixture-someone-else" if kind == "wrong-account" else "fixture-material"
                self.page(f'<p id="fixture-verified-account">{who}</p>')
            elif self.path == START and kind in {"already", "other"}:
                who = "fixture-material" if kind == "already" else "fixture-someone-else"
                self.page(f'<p id="fixture-verified-account">{who}</p>')
            elif self.path == START:
                draft = " value=fixture-draft" if kind == "draft" else ""
                self.page(f'<form id="fixture-form" action="{POST}" method="post">'
                          f'<input name="fixture_user"{draft}><input name="fixture_pass" type="password">'
                          '<button type="submit">Sign in to fixture</button></form>')
            else:
                self.send_error(404)

        def do_POST(self):
            calls.append(("POST", self.path))
            if self.path != POST:
                self.send_error(405)
                return
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 512:
                self.send_error(400)
                return
            fields = parse_qs(self.rfile.read(length).decode("ascii"))
            received.append(fields)
            if fields != EXPECTED or kind == "rejected":
                self.page("<p>Fixture sign-in rejected.</p>")
                return
            self.send_response(303)
            self.send_header("Location", f"http://127.0.0.1:{alternate_port}{FINISH}" if alternate_port else FINISH)
            self.send_header("Set-Cookie", "fixture-signed=1; Path=/; HttpOnly; SameSite=Strict")
            self.send_header("Content-Length", "0")
            self.end_headers()

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    worker = Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        yield server.server_port, calls, received
    finally:
        server.shutdown()
        server.server_close()
        worker.join()


def verify(probe):
    for kind, mode, status, posted, followed in (
        ("anonymous", "not-saved", b"manual", False, False),
        ("already", "saved", b"ready", False, False),
        ("other", "saved", b"manual", False, False),
        ("draft", "saved", b"manual:draft-preserved", False, False),
        ("anonymous", "deadline", b"unavailable", False, False),
        ("anonymous", "saved", b"ready", True, True),
        ("rejected", "saved", b"manual", True, False),
        ("wrong-account", "saved", b"manual", True, True),
    ):
        with fixture(kind) as (port, history, received):
            result = subprocess.run([probe, str(port), mode], capture_output=True, timeout=15)
        expected = [("GET", START)] + ([("POST", POST)] if posted else []) + ([("GET", FINISH)] if followed else [])
        assert result.returncode == 0 and result.stdout.strip() == status, (kind, result, history)
        assert history == expected and received == ([EXPECTED] if posted else []), (kind, history)
        print(kind, mode, status.decode())
    with fixture("alternate") as (other_port, foreign, _), fixture("redirect", other_port) as (port, history, received):
        result = subprocess.run([probe, str(port), "saved"], capture_output=True, timeout=15)
    assert result.returncode == 0 and result.stdout.strip() == b"unavailable", (result, history)
    assert history == [("GET", START), ("POST", POST)] and received == [EXPECTED] and not foreign
    print("9 browser cases; no cross-origin request; only the fake form submitted on its test origin")


if __name__ == "__main__":
    verify(sys.argv[1])
