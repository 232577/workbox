"""Authenticated folder boundaries: real directory scans, SQLite and Qt routes.
No fake successful Windows copy is used. Actual native success tests are gated.
"""
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
import os
import pytest
from workbox.desktop.desktop_service import DesktopService
from workbox.projects.original_site import OriginalSiteProjects
from workbox.storage.folder_intake import FolderIntake
from workbox.storage.ordinal_confirmation import ReviewGeneration, ReceiptGuard
from workbox.team_delivery.contracts import Account, Task, Snapshot, Stage

A=Account('actor-a','Anonymous A','material','sess-a','anonymous-a')
B=Account('actor-b','Anonymous B','material','sess-b','anonymous-b')
TA=Task('401','匿名甲检索系统',A.id,Stage.READY,'r1',original_batch_id='X')
TB=Task('402','匿名乙导航系统',B.id,Stage.READY,'r1',original_batch_id='Y')


def fixture(tmp_path):
    svc=DesktopService(tmp_path/'data'/'anonymous.db')
    site=OriginalSiteProjects(svc.db,svc.workspaces)
    site.sync(A,(TA,)); site.sync(B,(TB,))
    ids=(site.binding_for_task(A,TA),site.binding_for_task(B,TB))
    assert ids[0]!=ids[1]
    return svc,site,ids


def observe(svc,account=A,task=TA):
    gen=ReviewGeneration()
    snap=Snapshot(account,(task,))
    svc.observe_personal_folder_context(snap,gen)
    return snap,gen


def folder(tmp_path,title,members=('readme.txt',)):
    p=tmp_path/'anonymous-source'/title
    for member in members:
        f=p/member;f.parent.mkdir(parents=True,exist_ok=True);f.write_bytes(b'anonymous ordinary fixture')
    return p


def counts(svc):
    with svc.db.connect() as c:
        return [c.execute('SELECT COUNT(*) FROM '+t).fetchone()[0]
                for t in ('work_files','zips','delivery_events','original_site_deliveries')]


def assert_no_leak(result,other):
    assert result['personal_folder'] and not result['project_ids'] and not result['created_project_ids']
    assert not any(row.get('candidate_ids') or row.get('retry_path') or row.get('project_id')
                   for row in result['items'])
    # The user-supplied source path may naturally contain the folder name;
    # do not expose DB names/IDs in any other response field.
    assert all(other not in row.get('message','') and other not in row.get('basis','')
               for row in result['items'])


@pytest.mark.parametrize('case',['foreign-root','foreign-manual','mixed-nested','missing-account','missing-scope',
                                 'wrong-generation','unknown','unknown-manual','zip','weak-name'])
def test_personal_directory_deny_foreign_and_uncertain_before_any_copy(tmp_path,case,monkeypatch):
    svc,site,ids=fixture(tmp_path)
    scope=observe(svc); snap,gen=scope
    title=TA.title; members=('readme.txt',); account=A.username; manual=None
    kwargs=dict(personal_account=account,folder_scope=scope,folder_generation=gen)
    if case=='foreign-root':title=TB.title
    elif case=='foreign-manual':title=TB.title;manual=ids[1]
    elif case=='mixed-nested':members=(TB.title+'/readme.txt','own.txt')
    elif case=='missing-account':kwargs.pop('personal_account')
    elif case=='missing-scope':kwargs.pop('folder_scope')
    elif case=='wrong-generation':kwargs['folder_generation']=ReviewGeneration()
    elif case=='unknown':title='匿名未建项目'
    elif case=='unknown-manual':title='匿名未建项目';manual=ids[0]
    elif case=='zip':members=('safe.txt','other.zip')
    elif case=='weak-name':
        weird=replace(TB,id='403',title='3.24通道温控软件',revision='r2')
        site.sync(B,(TB,weird,))
        assert site.binding_for_task(B,weird)
        title='24通道温控软件'
    p=folder(tmp_path,title,members)
    before={f:f.read_bytes() for f in p.rglob('*') if f.is_file()}
    class UnexpectedCopy(BaseException):pass
    def forbidden(*_a,**_kw):raise UnexpectedCopy('actual copy or auto-provision not allowed')
    monkeypatch.setattr(svc.workspaces,'import_file',forbidden)
    monkeypatch.setattr(svc,'_capture_file_projects',forbidden)
    monkeypatch.setattr(svc,'_project_zip_copy',forbidden)
    result=svc.receive_path(p,manual,manual=True if manual else None,**kwargs)
    assert_no_leak(result,TB.title)
    assert not result['copied'] and result['needs_choice']>=1
    assert all(f.read_bytes()==b for f,b in before.items())
    assert counts(svc)==[0,0,0,0]
    for pid in ids:assert not list(Path(svc.workspaces.get_workspace(pid)['path']).iterdir())


