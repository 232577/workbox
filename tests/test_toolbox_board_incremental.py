"""Completed lane should keep unaffected project widgets during small changes."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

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
