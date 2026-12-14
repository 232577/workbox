from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from zipfile import ZipFile
from unittest.mock import patch

import pytest

from workbox.desktop.desktop_service import DesktopService
from workbox.projects.original_site import OriginalSiteProjects
from workbox.team_delivery.contracts import Account, Stage, Task


@pytest.fixture
def batch(tmp_path):
    service = DesktopService(tmp_path / 'data' / 'anonymous.db')
    site = OriginalSiteProjects(service.db, service.workspaces)
    owner = Account('anonymous', 'Anonymous', 'material', 'unused', 'fixture')
    tasks = [Task(str(700 + i), f'{i}工段设备核查系统{i}', owner.id,
                  Stage.COMPLETED if i <= 3 else Stage.READY, 'r1',
                  original_batch_id='fixture-batch') for i in range(1, 21)]
    return service, site, owner, tasks


def material(tmp_path, name):
    path = tmp_path / name
    with ZipFile(path, 'w') as z:
        if path.suffix == '.docx':
            z.writestr('[Content_Types].xml', '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>')
            z.writestr('_rels/.rels', '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="r1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>')
            z.writestr('word/document.xml', f'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>{name}</w:t></w:r></w:p></w:body></w:document>')
        else:
            z.writestr('material.txt', name)
    return path


SUFFIXES = ['_操作手册.docx', '_备注.zip']


@pytest.mark.parametrize('suffix', ['(1).docx', '_操作手册（1）.pdf', '_备注(1).zip', '.pdf', '.zip'])
@pytest.mark.parametrize('new_title,needs_review', [
    ('匿名现场巡检系统V2.0', True),
    ('匿名现场巡检系统 (V1.0)', False),
    ('另一个匿名项目V2.0', False),
])
def test_material_intake_after_active_site_rename(batch, tmp_path, suffix, new_title, needs_review):
    service, site, owner, tasks = batch
    old = replace(tasks[-1], title='匿名现场巡检系统V1.0', revision='r1',
                  website_verified_revision='r1', website_observed_at='2026-11-26T05:00:00+00:00')
    new = replace(old, title=new_title, revision='r2',
                  website_verified_revision='r2', website_observed_at='2026-11-26T06:00:00+00:00')
    site.sync(owner, [old])
    pid = site.binding_for_task(owner, old)
    site.sync(owner, [new])
    assert site.binding_for_task(owner, new) == pid
    row, = service.list_projects()
    assert row['name'] == old.title and row['original_task_title'] == new.title
    path = material(tmp_path, old.title + suffix)
    if path.suffix == '.pdf':
        path.write_bytes(b'%PDF-1.4\n%%EOF\n')
    original = path.read_bytes()
    with patch('socket.socket.connect', side_effect=AssertionError('unexpected network connection')) as net:
        result = service.receive_path(path, personal_account=owner.username)
        if needs_review:
            assert result.get('intake_choice') and result['routing']['requires_choice'], result
            assert '版本不同' in result['routing']['basis']
            assert [candidate['id'] for candidate in result['routing']['candidates']] == [pid]
            assert not result.get('file') and not result.get('created_project_ids')
            # Cancel is the absence of an explicit second call; no materials are registered.
            assert not service.get_project(pid)['zips']
            assert not list(Path(service.workspaces.get_workspace(pid)['path']).rglob(path.name))
            assert [p['id'] for p in service.list_projects()] == [pid]
            result = service.receive_path(path, project_id=pid, manual=True, personal_account=owner.username)
        net.assert_not_called()
    assert not result.get('intake_choice') and not result.get('created_project_ids')
    assert result.get('project_id', result.get('file', {}).get('project_id')) == pid
    saved = Path(result['working_zip_path'] if path.suffix == '.zip' else result['file']['path'])
    assert saved.name == path.name and saved.read_bytes() == path.read_bytes() == original
    assert [p['id'] for p in service.list_projects()] == [pid] and not site.pending(owner)


