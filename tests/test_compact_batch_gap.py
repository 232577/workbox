"""Compact batch removal keeps the live reading position and following card."""
import pytest
from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QApplication

from workbox.desktop.desktop_service import DesktopService
from workbox.desktop.theme import current_font_scale, install_theme, set_font_scale
from workbox.desktop.toolbox_board import ProjectBoard


@pytest.mark.parametrize(('width', 'scale', 'top'), [(690, 85, 7), (690, 85, 8), (725, 95, 7), (900, 110, 7)])
def test_compact_batch_removal_does_not_redistribute_pixels(tmp_path, width, scale, top):
    app = QApplication.instance() or QApplication([])
    previous, old_style = current_font_scale(), app.styleSheet()
    install_theme(DesktopService(tmp_path / 'anonymous.db'))
    set_font_scale(scale, persist=False)
    board = ProjectBoard()
    board.resize(width, 444)
    name = '匿名长批次工程周期设计归档复核与数据管理'
    rows = [dict(id=i, name=f'匿名设备工单核对项目{i:02}' + ('施工质量月度审查' if i % 4 == 0 else ''),
                 status='待交付', original_batch_id='k', original_batch_name=name) for i in range(1, 25)]
    rows.append(dict(id=25, name='匿名第二批交付', status='待交付', original_batch_id='b',
                     original_batch_name='匿名第二批'))

    def progress(done):
        return {'k': dict(label=name, total_count=24, completed_count=done),
                'b': dict(label='匿名第二批', total_count=1, completed_count=0)}

    removed, following = top + 1, top + 2
    board.show()
    try:
        board.update_projects(rows, original_batch_progress=progress(0))
        app.processEvents()
        lane = board.lanes['待交付']
        viewport = lane.scroll.viewport()
        anchor = lane.rows[top]
        successor = lane.rows[following]
        bar = lane.scroll.verticalScrollBar()
        bar.setValue(anchor.mapTo(lane.scroll.widget(), QPoint()).y() + 3)
        assert anchor.mapTo(viewport, QPoint()).y() == -3
        original_height = anchor.height()
        original_gap = lane.rows[removed].mapTo(viewport, QPoint()).y()
        board.set_busy(False, frozenset({removed}))
        app.processEvents()
        rows[removed - 1]['status'] = '已交付'
        board.set_busy(False)
        board.update_projects(rows, original_batch_progress=progress(1))
        for _ in range(3):
            app.processEvents()
        assert lane.rows[top] is anchor and lane.rows[following] is successor
        assert (anchor.mapTo(viewport, QPoint()).y(), anchor.height()) == (-3, original_height)
        assert successor.mapTo(viewport, QPoint()).y() == original_gap
    finally:
        board.close()
        board.deleteLater()
        set_font_scale(previous, persist=False)
        app.setStyleSheet(old_style)
        app.processEvents()
