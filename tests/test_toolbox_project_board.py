import time
from pathlib import Path
from types import SimpleNamespace
from zipfile import ZipFile

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QSignalSpy, QTest
from PySide6.QtWidgets import QApplication, QDialog, QFrame, QLabel, QPushButton

import pytest

from workbox.desktop.compact_ui import CompactPanel, ProjectDeliveryDialog
from workbox.desktop.desktop_service import DesktopService
from workbox.desktop.toolbox_board import ProjectBoard
from workbox.team_delivery.contracts import Account, Snapshot, Stage, Task


@pytest.fixture
def board_panel(tmp_path):
    app = QApplication.instance() or QApplication([])
    app.setQuitOnLastWindowClosed(False)
    service = DesktopService(tmp_path / 'data' / 'workbox.db')
    service.receive_text('1. 匿名批次待开发项目\n2. 匿名开发中项目\n3. 匿名待交付项目\n4. 匿名已交付项目')
    ids = {row['name']: row['id'] for row in service.list_projects()}
    service.db.set_status(ids['匿名开发中项目'], '开发中')
    service.db.set_status(ids['匿名待交付项目'], '待交付')
    for pid in (ids['匿名待交付项目'], ids['匿名已交付项目']):
        root = Path(service.workspaces.get_workspace(pid)['path'])
        (root / '匿名材料.txt').write_text('匿名交付材料', encoding='utf-8')
    service.confirm_delivery(ids['匿名已交付项目'], confirmed=True)
    panel = CompactPanel(service, project_board_default=True)
    panel.resize(660, 480)
    panel.show()
    app.processEvents()
    yield panel, ids
    panel.document_pane.shutdown()
    panel.close()
    panel.deleteLater()
    app.processEvents()


def test_website_completed_has_own_badge_and_no_delivery_button(board_panel):
    panel, _ = board_panel
    board = panel.project_board
    project = dict(id=9999, name='网页完成的匿名项目', status='待交付', website_completed=True,
                   batch_name='匿名批次')
    board.update_projects([project])
    assert 9999 not in board.lanes['待交付'].rows
    lane = board.lanes['已完成']
    assert 9999 not in lane.actions
    assert '网页已完成' in lane.rows[9999].accessibleName()
    assert not lane.rows[9999]._drag_enabled


@pytest.mark.parametrize('width', [660, 904])
@pytest.mark.parametrize('existing_notice', ['', '这是家已确认提交。匿名项目'])
def test_delivery_queue_indicator_does_not_move_board(board_panel, monkeypatch, width, existing_notice):
    panel, ids = board_panel
    panel.resize(width, 637)
    panel.show_notice(existing_notice)
    app = QApplication.instance()
    app.processEvents()
    board = panel.project_board
    pid = ids['匿名待交付项目']
    card = board.lanes['待交付'].rows[pid]
    QTest.mouseClick(card, Qt.LeftButton)
    app.processEvents()
    app.processEvents()
    def positions():
        return (board.mapTo(panel, QPoint()).y(), board.height(),
                card.mapTo(panel, QPoint()).y(), panel.select_all_button.mapTo(panel, QPoint()).y())
    expected = positions()
    details = []
    monkeypatch.setattr('workbox.desktop.compact_ui.QMessageBox.exec',
                        lambda self: details.append(self.detailedText()))
    for pending, failures in ((frozenset({pid}), ()),
                              (frozenset({pid}), ('匿名项目：工作文件暂不可读',)),
                              (frozenset(), ('匿名项目：工作文件暂不可读',)),
                              (frozenset(), ())):
        panel.set_delivery_queue_state(True, pending, failures)
        app.processEvents()
        assert positions() == expected
        assert card.isChecked()
        status = panel.delivery_queue_status
        assert status.isVisible() == bool(pending or failures)
        assert status.isEnabled() == bool(failures)
        if failures:
            assert '工作文件暂不可读' in status.toolTip()
            QTest.mouseClick(status, Qt.LeftButton)
            assert details[-1] == failures[0]
        if pending or failures:
            assert status.parentWidget() is panel.footer_surface