@pytest.mark.parametrize('suffix', ['.pdf', '.zip'])
def test_plain_versioned_material_keeps_independent_local_identity(batch, tmp_path, suffix):
    service, site, owner, tasks = batch
    title = '匿名独立巡检系统V1.0'
    local, = service.receive_text(title)['project_ids']
    site.sync(owner, [replace(tasks[-1], title='匿名独立巡检系统V2.0')])
    assert len(service.list_projects()) == 2
    path = material(tmp_path, title + suffix)
    if suffix == '.pdf':
        path.write_bytes(b'%PDF-1.4\n%%EOF\n')
    result = service.receive_path(path, personal_account=owner.username)
    assert result.get('project_id', result.get('file', {}).get('project_id')) == local
    assert not result.get('intake_choice') and not site.pending(owner)


def test_explicit_zip_code_is_not_rerouted_by_the_version_of_a_title(batch, tmp_path):
    service, site, owner, tasks = batch
    old = replace(tasks[-1], title='WB-000001_匿名巡检平台V1.0')
    site.sync(owner, [old])
    pid = site.binding_for_task(owner, old)
    assert pid == 1
    new = replace(old, title='WB-000001_匿名巡检平台V2.0', revision='r2',
                  website_verified_revision='r2', website_observed_at='2026-11-26T06:00:00+00:00')
    site.sync(owner, [new])
    assert service.list_projects()[0]['original_task_title'] == new.title
    path = material(tmp_path, old.title + '.zip')
    result = service.receive_path(path, personal_account=owner.username)
    assert not result.get('intake_choice') and result['project_id'] == pid
    assert Path(result['working_zip_path']).read_bytes() == path.read_bytes() and not site.pending(owner)


@pytest.mark.parametrize('first, last, match', [
    ('4、匿名设备统计', '6、匿名抄表平台', False),
    ('4型匿名设备统计', '6、匿名抄表平台', False),
    ('4、匿名设备统计', '7、匿名抄表平台', False),
    ('4匿名设备统计', '6匿名抄表平台', False),
])
def test_first_partial_batch_cannot_prove_glued_ordinal(batch, tmp_path, first, last, match):
    service, site, owner, tasks = batch
    tasks = [replace(t, title=name, stage=Stage.READY) for t, name in
             zip(tasks[:3], [first, '5匿名巡检平台 V1.0', last])]
    site.sync(owner, tasks)
    target = site.binding_for_task(owner, tasks[1])
    path = material(tmp_path, '匿名巡检平台 V1.0_操作手册(1).docx')
    receipt = service.receive_path(path, personal_account=owner.username)
    if match:
        assert receipt.get('file', {}).get('project_id') == target
    else:
        assert receipt.get('intake_choice') and receipt['routing']['requires_choice']
    assert len(service.list_projects()) == 3 and not site.pending(owner)


@pytest.mark.parametrize('suffix', ['_操作手册(1).docx', '_操作手册（1）.pdf', '_备注(1).zip',
                                    '(1).docx', '（1）.pdf', '(1).zip', '.docx', '.pdf', '.zip'])
@pytest.mark.parametrize('partial', [False, True])
def test_numbered_version_and_stacked_material_labels(batch, tmp_path, suffix, partial):
    service, site, owner, tasks = batch
    tasks = [replace(t, stage=Stage.READY, title=f'{i}匿名巡检平台 V{i}.0')
             for i, t in enumerate(tasks[:3], 1)]
    site.sync(owner, tasks)
    target = site.binding_for_task(owner, tasks[1])
    if partial:
        site.sync(owner, [tasks[1]])
        service = DesktopService(tmp_path / 'data' / 'anonymous.db')
    path = material(tmp_path, '匿名巡检平台 V2.0' + suffix)
    if path.suffix == '.pdf':
        path.write_bytes(b'%PDF-1.4\n%%EOF\n')
    content = path.read_bytes()
    for _ in range(2):
        with patch('socket.socket.connect', side_effect=AssertionError('unexpected network connection')) as net:
            receipt = service.receive_path(path, personal_account=owner.username)
        net.assert_not_called()
        assert not receipt.get('created_project_ids') and not receipt.get('intake_choice'), receipt
        assert receipt.get('project_id', receipt.get('file', {}).get('project_id')) == target
        saved = Path(receipt['working_zip_path'] if path.suffix == '.zip' else receipt['file']['path'])
        assert saved != path and saved.name == path.name and saved.read_bytes() == content
    assert len(service.list_projects()) == 3 and not site.pending(owner)
    assert path.read_bytes() == content


