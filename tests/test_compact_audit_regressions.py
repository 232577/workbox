"""Anonymous regressions for partial refresh, search bounds and bulk selection."""
from contextlib import contextmanager
import socket
import sqlite3
import sys

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from workbox.desktop.compact_ui import CompactPanel
from workbox.desktop.desktop_service import DesktopService


@pytest.fixture
def panel(tmp_path, request):
    app = QApplication.instance() or QApplication([])
    app.setQuitOnLastWindowClosed(False)
    service = DesktopService(tmp_path / 'anonymous.db')
    with service.db.connect() as connection:
        bid = connection.execute("INSERT INTO batches(name) VALUES ('anonymous audit')").lastrowid
        mid = connection.execute("INSERT INTO messages(batch_id,raw_text) VALUES (?,'anonymous audit')",
                                 (bid,)).lastrowid
        connection.executemany('INSERT INTO projects(message_id,batch_id,name) VALUES (?,?,?)',
                               [(mid, bid, f'anonymous project {i:04d}') for i in range(3)])
    widget = CompactPanel(service, project_board_default=getattr(request, 'param', False))
    yield widget
    widget.document_pane.shutdown()
    widget.hide()
    widget.deleteLater()
    app.processEvents()


def test_archive_error_clears_details_when_project_leaves_filter(panel, monkeypatch):
    panel.status_buttons['待开发'].click()
    panel.project_list.setCurrentRow(0)
    pid = panel.current_project['id']
    panel.service.set_status(pid, '开发中')

    def fail(*args, **kwargs):
        raise sqlite3.OperationalError('anonymous archive read failure')

    monkeypatch.setattr(panel.service.snapshots, 'list_versions', fail)
    panel.refresh()
    assert not panel.project_list.selectedItems()
    assert panel.current_project is None
    assert panel.document_pane.project_id is None
    assert not panel.project_actions_button.isEnabled()
    assert 'anonymous archive read failure' in panel.notice.text()


@pytest.mark.parametrize('reader', ['pending_receipts', 'list_zips'])
@pytest.mark.parametrize('error_type', [sqlite3.OperationalError, OSError])
def test_auxiliary_read_error_syncs_committed_project_view_and_can_retry(panel, monkeypatch, reader, error_type):
    panel.status_buttons['待开发'].click()
    panel.project_list.setCurrentRow(0)
    pid = panel.current_project['id']
    panel.service.set_status(pid, '开发中')
    original = getattr(panel.service, reader)

    def fail(*args, **kwargs):
        raise error_type('anonymous auxiliary read failure')

    monkeypatch.setattr(panel.service, reader, fail)
    panel.refresh()
    assert not panel.project_list.selectedItems()
    assert panel.current_project is None
    assert panel.document_pane.project_id is None
    assert not panel.project_actions_button.isEnabled()
    assert 'anonymous auxiliary read failure' in panel.notice.text()
    monkeypatch.setattr(panel.service, reader, original)
    panel.service.set_status(pid, '待开发')
    panel.refresh()
    item = next(panel.project_list.item(i) for i in range(panel.project_list.count())
                if panel.project_list.item(i).data(Qt.UserRole) == pid)
    panel.project_list.setCurrentItem(item)
    assert panel.current_project['id'] == pid
    assert panel.document_pane.project_id == pid


def test_project_snapshot_failure_keeps_the_previous_list_and_details(panel, monkeypatch):
    panel.status_buttons['待开发'].click()
    panel.project_list.setCurrentRow(0)
    previous_item = panel.project_list.currentItem()
    previous_project = panel.current_project
    panel.service.set_status(previous_project['id'], '开发中')

    def fail(*args, **kwargs):
        raise sqlite3.OperationalError('anonymous primary snapshot failure')

    monkeypatch.setattr(panel.service, 'project_workbench_snapshot', fail)
    panel.refresh()
    assert panel.project_list.currentItem() is previous_item
    assert panel.current_project is previous_project
    assert panel.current_project['status'] == '待开发'
    assert 'anonymous primary snapshot failure' in panel.notice.toolTip()