def test_single_click_selects_and_double_click_opens_inline_details(board_panel):
    panel, ids = board_panel
    board = panel.project_board
    lanes = list(board.lanes.values())
    assert panel.width() == 660
    assert [lane.accessibleName() for lane in lanes] == ['待开发', '待交付', '已完成']
    assert all(lane.isVisible() and lane.width() >= 185 for lane in lanes)
    assert all(left.geometry().right() < right.geometry().left() for left, right in zip(lanes, lanes[1:]))
    assert set(lanes[0].rows) == {ids['匿名批次待开发项目'], ids['匿名开发中项目']}
    assert set(lanes[1].rows) == {ids['匿名待交付项目']}
    assert set(lanes[2].rows) == {ids['匿名已交付项目']}
    assert not any(button.isVisible() and button.text() in ('看板', '全部项目')
                   for button in panel.findChildren(QPushButton))
    card = lanes[1].rows[ids['匿名待交付项目']]
    opened = QSignalSpy(board.project_requested)
    QTest.mouseClick(card, Qt.LeftButton)
    assert card.isChecked()
    assert opened.count() == 0
    assert not panel.document_side.isVisible()
    assert all(lane.isVisible() for lane in lanes)

    QTest.mouseDClick(card, Qt.LeftButton)
    assert opened.count() == 1
    assert panel.document_pane.project_id == ids['匿名待交付项目']
    assert panel.document_side.isVisible()
    assert not panel.project_side.isVisible()
    assert board.isVisible() and lanes[1].isVisible()
    assert not lanes[0].isVisible() and not lanes[2].isVisible()
    assert panel.document_side.width() > lanes[1].width()
    assert panel.search.isVisible() and panel.project_export_button.isVisible()
    assert not panel.project_back_button.isVisible()
    QTest.mouseClick(panel.document_side, Qt.LeftButton, pos=QPoint(2, 2))
    assert board.isVisible() and all(lane.isVisible() for lane in lanes)
    assert lanes[1].rows[ids['匿名待交付项目']].isChecked()
    assert lanes[1].rows[ids['匿名待交付项目']].hasFocus()


@pytest.mark.parametrize('width', [660, 904])
@pytest.mark.parametrize('existing_notice', ['', '这是家已确认提交。匿名项目'])
def test_delivery_queue_indicator_does_not_move_board(board_panel, monkeypatch, width, existing_notice):
    panel, ids = board_panel
    panel.resize(width, 637)
    panel.show_notice(existing_notice)
    app = QApplication.instance()
    app.processEvents()
    board = panel.project_board
    pid = ids['匿名待交付项目']
    card = board.lanes['待交付'].rows[pid]
    QTest.mouseClick(card, Qt.LeftButton)
    app.processEvents()
    app.processEvents()
    def positions():
        return (board.mapTo(panel, QPoint()).y(), board.height(),
                card.mapTo(panel, QPoint()).y(), panel.select_all_button.mapTo(panel, QPoint()).y())
    expected = positions()
    details = []
    monkeypatch.setattr('workbox.desktop.compact_ui.QMessageBox.exec',
                        lambda self: details.append(self.detailedText()))
    for pending, failures in ((frozenset({pid}), ()),
                              (frozenset({pid}), ('匿名项目：工作文件暂不可读',)),
                              (frozenset(), ('匿名项目：工作文件暂不可读',)),
                              (frozenset(), ())):
        panel.set_delivery_queue_state(True, pending, failures)
        app.processEvents()
        assert positions() == expected
        assert card.isChecked()
        status = panel.delivery_queue_status
        assert status.isVisible() == bool(pending or failures)
        assert status.isEnabled() == bool(failures)
        if failures:
            assert '工作文件暂不可读' in status.toolTip()
            QTest.mouseClick(status, Qt.LeftButton)
            assert details[-1] == failures[0]
        if pending or failures:
            assert status.parentWidget() is panel.footer_surface


def test_copy_only_requests_start_for_pending_selected_cards(board_panel):
    panel, ids = board_panel
    panel.project_board.select_all()
    requested = QSignalSpy(panel.copied_pending_projects)
    panel.copy_board_project_names()
    assert requested.count() == 1
    assert requested.at(0)[0] == (ids['匿名批次待开发项目'],)
    assert set(QApplication.clipboard().text().splitlines()) == set(ids)


