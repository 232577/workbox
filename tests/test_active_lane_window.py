"""Anonymous Qt interaction tests for large, grouped active project lanes."""

from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QSignalSpy, QTest
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QVBoxLayout, QWidget
import pytest

from workbox.desktop.active_lane_geometry import ActiveLaneGeometry
from workbox.desktop.theme import current_font_scale, set_font_scale
from workbox.desktop.toolbox_board import ProjectBoard


def project(pid, *, batch=None, status='待开发', name=None):
    label = name or f'匿名材料项目 {pid}'
    return {'id': pid, 'name': label, 'status': status, 'urgent': False,
            'original_batch_id': str(batch) if batch is not None else None,
            'original_batch_name': f'匿名批次 {batch}' if batch is not None else '',
            'archived_at': None, 'deleted_at': None}


@pytest.fixture
def screen():
    app = QApplication.instance() or QApplication([])
    board = ProjectBoard()
    board.resize(1080, 560)
    board.show()
    app.processEvents()
    return app, board


def test_large_active_lanes_paint_bounded_rows_but_keep_every_project(screen):
    app, board = screen
    # Interleaved groups must preserve first-occurrence order and group contents.
    data = [project(i, batch=i % 7) for i in range(1, 701)]
    board.update_projects(data)
    app.processEvents()
    lane = board.lanes['待开发']
    expected = tuple(i for group in (1, 2, 3, 4, 5, 6, 0) for i in range(1, 701) if i % 7 == group)
    assert tuple(lane.project_ids()) == expected
    assert board.visible_project_count == 700 and lane.count.text() == '700'
    assert 3 < len(lane.rows) < 50 and len(lane._group_frames) < 7
    assert lane.rows[1].isVisible()
    assert lane.rows[1].parentWidget().findChild(QLabel, 'projectBoardBatchTitle').text() == '匿名批次 1'
    last = expected[-1]
    assert board.focus_project(last)
    assert lane.rows[last].hasFocus() and len(lane.rows) < 50
    QTest.keyClick(lane.rows[last], Qt.Key_A, Qt.ControlModifier)
    assert board.selected_ids == expected and lane.rows[last].isChecked()


