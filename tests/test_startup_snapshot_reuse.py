"""Anonymous startup tests: real SQLite, Qt views, and source entry point."""

import os
from pathlib import Path
import subprocess
import sys
from threading import Event

from PySide6.QtCore import QObject, QMimeData, QPointF, QTimer, Signal, Qt
from PySide6.QtGui import QDragEnterEvent, QDropEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QSystemTrayIcon
import pytest

from workbox.desktop import data_session
from workbox.desktop.desktop_controller import FloatingController
from workbox.desktop.desktop_service import DesktopService
from workbox.team_delivery.original_login_store import OriginalLoginStore


class OfflineListener(QObject):
    """Used solely if this Linux test host prohibits Unix socket bind."""

    newConnection = Signal()

    @staticmethod
    def removeServer(_name):
        pass

    def listen(self, _name):
        return True

    def hasPendingConnections(self):
        return False

    def nextPendingConnection(self):
        raise AssertionError('offline listener has no connections by default')

    def close(self):
        pass


@pytest.fixture
def qapp(monkeypatch):
    app = QApplication.instance() or QApplication([])
    app.setQuitOnLastWindowClosed(False)
    probe = data_session.QLocalServer()
    if sys.platform != 'win32' and not probe.listen(f'WorkBox-startup-probe-{os.getpid()}'):
        monkeypatch.setattr(data_session, 'QLocalServer', OfflineListener)
    else:
        probe.close()
    if sys.platform != 'win32':
        # Test the normal, known-empty per-data Windows credential result,
        # which the Windows-only backend cannot produce on this host.
        monkeypatch.setattr(OriginalLoginStore, 'read', lambda _store: None)
    return app


def setup_service(path, *, complete=True):
    service = DesktopService(path / 'workbox.db')
    roots = service.workspaces.settings()
    service.workspaces.configure(roots['work_root'], roots['archive_root'], complete_setup=complete)
    return service


def wait_until(predicate):
    for _ in range(400):
        if predicate():
            return
        QTest.qWait(10)
    assert predicate()


def test_source_entry_panel_uses_one_snapshot(tmp_path):
    # Child process deliberately exercises _main, event dispatch, and shutdown.
    root = Path(__file__).resolve().parents[1]
    result = subprocess.run([sys.executable, str(Path(__file__).resolve()), str(tmp_path)],
                            cwd=root,
                            env={**os.environ, 'QT_QPA_PLATFORM': 'offscreen', 'PYTHONPATH': str(root)},
                            capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=20)
    assert result.returncode == 0, result.stdout + '\n' + result.stderr
    assert 'source entry first panel interactive; one complete read' in result.stdout


@pytest.fixture
def workbench(tmp_path, monkeypatch, qapp):
    service = setup_service(tmp_path / 'data')
    reads = []
    original = service.project_workbench_snapshot

    def snapshot(*args, **kwargs):
        reads.append((args, kwargs))
        return original(*args, **kwargs)

    monkeypatch.setattr(service, 'project_workbench_snapshot', snapshot)
    controller = FloatingController(service, tray_enabled=False, project_board_default=True)
    try:
        yield controller, service, reads
    finally:
        controller.shutdown()
        controller.dispose_ui()


@pytest.mark.parametrize('trigger', ['ball', 'shortcut', 'tray', 'feedback', 'activation'])
def test_default_open_uses_fresh_rows_after_hidden_start(workbench, monkeypatch, trigger):
    controller, service, reads = workbench
    if trigger == 'tray':
        controller.tray_enabled = True
    assert controller.start()
    assert not controller.panel.isVisible() and len(reads) == 1
    batch = service.db.create_capture('匿名收件', '匿名批次', [('隐藏后新增项目', False)])
    assert batch
    if trigger == 'ball':
        QTest.mouseClick(controller.orb, Qt.LeftButton, pos=controller.orb.rect().center())
    elif trigger == 'shortcut':
        controller.shortcut.activated.emit()
    elif trigger == 'tray':
        controller.tray.activated.emit(QSystemTrayIcon.Trigger)
    elif trigger == 'feedback':
        controller.bubble.open_requested.emit()
    else:
        class Socket(QObject):
            readyRead = Signal()
            disconnected = Signal()

        pending = [Socket(controller)]
        monkeypatch.setattr(controller.server, 'hasPendingConnections', lambda: bool(pending))
        monkeypatch.setattr(controller.server, 'nextPendingConnection', pending.pop)
        controller._activate()
    assert controller.panel.isVisible()
    assert len(reads) >= 2
    assert any(row['name'] == '隐藏后新增项目' for row in controller.panel._project_rows.values())
    count = len(reads)
    controller.panel.hide()
    controller.show_panel()
    assert controller.panel.isVisible() and len(reads) == count + 1