def test_copy_start_is_idempotent_and_checks_live_local_status(board_panel):
    panel, ids = board_panel
    db = panel.service.db
    target = ids['匿名批次待开发项目']
    assert db.start_copied_projects(tuple(ids.values())) == (target,)
    assert db.start_copied_projects(tuple(ids.values())) == ()
    rows = {row['id']: row['status'] for row in panel.service.list_projects()}
    assert rows[target] == '开发中'
    assert rows[ids['匿名待交付项目']] == '待交付'
    assert rows[ids['匿名已交付项目']] == '已交付'


def test_compacted_board_chrome_keeps_status_and_controls_visible(board_panel):
    panel, _ = board_panel
    panel.resize(910, 650)
    panel.show_notice('状态已更新')
    QApplication.processEvents()
    assert panel.project_page_layout.contentsMargins().top() <= 6
    assert panel.project_page_layout.spacing() <= 5
    assert panel.notice.isVisible()
    assert panel.search.isVisible() and panel.search.height() >= 32
    assert panel.select_all_button.isVisible() and panel.project_export_button.isVisible()
    assert all(lane.isVisible() for lane in panel.project_board.lanes.values())


def test_return_opens_the_focused_card_and_space_selects_it(board_panel):
    panel, ids = board_panel
    project_id = ids['匿名待交付项目']
    card = panel.project_board.lanes['待交付'].rows[project_id]
    card.setFocus()
    QTest.keyClick(card, Qt.Key_Space)
    assert card.isChecked() and not panel.document_side.isVisible()
    QTest.keyClick(card, Qt.Key_Return)
    assert panel.document_side.isVisible()
    assert panel.document_pane.project_id == project_id


def test_board_keeps_selected_lane_and_replaces_open_details_on_one_click(board_panel):
    panel, ids = board_panel
    lanes = panel.project_board.lanes
    pending, finished = lanes['待开发'], lanes['已完成']
    first = ids['匿名批次待开发项目']
    second = ids['匿名开发中项目']
    QTest.mouseDClick(pending.rows[first], Qt.LeftButton)
    assert pending.isVisible()
    assert pending.geometry().right() < panel.document_side.geometry().left()
    assert panel.document_pane.project_id == first
    QTest.mouseClick(pending.rows[second], Qt.LeftButton, Qt.ControlModifier)
    assert panel.document_pane.project_id == first
    assert set(panel.selected_project_ids()) == {first, second}
    QTest.mouseClick(pending.rows[second], Qt.LeftButton)
    assert panel.document_pane.project_id == second
    assert panel.current_project['id'] == second
    assert pending.rows[second].isChecked() and not pending.rows[first].isChecked()
    assert pending.isVisible() and panel.document_side.isVisible()
    QTest.mouseClick(panel.document_side, Qt.LeftButton, pos=QPoint(2, 2))

    QTest.mouseDClick(finished.rows[ids['匿名已交付项目']], Qt.LeftButton)
    assert finished.isVisible() and not pending.isVisible()
    assert panel.document_side.geometry().right() < finished.geometry().left()
    QTest.mouseClick(panel.document_side, Qt.LeftButton, pos=QPoint(2, 2))
    assert all(lane.isVisible() for lane in lanes.values())


def test_development_card_shows_urgency_and_development_status_together(board_panel):
    panel, ids = board_panel
    project_id = ids['匿名开发中项目']
    panel.service.set_urgent(project_id, True)
    panel.refresh()
    lane = panel.project_board.lanes['待开发']
    card = lane.rows[project_id]
    assert card.findChild(QLabel, 'projectBoardUrgency').text() == '加急'
    assert card.findChild(QLabel, 'projectBoardProgress').text() == '开发中'
    QTest.mouseDClick(card, Qt.LeftButton)
    assert card.isVisible()
    assert card.findChild(QLabel, 'projectBoardUrgency').isVisible()


