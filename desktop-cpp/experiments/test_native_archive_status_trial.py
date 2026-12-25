"""Run the visible browser only after a real disposable archive transaction."""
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
from workbox.projects.original_site import OriginalSiteProjects
from workbox.team_delivery.contracts import Account, Stage, Task


def prepare_supplement(root, token, box, case):
    """Keep the incumbent confirmation gate independent of the native browser."""
    # Remove the synthetic association before the first archive, just as for
    # a user's project delivered before its site task was discovered.
    with box.db.connect() as db:
        db.execute("DELETE FROM original_site_bindings WHERE project_id=3")
    event = worker(root, token, 3)["event"]
    account = Account("fixture-account", "Anonymous", "material", "fixture-browser", "fixture-account")
    task = Task("301", "Anonymous reference ZIP 3", account.id, Stage.WORKING, "fixture-revision")
    site = OriginalSiteProjects(box.db, box.workspaces)
    assert readback(root, token, 3)=={"project":3,"event":event,"site_pending":False}
    assert site.bind_existing(account, task, 3, confirmed=True)==3
    preview=site.preview_delivery_sync(3, account, task)
    assert preview.event_id==event
    if case=="supplement-unconfirmed":
        try:
            site.queue_existing_delivery(3, account, task, expected_event_id=event)
        except ValueError:
            pass
        else:
            raise AssertionError("default confirmation must not queue")
    else:
        assert site.queue_existing_delivery(
            3, account, task, expected_event_id=event, confirmed=True
        ).event_id==event
        if case=="supplement-revised":
            with box.db.connect() as db:
                db.execute("UPDATE original_site_bindings SET revision='new-fixture-revision' WHERE project_id=3")
    return event


def prepare_ordinary(box, case):
    with box.db.connect() as db:
        db.execute("DELETE FROM original_site_bindings WHERE project_id=3")
    box.ensure_workspaces(3)
    source=Path(box.workspaces.get_workspace(3)["path"])
    (source/"guide.txt").write_bytes(b"fixture guide v1\n")
    (source/"notes.txt").write_bytes(b"fixture release notes\n")
    delivery=box.confirm_delivery(3, confirmed=True)
    event=delivery["event_id"]
    account=Account("fixture-account", "Anonymous", "material", "fixture-browser", "fixture-account")
    task=Task("301", "Anonymous reference ZIP 3", account.id, Stage.WORKING, "fixture-revision")
    site=OriginalSiteProjects(box.db,box.workspaces)
    assert site.delivery_for_event(event) is None and site.bind_existing(account,task,3,confirmed=True)==3
    assert site.preview_delivery_sync(3,account,task).event_id==event
    if case!="ordinary-unconfirmed":
        assert site.queue_existing_delivery(3,account,task,expected_event_id=event,confirmed=True).event_id==event
    return event,Path(delivery["archive"]["path"]),source


def archive_snapshot(database, event):
    with closing(sqlite3.connect(database)) as db:
        events=db.execute("SELECT * FROM delivery_events ORDER BY id").fetchall()
        archived,=db.execute("SELECT archive_path FROM delivery_events WHERE id=?", (event,)).fetchone()
        delivered=db.execute("SELECT delivered_at,delivered_zip_id FROM projects WHERE id=3").fetchone()
        artifact=Path(archived)
        archives=tuple(sorted(p.name for p in artifact.parent.iterdir()
                              if (p.is_dir() if artifact.is_dir() else p.suffix.lower()==".zip")))
        payload=(tuple((p.name,p.read_bytes()) for p in sorted(artifact.iterdir()))
                 if artifact.is_dir() else artifact.read_bytes())
        return events,delivered,archives,payload