@pytest.mark.parametrize('extension', ['docx', 'pdf', 'zip'])
@pytest.mark.parametrize('literal', [False, True])
def test_unversioned_counter_is_secondary_to_literal_title(batch, tmp_path, extension, literal):
    service, site, owner, tasks = batch
    names = ['1设备台账', '2匿名巡检平台', '3匿名巡检平台（1）' if literal else '3设施平台']
    tasks = [replace(t, stage=Stage.READY, title=name) for t, name in zip(tasks, names)]
    site.sync(owner, tasks)
    target = site.binding_for_task(owner, tasks[2 if literal else 1])
    result = service.receive_path(material(tmp_path, '匿名巡检平台(1).' + extension), personal_account=owner.username)
    assert result.get('project_id', result.get('file', {}).get('project_id')) == target, result
    assert len(service.list_projects()) == 3 and not site.pending(owner)


def test_unsorted_numeric_unit_is_not_a_source_list_ordinal(batch, tmp_path):
    service, site, owner, tasks = batch
    names = ['1、匿名项目甲', '3、匿名项目乙', '2毫米精度监控']
    tasks = [replace(t, stage=Stage.READY, title=name) for t, name in zip(tasks, names)]
    site.sync(owner, tasks)
    result = service.receive_path(material(tmp_path, '毫米精度监控_操作手册(1).docx'), personal_account=owner.username)
    assert result.get('intake_choice') and not result.get('file'), result
    assert len(service.list_projects()) == 3 and not site.pending(owner)


@pytest.mark.parametrize('copy_suffix', ['(1)', '（2）', ' (3)'])
def test_wechat_copy_of_versioned_word_uses_exact_project(batch, tmp_path, copy_suffix):
    service, site, owner, tasks = batch
    site.sync(owner, [
        replace(tasks[-2], title='匿名现场巡检系统 V1.0'),
        replace(tasks[-1], title='匿名现场巡检系统 V2.0'),
    ])
    wanted = next(row for row in service.list_projects() if row['name'] == '匿名现场巡检系统 V1.0')
    before = {row['id'] for row in service.list_projects()}
    path = material(tmp_path, '匿名现场巡检系统 V1.0' + copy_suffix + '.docx')
    original = path.read_bytes()
    for _ in range(2):
        result = service.receive_path(path, personal_account=owner.username)
        assert result.get('file', {}).get('project_id') == wanted['id'], result
        assert Path(result['file']['path']).name == path.name
    assert {row['id'] for row in service.list_projects()} == before
    assert path.read_bytes() == original


def test_literal_parenthesized_project_name_still_wins(batch, tmp_path):
    service, site, owner, tasks = batch
    site.sync(owner, [replace(tasks[-2], title='匿名现场巡检系统V1.0'),
                      replace(tasks[-1], title='匿名现场巡检系统V1.0（2）')])
    literal = next(row for row in service.list_projects() if row['name'].endswith('（2）'))
    before = {row['id'] for row in service.list_projects()}
    result = service.receive_path(material(tmp_path, '匿名现场巡检系统V1.0(2).docx'),
                                  personal_account=owner.username)
    assert result.get('file', {}).get('project_id') == literal['id'], result
    assert {row['id'] for row in service.list_projects()} == before


@pytest.mark.parametrize('copy_suffix', ['(1)', ' (1)', '（1）'])
def test_only_terminal_copy_number_is_removed_after_literal_versioned_title(batch, tmp_path, copy_suffix):
    service, site, owner, tasks = batch
    title = '匿名现场巡检系统V1.0'
    numbered_title = title + '（2）'
    site.sync(owner, [replace(tasks[-2], title=title), replace(tasks[-1], title=numbered_title)])
    winner = next(row for row in service.list_projects() if row['name'] == numbered_title)
    before = {row['id'] for row in service.list_projects()}
    path = material(tmp_path, numbered_title + copy_suffix + '.docx')
    result = service.receive_path(path, personal_account=owner.username)
    assert result.get('file', {}).get('project_id') == winner['id'], result
    assert Path(result['file']['path']).name == path.name
    assert {row['id'] for row in service.list_projects()} == before


