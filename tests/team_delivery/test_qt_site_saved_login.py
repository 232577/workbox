from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from threading import Thread
from time import sleep

import pytest
from PySide6.QtTest import QSignalSpy, QTest
from PySide6.QtWidgets import QApplication
from shiboken6 import isValid

from test_qt_site import execute, page_script, until
from workbox.team_delivery.qt_site import QtSiteGateway, QtSiteSession


_PAGE = r'''<!doctype html><meta charset="utf-8">
<span id="who">未登录</span>
<button id="logout" hidden>退出</button>
<form id="loginForm" hidden>
  <input id="account" required><input id="password" type="password" required>
  <button type="submit">登录</button>
</form>
<script>
const form = document.querySelector('#loginForm');
const logout = document.querySelector('#logout');
const account = document.querySelector('#account');
const password = document.querySelector('#password');
window.fixtureAuthPauses = {login: 0, logout: 0};
async function refresh() {
    const response = await fetch('/api/me');
    const user = response.ok && (await response.json()).user;
    document.querySelector('#who').textContent = user ? user.name + ' · ' + user.role : '未登录';
    form.hidden = Boolean(user);
    logout.hidden = !user;
}
form.addEventListener('submit', async event => {
    event.preventDefault();
    const submit = form.querySelector('button');
    submit.disabled = true;
    try {
        const input = new TextEncoder().encode(password.value);
        const digest = await crypto.subtle.digest('SHA-256', input);
        const derived = [...new Uint8Array(digest)].map(b => b.toString(16).padStart(2, '0')).join('');
        if (window.fixtureAuthPauses.login)
            await new Promise(resolve => setTimeout(resolve, window.fixtureAuthPauses.login));
        const response = await fetch('/api/login', {method: 'POST', body: JSON.stringify({
            account: account.value, derived, handler: 'native-fixture'
        })});
        if (response.ok) await refresh();
    } finally {
        submit.disabled = false;
    }
});
logout.addEventListener('click', async () => {
    if (window.fixtureAuthPauses.logout)
        await new Promise(resolve => setTimeout(resolve, window.fixtureAuthPauses.logout));
    const response = await fetch('/api/logout', {method: 'POST'});
    if (response.ok) await refresh();
});
refresh();
</script>'''.encode()


@pytest.fixture
def login_site():
    app = QApplication.instance() or QApplication([])
    app.setQuitOnLastWindowClosed(False)
    events, blocked = [], set()
    credential = sha256(b'fixture-only credential').hexdigest()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def account(self):
            cookie = SimpleCookie(self.headers.get('Cookie', ''))
            return cookie['anonymous'].value if 'anonymous' in cookie else ''

        def send(self, status, value, *, cookie=None, content_type='application/json'):
            body = value if isinstance(value, bytes) else json.dumps(value).encode()
            self.send_response(status)
            self.send_header('Content-Type', content_type)
            self.send_header('Content-Length', str(len(body)))
            if cookie is not None:
                self.send_header('Set-Cookie', cookie)
            self.end_headers()
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                pass

        def do_GET(self):
            if self.path == '/':
                self.send(200, _PAGE, content_type='text/html; charset=utf-8')
            elif self.path == '/api/me':
                account = self.account()
                events.append(('GET', self.path, account))
                if 'slow-me' in blocked:
                    sleep(1.2)
                if account:
                    self.send(200, {'user': {'account': account, 'name': '同名匿名用户', 'role': '材料',
                                             'mustChange': account == 'change-password'}})
                elif 'anonymous-ok' in blocked:
                    self.send(200, {'user': None})
                else:
                    self.send(401, {})
            elif self.path == '/api/state':
                account = self.account()
                events.append(('GET', self.path, account))
                if account:
                    self.send(200, {'projects': []})
                else:
                    self.send(401, {})
            else:
                self.send(404, {})

        def do_POST(self):
            if self.path == '/api/logout':
                events.append(('POST', self.path, self.account()))
                if 'logout' in blocked:
                    self.send(500, {})
                else:
                    self.send(200, {'ok': True}, cookie='anonymous=; Max-Age=0; Path=/')
            elif self.path == '/api/login':
                payload = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                account = payload.get('account')
                events.append(('POST', self.path, account))
                if (self.account() or payload.get('derived') != credential
                        or payload.get('handler') != 'native-fixture'):
                    self.send(401, {})
                else:
                    self.send(200, {'ok': True}, cookie=f'anonymous={account}; HttpOnly; SameSite=Strict; Path=/')
            else:
                self.send(404, {})

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    session = QtSiteSession(f'http://127.0.0.1:{server.server_port}')
    try:
        yield session, events, blocked
    finally:
        session.close()
        server.shutdown()
        server.server_close()
        thread.join()


def finish_login(session, account, password='fixture-only credential'):
    signal = QSignalSpy(session.saved_login_finished)
    assert session.start_saved_login(account, password)
    assert not session.start_saved_login('other', password)
    until(lambda: signal.count(), seconds=28)
    return signal.at(0)[0]


def auth_posts(events):
    return [event[1:] for event in events if event[0] == 'POST']