def test_inline_detail_limits_bulk_selection_to_its_column(board_panel):
    panel, ids = board_panel
    lane = panel.project_board.lanes['待开发']
    project_id = ids['匿名批次待开发项目']
    QTest.mouseDClick(lane.rows[project_id], Qt.LeftButton)
    panel.select_all_button.click()
    assert set(panel.selected_project_ids()) == set(lane.rows)
    assert not panel.bulk_select_all_button.isEnabled()
    assert panel.selection_count.toolTip() == '已选 2 项 / 当前 2 项'

    QTest.mouseClick(lane.rows[project_id], Qt.LeftButton, Qt.ControlModifier)
    QTest.mouseClick(panel.document_side, Qt.LeftButton, pos=QPoint(2, 2))
    assert panel.selected_project_ids() == (ids['匿名开发中项目'],)


def test_inline_detail_keeps_card_focus_when_project_moves_to_another_column(board_panel):
    panel, ids = board_panel
    project_id = ids['匿名开发中项目']
    lanes = panel.project_board.lanes
    card = lanes['待开发'].rows[project_id]
    QTest.mouseDClick(card, Qt.LeftButton)
    card.setFocus()
    assert panel.focusWidget() is card
    panel.service.set_status(project_id, '待交付')
    panel.refresh()
    moved = lanes['待交付'].rows[project_id]
    assert moved.isVisible() and panel.focusWidget() is moved
    assert panel.document_pane.project_id == project_id


def test_inline_detail_refresh_keeps_focus_in_the_search_field(board_panel):
    panel, ids = board_panel
    project_id = ids['匿名开发中项目']
    card = panel.project_board.lanes['待开发'].rows[project_id]
    QTest.mouseDClick(card, Qt.LeftButton)
    card.setFocus()
    panel.search.setFocus()
    panel.service.set_status(project_id, '待交付')
    panel.refresh()
    assert panel.focusWidget() is panel.search


def test_all_projects_is_a_board_filter_and_project_navigation_returns_to_it(board_panel):
    panel, ids = board_panel
    project_id = ids['匿名待交付项目']
    panel.service.db.bulk_update_projects([project_id], archived=True)
    panel.refresh()
    lane = panel.project_board.lanes['待交付']
    assert project_id not in lane.rows
    panel.archive_filter.setCurrentIndex(panel.archive_filter.findText('全部项目'))
    assert panel.project_board.isVisible() and project_id in lane.rows
    QTest.mouseDClick(lane.rows[project_id], Qt.LeftButton)
    panel.nav_projects.click()
    assert panel.project_board.isVisible() and project_id in lane.rows
    assert panel.archive_filter.currentText() == '全部项目'


def test_intake_location_highlights_the_project_on_the_board(board_panel):
    panel, ids = board_panel
    panel.search.setText('无法匹配的搜索词')
    assert not any(lane.rows for lane in panel.project_board.lanes.values())

    project_id = ids['匿名待交付项目']
    assert panel.focus_projects([project_id])
    card = panel.project_board.lanes['待交付'].rows[project_id]
    assert card.isVisible() and card.isChecked() and card.hasFocus()
    assert not panel.search.text()
    assert not panel.project_side.isVisible()


def test_can_reopen_detail_for_a_replacement_project_after_refresh(board_panel):
    panel, ids = board_panel
    panel.resize(1320, 780)
    source = ids['匿名批次待开发项目']
    target = ids['匿名开发中项目']
    lane = panel.project_board.lanes['待开发']
    QTest.mouseDClick(lane.rows[source], Qt.LeftButton)
    assert panel.document_pane.project_id == source
    assert panel.document_side.isVisible() and not panel.project_side.isVisible()

    panel.service.db.bulk_update_projects([source], archived=True)
    panel.refresh()
    assert panel.project_board.isVisible()
    assert panel.focus_visible_project(target, open_detail=True)
    assert panel.document_pane.project_id == target
    assert panel.document_side.isVisible() and not panel.project_side.isVisible()


def test_board_bulk_selection_can_export_selected_projects(board_panel):
    panel, ids = board_panel
    lane = panel.project_board.lanes['待开发']
    projects = (ids['匿名批次待开发项目'], ids['匿名开发中项目'])
    for project_id in projects:
        QTest.mouseClick(lane.rows[project_id], Qt.LeftButton, Qt.ControlModifier)

    assert panel.project_board.isVisible()
    assert panel.bulk_tools_button.isVisible()
    assert set(panel.project_export_ids(checked=True)) == set(projects)
    menu = panel.project_context_menu(projects[0])
    assert any(action.text() == '批量设为开发中' for action in menu.actions())
    menu.deleteLater()


