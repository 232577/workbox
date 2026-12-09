from pathlib import Path
from time import sleep

import pytest
from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtTest import QSignalSpy, QTest
from PySide6.QtWidgets import QAbstractSlider, QApplication, QMenu

from workbox.desktop.compact_ui import CompactPanel
from workbox.desktop.desktop_service import DesktopService


@pytest.fixture
def detail_panel(tmp_path):
    app = QApplication.instance() or QApplication([])
    app.setQuitOnLastWindowClosed(False)
    service = DesktopService(tmp_path / 'data' / 'workbox.db')
    first, second = service.receive_text('1. 匿名项目甲\n2. 匿名项目乙')['project_ids']
    for pid in (first, second):
        service.set_status(pid, '待交付')
        workspace = Path(service.workspaces.get_workspace(pid)['path'])
        (workspace / f'核验材料-{pid}.txt').write_text('核验材料', encoding='utf-8')
    panel = CompactPanel(service, project_board_default=True)
    panel.resize(660, 480)
    panel.show()
    panel.activateWindow()
    app.processEvents()
    lane = panel.project_board.lanes['待交付']
    try:
        QTest.mouseDClick(lane.rows[first], Qt.LeftButton)
        for _ in range(200):
            app.processEvents()
            if panel.document_pane.table.rowCount():
                break
            sleep(0.01)
        assert panel.document_pane.table.rowCount() == 1
        yield panel, lane, first, second
    finally:
        panel.document_pane.shutdown()
        panel.close()
        panel.deleteLater()
        app.processEvents()


@pytest.mark.parametrize('target', ['detail-margin', 'files-viewport', 'lane-viewport', 'board-gap'])
def test_empty_space_returns_to_the_board_and_restores_project_focus(detail_panel, target):
    panel, lane, first, _ = detail_panel
    if target == 'detail-margin':
        widget, point = panel.document_side, QPoint(2, 2)
    elif target == 'files-viewport':
        table = panel.document_pane.table
        widget, point = table.viewport(), QPoint(6, table.viewport().height() - 5)
        assert not table.indexAt(point).isValid()
    elif target == 'lane-viewport':
        widget = lane.scroll.widget()
        point = QPoint(6, widget.height() - 5)
    else:
        widget = panel.project_board
        point = QPoint(lane.geometry().right() + 3, lane.geometry().center().y())
    assert widget.childAt(point) is None
    QTest.mouseClick(widget, Qt.LeftButton, pos=point)
    assert not panel.document_side.isVisible()
    assert all(column.isVisible() for column in panel.project_board.lanes.values())
    assert lane.rows[first].isChecked() and lane.rows[first].hasFocus()


def test_detail_controls_and_file_rows_keep_their_normal_clicks(detail_panel):
    panel, lane, first, second = detail_panel
    assert not panel.project_back_button.isVisible()
    table = panel.document_pane.table
    index = table.model().index(0, 0)
    QTest.mouseClick(table.viewport(), Qt.LeftButton, pos=table.visualRect(index).center())
    assert table.currentRow() == 0 and panel.document_side.isVisible()
    opened = QSignalSpy(panel.workspace_requested)
    QTest.mouseClick(panel.open_workspace_button, Qt.LeftButton)
    assert opened.count() == 1 and opened.at(0) == [first]
    assert panel.document_side.isVisible()
    QTest.mouseDClick(lane.rows[second], Qt.LeftButton)
    assert panel.document_side.isVisible() and panel.document_pane.project_id == second
    assert lane.rows[second].isChecked() and not lane.rows[first].isChecked()


def test_one_click_switches_to_the_new_projects_documents(detail_panel):
    panel, lane, first, second = detail_panel
    table = panel.document_pane.table
    assert table.findItems(f'核验材料-{first}.txt', Qt.MatchExactly)
    opened = QSignalSpy(panel.workspace_requested)

    QTest.mouseClick(lane.rows[second], Qt.LeftButton)

    assert panel.document_side.isVisible() and panel.document_pane.project_id == second
    for _ in range(200):
        QApplication.processEvents()
        if table.findItems(f'核验材料-{second}.txt', Qt.MatchExactly):
            break
        sleep(0.01)
    assert table.findItems(f'核验材料-{second}.txt', Qt.MatchExactly)
    assert not table.findItems(f'核验材料-{first}.txt', Qt.MatchExactly)
    assert opened.count() == 0


def test_escape_applies_to_the_board_without_capturing_search_or_menu(detail_panel):
    panel, lane, first, _ = detail_panel
    panel.search.setFocus()
    QTest.keyClick(panel.search, Qt.Key_Escape)
    assert panel.document_side.isVisible()

    menu = QMenu(panel)
    menu.addAction('匿名菜单项')
    menu.popup(panel.mapToGlobal(QPoint(20, 20)))
    QApplication.processEvents()
    assert menu.isVisible()
    QTest.keyClick(menu, Qt.Key_Escape)
    assert not menu.isVisible() and panel.document_side.isVisible()

    lane.rows[first].setFocus()
    QTest.keyClick(lane.rows[first], Qt.Key_Escape)
    assert not panel.document_side.isVisible() and lane.rows[first].hasFocus()


def test_drag_or_right_click_on_blank_space_keeps_detail_open(detail_panel):
    panel, _, _, _ = detail_panel
    table = panel.document_pane.table
    viewport = table.viewport()
    start = QPoint(6, viewport.height() - 5)
    end = start + QPoint(QApplication.startDragDistance() + 5, 0)
    assert not table.indexAt(start).isValid() and not table.indexAt(end).isValid()
    QTest.mousePress(viewport, Qt.LeftButton, pos=start)
    QTest.mouseMove(viewport, end)
    QTest.mouseRelease(viewport, Qt.LeftButton, pos=end)
    QTest.mouseClick(panel.document_side, Qt.RightButton, pos=QPoint(2, 2))
    assert panel.document_side.isVisible()


@pytest.mark.parametrize('scroll_after_dismiss', [False, True])
def test_return_keeps_the_active_lanes_reading_position(detail_panel, scroll_after_dismiss):
    panel, lane, _, _ = detail_panel
    receipt = panel.service.receive_text('\n'.join(f'{index}. 匿名待交付项目{index}' for index in range(1, 19)))
    panel.service.bulk_update_projects(receipt['project_ids'], status='待交付')
    panel.refresh()
    QApplication.processEvents()

    viewport = lane.scroll.viewport()
    bar = lane.scroll.verticalScrollBar()
    bar.setValue(bar.maximum() // 2)
    pos = bar.value()
    assert pos > 0
    card = next(card for card in lane.rows.values()
                if viewport.rect().contains(QRect(card.mapTo(viewport, QPoint()), card.size())))
    QTest.mouseDClick(card, Qt.LeftButton)
    assert panel.document_side.isVisible()
    QTest.mouseClick(panel.document_side, Qt.LeftButton, pos=QPoint(2, 2))
    if scroll_after_dismiss:
        bar.triggerAction(QAbstractSlider.SliderSingleStepAdd)
        previous = pos
        pos = bar.value()
        assert pos > previous
    QApplication.processEvents()
    assert not panel.document_side.isVisible() and card.hasFocus()
    assert bar.value() == pos