@pytest.mark.parametrize('account,task,which',[(A,TA,0),(B,TB,1)])
@pytest.mark.parametrize('nested',[False,True])
def test_verified_same_owner_reaches_G_real_receipt_guard_before_copy(tmp_path,monkeypatch,account,task,which,nested):
    svc,site,ids=fixture(tmp_path)
    scope=observe(svc,account,task);gen=scope[1]
    p=folder(tmp_path,task.title,('既有子目录/readme.txt',) if nested else ('readme.txt',))
    workspace=Path(svc.workspaces.get_workspace(ids[which])['path'])
    if nested:(workspace/'既有子目录').mkdir()
    reached=[]
    class BeforeCopy(BaseException):pass
    def at_actual_copy_boundary(source,pid,**kw):
        guard=kw['review_guard']
        assert isinstance(guard,ReceiptGuard)
        assert guard.choice.project_id==pid==ids[which]
        assert guard.choice.account==account and guard.choice.task==task and guard.choice.generation is gen
        with svc.db.connect() as conn:guard.validate(conn)
        assert guard.choice.target==workspace/(Path('既有子目录/readme.txt') if nested else Path('readme.txt'))
        reached.append(pid);raise BeforeCopy
    monkeypatch.setattr(svc.workspaces,'import_file',at_actual_copy_boundary)
    with pytest.raises(BeforeCopy):
        svc.receive_path(p,personal_account=account.username,folder_scope=scope,folder_generation=gen)
    assert reached==[ids[which]] and counts(svc)==[0,0,0,0]


def test_body_of_group_preflight_and_existing_material_veto(tmp_path,monkeypatch):
    svc,site,ids=fixture(tmp_path); scope=observe(svc); gen=scope[1]
    p=folder(tmp_path,TA.title,('one.txt','two.txt'))
    w=Path(svc.workspaces.get_workspace(ids[0])['path'])
    old=w/'two.txt';old.write_bytes(b'preserve existing')
    class Forbidden(BaseException):pass
    monkeypatch.setattr(svc.workspaces,'import_file',lambda *_a,**_kw:(_ for _ in ()).throw(Forbidden()))
    out=svc.receive_path(p,personal_account=A.username,folder_scope=scope,folder_generation=gen)
    assert out['personal_folder'] and out['copied']==0 and out['needs_choice']>=1
    assert old.read_bytes()==b'preserve existing' and not (w/'one.txt').exists() and counts(svc)==[0,0,0,0]


@pytest.mark.parametrize('entry',['receive_item','receive_items','service_retry'])
@pytest.mark.parametrize('passed_none',[True,False])
def test_retry_cannot_drop_active_account_scope(tmp_path,monkeypatch,entry,passed_none):
    svc,site,ids=fixture(tmp_path);scope=observe(svc);gen=scope[1]
    p=folder(tmp_path,TB.title)
    f=p/'readme.txt';item=dict(source_path=str(f),root_path=str(p),relative_path=f.name,source_relative_path=f.name)
    class Forbidden(BaseException):pass
    monkeypatch.setattr(svc.workspaces,'import_file',lambda *_a,**_kw:(_ for _ in ()).throw(Forbidden()))
    kw={} if passed_none else dict(personal_account=A.username,folder_scope=scope,folder_generation=gen)
    intake=FolderIntake(svc)
    if entry=='receive_item':result=intake.receive_item(item,ids[1],**kw)
    elif entry=='receive_items':result=intake.receive_items([item],ids[1],**kw)
    else:result=svc.receive_path(p,ids[1],manual=True,folder_items=[item],**kw)
    assert_no_leak(result,TB.title);assert counts(svc)==[0,0,0,0]