def test_board_copies_only_selected_project_names(board_panel, monkeypatch):
    panel, ids = board_panel
    lane = panel.project_board.lanes['待开发']
    titles = ('匿名批次待开发项目', '匿名开发中项目')
    for name in titles:
        QTest.mouseClick(lane.rows[ids[name]], Qt.LeftButton, Qt.ControlModifier)
    copied = []
    monkeypatch.setattr(QApplication, 'clipboard', lambda: SimpleNamespace(setText=copied.append))
    QTest.keyClick(lane.rows[ids[titles[-1]]], Qt.Key_C, Qt.ControlModifier)
    assert len(copied) == 1 and set(copied[0].splitlines()) == set(titles)


def test_numberless_copy_keeps_card_identity_and_real_leading_digits(board_panel, monkeypatch):
    panel, _ = board_panel
    account = Account('fixture', '匿名材料员', 'material', 'fixture-session', 'fixture-material')
    sample = ['1匿名车间系统', '2匿名库存系统', '3匿名巡检系统', '3D空间设计软件', '20万吨储运统计系统']
    tasks = tuple(Task(str(80 + i), name, account.id, Stage.READY, '1',
                       original_batch_id='numbered-fixture' if i < 3 else 'separate-source')
                  for i, name in enumerate(sample))
    assert panel.service.sync_personal_site_snapshot(Snapshot(account, tasks)) == len(sample)
    ids = {row['name']: row['id'] for row in panel.service.list_projects()}
    panel.refresh()
    copied = []
    monkeypatch.setattr(QApplication, 'clipboard', lambda: SimpleNamespace(setText=copied.append))
    requested = QSignalSpy(panel.copied_pending_projects)
    lane = panel.project_board.lanes['待开发']
    def displayed(name):
        return lane.rows[ids[name]].findChild(QLabel, "projectBoardName").text()

    assert displayed(sample[1]) == sample[1][1:]
    assert displayed(sample[3]) == sample[3]
    assert displayed(sample[4]) == sample[4]
    assert panel.service.get_project(ids[sample[1]])["original_task_id"] == "81"
    for name in (sample[1], sample[3], sample[4]):
        QTest.mouseClick(lane.rows[ids[name]], Qt.LeftButton, Qt.ControlModifier)
    panel.copy_board_project_names()
    assert set(copied[-1].splitlines()) == {'匿名库存系统', sample[3], sample[4]}
    assert set(requested.at(0)[0]) == {ids[sample[1]], ids[sample[3]], ids[sample[4]]}
    assert panel.service.get_project(ids[sample[1]])['name'] == sample[1]


def test_board_groups_verified_original_batches_and_displays_urgency_only(board_panel):
    panel, ids = board_panel
    account = Account('fixture', '匿名材料员', 'material', 'fixture-session', 'fixture-material')
    first = Task('55', '匿名原站项目', account.id, Stage.RETURNED, '55-1',
                 original_batch_id='batch-55', original_batch_name='匿名原站批次', original_urgency='非常紧急')
    second = Task('56', '匿名同批项目', account.id, Stage.READY, '56-1',
                  original_batch_id='batch-55', original_urgency='比较紧急')
    other = Task('57', '匿名未分批原站项目', account.id, Stage.READY, '57-1', original_batch_name='无编号标签')
    assert panel.service.sync_personal_site_snapshot(Snapshot(account, (first, second, other))) == 3
    project_ids = {row['original_task_id']: row['id'] for row in panel.service.list_projects()}
    panel.refresh()
    lane = panel.project_board.lanes['待开发']
    batches = {batch.accessibleName(): batch for batch in lane.findChildren(QFrame, 'projectBoardBatch')}
    assert {'匿名原站批次', '未分批'}.issubset(batches)
    assert all(batches['匿名原站批次'].isAncestorOf(lane.rows[project_ids[site]]) for site in ('55', '56'))
    assert batches['未分批'].isAncestorOf(lane.rows[project_ids['57']])
    other_id = ids['匿名开发中项目']
    marker = panel.service.project_workbench_snapshot()['projects']
    local = next(row['batch_markers'][0] for row in marker if row['id'] == other_id)
    assert batches[local['label']].isAncestorOf(lane.rows[other_id])
    urgency = lane.rows[project_ids['55']].findChild(QLabel, 'projectBoardUrgency')
    assert urgency.text() == '非常紧急'
    high = lane.rows[project_ids['56']].findChild(QLabel, 'projectBoardUrgency')
    assert high.text() == '比较紧急'
    urgency.ensurePolished()
    high.ensurePolished()
    assert urgency.palette().color(urgency.foregroundRole()) != high.palette().color(high.foregroundRole())
    assert not lane.rows[other_id].findChild(QLabel, 'projectBoardUrgency')
    assert not any(label.text() == '预审退回' for label in lane.findChildren(QLabel))


