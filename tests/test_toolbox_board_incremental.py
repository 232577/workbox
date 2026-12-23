"""Completed lane should keep unaffected project widgets during small changes."""

import pytest

from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel

from workbox.desktop.theme import current_font_scale, set_font_scale
from workbox.desktop.toolbox_board import ProjectBoard, _LANES


@pytest.mark.parametrize('new_status', ('已交付', '网页已完成'))
def test_one_completed_project_keeps_the_other_cards_and_scroll(new_status):
    app = QApplication.instance() or QApplication([])
    board = ProjectBoard()
    board.resize(900, 500)
    lane_name, _ = _LANES[-1]
    _, (ready,) = _LANES[1]
    rows = [dict(id=i, name=f'Anonymous project {i:03}', status='已交付' if i % 2 else '网页已完成')
            for i in range(1, 121)]
    rows.insert(0, dict(id=121, name='Newly completed', status=ready))
    try:
        board.update_projects(rows)
        board.show()
        app.processEvents()
        lane = board.lanes[lane_name]
        lane.scroll.verticalScrollBar().setValue(850)
        anchor = lane._scroll_anchor()
        assert anchor is not None
        original = lane.rows.copy()
        board.select(anchor[0], Qt.NoModifier)
        rows[0]['status'] = new_status
        board.update_projects(rows)
        app.processEvents()
        assert list(lane.rows) == [121, *original]
        assert all(lane.rows[pid] is widget for pid, widget in original.items())
        assert lane.rows[anchor[0]].isChecked()
        assert lane._scroll_anchor() == anchor
        rows[0]['status'] = ready
        board.update_projects(rows)
        app.processEvents()
        assert list(lane.rows) == list(original)
        assert all(lane.rows[pid] is widget for pid, widget in original.items())
        assert lane._scroll_anchor() == anchor
    finally:
        board.close()
        board.deleteLater()
        app.processEvents()


def test_ready_lane_delivery_keeps_previous_cards_and_compacts_only_the_gap():
    app = QApplication.instance() or QApplication([])
    board = ProjectBoard()
    board.resize(1050, 520)
    _, (ready,) = _LANES[1]
    complete = '已交付'
    rows = [dict(id=pid, name=f'Anonymous {pid}', status=ready,
                 original_batch_id=batch, original_batch_name=batch)
            for pid, batch in ((1, 'A'), (2, 'B'), (3, 'A'), (4, 'A'))]
    progress = {'A': dict(label='A', total_count=3, completed_count=0),
                'B': dict(label='B', total_count=1, completed_count=0)}
    def deliver(pid):
        next(row for row in rows if row['id'] == pid)['status'] = complete
        progress['A']['completed_count'] += 1
        board.update_projects(rows, original_batch_progress=progress)

    board.delivery_requested.connect(deliver)
    try:
        board.update_projects(rows, original_batch_progress=progress)
        board.show()
        app.processEvents()
        lane = board.lanes['待交付']
        assert list(lane.rows) == [1, 3, 4, 2]
        cards, actions = lane.rows.copy(), lane.actions.copy()
        content = lane.scroll.widget()
        y = lambda card: card.mapTo(content, QPoint()).y()
        top, removed, below, other = (y(cards[i]) for i in (1, 3, 4, 2))
        QTest.mouseClick(actions[3], Qt.LeftButton)
        app.processEvents()
        assert lane.scroll.widget() is content
        assert list(lane.rows) == [1, 4, 2]
        assert all(lane.rows[i] is cards[i] and lane.actions[i] is actions[i] for i in (1, 4, 2))
        assert y(cards[1]) == top
        assert y(cards[4]) == removed < below
        assert y(cards[2]) < other
        assert set(board.lanes['已完成'].rows) == {3}
        QTest.mouseClick(actions[1], Qt.LeftButton)
        app.processEvents()
        # The first remaining raw DB row is now B, but A was above B on screen.
        assert list(lane.rows) == [4, 2]
        assert y(cards[4]) == top
        assert set(board.lanes['已完成'].rows) == {1, 3}
    finally:
        board.close()
        board.deleteLater()
        app.processEvents()


