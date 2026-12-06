"""Run the visible browser only after the real local disposable ZIP transaction."""
from contextlib import closing
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread
from uuid import uuid4

from delivery_transaction_reference import marker_name, readback, test_snapshot as make_snapshot, worker


def scenario(tool, case, expected, sent):
    with TemporaryDirectory(prefix="wb-native-delivery-oracle-") as folder:
        root=Path(folder).resolve(strict=True)
        token=uuid4().hex
        (root / marker_name).write_text(token,encoding="ascii")
        _, ids=make_snapshot(root)
        database=root/"fixture.sqlite3"
        event=1 if case=="no-archive" else worker(root,token,3)["event"]
        if case!="no-archive":
            assert readback(root,token,3)["site_pending"]
        identity={"id":"301","account":"fixture-account","owner":"fixture-account",
                  "title":"Anonymous reference ZIP 3","revision":"fixture-revision"}
        stage="working"
        posts=[]
        reads=[]

        class Site(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def respond(self, code, payload, mime):
                self.send_response(code)
                self.send_header("Content-Type",mime)
                self.send_header("Content-Length",str(len(payload)))
                self.send_header("Cache-Control","no-store")
                self.end_headers()
                self.wfile.write(payload)

            def do_GET(self):
                if self.path=="/fixture/page":
                    owner="other-account" if case=="wrong-page" else identity["owner"]
                    title=escape(identity["title"])
                    page=f"""<!doctype html><meta charset='utf-8'>
<meta http-equiv='Content-Security-Policy' content="default-src 'none'; script-src 'unsafe-inline'; connect-src 'self'">
<section data-bound-task data-id='301' data-account='fixture-account' data-owner='{owner}'
 data-revision='fixture-revision' data-event='{event}' data-stage='{stage}'>
 <h1 class='title'>{title}</h1><button id='confirm'>Complete 301</button></section>
<section data-bound-task data-id='302'><h1 class='title'>{title}</h1><button id='alternate'>Complete 302</button></section>
<script>
const click = (button, id) => {{ button.onclick=()=>fetch('/fixture/complete-material',{{method:'POST',
 headers:{{'Content-Type':'application/json','X-WorkBox-Test-Scope':'anonymous-status-v1'}},
 body:JSON.stringify({{id,event:{event}}}),redirect:'error'}}); }};
click(document.getElementById('confirm'),'301');click(document.getElementById('alternate'),'302');
</script>"""
                    self.respond(200,page.encode(),"text/html")
                    return
                assert self.path=="/fixture/current-task" and self.headers["X-WorkBox-Test-Scope"]=="anonymous-status-v1"
                reads.append(stage)
                if case=="revoked-after-read" and len(reads)==1:
                    with closing(sqlite3.connect(database)) as db,db:
                        db.execute("INSERT INTO delivery_event_actions(event_id,voided,reason) VALUES(?,1,'anonymous fixture')",(event,))
                self.respond(200,json.dumps({**identity,"stage":stage}).encode(),"application/json")

            def do_POST(self):
                nonlocal stage
                body=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                posts.append(body)
                assert self.path=="/fixture/complete-material"
                assert body=={"id":"301","event":event}
                marker=json.loads((root/"archive-status-attempt.json").read_bytes())
                assert marker==[identity,str(event)]
                if case!="lost-unchanged":
                    stage="completed"
                self.respond(200 if case=="success" else 503,b"{}","application/json")

        with ThreadingHTTPServer(("127.0.0.1",0),Site) as server:
            t=Thread(target=server.serve_forever,daemon=True)
            t.start()
            env={**os.environ,**dict.fromkeys(("TMPDIR","TMP","TEMP"),str(root.parent))}
            try:
                for _ in range(2):
                    output=subprocess.run([str(tool),str(root),str(server.server_port),"--actual-zip",
                                           str(ids[3]),str(event)],cwd=root,env=env,capture_output=True,text=True,
                                          timeout=8,check=True)
                    assert output.stdout.strip()==expected, output
                assert len(posts)==sent, posts
                assert (root/"archive-status-attempt.json").exists()==(sent==1 or case=="wrong-page")
                assert (bool(reads))==(case!="no-archive")
            finally:
                server.shutdown()
                t.join()


if __name__=="__main__":
    for name,expected,posts in (("success","verified",1),("lost-applied","verified",1),
                                 ("lost-unchanged","pending",1),("no-archive","refused",0),
                                 ("wrong-page","pending",0),("revoked-after-read","refused",0)):
        scenario(Path(sys.argv[1]).resolve(strict=True),name,expected,posts)
    print("Real isolated ZIP linked to Windows browser: six cases verified; no production site.")
