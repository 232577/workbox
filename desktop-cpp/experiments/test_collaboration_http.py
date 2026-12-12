"""Anonymous loopback contract fixture; no external services."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Thread


def run(executable, persist=None):
    seen = []
    outcomes = ('applied', 'wrong-project', 'denied', 'redirect', 'oversize', 'missing')

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            request = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            seen.append((self.path, self.headers.get('Authorization'), request))
            case = outcomes[len(seen)-1]
            content = dict(request=request['request'], project=request['project'],
                           state='applied', revision=5, event=99)
            if case == 'wrong-project':
                content['project'] = '00000000-0000-0000-0000-000000000003'
            if case == 'missing':
                content.update(state='missing', revision=None, event=None)
            payload = b' ' * 5000 if case == 'oversize' else json.dumps(content).encode()
            self.send_response({'denied': 403, 'redirect': 307}.get(case, 200))
            if case == 'redirect':
                self.send_header('Location', '/redirected')
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    with ThreadingHTTPServer(('127.0.0.1',0), Handler) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            subprocess.run([str(executable), f'http://127.0.0.1:{server.server_port}'], timeout=22, check=True)
        finally:
            server.shutdown()
            worker.join(3)
    assert len(seen) == len(outcomes)
    for path, token, request in seen:
        assert path == '/v1/deliveries' and token == 'Bearer anonymous-fixture-token-2026'
        assert request == dict(request='00000000-0000-0000-0000-000000000001',
                               project='00000000-0000-0000-0000-000000000002', revision=4, digest='a'*64)
    print('Native QtNetwork delivery contract verified on loopback; wrong receipt, redirect and scope refused.')

    requests = []
    events = {}
    admissions = []

    class ReplayHandler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            assert self.path == '/v1/capabilities'
            assert self.headers.get('Authorization') == 'Bearer anonymous-fixture-token-2026'
            admissions.append(self.path)
            count = len(admissions)
            workspace = '00000000-0000-0000-0000-000000000091' if count == 1 else '00000000-0000-0000-0000-000000000090'
            payload = json.dumps(dict(workspace=workspace, protocol=1,
                               features=['delivery-read', 'request-replay', 'zip-delivery', 'folder-delivery'])).encode()
            self.send_response(503 if count == 2 else 200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def do_POST(self):
            item = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            if self.path != '/v1/deliveries' or self.headers.get('Authorization') != 'Bearer anonymous-fixture-token-2026':
                self.send_error(403)
                return
            requests.append(item)
            record = events.setdefault(item['request'], item)
            assert item == record
            if persist is not None:
                persist(item)
            receipt = json.dumps(dict(request=item['request'], project=item['project'],
                                      state='applied', revision=5, event=99)).encode()
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(receipt)))
            self.end_headers()
            self.wfile.write(receipt[:5] if len(requests) == 1 else receipt)
            self.close_connection = True

    with TemporaryDirectory(prefix='cpp-replay-journal-') as directory:
        journal = Path(directory) / 'anonymous-attempts.db'
        with ThreadingHTTPServer(('127.0.0.1',0), ReplayHandler) as server:
            worker = Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                for phase in ('denied', 'unavailable', 'first', 'second'):
                    subprocess.run([str(executable), f'http://127.0.0.1:{server.server_port}',
                                    '--journal-roundtrip', str(journal), phase], timeout=14, check=True)
                    if phase in ('denied', 'unavailable'):
                        assert not requests and not events, 'No write before a successful workspace check'
            finally:
                server.shutdown()
                worker.join(3)
        assert len(admissions) == 4 and len(requests) == 2 and requests[0] == requests[1] and len(events) == 1
        db = sqlite3.connect(journal.as_uri() + '?mode=ro', uri=True)
        try:
            assert db.execute('SELECT event FROM attempt').fetchall() == [(99,)]
        finally:
            db.close()
    print('Workspace mismatch and temporary outage sent nothing; the reopened journal replayed one online delivery.')


def run_folder(executable, persist_blob=None, persist_folder=None):
    intended = {sha256(item).hexdigest():item for item in (b'anonymous file 1', b'anonymous file 2')}
    accepted = {}
    events = {}
    attempts = []
    operations = []
    workspace = '00000000-0000-0000-0000-000000000090'

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def respond(self, status, payload, *, lose_receipt=False):
            data = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header('Content-Type','application/json')
            self.send_header('Content-Length',str(len(data)))
            self.end_headers()
            self.wfile.write(data[:5] if lose_receipt else data)
            self.close_connection = True

        def body(self):
            return self.rfile.read(int(self.headers['Content-Length']))

        def do_GET(self):
            operations.append('admission')
            assert self.path == '/v1/capabilities'
            assert self.headers.get('Authorization') == 'Bearer anonymous-fixture-token-2026'
            check = operations.count('admission')
            if check == 2:
                self.respond(503, {'error':'temporarily-unavailable'})
                return
            self.respond(200, dict(workspace=workspace if check != 1 else workspace[:-1]+'1', protocol=1,
                features=['delivery-read', 'request-replay', 'zip-delivery', 'folder-delivery']))

        def do_PUT(self):
            operations.append('upload')
            item = self.body()
            digest = sha256(item).hexdigest()
            if (self.headers.get('Authorization') != 'Bearer anonymous-fixture-token-2026'
                    or self.path != '/v1/folder-blobs/'+digest or intended.get(digest) != item):
                self.respond(403, {'error':'rejected'})
                return
            if operations.count('upload') == 1:
                self.respond(503, {'error':'temporarily-unavailable'})
                return
            accepted[digest] = item
            if persist_blob is not None:
                persist_blob(digest,item)
            self.respond(200, {'sha256':digest})

        def do_POST(self):
            operations.append('confirm')
            item = json.loads(self.body())
            attempts.append(item)
            assert self.path == '/v1/folder-deliveries'
            assert self.headers.get('Authorization') == 'Bearer anonymous-fixture-token-2026'
            if intended != accepted:
                self.respond(409, {'error':'missing-files'})
                return
            assert item == attempts[0]
            lose_receipt = not events
            event = 99 if persist_folder is None else persist_folder(item)
            assert events.setdefault(item['request'], event) == event
            self.respond(200, dict(request=item['request'],project=item['project'],event=event,
                                   revision=5,state='applied'), lose_receipt=lose_receipt)

    with TemporaryDirectory(prefix='cpp-replay-folder-journal-') as directory:
        journal = Path(directory) / 'anonymous-folder-attempts.db'
        with ThreadingHTTPServer(('127.0.0.1',0), Handler) as server:
            worker = Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                for phase in ('first', 'second'):
                    subprocess.run([str(executable), f'http://127.0.0.1:{server.server_port}',
                                    '--folder-journal', str(journal), phase], timeout=25, check=True)
                    db = sqlite3.connect(journal.as_uri() + '?mode=ro', uri=True)
                    try:
                        request, = events
                        assert db.execute('SELECT request, event FROM attempt').fetchall() == [
                            (request, None if phase == 'first' else events[request])]
                    finally:
                        db.close()
            finally:
                server.shutdown()
                worker.join(3)
    assert intended == accepted and len(events) == 1 and len(attempts) == 3 and all(
        attempt == attempts[0] for attempt in attempts)
    assert operations == ['confirm', 'admission', 'admission', 'admission', 'upload',
                          'admission', 'upload', 'upload', 'confirm',
                          'admission', 'upload', 'upload', 'confirm']
    print('Native ordinary files stayed local until admission; a reopened journal recovered the same receipt.')


def run_capabilities(executable):
    requests = []
    workspace = '00000000-0000-0000-0000-000000000090'

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            requests.append((self.path, self.headers.get('Authorization')))
            case = len(requests)
            flags = ['delivery-read', 'request-replay', 'zip-delivery', 'folder-delivery']
            content = json.dumps(dict(workspace=workspace if case != 1 else workspace[:-1] + '1',
                                      protocol=2 if case == 2 else 1,
                                      features=flags[:1] if case == 3 else flags)).encode()
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(content)))
            self.end_headers()
            self.wfile.write(content)

    with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            subprocess.run([str(executable), f'http://127.0.0.1:{server.server_port}', '--admission'],
                           timeout=25, check=True)
        finally:
            server.shutdown()
            worker.join(3)
    assert requests == [('/v1/capabilities', 'Bearer anonymous-fixture-token-2026')] * 4
    print('Native collaboration preflight rejected an unrelated workspace, version and read-only session.')


if __name__ == '__main__':
    executable = Path(sys.argv[1]).resolve(strict=True)
    run(executable)
    run_folder(executable)
    run_capabilities(executable)