def ordinary_scenario(tool, case):
    with TemporaryDirectory(prefix="wb-native-delivery-oracle-") as folder:
        root=Path(folder).resolve(strict=True)
        box,_=make_snapshot(root)
        database=root/"fixture.sqlite3"
        event,archive,source=prepare_ordinary(box,case)
        if case=="ordinary-tampered":
            (archive/"guide.txt").write_bytes(b"fixture guide v2\n")
        if case=="ordinary-unlisted-stream":
            (archive/"guide.txt:unexpected").write_bytes(b"anonymous alternate stream")
        original=archive_snapshot(database,event)
        env={**os.environ,**dict.fromkeys(("TMPDIR","TMP","TEMP"),str(root.parent))}

        def check(expected):
            result=subprocess.run([str(tool),"--proof-files",str(root),str(event)],cwd=tool.parent,env=env,
                                  capture_output=True,text=True,timeout=7,check=True)
            assert result.stdout.strip()==expected,(case,result)

        check("verified" if case in ("ordinary-confirmed","ordinary-revised-after-preview") else "refused")
        if case=="ordinary-revised-after-preview":
            with box.db.connect() as db:
                db.execute("UPDATE original_site_bindings SET revision='new-fixture-revision' WHERE project_id=3")
            check("refused")
        assert archive_snapshot(database,event)==original
        assert (source/"guide.txt").read_bytes()==b"fixture guide v1\n"
        assert (source/"notes.txt").read_bytes()==b"fixture release notes\n"


