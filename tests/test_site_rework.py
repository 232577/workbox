"""Anonymous post-archive fixtures: no native Windows file lease or website required."""
import hashlib
import json
import sqlite3
from dataclasses import replace
from pathlib import Path

import pytest

from workbox.desktop.desktop_service import DesktopService
from workbox.projects.archive_facts import material_archive_signature
from workbox.projects.database import project_display_status
from workbox.projects.original_site import OriginalSiteProjects
from workbox.storage.delivery_archive import ProjectDeliveryArchive
from workbox.storage.delivery_export import collect_pending_project_names
from workbox.team_delivery.contracts import Account, Snapshot, Stage, Task

ACCOUNT = Account('anonymous-id', '匿名材料', 'material', 'fixture-browser', 'fixture-owner')


@pytest.fixture
def prior(tmp_path):
    service = DesktopService(tmp_path / 'data' / 'local.db')
    title = '匿名设备检查手册'
    old, = service.db.create_capture('匿名', '旧批', [(title, False)])['project_ids']
    service.ensure_workspaces(old)
    root = Path(service.workspaces.get_workspace(old)['path'])
    archived = tmp_path / 'archived'
    archived.mkdir()
    data = b'known local archive\n'
    for folder in (root, archived):
        (folder / 'proof.txt').write_bytes(data)
    manifest = [dict(path='proof.txt', size=len(data), sha256=hashlib.sha256(data).hexdigest())]
    sig = material_archive_signature(manifest)
    ProjectDeliveryArchive(service, service.workspaces)
    with service.db.connect() as c:
        c.execute('INSERT INTO project_delivery_archives(project_id,path,source_root,signature,manifest) '
                  'VALUES(?,?,?,?,?)', (old, str(archived), str(root), sig, json.dumps(manifest)))
        c.execute("UPDATE projects SET status='已交付', delivered_at=? WHERE id=?",
                  ('2026-11-09T12:00:00.000Z', old))
        service.db._append_delivery_event(c, old, 'manual-files', archived, archive_signature=sig)
    task = Task('711', title, ACCOUNT.id, Stage.READY, 'ready-v2', website_verified_revision='ready-v2',
                website_observed_at='2026-12-21T09:00:00.000000+00:00')
    return service, old, task, root, archived


def historical_rows(service, old):
    with service.db.connect() as c:
        return [tuple(map(tuple, c.execute('SELECT * FROM ' + table + (' WHERE id=?' if table=='projects'
            else ' WHERE project_id=?'), (old,)))) for table in ('projects','project_workspaces',
                'delivery_events','project_delivery_archives','original_site_deliveries','local_empty_deliveries')]


@pytest.mark.parametrize('clock', ['2026-12-21T09:00:00.000000+00:00','site-local:2026-12-21 09:00:00'])
def test_new_round_is_independent_repeatable_and_non_submitting(prior, clock):
    s, old, t, work, archive = prior
    t = replace(t, website_observed_at=clock)
    snap = Snapshot(ACCOUNT,(t,))
    s.sync_personal_site_snapshot(snap)
    old_rows, old_report = historical_rows(s, old), s.db.delivery_history()
    token = s.preview_site_rework(old)
    assert s.get_project(old)['website_ready_review'] == 1
    with pytest.raises(ValueError):
        s.create_site_rework(token)
    with pytest.raises(ValueError):
        OriginalSiteProjects(s.db,s.workspaces).preview_delivery_sync(old, ACCOUNT, t)
    new = s.create_site_rework(token, confirmed=True)
    assert new != old and s.create_site_rework(token,confirmed=True) == new
    for _ in range(2):
        s.sync_personal_site_snapshot(snap)
    assert historical_rows(s,old) == old_rows
    assert s.db.delivery_history() == old_report
    assert (archive/'proof.txt').read_bytes() == (work/'proof.txt').read_bytes() == b'known local archive\n'
    fresh = Path(s.workspaces.get_workspace(new)['path'])
    assert fresh != work and not fresh.is_relative_to(work) and list(fresh.iterdir()) == []
    assert project_display_status(s.get_project(old)) == '已交付'
    assert s.get_project(old)['historical_task_id'] == t.id
    assert s.get_project(new)['local_rework_round'] == 2
    assert s.get_project(new)['original_task_id'] == t.id and s.get_project(new)['status'] == '待开发'
    assert {p['id'] for p in s.project_workbench_snapshot(query='#711')['projects']} == {old,new}
    assert [p['id'] for p in s.project_workbench_snapshot(status='待开发')['projects']] == [new]
    assert collect_pending_project_names(s.db)['project_names'] == [t.title]
    assert s.db.count_pending_projects() == 1
    assert OriginalSiteProjects(s.db,s.workspaces).pending(ACCOUNT) == ()
    drop = work.parent / (t.title + '.docx')
    drop.write_bytes(b'anonymous')
    route = s.file_routing(drop, personal_account=ACCOUNT.username)
    assert route.get('requires_choice') and old not in [r['id'] for r in route['candidates']]
    restart = DesktopService(s.db.path)
    restart.sync_personal_site_snapshot(snap)
    assert restart.db.counts()['projects'] == 2


@pytest.mark.parametrize('clock', ['2026-11-09T12:00:00.000000+00:00','site-local:2026-11-09 17:00:00',''])
def test_requires_strictly_later_verified_source(prior,clock):
    s,old,t,_,_ = prior
    s.sync_personal_site_snapshot(Snapshot(ACCOUNT,(replace(t,website_observed_at=clock),)))
    with pytest.raises(ValueError):
        s.preview_site_rework(old)
    assert s.db.counts()['projects'] == 1


def test_changed_session_and_failed_transaction_do_not_create_or_modify(prior):
    s,old,t,work,_ = prior
    snap = Snapshot(ACCOUNT,(t,))
    s.sync_personal_site_snapshot(snap)
    token = s.preview_site_rework(old)
    s.db.observe_ready_snapshot(None)
    with pytest.raises(ValueError):
        s.create_site_rework(token,confirmed=True)
    s.sync_personal_site_snapshot(snap)
    token = s.preview_site_rework(old)
    before = historical_rows(s,old)
    siblings = set(work.parent.iterdir())
    with s.db.connect() as c:
        c.execute("""CREATE TRIGGER fail_rebind BEFORE UPDATE OF project_id ON original_site_bindings
                  BEGIN SELECT RAISE(ABORT,'injected'); END""")
    with pytest.raises(sqlite3.IntegrityError, match='injected'):
        s.create_site_rework(token,confirmed=True)
    assert set(work.parent.iterdir()) == siblings and historical_rows(s,old)==before
    assert s.db.counts()['projects']==1 and s.preview_site_rework(old)==token
