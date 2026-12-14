"""Website observations are not evidence of a local material delivery."""
from dataclasses import replace
from pathlib import Path

import pytest

from workbox.desktop.desktop_service import DesktopService
from workbox.projects.original_site import OriginalSiteProjects
from workbox.storage.delivery_export import collect_pending_project_names, export_pending_projects
from workbox.team_delivery.contracts import Account, Snapshot, Stage, Task


@pytest.fixture
def linked(tmp_path):
    service = DesktopService(tmp_path / 'fixture' / 'workbox.db')
    account = Account('session-a', '匿名材料员', 'material', 'browser-a', 'anonymous-a')
    task = Task('55', '匿名验收项目', account.id, Stage.READY, 'rev-55')
    service.sync_personal_site_snapshot(Snapshot(account, (task,)))
    pid = OriginalSiteProjects(service.db, service.workspaces).binding_for_task(account, task)
    assert pid
    return service, account, task, pid


def observed(task, stage=Stage.COMPLETED, **changes):
    changes.setdefault('website_observed_at', '2026-12-09T06:00:00.000000+00:00'
                       if stage is Stage.COMPLETED else '2026-12-09T07:00:00.000000+00:00')
    return replace(task, stage=stage, website_verified_revision=task.revision, **changes)


def rows(service):
    return {p['id']: p for p in service.project_workbench_snapshot()['projects']}


def receipts(service):
    with service.db.connect() as con:
        return tuple(tuple(tuple(row) for row in con.execute('SELECT * FROM ' + table))
                     for table in ('delivery_events', 'project_delivery_archives', 'original_site_deliveries')
                     if con.execute('SELECT 1 FROM sqlite_master WHERE type=? AND name=?',
                                    ('table', table)).fetchone())


def test_verified_completion_exits_pending_filter_without_claiming_local_delivery(linked):
    svc, account, task, pid = linked
    before = receipts(svc)
    assert rows(svc)[pid]['status'] == '待开发'
    svc.sync_personal_site_snapshot(Snapshot(account, (observed(task),)))
    snapshot = svc.project_workbench_snapshot(status='待开发')
    assert not snapshot['projects']
    assert snapshot['status_counts']['待开发'] == snapshot['status_counts']['已交付'] == 0
    assert snapshot['total_count'] == 1
    assert not svc.project_workbench_snapshot(status='已交付')['projects']
    assert rows(svc)[pid]['status'] == '待开发'
    svc.sync_personal_site_snapshot(Snapshot(account, (observed(task, Stage.RETURNED),)))
    assert [p['id'] for p in svc.project_workbench_snapshot(status='待开发')['projects']] == [pid]
    assert receipts(svc) == before


def test_pending_xlsx_excludes_only_verified_completion_and_restores_on_reopen(linked, tmp_path):
    from openpyxl import load_workbook
    svc, account, task, pid = linked
    svc.db.create_capture('匿名消息', '匿名批次', [('环境监测系统', False)])
    before = collect_pending_project_names(svc.db)['project_names']
    assert len(before) == 2 and task.title in before
    svc.sync_personal_site_snapshot(Snapshot(account, (observed(task),)))
    path = tmp_path / 'pending.xlsx'
    exported = export_pending_projects(svc.db, path)
    assert exported['project_count'] == 1
    book = load_workbook(path)
    try:
        assert [cell.value for cell in book.active['A']] == ['项目名称', '环境监测系统']
    finally:
        book.close()
    svc.sync_personal_site_snapshot(Snapshot(account, (observed(task, Stage.RETURNED),)))
    assert collect_pending_project_names(svc.db)['project_names'] == before


def test_compact_badge_and_list_show_web_completion_only_in_all(linked):
    from PySide6.QtWidgets import QApplication
    from workbox.desktop.compact_ui import CompactPanel
    app = QApplication.instance() or QApplication([])
    svc, account, task, pid = linked
    svc.sync_personal_site_snapshot(Snapshot(account, (observed(task),)))
    panel = CompactPanel(svc, project_board_default=False)
    try:
        panel.show()
        app.processEvents()
        panel.status_buttons['待开发'].click()
        assert panel.project_list.count() == 0
        assert panel.status_buttons['待开发'].text() == '待开发\n0'
        panel.status_buttons[None].click()
        assert panel.project_list.count() == 1
        panel.project_list.setCurrentRow(0)
        assert '网页已完成' in panel.project_list.item(0).text()
        assert panel.project_status_badge.text() == '网页已完成'
    finally:
        panel.document_pane.shutdown()
        panel.close()
        panel.deleteLater()
        app.processEvents()


def test_completed_is_distinct_from_local_delivery_and_persists_until_positive_reopen(linked):
    svc, account, task, pid = linked
    baseline, before = rows(svc)[pid]['status'], receipts(svc)
    for tasks in [(observed(task),), (observed(task),), (), (task,)]:
        svc.sync_personal_site_snapshot(Snapshot(account, tasks))
        row = rows(svc)[pid]
        assert row.get('website_completed')
        assert row['status'] == baseline
        assert receipts(svc) == before
    svc.sync_personal_site_snapshot(Snapshot(account, (observed(task, Stage.RETURNED),)))
    assert not rows(svc)[pid].get('website_completed')
    assert receipts(svc) == before