def test_first_drop_on_ball_is_a_real_intake_and_later_panel_can_show_it(workbench):
    controller, service, _ = workbench
    assert controller.start() and not controller.panel.isVisible()
    mime = QMimeData()
    mime.setText('1. 匿名首拖项目')
    center = controller.orb.rect().center()
    drag = QDragEnterEvent(center, Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
    QApplication.sendEvent(controller.orb, drag)
    assert drag.isAccepted()
    drop = QDropEvent(QPointF(center), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
    QApplication.sendEvent(controller.orb, drop)
    assert drop.isAccepted() and drop.dropAction() == Qt.CopyAction
    wait_until(lambda: bool(service.list_projects()) and controller.worker is None)
    controller.orb.open_requested.emit()
    assert controller.panel.isVisible()
    assert any(row['name'] == '匿名首拖项目' for row in controller.panel._project_rows.values())


@pytest.mark.parametrize('fault', ['projects', 'receipt', 'zip', 'archive', 'today'])
def test_incomplete_first_read_is_retried_on_startup_open(workbench, monkeypatch, fault):
    controller, service, reads = workbench
    owner, method = {
        'projects': (service, 'project_workbench_snapshot'),
        'receipt': (service, 'pending_receipts'),
        'zip': (service.snapshots, 'list_versions'),
        'archive': (service.snapshots, 'list_sources'),
        'today': (service.db, 'today_delivery_summary'),
    }[fault]
    original = getattr(owner, method)
    attempts = []

    def fail_once(*args, **kwargs):
        attempts.append(True)
        if len(attempts) == 1:
            raise OSError('匿名瞬时读取错误')
        return original(*args, **kwargs)

    monkeypatch.setattr(owner, method, fail_once)
    assert controller.start(show_panel_on_start=True)
    assert controller.panel.isVisible() and len(attempts) == 2
    assert len(reads) == (1 if fault == 'projects' else 2)
    assert not controller.panel._project_read_error
    assert not controller.panel._zip_attention_unreadable
    assert '读取失败' not in controller.panel.today_button.toolTip()
    assert '匿名瞬时读取错误' not in controller.panel.notice.toolTip()


def test_reload_clears_only_its_recovered_read_error(workbench, monkeypatch):
    controller, service, _ = workbench
    assert controller.start()
    panel = controller.panel
    panel.show_notice('匿名独立交付失败', kind='delivery-error')
    with monkeypatch.context() as preload:
        def unavailable():
            raise OSError('匿名待核对不可读')
        preload.setattr(service, 'pending_receipts', unavailable)
        assert panel.refresh() is False
        panel.show_notice('匿名低优先级成功', kind='page-success')
        assert '匿名待核对不可读' in panel.notice.toolTip()
    assert panel.refresh() is True
    assert panel.notice.toolTip() == '匿名独立交付失败'


def test_unknown_credentials_do_not_reuse_initial_read(workbench, monkeypatch):
    from workbox.team_delivery.original_login_store import OriginalLoginStoreError
    controller, _, reads = workbench

    def unavailable(_):
        raise OriginalLoginStoreError('匿名凭据模拟不可读')

    monkeypatch.setattr(OriginalLoginStore, 'read', unavailable)
    assert controller.start(show_panel_on_start=True)
    assert controller.panel.isVisible() and len(reads) == 2
    assert '匿名凭据模拟不可读' in controller.panel.notice.toolTip()


def test_startup_pending_archive_recovery_preserves_fresh_read(workbench, monkeypatch):
    controller, service, reads = workbench
    with service.db.connect() as conn:
        conn.execute("INSERT INTO managed_transfers (id,source,destination,metadata) VALUES ('anon','source','target','{}')")
    entered = Event()
    monkeypatch.setattr(service.archive, 'recover', lambda: entered.set() or {})
    assert controller.start(show_panel_on_start=True)
    assert controller.panel.isVisible() and len(reads) == 2
    wait_until(lambda: entered.is_set() and controller.worker is None)


@pytest.mark.parametrize('start_case', ['wizard', 'saved-team'])
def test_first_run_setup_and_saved_team_session_keep_normal_paths(workbench, monkeypatch, start_case):
    from workbox.team_delivery.application import IntakeController
    from workbox.team_delivery.configuration import ORIGINAL_PROFILE_NAME

    controller, service, reads = workbench
    roots = service.workspaces.settings()
    setup_calls = []
    resumed = []
    if start_case == 'wizard':
        monkeypatch.setattr(service.workspaces, 'setup_required', lambda: not setup_calls)
    else:
        profile = service.db.path.parent / '团队交件' / ORIGINAL_PROFILE_NAME
        profile.mkdir(parents=True)
        monkeypatch.setattr(IntakeController, 'resume_original_session', lambda site: resumed.append(site))

    def wizard():
        assert controller.owns_lock and controller.panel is None
        assert not controller.monitor_timer.isActive()
        setup_calls.append(roots['work_root'])
        return True

    assert controller.start(show_panel_on_start=True, setup_callback=wizard)
    assert len(setup_calls) == (1 if start_case == 'wizard' else 0) and len(reads) == 2
    assert controller.panel.isVisible() and controller.monitor_timer.isActive()
    if start_case == 'saved-team':
        wait_until(lambda: resumed == [controller.panel.team_controller])
    assert controller.panel.tabs.currentIndex() == 0 and controller.personal_site is None


def run_source_entry(data):
    from workbox import __main__ as entry
    from workbox.desktop import desktop_controller
    from workbox.desktop.compact_ui import CompactPanel

    service = setup_service(data)
    service.db.create_capture('匿名收件', '匿名批次', [('可操作的首屏项目', False)])
    if sys.platform != 'win32':
        data_session.QLocalServer = OfflineListener
        OriginalLoginStore.read = lambda _store: None
    observed = []
    reads = []
    refresh = CompactPanel.refresh

    def read(panel, *args, **kwargs):
        reads.append((args, kwargs))
        return refresh(panel, *args, **kwargs)

    class Observe(desktop_controller.FloatingController):
        def start(self, **kwargs):
            result = super().start(**kwargs)
            observed.append(self)
            QTimer.singleShot(0, verify)
            return result

    errors = []

    def verify():
        c, = observed
        try:
            assert c.panel.isVisible() and c.owns_lock
            assert len(reads) == 1, f'expected one complete startup refresh, got {len(reads)}'
            assert set(row['name'] for row in c.panel._project_rows.values()) == {'可操作的首屏项目'}
            assert c.panel.tabs.currentIndex() == 0 and c.panel.search.isEnabled()
            # Delivered input, not a splash or a Show event.
            c.panel.search.setFocus()
            QTest.keyClicks(c.panel.search, 'not found')
            assert c.panel.search.text() == 'not found' and not c.panel._project_rows
            print('source entry first panel interactive; one complete read', flush=True)
        except BaseException as error:
            errors.append(error)
        finally:
            c.request_quit()

    CompactPanel.refresh = read
    desktop_controller.FloatingController = Observe
    code = entry.main(['--data-dir', str(data), '--panel', '--no-tray'])
    if errors:
        raise errors[0]
    assert observed[0].closed and not observed[0].owns_lock
    return code


if __name__ == '__main__':
    raise SystemExit(run_source_entry(Path(sys.argv[1])))
