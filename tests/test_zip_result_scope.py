"""Qt ZIP actions must use a selected row from the current verified result, not old model data."""
import socket

import pytest
from PySide6.QtCore import QTimer, Qt
from PySide6.QtTest import QSignalSpy, QTest
from PySide6.QtWidgets import QApplication, QListWidget, QMessageBox

from workbox.desktop.compact_ui import CompactPanel
from workbox.desktop.desktop_service import DesktopService


@pytest.fixture
def panel(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    app.setQuitOnLastWindowClosed(False)
    s = DesktopService(tmp_path / 'anonymous.db')
    s.db.create_capture('anonymous', 'batch', [('匿名项目', False)])
    with s.db.connect() as c:
        for i, name in enumerate(('alpha.zip', 'beta.zip', 'bundle-2-G.zip'), 1):
            c.execute('INSERT INTO zips(path,filename,size,sha256,mtime_ns) VALUES(?,?,1,?,1)',
                      (str(tmp_path / name), name, str(i) * 64))
        # The alpha version supports approval. Beta is a historical reference only:
        # normal association does not move/create a production file or need an NTFS lease.
        c.execute("INSERT INTO zip_sources(source_key,source_path) VALUES('anonymous','alpha.zip')")
        c.execute("INSERT INTO zip_snapshots(zip_id,source_id,source_path) VALUES(1,1,'alpha.zip')")
    w = CompactPanel(s)
    w.show()
    w.tabs.setCurrentIndex(1)
    w.search.setText('alpha')
    w.zip_list.setCurrentRow(0)
    app.processEvents()
    network = []
    def no_network(*args, **kwargs):
        network.append(True)
        raise AssertionError('ZIP selection must not use the network')
    monkeypatch.setattr(socket.socket, 'connect', no_network)
    monkeypatch.setattr(socket.socket, 'connect_ex', no_network)
    yield w
    w.document_pane.shutdown()
    w.hide()
    w.deleteLater()
    app.processEvents()
    assert not network


def db_content(s):
    with s.db.connect() as c:
        return list(c.iterdump())


def accept_project():
    modal = QApplication.activeModalWidget()
    modal.findChild(QListWidget).setCurrentRow(0)
    modal.accept()


@pytest.mark.parametrize('failed_reader', ['list_versions', 'list_zips', 'pending_receipts'])
def test_stale_zip_is_inert_until_full_retry_and_explicit_new_selection(panel, monkeypatch, failed_reader):
    p, s = panel, panel.service
    assert p.zip_list.currentItem().data(Qt.UserRole) == 1 and p.link_button.isEnabled()
    assert p.approve_action.isEnabled() and not p.zip_list.dragEnabled()
    previous = db_content(s)
    requests = [QSignalSpy(signal) for signal in (p.link_requested, p.approve_requested,
                                                  p.bundle_requested, p.folder_requested)]
    p.link_requested.connect(s.link_zip)  # real historical-reference service and SQLite transaction
    owner = s.snapshots if failed_reader == 'list_versions' else s
    real = getattr(owner, failed_reader)
    def unable(*a, **k):
        raise OSError('anonymous read failed')
    monkeypatch.setattr(owner, failed_reader, unable)
    p.search.setText('beta')
    assert not p.zip_list.count() and not p.zip_list.selectedItems()
    assert not any(action.isEnabled() for action in (p.link_button, p.recognize_button, p.approve_action, p.zip_locate_action))
    assert 'anonymous read failed' in p.notice.toolTip()
    with monkeypatch.context() as m:
        m.setattr(p, 'choose_file_project', lambda *_: pytest.fail('stale dialog opened'))
        for action in (p.link_button, p.recognize_button):
            action.click()
        p.approve_action.trigger()
        p.zip_locate_action.trigger()
        QTest.keyClick(p.zip_list, Qt.Key_Return)
        p.link_package()
        p.approve_package()
        p.recognize_package()
        p.locate_zip()
        monkeypatch.setattr(owner, failed_reader, real)
        p.refresh_archive_status()  # a lightweight read must not unlock the invalidated model
        p.link_package()
        assert not p.link_button.isEnabled() and not p.zip_list.count()
        p.refresh()
        assert [p.zip_list.item(i).data(Qt.UserRole) for i in range(p.zip_list.count())] == [2]
        assert not p.zip_list.selectedItems()
        p.link_package()
        assert not p.link_button.isEnabled()
    assert all(spy.count() == 0 for spy in requests) and db_content(s) == previous
    p.zip_list.setCurrentRow(0)
    p.refresh()  # an ordinary successful refresh on an unchanged query may retain this real selection
    assert p.zip_list.currentItem().data(Qt.UserRole) == 2 and p.link_button.isEnabled()
    QTimer.singleShot(0, lambda: QApplication.activeModalWidget().reject())
    p.link_button.click()
    assert db_content(s) == previous
    QTimer.singleShot(0, accept_project)
    p.link_button.click()
    assert requests[0].count() == 1 and requests[0].at(0) == [2, 1]
    assert s.db.get_zip(1)['project_id'] is None and s.db.get_zip(2)['project_id'] == 1
    assert s.get_project(1)['status'] == '待交付'


@pytest.mark.parametrize('action', ['link', 'approve', 'recognize'])
def test_old_modal_confirmation_cannot_cross_a_read_generation(panel, action):
    p = panel
    if action == 'recognize':
        p.search.setText('bundle')
        p.zip_list.setCurrentRow(0)
        assert p.recognize_button.isEnabled()
    old_query = p.search.text()
    before = db_content(p.service)
    seen = []
    signals = [QSignalSpy(signal) for signal in (p.link_requested, p.approve_requested, p.bundle_requested)]
    def delayed_answer():
        modal = QApplication.activeModalWidget()
        seen.append(modal.windowTitle())
        # Even returning to the original query and explicitly selecting the same ID
        # cannot authorize a confirmation opened on the previous generation.
        p.search.setText('beta')
        p.search.setText(old_query)
        p.zip_list.setCurrentRow(0)
        if action == 'approve':
            modal.button(QMessageBox.Yes).click()
        elif action == 'link':
            accept_project()
        else:
            modal.accept()
    QTimer.singleShot(0, delayed_answer)
    if action == 'approve':
        p.zip_menu.popup(p.zip_menu_button.mapToGlobal(p.zip_menu_button.rect().bottomLeft()))
        p.approve_action.trigger()
    elif action == 'recognize':
        p.recognize_button.click()
    else:
        p.link_button.click()
    assert seen and all(spy.count() == 0 for spy in signals)
    assert db_content(p.service) == before and '本次操作未提交' in p.notice.toolTip()


def test_deferred_zip_query_invalidates_selection_before_release(panel):
    p = panel
    old = p.zip_locate_action
    spy = QSignalSpy(p.folder_requested)
    p.zip_menu.popup(p.zip_menu_button.mapToGlobal(p.zip_menu_button.rect().bottomLeft()))
    bar = p.zip_list.verticalScrollBar()
    bar.setSliderDown(True)
    p.search.setText('beta')
    assert not p.zip_list.count()
    old.trigger()
    p.locate_zip()
    assert not spy.count()
    bar.setSliderDown(False)
    p._finish_scroll()
    assert p.zip_list.count() == 1 and not p.zip_list.selectedItems() and not old.isEnabled()
    p.zip_list.setCurrentRow(0)
    old.trigger()  # a command pinned to alpha must not silently target beta either
    assert not spy.count()
    p.zip_menu.popup(p.zip_menu_button.mapToGlobal(p.zip_menu_button.rect().bottomLeft()))
    p.zip_locate_action.trigger()
    assert spy.count() == 1


def test_late_returned_query_cannot_replace_a_newer_applied_result(panel, monkeypatch):
    p = panel
    real = p.service.list_zips
    replies = []
    def switched_scope(query, unmatched):
        result = real(query, unmatched)
        if not replies:
            replies.append(query)
            p.search.setText('beta')  # nested Qt signal while the older full query is pending
        return result
    monkeypatch.setattr(p.service, 'list_zips', switched_scope)
    p.refresh()
    QApplication.processEvents()
    assert replies == ['alpha']
    assert [p.zip_list.item(i).data(Qt.UserRole) for i in range(p.zip_list.count())] == [2]
    assert not p.zip_list.selectedItems() and not p.link_button.isEnabled()


@pytest.mark.parametrize('edit', ['search', 'unmatched'])
def test_changed_controls_disable_actions_before_scheduled_reader_starts(panel, monkeypatch, edit):
    p = panel
    pending = []
    old = p.zip_locate_action
    p.zip_menu.popup(p.zip_menu_button.mapToGlobal(p.zip_menu_button.rect().bottomLeft()))
    spy = QSignalSpy(p.folder_requested)
    with monkeypatch.context() as m:
        m.setattr(p, 'refresh', lambda *_: pending.append(True))
        if edit == 'search':
            p.search.setText('beta')
        else:
            p.unmatched.setChecked(True)
        assert pending == [True] and not p.zip_list.count()
        assert not p.link_button.isEnabled() and not old.isEnabled()
        p.locate_zip()
        old.trigger()
        assert not spy.count()
    p.refresh()
    assert p.zip_list.count() == 1 and not p.zip_list.selectedItems()


@pytest.mark.parametrize('action,zid', [('approve', 1), ('recognize', 3)])
def test_current_confirmed_zip_actions_send_only_the_current_id(panel, action, zid):
    p = panel
    p.search.setText('alpha' if action == 'approve' else 'bundle')
    p.zip_list.setCurrentRow(0)
    approval = QSignalSpy(p.approve_requested)
    recognition = QSignalSpy(p.bundle_requested)
    def confirm():
        dialog = QApplication.activeModalWidget()
        if action == 'approve':
            dialog.button(QMessageBox.Yes).click()
        else:
            dialog.accept()
    QTimer.singleShot(0, confirm)
    if action == 'approve':
        p.zip_menu.popup(p.zip_menu_button.mapToGlobal(p.zip_menu_button.rect().bottomLeft()))
        p.approve_action.trigger()
        assert approval.count() == 1 and approval.at(0) == [zid] and not recognition.count()
    else:
        p.recognize_button.click()
        assert recognition.count() == 1 and recognition.at(0)[0] == zid and not approval.count()


@pytest.mark.parametrize('action', ['link', 'approve', 'recognize'])
@pytest.mark.parametrize('return_before_confirm', [False, True])
def test_confirm_after_leaving_zip_page_never_targets_the_old_round(panel, action, return_before_confirm):
    p = panel
    if action == 'recognize':
        p.search.setText('bundle')
        p.zip_list.setCurrentRow(0)
    before = db_content(p.service)
    requests = [QSignalSpy(signal) for signal in (p.link_requested, p.approve_requested, p.bundle_requested)]
    p.link_requested.connect(p.service.link_zip)
    recorded = []
    def navigate_then_confirm():
        modal = QApplication.activeModalWidget()
        recorded.append(modal.windowTitle())
        p.tabs.setCurrentIndex(2)  # programmatic navigation while the confirmation event loop is running
        if return_before_confirm:
            p.tabs.setCurrentIndex(1)
            p.zip_list.setCurrentRow(0)  # same query AND same selected ID, but a different visit
        if action == 'link':
            accept_project()
        elif action == 'approve':
            modal.button(QMessageBox.Yes).click()
        else:
            modal.accept()
    QTimer.singleShot(0, navigate_then_confirm)
    if action == 'approve':
        p.zip_menu.popup(p.zip_menu_button.mapToGlobal(p.zip_menu_button.rect().bottomLeft()))
        p.approve_action.trigger()
    elif action == 'recognize':
        p.recognize_button.click()
    else:
        p.link_button.click()
    assert recorded and all(spy.count() == 0 for spy in requests)
    assert '本次操作未提交' in p.notice.toolTip() and db_content(p.service) == before


def test_zip_menu_left_page_is_inert_even_when_hidden_refresh_fills_rows(panel, monkeypatch):
    p = panel
    called = []
    read = p.service.snapshots.list_versions
    monkeypatch.setattr(p.service.snapshots, 'list_versions', lambda: (called.append(p.tabs.currentIndex()), read())[1])
    spy = QSignalSpy(p.folder_requested)
    p.zip_menu.popup(p.zip_menu_button.mapToGlobal(p.zip_menu_button.rect().bottomLeft()))
    old = p.zip_locate_action
    p.tabs.setCurrentIndex(2)
    old.trigger()
    p.locate_zip()
    assert not spy.count() and not p.zip_list.selectedItems() and not old.isEnabled()
    p.refresh()  # other pages may still read ZIP status; never authorize off-page
    p.zip_list.setCurrentRow(0)
    p.locate_zip()
    assert not spy.count() and not old.isEnabled() and called == [2]
    p.tabs.setCurrentIndex(1)
    assert called == [2, 1] and p.zip_list.count() == 1 and not p.zip_list.selectedItems()
    p.sync_navigation()
    assert called == [2, 1]  # same visible page is not another entry/read
    p.zip_list.setCurrentRow(0)
    old.trigger()
    assert not spy.count()
    p.zip_menu.popup(p.zip_menu_button.mapToGlobal(p.zip_menu_button.rect().bottomLeft()))
    p.zip_locate_action.trigger()
    assert spy.count() == 1


def test_leaving_never_clears_the_unverified_read_warning(panel, monkeypatch):
    p = panel
    count = []
    read = p.service.snapshots.list_versions
    def fail():
        count.append('fail')
        raise OSError('anonymous full list unavailable')
    monkeypatch.setattr(p.service.snapshots, 'list_versions', fail)
    p.refresh()
    p.tabs.setCurrentIndex(2)
    p.refresh_archive_status()
    assert count == ['fail'] and 'anonymous full list unavailable' in p.notice.toolTip()
    p.tabs.setCurrentIndex(1)
    assert count == ['fail', 'fail'] and 'anonymous full list unavailable' in p.notice.toolTip()
    assert not p.zip_list.selectedItems() and not p.link_button.isEnabled()
    monkeypatch.setattr(p.service.snapshots, 'list_versions', read)
    p.tabs.setCurrentIndex(2)
    p.tabs.setCurrentIndex(1)
    assert 'anonymous full list unavailable' not in p.notice.toolTip()
    assert p.zip_list.count() == 1 and not p.zip_list.selectedItems()


def test_reentry_during_full_read_requires_fresh_page_result(panel, monkeypatch):
    p = panel
    read, seen = p.service.snapshots.list_versions, []
    def switch_during_read():
        versions = read()
        seen.append(p.tabs.currentIndex())
        if len(seen) == 1:
            p.tabs.setCurrentIndex(2)
            p.tabs.setCurrentIndex(1)
        return versions
    monkeypatch.setattr(p.service.snapshots, 'list_versions', switch_during_read)
    p.refresh()
    assert not p.zip_list.selectedItems() and not p.link_button.isEnabled()
    QApplication.processEvents()
    assert seen == [1, 1]
    assert p.zip_list.count() == 1 and not p.zip_list.selectedItems()
    p.zip_list.setCurrentRow(0)
    assert p.link_button.isEnabled()
