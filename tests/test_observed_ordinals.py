"""Anonymous desktop-service regressions for ordinals backed by same-owner observations."""
from dataclasses import replace

import pytest

from workbox.desktop.desktop_service import DesktopService
from workbox.projects.original_site import OriginalSiteProjects
from workbox.team_delivery.contracts import Account, Stage, Task


@pytest.fixture
def sample(tmp_path):
    owner = Account('anonymous', 'Anonymous', 'material', 'unused', 'fixture')
    service = DesktopService(tmp_path / 'data' / 'anonymous.db')
    site = OriginalSiteProjects(service.db, service.workspaces)
    tasks = [Task(str(700 + i), f'{i}工段设备核查系统{i}', owner.id,
                  Stage.COMPLETED if i <= 3 else Stage.READY, 'r1',
                  original_batch_id='fixture-batch') for i in range(1, 21)]
    return service, site, owner, tasks


def card(service, project_id):
    return next(p for p in service.project_workbench_snapshot()['projects'] if p['id'] == project_id)


def test_history_proves_alias_without_importing_history_or_starting_work(sample, tmp_path):
    service, site, owner, tasks = sample
    site.sync(owner, tasks)
    assert len(service.list_projects()) == 17
    assert all(site.binding_for_task(owner, t) is None for t in tasks[:3])
    assert all(p['status'] == '待开发' for p in service.list_projects())
    assert not site.pending(owner)
    target = site.binding_for_task(owner, tasks[-1])
    project = card(service, target)
    assert project['name'] == tasks[-1].title
    plain = '工段设备核查系统20'
    assert project.get('copy_name') == plain
    for ext in ('docx', 'zip'):
        material = tmp_path / f'{plain}.{ext}'
        material.touch()
        route = service.file_routing(material, personal_account=owner.username)
        assert not route['requires_choice']
        assert [p['id'] for p in route['candidates']] == [target]
    assert not site.pending(owner)


@pytest.mark.parametrize('changed', ['partial', 'batch', 'source-name'])
def test_recheck_does_not_use_obsolete_ordinal_evidence(sample, changed):
    service, site, owner, tasks = sample
    site.sync(owner, tasks)
    target = site.binding_for_task(owner, tasks[-1])
    assert card(service, target).get('copy_name') == '工段设备核查系统20'
    if changed == 'partial':
        observed = tasks[3:]
    elif changed == 'batch':
        observed = [*tasks[:-1], replace(tasks[-1], original_batch_id='new-group')]
    else:
        observed = [*tasks[:-1], replace(tasks[-1], title='20型工段设备核查系统')]
    site.sync(owner, observed)
    assert 'copy_name' not in card(service, target)
    assert not site.pending(owner)


def test_manual_local_rename_wins_over_confirmed_source_alias(sample):
    service, site, owner, tasks = sample
    site.sync(owner, tasks)
    target = site.binding_for_task(owner, tasks[-1])
    service.rename_project(target, '人工修订设备核查系统')
    site.sync(owner, tasks)
    project = card(service, target)
    assert project['name'] == '人工修订设备核查系统'
    assert 'copy_name' not in project
    assert not site.pending(owner)


def test_history_does_not_turn_model_identifiers_into_ordinals(sample):
    service, site, owner, tasks = sample
    tasks = [replace(t, title=f'{i}型工段设备核查系统') for i, t in enumerate(tasks, 1)]
    site.sync(owner, tasks)
    board = service.project_workbench_snapshot()['projects']
    assert len(board) == 17
    assert all('copy_name' not in p for p in board)
    assert not site.pending(owner)

def test_real_docx_and_zip_intake_preserve_identity_and_bytes(sample, tmp_path):
    from zipfile import ZipFile
    from pathlib import Path

    service, site, owner, tasks = sample
    site.sync(owner, tasks)
    target = site.binding_for_task(owner, tasks[-1])
    plain = '工段设备核查系统20'
    word, archive = (tmp_path / (plain + ext) for ext in ('.docx', '.zip'))
    # Minimal OPC WordprocessingML package; no new product/test dependency.
    with ZipFile(word, 'w') as doc:
        doc.writestr('[Content_Types].xml', '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>')
        doc.writestr('_rels/.rels', '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="r1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>')
        doc.writestr('word/document.xml', '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>Synthetic content</w:t></w:r></w:p></w:body></w:document>')
    with ZipFile(archive, 'w') as writer:
        writer.writestr('document.txt', 'Synthetic content')
    for path in (word, archive):
        before = path.read_bytes()
        receipt = service.receive_path(path, personal_account=owner.username)
        assert not receipt.get('intake_choice') and not receipt.get('created_project_ids')
        assert path.read_bytes() == before
        if path == word:
            assert receipt['file']['project_id'] == target
            stored = Path(receipt['file']['path'])
        else:
            assert receipt['project_id'] == target
            stored = Path(receipt['working_zip_path'])
        assert stored != path and stored.name == path.name and stored.read_bytes() == before
        assert site.binding_for_task(owner, tasks[-1]) == target
    assert len(service.list_projects()) == 17
    assert not site.pending(owner)
    assert not list(tmp_path.rglob('个人开工.sqlite'))


def test_legacy_database_migrates_before_observing_full_batch(sample, tmp_path):
    import sqlite3

    service, site, owner, tasks = sample
    site.sync(owner, tasks[3:])
    target = site.binding_for_task(owner, tasks[-1])
    db_file = tmp_path / 'data' / 'anonymous.db'
    with sqlite3.connect(db_file) as conn:
        conn.execute('ALTER TABLE original_site_bindings DROP COLUMN source_copy_alias')
    service = DesktopService(db_file)
    site = OriginalSiteProjects(service.db, service.workspaces)
    assert 'copy_name' not in card(service, target)
    assert site.binding_for_task(owner, tasks[-1]) == target
    site.sync(owner, tasks)
    assert card(service, target)['copy_name'] == '工段设备核查系统20'
    assert len(service.list_projects()) == 17


def test_other_owner_history_cannot_complete_this_owners_batch(sample):
    service, site, owner, tasks = sample
    other = Account('other', 'DifferentAnonymous', 'material', 'unused', 'fixture2')
    site.sync(other, [replace(t, owner_id=other.id) for t in tasks[:3]])
    site.sync(owner, tasks[3:])
    target = site.binding_for_task(owner, tasks[-1])
    assert 'copy_name' not in card(service, target)
    assert len(service.list_projects()) == 17