def scenario(tool, case, expected, sent, board=None):
    with TemporaryDirectory(prefix="wb-native-delivery-oracle-") as folder:
        root=Path(folder).resolve(strict=True)
        token=uuid4().hex
        (root / marker_name).write_text(token,encoding="ascii")
        box, ids=make_snapshot(root)
        database=root/"fixture.sqlite3"
        if case=="returned":
            with closing(sqlite3.connect(database)) as db,db:
                db.execute("UPDATE original_site_bindings SET round=2,return_revision=revision,stage='预审退回' WHERE project_id=3")
        supplement=case.startswith("supplement-")
        event=(prepare_supplement(root,token,box,case) if supplement else
               2 if board else 1 if case=="no-archive" else worker(root,token,3)["event"])
        before=archive_snapshot(database,event) if supplement else None
        if case not in ("no-archive","supplement-unconfirmed") and not board:
            assert readback(root,token,3)["site_pending"]
        identity={"id":"301","account":"fixture-account","owner":"fixture-account",
                  "title":"Anonymous reference ZIP 3","revision":"fixture-revision"}
        stage=("returned" if case in ("returned","returned-old")
            else "ready" if case in ("ready-lost","start-unchanged","revoke-between") else "working")
        posts=[]
        starts=[]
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
                    action="start" if stage in ("ready","returned") else "complete"
                    page=f"""<!doctype html><meta charset='utf-8'>
<meta http-equiv='Content-Security-Policy' content="default-src 'none'; script-src 'unsafe-inline'; connect-src 'self'">
<section data-bound-task data-id='301' data-account='fixture-account' data-owner='{owner}'
 data-revision='fixture-revision' data-event='{event}' data-stage='{stage}'>
 <h1 class='title'>{title}</h1><button id='confirm' data-action='{action}'>{action} 301</button></section>
<section data-bound-task data-id='302'><h1 class='title'>{title}</h1><button id='alternate'>Complete 302</button></section>
<script>
const click = (button, id) => {{ button.onclick=()=>fetch('/fixture/{action}-material',{{method:'POST',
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
                if case=="revoke-between" and stage=="working" and reads.count("working")==1:
                    with closing(sqlite3.connect(database)) as db,db:
                        db.execute("INSERT INTO delivery_event_actions(event_id,voided,reason) VALUES(?,1,'between phases')",(event,))
                self.respond(200,json.dumps({**identity,"stage":stage}).encode(),"application/json")

            def do_POST(self):
                nonlocal stage
                body=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                assert body=={"id":"301","event":event}
                if self.path=="/fixture/start-material":
                    starts.append(body)
                    assert json.loads((root/"archive-status-start.json").read_bytes())==[identity,str(event)]
                    assert stage in ("ready","returned")
                    if case!="start-unchanged":
                        stage="working"
                    self.respond(503 if case in ("ready-lost","start-unchanged") else 200,b"{}","application/json")
                    return
                posts.append(body)
                assert self.path=="/fixture/complete-material" and stage=="working"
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
                if board:
                    reference=Path(__file__).with_name("delivery_transaction_reference.py").resolve(strict=True)
                    assert board.parent==tool.parent and board.name=="delivery_transaction_bridge_test.exe"
                    flag="--ui-supplement" if supplement else "--ui-site"
                    arguments=[str(board),sys.executable,str(reference),str(root),token,flag,str(server.server_port)]
                    if supplement:
                        arguments.extend((str(ids[3]),str(event)))
                    result=subprocess.run(arguments,
                                          cwd=root,env={**env,"QT_QPA_PLATFORM":"windows"},capture_output=True,text=True,timeout=35)
                    mode="supplemental-ui" if supplement else "inline-site"
                    assert result.returncode==0 and result.stdout.strip()==f"proof={mode} platform=windows", result
                    assert readback(root,token,3)=={"project":3,"event":event,"site_pending":True}
                    with closing(sqlite3.connect(database)) as db:
                        assert db.execute("SELECT project_id FROM delivery_events ORDER BY id").fetchall()==(
                            [(3,)] if supplement else [(1,),(3,)])
                    if supplement:
                        capture=(root/"supplemental-confirmation.png").read_bytes()
                        assert capture[:8]==b"\x89PNG\r\n\x1a\n" and len(capture)>2000
                else:
                    for run in range(2):
                        try:
                            output=subprocess.run([str(tool),str(root),str(server.server_port),"--actual-zip",
                                                   str(ids[3]),str(event)],cwd=tool.parent,env=env,capture_output=True,text=True,
                                                  timeout=8,check=True)
                        except subprocess.TimeoutExpired as error:
                            raise AssertionError((case,run,posts,reads,error.stdout,error.stderr)) from error
                        assert output.stdout.strip()==(expected[run] if isinstance(expected,tuple) else expected), (case,output)
                assert len(posts)==sent, posts
                assert (root/"archive-status-attempt.json").exists()==(sent==1 or case=="wrong-page")
                assert (bool(reads))==(case not in ("no-archive","supplement-unconfirmed","supplement-revised"))
                assert len(starts)==(1 if case in ("ready-lost","start-unchanged","returned","revoke-between") else 0)
                result=root/"archive-status-result.json"
                if case in ("success","ready-lost","lost-applied","returned","lost-unchanged","wrong-page",
                            "supplement-confirmed"):
                    assert json.loads(result.read_bytes())=={
                        "identity":identity,"project":3,"event":str(event),"zip":str(ids[3]),
                        "round":"2" if case=="returned" else "1",
                        "state":"review" if case in ("lost-unchanged","wrong-page") else "verified"}
                else:
                    assert not result.exists()
                if starts and posts:
                    assert reads.index("working")>reads.index("ready" if case=="ready-lost" else "returned")
                if supplement:
                    assert archive_snapshot(database,event)==before, case
            finally:
                server.shutdown()
                t.join()


if __name__=="__main__":
    if len(sys.argv)==3 and sys.argv[2]=="--ordinary":
        browser=Path(sys.argv[1]).resolve(strict=True)
        for name in ("ordinary-confirmed","ordinary-unconfirmed","ordinary-tampered",
                     "ordinary-revised-after-preview","ordinary-unlisted-stream"):
            ordinary_scenario(browser,name)
        print("Five ordinary archive byte-proof cases checked on Windows without any site write.")
        raise SystemExit(0)
    if len(sys.argv)==3:
        browser=Path(sys.argv[1]).resolve(strict=True)
        board=Path(sys.argv[2]).resolve(strict=True)
        scenario(browser,"success","verified",1,board)
        scenario(browser,"supplement-confirmed","verified",1,board)
        print("A native board click drove background site confirmation while the other details stayed selected.")
        raise SystemExit(0)
    for name,expected,posts in (("success","verified",1),("lost-applied","verified",1),
                                 ("lost-unchanged","pending",1),("no-archive","refused",0),
                                 ("wrong-page","pending",0),("revoked-after-read","refused",0),
                                 ("ready-lost","verified",1),("start-unchanged","pending",0),
                                 ("revoke-between",("pending","refused"),0),
                                 ("returned","verified",1),("returned-old","refused",0),
                                 ("supplement-confirmed","verified",1),
                                 ("supplement-unconfirmed","refused",0),
                                 ("supplement-revised","refused",0)):
        scenario(Path(sys.argv[1]).resolve(strict=True),name,expected,posts)
    print("Real isolated ZIP linked to Windows browser: fourteen cases including supplemental confirmation.")
