"""Anonymous WorkBox intake; never modify an existing project's display name."""
from zipfile import ZipFile

import pytest
from test_manual_suffix_intake import batch

from workbox.desktop.desktop_service import DesktopService
from workbox.projects.project_names import explicit_short_label_base


@pytest.fixture
def service(tmp_path):
    return DesktopService(tmp_path / 'data' / 'db')


def card(service, title, batch='batch'):
    return service.db.create_capture(title, batch, [(title, False)])['project_ids'][0]


def source(tmp_path, stem, ext):
    p = tmp_path / (stem + ext)
    if ext == '.zip':
        with ZipFile(p, 'w') as z:
            z.writestr('anonymous.txt', b'fixture')
    else:
        p.write_bytes(b'fixture')
    return p


@pytest.mark.parametrize('tag', ['（简称：巡检）', '( 简称 : 巡检 )', '[简称：巡检]', '【简称：巡检】', '［简称：巡检］'])
@pytest.mark.parametrize('ext,tail', [('.docx', ''), ('.pdf','_操作手册'), ('.zip','_备注'), ('.docx','_修订稿(12)')])
def test_omitted_label_matches_only_full_base(service, tmp_path, tag, ext, tail):
    base = '匿名巡检V2.0（2）'
    pid = card(service, base + tag)
    card(service, '匿名巡检V1.0（2）' + tag)
    r = service.file_routing(source(tmp_path, base + tail, ext))
    assert not r.get('requires_choice')
    assert [x['id'] for x in r['candidates']] == [pid]
    assert service.get_project(pid)['name'] == base + tag


@pytest.mark.parametrize('case', ['plain-and-labelled', 'two-labels', 'archived', 'deleted'])
@pytest.mark.parametrize('ext', ['.docx', '.zip'])
def test_ambiguous_drop_never_creates_or_merges(service, tmp_path, case, ext):
    a = card(service, '匿名巡检[简称：巡检甲]')
    b = card(service, '匿名巡检' + ('【简称：巡检乙】' if case == 'two-labels' else ''), 'other')
    if case == 'archived':
        service.bulk_update_projects([a], archived=True)
    if case == 'deleted':
        service.delete_project(a, confirmed=True)
    p = source(tmp_path, '匿名巡检', ext)
    before = service.db.counts()
    r = service.receive_path(p)
    assert r.get('intake_choice') == str(p)
    assert r['routing']['requires_choice']
    assert {x['id'] for x in r['routing']['candidates']} == ({b} if case in ('archived', 'deleted') else {a,b})
    assert service.db.counts() == before and p.is_file()


@pytest.mark.parametrize('name', ['原名(2)', '原名[巡检]', '原名【简称：  】', '原名(简称：甲]', '原名[简称：甲]V2.0', '原名[简称：甲][简称：乙]'])
def test_malformed_or_unmarked_title_is_not_a_comparison_alias(name):
    assert explicit_short_label_base(name) is None


def test_explicit_full_annotation_selects_registered_title(service, tmp_path):
    card(service, '匿名巡检')
    pid = card(service, '匿名巡检【简称：巡检】')
    p = source(tmp_path, '匿名巡检【简称：巡检】', '.docx')
    r = service.file_routing(p)
    assert not r.get('requires_choice') and [x['id'] for x in r['candidates']] == [pid]


def test_alias_text_not_a_search_key(service, tmp_path):
    card(service, '匿名巡检【简称：临时名】')
    assert service.file_routing(source(tmp_path, '临时名', '.pdf'))['candidates'] == []


@pytest.mark.parametrize('verified', [True, False])
def test_number_and_label_omission_requires_original_batch_proof(tmp_path, batch, verified):
    from dataclasses import replace
    service, site, owner, tasks = batch
    tasks[-1] = replace(tasks[-1], title='20匿名巡检V2.0【简称：巡检】')
    task = tasks[-1]
    site.sync(owner, tasks if verified else [task])
    pid = site.binding_for_task(owner, task)
    src = source(tmp_path, '匿名巡检V2.0_操作手册', '.docx')
    r = service.file_routing(src, personal_account=owner.username)
    assert [row['id'] for row in r['candidates']] == [pid]
    assert bool(r.get('requires_choice')) is (not verified)


def test_bare_counter_on_omitted_label_offers_choice_not_auto_creation(service, tmp_path):
    pid = card(service, '匿名巡检【简称：巡检】')
    p = source(tmp_path, '匿名巡检(2)', '.docx')
    before = service.db.counts()
    result = service.receive_path(p)
    assert result.get('intake_choice') == str(p)
    assert result['routing']['requires_choice']
    assert [row['id'] for row in result['routing']['candidates']] == [pid]
    assert service.db.counts() == before
