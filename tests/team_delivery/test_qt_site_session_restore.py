from concurrent.futures import ThreadPoolExecutor
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import subprocess
import sys
from threading import Thread
from time import monotonic, sleep

import pytest
from PySide6.QtTest import QSignalSpy
from PySide6.QtWidgets import QApplication

from workbox.team_delivery.qt_site import QtSiteSession


@pytest.fixture
def local_site():
    app = QApplication.instance() or QApplication([])
    state = {'available': True, 'visits': []}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_GET(self):
            if self.path != '/':
                self.send_error(404)
                return
            cookies = SimpleCookie(self.headers.get('Cookie', ''))
            incoming = cookies.get('fixture_session')
            signed_in = incoming is not None and incoming.value == 'anonymous'
            state['visits'].append(signed_in)
            if not state['available']:
                self.send_error(503)
                return
            body = f'<!DOCTYPE html><title>{"signed-in" if signed_in else "signed-out"}</title>'.encode()
            self.send_response(200)
            self.send_header('Content-Type', 'text/html')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            if self.path not in ('/api/login', '/api/logout'):
                self.send_error(404)
                return
            cookie = 'anonymous' if self.path == '/api/login' else '; Max-Age=0'
            self.send_response(204)
            self.send_header('Set-Cookie', f'fixture_session={cookie}; Path=/; HttpOnly; SameSite=Lax')
            self.end_headers()

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield app, f'http://127.0.0.1:{server.server_port}', state
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def wait(app, predicate, seconds=10):
    end = monotonic() + seconds
    while monotonic() < end:
        app.processEvents()
        if predicate():
            return
        sleep(0.01)
    pytest.fail('匿名原站会话未在时限内完成。')


def open_manually(app, session):
    with ThreadPoolExecutor(max_workers=1) as worker:
        result = worker.submit(session.request, 'open')
        wait(app, result.done)
        result.result()


def set_site_session(app, session, operation):
    session.page.runJavaScript(f"fetch('/api/{operation}', {{method: 'POST'}})"
                               ".then(response => { if (response.ok) document.title = 'changed'; });")
    wait(app, lambda: session.page.title() == 'changed')


_PROFILE_PROCESS = r"""
from pathlib import Path
from runpy import run_path
import sys
from PySide6.QtWidgets import QApplication
from shiboken6 import isValid
from workbox.team_delivery.qt_site import QtSiteSession

helpers = run_path(sys.argv[1])
app = QApplication([])
app.setQuitOnLastWindowClosed(False)
directory = Path(sys.argv[3])
session = QtSiteSession(sys.argv[2], profile_directory=directory)
try:
    if sys.argv[4] == 'login':
        assert not session.resume_from_profile()
        assert session.window is None and not directory.exists()
        helpers['open_manually'](app, session)
        helpers['wait'](app, lambda: session.page.title() == 'signed-out')
        helpers['set_site_session'](app, session, 'login')
    else:
        assert session.resume_from_profile()
        helpers['wait'](app, lambda: session.page.title() == 'signed-out')
    page, profile = session.page, session._profile
finally:
    session.close()
assert not isValid(page) and not isValid(profile)
"""


def run_profile_process(origin, directory, operation):
    completed = subprocess.run(
        [sys.executable, '-c', _PROFILE_PROCESS, str(Path(__file__).resolve()), origin, str(directory), operation],
        capture_output=True, text=True, timeout=25,
    )
    assert completed.returncode == 0, completed.stderr


def test_original_profile_preserves_cookie_and_reuses_hidden_window(local_site, tmp_path):
    app, origin, state = local_site
    directory = tmp_path / 'original-site'
    run_profile_process(origin, directory, 'login')

    second = QtSiteSession(origin, profile_directory=directory)
    try:
        restored = QSignalSpy(second.restored)
        assert second.resume_from_profile()
        assert not second.window.isVisible() and restored.count() == 0
        wait(app, lambda: restored.count() == 1)
        assert restored.at(0) == [True]
        assert second.page.title() == 'signed-in' and state['visits'][-1]
        assert not second.resume_from_profile()
        window = second.window
        open_manually(app, second)
        assert second.window is window and window.isVisible()
        unrelated = tmp_path / 'different-data-root' / 'original-site'
        unrelated.mkdir(parents=True)
        run_profile_process(origin, unrelated, 'check-signed-out')
        assert not state['visits'][-1]
        set_site_session(app, second, 'logout')
    finally:
        second.close()

    run_profile_process(origin, directory, 'check-signed-out')
    assert not state['visits'][-1]


def test_manual_open_retries_earlier_failed_hidden_load(local_site, tmp_path):
    app, origin, state = local_site
    directory = tmp_path / 'original-site'
    directory.mkdir()
    session = QtSiteSession(origin, profile_directory=directory)
    try:
        state['available'] = False
        restored = QSignalSpy(session.restored)
        assert session.resume_from_profile()
        wait(app, lambda: restored.count() == 1)
        assert restored.at(0) == [False] and not session.window.isVisible()

        state['available'] = True
        window = session.window
        open_manually(app, session)
        wait(app, lambda: session.page.title() == 'signed-out')
        assert session.window is window and window.isVisible()
        assert restored.count() == 1
    finally:
        session.close()