def test_shift_across_groups_keeps_exact_same_name_identities(screen):
    app, board = screen
    data = [project(i, batch=i//100, name='匿名同名' if i in (5, 305) else None)
            for i in range(1, 701)]
    board.update_projects(data)
    app.processEvents()
    lane = board.lanes['待开发']
    first = lane.ensure_project_materialized(5)
    QTest.mouseClick(first, Qt.LeftButton)
    assert '工作箱 #5' in first.accessibleName()
    last = lane.ensure_project_materialized(305)
    QTest.mouseClick(last, Qt.LeftButton, Qt.ShiftModifier)
    assert '工作箱 #305' in last.accessibleName()
    assert board.selected_ids == tuple(range(5, 306))
    assert lane.rows[305].isChecked()
    assert 130 not in lane.rows


def test_virtual_delivery_buttons_keep_native_focus_actions_and_current_guard(screen):
    app, board = screen
    data = [project(i, batch=i//100, status='待交付') for i in range(1, 701)]
    board.update_projects(data)
    app.processEvents()
    lane = board.lanes['待交付']
    assert len(lane.rows) == len(lane.actions) < 50
    assert board.focus_project(500)
    title = lane.rows[500]
    action = lane.actions[500]
    QTest.keyClick(title, Qt.Key_Tab)
    assert action.hasFocus()
    QTest.keyClick(action, Qt.Key_Tab)
    assert lane.rows[501].hasFocus()
    QTest.keyClick(lane.rows[501], Qt.Key_Backtab, Qt.ShiftModifier)
    assert action.hasFocus()

    delivered = QSignalSpy(board.delivery_requested)
    board.set_busy(False, frozenset({500}))
    assert not action.isEnabled() and action.text() == '排队中'
    action.click()
    assert delivered.count() == 0
    board.set_busy(False)
    QTest.mouseClick(action, Qt.LeftButton)
    assert delivered.count() == 1 and delivered.at(0) == [500]
    data[499] = project(500, batch=5, status='已交付')
    board.update_projects(data)
    assert 500 not in lane.actions and 500 not in lane.project_ids()
    action.click()  # queued input against obsolete widget cannot deliver again
    assert delivered.count() == 1


def test_scrolled_title_preserves_keyboard_detail_context_and_drag_identity(screen):
    app, board = screen
    data = [project(i, batch=i//100, status='开发中') for i in range(1, 701)]
    board.update_projects(data)
    app.processEvents()
    lane = board.lanes['待开发']
    assert board.focus_project(435)
    title = lane.rows[435]
    details = QSignalSpy(board.project_requested)
    context = QSignalSpy(board.context_requested)
    drags = QSignalSpy(board.file_drag_requested)
    retained = []
    def scroll_during_drag(pid, source):
        lane.scroll.verticalScrollBar().setValue(0)
        retained.append(lane.rows.get(pid) is source)
    board.file_drag_requested.connect(scroll_during_drag)
    QTest.keyClick(title, Qt.Key_Return)
    QTest.keyClick(title, Qt.Key_F10, Qt.ShiftModifier)
    assert details.count() == context.count() == 1
    assert details.at(0) == [435] and context.at(0)[0] == 435
    center = title.rect().center()
    QApplication.sendEvent(title, QMouseEvent(QMouseEvent.MouseButtonPress, QPointF(center),
                                              QPointF(title.mapToGlobal(center)),
                                              Qt.LeftButton, Qt.LeftButton, Qt.NoModifier))
    moved = center + QPoint(QApplication.startDragDistance()+2, 0)
    QApplication.sendEvent(title, QMouseEvent(QMouseEvent.MouseMove, QPointF(moved),
                                              QPointF(title.mapToGlobal(moved)),
                                              Qt.NoButton, Qt.LeftButton, Qt.NoModifier))
    assert drags.count() == 1 and drags.at(0)[0] == 435
    assert details.count() == 1 and retained == [True]


@pytest.mark.parametrize('count', [179, 180, 181])
def test_materialization_threshold_preserves_group_order(screen, count):
    app, board = screen
    rows = [project(i, batch=i//40) for i in range(1, count + 1)]
    board.update_projects(rows)
    app.processEvents()
    lane = board.lanes['待开发']
    if count == 179:
        assert len(lane.rows) == 179
    else:
        assert len(lane.rows) < 50
        board.update_projects(rows[:-2])
        assert len(lane.rows) < 50
    assert tuple(lane.project_ids()) == tuple(range(1, count + 1 - (2 if count >= 180 else 0)))


def test_two_active_lanes_filter_and_restore_without_stale_buttons(screen):
    app, board = screen
    active = [project(i, batch=i//50) for i in range(1, 351)]
    ready = [project(i, batch=i//50, status='待交付') for i in range(351, 701)]
    rows = active + ready
    board.update_projects(rows)
    app.processEvents()
    pending, delivery = board.lanes['待开发'], board.lanes['待交付']
    assert len(pending.rows) + len(delivery.rows) < 70
    assert board.focus_project(593)
    old_action = delivery.actions[593]
    old_action.setFocus()
    spy = QSignalSpy(board.delivery_requested)
    board.update_projects([active[-1],ready[100],ready[100+1]])
    assert tuple(pending.project_ids()) == (350,)
    assert tuple(delivery.project_ids()) == (451,452)
    assert set(delivery.actions) == {451,452} and set(delivery._group_rows) == {451,452}
    old_action.click()
    assert spy.count() == 0
    app.processEvents()
    board.update_projects(rows)
    app.processEvents()
    assert board.focus_project(593)
    new_action = delivery.actions[593]
    assert new_action is not old_action
    QTest.mouseClick(new_action, Qt.LeftButton)
    assert spy.count() == 1 and spy.at(0) == [593]


def test_wrapped_title_and_batch_fit_resize_and_font_reflow(screen):
    app, board = screen
    previous_scale = current_font_scale()
    rows = [project(i, batch=i//90, status='待交付',
                    name=f'{i} 软件部署操作说明书 very long WorkBox 自行验收 ' * 2)
            for i in range(1, 361)]
    progress = {str(i): {'label': '匿名需要多行换行的批次名称 ' * 3 + str(i),
                         'total_count': 97, 'completed_count': 10} for i in range(5)}
    lane = board.lanes['待交付']
    try:
        board.update_projects(rows, original_batch_progress=progress)
        for scale, width in ((85, 1080), (110, 700), (100, 900)):
            set_font_scale(scale, persist=False)
            board.resize(width, 560)
            QTest.qWait(25)
            assert board.focus_project(181)
            title = lane.rows[181].findChild(QLabel, 'projectBoardName')
            heading = lane.rows[181].parentWidget().parentWidget().findChild(QLabel, 'projectBoardBatchTitle')
            assert '共97 项' in heading.text()
            assert title.height() >= title.heightForWidth(title.width())
            assert heading.height() >= heading.heightForWidth(heading.width())
    finally:
        set_font_scale(previous_scale, persist=False)
        app.processEvents()


def test_batch_boundary_anchor_stable_and_removed_anchor_keeps_same_group_successor():
    geometry = ActiveLaneGeometry([('甲',31,[(1,35),(2,58)]), ('乙',22,[(3,40),(4,28)])])
    viewport = 20
    for scroll in range(geometry.height - viewport + 1):
        assert geometry.scroll_to_anchor(geometry.anchor(scroll), viewport) == scroll
    replacement = ActiveLaneGeometry([('甲',31,[(1,35),(2,58)]), ('乙',23,[(4,28)])])
    former = geometry.tops[geometry.by_id[3]] + 7
    new = replacement.scroll_to_anchor(geometry.anchor(former), 0, previous=geometry)
    assert replacement.anchor(new).project == 4 and replacement.anchor(new).offset == 7


def test_tab_crosses_active_lanes_and_exits_to_the_surrounding_widgets(screen):
    app, board = screen
    window = QWidget()
    layout = QVBoxLayout(window)
    before, after = QPushButton('匿名上方'), QPushButton('匿名下方')
    for widget in (before, board, after):
        layout.addWidget(widget)
    window.resize(1080, 620)
    window.show()
    rows = [project(i, batch=i//60, status='开发中' if i < 184 else '待交付')
            for i in range(1, 367)]
    board.update_projects(rows)
    app.processEvents()
    develop, deliver = board.lanes['待开发'], board.lanes['待交付']
    assert board.focus_project(183)
    QTest.keyClick(develop.rows[183], Qt.Key_Tab)
    assert deliver.rows[184].hasFocus()
    QTest.keyClick(deliver.rows[184], Qt.Key_Tab)
    assert deliver.actions[184].hasFocus()
    QTest.keyClick(deliver.actions[184], Qt.Key_Backtab, Qt.ShiftModifier)
    assert deliver.rows[184].hasFocus()
    QTest.keyClick(deliver.rows[184], Qt.Key_Backtab, Qt.ShiftModifier)
    assert develop.rows[183].hasFocus()
    assert board.focus_project(366)
    QTest.keyClick(deliver.rows[366], Qt.Key_Tab)
    QTest.keyClick(deliver.actions[366], Qt.Key_Tab)
    assert after.hasFocus()
    assert board.focus_project(1)
    QTest.keyClick(develop.rows[1], Qt.Key_Backtab, Qt.ShiftModifier)
    assert before.hasFocus()


def test_tab_skips_empty_and_detail_hidden_lanes_with_real_focus(screen):
    app, board = screen
    rows = [project(i, batch=i//100, status='开发中') for i in range(1, 201)]
    rows += [project(201, status='已交付')]
    detail = QWidget()
    inside = QPushButton('匿名详情动作', detail)
    QVBoxLayout(detail).addWidget(inside)
    board.attach_detail(detail)
    board.update_projects(rows)
    app.processEvents()
    develop, ready, done = board.lanes.values()
    assert len(ready.project_ids()) == 0
    assert board.focus_project(200)
    QTest.keyClick(develop.rows[200], Qt.Key_Tab)
    assert done.rows[201].hasFocus()
    QTest.keyClick(done.rows[201], Qt.Key_Backtab, Qt.ShiftModifier)
    assert develop.rows[200].hasFocus()
    assert board.set_detail_project(200)
    app.processEvents()
    assert not done.isVisible() and not ready.isVisible()
    assert board.focus_project(200)
    QTest.keyClick(develop.rows[200], Qt.Key_Tab)
    assert inside.hasFocus()


def test_rework_badge_and_inert_file_drag_in_a_windowed_lane(screen):
    from workbox.projects.database import READY_REVIEW_LABEL
    app, board = screen
    data = [project(i, batch=i//100) for i in range(1, 401)]
    historical = data[289]
    historical.update(status='已交付', website_ready_review=1)
    board.update_projects(data)
    app.processEvents()
    lane = board.lanes['待开发']
    assert lane._active_geometry is not None
    assert 290 not in lane.project_ids()
    assert lane.ensure_project_materialized(290) is None
    completed = board.lanes['已完成']
    row = completed.rows[290]
    assert row.findChild(QLabel, 'projectBoardProgress').text() == READY_REVIEW_LABEL
    assert not row._drag_enabled and 290 not in completed.actions
    assert set(completed.project_ids()) == {290}
    assert board.rework_notice.isVisible()
    assert '可重做 1 项' in board.rework_notice.text()
