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


def test_no_file_confirmation_has_distinct_badges_and_batch_counts(tmp_path):
    from PySide6.QtWidgets import QLabel
    from workbox.desktop.desktop_controller import FloatingController
    from workbox.desktop.fluent_views import batch_progress_details
    from workbox.team_delivery.contracts import Account, Snapshot, Stage, Task

    service = DesktopService(tmp_path / 'workbox.db')
    titles = ('匿名无材料核对工具', '匿名真实交件系统', '匿名待开发平台')
    receipt = service.receive_text('\n'.join(f'{i}. {title}' for i, title in enumerate(titles, 1)))
    project_ids = receipt['project_ids']
    no_file, actual, pending = project_ids
    account = Account('anonymous', '匿名账号', 'material', 'anonymous', 'fixture')
    tasks = tuple(Task(str(701+i), title, account.id, Stage.READY, 'anonymous',
                       original_batch_id='anon-batch', original_batch_name='匿名原站混合批次')
                  for i, title in enumerate(titles))
    service.sync_personal_site_snapshot(Snapshot(account, tasks))
    assert [service.get_project(pid)['original_task_id'] for pid in project_ids] == ['701', '702', '703']

    def batch_progress():
        snapshot = service.project_workbench_snapshot()
        local, = snapshot['batch_options']
        return [local, snapshot['original_batch_progress']['anon-batch']]

    def details(expected, closed):
        for batch in batch_progress():
            assert (batch['total_count'], batch['delivered_count']) == (3, closed)
            assert batch_progress_details(batch) == expected

    details('待完成3，共3；待交付0，已交付0', 0)
    service.db.set_urgent(no_file, True)
    service.db.update_project_details(no_file, '', '2000-01-01')
    service.confirm_empty_delivery(no_file, confirmed=True)
    assert service.db.delivery_history()['event_count'] == 0
    details('待完成2，共3；待交付0，文件已交付0，无文件确认1', 1)

    workspace = Path(service.workspaces.get_workspace(actual)['path'])
    (workspace / '匿名已交付材料.txt').write_bytes(b'evidence for one real local delivery')
    service.set_status(actual, '待交付')
    service.confirm_delivery(actual, confirmed=True)
    details('待完成1，共3；待交付0，文件已交付1，无文件确认1', 2)
    assert service.db.delivery_history()['event_count'] == 1
    rows = {p['id']: p for p in service.list_projects()}
    assert rows[no_file]['local_empty_delivery'] and not rows[actual]['local_empty_delivery']

    app = QApplication.instance() or QApplication([])
    controller = FloatingController(service, tray_enabled=False, project_board_default=True)
    try:
        assert controller.start()
        controller.monitor_timer.stop()
        controller.show_panel()
        app.processEvents()
        panel = controller.panel
        completed = panel.project_board.lanes['已完成']
        assert set(completed.project_ids()) == {no_file, actual}
        assert '无文件确认' in completed.rows[no_file].accessibleName()
        assert '无文件确认' not in completed.rows[actual].accessibleName()
        assert any('文件已交付1，无文件确认1' in label.toolTip() for label in
                   panel.findChildren(QLabel, 'projectBoardBatchTitle') if label.isVisible())
    finally:
        controller.shutdown()
        controller.dispose_ui()

    from workbox.desktop.compact_ui import CompactPanel
    panel = CompactPanel(service, project_board_default=False)
    try:
        panel.show()
        app.processEvents()
        panel.status_buttons['已交付'].click()
        assert panel.project_list.count() == 2
        assert panel.status_buttons['已交付'].text() == '已交付\n2'
        row, = [i for i in range(panel.project_list.count()) if titles[0] in panel.project_list.item(i).text()]
        panel.project_list.setCurrentRow(row)
        caption = panel.project_list.item(row).text()
        assert '无文件确认' in caption and '逾期' not in caption and not caption.startswith('加急')
        assert panel.project_status_badge.text() == '无文件确认'
        assert panel.project_status_badge.property('state') == '已交付'
    finally:
        panel.document_pane.shutdown()
        panel.close()
        panel.deleteLater()
        app.processEvents()
