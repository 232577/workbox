from types import SimpleNamespace

from PySide6.QtTest import QSignalSpy
from PySide6.QtWidgets import QApplication

from workbox.desktop.compact_ui import CompactPanel
from workbox.desktop.desktop_service import DesktopService
from workbox.team_delivery.application import IntakeController
from workbox.team_delivery.contracts import Account, Snapshot
from workbox.team_delivery.desktop import DesktopWindow


def test_startup_uses_configured_login_without_a_profile_or_delivery_activation(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    service = DesktopService(tmp_path / 'anonymous.db')
    credentials = SimpleNamespace(username='anonymous-user', password='fixture-secret')
    monkeypatch.setattr(CompactPanel, '_original_login_store',
                        lambda _: SimpleNamespace(read=lambda: credentials), raising=False)
    started = []
    monkeypatch.setattr(IntakeController, 'start_saved_original_login',
                        lambda controller, credential: started.append((controller, credential)), raising=False)
    panel = CompactPanel(service, project_board_default=True)
    activated = QSignalSpy(panel.team_workspace_opened)
    try:
        panel.restore_team_start_page()
        app.processEvents()
        assert started == [(panel.team_controller, credentials)]
        assert panel.tabs.currentIndex() == 0
        assert activated.count() == 0
    finally:
        if panel.team_controller is not None:
            panel.team_controller.stop()
        panel.document_pane.shutdown()
        panel.close()
        panel.deleteLater()
        app.processEvents()


def test_saved_login_withholds_old_account_until_the_new_identity_is_verified(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    window = DesktopWindow()
    controller = IntakeController(window, 'http://127.0.0.1:19345', None, tmp_path / 'journal',
                                  settings=tmp_path / 'settings.json', gateway=object())
    old = Snapshot(Account('first', '匿名材料员', 'material', 'session-first', 'anonymous-first'))
    new = Snapshot(Account('second', '匿名材料员', 'material', 'session-second', 'anonymous-second'))
    monkeypatch.setattr(controller._thread, 'is_alive', lambda: True)
    permits = []
    controller._site_session = SimpleNamespace(start_saved_login=lambda _user, _password: True,
                                               set_personal_writes_enabled=permits.append)
    try:
        controller.enable_personal_workspace()
        controller._show_snapshot(old)
        assert controller.current_personal_snapshot() == old and permits[-1]

        credential = SimpleNamespace(username='anonymous-second', password='fixture-secret')
        assert controller.start_saved_original_login(credential)
        controller._show_snapshot(old)
        assert controller.current_personal_snapshot() is None and not permits[-1]
        controller._saved_original_login_finished('ready')
        controller._show_snapshot(old)
        assert controller.current_personal_snapshot() is None and not permits[-1]

        controller._show_snapshot(new)
        assert controller.current_personal_snapshot() == new and permits[-1]
    finally:
        window.close()
        window.deleteLater()
        app.processEvents()
