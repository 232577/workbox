"""Completed lane should keep unaffected project widgets during small changes."""

from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel

from workbox.desktop.theme import current_font_scale, set_font_scale
from workbox.desktop.toolbox_board import ProjectBoard, _LANES


def test_one_completed_project_keeps_the_other_cards_and_scroll():
    app = QApplication.instance() or QApplication([])
    board = ProjectBoard()
    board.resize(900, 500)
    lane_name, (complete,) = _LANES[-1]
    _, (ready,) = _LANES[1]
    rows = [dict(id=i, name=f'Anonymous project {i:03}', status=complete)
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
        rows[0]['status'] = complete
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
    _, (complete,) = _LANES[2]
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