def test_revoked_before_queued_folder_service_call_keeps_all_materials(tmp_path,monkeypatch):
    svc,site,ids=fixture(tmp_path);scope=observe(svc)
    p=folder(tmp_path,TA.title)
    scope[1].set();observe(svc,B,TB)
    class Forbidden(BaseException):pass
    monkeypatch.setattr(svc.workspaces,'import_file',lambda *_a,**_kw:(_ for _ in ()).throw(Forbidden()))
    result=svc.receive_path(p,personal_account=A.username,folder_scope=scope,folder_generation=scope[1])
    assert_no_leak(result,TB.title);assert counts(svc)==[0,0,0,0]


def test_signed_out_legacy_directory_and_manual_retry_still_reach_original_boundary(tmp_path,monkeypatch):
    svc,site,ids=fixture(tmp_path)
    gen=ReviewGeneration();svc.observe_personal_folder_context(None,gen)
    p=folder(tmp_path,TB.title);f=p/'readme.txt'
    reached=[]
    class BeforeCopy(BaseException):pass
    def legacy(src,pid,**kw):
        assert pid==ids[1] and 'review_guard' not in kw
        reached.append(pid);raise BeforeCopy()
    monkeypatch.setattr(svc.workspaces,'import_file',legacy)
    with pytest.raises(BeforeCopy):svc.receive_path(p,folder_generation=gen)
    item=dict(source_path=str(f),root_path=str(p),relative_path=f.name,source_relative_path=f.name)
    with pytest.raises(BeforeCopy):svc.receive_path(p,ids[1],manual=True,folder_items=[item],folder_generation=gen)
    assert reached==[ids[1],ids[1]] and counts(svc)==[0,0,0,0]


def test_actual_Qt_folder_drop_and_HOLD_never_invoke_global_chooser(tmp_path):
    from PySide6.QtCore import QMimeData,QPoint,QPointF,Qt,QUrl
    from PySide6.QtGui import QDragEnterEvent,QDropEvent
    from PySide6.QtWidgets import QApplication
    from workbox.desktop.desktop_controller import FloatingController
    from workbox.desktop.floating import FloatingBall
    svc,site,ids=fixture(tmp_path);scope=observe(svc);gen=scope[1]
    p=folder(tmp_path,TB.title)
    app=QApplication.instance() or QApplication([])
    orb=FloatingBall();jobs=[];notices=[]
    def forbidden(*a,**kw):pytest.fail('global chooser or material write must not execute')
    personal=SimpleNamespace(resolve_dropped_file=lambda p: False,intake_account=lambda:A.username,
        intake_generation=lambda:gen,review_scope=lambda:scope)
    d=SimpleNamespace(quitting=False,closed=False,busy=False,errors=[],queue=[],service=svc,
        personal_site=personal,enqueue=lambda title,op,**kw:jobs.append(op),notify=notices.append,
        panel=SimpleNamespace(choose_file_project=forbidden,choose_reviewed_file_project=forbidden))
    try:
        orb.intake.connect(lambda payload:FloatingController.receive(d,payload))
        mime=QMimeData();mime.setUrls([QUrl.fromLocalFile(str(p))])
        enter=QDragEnterEvent(QPoint(10,10),Qt.CopyAction|Qt.MoveAction,mime,Qt.LeftButton,Qt.NoModifier)
        app.sendEvent(orb,enter)
        drop=QDropEvent(QPointF(10,10),Qt.CopyAction|Qt.MoveAction,mime,Qt.LeftButton,Qt.NoModifier)
        app.sendEvent(orb,drop)
        assert enter.isAccepted() and drop.isAccepted() and len(jobs)==1
        result=jobs.pop()()
        assert_no_leak(result,TB.title)
        FloatingController._resolve_intake_choices(d,result)
        assert not jobs and counts(svc)==[0,0,0,0]
        # Even a forged previously-returned legacy retry cannot reopen a global
        # chooser while actual personal context is active.
        old=dict(kind='folder_result',needs_choice=1,items=[dict(status='needs_choice',
            retry_path=str(p/'readme.txt'),candidate_ids=[ids[1]])])
        FloatingController._resolve_intake_choices(d,old)
        assert not jobs
    finally:orb.close()


