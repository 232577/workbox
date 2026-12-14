from os import environ
from pathlib import Path
from time import monotonic, sleep

import pytest
from PySide6.QtCore import QTimer
from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import QApplication, QMessageBox

from workbox.desktop.desktop_service import DesktopService


def test_explicit_empty_completion_never_creates_delivery_event(tmp_path):
    service = DesktopService(tmp_path / 'workbox.db')
    project_id, = service.receive_text('匿名归档检索系统')['project_ids']
    with pytest.raises(ValueError):
        service.confirm_empty_delivery(project_id)
    assert service.get_project(project_id)['status'] == '待开发'
    service.confirm_empty_delivery(project_id, confirmed=True)
    project = service.get_project(project_id)
    assert project['status'] == '已交付'
    assert project['local_empty_delivery']
    assert not project['website_completed']
    assert not project['delivered_at'] and not project['delivered_zip_id']
    with service.db.connect() as connection:
        assert connection.execute('SELECT COUNT(*) FROM delivery_events').fetchone()[0] == 0
        assert connection.execute('SELECT COUNT(*) FROM local_empty_deliveries').fetchone()[0] == 1
    with pytest.raises(ValueError):
        service.confirm_empty_delivery(project_id, confirmed=True)


def test_context_menu_empty_delivery_requires_default_cancel(tmp_path):
    from workbox.desktop.desktop_controller import FloatingController

    app = QApplication.instance() or QApplication([])
    font_ids = []
    if app.platformName() == 'offscreen' and 'WINDIR' in environ:
        for name in ('msyh.ttc', 'msyhbd.ttc'):
            font_id = QFontDatabase.addApplicationFont(str(Path(environ['WINDIR']) / 'Fonts' / name))
            if font_id >= 0:
                font_ids.append(font_id)
    service = DesktopService(tmp_path / 'workbox.db')
    project_id, = service.receive_text('匿名归档检索系统')['project_ids']
    controller = FloatingController(service, tray_enabled=False, project_board_default=True)
    assert controller.start()
    controller.monitor_timer.stop()
    controller.show_panel()
    panel = controller.panel
    menu = panel.project_context_menu(project_id)
    action = next(action for action in menu.actions() if action.text() == '确认无文件交付…')
    received = []
    panel.empty_delivery_requested.connect(received.append)

    rendered = []

    def trigger(answer):
        def choose():
            modal = app.activeModalWidget()
            if isinstance(modal, QMessageBox):
                rendered.append((modal.defaultButton() is modal.button(QMessageBox.No),
                                 '不会提交' in modal.text() and '不计入实际文件交付统计' in modal.text(),
                                 modal.button(QMessageBox.Yes).text(), modal.button(QMessageBox.No).text()))
                modal.grab().save(str(tmp_path / 'empty-delivery-confirmation.png'))
                modal.button(answer).click()
        QTimer.singleShot(0, choose)
        action.trigger()

    try:
        trigger(QMessageBox.No)
        assert received == []
        assert service.get_project(project_id)['status'] == '待开发'
        trigger(QMessageBox.Yes)
        assert received == [project_id]
        deadline = monotonic() + 10
        while controller.busy and monotonic() < deadline:
            app.processEvents()
            sleep(0.015)
        assert not controller.busy
        assert service.get_project(project_id)['local_empty_delivery']
        assert rendered == [(True, True, '确认交付', '取消')] * 2
        assert service.db.delivery_history()['event_count'] == 0
        assert panel.grab().save(str(tmp_path / 'confirmed-empty-delivery.png'))
    finally:
        controller.shutdown()
        controller.dispose_ui()
        for font_id in font_ids:
            QFontDatabase.removeApplicationFont(font_id)


def test_material_added_during_confirmation_blocks_empty_completion(tmp_path):
    service = DesktopService(tmp_path / 'workbox.db')
    project_id, = service.receive_text('匿名项目管理系统')['project_ids']
    workspace = Path(service.workspaces.get_workspace(project_id)['path'])
    assert service.can_confirm_empty_delivery(project_id)
    (workspace / '匿名材料.docx').write_bytes(b'anonymous')
    with pytest.raises(ValueError):
        service.confirm_empty_delivery(project_id, confirmed=True)
    assert service.get_project(project_id)['status'] == '待开发'


def test_missing_registered_material_is_not_treated_as_no_files(tmp_path):
    service = DesktopService(tmp_path / 'workbox.db')
    project_id, = service.receive_text('匿名项目管理系统')['project_ids']
    source = tmp_path / '匿名项目管理系统.txt'
    source.write_text('匿名材料', encoding='utf-8')
    recorded = service.receive_path(source, project_id=project_id)['file']
    Path(recorded['path']).unlink()
    before = service.get_project(project_id)['status']
    with pytest.raises(ValueError):
        service.confirm_empty_delivery(project_id, confirmed=True)
    assert service.get_project(project_id)['status'] == before
    assert not service.get_project(project_id)['local_empty_delivery']
