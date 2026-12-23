from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import subprocess
import sys
from threading import Thread
from time import monotonic, sleep

import pytest
from PySide6.QtCore import QObject, QPoint, Qt, QUrl, Signal
from PySide6.QtTest import QSignalSpy, QTest
from PySide6.QtWebEngineCore import QWebEngineScript
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QApplication, QComboBox, QLabel, QPushButton, QVBoxLayout, QWidget

from workbox.team_delivery.contracts import ActionUncertain, GatewayError, Stage
from workbox.team_delivery.qt_site import QtSiteGateway, QtSiteSession


_PAGE = br'''<!doctype html><meta charset=utf-8>
<div id="who" aria-label="current-account"></div>
<main id="app"><button id="idle">ordinary content</button>
<input id="editing"><div id="matList"><input type="checkbox" class="mat-check" value="202"></div>
<dialog id="active"><button>continue</button></dialog></main>
<script>document.getElementById('who').textContent = 'Alias' + ' \u00b7 ' + '\u6750\u6599';</script>'''


def until(predicate, seconds=12):
    end = monotonic() + seconds
    while monotonic() < end:
        current = predicate()
        if current:
            return current
        QTest.qWait(20)
    pytest.fail('anonymous original-site Qt operation timed out')


def execute(worker, function, *args, **kwargs):
    pending = worker.submit(function, *args, **kwargs)
    until(pending.done)
    return pending.result()


def page_script(page, source, world=QWebEngineScript.ScriptWorldId.MainWorld.value):
    result = []
    page.runJavaScript(source, world, result.append)
    until(lambda: result)
    return result[0]


def install_completion_view(page):
    """Install the anonymous site's in-place refresh and completed-project controls."""
    page_script(page, r'''(() => {
        const list = document.getElementById('matList');
        const controls = document.createElement('section');
        controls.innerHTML = `
            <button id="refreshApp">刷新系统数据</button>
            <span id="refreshStatus"></span>
            <label><input type="checkbox" id="matMine" checked>只看我的</label>
            <button id="matCompletedToggle" aria-expanded="false">已完成项目</button>`;
        list.before(controls);
        const mine = document.getElementById('matMine');
        const toggle = document.getElementById('matCompletedToggle');
        const status = document.getElementById('refreshStatus');
        const view = window.fixtureCompletionView = {
            ready: false, refreshes: 0, delay: 0, failRefresh: false, expandOnRefresh: false
        };
        let projects = [];

        const load = async () => {
            const response = await fetch('/api/state', {cache: 'no-store'});
            if (!response.ok) throw new Error('fixture refresh failed');
            projects = (await response.json()).projects;
        };
        const render = () => {
            const table = document.createElement('table');
            for (const project of projects) {
                if (mine.checked && project.matOwner !== 'fixture') continue;
                const completed = project.matStatus === '已完成';
                if (completed && toggle.getAttribute('aria-expanded') !== 'true') continue;
                const row = table.insertRow();
                row.classList.toggle('is-completed-project', completed);
                for (let index = 0; index < 11; index++) row.insertCell();
                const checkbox = document.createElement('input');
                checkbox.type = 'checkbox';
                checkbox.className = 'mat-check';
                checkbox.value = String(project.id);
                checkbox.dataset.status = project.matStatus;
                row.cells[0].append(checkbox);
                const name = document.createElement('span');
                name.className = 'project-name';
                name.title = name.textContent = project.name;
                row.cells[1].append(name);
                row.cells[4].textContent = project.matStatus;
                row.cells[6].textContent = project.matOwnerName || project.matOwner;
            }
            list.replaceChildren(table);
        };
        mine.addEventListener('change', render);
        toggle.addEventListener('click', () => {
            toggle.setAttribute('aria-expanded', toggle.getAttribute('aria-expanded') !== 'true');
            render();
        });
        document.getElementById('refreshApp').addEventListener('click', async () => {
            view.refreshes++;
            status.dataset.state = 'loading';
            status.textContent = '正在刷新系统数据…';
            try {
                if (view.delay) await new Promise(resolve => setTimeout(resolve, view.delay));
                if (view.failRefresh) throw new Error('fixture refresh failed');
                await load();
                mine.checked = false;
                toggle.setAttribute('aria-expanded', String(view.expandOnRefresh));
                render();
                status.dataset.state = 'success';
                status.textContent = '已刷新系统数据';
            } catch (_) {
                status.dataset.state = 'error';
                status.textContent = '刷新失败';
            }
        });
        load().then(() => {
            render();
            view.ready = true;
        });
        return true;
    })()''')
    until(lambda: page_script(page, 'window.fixtureCompletionView?.ready'))
    page_script(page, r'''(() => {
        const list = document.getElementById('matList');
        list.dataset.fixtureScrollCalls = '0';
        const originalScrollIntoView = Element.prototype.scrollIntoView;
        Element.prototype.scrollIntoView = function (...args) {
            if (list.contains(this)) {
                list.dataset.fixtureScrollCalls = String(Number(list.dataset.fixtureScrollCalls) + 1);
            }
            return originalScrollIntoView.apply(this, args);
        };
    })()''', QWebEngineScript.ScriptWorldId.ApplicationWorld.value)