def test_actual_personal_observation_read_failure_and_verified_logout(tmp_path,monkeypatch):
    from PySide6.QtWidgets import QApplication
    from workbox.team_delivery.desktop import DesktopWindow
    from workbox.team_delivery.application import IntakeController
    from workbox.desktop.personal_site_workspace import PersonalSiteWorkspace
    svc,site,ids=fixture(tmp_path)
    app=QApplication.instance() or QApplication([])
    page=DesktopWindow()
    intake=IntakeController(page,'http://127.0.0.1:1',None,tmp_path/'office.sqlite',
        settings=tmp_path/'settings.json',gateway=SimpleNamespace(close=lambda:None))
    desk=SimpleNamespace(service=svc,refresh=lambda:None)
    observer=SimpleNamespace(site=intake,desktop=desk,_snapshot=None,_imported=None,
        _superseded=ReviewGeneration(),_folder_pending=False,_set_unlinked=lambda *_:None,
        _start_queue={},_retry=SimpleNamespace(stop=lambda:None),wake=lambda:None)
    svc.observe_personal_folder_context(None,observer._superseded)
    intake.personal_snapshot_changed.connect(lambda snap:PersonalSiteWorkspace._observe(observer,snap))
    p=folder(tmp_path,TB.title)
    reached=[]
    class StopCopy(BaseException):pass
    def intercept(*args,**kw):reached.append(args[1]);raise StopCopy()
    monkeypatch.setattr(svc.workspaces,'import_file',intercept)
    try:
        intake.enable_personal_workspace()
        intake._show_snapshot(Snapshot(A,(TA,)))
        scope=svc.personal_folder_context();original=scope[1]
        assert scope[0].account==A and not original.is_set()
        intake._show_read_failure('anonymous source temporarily unreadable')
        assert intake.personal_folder_authority_pending() and original.is_set()
        snap,pending=svc.personal_folder_context()
        assert snap is None and pending.is_set()
        result=svc.receive_path(p)
        assert_no_leak(result,TB.title)
        old=svc.receive_path(p,personal_account=A.username,folder_scope=scope,folder_generation=original)
        assert_no_leak(old,TB.title)
        intake._show_read_deferred(None,'anonymous refresh in progress')
        assert intake.personal_folder_authority_pending() and svc.personal_folder_context()[1].is_set()
        assert_no_leak(svc.receive_path(p),TB.title)
        assert not reached and counts(svc)==[0,0,0,0]
        # Only a fresh, readable signed-out observation restores local mode.
        intake._show_snapshot(Snapshot(None))
        assert not intake.personal_folder_authority_pending() and not svc.personal_folder_context()[1].is_set()
        with pytest.raises(StopCopy):svc.receive_path(p)
        assert reached==[ids[1]]
    finally:
        intake.stop();page.close();app.processEvents()


def test_current_guard_revoked_after_group_preflight_no_file_written(tmp_path,monkeypatch):
    svc,site,ids=fixture(tmp_path);scope=observe(svc);gen=scope[1]
    p=folder(tmp_path,TA.title,('one.txt','two.txt'))
    reached=[]
    def intercept(source,pid,**kw):
        reached.append(source.name)
        gen.set();observe(svc,B,TB)
        with svc.db.connect() as c:kw['review_guard'].validate(c)
        pytest.fail('revoked guard incorrectly continued')
    monkeypatch.setattr(svc.workspaces,'import_file',intercept)
    result=svc.receive_path(p,personal_account=A.username,folder_scope=scope,folder_generation=gen)
    assert_no_leak(result,TB.title)
    assert reached==['one.txt'] and result['copied']==0 and counts(svc)==[0,0,0,0]


def test_marker_hold_does_not_start_new_personal_folder(tmp_path,monkeypatch):
    from workbox.storage.ordinal_confirmation import marker_directory
    svc,site,ids=fixture(tmp_path);scope=observe(svc);gen=scope[1]
    root=marker_directory(svc.db);root.mkdir();witness=root/'anonymous.json';witness.write_bytes(b'preserve uncertainty')
    p=folder(tmp_path,TA.title,('one.txt','two.txt'))
    class Forbidden(BaseException):pass
    monkeypatch.setattr(svc.workspaces,'import_file',lambda *_a,**_kw:(_ for _ in ()).throw(Forbidden()))
    # The real outer DesktopService gate rejects earlier than FolderIntake.
    # Verify both, with no attempt to bypass the production guard.
    with pytest.raises(RuntimeError,match='待恢复发布记录'):
        svc.receive_path(p,personal_account=A.username,folder_scope=scope,folder_generation=gen)
    result=FolderIntake(svc).receive(p,personal_account=A.username,folder_scope=scope,folder_generation=gen)
    assert_no_leak(result,TB.title)
    assert '待恢复发布记录' in result['items'][-1]['message']
    assert witness.read_bytes()==b'preserve uncertainty' and counts(svc)==[0,0,0,0]