def test_board_urgent_filter_matches_badges_counts_and_export(board_panel):
    panel, ids = board_panel
    service = panel.service
    account = Account('fixture', '匿名材料员', 'material', 'fixture-session', 'fixture-material')
    source_urgent = Task('55', '匿名原站紧急项目', account.id, Stage.READY, '55-1', original_urgency='非常紧急')
    source_normal = Task('56', '匿名原站普通项目', account.id, Stage.READY, '56-1', original_urgency='正常')
    assert service.sync_personal_site_snapshot(Snapshot(account, (source_urgent, source_normal))) == 2
    source_ids = {row['original_task_id']: row['id'] for row in service.list_projects()}
    remote_urgent = source_ids['55']
    remote_normal = source_ids['56']
    local_urgent = ids['匿名待交付项目']
    service.set_urgent(remote_normal, True)
    service.set_urgent(local_urgent, True)
    panel.urgent_filter.setChecked(True)

    lanes = panel.project_board.lanes
    assert set(lanes['待开发'].rows) == {remote_urgent}
    assert set(lanes['待交付'].rows) == {local_urgent}
    assert not lanes['已完成'].rows
    assert [lane.count.text() for lane in lanes.values()] == ['1', '1', '0']
    assert panel.project_status_counts['待开发'] == panel.project_status_counts['待交付'] == 1
    assert panel.project_export_button.isVisible()
    assert panel.project_export_filtered_action.text() == '导出当前筛选结果（2项）'
    export = QSignalSpy(panel.project_table_export_requested)
    panel.project_export_filtered_action.trigger()
    assert export.count() == 1
    project_ids, scope = export.at(0)
    assert set(project_ids) == {remote_urgent, local_urgent}
    assert '状态：全部' in scope and '只看加急' in scope
    assert not service.get_project(remote_urgent)['urgent']
    assert service.get_project(remote_normal)['urgent']

    QTest.mouseDClick(lanes['待开发'].rows[remote_urgent], Qt.LeftButton)
    assert panel.document_pane.project_id == remote_urgent
    QTest.mouseClick(panel.document_side, Qt.LeftButton, pos=QPoint(2, 2))
    assert set(panel.project_export_ids()) == {remote_urgent, local_urgent}


def test_board_delivery_click_emits_once_without_a_dialog(board_panel, monkeypatch):
    panel, ids = board_panel
    pending = ids['匿名待交付项目']
    dispatch = QSignalSpy(panel.board_delivery_requested)
    monkeypatch.setattr(ProjectDeliveryDialog, 'exec', lambda *_: pytest.fail('Unexpected delivery dialog'))
    action = panel.project_board.lanes['待交付'].actions[pending]
    action.click()
    assert dispatch.count() == 1 and dispatch.at(0) == [pending]
    panel.service.confirm_delivery(pending, confirmed=True)
    panel.refresh()
    assert pending not in panel.project_board.lanes['待交付'].rows
    assert pending in panel.project_board.lanes['已完成'].rows


