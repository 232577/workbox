"""The real entry must acquire the per-database lease before any migration."""

import json
import os
from pathlib import Path
import subprocess
import sys
import time

from PySide6.QtCore import QObject, QLockFile, Signal
from PySide6.QtNetwork import QLocalServer
from PySide6.QtWidgets import QApplication, QDialog
import pytest

from workbox.projects.database import Database


ROOT = Path(__file__).resolve().parents[1]
TRIGGER = 'original_site_clock_changed_binding'


def run_entry(*args):
    return subprocess.run(
        [sys.executable, '-m', 'workbox', *map(str, args)], cwd=ROOT,
        env={**os.environ, 'QT_QPA_PLATFORM': 'offscreen', 'PYTHONIOENCODING': 'utf-8'},
        capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=18,
    )


def trigger_present(db):
    with db.connect() as connection:
        return connection.execute("SELECT 1 FROM sqlite_master WHERE type='trigger' AND name=?",
                                  (TRIGGER,)).fetchone() is not None


@pytest.mark.parametrize(('flags', 'expected'), [(('--no-tray',), 0), (('--check',), 1)])
def test_secondary_entry_does_not_migrate_a_database_with_an_active_owner(tmp_path, flags, expected):
    data = tmp_path / 'anonymous'
    db = Database(data / 'workbox.db')
    # Model a compatible older schema whose primary is currently running.
    with db.connect() as connection:
        connection.execute(f'DROP TRIGGER {TRIGGER}')
    lease = QLockFile(str(db.path) + '.session.lock')
    lease.setStaleLockTime(0)
    assert lease.tryLock(0)
    try:
        secondary = run_entry('--data-dir', data / '..' / data.name, *flags)
        assert lease.isLocked() and lease.getLockInfo()[0] == os.getpid()
        assert not trigger_present(db), (secondary.returncode, secondary.stdout, secondary.stderr)
        assert secondary.returncode == expected, (secondary.stdout, secondary.stderr)
        if '--check' in flags:
            assert not secondary.stdout and '数据' in secondary.stderr and '占用' in secondary.stderr
    finally:
        lease.unlock()


def test_check_initializes_an_independent_data_directory_while_first_is_locked(tmp_path):
    occupied = tmp_path / 'first'
    first = Database(occupied / 'workbox.db')
    session = QLockFile(str(first.path) + '.session.lock')
    assert session.tryLock(0)
    try:
        other = tmp_path / 'independent' / 'data'
        result = run_entry('--check', '--data-dir', other)
        assert result.returncode == 0, (result.stdout, result.stderr)
        assert Path(json.loads(result.stdout)['database']) == (other / 'workbox.db').resolve()
        assert (other / 'workbox.db').is_file()
        assert not (other / 'workbox.db.session.lock').exists()
        assert session.isLocked()
    finally:
        session.unlock()


def test_build_info_does_not_initialize_or_lock_the_data_directory(tmp_path):
    data = tmp_path / 'not-created'
    report = tmp_path / 'build-info.json'
    result = run_entry('--build-info', '--data-dir', data, '--build-info-output', report)
    assert result.returncode == 0, result.stderr
    assert Path(json.loads(report.read_text('utf-8'))['data_dir']) == data.resolve()
    assert not data.exists()


def test_failed_check_releases_lease_without_replacing_existing_bytes(tmp_path):
    data = tmp_path / 'data'
    data.mkdir()
    db = data / 'workbox.db'
    original = b'isolated non-SQLite fixture'
    db.write_bytes(original)
    result = run_entry('--check', '--data-dir', data)
    assert result.returncode == 1 and not result.stdout
    assert db.read_bytes() == original
    assert not (data / 'workbox.db.session.lock').exists()