@pytest.mark.skipif(os.name!='nt',reason='Requires actual Windows native guarded copying, not emulated')
@pytest.mark.parametrize('outcome',['complete','account-switch','marker-remains','commit-uncertain'])
def test_native_verified_group_and_stop_between_items(tmp_path,monkeypatch,outcome):
    from workbox.storage.ordinal_confirmation import marker_directory, publication_pending
    svc,site,ids=fixture(tmp_path); scope=observe(svc);gen=scope[1]
    p=folder(tmp_path,TA.title,('one.txt','two.txt'))
    original=svc.workspaces.import_file
    if outcome=='account-switch':
        def after_first(*a,**kw):
            result=original(*a,**kw)  # real source/default stream/registration/cleanup
            gen.set();observe(svc,B,TB)
            return result
        monkeypatch.setattr(svc.workspaces,'import_file',after_first)
    elif outcome=='marker-remains':
        # Real receipt, deliberate cleanup fault injection, not a fake copy.
        monkeypatch.setattr(ReceiptGuard,'finish_marker',lambda self:None)
    elif outcome=='commit-uncertain':
        def uncertain(guard,connection):
            # Real SQLite and real publication; simulate losing the commit
            # acknowledgement after actual commit. Preserve the witness.
            connection.commit()
            guard.cleanup_failed=True
            raise OSError('anonymous injected lost commit acknowledgement')
        monkeypatch.setattr(ReceiptGuard,'commit',uncertain)
    result=svc.receive_path(p,personal_account=A.username,folder_scope=scope,folder_generation=gen)
    expected_count=2 if outcome=='complete' else 1
    assert result['copied']==(0 if outcome=='commit-uncertain' else expected_count)
    assert (result['needs_choice']==0)==(outcome=='complete')
    if outcome=='account-switch':
        assert not result['project_ids'] and all('project_id' not in x and 'file' not in x for x in result['items'])
    w=Path(svc.workspaces.get_workspace(ids[0])['path'])
    for name in ('one.txt','two.txt'):
        target=w/name
        assert target.exists()==(name=='one.txt' or outcome=='complete')
        if target.exists():assert target.read_bytes()==(p/name).read_bytes()
    assert counts(svc)==[expected_count,0,0,0]
    assert not list(Path(svc.workspaces.get_workspace(ids[1])['path']).iterdir())
    if outcome in ('marker-remains','commit-uncertain'):
        assert publication_pending(svc.db) and list(marker_directory(svc.db).glob('*.json'))
        assert '待恢复发布记录' in result['items'][-1]['message']
        with pytest.raises(RuntimeError,match='待恢复发布记录'):
            svc.receive_path(p,personal_account=A.username,folder_scope=scope,folder_generation=gen)
        retry=FolderIntake(svc).receive(p,personal_account=A.username,folder_scope=scope,folder_generation=gen)
        assert retry['needs_choice'] and retry['copied']==0 and counts(svc)==[expected_count,0,0,0]


