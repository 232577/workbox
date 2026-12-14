from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from zipfile import ZipFile
from unittest.mock import patch

import pytest

from workbox.desktop.desktop_service import DesktopService
from workbox.projects.original_site import OriginalSiteProjects
from workbox.team_delivery.contracts import Account, Snapshot, Stage, Task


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


@pytest.mark.parametrize('old_title,new_title,suffix,proven_ordinals', [
    ('匿名巡检系统V1.0', '匿名巡检系统V2.0', '_用户手册.docx', False),
    ('匿名巡检系统V1.0', '匿名巡检系统V2.0', '_代码（Python）.pdf', False),
    ('匿名巡检系统V1.0', '匿名巡检系统V2.0', '_现场附件.zip', False),
    ('匿名巡检系统V1.0', '匿名巡检系统V2.0', ' - final.zip', False),
    ('2匿名巡检系统 V1.0', '2匿名巡检系统 V2.0', '_操作手册(1).docx', True),
    ('匿名巡检系统V1.0（2）', '匿名巡检系统V2.0（2）', '_操作手册(1).docx', False),
])
def test_receive_file_checks_selected_material_stem_after_rename(
        batch, tmp_path, old_title, new_title, suffix, proven_ordinals):
    service, site, owner, tasks = batch
    old = replace(tasks[-1], title=old_title, revision='r1',
                  website_verified_revision='r1', website_observed_at='2026-11-26T05:00:00+00:00')
    new = replace(old, title=new_title, revision='r2',
                  website_verified_revision='r2', website_observed_at='2026-11-26T06:00:00+00:00')
    siblings = [replace(tasks[-2], title='1匿名测温平台'), replace(tasks[-3], title='3匿名轨迹平台')] if proven_ordinals else []
    site.sync(owner, [old, *siblings])
    pid = site.binding_for_task(owner, old)
    site.sync(owner, [new, *siblings])
    assert site.binding_for_task(owner, new) == pid
    row = next(row for row in service.list_projects() if row['id'] == pid)
    assert row['name'] == old_title and row['original_task_title'] == new_title

    path = material(tmp_path, old_title + suffix)
    if path.suffix == '.pdf':
        path.write_bytes(b'%PDF-1.4\n%%EOF\n')
    expected = path.read_bytes()
    options = {'personal_account': owner.username}
    with patch('socket.socket.connect', side_effect=AssertionError('unexpected network connection')) as net:
        with pytest.raises(ValueError, match='文件归属未确定'):
            service.receive_file(path, **options)
        result = service.receive_path(path, **options)
        assert result['intake_choice'] == str(path) and result['routing']['requires_choice']
        assert [candidate['id'] for candidate in result['routing']['candidates']] == [pid]
        assert '版本不同' in result['routing']['basis']
        assert path.read_bytes() == expected and len(service.list_projects()) == 1 + len(siblings)
        workspace = Path(service.workspaces.get_workspace(pid)['path'])
        assert not list(workspace.rglob(path.name)) and not service.get_project(pid)['zips']
        assert service.db.delivery_history()['event_count'] == 0
        receipt = service.receive_file(path, pid, manual=True, **options)
        net.assert_not_called()
    assert receipt.get('project_id', receipt.get('file', {}).get('project_id')) == pid
    saved = Path(receipt['working_zip_path'] if path.suffix == '.zip' else receipt['file']['path'])
    assert saved.name == path.name and saved.read_bytes() == path.read_bytes() == expected
    assert len(service.list_projects()) == 1 + len(siblings) and not site.pending(owner)


@pytest.mark.parametrize('suffix', ['.docx', '.pdf', '.zip'])
def test_receive_file_exact_name_respects_current_account(batch, tmp_path, suffix):
    service, site, owner, tasks = batch
    task = replace(tasks[-1], title='匿名精确巡检平台V1.0')
    site.sync(owner, [task])
    pid = site.binding_for_task(owner, task)
    path = material(tmp_path, task.title + suffix)
    if suffix == '.pdf':
        path.write_bytes(b'%PDF-1.4\n%%EOF\n')
    expected = path.read_bytes()
    workspace = Path(service.workspaces.get_workspace(pid)['path'])
    with patch('socket.socket.connect', side_effect=AssertionError('unexpected network connection')) as net:
        with pytest.raises(ValueError, match='文件归属未确定'):
            service.receive_file(path, personal_account='other-anonymous-account')
        result = service.receive_path(path, personal_account='other-anonymous-account')
        assert result['routing']['requires_choice'] and not result['routing']['candidates']
        assert '账号' in result['routing']['basis']
        assert path.read_bytes() == expected and not list(workspace.rglob(path.name))
        assert not service.get_project(pid)['zips'] and len(service.list_projects()) == 1
        assert service.db.delivery_history()['event_count'] == 0
        same = service.receive_file(path, personal_account=owner.username)
        net.assert_not_called()
    assert same.get('project_id', same.get('file', {}).get('project_id')) == pid
    saved = Path(same['working_zip_path'] if path.suffix == '.zip' else same['file']['path'])
    assert saved.name == path.name and saved.read_bytes() == path.read_bytes() == expected
    assert len(service.list_projects()) == 1 and not site.pending(owner)


