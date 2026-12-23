"""Real Qt regression: changing the query while a native scrollbar is held."""
import sqlite3
import pytest
from PySide6.QtCore import QMimeData, QPointF, Qt
from PySide6.QtGui import QDragEnterEvent, QDropEvent
from PySide6.QtTest import QSignalSpy, QTest
from PySide6.QtWidgets import QApplication, QStyle, QStyleOptionSlider
from workbox.desktop.compact_ui import CompactPanel
from workbox.desktop.desktop_service import DesktopService


@pytest.fixture
def panel(tmp_path):
    app = QApplication.instance() or QApplication([])
    svc = DesktopService(tmp_path/'anonymous.db')
    svc.workspaces.configure(tmp_path/'work', tmp_path/'archive', complete_setup=True)
    for i in range(10):
        svc.db.create_capture('anonymous',f'batch{i}', [(f'Project-{j:04d}',False) for j in range(i*100+1,i*100+101)])
    p = CompactPanel(svc,project_board_default=True)
    p.resize(1100,710);p.show();app.processEvents()
    yield p
    p.hide();p.document_pane.shutdown();p.deleteLater();app.processEvents()


def hold(bar):
    op=QStyleOptionSlider();bar.initStyleOption(op)
    center=bar.style().subControlRect(QStyle.CC_ScrollBar,op,QStyle.SC_ScrollBarSlider,bar).center()
    assert bar.isVisible() and bar.maximum()>0
    QTest.mousePress(bar,Qt.LeftButton,pos=center)
    assert bar.isSliderDown()
    return center


def release(bar,pos):
    QTest.mouseRelease(bar,Qt.LeftButton,pos=pos);QApplication.processEvents()
    assert not bar.isSliderDown()


def drop(p):
    m=QMimeData();m.setText('1. anonymous drop')
    en=QDragEnterEvent(p.rect().center(),Qt.CopyAction,m,Qt.LeftButton,Qt.NoModifier)
    QApplication.sendEvent(p,en)
    de=QDropEvent(QPointF(p.rect().center()),Qt.CopyAction,m,Qt.LeftButton,Qt.NoModifier)
    QApplication.sendEvent(p,de)
    return en.isAccepted(),de.isAccepted()


def test_held_scroll_actions_and_drop_are_inert(panel):
    p=panel;lane=p.project_board.lanes['待开发'];bar=lane.scroll.verticalScrollBar()
    old=lane.ensure_project_materialized(1);QTest.mouseClick(old,Qt.LeftButton)
    assert p.selected_project_ids()==(1,)
    stale_menu=p.project_context_menu(1)
    old_action=next(a for a in stale_menu.actions() if a.text()=='看原文')
    called=[];p.show_source=lambda pid:called.append(pid)
    where=hold(bar);p.search.setText('Project-0999')
    assert bar.isSliderDown() and p.selected_project_ids()==()
    assert not old.isEnabled() and not p.project_selection_tools.isEnabled()
    assert p.project_query_notice.isVisible()
    sig=QSignalSpy(p.board_delivery_requested); drag=QSignalSpy(p.board_file_drag_requested)
    intake=QSignalSpy(p.intake); p.deliver_from_board(1);p._drag_from_board(1,old)
    old_action.trigger()
    assert not called and sig.count()==drag.count()==0 and drop(p)==(False,False) and intake.count()==0
    # Multiple generations including clear and a repeated final value.
    p.search.setText('Project-0002');p.search.clear();p.search.setText('Project-0999')
    release(bar,where)
    assert set(p._project_rows)=={999} and not p.project_query_notice.isVisible()
    old_action.trigger();assert not called
    hit=lane.ensure_project_materialized(999);assert hit and hit.isEnabled()
    QTest.mouseClick(hit,Qt.LeftButton);assert p.selected_project_ids()==(999,)
    assert drop(p)==(True,True) and intake.count()==1


def test_failed_new_query_stays_inert_until_current_data_applied(panel,monkeypatch):
    p=panel;lane=p.project_board.lanes['待开发'];bar=lane.scroll.verticalScrollBar();where=hold(bar)
    p.search.setText('Project-0998')
    real=p.service.project_workbench_snapshot
    def fail(*a,**k):raise sqlite3.OperationalError('anonymous read failure')
    monkeypatch.setattr(p.service,'project_workbench_snapshot',fail)
    release(bar,where)
    assert p.project_query_notice.isVisible() and p._project_read_error
    assert not lane.scroll.viewport().isEnabled() and p.selected_project_ids()==()
    monkeypatch.setattr(p.service,'project_workbench_snapshot',real)
    p._refresh_project_filters()
    assert set(p._project_rows)=={998} and lane.scroll.viewport().isEnabled() and not p._project_read_error


def test_live_checkable_menu_and_old_same_text_generation(panel):
    p=panel
    menu=p.project_context_menu(1)
    urgent=next(action for action in menu.actions() if action.text()=='加急')
    effects=QSignalSpy(p.urgent_requested)
    urgent.trigger();urgent.trigger()
    assert [effects.at(i) for i in range(effects.count())]==[[1,True],[1,False]]
    bar=p.project_board.lanes['待开发'].scroll.verticalScrollBar();where=hold(bar)
    p.search.setText('Project-0002');p.search.clear()
    release(bar,where)
    assert 1 in p._project_rows
    urgent.trigger()
    assert effects.count()==2