@pytest.fixture
def site():
    app = QApplication.instance() or QApplication([])
    user = {'account': 'fixture', 'name': 'Alias', 'role': '材料', 'mustChange': False}
    rows = [{'id': key, 'name': '同名匿名件', 'matOwner': owner, 'matOwnerName': 'Alias', 'matStatus': '待制作'}
            for key, owner in ((201, 'fixture'), (202, 'fixture'), (203, 'another'))]
    history, failures = [], set()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def reply(self, material, media='application/json', status=200):
            raw = material if isinstance(material, bytes) else json.dumps(material).encode()
            self.send_response(status)
            self.send_header('Content-Type', media)
            self.send_header('Content-Length', str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            history.append(('GET', self.path, None))
            if self.path == '/':
                self.reply(_PAGE, 'text/html; charset=utf-8', 503 if 'fail-home' in failures else 200)
            elif self.path == '/api/me':
                self.reply({'user': user})
            elif self.path == '/api/state':
                release = monotonic() + 5
                while 'hold-state' in failures and monotonic() < release:
                    sleep(.01)
                try:
                    self.reply({'projects': rows})
                except (BrokenPipeError, ConnectionResetError):
                    pass
            else:
                self.send_error(404)

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            history.append(('POST', self.path, body))
            if self.path == '/api/logout':
                self.reply({'ok': True})
                return
            source, target = {'/api/start-material': (('待制作', '预审退回'), '进行中'),
                              '/api/complete-material': (('进行中',), '已完成')}[self.path]
            selected = [row for row in rows if row['id'] in body['ids']]
            assert len(selected) == 1 and selected[0]['matStatus'] in source
            if 'retain' not in failures:
                selected[0]['matStatus'] = target
            if 'drop-reply' in failures:
                self.close_connection = True
                return
            if 'proxy-html' in failures:
                self.reply(b'<h1>Proxy Error</h1>', 'text/html')
                return
            if 'rejected-status' in failures:
                self.reply({'ok': True}, status=403)
                return
            if 'rejected-json' in failures:
                self.reply({'ok': False, 'error': '匿名限制'})
                return
            self.reply({} if 'empty-json' in failures else {'ok': True})

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    session = QtSiteSession(f'http://127.0.0.1:{server.server_port}')
    gateway = QtSiteGateway(session)
    try:
        with ThreadPoolExecutor(max_workers=1) as worker:
            yield session, gateway, worker, user, rows, history, failures
    finally:
        session.close()
        QTest.qWait(30)
        server.shutdown()
        server.server_close()
        thread.join()


def open_site(fixture):
    session, gateway, worker, *_ = fixture
    execute(worker, gateway.open_login)
    until(lambda: any(item[1] == '/' for item in fixture[5]))
    until(lambda: page_script(session.page, "document.getElementById('who')?.textContent.includes('Alias')"))
    return session, gateway, worker


def writes(history):
    return [(path, body) for method, path, body in history if method == 'POST']


def test_narrow_original_window_zoom_reaches_clipped_control_without_reload(site, tmp_path):
    session, _, _ = open_site(site)
    window, page = session.window, session.page
    view = window.findChild(QWebEngineView)
    window.resize(660, 580)
    page_script(page, """(() => {
      document.body.style.cssText = 'margin:0;overflow-x:hidden';
      const strip = document.createElement('div');
      strip.style.cssText='width:100%;overflow:hidden';
      const row = document.createElement('div');
      row.style.cssText='width:1200px;text-align:right';
      const button = document.createElement('button');
      button.id='fixtureRight'; button.textContent='Anonymous action';
      button.onclick=()=>button.dataset.hit='yes';
      row.append(button); strip.append(row); document.body.prepend(strip);
    })()""")
    pos = """(() => {
        const el=document.querySelector('#fixtureRight'), r=el.getBoundingClientRect();
        const x=r.x+r.width/2, y=r.y+r.height/2;
        return JSON.stringify([document.elementFromPoint(x,y)===el,x,y,innerWidth]);
    })()"""
    coords = lambda: json.loads(page_script(page, pos))
    until(lambda: coords()[3] < 800)
    assert not coords()[0]
    assert window.grab().save(str(tmp_path / 'narrow-before.png'))
    home_loads = site[5].count(('GET', '/', None))
    zoom = window.findChild(QComboBox, 'originalSiteZoom')
    assert zoom is not None and zoom.accessibleName() and zoom.currentText() == '100%'
    assert zoom.focusPolicy() & Qt.FocusPolicy.TabFocus
    zoom.setFocus()
    QTest.keyClick(zoom, Qt.Key.Key_Home)
    until(lambda: coords()[0])
    _, x, y, css_width = coords()
    # Deliver a genuine Qt mouse event to Chromium. Do not click via JS.
    scale = view.width() / css_width
    QTest.mouseClick(view.focusProxy(), Qt.MouseButton.LeftButton, pos=QPoint(round(x*scale), round(y*scale)))
    until(lambda: page_script(page, "document.querySelector('#fixtureRight').dataset.hit === 'yes'"))
    assert window.grab().save(str(tmp_path / 'narrow-after.png'))
    window.resize(1280, 720)
    zoom.setCurrentText('100%')
    until(lambda: coords()[0] and coords()[3] >= 1200)
    assert page.zoomFactor() == 1 and window.grab().save(str(tmp_path / 'wide.png'))
    assert site[5].count(('GET', '/', None)) == home_loads and not writes(site[5])


def test_read_only_website_completion_reaches_the_linked_project(site, tmp_path):
    from workbox.desktop.desktop_service import DesktopService
    from workbox.projects.original_site import OriginalSiteProjects

    session, gateway, worker = open_site(site)
    rows, history = site[4:6]
    rows[0].update(name='匿名线上完成验收项目', lastOperatedAt='2026-11-26T05:00:00Z')
    service = DesktopService(tmp_path / 'workbox.db')
    original = OriginalSiteProjects(service.db, service.workspaces)
    pending = execute(worker, gateway.snapshot)
    service.sync_personal_site_snapshot(pending)
    task = pending.tasks[0]
    pid = original.binding_for_task(pending.account, task)
    assert pid is not None
    rows[0].update(matStatus='已完成')
    rows[0].pop('lastOperatedAt')
    without_timestamp = execute(worker, gateway.snapshot)
    service.sync_personal_site_snapshot(without_timestamp)
    assert not service.get_project(pid)['website_completed']
    for invalid in ('not-a-timestamp', '2026-11-26T06:00:00', '2026-02-31T06:00:00Z'):
        rows[0]['lastOperatedAt'] = invalid
        invalid_snapshot = execute(worker, gateway.snapshot)
        assert not invalid_snapshot.tasks[0].website_verified_revision
        service.sync_personal_site_snapshot(invalid_snapshot)
        assert not service.get_project(pid)['website_completed']
    rows[0]['lastOperatedAt'] = '2026-11-26T06:00:00Z'
    rows[2].update(matStatus='已完成', lastOperatedAt='2026-11-26T06:01:00Z')
    completed = execute(worker, gateway.snapshot)
    assert completed.tasks[0].website_verified_revision == completed.tasks[0].revision != task.revision
    service.sync_personal_site_snapshot(completed)
    assert service.get_project(pid)['website_completed']
    assert service.get_project(pid)['status'] == '待开发'
    assert not writes(history)


@pytest.mark.parametrize('website_status, include_unknown', [('材料完成', False), ('已完成', True)])
def test_completed_bound_project_survives_real_stage_and_unrelated_row(site, tmp_path, website_status, include_unknown):
    from workbox.desktop.desktop_service import DesktopService
    from workbox.desktop.toolbox_board import _board_status
    from workbox.projects.original_site import OriginalSiteProjects

    _, gateway, worker = open_site(site)
    rows, history = site[4:6]
    rows[0].update(name='匿名已提交项目', lastOperatedAt='2026-11-26T05:00:00Z')
    service = DesktopService(tmp_path / 'workbox.db')
    original = OriginalSiteProjects(service.db, service.workspaces)
    before = execute(worker, gateway.snapshot)
    service.sync_personal_site_snapshot(before)
    project_id = original.binding_for_task(before.account, before.tasks[0])
    assert _board_status(service.get_project(project_id)) == '待开发'

    rows[0].update(matStatus=website_status, lastOperatedAt='2026-11-26T06:00:00Z')
    if include_unknown:
        rows.append(dict(rows[0], id=990101, name='独立的未识别工序', matStatus='匿名未识别工序'))
    after = execute(worker, gateway.snapshot)
    service.sync_personal_site_snapshot(after)
    project = service.get_project(project_id)
    assert _board_status(project) == '网页已完成'
    assert project['status'] == '待开发'  # Keep the local source record; change only what the board displays.
    if include_unknown:
        unknown = next(task for task in after.tasks if task.id == '990101')
        assert not unknown.website_verified_revision
    assert not writes(history)


@pytest.mark.parametrize('website_status', ['材料完成', '已完成'])
def test_personal_poll_uses_updated_at_for_empty_operation_time(site, tmp_path, website_status):
    from workbox.desktop.desktop_service import DesktopService
    from workbox.desktop.toolbox_board import _board_status
    from workbox.projects.original_site import OriginalSiteProjects

    _, gateway, worker = open_site(site)
    rows, history = site[4:6]
    target = rows[0]
    target.update(name='匿名异地完成', lastOperatedAt='2026-11-26T05:00:00Z')
    service = DesktopService(tmp_path / 'workbox.db')
    original = OriginalSiteProjects(service.db, service.workspaces)

    def poll():
        packet = execute(worker, gateway.poll_snapshot)
        service.sync_personal_site_snapshot(packet)
        return packet

    before = poll()
    project_id = original.binding_for_task(before.account, before.tasks[0])
    assert project_id is not None
    assert _board_status(service.get_project(project_id)) == '待开发'
    target.update(matStatus=website_status, lastOperatedAt='', updatedAt='2026-11-26T06:00:00Z')
    rows.remove(target)
    assert all(task.id != '201' for task in poll().tasks)
    assert _board_status(service.get_project(project_id)) == '待开发'
    rows.insert(0, target)
    target['matOwner'] = 'another'
    assert all(task.id != '201' for task in poll().tasks)
    assert _board_status(service.get_project(project_id)) == '待开发'
    target['matOwner'] = 'fixture'
    target['name'] += '更名'
    poll()
    assert _board_status(service.get_project(project_id)) == '待开发'
    target['name'] = '匿名异地完成'
    for bad in ('invalid', ' ', '2026-11-26T06:00:00', '2026-02-31T06:00:00Z'):
        target['lastOperatedAt'] = bad
        task = next(t for t in poll().tasks if t.id == '201')
        assert not task.website_verified_revision
        assert _board_status(service.get_project(project_id)) == '待开发'

    target['lastOperatedAt'] = ''
    for stamp in ('2026-11-26T04:00:00Z', '2026-11-26T05:00:00Z', 'invalid'):
        target['updatedAt'] = stamp
        poll()
        assert _board_status(service.get_project(project_id)) == '待开发'
    target.update(lastOperatedAt='2026-11-26T04:00:00Z', updatedAt='2026-11-26T06:00:00Z')
    poll()
    assert _board_status(service.get_project(project_id)) == '待开发'

    target['lastOperatedAt'] = ''
    after = poll()
    task = next(t for t in after.tasks if t.id == '201')
    raw = execute(worker, gateway._request_target, after.account, task, 'target')
    assert raw['updated'] == '' and 'completionUpdatedAt' not in raw and 'completionObservedAt' not in raw
    assert gateway._task(after.account, raw).revision == task.revision
    assert after.account == before.account and task.website_verified_revision == task.revision
    assert task.website_observed_at == '2026-11-26T06:00:00.000000+00:00'
    assert _board_status(service.get_project(project_id)) == '网页已完成'
    target.update(matStatus='待制作', updatedAt='2026-11-26T07:00:00Z')
    assert not next(t for t in poll().tasks if t.id == '201').website_verified_revision
    target.update(lastOperatedAt='2026-11-26T05:30:00Z')
    poll()
    project = service.get_project(project_id)
    assert _board_status(project) == '网页已完成'
    assert project['status'] == '待开发'
    with service.db.connect() as connection:
        assert connection.execute('SELECT COUNT(*) FROM zips').fetchone()[0] == 0
        assert connection.execute('SELECT COUNT(*) FROM delivery_events').fetchone()[0] == 0
        assert connection.execute('SELECT COUNT(*) FROM original_site_deliveries').fetchone()[0] == 0
    assert not writes(history)


@pytest.mark.parametrize('operation_time', [
    pytest.param({'lastOperatedAt': 42}, id='number'),
    pytest.param({'lastOperatedAt': False}, id='boolean'),
    pytest.param({'lastOperatedAt': {}}, id='object'),
    pytest.param({'lastOperatedAt': []}, id='array'),
    pytest.param({'lastOperatedAt': None}, id='null'),
    pytest.param({}, id='missing'),
])
def test_malformed_operation_time_cannot_verify_completion(site, tmp_path, operation_time):
    from workbox.desktop.desktop_service import DesktopService
    from workbox.desktop.toolbox_board import _board_status
    from workbox.projects.original_site import OriginalSiteProjects

    _, gateway, worker = open_site(site)
    rows, history = site[4:6]
    target, sibling = rows[:2]
    target.update(name='匿名异地完工核对', lastOperatedAt='2026-11-26T05:00:00Z')
    # Non-completion rows retain the legacy updatedAt fallback.
    sibling.update(name='匿名普通项目', updatedAt='2026-11-26T05:01:00Z')
    service = DesktopService(tmp_path / 'workbox.db')
    original = OriginalSiteProjects(service.db, service.workspaces)
    before = execute(worker, gateway.poll_snapshot)
    service.sync_personal_site_snapshot(before)
    project_id = original.binding_for_task(before.account, before.tasks[0])
    assert project_id is not None and _board_status(service.get_project(project_id)) == '待开发'

    latest = '2026-11-26T06:00:00Z'
    target.update(matStatus='材料完成', updatedAt=latest)
    del target['lastOperatedAt']
    target.update(operation_time)
    packet = execute(worker, gateway.poll_snapshot)
    assert packet.account == before.account and [task.id for task in packet.tasks] == ['201', '202']
    task, normal = packet.tasks
    assert task.stage is Stage.COMPLETED
    assert normal.website_verified_revision == normal.revision
    assert normal.website_observed_at == '2026-11-26T05:01:00.000000+00:00'
    raw = execute(worker, gateway._request_target, packet.account, task, 'target')
    assert raw['updated'] == latest and not raw['timestampUnavailable']
    assert set(raw) == {'id', 'title', 'status', 'owner', 'ownerAccount', 'updated',
                        'timestampUnavailable', 'batchId', 'batchName', 'urgency'}
    assert gateway._task(packet.account, raw).revision == task.revision
    service.sync_personal_site_snapshot(packet)
    project = service.get_project(project_id)
    assert (task.website_verified_revision, task.website_observed_at, _board_status(project)) == ('', '', '待开发')
    assert project['status'] == '待开发'
    assert service.db.delivery_history()['event_count'] == 0
    assert not writes(history)


def test_explicit_site_clock_recovers_both_lanes_without_changing_revision(site, tmp_path):
    from pathlib import Path
    from workbox.desktop.desktop_service import DesktopService
    from workbox.projects.database import project_display_status
    from workbox.projects.original_site import OriginalSiteProjects

    _, gateway, worker = open_site(site)
    rows, history = site[4:6]
    rows[0]['name'], rows[1]['name'] = '匿名本地待交付', '匿名本地待开发'
    service = DesktopService(tmp_path / 'workbox.db')
    original = OriginalSiteProjects(service.db, service.workspaces)
    pending = execute(worker, gateway.poll_snapshot)
    service.sync_personal_site_snapshot(pending)
    ids = [original.binding_for_task(pending.account, task) for task in pending.tasks]
    assert len(ids) == 2 and None not in ids and ids[0] != ids[1]
    file = Path(service.workspaces.get_workspace(ids[0])['path']) / '匿名材料.txt'
    file.write_bytes(b'anonymous')
    service.set_status(ids[0], '待交付')

    def statuses():
        return [project_display_status(service.get_project(pid)) for pid in ids]

    stamp = '2026-11-26 06:00:00'
    rows[0].update(matStatus='已完成', updatedAt=stamp)
    rows[1].update(matStatus='材料完成', updatedAt=stamp)
    rows[2].update(matStatus='已完成', lastOperatedAt=stamp)
    for invalid in ('', '2026-02-30 06:00:00', '2026-11-26T06:00:00', '2026-11-26 06:00:00.0', None):
        for row in rows[:2]:
            row['lastOperatedAt'] = invalid
        previous = execute(worker, gateway.poll_snapshot)
        assert not any(task.website_verified_revision for task in previous.tasks)
        service.sync_personal_site_snapshot(previous)
        assert statuses() == ['待交付', '待开发']

    for row in rows[:2]:
        row['lastOperatedAt'] = stamp
    confirmed = execute(worker, gateway.poll_snapshot)
    # A real operation can match the old updatedAt fallback, even in the digest.
    assert confirmed.tasks == previous.tasks and confirmed != previous
    assert all(t.website_verified_revision == t.revision for t in confirmed.tasks)
    assert service.sync_personal_site_snapshot(confirmed) == 2
    assert service.sync_personal_site_snapshot(confirmed) == 0
    service = DesktopService(tmp_path / 'workbox.db')
    assert statuses() == ['网页已完成', '网页已完成']
    assert [service.get_project(pid)['status'] for pid in ids] == ['待交付', '待开发']
    assert service.db.count_pending_projects() == 0
    assert file.read_bytes() == b'anonymous'
    with service.db.connect() as connection:
        for table in ('delivery_events', 'original_site_deliveries', 'zips'):
            assert connection.execute('SELECT COUNT(*) FROM ' + table).fetchone()[0] == 0
    assert not writes(history)


def test_untimed_completion_applies_only_to_the_bound_account_in_qt(site, tmp_path):

    from workbox.desktop.desktop_service import DesktopService
    from workbox.projects.original_site import OriginalSiteProjects

    _, gateway, worker = open_site(site)
    user, rows, history = site[3:6]
    rows.pop(1)  # Keep one identically titled task for each distinct account.
    service = DesktopService(tmp_path / 'workbox.db')
    original = OriginalSiteProjects(service.db, service.workspaces)

    def sync_as(owner):
        user['account'] = owner
        packet = execute(worker, gateway.snapshot)
        service.sync_personal_site_snapshot(packet)
        return packet

    first = sync_as('fixture')
    first_id = original.binding_for_task(first.account, first.tasks[0])
    other = sync_as('another')
    other_id = original.create_for_selected(other.account, other.tasks[0], confirmed=True)
    assert first_id is not None and other_id is not None and first_id != other_id
    rows[0]['matStatus'] = '已完成'
    sync_as('another')
    assert not service.get_project(first_id)['website_completed']
    confirmed = sync_as('fixture')
    assert confirmed.tasks[0].website_verified_revision == confirmed.tasks[0].revision
    assert confirmed.tasks[0].website_observed_at == ''
    assert service.get_project(first_id)['website_completed']
    assert not service.get_project(other_id)['website_completed']
    assert service.get_project(first_id)['status'] == '待开发'
    rows[0].update(matStatus='待制作', lastOperatedAt='2026-11-26T05:00:00Z')
    sync_as('fixture')
    assert service.get_project(first_id)['website_completed']
    rows[0].update(matStatus='已完成', lastOperatedAt='2026-11-26T04:00:00Z')
    sync_as('fixture')
    rows[0].update(matStatus='待制作', lastOperatedAt='2026-11-26T05:00:00Z')
    sync_as('fixture')
    assert service.get_project(first_id)['website_completed']
    with service.db.connect() as connection:
        assert connection.execute('SELECT COUNT(*) FROM delivery_events').fetchone()[0] == 0
        assert connection.execute('SELECT COUNT(*) FROM original_site_deliveries').fetchone()[0] == 0
        if connection.execute("SELECT 1 FROM sqlite_master WHERE name='project_delivery_archives'").fetchone():
            assert connection.execute('SELECT COUNT(*) FROM project_delivery_archives').fetchone()[0] == 0
    assert not writes(history)


def test_original_batch_metadata_follows_urgency_from_the_same_site_batch(site):
    session, gateway, worker = open_site(site)
    rows, history = site[4:6]
    rows[0].update(batchId='source-1', batchUrgency='紧急', type='普通')
    rows[2].update(batchId='source-1', batchName='匿名批次', type='预审加急')
    rows[1].update(matStatus='预审退回', batchUrgency='进行中', type='普通')
    snapshot = execute(worker, gateway.snapshot)
    first, second = snapshot.tasks
    assert (first.original_batch_id, first.original_batch_name, first.original_urgency) == (
        'source-1', '匿名批次', '紧急')
    assert (second.original_batch_id, second.original_batch_name, second.original_urgency) == ('', '', '正常')
    assert second.stage is Stage.RETURNED

    del rows[0]['batchUrgency']
    updated = execute(worker, gateway.snapshot)
    assert updated.tasks[0].original_urgency == '比较紧急'
    assert updated.tasks[0] == first
    assert updated != snapshot
    assert execute(worker, gateway.read_material_task, snapshot.account, first).original_urgency == '比较紧急'

    session.set_personal_writes_enabled(True)
    started = execute(worker, gateway.start_verified, snapshot.account, first, personal=True)
    assert started.stage is Stage.WORKING
    assert writes(history) == [('/api/start-material', {'ids': [201]})]


def test_personal_write_uses_original_login_alone_and_verified_same_task(site):
    session, gateway, worker = open_site(site)
    history = site[5]
    snapshot = execute(worker, gateway.snapshot)
    actor, task = snapshot.account, snapshot.tasks[1]
    with pytest.raises(GatewayError):
        execute(worker, gateway.start_verified, actor, task, personal=True)
    assert writes(history) == []

    session.set_personal_writes_enabled(True)
    started = execute(worker, gateway.start_verified, actor, task, personal=True)
    assert started.stage is Stage.WORKING
    completed = execute(worker, gateway.complete_verified, actor, started, personal=True)
    assert completed.stage is Stage.COMPLETED
    assert execute(worker, gateway.read_submission, actor, task)
    assert writes(history) == [('/api/start-material', {'ids': [202]}),
                               ('/api/complete-material', {'ids': [202]})]


@pytest.mark.parametrize('native_expands', [False, True])
def test_personal_completion_refreshes_only_mine_without_showing_completed_rows(site, native_expands):
    session, gateway, worker = open_site(site)
    rows, history = site[4:6]
    rows[0]['matStatus'] = '已完成'
    rows[1]['matStatus'] = '进行中'
    rows.append(dict(rows[1], id=204, name='剩余匿名任务', matStatus='待制作'))
    install_completion_view(session.page)
    if native_expands:
        page_script(session.page, 'window.fixtureCompletionView.expandOnRefresh = true')
    snapshot = execute(worker, gateway.snapshot)
    actor, task = snapshot.account, snapshot.tasks[1]
    session.set_personal_writes_enabled(True)
    completed = execute(worker, gateway.complete_verified, actor, task, personal=True)
    assert page_script(session.page, """document.querySelector('input[value="202"]').dataset.status""") == '进行中'

    refreshed = execute(worker, gateway.refresh_personal_worklist, actor, completed)
    visible = page_script(session.page, r'''JSON.stringify([
        window.fixtureCompletionView.refreshes,
        Number(document.getElementById('matList').dataset.fixtureScrollCalls),
        document.getElementById('matMine').checked,
        document.getElementById('matCompletedToggle').getAttribute('aria-expanded'),
        [...document.querySelectorAll('#matList input.mat-check')].map(node => [node.value, node.dataset.status])
    ])''')
    assert refreshed, visible
    assert json.loads(visible) == [1, 0, True, 'false', [['204', '待制作']]]
    assert writes(history) == [('/api/complete-material', {'ids': [202]})]


@pytest.mark.parametrize('change', ['editing', 'filter', 'identity', 'revision', 'other-tab'])
def test_personal_completion_leaves_an_unavailable_original_view_untouched(site, change):
    session, gateway, worker = open_site(site)
    rows, history = site[4:6]
    rows[0]['matStatus'] = '已完成'
    install_completion_view(session.page)
    snapshot = execute(worker, gateway.snapshot)
    if change == 'editing':
        page_script(session.page, "document.getElementById('editing').focus()")
    elif change == 'filter':
        page_script(session.page, r'''document.getElementById('matList').insertAdjacentHTML(
            'beforebegin', '<input id="matSearch" value="正在核对的匿名项目">')''')
    elif change == 'identity':
        session._identity_changed()
    elif change == 'revision':
        rows[0]['lastOperatedAt'] = '2026-11-26T06:00:00Z'
    else:
        page_script(session.page, r'''(() => {
            const list = document.getElementById('matList');
            const tab = document.createElement('button');
            tab.dataset.page = 'material';
            tab.textContent = '材料';
            tab.addEventListener('click', () => { list.hidden = false; });
            list.before(tab);
            list.hidden = true;
        })()''')

    assert not execute(worker, gateway.refresh_personal_worklist, snapshot.account, snapshot.tasks[0])
    visible = page_script(session.page, r'''JSON.stringify([
        window.fixtureCompletionView.refreshes,
        document.getElementById('matCompletedToggle').getAttribute('aria-expanded')
    ])''')
    assert json.loads(visible) == [0, 'false']
    if change == 'other-tab':
        assert page_script(session.page, "document.getElementById('matList').hidden")
    assert not writes(history)


def test_manually_expanded_completed_view_blocks_auto_refresh_and_writes(site):
    session, gateway, worker = open_site(site)
    rows, history = site[4:6]
    rows[0]['matStatus'] = '已完成'
    install_completion_view(session.page)
    snapshot = execute(worker, gateway.snapshot)
    actor, completed, task = snapshot.account, *snapshot.tasks
    session.set_personal_writes_enabled(True)
    started = execute(worker, gateway.start_verified, actor, task, personal=True)
    assert started.stage is Stage.WORKING

    view = session.window.findChild(QWebEngineView)
    view.setFocus()
    page_script(session.page, "document.getElementById('matCompletedToggle').focus()")
    QTest.keyClick(view.focusProxy(), Qt.Key.Key_Space)
    until(lambda: page_script(session.page,
                              "document.getElementById('matCompletedToggle').getAttribute('aria-expanded')")
          == 'true')
    assert not execute(worker, gateway.refresh_personal_worklist, actor, completed)
    assert page_script(session.page, 'window.fixtureCompletionView.refreshes') == 0
    assert page_script(session.page, "document.getElementById('matCompletedToggle').getAttribute('aria-expanded')") == 'true'
    with pytest.raises(GatewayError, match='原站正在'):
        execute(worker, gateway.complete_verified, actor, started, personal=True)
    assert writes(history) == [('/api/start-material', {'ids': [202]})]


def test_personal_completion_refresh_failure_keeps_verified_delivery_without_repeating_write(site):
    session, gateway, worker = open_site(site)
    rows, history = site[4:6]
    rows[0]['matStatus'] = '进行中'
    install_completion_view(session.page)
    page_script(session.page, 'window.fixtureCompletionView.failRefresh = true')
    snapshot = execute(worker, gateway.snapshot)
    actor, task = snapshot.account, snapshot.tasks[0]
    session.set_personal_writes_enabled(True)
    completed = execute(worker, gateway.complete_verified, actor, task, personal=True)

    assert not execute(worker, gateway.refresh_personal_worklist, actor, completed)
    assert page_script(session.page, "document.getElementById('refreshStatus').dataset.state") == 'error'
    assert page_script(session.page, "document.getElementById('matMine').checked")
    assert page_script(session.page, "document.getElementById('matCompletedToggle').getAttribute('aria-expanded')") == 'false'
    assert execute(worker, gateway.read_submission, actor, completed)
    assert writes(history) == [('/api/complete-material', {'ids': [201]})]


def test_personal_write_stops_when_original_identity_changes_after_reservation(site):
    session, gateway, worker = open_site(site)
    session.set_personal_writes_enabled(True)
    snapshot = execute(worker, gateway.snapshot)

    def swap_at_gate(phase, event):
        if (phase, event) == ('start', 'before_dispatch'):
            session._mark_original_auth_change()

    with pytest.raises(GatewayError) as failure:
        execute(worker, gateway.start_verified, snapshot.account, snapshot.tasks[0], personal=True,
                phase_observer=swap_at_gate)
    assert not isinstance(failure.value, ActionUncertain)
    assert writes(site[5]) == []


def test_personal_write_never_passes_qt_egress_after_local_claim_revoked(site):
    session, gateway, worker = open_site(site)
    session.set_personal_writes_enabled(True)
    snapshot = execute(worker, gateway.snapshot)
    checks = []

    def revoked():
        checks.append(True)
        return False

    with pytest.raises(GatewayError) as failure:
        execute(worker, gateway.start_verified, snapshot.account, snapshot.tasks[0], personal=True, check_local=revoked)
    assert not isinstance(failure.value, ActionUncertain)
    assert checks == [True] and writes(site[5]) == []


def test_qt_original_site_loads_without_legacy_browser_dependency():
    subprocess.run([sys.executable, '-B', '-c',
                    "import sys; import workbox.team_delivery.qt_site; "
                    "assert not any(name.partition('.')[0] == 'playwright' for name in sys.modules)"], check=True)


def test_session_stays_offline_until_open_and_background_reads_only_own_projects(site):
    session, gateway, worker, user, rows, history, _ = site
    assert (session.page, session.window) == (None, None)
    assert execute(worker, gateway.current_account) is None
    assert execute(worker, gateway.poll_snapshot).tasks == ()
    assert history == []
    open_site(site)
    assert session.page.profile().isOffTheRecord()
    first = execute(worker, gateway.poll_snapshot)
    assert first.account.username == 'fixture'
    assert [(item.id, item.stage) for item in first.tasks] == [('201', Stage.READY), ('202', Stage.READY)]
    session.window.close()
    rows[0]['matStatus'] = '进行中'
    assert execute(worker, gateway.poll_snapshot).tasks[0].stage is Stage.WORKING
    assert not session.window.isVisible()
    assert not writes(history)
    user['account'] = 'replacement'
    switched = execute(worker, gateway.poll_snapshot)
    assert switched.account != first.account and switched.tasks == ()


def test_original_window_shows_and_recovers_from_failed_loading(site):
    session, gateway, worker, _, _, history, failures = site
    failures.add('fail-home')
    execute(worker, gateway.open_login)
    status = session.window.findChild(QLabel, 'originalSiteStatus')
    retry = session.window.findChild(QPushButton, 'originalSiteRetry')
    until(lambda: status is not None and status.isVisible() and retry.isEnabled() and retry.text() == '重试')
    assert '加载失败' in status.text()
    failures.remove('fail-home')
    retry.click()
    until(lambda: not status.isVisible())
    until(lambda: page_script(session.page, "document.getElementById('who')?.textContent.includes('Alias')"))
    assert [entry[1] for entry in history].count('/') == 2
    assert not writes(history)


def test_original_window_reopen_reloads_terminated_renderer_without_resetting_profile(site):
    session, gateway, worker = open_site(site)
    window, page, profile = session.window, session.page, session.page.profile()
    # PySide 6.8 cannot emit this enum from Python; exercise the production signal callback.
    session._original_renderer_terminated()
    status = window.findChild(QLabel, 'originalSiteStatus')
    assert status is not None and status.isVisible() and '渲染' in status.text()
    window.close()
    execute(worker, gateway.open_login)
    assert session.window is window and session.page is page and session.page.profile() is profile
    until(lambda: not status.isVisible())
    assert [entry[1] for entry in site[5]].count('/') == 2
    assert not writes(site[5])


def test_original_site_toolbar_does_not_take_webpage_space():
    app = QApplication.instance() or QApplication([])
    window = QWidget()
    window.resize(1060, 720)
    session = QtSiteSession('https://zheshijia.dpdns.org', window)
    layout = QVBoxLayout(window)
    layout.setContentsMargins(0, 0, 0, 0)
    view = QWidget(window)  # Layout-only stand-in; this case does not change zoom.
    session._add_original_site_toolbar(window, layout, view)
    layout.addWidget(view)
    session.window = window
    try:
        session._show_load_status('')
        window.show()
        app.processEvents()
        bar = window.findChild(QWidget, 'originalSiteStatusBar')
        assert bar.height() <= bar.sizeHint().height() + 2
    finally:
        session.close()


def test_original_site_manual_reload_reports_recovery_for_immediate_sync():
    app = QApplication.instance() or QApplication([])

    class Page(QObject):
        loadFinished = Signal(bool)

        def load(self, url):
            self.loaded = url

        def url(self):
            return self.loaded

    session = QtSiteSession('https://zheshijia.dpdns.org', app)
    page = Page()
    session.page = page
    signal = QSignalSpy(session.restored)
    try:
        session._reload_original_home()
        assert page.loaded == QUrl(session.origin + '/')
        page.loadFinished.emit(True)
        assert signal.count() == 1 and signal.at(0) == [True]
    finally:
        session.page = None
        session.close()


def test_original_window_can_reload_when_browser_reports_success(site):
    session, _, _ = open_site(site)
    page = session.page
    button = session.window.findChild(QPushButton, 'originalSiteRetry')
    until(lambda: button is not None and button.isVisible() and button.isEnabled())
    assert button.text() == '重新加载'
    bar = session.window.findChild(QWidget, 'originalSiteStatusBar')
    assert bar.height() <= bar.sizeHint().height() + 2
    button.click()
    until(lambda: len([entry for entry in site[5] if entry[1] == '/']) == 2 and button.isEnabled())
    assert session.page is page
    assert not writes(site[5])


def test_original_site_window_is_independent_and_reopens_same_session(site):
    session, gateway, worker, _, _, history, _ = site
    owner = QWidget()
    session.setParent(owner)
    owner.show()
    try:
        open_site(site)
        window, page = session.window, session.page
        assert session.parent() is owner
        assert window.parentWidget() is None and window.windowHandle().transientParent() is None
        assert window.windowType() == Qt.WindowType.Window
        flags = window.windowFlags()
        assert flags & Qt.WindowType.WindowMinimizeButtonHint
        assert flags & Qt.WindowType.WindowMaximizeButtonHint
        assert flags & Qt.WindowType.WindowCloseButtonHint
        assert not flags & Qt.WindowType.WindowStaysOnTopHint

        before = execute(worker, gateway.poll_snapshot)
        owner.hide()
        assert window.isVisible()
        window.showMaximized()
        assert window.isMaximized()
        window.showMinimized()
        assert window.isMinimized()
        assert execute(worker, gateway.poll_snapshot) == before
        assert window.isMinimized()

        execute(worker, gateway.open_login)
        assert session.window is window and session.page is page
        assert window.isVisible() and window.isMaximized() and not window.isMinimized()
        window.close()
        assert not window.isVisible()
        execute(worker, gateway.open_login)
        assert window.isVisible() and session.page is page
        assert [entry for entry in history if entry[1] == '/'] == [('GET', '/', None)]
        assert not writes(history)
    finally:
        session.setParent(None)
        owner.close()


def test_submit_transitions_only_the_verified_task_and_repeat_is_read_only(site):
    _, gateway, worker = open_site(site)
    _, _, _, _, rows, history, _ = site
    snap = execute(worker, gateway.poll_snapshot)
    task = snap.tasks[0]
    phases = []
    receipt = execute(worker, gateway.submit_verified, snap.account, task,
                      phase_observer=lambda *args: phases.append(args))
    assert (receipt.task_id, receipt.account, receipt.submitted_now) == ('201', 'fixture', True)
    assert phases == [('start', 'before_dispatch'), ('start', 'verified'),
                      ('complete', 'before_dispatch'), ('complete', 'verified')]
    assert writes(history) == [('/api/start-material', {'ids': [201]}),
                                ('/api/complete-material', {'ids': [201]})]
    assert rows[1]['matStatus'] == rows[2]['matStatus'] == '待制作'
    assert execute(worker, gateway.read_submission, snap.account, task)
    assert not execute(worker, gateway.submit_verified, snap.account, task).submitted_now
    assert len(writes(history)) == 2


@pytest.mark.parametrize('script', ["document.querySelector('.mat-check').checked=true",
                                   "document.getElementById('active').showModal()",
                                   "document.getElementById('editing').focus()"])
def test_write_yields_to_existing_page_interaction(site, script):
    session, gateway, worker = open_site(site)
    snap = execute(worker, gateway.poll_snapshot)
    page_script(session.page, script)
    with pytest.raises(GatewayError):
        execute(worker, gateway.submit_verified, snap.account, snap.tasks[0])
    assert not writes(site[5])
    assert execute(worker, gateway.poll_snapshot) == snap


def test_material_filters_and_visible_role_dialog_only_block_automatic_writes(site):
    session, gateway, worker = open_site(site)
    snap = execute(worker, gateway.poll_snapshot)
    examples = (
        '<section role="dialog">visible custom dialog</section>',
        '<section id="matReminders"><button data-stage-reminder="overdue" aria-pressed="true">Overdue</button></section>',
        '<input id="matRemark" value="remark">',
        '<input id="matCreatedDate" type="date" value="2026-11-25">',
        '<input id="matOperationDate" type="date" value="2026-11-25">',
        '<details id="matFilter"><input type="checkbox" checked></details>',
        '<details id="matType" open><summary>Types</summary></details>',
        '<button id="matBatchFocus">Batch focus</button>',
        '<button id="matCompletedToggle" aria-expanded="true">Show completed</button>',
        '<input id="matMine" type="checkbox">',
    )
    for html in examples:
        page_script(session.page, f'''(() => {{
            document.getElementById('filter-probe')?.remove();
            const probe = document.createElement('div'); probe.id = 'filter-probe';
            probe.innerHTML = {json.dumps(html)}; document.body.append(probe);
        }})()''')
        with pytest.raises(GatewayError, match='原站正在'):
            execute(worker, gateway.submit_verified, snap.account, snap.tasks[0])
        assert not writes(site[5]), html
        assert execute(worker, gateway.poll_snapshot) == snap


def test_unknown_write_response_only_allows_readback_without_resend(site):
    _, gateway, worker = open_site(site)
    _, _, _, _, rows, history, failures = site
    rows[0]['matStatus'] = '进行中'
    snap = execute(worker, gateway.poll_snapshot)
    failures.update(('retain', 'drop-reply'))
    stages = []
    with pytest.raises(ActionUncertain):
        execute(worker, gateway.complete_verified, snap.account, snap.tasks[0],
                phase_observer=lambda *args: stages.append(args))
    assert stages == [('complete', 'before_dispatch'), ('complete', 'uncertain')]
    assert execute(worker, gateway.read_material_task, snap.account, snap.tasks[0]).stage is Stage.WORKING
    assert not execute(worker, gateway.read_submission, snap.account, snap.tasks[0])
    with pytest.raises(ActionUncertain):
        execute(worker, gateway.complete_verified, snap.account, snap.tasks[0])
    with pytest.raises(ActionUncertain):
        execute(worker, gateway.submit_verified, snap.account, snap.tasks[0])
    assert writes(history) == [('/api/complete-material', {'ids': [201]})]


def test_verified_working_after_lost_start_receipt_allows_one_complete_but_no_start_replay(site):
    _, gateway, worker = open_site(site)
    _, _, _, _, _, history, failures = site
    snap = execute(worker, gateway.poll_snapshot)
    task, phases = snap.tasks[0], []

    def observe(*args):
        phases.append(args)

    failures.add('drop-reply')
    with pytest.raises(ActionUncertain):
        execute(worker, gateway.start_verified, snap.account, task, phase_observer=observe)
    working = execute(worker, gateway.read_material_task, snap.account, task)
    assert working.stage is Stage.WORKING
    with pytest.raises(ActionUncertain):
        execute(worker, gateway.start_verified, snap.account, task, phase_observer=observe)
    failures.discard('drop-reply')
    done = execute(worker, gateway.complete_verified, snap.account, working, phase_observer=observe)
    assert done.stage is Stage.COMPLETED
    assert phases == [('start', 'before_dispatch'), ('start', 'uncertain'),
                      ('complete', 'before_dispatch'), ('complete', 'verified')]
    assert writes(history) == [('/api/start-material', {'ids': [201]}),
                                ('/api/complete-material', {'ids': [201]})]


def test_copy_start_qt_browser_posts_only_the_selected_task_and_reads_working(site, tmp_path):
    from workbox.team_delivery.office_handoff import HandoffLog
    from workbox.team_delivery.site_attempt import start_copied_site

    session, gateway, worker = open_site(site)
    session.set_personal_writes_enabled(True)
    snapshot = execute(worker, gateway.snapshot)
    task = snapshot.tasks[0]
    journal = HandoffLog(tmp_path / 'copy-start.sqlite')

    def start():
        return execute(worker, start_copied_site, gateway, snapshot.account, task, journal,
                       lambda: None, check_local=lambda: True)

    assert start().stage is Stage.WORKING
    assert start().stage is Stage.WORKING
    assert writes(site[5]) == [('/api/start-material', {'ids': [201]})]


def test_personal_recovery_from_lost_start_rechecks_claim_at_qt_egress(site, tmp_path):
    from workbox.team_delivery.office_handoff import HandoffLog
    from workbox.team_delivery.site_attempt import submit_personal_site

    session, gateway, worker = open_site(site)
    session.set_personal_writes_enabled(True)
    snapshot = execute(worker, gateway.snapshot)
    task = snapshot.tasks[0]
    journal = HandoffLog(tmp_path / 'attempts.sqlite')

    def deliver(**options):
        return execute(worker, submit_personal_site, gateway, snapshot.account, task, '12', journal,
                       lambda: None, **options)

    failures = site[6]
    failures.add('drop-reply')
    assert deliver(check_local=lambda: True) is None
    assert execute(worker, gateway.read_material_task, snapshot.account, task).stage is Stage.WORKING
    failures.remove('drop-reply')
    checks = iter((True, False, False))
    with pytest.raises(GatewayError, match='本地交付已变化'):
        deliver(verify_only=True, resume_working=True, check_local=lambda: next(checks))
    assert writes(site[5]) == [('/api/start-material', {'ids': [201]})]

    done = deliver(verify_only=True, resume_working=True, check_local=lambda: True)
    assert done is not None and done.stage is Stage.COMPLETED
    assert deliver(verify_only=True) == done
    assert writes(site[5]) == [('/api/start-material', {'ids': [201]}),
                               ('/api/complete-material', {'ids': [201]})]


@pytest.mark.parametrize('response', ['proxy-html', 'rejected-status', 'rejected-json', 'drop-reply'])
def test_completion_seen_after_invalid_post_acknowledgement_is_only_readback(site, response):
    _, gateway, worker = open_site(site)
    _, _, _, _, rows, history, failures = site
    rows[0]['matStatus'] = '进行中'
    snap = execute(worker, gateway.poll_snapshot)
    failures.add(response)
    with pytest.raises(ActionUncertain):
        execute(worker, gateway.submit_verified, snap.account, snap.tasks[0])
    assert execute(worker, gateway.read_submission, snap.account, snap.tasks[0])
    assert not execute(worker, gateway.submit_verified, snap.account, snap.tasks[0]).submitted_now
    assert writes(history) == [('/api/complete-material', {'ids': [201]})]


@pytest.mark.parametrize('retain', [True, False])
def test_valid_success_json_without_explicit_ok_still_requires_state_readback(site, retain):
    _, gateway, worker = open_site(site)
    _, _, _, _, rows, history, failures = site
    rows[0]['matStatus'] = '进行中'
    snap = execute(worker, gateway.poll_snapshot)
    failures.add('empty-json')
    if retain:
        failures.add('retain')
        with pytest.raises(ActionUncertain):
            execute(worker, gateway.submit_verified, snap.account, snap.tasks[0])
    else:
        assert execute(worker, gateway.submit_verified, snap.account, snap.tasks[0]).submitted_now
    assert execute(worker, gateway.read_submission, snap.account, snap.tasks[0]) is not retain
    assert writes(history) == [('/api/complete-material', {'ids': [201]})]


def write_params(gateway, worker):
    snap = execute(worker, gateway.poll_snapshot)
    row = execute(worker, gateway._request_target, snap.account, snap.tasks[0], 'target')
    return {**row, 'account': gateway._observation}, gateway._epoch


def test_expired_gui_queue_never_dispatches_and_is_known_unsent(site, monkeypatch):
    from workbox.team_delivery import qt_site

    session, gateway, worker = open_site(site)
    params, epoch = write_params(gateway, worker)
    monkeypatch.setattr(qt_site, '_TIMEOUT', .02)
    # Keep the GUI busy until the worker expires. The queued slot must not send later.
    result = worker.submit(session.request, 'start-material', params, expected_epoch=epoch)
    with pytest.raises(GatewayError) as failure:
        result.result(timeout=3)
    assert not isinstance(failure.value, ActionUncertain)
    QTest.qWait(200)
    assert not writes(site[5])


def test_close_releases_worker_before_join_and_cancels_late_authentication_read(site):
    session, gateway, worker = open_site(site)
    params, epoch = write_params(gateway, worker)
    history, failures = site[5:]
    failures.add('hold-state')
    baseline = len([item for item in history if item[1] == '/api/state'])
    result = worker.submit(session.request, 'start-material', params, expected_epoch=epoch)
    until(lambda: len([item for item in history if item[1] == '/api/state']) > baseline)
    session.close()
    failures.discard('hold-state')
    with pytest.raises(ActionUncertain):
        result.result(timeout=1)
    QTest.qWait(250)
    assert not writes(history)


def test_same_display_after_auth_epoch_change_cannot_reuse_previous_permission(site):
    session, gateway, worker = open_site(site)
    params, epoch = write_params(gateway, worker)
    session._identity_changed()
    with pytest.raises(GatewayError, match='登录已变化') as failure:
        execute(worker, session.request, 'start-material', params, expected_epoch=epoch)
    assert not isinstance(failure.value, ActionUncertain)
    assert not writes(site[5])


def test_new_native_operation_date_invalidates_saved_task_even_when_stage_is_unchanged(site):
    _, gateway, worker = open_site(site)
    snap = execute(worker, gateway.poll_snapshot)
    site[4][0]['lastOperatedAt'] = '2026-11-25T05:00:00Z'
    with pytest.raises(GatewayError, match='发生变化'):
        execute(worker, gateway.submit_verified, snap.account, snap.tasks[0])
    assert not writes(site[5])


def test_explicit_reveal_can_open_native_material_view_and_page_to_exact_id(site):
    session, gateway, worker = open_site(site)
    snap = execute(worker, gateway.poll_snapshot)
    page_script(session.page, r'''(() => {
        const list = document.getElementById('matList');
        list.hidden = true;
        const nav = document.createElement('button');
        nav.dataset.page = 'material';
        nav.textContent = '打开材料清单';
        nav.onclick = () => { list.hidden = false; };
        document.body.append(nav);
        const render = page => list.innerHTML =
            `<table><tr><td><input type="checkbox" class="mat-check" value="${page === 1 ? 202 : 201}"
                    data-status="待制作"></td><td><span class="project-name">同名匿名件</span></td>
                    <td></td><td></td><td>待制作</td><td></td><td>Alias</td></tr></table>` +
            `<div id="matPager">第 ${page}/2 页 <button data-action="page" data-kind="mat">${page === 1 ? '下一页' : '上一页'}</button></div>`;
        list.addEventListener('click', event => {
            if (event.target.dataset.action === 'page') render(2);
        });
        render(1);
    })()''')
    session.window.close()
    execute(worker, gateway.reveal_task, snap.account, snap.tasks[0])
    assert session.window.isVisible()
    assert page_script(session.page, "document.querySelector('input.mat-check').value") == '201'
    assert not writes(site[5])


class _EgressProbe:
    """Expose Qt transport decisions without requiring the controller's separate guard module."""

    def __init__(self):
        self.confirmed = False
        self.issued = False
        self.dispatched = False
        self.denied = []

    def invalidate(self):
        self.confirmed = False

    def write_token(self):
        if not self.confirmed:
            raise GatewayError('登录已变化')
        self.issued = True
        return 'anonymous-once'

    def accept_request(self, request):
        tokens = [bytes(value) for name, value in request.httpHeaders().items()
                  if bytes(name).lower() == b'x-workbox-auto']
        if not tokens:
            return True
        if not self.confirmed:
            self.denied.extend(tokens)
            return False
        self.dispatched = True
        self.confirmed = False
        return True

    def finish_write(self, token):
        assert token == 'anonymous-once'
        return self.dispatched


def test_other_account_invalidated_during_preflight_is_blocked_at_real_qt_egress(site):
    session, gateway, worker, _, _, history, failures = site
    guard = _EgressProbe()
    session._pair_guard = guard
    open_site(site)
    snap = execute(worker, gateway.poll_snapshot)
    phases, baseline = [], []

    def observe(phase, event):
        phases.append((phase, event))
        if event == 'before_dispatch':
            baseline.append(sum(path == '/api/state' for _, path, _ in history))
            failures.add('hold-state')

    guard.confirmed = True
    result = worker.submit(gateway.start_verified, snap.account, snap.tasks[0], phase_observer=observe)
    try:
        until(lambda: guard.issued and sum(path == '/api/state' for _, path, _ in history) > baseline[0])
        guard.invalidate()  # The office side has switched while the original-site read is still in flight.
    finally:
        failures.discard('hold-state')
    until(result.done)
    with pytest.raises(GatewayError, match='未发送') as failure:
        result.result()
    assert not isinstance(failure.value, ActionUncertain)
    assert phases == [('start', 'before_dispatch'), ('start', 'not_sent')]
    assert guard.denied == [b'anonymous-once']
    assert writes(history) == []
    page_script(session.page, "fetch('/api/logout',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'}); true")
    until(lambda: writes(history))
    assert writes(history) == [('/api/logout', {})]