def test_compact_font_scales_existing_board_cards_without_rebuilding():
    app = QApplication.instance() or QApplication([])
    previous = current_font_scale()
    set_font_scale(100, persist=False)
    board = ProjectBoard()
    try:
        board.update_projects([dict(id=1, name='Anonymous 1', status='待交付')])
        board.resize(900, 500)
        board.show()
        app.processEvents()
        lane = board.lanes['待交付']
        card = lane.rows[1]
        title = card.findChild(QLabel, 'projectBoardName')
        original = title.font().pixelSize()
        height = card.height()
        board.select(1)
        set_font_scale(85, persist=False)
        app.processEvents()
        assert lane.rows[1] is card and card.isChecked()
        assert 0 < title.font().pixelSize() < original
        assert card.height() < height
    finally:
        set_font_scale(previous, persist=False)
        board.close()
        board.deleteLater()
        app.processEvents()


def test_large_completed_lane_keeps_scroll_focus_selection_and_actions():
    app = QApplication.instance() or QApplication([])
    board = ProjectBoard()
    board.resize(1040, 490)
    lane = board.lanes['已完成']
    statuses = [dict(id=i, name='匿名已完成项目 ' + str(i) + ' 历史复核归档' * (i % 3),
                     status='已交付')
                for i in range(1, 877)]
    previous = current_font_scale()
    from PySide6.QtGui import QContextMenuEvent
    opened, contexts = [], []
    board.project_requested.connect(opened.append)
    board.context_requested.connect(lambda pid, _pos: contexts.append(pid))
    try:
        board.update_projects(statuses)
        board.show()
        app.processEvents()
        assert board.visible_project_count == 876
        assert 0 < len(lane.rows) < 30
        assert board.focus_project(690)
        bar = lane.scroll.verticalScrollBar()
        assert bar.value() > 0 and bar.width() == 16
        assert board.project_has_focus(690)
        assert board.selected_ids == (690,)
        QTest.keyClick(lane.rows[690], Qt.Key_Return)
        assert opened == [690]
        QTest.keyClick(lane.rows[690], Qt.Key_Tab)
        assert board.project_has_focus(691) and board.selected_ids == (690,)
        try:
            QTest.keyClick(lane.rows[691], Qt.Key_Backtab, Qt.ShiftModifier)
        finally:
            # QTest can leave Shift held after Backtab; release this test's chord.
            QTest.keyRelease(board, Qt.Key_Shift, Qt.NoModifier)
        assert not (QApplication.keyboardModifiers() & Qt.ShiftModifier)
        assert board.project_has_focus(690)
        board.select(699, Qt.ControlModifier)
        assert board.selected_ids == (690, 699)
        anchor = lane._window_geometry.anchor(bar.value())
        set_font_scale(110, persist=False)
        app.processEvents()
        QTest.qWait(50)
        assert lane._window_geometry.anchor(bar.value()).project_id == anchor.project_id
        assert board.visible_project_count == 876
        assert board.selected_ids == (690, 699)
        assert len(lane.rows) < 30
        board.select_all()
        assert len(board.selected_ids) == 876
        board.update_projects([item for item in statuses if item['id'] != 698])
        app.processEvents()
        assert board.visible_project_count == 875 and 698 not in board.selected_ids
        assert board.focus_project(875)
        assert board.project_has_focus(875)
        title = lane.rows[875]
        pos = title.rect().center()
        menu = QContextMenuEvent(QContextMenuEvent.Mouse, pos, title.mapToGlobal(pos))
        QApplication.sendEvent(title, menu)
        assert contexts == [875]
    finally:
        board.close()
        board.deleteLater()
        set_font_scale(previous, persist=False)
        app.processEvents()


def test_windowed_completed_titles_keep_all_wrapped_lines(monkeypatch):
    import workbox.desktop.toolbox_board as board_module

    monkeypatch.setattr(board_module, '_COMPLETED_WINDOW_THRESHOLD', 6)
    app = QApplication.instance() or QApplication([])
    previous = current_font_scale()
    board = ProjectBoard()
    board.resize(720, 500)
    rows = [dict(id=i, name=f'{i} 匿名归档交付项目 工程设计施工管理数据复核 '
                             '路面参数检测与分析 匿名验收记录 ' * 3,
                 status='已交付') for i in range(1, 7)]
    try:
        board.update_projects(rows)
        board.show()
        for scale in (85, 100, 110):
            set_font_scale(scale, persist=False)
            QTest.qWait(15)
            assert board.focus_project(3)
            card = board.lanes['已完成'].rows[3]
            label = card.findChild(QLabel, 'projectBoardName')
            assert label.height() >= label.heightForWidth(label.width())
    finally:
        board.close()
        board.deleteLater()
        set_font_scale(previous, persist=False)
        app.processEvents()