def test_check_reclaims_the_lock_of_a_real_exited_process(tmp_path):
    data = tmp_path / 'data'
    data.mkdir()
    lock = data / 'workbox.db.session.lock'
    crash = (
        "import os, sys\n"
        "from PySide6.QtCore import QLockFile\n"
        "lock = QLockFile(sys.argv[1])\n"
        "lock.setStaleLockTime(0)\n"
        "assert lock.tryLock(0)\n"
        "os._exit(88)\n"
    )
    proc = subprocess.run([sys.executable, '-c', crash, str(lock)], timeout=10, capture_output=True)
    assert proc.returncode == 88 and lock.is_file(), proc.stderr
    result = run_entry('--check', '--data-dir', data)
    assert result.returncode == 0, (result.stdout, result.stderr)
    assert (data / 'workbox.db').is_file() and not lock.exists()


def test_two_real_check_processes_only_one_enters_database_constructor(tmp_path):
    data = tmp_path / 'new data'
    go = tmp_path / 'begin'
    release = tmp_path / 'release'
    script = r"""
import os, sys, time
from pathlib import Path
from PySide6.QtCore import QLockFile
from workbox import __main__ as entry
data, begin, release, ready = map(Path, sys.argv[1:])
original = entry.WorkBox
def initialize(path):
    lease = QLockFile(str(path) + '.session.lock')
    assert lease.getLockInfo()[0] == os.getpid()
    (ready.with_suffix('.entered')).write_text('owns native Qt lock', encoding='utf-8')
    deadline = time.monotonic() + 12
    while not release.exists():
        assert time.monotonic() < deadline
        time.sleep(.02)
    return original(path)
entry.WorkBox = initialize
ready.touch()
deadline = time.monotonic() + 12
while not begin.exists():
    assert time.monotonic() < deadline
    time.sleep(.02)
raise SystemExit(entry.main(['--check', '--data-dir', str(data)]))
"""
    names = [tmp_path / 'one.ready', tmp_path / 'two.ready']
    processes = [subprocess.Popen(
        [sys.executable, '-c', script, str(data), str(go), str(release), str(name)], cwd=ROOT,
        env={**os.environ, 'PYTHONIOENCODING': 'utf-8'}, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, encoding='utf-8', errors='replace',
    ) for name in names]
    try:
        deadline = time.monotonic() + 8
        while not all(p.exists() for p in names) and time.monotonic() < deadline:
            time.sleep(.02)
        assert all(p.exists() for p in names)
        go.touch()
        deadline = time.monotonic() + 8
        while not any(p.poll() is not None for p in processes) and time.monotonic() < deadline:
            time.sleep(.02)
        assert [p.poll() for p in processes].count(1) == 1
        assert sum(p.with_suffix('.entered').is_file() for p in names) == 1
        assert not (data / 'workbox.db').exists()
        release.touch()
        results = [p.communicate(timeout=10) for p in processes]
        assert sorted(p.returncode for p in processes) == [0, 1], results
        assert (data / 'workbox.db').is_file() and not (data / 'workbox.db.session.lock').exists()
    finally:
        release.touch(exist_ok=True)
        for proc in processes:
            if proc.poll() is None:
                proc.kill()
            proc.communicate(timeout=6)


def test_lock_permissions_are_not_reported_as_an_existing_instance(monkeypatch, tmp_path):
    from workbox.desktop import data_session

    class DeniedLock:
        LockError = QLockFile.LockError

        def __init__(self, path):
            self.path = path

        def setStaleLockTime(self, deadline):
            assert deadline == 0

        def tryLock(self, timeout):
            return False

        def error(self):
            return QLockFile.LockError.PermissionError

    monkeypatch.setattr(data_session, 'QLockFile', DeniedLock)
    session = data_session.DesktopDataSession(tmp_path / 'workbox.db')
    monkeypatch.setattr(session, '_request_activation',
                        lambda: pytest.fail('a permissions error is not an activation target'))
    with pytest.raises(OSError, match='会话锁'):
        session.try_acquire(activate_existing=True)