def test_board_delivery_source_uses_single_archive_and_rejects_alternatives(board_panel, tmp_path):
    from workbox.desktop.project_delivery_choice import resolve_board_delivery

    panel, ids = board_panel
    pending = ids['匿名待交付项目']
    path = tmp_path / '匿名待交付项目.zip'

    def import_version(text):
        with ZipFile(path, 'w') as archive:
            archive.writestr('匿名材料.txt', text)
        record = panel.service.import_zip(path)['zip']
        assert record['project_id'] == pending
        return record['id']

    first_zip = import_version('匿名归档材料一')
    with pytest.raises(ValueError, match='项目详情'):
        resolve_board_delivery(panel.service, pending)
    workspace = Path(panel.service.workspaces.get_workspace(pending)['path'])
    (workspace / '匿名材料.txt').unlink()
    assert resolve_board_delivery(panel.service, pending) == first_zip
    assert import_version('匿名归档材料二') != first_zip
    with pytest.raises(ValueError, match='项目详情'):
        resolve_board_delivery(panel.service, pending)


def test_advanced_delivery_linkage_opens_as_a_workbench_page(board_panel):
    panel, _ = board_panel
    panel.advanced_actions['delivery_linkage'].trigger()
    assert panel.tabs.currentWidget() is panel.delivery_linkage_page
    assert panel.delivery_linkage_page.isVisible() and not panel.project_board.isVisible()
    assert not any(widget.isVisible() and isinstance(widget, QDialog) for widget in QApplication.topLevelWidgets())
    panel.nav_projects.click()
    assert panel.project_board.isVisible() and not panel.delivery_linkage_page.isVisible()


def test_dragging_title_requests_project_files_without_opening_details(board_panel):
    panel, ids = board_panel
    pending = ids['匿名待交付项目']
    spy = QSignalSpy(panel.board_file_drag_requested)
    title = panel.project_board.lanes['待交付'].rows[pending]
    position = title.rect().center()
    target = position + QPoint(QApplication.startDragDistance() + 1, 0)
    QTest.mousePress(title, Qt.LeftButton, pos=position)
    move = QMouseEvent(QEvent.MouseMove, QPointF(target), QPointF(title.mapToGlobal(target)),
                       Qt.NoButton, Qt.LeftButton, Qt.NoModifier)
    QApplication.sendEvent(title, move)
    QTest.mouseRelease(title, Qt.LeftButton, pos=target)
    assert spy.count() == 1 and spy.at(0) == [pending, title]
    assert panel.project_board.isVisible()


def test_board_keeps_selection_and_reading_position_when_lane_changes_above_it():
    app = QApplication.instance() or QApplication([])
    board = ProjectBoard()
    board.resize(900, 340)
    board.show()
    projects = [{'id': pid, 'status': '待开发', 'name': f'匿名产品部署任务管理和资料审核统计平台 {pid}'}
                for pid in range(1, 28)]
    board.update_projects(projects)
    app.processEvents()
    lane = board.lanes['待开发']
    bar = lane.scroll.verticalScrollBar()
    board.select(11)
    bar.setValue(lane.rows[11].mapTo(lane.scroll.widget(), QPoint()).y() + 4)
    assert lane.rows[11].mapTo(lane.scroll.viewport(), QPoint()).y() == -4
    board.update_projects(projects[1:])
    app.processEvents()
    assert lane.rows[11].mapTo(lane.scroll.viewport(), QPoint()).y() == -4
    assert lane.rows[11].isChecked()
    board.resize(660, 340)
    app.processEvents()
    assert lane.rows[11].mapTo(lane.scroll.viewport(), QPoint()).y() == -4
    board.close()