@pytest.mark.parametrize('personal,created',[(False,False),(False,True),(True,False),(True,True)])
def test_folder_feedback_id_navigation_is_generation_bound(personal,created):
    from workbox.desktop.desktop_controller import FloatingController
    current=ReviewGeneration()
    selected=[]
    site=SimpleNamespace(intake_generation=lambda:current,intake_account=lambda:A.username if personal else None)
    panel=SimpleNamespace(focus_projects=lambda ids:selected.append(ids))
    controller=SimpleNamespace(personal_site=site,panel=panel,show_panel=lambda:True,
        bubble=SimpleNamespace(navigation_target=None))
    result=dict(kind='folder_result',personal_folder=personal,folder_generation=current,
        project_ids=[21],created_project_ids=[22] if created else [],copied=1,duplicate=0,watching=0)
    normal=FloatingController._result_target(controller,result)
    assert normal==('projects',(22 if created else 21,))
    controller.bubble.navigation_target=('folder-result',(normal,current))
    FloatingController.show_feedback(controller)
    assert selected==[normal[1]]
    old=current
    old.set()
    current=ReviewGeneration()
    # Stale results cannot reveal old projects (including created-ID priority)
    # even if a notification was correctly emitted before switching accounts.
    assert FloatingController._result_target(controller,result) is None
    FloatingController.show_feedback(controller)
    assert selected==[normal[1]]
    summary=FloatingController._stale_folder_message(result)
    assert '收进 1 个文件' in summary and '21' not in summary and '22' not in summary


@pytest.mark.parametrize(('mode','claimed','expect_keyword'),[
    ('unobserved',None,False),
    ('verified-local',None,False),
    ('active',A.username,True),
    ('active',None,True),
    ('pending',None,True),
    ('unobserved','',True),
])
def test_ordinary_preview_preserves_legacy_local_callback_and_scoped_forwarding(tmp_path,monkeypatch,mode,claimed,expect_keyword):
    svc,site,ids=fixture(tmp_path)
    if mode=='active':
        observe(svc,A,TA)
    elif mode in ('verified-local','pending'):
        token=ReviewGeneration()
        if mode=='pending':
            token.set()
        svc.observe_personal_folder_context(None,token)
    source=tmp_path/'匿名普通材料.txt'
    source.write_bytes(b'anonymous routing contract')
    routed=[]
    result=dict(candidates=[],requires_choice=False,basis='anonymous')
    if expect_keyword:
        def original(path,*,personal_account):
            routed.append((path,personal_account))
            return result
    else:
        def original(path):
            routed.append((path,'legacy local'))
            return result
    monkeypatch.setattr(svc,'file_routing',original)
    assert svc.direct_file_routing(source,personal_account=claimed) is result
    assert routed==[(source,claimed if expect_keyword else 'legacy local')]
    assert source.read_bytes()==b'anonymous routing contract' and counts(svc)==[0,0,0,0]


def test_verified_local_preflight_retains_actual_error_and_never_copies(tmp_path,monkeypatch):
    svc,site,ids=fixture(tmp_path)
    svc.observe_personal_folder_context(None,ReviewGeneration())
    source=tmp_path/'匿名连接检查.txt'
    source.write_bytes(b'anonymous source')
    def old_callback(path):
        assert path==source
        raise ValueError('拒绝目录联接')
    monkeypatch.setattr(svc,'file_routing',old_callback)
    with pytest.raises(ValueError,match='拒绝目录联接'):
        svc.receive_path(source)
    facts=svc.intake_log.list_recent()
    assert facts[0]['status']=='failed' and '目录联接' in facts[0]['message']
    assert source.read_bytes()==b'anonymous source' and counts(svc)==[0,0,0,0]


@pytest.mark.parametrize('scoped',[False,True])
def test_numeric_preview_keeps_review_gate_and_never_falls_into_ordinary_callback(tmp_path,monkeypatch,scoped):
    svc,site,ids=fixture(tmp_path)
    numbered=replace(TA,id='451',title='3.24通道温控软件')
    literal=replace(TA,id='452',title='24通道温控软件')
    site.sync(A,(TA,numbered,literal))
    if scoped:
        svc.observe_personal_folder_context(Snapshot(A,(TA,numbered,literal)),ReviewGeneration())
    source=tmp_path/'24通道温控软件.txt'
    source.write_bytes(b'anonymous numeric ambiguity')
    expected={site.binding_for_task(A,numbered),site.binding_for_task(A,literal)} if scoped else set()
    def ordinary(*args,**kwargs):
        pytest.fail('numeric uncertainty must not reach ordinary callback')
    monkeypatch.setattr(svc,'file_routing',ordinary)
    routing=svc.direct_file_routing(source,personal_account=A.username if scoped else None)
    assert routing['number_review'] and routing['requires_choice']
    assert {row['id'] for row in routing['candidates']}==expected
    assert source.read_bytes()==b'anonymous numeric ambiguity' and counts(svc)==[0,0,0,0]