@pytest.mark.parametrize('modal_open', [False, True])
def test_controller_adopts_held_lease_and_handles_early_activation(tmp_path, monkeypatch, modal_open):
    from workbox.desktop import data_session
    from workbox.desktop.desktop_controller import FloatingController
    from workbox.desktop.desktop_service import DesktopService

    app = QApplication.instance() or QApplication([])
    app.setQuitOnLastWindowClosed(False)

    class PendingConnection(QObject):
        readyRead = Signal()
        disconnected = Signal()

    class QueuedListener(QObject):
        newConnection = Signal()
        removed = []

        def __init__(self):
            super().__init__()
            self.connection = PendingConnection(self)
            self.closed = False

        @classmethod
        def removeServer(cls, name):
            cls.removed.append(name)

        def listen(self, name):
            assert name == session.server_name
            assert session.lock.getLockInfo()[0] == os.getpid()
            return True

        def hasPendingConnections(self):
            return self.connection is not None

        def nextPendingConnection(self):
            connection, self.connection = self.connection, None
            return connection

        def close(self):
            self.closed = True

    monkeypatch.setattr(data_session, 'QLocalServer', QueuedListener)
    session = data_session.DesktopDataSession(tmp_path / 'data' / 'workbox.db')
    assert session.try_acquire()
    listener = session.listen()
    assert not session.path.exists()
    service = DesktopService(session.path)
    controller = FloatingController(service, tray_enabled=False, data_session=session)
    monkeypatch.setattr(session, 'try_acquire', lambda **_: pytest.fail('must not acquire a second lock'))
    raised = []
    wizard_raised = []
    original_show = controller.show_panel

    def observe_open():
        modal = QApplication.activeModalWidget()
        raised.append((modal is not None, controller.panel is not None))
        if modal is not None:
            return original_show()

    monkeypatch.setattr(controller, 'show_panel', observe_open)
    monkeypatch.setattr(controller, '_raise_window', wizard_raised.append)

    def setup():
        assert controller.owns_lock and controller.server is listener and controller.panel is None
        listener.newConnection.emit()
        assert listener.hasPendingConnections() and raised == []
        if modal_open:
            wizard = QDialog()
            wizard.setModal(True)
            try:
                wizard.show()
                app.processEvents()
                assert QApplication.activeModalWidget() is wizard
                listener.newConnection.emit()
                assert wizard_raised == [wizard] and raised == [(True, False)]
                assert controller.panel is None and not listener.hasPendingConnections()
                assert not controller.monitor_timer.isActive()
            finally:
                wizard.close()
        paths = service.workspaces.settings()
        service.workspaces.configure(paths['work_root'], paths['archive_root'], complete_setup=True)
        return True

    try:
        assert controller.start(setup_callback=setup)
        assert controller.lock is session.lock and controller.server is listener
        assert QueuedListener.removed == [session.server_name]
        assert raised == ([(True, False)] if modal_open else [(False, True)])
        assert not listener.hasPendingConnections()
    finally:
        controller.shutdown()
        controller.dispose_ui()
    assert listener.closed and not session.lock.isLocked() and not controller.owns_lock


