from PySide6.QtWidgets import QApplication, QFrame, QLabel

from workbox.desktop.compact_ui import CompactPanel
from workbox.desktop.desktop_service import DesktopService
from workbox.team_delivery.contracts import Account, Snapshot, Stage, Task


def test_pending_delivery_groups_original_batch_and_keeps_full_batch_progress_under_search(tmp_path):
    app = QApplication.instance() or QApplication([])
    service = DesktopService(tmp_path / 'workbox.db')
    account = Account('fixture', '匿名材料员', 'material', 'fixture-session', 'fixture-material')
    first = Task('51', '匿名一期设计项目', account.id, Stage.READY, '51-1',
                 original_batch_id='batch-51', original_batch_name='PC-51')
    second = Task('52', '匿名二期设计项目', account.id, Stage.READY, '52-1',
                  original_batch_id='batch-51')
    last = Task('53', '匿名控制项目', account.id, Stage.READY, '53-1',
                original_batch_id='batch-51')
    assert service.sync_personal_site_snapshot(Snapshot(account, (first, second, last))) == 3
    projects = {row['original_task_id']: row['id'] for row in service.list_projects()}
    for task_id in ('51', '52'):
        service.set_status(projects[task_id], '待交付')

    panel = CompactPanel(service, project_board_default=True)
    try:
        panel.show()
        app.processEvents()
        lane = panel.project_board.lanes['待交付']
        groups = lane.findChildren(QFrame, 'projectBoardBatch')
        assert len(groups) == 1
        assert groups[0].accessibleName() == 'PC-51'
        assert all(groups[0].isAncestorOf(lane.rows[projects[task_id]]) for task_id in ('51', '52'))
        heading = groups[0].findChild(QLabel, 'projectBoardBatchTitle')
        assert '共3 项' in heading.text() and '待完成1' in heading.text()
        assert '本机已同步' in heading.toolTip()
        dev_heading = panel.project_board.lanes['待开发'].findChild(QLabel, 'projectBoardBatchTitle')
        assert '共3 项' in dev_heading.text()

        panel.search.setText('一期')
        group = lane.findChild(QFrame, 'projectBoardBatch')
        assert set(lane.rows) == {projects['51']}
        heading = group.findChild(QLabel, 'projectBoardBatchTitle')
        assert '共3 项' in heading.text() and '待完成1' in heading.text()

        service.set_status(projects['53'], '待交付')
        panel.refresh()
        heading = lane.findChild(QLabel, 'projectBoardBatchTitle')
        assert set(lane.rows) == {projects['51']}
        assert '共3 项' in heading.text() and '待完成0' in heading.text()
    finally:
        panel.document_pane.shutdown()
        panel.close()
        panel.deleteLater()
        app.processEvents()


def test_pending_delivery_uses_verified_local_batch_when_there_is_no_original_batch(tmp_path):
    app = QApplication.instance() or QApplication([])
    service = DesktopService(tmp_path / 'workbox.db')
    projects = service.receive_text('1. 匿名材料审阅管理系统\n2. 匿名设备档案管理系统\n3. 匿名设施检修管理系统')['project_ids']
    for project_id in projects[:2]:
        service.set_status(project_id, '待交付')
    expected = service.project_workbench_snapshot()['batch_options'][0]

    panel = CompactPanel(service, project_board_default=True)
    try:
        panel.show()
        app.processEvents()
        lane = panel.project_board.lanes['待交付']
        groups = lane.findChildren(QFrame, 'projectBoardBatch')
        assert len(groups) == 1 and groups[0].accessibleName() == expected['label']
        assert set(lane.rows) == set(projects[:2])
        heading = groups[0].findChild(QLabel, 'projectBoardBatchTitle')
        assert '共3 项' in heading.text() and '待完成1' in heading.text()
        dev_heading = panel.project_board.lanes['待开发'].findChild(QLabel, 'projectBoardBatchTitle')
        assert '共3 项' in dev_heading.text()
        assert all(lane.actions[project_id].isVisible() for project_id in projects[:2])
    finally:
        panel.document_pane.shutdown()
        panel.close()
        panel.deleteLater()
        app.processEvents()
