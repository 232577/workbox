"""Candidate-only numeric-leading titles. Fixtures contain no production data."""
from dataclasses import replace
from zipfile import ZipFile

import pytest

from workbox.desktop.desktop_service import DesktopService
from workbox.projects.original_site import OriginalSiteProjects
from workbox.team_delivery.contracts import Account, Snapshot, Stage, Task
from workbox.team_delivery.personal_matching import matching_personal_word_tasks, personal_word_route


TITLE = '24通道温控软件'
OWNER = Account('fixture', 'Example', 'material', 'test', 'owner')


def packet():
    return tuple(Task(str(i), title, OWNER.id, Stage.READY, 'one', original_batch_id='A')
                 for i, title in enumerate(('1.甲方检索软件', '2.乙方检索软件', '3.' + TITLE), 1))


def setup_service(tmp_path, tasks):
    service = DesktopService(tmp_path / 'data' / 'isolated.db')
    site = OriginalSiteProjects(service.db, service.workspaces)
    site.sync(OWNER, tasks)
    return service, site


def material(tmp_path, name):
    path = tmp_path / name
    with ZipFile(path, 'w') as z:
        z.writestr('word/document.xml' if name.endswith('.docx') else 'payload.txt', 'synthetic')
    return path


@pytest.mark.parametrize('suffix', ['.docx', '_操作手册.docx', '_操作手册(1).docx', '.zip', '_备注.zip', '(1).docx', '（2）.zip'])
@pytest.mark.parametrize('collision', [True, False])
def test_numbered_numeric_title_always_stops_before_writing(tmp_path, suffix, collision):
    tasks = packet()
    # History is valid batch evidence even if a completed peer was never imported locally.
    tasks = (replace(tasks[0], stage=Stage.COMPLETED), *tasks[1:])
    service, site = setup_service(tmp_path, tasks)
    active = site.binding_for_task(OWNER, tasks[-1])
    other = service.db.create_capture(TITLE, 'local', [(TITLE, False)])['project_ids'][0] if collision else None
    path = material(tmp_path, TITLE + suffix)
    count = len(service.list_projects())
    route = service.direct_file_routing(path, personal_account=OWNER.username)
    assert set(r['id'] for r in route['candidates']) == ({active, other} if collision else {active})
    assert route['requires_choice']
    result = service.receive_path(path, personal_account=OWNER.username)
    assert result['intake_choice'] == str(path) and result['routing']['requires_choice']
    assert len(service.list_projects()) == count
    with service.db.connect() as conn:
        for table in ('work_files', 'zips', 'delivery_events', 'original_site_deliveries'):
            assert conn.execute('SELECT COUNT(*) FROM ' + table).fetchone()[0] == 0
    assert 'copy_name' not in next(r for r in service.list_projects() if r['id'] == active)
    assert site.binding_for_task(OWNER, tasks[-1]) == active


def test_preserve_literal_decimal_and_distinct_version(tmp_path):
    tasks = packet()
    service, site = setup_service(tmp_path, tasks)
    pid = site.binding_for_task(OWNER, tasks[-1])
    def route(base):
        return service.direct_file_routing(material(tmp_path, base + '.docx'), personal_account=OWNER.username)
    exact = route(tasks[-1].title)
    assert [p['id'] for p in exact['candidates']] == [pid] and not exact.get('requires_choice')
    assert pid not in [p['id'] for p in route(TITLE + 'V2.0')['candidates']]
    lone = replace(tasks[-1], original_batch_id='elsewhere')
    site.sync(OWNER, [*tasks[:2], lone])
    assert route(TITLE)['requires_choice']  # weak review even alone; never infer identity


def test_personal_competing_original_tasks_do_not_lose_weaker_candidate():
    ts = packet()
    plain = replace(ts[-1], id='4', title=TITLE, original_batch_id='B')
    snap = Snapshot(OWNER, (*ts, plain))
    assert matching_personal_word_tasks(TITLE + '.docx', snap) == (plain,)
    assert {t.id for t in personal_word_route(TITLE + '.docx', snap)[0]} == {'3', '4'}
    assert personal_word_route(ts[-1].title + '.docx', snap) == ((ts[-1],), False)
    # A true decimal is never a confirmed alias, not even when it raises a review hint.
    partial = Snapshot(OWNER, (ts[-1],))
    assert not matching_personal_word_tasks(TITLE + '.docx', partial)
    assert personal_word_route(TITLE + '.docx', partial) == ((ts[-1],), True)
    split = (ts[0], replace(ts[1], original_batch_id='B'), ts[2])
    assert personal_word_route(TITLE + '.docx', Snapshot(OWNER, split)) == ((ts[-1],), True)


@pytest.mark.parametrize('suffix', [
    '.txt', '_用户手册.docx', '_正式版.docx', '_代码.txt', '_代码(C++).docx',
    '_代码(C#+Python).pdf', '.pdf', '_最终版.zip', ' (2).docx', '_备注.xlsx'])
def test_direct_uses_existing_full_material_rules(tmp_path, suffix):
    tasks = packet()
    s, site = setup_service(tmp_path, tasks[-1:])
    aid = site.binding_for_task(OWNER, tasks[-1])
    lid = s.db.create_capture(TITLE, 'local', [(TITLE, False)])['project_ids'][0]
    f = material(tmp_path, TITLE + suffix)
    for who, ids in [(OWNER.username, {aid, lid}), ('other', {lid}), (None, set())]:
        result = s.receive_path(f, personal_account=who)['routing']
        assert result['number_review'] and result['requires_choice']
        assert {r['id'] for r in result['candidates']} == ids
        if who != OWNER.username:
            assert tasks[-1].title not in str(result) and 'fixture' not in str(result)
    with s.db.connect() as c:
        for tab in ('work_files', 'zips', 'original_site_deliveries', 'delivery_events'):
            assert c.execute('SELECT COUNT(*) FROM ' + tab).fetchone()[0] == 0