@pytest.mark.parametrize('anonymous_ok', [False, True])
def test_saved_login_uses_native_form_then_reuses_or_switches_account(login_site, anonymous_ok):
    session, events, blocked = login_site
    if anonymous_ok:
        blocked.add('anonymous-ok')
    assert finish_login(session, 'first') == 'ready'
    assert not session.window.isVisible()
    assert finish_login(session, 'FIRST') == 'ready'
    assert auth_posts(events) == [('/api/login', 'first')]
    page_script(session.page, "document.querySelector('#password').value = 'retained fixture value'")
    events.clear()
    assert finish_login(session, 'second') == 'ready'
    assert auth_posts(events) == [('/api/logout', 'first'), ('/api/login', 'second')]
    logout = events.index(('POST', '/api/logout', 'first'))
    login = events.index(('POST', '/api/login', 'second'))
    assert ('GET', '/api/me', '') in events[logout + 1:login]
    assert page_script(session.page, "document.querySelector('#password').value.length") == 0
    with ThreadPoolExecutor(max_workers=1) as worker:
        current = execute(worker, QtSiteGateway(session).current_account)
    assert current.username == 'second'


@pytest.mark.parametrize(('account', 'password'), (
    ('change-password', 'fixture-only credential'),
    ('first', 'wrong anonymous credential'),
))
def test_saved_login_login_failure_requires_manual_and_no_retry(login_site, account, password):
    session, events, _ = login_site
    assert finish_login(session, account, password) == 'manual-required'
    assert auth_posts(events) == [('/api/login', account)]
    assert session.page is None and session._profile is None


def test_saved_login_failed_logout_does_not_send_login_for_new_account(login_site):
    session, events, blocked = login_site
    assert finish_login(session, 'first') == 'ready'
    blocked.add('logout')
    events.clear()
    assert finish_login(session, 'second') == 'manual-required'
    assert auth_posts(events) == [('/api/logout', 'first')]
    assert session.page is None and session._profile is None


@pytest.mark.parametrize('host_deadline', [False, True])
def test_saved_login_respects_signed_out_users_form_draft(login_site, host_deadline):
    session, events, blocked = login_site
    with ThreadPoolExecutor(max_workers=1) as worker:
        execute(worker, session.request, 'open')
    until(lambda: page_script(session.page, "document.querySelector('#loginForm')?.getClientRects().length"))
    page, profile = session.page, session._profile
    page_script(session.page, "document.querySelector('#password').value = 'anonymous draft'")
    if host_deadline:
        events.clear()
        blocked.add('slow-me')
        signal = QSignalSpy(session.saved_login_finished)
        assert session.start_saved_login('first', 'fixture-only credential')
        until(lambda: ('GET', '/api/me', '') in events)
        session._expire_saved_login(session._saved_login_key)
        until(lambda: signal.count())
        assert signal.at(0) == ['unavailable']
    else:
        assert finish_login(session, 'first') == 'manual-required'
    assert not auth_posts(events)
    assert session.page is page and session._profile is profile
    assert page_script(session.page, "document.querySelector('#password').value.length") == len('anonymous draft')


@pytest.mark.parametrize(('operation', 'host_deadline'), [
    ('login', False), ('logout', False), ('login', True),
])
def test_slow_native_auth_cannot_dispatch_after_manual_result(login_site, operation, host_deadline):
    session, events, _ = login_site
    if operation == 'logout':
        assert finish_login(session, 'first') == 'ready'
        events.clear()
    else:
        with ThreadPoolExecutor(max_workers=1) as worker:
            execute(worker, session.request, 'open')
        until(lambda: page_script(session.page, "document.querySelector('#loginForm')?.getClientRects().length"))
    old_page, old_profile = session.page, session._profile
    slow_ms = 2800 if host_deadline else 8500
    page_script(old_page, f'window.fixtureAuthPauses.{operation} = {slow_ms}')
    alive_when_reported = []
    session.saved_login_finished.connect(lambda _: alive_when_reported.append(
        (isValid(old_page), isValid(old_profile))))
    if host_deadline:
        signal = QSignalSpy(session.saved_login_finished)
        assert session.start_saved_login('second', 'fixture-only credential')
        until(lambda: page_script(old_page, "document.querySelector('#loginForm button').disabled"))
        session._expire_saved_login(session._saved_login_key)
        until(lambda: signal.count())
        assert signal.at(0) == ['unavailable']
    else:
        assert finish_login(session, 'second') == 'manual-required'
    QTest.qWait(3300)
    assert not auth_posts(events)
    assert alive_when_reported == [(False, False)]
    assert session.page is None and session._profile is None

    with ThreadPoolExecutor(max_workers=1) as worker:
        execute(worker, session.request, 'open')
    until(lambda: page_script(session.page, "document.querySelector('#loginForm')?.getClientRects().length"))
    assert session.page is not old_page
    assert finish_login(session, 'second') == 'ready'
    assert auth_posts(events) == [('/api/login', 'second')]


def test_closing_saved_login_invalidates_attempt_before_post(login_site):
    session, events, _ = login_site
    signal = QSignalSpy(session.saved_login_finished)
    assert session.start_saved_login('first', 'fixture-only credential')
    session.close()
    assert signal.count() == 1 and signal.at(0) == ['unavailable']
    assert not auth_posts(events)
