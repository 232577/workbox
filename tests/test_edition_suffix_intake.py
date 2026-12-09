"""Edition labels on numbered source tasks must not change the material identity."""
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import pytest

from test_manual_suffix_intake import batch, material


@pytest.mark.parametrize('ext', ['.docx', '.zip'])
@pytest.mark.parametrize('label', ['修正版', '第2版', '最终版', '2026年12月修正版', 'stacked'])
def test_edition_material_reuses_original(batch, tmp_path, ext, label):
    service, site, owner, tasks = batch
    site.sync(owner, tasks)
    original = site.binding_for_task(owner, tasks[-1])
    if label == 'stacked':
        label = ('操作手册' if ext == '.docx' else '备注') + '_修正版'
    path = material(tmp_path, '工段设备核查系统20_' + label + ext)
    payload = path.read_bytes()
    destinations = []
    with patch('socket.socket.connect', side_effect=AssertionError('unexpected network')) as connect:
        for _ in range(2):
            result = service.receive_path(path, personal_account=owner.username)
            assert not result.get('created_project_ids') and not result.get('intake_choice'), result
            project_id = result['file']['project_id'] if ext == '.docx' else result['project_id']
            assert project_id == original
            stored = Path(result['file']['path'] if ext == '.docx' else result['working_zip_path'])
            assert stored.name == path.name and stored.read_bytes() == path.read_bytes() == payload
            destinations.append(stored)
        connect.assert_not_called()
    assert destinations[0] == destinations[1]
    assert len(service.list_projects()) == 17 and not site.pending(owner)


@pytest.mark.parametrize('ext', ['.docx', '.zip'])
@pytest.mark.parametrize('label', ['企业版', '企业版_最终版'])
def test_literal_edition_precedes_shorter_project(batch, tmp_path, ext, label):
    service, site, owner, tasks = batch
    tasks[-2] = replace(tasks[-2], title='19工段设备核查系统20_企业版')
    site.sync(owner, tasks)
    src = material(tmp_path, '工段设备核查系统20_' + label + ext)
    r = service.receive_path(src, personal_account=owner.username)
    assert not r.get('created_project_ids') and not r.get('intake_choice')
    assert (r['file']['project_id'] if ext == '.docx' else r['project_id']) == site.binding_for_task(owner, tasks[-2])


@pytest.mark.parametrize('ext', ['.docx', '.zip'])
@pytest.mark.parametrize('account', [None, 'other-account'])
def test_unknown_owner_is_never_auto_routed(batch, tmp_path, ext, account):
    service, site, owner, tasks = batch
    site.sync(owner, tasks)
    src = material(tmp_path, '工段设备核查系统20_第2版' + ext)
    r = service.receive_path(src, personal_account=account)
    assert r.get('intake_choice') and not r.get('created_project_ids')
    assert len(service.list_projects()) == 17 and not site.pending(owner)


@pytest.mark.parametrize('ext', ['.docx', '.zip'])
def test_parenthesized_digits_are_part_of_real_title(batch, tmp_path, ext):
    service, site, owner, tasks = batch
    for index, n in [(-2, 1), (-1, 2)]:
        tasks[index] = replace(tasks[index], title=f'{21 + index}检测系统（{n}）')
    site.sync(owner, tasks)
    for task, n in zip(tasks[-2:], (1, 2)):
        src = material(tmp_path, f'检测系统（{n}）_修正版{ext}')
        payload = src.read_bytes()
        r = service.receive_path(src, personal_account=owner.username)
        assert not r.get('intake_choice') and not r.get('created_project_ids')
        assert (r['file']['project_id'] if ext == '.docx' else r['project_id']) == site.binding_for_task(owner, task)
        stored = Path(r['file']['path'] if ext == '.docx' else r['working_zip_path'])
        assert stored.name == src.name and stored.read_bytes() == src.read_bytes() == payload
    src = material(tmp_path, '检测系统_修正版' + ext)
    r = service.receive_path(src, personal_account=owner.username)
    assert r.get('intake_choice') and not r.get('created_project_ids')
    assert len(service.list_projects()) == 17 and not site.pending(owner)


@pytest.mark.parametrize('ext,label', [('.docx', '操作手册'), ('.zip', '备注')])
def test_stacked_material_label_has_two_plausible_base_projects(batch, tmp_path, ext, label):
    service, site, owner, tasks = batch
    base = '工段设备核查系统20'
    tasks[-2] = replace(tasks[-2], title='19' + base + '_' + label)
    site.sync(owner, tasks)
    src = material(tmp_path, base + '_' + label + '_修正版' + ext)
    r = service.receive_path(src, personal_account=owner.username)
    assert r.get('intake_choice') and not r.get('created_project_ids')
    assert {p['id'] for p in r['routing']['candidates']} == {site.binding_for_task(owner, t) for t in tasks[-2:]}
    assert len(service.list_projects()) == 17 and not site.pending(owner)
