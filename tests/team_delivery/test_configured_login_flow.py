from types import SimpleNamespace

from PySide6.QtTest import QSignalSpy
from PySide6.QtWidgets import QApplication

from test_qt_site import until
from test_qt_site_saved_login import auth_posts, login_site
from workbox.desktop.compact_ui import CompactPanel
from workbox.desktop.desktop_service import DesktopService
from workbox.team_delivery import application
from workbox.team_delivery.original_login_store import OriginalLoginCredential


def test_configured_login_authenticates_at_startup_without_enabling_deliveries(login_site, tmp_path, monkeypatch):
    original, events, _ = login_site
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(application, 'LIVE_SITE_URL', original.origin)
    credential = OriginalLoginCredential('first', 'fixture-only credential')
    monkeypatch.setattr(CompactPanel, '_original_login_store', lambda _: SimpleNamespace(read=lambda: credential))
    panel = CompactPanel(DesktopService(tmp_path / 'anonymous.db'), project_board_default=True)
    activated = QSignalSpy(panel.team_workspace_opened)
    try:
        panel.restore_team_start_page()
        controller = panel.team_controller
        assert controller is not None
        until(lambda: controller._snapshot.account is not None, seconds=30)
        assert controller._snapshot.account.username == 'first'
        assert controller.current_personal_snapshot() is None
        assert not controller._site_session.window.isVisible()
        assert panel.tabs.currentIndex() == 0 and activated.count() == 0
        assert auth_posts(events) == [('/api/login', 'first')]
    finally:
        if panel.team_controller is not None:
            panel.team_controller.stop()
        panel.document_pane.shutdown()
        panel.close()
        panel.deleteLater()
        app.processEvents()