def test_search_limit_does_not_escape_the_qt_slot(panel, monkeypatch):
    errors = []
    monkeypatch.setattr(sys, 'excepthook', lambda cls, value, tb: errors.append((cls.__name__, str(value))))
    panel.search.setText('x' * 1001)
    assert errors == [], errors
    assert panel.search.text() == 'x' * 1000
    assert panel.project_list.count() == 0
    panel.search.clear()
    assert panel.project_list.count() == 3


def test_archive_error_clears_unreadable_selected_details_and_can_retry(panel, monkeypatch):
    panel.project_list.setCurrentRow(0)
    pid = panel.current_project['id']
    original = panel.service.snapshots.list_versions

    def fail(*args, **kwargs):
        raise sqlite3.OperationalError('anonymous selected archive read failure')

    monkeypatch.setattr(panel.service.snapshots, 'list_versions', fail)
    panel.refresh()
    assert panel.project_list.currentItem().data(Qt.UserRole) == pid
    assert panel.current_project is None
    assert panel.document_pane.project_id is None
    assert not panel.project_actions_button.isEnabled()
    assert '重新选择项目重试' in panel.notice.text()
    assert 'anonymous selected archive read failure' in panel.notice.toolTip()
    assert 'ZIP 归档状态读取失败' in panel.notice.text()
    assert not panel.change_type_button.isEnabled()
    monkeypatch.setattr(panel.service.snapshots, 'list_versions', original)
    panel.refresh()
    assert panel.current_project['id'] == pid
    assert panel.document_pane.project_id == pid


def test_selected_detail_and_archive_errors_recover_independently(panel, monkeypatch):
    panel.project_list.setCurrentRow(0)
    pid = panel.current_project['id']
    original_reader = panel.service.snapshots.list_versions
    failing = {'detail', 'overview'}
    attempts = []

    def read_versions(*args, **kwargs):
        scope = 'detail' if args or kwargs.get('project_id') is not None else 'overview'
        if scope in failing:
            raise sqlite3.OperationalError('anonymous ' + scope)
        return original_reader(*args, **kwargs)

    def no_network(*args, **kwargs):
        attempts.append(True)
        raise AssertionError('Selecting a project must be local')

    monkeypatch.setattr(panel.service.snapshots, 'list_versions', read_versions)
    monkeypatch.setattr(socket.socket, 'connect', no_network)
    monkeypatch.setattr(socket.socket, 'connect_ex', no_network)
    with panel.service.db.connect() as connection:
        before = list(connection.iterdump())
    panel.refresh()
    assert panel.current_project is None and panel.document_pane.project_id is None
    assert not panel.project_actions_button.isEnabled() and not panel.change_type_button.isEnabled()
    assert '重新选择项目重试' in panel.notice.text() and 'ZIP 归档状态读取失败' in panel.notice.text()
    for cause in ('anonymous detail', 'anonymous overview'):
        assert cause in panel.notice.toolTip() and cause in panel.notice.accessibleDescription()

    # Reselect a different real project. The overview has not been retried yet.
    failing.remove('detail')
    panel.project_list.setCurrentRow(1)
    assert panel.current_project['id'] == panel.document_pane.project_id != pid
    assert panel.project_actions_button.isEnabled()
    assert 'anonymous detail' not in panel.notice.toolTip() and '重新选择项目重试' not in panel.notice.text()
    assert 'anonymous overview' in panel.notice.text()
    failing.clear()
    panel.refresh()
    panel.project_list.setCurrentRow(0)
    assert panel.current_project['id'] == panel.document_pane.project_id == pid
    assert not panel.notice.toolTip() and not attempts
    with panel.service.db.connect() as connection:
        assert list(connection.iterdump()) == before


