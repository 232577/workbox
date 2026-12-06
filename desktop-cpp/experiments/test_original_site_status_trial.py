"""Exercise WS07 guarded completion and confirmed read-back on a local fixture."""
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread


def scenario(tool, case, expected, count):
    stage = "working"
    posts = []
    checks = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def respond(self, status, payload):
            data = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            checks.append(self.path)
            assert self.headers["X-WorkBox-Test-Scope"] == "anonymous-status-v1"
            assert self.path == "/fixture/current-task"
            self.respond(200, {"id": "201", "account": "fixture-b" if case == "wrong-account" else "fixture-a",
                               "owner": "fixture-a", "title": "Shared title", "revision": "fixture-r7", "stage": stage})

        def do_POST(self):
            nonlocal stage
            assert self.headers["X-WorkBox-Test-Scope"] == "anonymous-status-v1"
            assert self.path == "/fixture/complete-material"
            posted = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            posts.append(posted)
            assert posted == {"id":"201","account":"fixture-a","revision":"fixture-r7","event":73}
            if case != "lost-unchanged":
                stage = "completed"
            self.respond(503 if case.startswith("lost-") else 200, {})

    with TemporaryDirectory(prefix="wb-status-") as folder, ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        root = Path(folder).resolve(strict=True)
        original = b"anonymous archive reference bytes"
        file = root / "archive-fixture.txt"
        file.write_bytes(original)
        digest = sha256(original).hexdigest()
        (root / "archive-proof.json").write_text(json.dumps({
            "project":17, "event":73, "task":"201", "account":"fixture-a", "revision":"fixture-r7",
            "sha256": ("0"*64 if case == "wrong-proof" else digest)
        }), encoding="utf8")
        thread = Thread(target=server.serve_forever,daemon=True)
        thread.start()
        env = {**os.environ, **dict.fromkeys(("TMPDIR","TMP","TEMP"),str(root.parent))}
        try:
            for _ in range(2):
                run = subprocess.run([tool,str(root),str(server.server_port)], env=env, cwd=root,
                                     capture_output=True, timeout=10, check=True)
                assert run.stdout.decode().strip() == expected, run
            assert len(posts) == count, posts
            assert bool(checks) == (case != "wrong-proof"), checks
            assert file.read_bytes() == original
            assert (root / "attempt.json").is_file() == bool(posts)
        finally:
            server.shutdown()
            thread.join()


if __name__ == "__main__":
    for case, result, count in (("success","verified",1),("lost-applied","verified",1),
                                ("lost-unchanged","pending",1),("wrong-account","refused",0),
                                ("wrong-proof","refused",0)):
        scenario(Path(sys.argv[1]).resolve(),case,result,count)
    print("WS07: five local-only cases; verified by read-back, ambiguity never reposts.")