def test_first_wechat_word_after_confirmed_empty_delivery_can_be_delivered_normally(batch, tmp_path):
    service, site, owner, tasks = batch
    title = '匿名现场巡检系统V1.0'
    site.sync(owner, [replace(tasks[-1], title=title)])
    project_id, = (row['id'] for row in service.list_projects())
    service.confirm_empty_delivery(project_id, confirmed=True)
    service = DesktopService(tmp_path / 'data' / 'anonymous.db')
    assert service.get_project(project_id)['local_empty_delivery']
    path = material(tmp_path, title + '(1).docx')
    result = service.receive_path(path, personal_account=owner.username)
    assert result.get('file', {}).get('project_id') == project_id, result
    assert Path(result['file']['path']).name == path.name
    assert [row['id'] for row in service.list_projects()] == [project_id]
    project = service.get_project(project_id)
    assert project['status'] == '待交付'
    assert not project['local_empty_delivery'] and not project['website_completed']
    assert service.db.delivery_history()['event_count'] == 0
    service.confirm_delivery(project_id, confirmed=True)
    assert service.db.delivery_history()['event_count'] == 1


@pytest.mark.parametrize(
    ('title', 'signed_in', 'should_match'),
    [('1. 匿名现场巡检系统V1.0', True, True),
     ('匿名现场巡检系统V1.0', False, False),
     ('匿名现场巡检系统V2.0', True, False)],
)
def test_versioned_wechat_copy_requires_current_unambiguous_owner_and_version(
        batch, tmp_path, title, signed_in, should_match):
    service, site, owner, tasks = batch
    task = replace(tasks[-1], title=title)
    site.sync(owner, [task])
    before = {row['id'] for row in service.list_projects()}
    source = material(tmp_path, '匿名现场巡检系统V1.0(1).docx')
    account = owner.username if signed_in else 'different-anonymous-account'
    result = service.receive_path(source, personal_account=account)
    if should_match:
        assert result.get('file', {}).get('project_id') == site.binding_for_task(owner, task), result
    else:
        assert result.get('intake_choice') and not result.get('file'), result
    assert {row['id'] for row in service.list_projects()} == before


@pytest.mark.parametrize('suffix', SUFFIXES)
def test_decorated_receive_and_redrag_keep_all_original_ids(batch, tmp_path, suffix):
    service, site, owner, tasks = batch
    site.sync(owner, tasks)
    ids = {p['id'] for p in service.list_projects()}
    assert len(ids) == 17
    for i, task in enumerate(tasks[3:], 4):
        target = site.binding_for_task(owner, task)
        path = material(tmp_path, f'工段设备核查系统{i}' + suffix)
        initial = sha256(path.read_bytes()).digest()
        destinations = []
        for _ in range(2):
            with patch('socket.socket.connect', side_effect=AssertionError('unexpected network connection')) as network:
                r = service.receive_path(path, personal_account=owner.username)
            network.assert_not_called()
            assert not r.get('created_project_ids') and not r.get('intake_choice'), r
            if path.suffix == '.docx':
                assert r['file']['project_id'] == target
                stored = Path(r['file']['path'])
            else:
                assert r['project_id'] == target
                stored = Path(r['working_zip_path'])
            assert stored.name == path.name and stored != path
            assert sha256(stored.read_bytes()).digest() == sha256(path.read_bytes()).digest() == initial
            destinations.append(stored)
        assert destinations[0] == destinations[1]
    assert {p['id'] for p in service.list_projects()} == ids
    assert all(site.binding_for_task(owner, t) is None for t in tasks[:3])
    assert not site.pending(owner)
    assert not list(tmp_path.rglob('个人开工.sqlite'))


