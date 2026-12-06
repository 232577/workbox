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
from threading import Thread

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tests" / "team_delivery"))
from anonymous_document import make_document


BUSINESS = "2165c503-fd58-4cc9-bc8b-64e743995ef3"
MATERIAL = "3ba7f560-5fbc-4d18-899e-326dde26397b"
MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
CASES = ("same", "wrong-event", "wrong-reader", "absent", "same-size-change", "truncated",
         "extra", "redirect", "wrong-type", "local-change")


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
                    payload = dict(viewer="anonymous-code-reader", business=BUSINESS, event=27,
                                   title="Anonymous manual 27", material=MATERIAL, ready=True)
                    if name == "wrong-event":
                        payload["event"] = 28
                    if name == "wrong-reader":
                        payload["viewer"] = "anonymous-other-reader"
                    if name == "absent":
                        payload["ready"] = False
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
                                       cwd=tool.parent,env=env,capture_output=True,text=True,timeout=8,check=True)
            finally:
                server.shutdown()
                thread.join(3)
        assert trial.stdout.strip() == ("verified" if name=="same" else "review"), (name,trial)
        expected=["/fixture/code-receipt/"+BUSINESS]
        if name not in ("wrong-event","wrong-reader","absent"):
            expected.append("/fixture/manual-copy/"+BUSINESS+"/"+MATERIAL)
        assert reads == expected and not writes, (name,reads,writes)
        assert original.read_bytes() == contents
        assert archive.read_bytes() == (changed if name=="local-change" else contents)


if __name__ == "__main__":
    executable=Path(sys.argv[1]).resolve(strict=True)
    for name in CASES:
        case(executable,name)
    print("One exact DOCX verified; nine mismatches blocked without any submission.")
