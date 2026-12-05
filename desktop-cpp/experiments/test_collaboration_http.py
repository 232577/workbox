"""Anonymous loopback contract fixture; no external services."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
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

    class ReplayHandler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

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
                for phase in ('first', 'second'):
                    subprocess.run([str(executable), f'http://127.0.0.1:{server.server_port}',
                                    '--journal-roundtrip', str(journal), phase], timeout=9, check=True)
            finally:
                server.shutdown()
                worker.join(3)
        assert len(requests) == 2 and requests[0] == requests[1] and len(events) == 1
        db = sqlite3.connect(journal.as_uri() + '?mode=ro', uri=True)
        try:
            assert db.execute('SELECT event FROM attempt').fetchall() == [(99,)]
        finally:
            db.close()
    print('Native SQLite journal reopened across two processes and sent the same request after losing a receipt.')


if __name__ == '__main__':
    run(Path(sys.argv[1]).resolve(strict=True))