@pytest.mark.parametrize('suffix', SUFFIXES)
@pytest.mark.parametrize('case', ['unknown-owner', 'wrong-owner', 'partial-new-revision', 'unavailable', 'same-owner-collision', 'two-owners'])
def test_uncertain_decorated_receive_does_not_create_or_write(batch, tmp_path, suffix, case):
    service, site, owner, tasks = batch
    if case == 'same-owner-collision':
        tasks[-2] = replace(tasks[-2], title='19工段设备核查系统20')
    site.sync(owner, tasks)
    username = owner.username
    if case == 'unknown-owner':
        username = None
    elif case == 'wrong-owner':
        username = 'a-different-account'
    elif case == 'partial-new-revision':
        site.sync(owner, [*tasks[3:-1], replace(tasks[-1], revision='new-revision')])
    elif case == 'unavailable':
        site.sync(owner, tasks[:-1])
    elif case == 'two-owners':
        other = Account('other', 'DifferentAnonymous', 'material', 'unused', 'fixture2')
        # Distinct task IDs and different raw titles, same numberless alias.
        other_tasks = [replace(t, owner_id=other.id, id=str(1000 + i),
                               title=f'{i}不同工段设备系统{i}') for i, t in enumerate(tasks, 1)]
        other_tasks[-2] = replace(other_tasks[-2], title='19工段设备核查系统20')
        site.sync(other, other_tasks)
    before = {p['id']:p['status'] for p in service.list_projects()}
    path = material(tmp_path, '工段设备核查系统20' + suffix)
    result = service.receive_path(path, personal_account=username)
    assert result.get('intake_choice') and result['routing']['requires_choice'], result
    if case == 'same-owner-collision':
        assert {p['id'] for p in result['routing']['candidates']} == {
            site.binding_for_task(owner, t) for t in tasks[-2:]}
    assert {p['id']:p['status'] for p in service.list_projects()} == before
    assert not site.pending(owner)


@pytest.mark.parametrize('suffix', SUFFIXES)
@pytest.mark.parametrize('numbered_literal', [False, True])
def test_literal_project_name_precedes_interpreting_suffix(batch, tmp_path, suffix, numbered_literal):
    service, site, owner, tasks = batch
    literal = '工段设备核查系统20' + Path('x' + suffix).stem[1:]
    if numbered_literal:
        tasks[-2] = replace(tasks[-2], title='19' + literal)
        winner = tasks[-2]
    else:
        winner = replace(tasks[-2], title=literal, original_batch_id='other-batch', id='901')
        tasks.append(winner)
    site.sync(owner, tasks)
    ids = {p['id'] for p in service.list_projects()}
    r = service.receive_path(material(tmp_path, literal + Path(suffix).suffix), personal_account=owner.username)
    target = r.get('project_id') if suffix.endswith('.zip') else r.get('file', {}).get('project_id')
    assert not r.get('intake_choice') and target == site.binding_for_task(owner, winner), r
    assert {p['id'] for p in service.list_projects()} == ids
    assert not site.pending(owner)


@pytest.mark.parametrize('suffix', SUFFIXES)
def test_significant_parenthesized_suffixes_do_not_collapse(batch, tmp_path, suffix):
    service, site, owner, tasks = batch
    name = '自动标注检测系统'
    tasks[-2] = replace(tasks[-2], title='19' + name + '（1）')
    tasks[-1] = replace(tasks[-1], title='20' + name + '（2）')
    site.sync(owner, tasks)
    ids = {p['id'] for p in service.list_projects()}
    targets = [site.binding_for_task(owner, t) for t in tasks[-2:]]
    assert len(set(targets)) == 2 and None not in targets
    for n, target in enumerate(targets, 1):
        path = material(tmp_path, f'{name}（{n}）' + suffix)
        r = service.receive_path(path, personal_account=owner.username)
        assert (r.get('project_id') if path.suffix == '.zip' else r.get('file', {}).get('project_id')) == target, r
        assert not r.get('intake_choice') and not r.get('created_project_ids')
    r = service.receive_path(material(tmp_path, name + suffix), personal_account=owner.username)
    assert r.get('intake_choice') and r['routing']['requires_choice'], r
    assert {p['id'] for p in service.list_projects()} == ids
    assert not site.pending(owner)