def test_fullwidth_partials_several_decimal_ids_and_revocation(tmp_path):
    from workbox.team_delivery.personal_matching import personal_word_route
    ts = packet()
    a = replace(ts[-1], title='３．２４通道温控软件')
    b = replace(a, id='4', title='4.12通道采集软件')
    c = replace(a, id='5', title=TITLE, original_batch_id='B')
    s, site = setup_service(tmp_path, (*ts[:2], a, b, c))
    path = material(tmp_path, TITLE + '_用户手册.docx')
    left, right = site.binding_for_task(OWNER, a), site.binding_for_task(OWNER, c)
    for items in [(*ts[:2], a,b,c),(a,c),(a,)]:
        site.sync(OWNER, items)
        result = s.receive_path(path, personal_account=OWNER.username)['routing']
        assert {r['id'] for r in result['candidates']} == ({left,right} if c in items else {left})
        personal, weak = personal_word_route(path.name, Snapshot(OWNER, items))
        assert weak and {t.id for t in personal} == ({a.id,c.id} if c in items else {a.id})
    site.sync(OWNER, (c,))
    assert not s.direct_file_routing(path, personal_account=OWNER.username).get('number_review')
    assert personal_word_route(path.name, Snapshot(OWNER, (c,)))[1] is False


@pytest.mark.parametrize('variant', ['current','switch-before','switch-after','unbound','unbound-partial'])
def test_real_qt_drop_controller_and_personal_gate(tmp_path, variant):
    from types import SimpleNamespace
    from threading import Event
    from PySide6.QtCore import QMimeData,QPoint,QPointF,Qt,QUrl
    from PySide6.QtGui import QDragEnterEvent,QDropEvent
    from PySide6.QtWidgets import QApplication
    from workbox.desktop.desktop_controller import FloatingController
    from workbox.desktop.floating import FloatingBall
    from workbox.desktop.personal_site_workspace import PersonalSiteWorkspace

    ts = packet()
    a = ts[-1]
    c = replace(a,id='4',title=TITLE,original_batch_id='B')
    current = (a,c) if variant.endswith('partial') else (*ts,c)
    s, site = setup_service(tmp_path, current)
    path = material(tmp_path, TITLE + '_用户手册.docx')
    snap, generation = Snapshot(OWNER, current), Event()
    notices, queued = [], []
    queue = lambda title, job, **_: queued.append(job)
    d = SimpleNamespace(quitting=False,closed=False,busy=False,errors=[],queue=[],service=s,
                        notify=notices.append,enqueue=queue)
    personal = SimpleNamespace(desktop=d, site=SimpleNamespace(current_personal_snapshot=lambda:snap),
        _unlinked=(c,) if variant.startswith('unbound') else (), _imported=snap,
        _superseded=generation, _message=lambda title,msg:notices.append(msg))
    personal.review_scope=lambda:None
    personal.intake_generation=lambda:PersonalSiteWorkspace.intake_generation(personal)
    personal.intake_account=lambda:PersonalSiteWorkspace.intake_account(personal)
    personal.resolve_dropped_file=lambda p:PersonalSiteWorkspace.resolve_dropped_file(personal,p)
    d.personal_site=personal
    app=QApplication.instance() or QApplication([])
    ball=FloatingBall()
    try:
        ball.intake.connect(lambda payload:FloatingController.receive(d,payload))
        mime=QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(path))])
        e=QDragEnterEvent(QPoint(10,10), Qt.CopyAction|Qt.MoveAction,mime,Qt.LeftButton,Qt.NoModifier)
        app.sendEvent(ball,e)
        event=QDropEvent(QPointF(10,10), Qt.CopyAction|Qt.MoveAction,mime,Qt.LeftButton,Qt.NoModifier)
        app.sendEvent(ball,event)
        assert e.isAccepted() and event.isAccepted() and event.dropAction()==Qt.CopyAction
        if variant.startswith('unbound'):
            assert not queued and len(notices)==1 and '#3' in notices[0] and '#4' in notices[0]
        else:
            assert len(queued)==1
            if variant=='switch-before':
                generation.set()
                with pytest.raises(ValueError, match='账号或待办已变化'):
                    queued.pop()()
            else:
                result=queued.pop()()
                assert result['routing']['number_review']
                if variant=='switch-after':
                    generation.set()
                FloatingController._resolve_intake_choices(d,result)
                assert len(notices)==1 and '未收录' in notices[0]
                assert '原站 #3' not in notices[0]  # missing live proof: do not expose stale rows
            assert not queued
    finally:
        ball.close()
    with s.db.connect() as conn:
        assert conn.execute('SELECT COUNT(*) FROM work_files').fetchone()[0] == 0
        assert conn.execute('SELECT COUNT(*) FROM zips').fetchone()[0] == 0
    assert path.exists()


def test_personal_slot_refuses_single_weak_without_emitting(tmp_path):
    from types import SimpleNamespace
    from workbox.team_delivery.application import IntakeController
    from workbox.team_delivery.contracts import Outcome
    results=[]
    snapshot=Snapshot(OWNER,(packet()[-1],))
    def unexpected(*_):
        pytest.fail('a review-only numeric title must not queue or emit an assigned task')
    stub=SimpleNamespace(_show_result=results.append, _choose_project=unexpected,
                         personal_file_requested=SimpleNamespace(emit=unexpected))
    for task_id in [None,packet()[-1].id]:
        IntakeController._request_personal_file(stub,TITLE+'.docx',task_id,snapshot)
    assert all(r.outcome is Outcome.BLOCKED and '#3' in r.message for r in results) and len(results)==2