@pytest.mark.parametrize('failure', ['listener', 'database'])
def test_real_gui_entry_releases_lock_on_failure_before_controller(tmp_path, failure):
    data = tmp_path / 'new data'
    script = r"""
import sys
from pathlib import Path
from PySide6.QtCore import QObject, QLockFile
from PySide6.QtWidgets import QMessageBox
from workbox import __main__ as entry
from workbox.desktop import data_session, desktop_service
data = Path(sys.argv[1])
mode = sys.argv[2]
events = []
class FakeListener(QObject):
    @classmethod
    def removeServer(cls, name):
        events.append('clear')
    def listen(self, name):
        assert not (data / 'workbox.db').exists()
        assert QLockFile(str(data / 'workbox.db.session.lock')).getLockInfo()[0] > 0
        events.append('listen')
        return mode != 'listener'
    def close(self):
        events.append('close')
def fail_database(path):
    assert Path(path) == data / 'workbox.db'
    events.append('db')
    raise OSError('isolated DB-open failure')
data_session.QLocalServer = FakeListener
desktop_service.DesktopService = fail_database
def notice(*args):
    assert not (data / 'workbox.db.session.lock').exists()
    events.append('notice')
QMessageBox.critical = notice
assert entry.main(['--data-dir', str(data), '--no-tray']) == 1
if mode == 'listener':
    assert events == ['clear', 'listen', 'notice'], events
else:
    assert events == ['clear', 'listen', 'db', 'close', 'notice'], events
assert not (data / 'workbox.db').exists()
assert not (data / 'workbox.db.session.lock').exists()
"""
    result = subprocess.run([sys.executable, '-c', script, str(data), failure], cwd=ROOT,
                            env={**os.environ, 'QT_QPA_PLATFORM': 'offscreen'},
                            timeout=12, capture_output=True, text=True, encoding='utf-8', errors='replace')
    assert result.returncode == 0, (result.stdout, result.stderr)
    assert not (data / 'workbox.db').exists() and not (data / 'workbox.db.session.lock').exists()


def test_native_activation_sent_while_primary_has_not_opened_database(tmp_path):
    app = QApplication.instance() or QApplication([])
    probe = QLocalServer()
    probe_name = 'WorkBox-native-probe-' + str(os.getpid())
    if not probe.listen(probe_name):
        pytest.skip('平台禁止 Qt 本地服务器：' + probe.errorString())
    probe.close()
    data = tmp_path / 'anonymous'
    marker = tmp_path / 'held-before-db'
    release = tmp_path / 'allow-db'
    activated = tmp_path / 'existing-instance-raised'
    script = r"""
from pathlib import Path
import sys, time
from PySide6.QtCore import QLockFile, QTimer
from workbox import __main__ as entry
from workbox.desktop import desktop_controller, desktop_service
data, marker, release, activated = map(Path, sys.argv[1:])
original_service = desktop_service.DesktopService
class Primary(desktop_controller.FloatingController):
    def start(self, **kwargs):
        def setup():
            roots = self.service.workspaces.settings()
            self.service.workspaces.configure(roots['work_root'], roots['archive_root'], complete_setup=True)
            return True
        return super().start(setup_callback=setup)
    def show_panel(self):
        assert self.panel is not None and self.owns_lock
        activated.touch()
        QTimer.singleShot(0, self.request_quit)
        return True
def blocked_service(path):
    assert not Path(path).exists()
    assert QLockFile(str(path) + '.session.lock').getLockInfo()[0] > 0
    marker.touch()
    deadline = time.monotonic() + 12
    while not release.exists():
        assert time.monotonic() < deadline
        time.sleep(.02)
    return original_service(path)
desktop_service.DesktopService = blocked_service
desktop_controller.FloatingController = Primary
raise SystemExit(entry.main(['--data-dir', str(data), '--no-tray']))
"""
    primary = subprocess.Popen([sys.executable, '-c', script, str(data), str(marker), str(release), str(activated)],
                               cwd=ROOT, env={**os.environ, 'QT_QPA_PLATFORM': 'offscreen'},
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        deadline = time.monotonic() + 8
        while not marker.exists() and primary.poll() is None and time.monotonic() < deadline:
            time.sleep(.02)
        assert marker.exists()
        secondary = run_entry('--data-dir', data, '--panel', '--no-tray')
        assert secondary.returncode == 0 and not (data / 'workbox.db').exists()
        release.touch()
        output = primary.communicate(timeout=14)
        assert primary.returncode == 0 and activated.is_file(), output
        assert (data / 'workbox.db').is_file() and not (data / 'workbox.db.session.lock').exists()
    finally:
        if primary.poll() is None:
            primary.kill()
        primary.communicate(timeout=6)