@pytest.mark.parametrize('suffix', ['.docx', '.pdf', '.zip'])
def test_receive_file_missing_from_current_account_requires_choice(batch, tmp_path, suffix):
    service, site, owner, tasks = batch
    task = replace(tasks[-1], title='匿名不可用巡检平台V1.0')
    service.sync_personal_site_snapshot(Snapshot(owner, (task,)))
    pid = site.binding_for_task(owner, task)
    assert pid is not None
    service.sync_personal_site_snapshot(Snapshot(owner))
    with service.db.connect() as connection:
        row = connection.execute('SELECT available FROM original_site_active_projects WHERE active_project_id=?',
                                 (pid,)).fetchone()
    assert row is not None and row['available'] == 0

    path = material(tmp_path, task.title + suffix)
    if suffix == '.pdf':
        path.write_bytes(b'%PDF-1.4\n%%EOF\n')
    expected = path.read_bytes()
    workspace = Path(service.workspaces.get_workspace(pid)['path'])
    with patch('socket.socket.connect', side_effect=AssertionError('unexpected network connection')) as net:
        with pytest.raises(ValueError, match='文件归属未确定'):
            service.receive_file(path, personal_account=owner.username)
        review = service.receive_path(path, personal_account=owner.username)
        assert review['routing']['requires_choice'] and '不在当前核实待办' in review['routing']['basis']
        assert [p['id'] for p in review['routing']['candidates']] == [pid]
        assert not list(workspace.rglob(path.name)) and not service.get_project(pid)['zips']
        assert path.read_bytes() == expected and len(service.list_projects()) == 1
        assert service.db.delivery_history()['event_count'] == 0
        # In the offline, local-only drop path a former upstream row is still a local project.
        offline = service.receive_file(path)
        net.assert_not_called()
    assert offline.get('project_id', offline.get('file', {}).get('project_id')) == pid
    saved = Path(offline['working_zip_path'] if suffix == '.zip' else offline['file']['path'])
    assert saved.name == path.name and saved.read_bytes() == path.read_bytes() == expected
    assert len(service.list_projects()) == 1 and not site.pending(owner)


@pytest.mark.parametrize('label,layout', [
    ('匿名批次', '{batch}-{title}'), ('匿名批次', '{title}-{batch}'),
    ('匿名批次', '{batch}-{title} - final'), ('匿名批次', '{title}-{batch} - final'),
    ('匿名批次（第1组）', '{batch}-{title} - final'), ('【匿名批次】', '{title}-{batch}'),
])
@pytest.mark.parametrize('renamed', [False, True])
def test_zip_matches_batch_label_without_discarding_material_version(batch, tmp_path, label, layout, renamed):
    service, site, owner, tasks = batch
    title = '匿名巡检系统V1.0'
    pid, = service.capture_message(title, label)['project_ids']
    old = replace(tasks[-1], title=title, revision='r1',
                  website_verified_revision='r1', website_observed_at='2026-11-26T05:00:00+00:00')
    new = replace(old, title='匿名巡检系统V2.0' if renamed else title, revision='r2',
                  website_verified_revision='r2', website_observed_at='2026-11-26T06:00:00+00:00')
    site.sync(owner, [old])
    assert site.binding_for_task(owner, old) == pid
    site.sync(owner, [new])
    assert site.binding_for_task(owner, new) == pid
    row, = service.list_projects()
    assert (row['name'], row['batch_name'], row['original_task_title']) == (title, label, new.title)
    path = material(tmp_path, layout.format(batch=label, title=title) + '.zip')
    expected = path.read_bytes()
    with patch('socket.socket.connect', side_effect=AssertionError('unexpected network connection')) as net:
        if renamed:
            with pytest.raises(ValueError, match='文件归属未确定'):
                service.receive_file(path, personal_account=owner.username)
            review = service.receive_path(path, personal_account=owner.username)
            assert review['routing']['requires_choice'] and '版本不同' in review['routing']['basis']
            assert [p['id'] for p in review['routing']['candidates']] == [pid]
            workspace = Path(service.workspaces.get_workspace(pid)['path'])
            assert not list(workspace.rglob(path.name)) and not service.get_project(pid)['zips']
            assert not service.db.delivery_history()['event_count']
            assert path.read_bytes() == expected and len(service.list_projects()) == 1
        else:
            receipt = service.receive_file(path, personal_account=owner.username)
            assert receipt['project_id'] == pid and Path(receipt['working_zip_path']).read_bytes() == expected
        net.assert_not_called()
    assert len(service.list_projects()) == 1 and path.read_bytes() == expected and not site.pending(owner)


