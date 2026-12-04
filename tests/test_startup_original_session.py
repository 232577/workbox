from PySide6.QtTest import QSignalSpy
from PySide6.QtWidgets import QApplication

from workbox.desktop.compact_ui import CompactPanel
from workbox.desktop.desktop_service import DesktopService
from workbox.team_delivery.application import IntakeController


def test_startup_resumes_saved_original_login_without_enabling_the_delivery_queue(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    service = DesktopService(tmp_path / 'anonymous.db')
    profile = tmp_path / '团队交件' / '这是家登录会话'
    profile.mkdir(parents=True)
    resumed = []
    monkeypatch.setattr(IntakeController, 'resume_original_session', lambda controller: resumed.append(controller),
                        raising=False)
    panel = CompactPanel(service, project_board_default=True)
    activated = QSignalSpy(panel.team_workspace_opened)
    try:
        panel.restore_team_start_page()
        app.processEvents()
        assert resumed == [panel.team_controller]
        assert panel.team_controller is not None
        assert panel.tabs.currentIndex() == 0
        assert activated.count() == 0

        panel.open_team_delivery()
        assert panel.tabs.currentWidget() is panel.team_page_container
        assert activated.count() == 1 and activated.at(0)[0] is resumed[0]
        panel.open_team_delivery()
        assert activated.count() == 1
    finally:
        if panel.team_controller is not None:
            panel.team_controller.stop()
        panel.document_pane.shutdown()
        panel.close()
        panel.deleteLater()
        app.processEvents()