def test_real_delivery_worker_preserves_scrolled_board_in_compact_mode(tmp_path, monkeypatch):
    from workbox.desktop.desktop_controller import FloatingController
    from workbox.desktop.theme import current_font_scale, set_font_scale

    app = QApplication.instance() or QApplication([])
    app.setQuitOnLastWindowClosed(False)
    service = DesktopService(tmp_path / 'scrolled-board' / 'workbox.db')
    names = [f'匿名设备工单核对项目{i:02}' for i in range(1, 25)]
    long_batch = '匿名设备项目施工过程现场资料联动规划及阶段交付复核批次'
    account = Account('fixture', '匿名材料员', 'material', 'fixture-session', 'fixture-material')
    tasks = [Task(str(i), name, account.id, Stage.READY, str(i),
                  original_batch_id='test-tall', original_batch_name=long_batch)
             for i, name in enumerate(names, 1)]
    tasks.append(Task('25', '匿名第二批交付管理系统', account.id, Stage.READY, '25',
                      original_batch_id='test-singleton', original_batch_name='匿名交付批次'))
    assert service.sync_personal_site_snapshot(Snapshot(account, tuple(tasks))) == len(tasks)
    projects = service.list_projects()
    second_id, = [row['id'] for row in projects if row['original_batch_id'] == 'test-singleton']
    ids = [row['id'] for row in projects if row['original_batch_id'] == 'test-tall']
    for pid in (*ids, second_id):
        service.db.set_status(pid, '待交付')
    for pid in (ids[9], ids[8], second_id):
        root = Path(service.workspaces.get_workspace(pid)['path'])
        (root / '匿名材料.txt').write_text('隔离交付验收材料', encoding='utf-8')

    previous_scale = current_font_scale()
    controller = FloatingController(service, tray_enabled=False, project_board_default=True)
    # Use the actual local queue, archive, status transaction and completion refresh.
    # This test never starts the connected site or changes a real project.
    monkeypatch.setattr(controller, '_wake_confirmed_site_delivery', lambda: None)
    try:
        set_font_scale(85, persist=False)
        assert controller.start()
        controller.monitor_timer.stop()
        panel = controller.panel
        panel.resize(690, 465)
        panel.show()
        QTest.qWait(200)
        app.processEvents()
        lanes = panel.project_board.lanes
        lane = lanes['待交付']
        assert lane.scroll.verticalScrollBar().maximum() > 200
        assert list(lane.rows) == [second_id, *ids]
        heading = next(label for label in lane.findChildren(QLabel, 'projectBoardBatchTitle')
                       if long_batch in label.text())
        assert '共24 项' in heading.text()
        bar = lane.scroll.verticalScrollBar()

        def viewport_y(pid):
            return lane.rows[pid].mapTo(lane.scroll.viewport(), QPoint()).y()

        def scroll_to(pid, clip):
            row = lane.rows[pid]
            bar.setValue(row.mapTo(lane.scroll.widget(), QPoint()).y() + clip)
            assert viewport_y(pid) == -clip

        def click_and_finish(pid):
            QTest.mouseClick(lane.actions[pid], Qt.LeftButton)
            deadline = time.monotonic() + 30
            while (controller.worker is not None or controller.queue) and time.monotonic() < deadline:
                app.processEvents()
                # Give the Python archive worker time to run as well as Qt event delivery.
                time.sleep(0.01)
            app.processEvents()
            assert controller.worker is None and not controller.queue
            assert not controller.errors and not controller._delivery_failures
            assert pid not in lane.rows and pid in lanes['已完成'].rows
            assert service.db.get_project(pid)['status'] == '已交付'

        cards = lane.rows.copy()
        above, middle, following = (ids[i] for i in (8, 9, 10))
        scroll_to(above, 3)
        middle_y = viewport_y(middle)
        def row_geometry():
            return {i: (viewport_y(i),lane.rows[i].height(),
                        lane._group_rows[i].mapTo(lane.scroll.viewport(),QPoint()).y(),
                        lane._group_rows[i].height(),lane.actions[i].height())
                    for i in (above,middle,following) if i in lane.rows}
        before_geometry=row_geometry()
        assert 0 < middle_y < lane.scroll.viewport().height()
        click_and_finish(middle)
        assert lane.rows[above] is cards[above] and viewport_y(above) == -3
        assert lane.rows[following] is cards[following] and viewport_y(following) == middle_y, (
            before_geometry,row_geometry())
        click_and_finish(above)
        assert lane._scroll_anchor() == (following, -3)
        assert '共24 项' in heading.text()

        scroll_to(second_id, 0)
        click_and_finish(second_id)
        assert next(iter(lane.rows)) == ids[0]
        assert lane._scroll_anchor()[0] == ids[0]
        assert lane.rows[ids[0]] is cards[ids[0]]
    finally:
        controller.shutdown()
        controller.dispose_ui()
        set_font_scale(previous_scale, persist=False)
        app.processEvents()