def test_bound_zip_with_unproven_batch_boundary_requires_choice(batch, tmp_path):
    service, site, owner, tasks = batch
    title = '匿名批次核对V1.0'
    pid, = service.capture_message(title, '匿名批次（第1组）')['project_ids']
    task = replace(tasks[-1], title=title)
    site.sync(owner, [task])
    assert site.binding_for_task(owner, task) == pid
    path = material(tmp_path, '匿名批次第1组-' + title + '.zip')
    original = path.read_bytes()
    with patch('socket.socket.connect', side_effect=AssertionError('unexpected network connection')) as net:
        with pytest.raises(ValueError, match='文件归属未确定'):
            service.receive_file(path, personal_account=owner.username)
        decision = service.receive_path(path, personal_account=owner.username)
        assert decision['routing']['requires_choice'] and '批次' in decision['routing']['basis']
        assert [p['id'] for p in decision['routing']['candidates']] == [pid]
        workspace = Path(service.workspaces.get_workspace(pid)['path'])
        assert not list(workspace.rglob(path.name)) and not service.get_project(pid)['zips']
        assert len(service.list_projects()) == 1 and path.read_bytes() == original
        # The old ZIP comparison remains available when working locally without an upstream identity.
        offline = service.receive_file(path)
        net.assert_not_called()
    assert offline['project_id'] == pid
    assert Path(offline['working_zip_path']).read_bytes() == path.read_bytes() == original
    assert not site.pending(owner)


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


@pytest.mark.parametrize('case', [
    'exact-path', 'exact-file', 'changed-bytes', 'wrong-account', 'no-receipt',
    'never-received', 'archive-has-different-bytes',
])
def test_completed_original_word_redrop_needs_exact_received_and_delivered_bytes(batch, tmp_path, case):
    service, site, owner, tasks = batch
    task = replace(tasks[-1], title='匿名原站重复收件', stage=Stage.WORKING)
    service.sync_personal_site_snapshot(Snapshot(owner, (task,)))
    pid = site.binding_for_task(owner, task)
    assert pid is not None

    source = material(tmp_path, task.title + '.docx')
    original = source.read_bytes()
    workspace = Path(service.workspaces.get_workspace(pid)['path'])
    stored = workspace / source.name
    if case == 'never-received':
        stored.write_bytes(original)
        work_file = None
    else:
        work_file = service.receive_file(source, personal_account=owner.username)['file']
    if case == 'archive-has-different-bytes':
        with ZipFile(stored, 'a') as package:
            package.writestr('anonymous-archive-variation.txt', 'only the altered material was delivered')
    delivered = service.confirm_delivery(pid, confirmed=True)
    event_id = delivered['event_id']
    archive = Path(delivered['archive']['path']) / source.name
    received_for_delivery = stored.read_bytes()
    assert archive.read_bytes() == received_for_delivery
    if case != 'no-receipt':
        assert site.record_receipt(event_id, account_username=owner.username, task_id=task.id,
                                   delivery_id='anonymous-success-receipt')

    service.sync_personal_site_snapshot(Snapshot(owner))
    row, = service.list_projects()
    assert row['id'] == pid and not row['original_task_available']
    assert row['original_account_username'] == owner.username and row['original_task_id'] == task.id
    snapshot = service.db.delivery_events_for_project(pid)
    if case == 'changed-bytes':
        with ZipFile(source, 'a') as package:
            package.writestr('anonymous-variation.txt', 'differs from the delivered material')
    expected = source.read_bytes()
    account = 'different-anonymous-account' if case == 'wrong-account' else owner.username

    with patch('socket.socket.connect', side_effect=AssertionError('unexpected network connection')) as net:
        if case in ('exact-path', 'exact-file'):
            receive = service.receive_path if case == 'exact-path' else service.receive_file
            result = receive(source, personal_account=account)
            assert result.get('duplicate') is True and not result.get('intake_choice'), result
            assert result['file']['id'] == work_file['id'] and not result.get('created_project_ids')
        else:
            review = service.receive_path(source, personal_account=account)
            assert review.get('intake_choice') and review['routing']['requires_choice'], review
            if case == 'wrong-account':
                assert not review['routing']['candidates'] and '账号' in review['routing']['basis']
            else:
                assert [item['id'] for item in review['routing']['candidates']] == [pid]
            with pytest.raises(ValueError, match='文件归属未确定'):
                service.receive_file(source, personal_account=account)
        net.assert_not_called()

    assert source.read_bytes() == expected
    assert archive.read_bytes() == stored.read_bytes() == received_for_delivery
    assert len(service.list_projects()) == 1 and service.get_project(pid)['status'] == '已交付'
    assert service.db.delivery_events_for_project(pid) == snapshot
    with service.db.connect() as connection:
        assert connection.execute('SELECT count(*) FROM work_files').fetchone()[0] == (case != 'never-received')
        assert connection.execute('SELECT count(*) FROM project_delivery_archives').fetchone()[0] == 1
    receipt = site.delivery_for_event(event_id)
    assert (receipt.status == 'completed') is (case != 'no-receipt')