@pytest.mark.parametrize('panel', [True], indirect=True)
@pytest.mark.parametrize('leave', ['filter', 'back-to-projects'])
def test_board_detail_retry_only_belongs_to_failed_project_in_scope(panel, monkeypatch, leave):
    assert panel._project_board_mode
    a, b, _ = panel._project_rows
    real_versions = panel.service.snapshots.list_versions
    failing = {'detail', 'overview'}

    def read_versions(*args, **kwargs):
        pid = args[0] if args else kwargs.get('project_id')
        if pid == a and 'detail' in failing:
            raise OSError('anonymous project A')
        if pid is None and 'overview' in failing:
            raise OSError('anonymous overview')
        return real_versions(*args, **kwargs)

    monkeypatch.setattr(panel.service.snapshots, 'list_versions', read_versions)
    panel.refresh()
    assert not panel.open_board_project(a)
    panel.refresh()
    assert '重新选择项目重试' in panel.notice.text()
    assert 'anonymous overview' in panel.notice.toolTip()
    assert panel.current_project is panel.document_pane.project_id is None
    assert not panel.project_actions_button.isEnabled()
    failing.remove('detail')
    if leave == 'filter':
        panel.search.setText(panel._project_rows[b]['name'])
        panel.refresh()
        assert b in panel._project_rows and a not in panel._project_rows
    else:
        panel.nav_projects.click()  # explicit navigation back, without choosing a different card
        assert a in panel._project_rows
    assert '重新选择项目重试' not in panel.notice.text() and 'anonymous project A' not in panel.notice.toolTip()
    assert 'anonymous overview' in panel.notice.toolTip()  # do not clear unrelated errors
    assert panel.current_project is panel.document_pane.project_id is None
    failing.clear()
    panel.refresh()
    panel.show_notice('anonymous page success', kind='page-success')
    assert panel.notice.text() == 'anonymous page success'
    assert panel.open_board_project(b)
    assert panel.current_project['id'] == panel.document_pane.project_id == b


def test_bulk_type_button_tracks_archival_state_after_refresh(panel):
    pid = panel.project_list.item(0).data(Qt.UserRole)
    panel.service.bulk_update_projects([pid], archived=True)
    panel.archive_filter.setCurrentIndex(panel.archive_filter.findData(None))
    panel.project_list.selectAll()
    assert len(panel.project_list.selectedItems()) == 3
    assert not panel.change_type_button.isEnabled()
    panel.service.bulk_update_projects([pid], archived=False)
    panel.refresh()
    assert len(panel.project_list.selectedItems()) == 3
    assert panel.change_type_button.isEnabled()


def test_bulk_cached_button_state_cannot_bypass_action_validation(panel, monkeypatch):
    panel.project_list.selectAll()
    ids = [item.data(Qt.UserRole) for item in panel.project_list.selectedItems()]
    assert panel.change_type_button.isEnabled()
    panel.service.bulk_update_projects([ids[0]], archived=True)
    writes = []
    monkeypatch.setattr(panel.service, 'set_project_types', lambda *args: writes.append(args))
    panel.assign_project_types(ids, None)
    assert not writes
    assert '请先恢复已归档或已删除的项目' in panel.notice.text()


def test_bulk_selection_uses_bounded_metadata_reads(panel, monkeypatch):
    with panel.service.db.connect() as connection:
        mid, bid = connection.execute('SELECT message_id,batch_id FROM projects LIMIT 1').fetchone()
        connection.executemany('INSERT INTO projects(message_id,batch_id,name) VALUES (?,?,?)',
                               [(mid, bid, f'anonymous bulk project {i:04d}') for i in range(497)])
    panel.refresh()
    calls = []
    connect = panel.service.db.connect

    @contextmanager
    def traced():
        calls.append(True)
        with connect() as connection:
            yield connection

    monkeypatch.setattr(panel.service.db, 'connect', traced)
    calls.clear()
    panel.project_list.selectAll()
    assert len(panel.project_list.selectedItems()) == 500
    assert panel.change_type_button.isEnabled()
    assert len(calls) <= 10, f'Bulk selection opened {len(calls)} connections'