@pytest.mark.parametrize('case', ['foreign', 'renamed', 'new-history', 'missing', 'unmarked', 'stale-proof'])
def test_uncertain_row_cannot_finalize_or_import(linked, case):
    svc, account, task, pid = linked
    complete = observed(task)
    if case == 'foreign':
        account = replace(account, id='other-session', username='anonymous-b')
        complete = replace(complete, owner_id=account.id)
    elif case == 'renamed':
        complete = replace(complete, title='不同项目')
    elif case == 'new-history':
        complete = replace(complete, id='655')
    elif case == 'unmarked':
        complete = replace(complete, website_verified_revision='')
    elif case == 'stale-proof':
        complete = replace(complete, website_verified_revision='obsolete-proof')
    before = receipts(svc)
    svc.sync_personal_site_snapshot(Snapshot(account, () if case == 'missing' else (complete,)))
    current = rows(svc)
    assert set(current) == {pid}
    assert not current[pid].get('website_completed')
    assert collect_pending_project_names(svc.db)['project_names'] == [task.title]
    assert svc.project_workbench_snapshot(status='待开发')['status_counts']['待开发'] == 1
    assert receipts(svc) == before


def test_valid_prior_local_delivery_is_never_replaced(linked):
    svc, account, task, pid = linked
    root = Path(svc.workspaces.get_workspace(pid)['path'])
    (root / '匿名材料.txt').write_text('匿名内容', encoding='utf-8')
    svc.set_status(pid, '待交付')
    assert svc.confirm_delivery(pid, confirmed=True)['event_id']
    before = receipts(svc)
    assert before[0]
    for tasks in [(observed(task),), (), (observed(task, Stage.RETURNED),)]:
        svc.sync_personal_site_snapshot(Snapshot(account, tasks))
        assert rows(svc)[pid]['status'] == '已交付'
        assert receipts(svc) == before

def test_completed_blocks_copy_start_and_delivery_until_authoritative_reopen(linked):
    svc, account, task, pid = linked
    (Path(svc.workspaces.get_workspace(pid)['path']) / '匿名材料.txt').write_text('匿名', encoding='utf-8')
    svc.sync_personal_site_snapshot(Snapshot(account, (observed(task),)))
    assert svc.db.start_copied_projects((pid,)) == ()
    with pytest.raises(ValueError, match='原站已完成'):
        svc.confirm_delivery(pid, confirmed=True)
    with pytest.raises(ValueError, match='原站已完成'):
        svc.confirm_project_deliveries([pid], confirmed=True)
    with pytest.raises(ValueError, match='原站已完成'):
        svc.confirm_project_deliveries({pid}, confirmed=True)
    svc.sync_personal_site_snapshot(Snapshot(account, (observed(task, Stage.READY),)))
    assert svc.db.start_copied_projects((pid,)) == (pid,)


def test_delayed_or_same_time_conflict_cannot_invert_verified_transitions(linked):
    svc, account, task, pid = linked
    completed = observed(task)
    active = observed(task, Stage.READY)
    earlier_active = replace(active, website_observed_at='2026-12-09T05:00:00.000000+00:00')
    same_time_active = replace(active, website_observed_at=completed.website_observed_at)
    for item, expected in (
        (completed, True), (earlier_active, True), (same_time_active, True),
        (active, False), (completed, False),
        (replace(completed, website_observed_at=active.website_observed_at), False),
    ):
        svc.sync_personal_site_snapshot(Snapshot(account, (item,)))
        assert rows(svc)[pid]['website_completed'] is expected


def test_first_verified_import_orders_late_completion_even_across_restart(tmp_path):
    path = tmp_path / 'workbox.db'
    svc = DesktopService(path)
    account = Account('session-a', '匿名材料员', 'material', 'browser-a', 'anonymous-a')
    task = Task('55', '匿名先行项目', account.id, Stage.READY, 'rev-55')
    svc.sync_personal_site_snapshot(Snapshot(account, (observed(task, Stage.READY),)))
    initial = rows(svc)
    assert len(initial) == 1
    recovered = DesktopService(path)
    recovered.sync_personal_site_snapshot(Snapshot(account, (observed(task),)))
    assert rows(recovered).keys() == initial.keys()
    assert not next(iter(rows(recovered).values()))['website_completed']


def test_ordered_active_rename_preserves_binding_and_rejects_delayed_name(linked):
    svc, account, task, pid = linked
    workspace = svc.workspaces.get_workspace(pid)['path']
    original = observed(task, Stage.READY)
    svc.sync_personal_site_snapshot(Snapshot(account, (original,)))

    renamed = replace(task, title='Renamed anonymous project', revision='rev-56')
    fresh = observed(renamed, Stage.READY, website_observed_at='2026-12-09T08:00:00.000000+00:00')
    concurrent = replace(fresh, title='Conflicting anonymous title')
    for item in (fresh, original, concurrent):
        svc.sync_personal_site_snapshot(Snapshot(account, (item,)))
        assert OriginalSiteProjects(svc.db, svc.workspaces).binding_for_task(account, fresh) == pid
        assert rows(svc).keys() == {pid}
        assert not rows(svc)[pid]['website_completed']
        assert svc.workspaces.get_workspace(pid)['path'] == workspace


def test_renamed_active_row_cannot_retract_verified_completion(linked):
    svc, account, task, pid = linked
    complete = observed(task)
    svc.sync_personal_site_snapshot(Snapshot(account, (complete,)))
    renamed = observed(replace(task, title='Unmatched anonymous title', revision='rev-56'), Stage.READY)
    svc.sync_personal_site_snapshot(Snapshot(account, (renamed,)))
    assert rows(svc)[pid]['website_completed']
    assert rows(svc).keys() == {pid}
