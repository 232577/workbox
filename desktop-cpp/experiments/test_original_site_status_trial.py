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


def scenario(tool, case, expected, count, browser=False):
    stage = "working"
    posts = []
    checks = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def respond(self, status, payload, mime="application/json"):
            data = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if browser and self.path == "/fixture/page":
                owner = "fixture-b" if case == "wrong-page" else "fixture-a"
                source = f"""<!doctype html><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; connect-src 'self'">
<section id="task-201" data-id="201" data-account="fixture-a" data-owner="{owner}"
data-revision="fixture-r7" data-stage="{stage}"><h1 class="title">Shared title</h1>
<button type="button" id="complete">Complete 201</button></section>
<section id="task-202"><h1 class="title">Shared title</h1><button type="button" id="alternate">Complete 202</button></section>
<script>
const complete = id => async event=>{{
  event.target.disabled=true;
  try {{
    await fetch('/fixture/complete-material',{{method:'POST',redirect:'error',headers:{{
      'Content-Type':'application/json','X-WorkBox-Test-Scope':'anonymous-status-v1',
      'X-WorkBox-Fake-Source':'fixture-button'}},
      body:JSON.stringify({{id,account:'fixture-a',revision:'fixture-r7',event:73}})}});
  }} finally {{document.documentElement.dataset.attempt='finished';}}
}};
document.getElementById('complete').onclick=complete('201');
document.getElementById('alternate').onclick=complete('202');
</script>"""
                self.respond(200, source.encode(), "text/html; charset=utf-8")
                return
            checks.append(self.path)
            assert self.headers["X-WorkBox-Test-Scope"] == "anonymous-status-v1"
            assert self.path == "/fixture/current-task"
            self.respond(200, {"id": "201", "account": "fixture-b" if case == "wrong-account" else "fixture-a",
                               "owner": "fixture-a", "title": "Shared title", "revision": "fixture-r7", "stage": stage})

        def do_POST(self):
            nonlocal stage
            assert self.headers["X-WorkBox-Test-Scope"] == "anonymous-status-v1"
            assert self.path == "/fixture/complete-material"
            if browser:
                assert self.headers["X-WorkBox-Fake-Source"] == "fixture-button"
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
            assert (root / "attempt.json").is_file() == (bool(posts) or case == "wrong-page")
        finally:
            server.shutdown()
            thread.join()


if __name__ == "__main__":
    browser = sys.argv[2:] == ["--browser"]
    for case, result, count in (("success","verified",1),("lost-applied","verified",1),
                                ("lost-unchanged","pending",1),("wrong-account","refused",0),
                                ("wrong-proof","refused",0)):
        scenario(Path(sys.argv[1]).resolve(),case,result,count,browser)
    if browser:
        scenario(Path(sys.argv[1]).resolve(),"wrong-page","pending",0,True)
    print("WS07: five local-only cases; verified by read-back, ambiguity never reposts.")
