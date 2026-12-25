"""Join actual ProjectStore preflight to an isolated HTTP mock; never load production data."""
from contextlib import closing
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tests'))
from create_fixture import create_fixture

TASK = {'id':'201','title':'Anonymous facade survey','owner':'fixture-a','updated':'fixture-2','status':'待制作'}
ACTOR = {'username':'fixture-a','name':'匿名材料账号','role':'材料','version':1}


def exercise(executable, case, expected, writes):
    stage = TASK['status']
    seen = []
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*_):
            pass

        def emit(self,status,body):
            data=json.dumps(body,ensure_ascii=False).encode('utf8')
            self.send_response(status)
            self.send_header('Content-Type','application/json')
            self.send_header('Content-Length',str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if self.path=='/fixture/copy-board':
                revision = 'stale-visible-row' if case=='wrong-visible-revision' else 'observed-'+digest
                html = ('''<!doctype html><meta charset="utf-8">
                  <main data-copy-task="201" data-account="fixture-a" data-owner="fixture-a"
                        data-stage="ready" data-revision="%s">
                    <span class="title">Anonymous facade survey</span>
                    <button data-copy-start>Start the mock task</button>
                  </main>
                  <script>
                    document.querySelector('button').addEventListener('click', async () => {
                      try {
                        await fetch('/fixture/start-material', {method:'POST', redirect:'error',
                          headers:{'Content-Type':'application/json','X-WorkBox-Test-Scope':'anonymous-copy-start-v1'},
                          body:JSON.stringify({task:'201',account:'fixture-a'})});
                      } catch (_) {}
                      finally { document.body.dataset.settled='1'; }
                    }, {once:true});
                  </script>''' % revision).encode('utf8')
                self.send_response(200)
                self.send_header('Content-Type','text/html; charset=utf-8')
                self.send_header('Content-Length',str(len(html)))
                self.end_headers()
                self.wfile.write(html)
                return
            assert self.path=='/fixture/copy-snapshot'
            assert self.headers['X-WorkBox-Test-Scope']=='anonymous-copy-start-v1'
            if self.headers.get('Cache-Control')!='no-cache, no-store':
                self.emit(412,{})
                return
            actor = {**ACTOR,'username':'fixture-b'} if case=='wrong-account' else ACTOR
            if case=='account-switched' and seen:
                actor = {**ACTOR,'username':'fixture-b'}
            if case=='readback-unavailable' and seen:
                self.emit(503,{})
                return
            self.emit(200,{'account':actor,'rows':[{**TASK,'status':stage}]})

        def do_POST(self):
            nonlocal stage
            assert self.path=='/fixture/start-material'
            assert self.headers['X-WorkBox-Test-Scope']=='anonymous-copy-start-v1'
            body=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            assert body=={'task':'201','account':'fixture-a'}
            seen.append(body)
            if case in ('lost-applied','account-switched','readback-unavailable'):
                stage='进行中'
            self.emit(503,{})

    with TemporaryDirectory(prefix='wb-copystart-') as folder, ThreadingHTTPServer(('127.0.0.1',0),Handler) as server:
        root=Path(folder).resolve(strict=True)
        source=root/'fixture.sqlite3'
        create_fixture(source)
        digest = sha256(json.dumps(['201',TASK['title'],'fixture-a','fixture-a',TASK['updated'],TASK['status']],
                                  ensure_ascii=False).encode('utf8')).hexdigest()
        with closing(sqlite3.connect(source)) as db,db:
            db.execute('INSERT INTO original_site_bindings (account_username,task_id,project_id,title,revision,stage) VALUES (?,?,?,?,?,?)',
                       ('fixture-a','201',2,TASK['title'],'observed-'+('0'*64 if case=='stale-binding' else digest),'待制作'))
        baseline=sha256(source.read_bytes()).hexdigest()
        thread=Thread(target=server.serve_forever,daemon=True)
        thread.start()
        env={**os.environ,**dict.fromkeys(('TEMP','TMP','TMPDIR'),str(root.parent))}
        try:
            for answer in expected:
                # Allow cold Windows process launch separately from Qt's per-request 1.6 s limit.
                try:
                    run=subprocess.run([executable,str(root),str(server.server_port)],env=env,
                                       capture_output=True,timeout=10,check=True)
                except subprocess.TimeoutExpired as exc:
                    raise AssertionError(f'{case}: fixture process exceeded the 10 s limit') from exc
                assert run.stdout.decode().strip()==answer, (case,run,seen)
            assert len(seen)==writes, (case,seen)
            assert sha256(source.read_bytes()).hexdigest()==baseline
            assert (root/'anonymous-copy-start.db').exists()==bool(writes)
        finally:
            server.shutdown()
            thread.join()


if __name__=='__main__':
    tool=Path(sys.argv[1]).resolve(strict=True)
    cases=(
        ('lost-applied',('verified','already-working'),1),
        ('lost-unchanged',('pending','pending'),1),
        ('account-switched',('pending','refused'),1),
        ('readback-unavailable',('pending','pending'),1),
        ('stale-binding',('refused','refused'),0),
        ('wrong-account',('refused','refused'),0),
    )
    if sys.argv[2:]==['--browser']:
        cases+= (('wrong-visible-revision',('refused','refused'),0),)
    for name,answers,writes in cases:
        exercise(tool,name,answers,writes)
    print('Actual ProjectStore and independent loopback readback passed; one start, no completion.')
