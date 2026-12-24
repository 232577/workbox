"""Anonymous V3 review-specific tests. Native Windows copy is not emulated."""
from dataclasses import replace
from pathlib import Path
from threading import Event,Thread
from contextlib import ExitStack
from types import SimpleNamespace
import os
import json
import pytest

from workbox.desktop.desktop_service import DesktopService
from workbox.projects.original_site import OriginalSiteProjects
from workbox.storage.ordinal_confirmation import ReceiptGuard, ReviewGeneration, publication_pending, STALE
from workbox.team_delivery.contracts import Account, Stage, Task, Snapshot

TITLE='24通道温控软件'
ACCOUNT=Account('test-id','匿名材料','material','session-anonymous','anonymous')


def fixture(tmp_path, *, ext='.docx', local=False):
    svc=DesktopService(tmp_path/'data'/'isolated.db')
    site=OriginalSiteProjects(svc.db,svc.workspaces)
    a=Task('101','３．'+TITLE,ACCOUNT.id,Stage.READY,'r1',original_batch_id='A',original_batch_name='匿名甲')
    b=replace(a,id='102',title=TITLE,original_batch_id='B',original_batch_name='匿名乙')
    snap=Snapshot(ACCOUNT,(a,b))
    site.sync(ACCOUNT,snap.tasks)
    pids=[site.binding_for_task(ACCOUNT,t) for t in snap.tasks]
    if local:
        svc.db.create_capture(TITLE,'local',[(TITLE,False)])
    f=tmp_path/(TITLE+'_用户手册'+ext)
    f.write_bytes(b'anonymous-receipt-fixture')
    gen=ReviewGeneration()
    scope=(snap,gen)
    route=svc.receive_path(f,personal_account=ACCOUNT.username)['routing']
    choices=svc.prepare_number_review(f,route,scope)
    return svc,site,snap,pids,f,gen,route,choices


def assert_clear(svc, pids, f):
    assert f.read_bytes()==b'anonymous-receipt-fixture'
    with svc.db.connect() as c:
        for tab in ('work_files','zips','delivery_events','original_site_deliveries'):
            assert c.execute('SELECT COUNT(*) FROM '+tab).fetchone()[0]==0
        for pid in pids:
            assert c.execute('SELECT status FROM projects WHERE id=?',(pid,)).fetchone()[0]=='待开发'
    assert all(not (Path(svc.workspaces.get_workspace(pid)['path'])/f.name).exists() for pid in pids)


@pytest.mark.parametrize('ext',['.docx','.pdf','.txt'])
def test_selectable_only_current_bound_authorized_and_ids_distinct(tmp_path,ext):
    svc,site,snap,pids,f,gen,route,choices=fixture(tmp_path,ext=ext,local=True)
    assert len(route['candidates'])==3
    assert {c.project_id for c in choices}==set(pids)
    assert {c.task.id for c in choices}=={'101','102'}
    assert all('原站 #' in c.label and '第1轮' in c.label and '原站批次' in c.label
               and c.account==ACCOUNT for c in choices)
    assert_clear(svc,pids,f)


@pytest.mark.parametrize('case',['revoke','other-owner','revision','batch','stage','source','hardlink','same-name','removed-dir','archive','old-generation','cancel','other-candidate-disappears'])
def test_rejected_before_real_copy(tmp_path,case):
    svc,site,snap,pids,f,gen,route,choices=fixture(tmp_path)
    choice=next(c for c in choices if c.task.id=='101')
    if case=='revoke':
        site.sync(ACCOUNT,(snap.tasks[1],))
    elif case=='other-owner':
        other=replace(ACCOUNT,id='other-id',username='other',session='other-session')
        site.sync(other,(replace(choice.task,owner_id=other.id),))
    elif case in {'revision','batch','stage'}:
        ch={'revision':dict(revision='r2'),'batch':dict(original_batch_id='X'),
            'stage':dict(stage=Stage.WORKING)}[case]
        site.sync(ACCOUNT,(replace(choice.task,**ch),snap.tasks[1]))
    elif case=='source':
        data=f.read_bytes()
        old=f.with_suffix('.old')
        f.rename(old); f.write_bytes(data)
    elif case=='hardlink':
        os.link(f,f.with_suffix('.alias'))
    elif case=='same-name':
        choice.target.write_bytes(b'keep-old')
    elif case=='removed-dir':
        choice.directory.rename(choice.directory.with_name(choice.directory.name+'-moved'))
        choice.directory.mkdir()
    elif case=='archive':
        # Use real edit state in the real SQLite transaction.
        svc.db.delete_project(choice.project_id,confirmed=True)
    elif case=='old-generation':
        gen.set()
    elif case=='other-candidate-disappears':
        site.sync(ACCOUNT,(snap.tasks[0],))
    cancel=Event()
    if case=='cancel':
        cancel.set()
    with pytest.raises((OSError,ValueError,KeyError,RuntimeError)):
        svc.receive_confirmed_number(choice,cancel_event=cancel)
    with svc.db.connect() as c:
        assert c.execute('SELECT COUNT(*) FROM work_files').fetchone()[0]==0
        assert c.execute('SELECT COUNT(*) FROM delivery_events').fetchone()[0]==0
    assert not publication_pending(svc.db)
    assert choice.target.read_bytes()==b'keep-old' if case=='same-name' else not choice.target.exists()
    assert f.read_bytes()==b'anonymous-receipt-fixture'


def test_unsupported_and_untrusted_scope_stays_held(tmp_path):
    svc,site,snap,pids,f,gen,route,choices=fixture(tmp_path,ext='.zip')
    assert route['number_review'] and not choices
    assert not svc.prepare_number_review(f,route,None)
    assert_clear(svc,pids,f)


def test_native_windows_requirement_not_bypassed(tmp_path):
    if os.name=='nt':
        pytest.skip('Windows physical copy acceptance is separate, not simulated here')
    svc,site,snap,pids,f,gen,route,choices=fixture(tmp_path)
    assert len(choices)==2
    with pytest.raises(OSError,match='只支持 Windows'):
        svc.receive_confirmed_number(choices[0])
    assert_clear(svc,pids,f)
    assert not publication_pending(svc.db)


@pytest.mark.parametrize('case',['choose-second','cancel','revoke-in-dialog','revoke-in-queue'])
def test_actual_qt_drop_and_explicit_modal_selection(tmp_path,case):
    from PySide6.QtCore import QMimeData,QPoint,QPointF,Qt,QUrl,QTimer
    from PySide6.QtGui import QDragEnterEvent,QDropEvent
    from PySide6.QtWidgets import QApplication,QWidget,QDialog,QListWidget,QPushButton
    from PySide6.QtTest import QTest
    from workbox.desktop.desktop_controller import FloatingController
    from workbox.desktop.floating import FloatingBall
    from workbox.desktop.compact_ui import CompactPanel
    from workbox.desktop.personal_site_workspace import PersonalSiteWorkspace
    svc,site,snap,pids,f,gen,route,choices=fixture(tmp_path)
    app=QApplication.instance() or QApplication([])
    host=QWidget()
    orb=FloatingBall()
    notifications,jobs,observed=[],[],[]
    d=SimpleNamespace(quitting=False,closed=False,busy=False,errors=[],queue=[],service=svc,
                      notify=notifications.append, enqueue=lambda title,job,**_: jobs.append(job),
                      _sync_panel_busy=lambda:None,
                      panel=SimpleNamespace(choose_reviewed_file_project=lambda *a:
                                            CompactPanel.choose_reviewed_file_project(host,*a)))
    personal=SimpleNamespace(desktop=d,site=SimpleNamespace(current_personal_snapshot=lambda:snap),
        _unlinked=(),_imported=snap,_snapshot=snap,_superseded=gen,_message=lambda *m:notifications.append(m))
    personal.intake_account=lambda:PersonalSiteWorkspace.intake_account(personal)
    personal.intake_generation=lambda:PersonalSiteWorkspace.intake_generation(personal)
    personal.review_scope=lambda:PersonalSiteWorkspace.review_scope(personal)
    personal.resolve_dropped_file=lambda p:PersonalSiteWorkspace.resolve_dropped_file(personal,p)
    d.personal_site=personal
    try:
        orb.intake.connect(lambda payload:FloatingController.receive(d,payload))
        mime=QMimeData();mime.setUrls([QUrl.fromLocalFile(str(f))])
        enter=QDragEnterEvent(QPoint(10,10),Qt.CopyAction|Qt.MoveAction,mime,Qt.LeftButton,Qt.NoModifier)
        app.sendEvent(orb,enter)
        drop=QDropEvent(QPointF(10,10),Qt.CopyAction|Qt.MoveAction,mime,Qt.LeftButton,Qt.NoModifier)
        app.sendEvent(orb,drop)
        assert enter.isAccepted() and drop.isAccepted() and len(jobs)==1
        result=jobs.pop()()
        assert len(result['review_choices'])==2
        def drive():
            modal=next((d for d in host.findChildren(QDialog)
                        if d.isVisible() and d.windowTitle()=='核对数字标题收件'),None)
            if modal is None:
                driver.start(40)
                return
            try:
                listing=modal.findChild(QListWidget)
                confirm=next(b for b in modal.findChildren(QPushButton) if b.text()=='确认收进选择的项目')
                observed.extend([listing.count(),listing.currentRow(),confirm.isEnabled()])
                assert not listing.selectedItems()
                QTest.keyClick(modal,Qt.Key_Return)
                assert modal.isVisible() and not confirm.isEnabled() and not listing.selectedItems()
                if case=='cancel':
                    QTest.keyClick(modal,Qt.Key_Escape)
                    return
                if case=='revoke-in-dialog':
                    gen.set()
                    return
                for i in range(listing.count()):
                    if listing.item(i).data(Qt.UserRole)==pids[1]:
                        QTest.mouseClick(listing.viewport(),Qt.LeftButton,
                                         pos=listing.visualItemRect(listing.item(i)).center())
                        observed.extend([listing.currentItem().data(Qt.UserRole),confirm.isEnabled()])
                        QTest.mouseClick(confirm,Qt.LeftButton)
                        return
            except BaseException as e:
                observed.append(repr(e))
                modal.reject()
        driver=QTimer(host,singleShot=True)
        driver.timeout.connect(drive)
        watchdog=QTimer(host,singleShot=True)
        watchdog.timeout.connect(lambda: [d.reject() for d in host.findChildren(QDialog) if d.isVisible()])
        driver.start(100);watchdog.start(3000)
        try:
            FloatingController._resolve_intake_choices(d,result)
        finally:
            driver.stop(); watchdog.stop()
        assert observed[:3]==[2,-1,False]
        if case in ('cancel','revoke-in-dialog'):
            assert not jobs
        else:
            assert observed[3:]==[pids[1],True] and len(jobs)==1
            if case=='revoke-in-queue':
                gen.set()
                with pytest.raises(ValueError,match='已变化'):
                    jobs.pop()()
                assert_clear(svc,pids,f)
            else:
                # This is an actual chosen/queued operation, not a fake successful copy.
                if os.name!='nt':
                    with pytest.raises(OSError,match='只支持 Windows'):
                        jobs.pop()()
                else:
                    # Native Windows copy must be validated in a separate controlled acceptance.
                    jobs.clear()
        assert_clear(svc,pids,f)
    finally:
        orb.close(); host.close()


@pytest.mark.parametrize('revocation',['session','cancel'])
def test_short_gate_linearizes_real_sqlite_commit_before_revoke(tmp_path,revocation):
    """Protocol-level test only: commits a harmless probe row, not a material."""
    svc,site,snap,pids,f,gen,route,choices=fixture(tmp_path)
    choice=choices[0]
    from workbox.desktop.ui import FileJob
    job=FileJob(lambda **_: None)
    guard=ReceiptGuard(svc.db,choice,job.cancel_event)
    revoke_event=gen if revocation=='session' else job.cancel_event
    started,finished=Event(),Event()
    with svc.db.connect() as conn:
        conn.execute('CREATE TABLE anonymous_gate_probe(n INTEGER)')
    def revoke():
        started.set();revoke_event.set();finished.set()
    tmp=choice.directory/'~$anonymous-gate-probe.partial'
    tmp.write_bytes(b'probe only')
    with tmp.open('rb') as stream, svc.db.connect() as conn, ExitStack() as lifetime:
        conn.execute('BEGIN IMMEDIATE')
        guard.begin_publication(conn,lifetime,SimpleNamespace(path=tmp,stream=stream),'fixture',10)
        worker=Thread(target=revoke)
        worker.start()
        assert started.wait(1) and not finished.wait(.04)
        conn.execute('INSERT INTO anonymous_gate_probe VALUES (1)')
        guard.commit(conn)
        assert not finished.is_set()
    guard.finish_marker()
    assert not publication_pending(svc.db)
    worker.join(1)
    assert finished.is_set() and revoke_event.is_set() and guard.committed
    with svc.db.connect() as conn:
        assert conn.execute('SELECT n FROM anonymous_gate_probe').fetchone()[0]==1
    assert_clear(svc,pids,f)


def test_orphan_witness_holds_and_preserves_uncertain_bytes(tmp_path):
    """Synthetic interrupted publication evidence; no claim of native crash recovery."""
    svc,site,snap,pids,f,gen,route,choices=fixture(tmp_path)
    choice=choices[0];guard=ReceiptGuard(svc.db,choice,None)
    temporary=choice.directory/'~$workbox-anonymous.partial'
    temporary.write_bytes(b'owned staged copy')
    with temporary.open('rb') as stream, svc.db.connect() as conn, ExitStack() as lifetime:
        conn.execute('BEGIN IMMEDIATE')
        # Use only real local file identity to write an intent; no ZipLease substitution.
        guard.begin_publication(conn,lifetime,SimpleNamespace(path=temporary,stream=stream),'fixture-hash',17)
        assert publication_pending(svc.db)
        assert json.loads(guard.marker.read_text())['project_id']==choice.project_id
        # A distinct externally-created file is NOT our file; leave it unchanged.
        choice.target.write_bytes(b'unrelated-file')
    guard.finish_marker()
    assert publication_pending(svc.db) and temporary.read_bytes()==b'owned staged copy'
    assert choice.target.read_bytes()==b'unrelated-file'
    assert svc.storage_blocked
    with pytest.raises(RuntimeError,match='待恢复发布记录'):
        svc.assert_storage_ready()
    with svc.db.connect() as conn:
        assert conn.execute('SELECT COUNT(*) FROM work_files').fetchone()[0]==0


def test_cancel_inside_publication_gate_rolls_back_and_preserves_witness(tmp_path):
    """Real SQL rollback without pretending to have a Windows destination lease."""
    svc,site,snap,pids,f,gen,route,choices=fixture(tmp_path)
    choice=choices[0]
    cancel=Event()
    guard=ReceiptGuard(svc.db,choice,cancel)
    temporary=choice.directory/'~$anonymous-gate-cancel.partial'
    temporary.write_bytes(b'no native rename attempted')
    with svc.db.connect() as conn:
        conn.execute('CREATE TABLE anonymous_gate_probe(n INTEGER)')
    with pytest.raises(ValueError,match='已变化'):
        with temporary.open('rb') as stream, svc.db.connect() as conn, ExitStack() as lifetime:
            conn.execute('BEGIN IMMEDIATE')
            guard.begin_publication(conn,lifetime,SimpleNamespace(path=temporary,stream=stream),'fixture',26)
            conn.execute('INSERT INTO anonymous_gate_probe VALUES(1)')
            cancel.set()
            guard.commit(conn)
    with svc.db.connect() as conn:
        assert conn.execute('SELECT COUNT(*) FROM anonymous_gate_probe').fetchone()[0]==0
    guard.finish_marker()
    assert publication_pending(svc.db)
    assert temporary.read_bytes()==b'no native rename attempted'
    assert_clear(svc,pids,f)


def test_real_process_exit_leaves_marker_and_new_service_holds(tmp_path):
    """Force an actual process exit after the intent, before native rename/SQL registration."""
    import subprocess, sys
    here=str(Path(__file__).parent)
    code=r"""
import os,sys
from pathlib import Path
from types import SimpleNamespace
from contextlib import ExitStack
sys.path.insert(0,sys.argv[1])
from test_ordinal_confirmed_intake import fixture,ReceiptGuard
s,site,snap,pids,source,gen,route,choices=fixture(Path(sys.argv[2]))
c=choices[0];g=ReceiptGuard(s.db,c,None)
temp=c.directory/'~$anonymous-interrupted.partial'
temp.write_bytes(b'accepted prepublication witness')
with temp.open('rb') as stream,s.db.connect() as conn,ExitStack() as life:
    conn.execute('BEGIN IMMEDIATE')
    g.begin_publication(conn,life,SimpleNamespace(path=temp,stream=stream),'fixture',31)
    os._exit(91)
"""
    result=subprocess.run([sys.executable,'-c',code,here,str(tmp_path)],capture_output=True,timeout=40)
    assert result.returncode==91, result.stderr.decode(errors='replace')
    svc=DesktopService(tmp_path/'data'/'isolated.db')
    assert publication_pending(svc.db)
    markers=list((svc.db.path.parent/'number-review-publication').glob('*.json'))
    assert len(markers)==1
    proof=json.loads(markers[0].read_text())
    assert Path(proof['temporary']).read_bytes()==b'accepted prepublication witness'
    assert not Path(proof['target']).exists()
    assert svc.recover_project_changes()[0]['global_block']
    with pytest.raises(RuntimeError,match='待恢复发布记录'):
        svc.assert_storage_ready()
    with svc.db.connect() as conn:
        assert conn.execute('SELECT COUNT(*) FROM work_files').fetchone()[0]==0
        assert conn.execute('SELECT COUNT(*) FROM delivery_events').fetchone()[0]==0


def test_existing_hardlinked_or_protected_source_not_selectable(tmp_path):
    svc,site,snap,pids,f,gen,route,choices=fixture(tmp_path)
    second=svc.workspaces.get_workspace(pids[1])
    internal=Path(second['path'])/f.name
    internal.write_bytes(f.read_bytes())
    # Use the exact same review candidates; publication must still refuse a
    # source physically inside any registered project.
    assert not svc.prepare_number_review(internal,route,(snap,gen))
    os.link(f,f.with_suffix('.hardlink'))
    assert not svc.prepare_number_review(f,route,(snap,gen))
    with svc.db.connect() as c:
        assert c.execute('SELECT COUNT(*) FROM work_files').fetchone()[0]==0
    assert internal.read_bytes()==f.read_bytes()


def test_same_inode_size_and_restored_mtime_does_not_defeat_content_proof(tmp_path):
    from workbox.storage.native_files import hash_stream
    svc,site,snap,pids,f,gen,route,choices=fixture(tmp_path)
    original=f.stat()
    data=f.read_bytes()
    f.write_bytes(b'X'*len(data))
    os.utime(f,ns=(original.st_atime_ns,original.st_mtime_ns))
    choice=choices[0]
    assert f.stat().st_ino==original.st_ino and f.stat().st_size==original.st_size
    guard=ReceiptGuard(svc.db,choice,None)
    with f.open('rb') as stream:
        digest,size=hash_stream(stream)
    with pytest.raises(ValueError,match='内容已经变化'):
        guard.verify_source_content(digest,size)
    with svc.db.connect() as conn:
        assert conn.execute('SELECT COUNT(*) FROM work_files').fetchone()[0]==0


@pytest.mark.skipif(os.name!='nt',reason='Requires actual Windows native source/dest/parent leases')
def test_windows_native_confirmed_new_file_exact_selected_id(tmp_path):
    svc,site,snap,pids,f,gen,route,choices=fixture(tmp_path)
    c=next(c for c in choices if c.project_id==pids[1])
    result=svc.receive_confirmed_number(c)
    assert result['file']['project_id']==pids[1] and result['source_preserved']
    assert c.target.read_bytes()==f.read_bytes()
    assert not (Path(svc.workspaces.get_workspace(pids[0])['path'])/f.name).exists()
    with svc.db.connect() as conn:
        assert conn.execute('SELECT COUNT(*) FROM work_files').fetchone()[0]==1
        assert conn.execute('SELECT COUNT(*) FROM delivery_events').fetchone()[0]==0
        assert conn.execute('SELECT COUNT(*) FROM original_site_deliveries').fetchone()[0]==0
    assert not publication_pending(svc.db)
    with pytest.raises(ValueError,match='已变化'):
        svc.receive_confirmed_number(c)


@pytest.mark.skipif(os.name!='nt',reason='Requires actual Windows exact target lease cleanup')
def test_windows_cancel_after_real_publication_before_registration(tmp_path,monkeypatch):
    svc,site,snap,pids,f,gen,route,choices=fixture(tmp_path)
    choice=choices[0]
    cancel=Event()
    old=ReceiptGuard.validate
    exercised=[]
    def fail_after_publication(self,connection,*,before_copy=True,check_sources=True):
        value=old(self,connection,before_copy=before_copy,check_sources=check_sources)
        if not before_copy:
            assert self.prepared is not None and self.prepared.path==choice.target and choice.target.exists()
            exercised.append(True)
            cancel.set()
            raise ValueError('匿名故障注入：登记前取消')
        return value
    monkeypatch.setattr(ReceiptGuard,'validate',fail_after_publication)
    with pytest.raises(ValueError,match='登记前取消'):
        svc.receive_confirmed_number(choice,cancel_event=cancel)
    assert exercised==[True]
    assert_clear(svc,pids,f)
    assert not publication_pending(svc.db)


@pytest.mark.parametrize('boundary',['deleted','archived','merged'])
@pytest.mark.parametrize('account',['anonymous','other',None])
def test_protected_weak_source_cannot_enter_unrestricted_old_chooser(tmp_path,boundary,account):
    """C red case reproduced in actual persisted anonymous protected workspaces."""
    svc,site,snap,pids,f,gen,route,choices=fixture(tmp_path)
    old=svc.db.create_capture('匿名旧项目','旧批',[('匿名旧项目',False)])['project_ids'][0]
    svc.ensure_workspaces(old)
    root=Path(svc.workspaces.get_workspace(old)['path'])
    weak_source=root/f.name
    weak_source.write_bytes(f.read_bytes())
    strong_source=root/'匿名旧项目.docx'
    strong_source.write_bytes(b'keep-existing-legacy-source')
    if boundary=='deleted':
        svc.db.delete_project(old,confirmed=True)
    elif boundary=='archived':
        svc.bulk_update_projects([old],archived=True)
    else:
        target=svc.db.create_capture('保留项目','旧批',[('保留项目',False)])['project_ids'][0]
        # Recreate only the persisted canonical merge fact and retained source
        # workspace in anonymous SQLite; no actual Windows merge is simulated.
        with svc.db.connect() as c:
            c.execute('INSERT INTO project_merges(source_id,target_id,operation_id,snapshot_json) VALUES(?,?,?,?)',
                      (old,target,'anonymous-test-merge','{}'))
    result=svc.receive_path(weak_source,personal_account=account)
    assert result['routing']['number_review'] and not result['routing']['candidates']
    assert '受保护' in result['routing']['basis']
    assert not svc.prepare_number_review(weak_source,result['routing'],(snap,gen))
    from workbox.desktop.desktop_controller import FloatingController
    notices=[]
    def forbidden(*a,**kw):
        pytest.fail('protected weak source must never invoke a chooser or enqueue a write')
    scope=(snap,gen) if account==ACCOUNT.username else None
    d=SimpleNamespace(quitting=False,closed=False,service=svc,notify=notices.append,enqueue=forbidden,
        panel=SimpleNamespace(choose_file_project=forbidden,choose_reviewed_file_project=forbidden),
        personal_site=SimpleNamespace(intake_account=lambda:account,review_scope=lambda:scope))
    result.update(review_generation=gen,review_scope=scope,review_choices=())
    FloatingController._resolve_intake_choices(d,result)
    assert len(notices)==1 and '未收录' in notices[0]
    # Non-weak normal protected source must still be handled by existing code,
    # not globally change archived/merged/deleted behavior.
    assert not svc.direct_file_routing(strong_source,personal_account=account).get('number_review')
    assert weak_source.read_bytes()==f.read_bytes()
    assert strong_source.read_bytes()==b'keep-existing-legacy-source'
    with svc.db.connect() as c:
        assert c.execute('SELECT COUNT(*) FROM work_files').fetchone()[0]==0
        assert c.execute('SELECT COUNT(*) FROM delivery_events').fetchone()[0]==0


@pytest.mark.parametrize('previous',['subfolder-same','history-same-source','case-different','different-name'])
@pytest.mark.parametrize('when',['before-preview','after-preview'])
def test_existing_selected_project_receipt_cannot_be_recreated_at_root(tmp_path,previous,when):
    svc,site,snap,pids,f,gen,route,choices=fixture(tmp_path)
    from hashlib import sha256
    selected=next(c for c in choices if c.project_id==pids[0])
    sub=selected.directory/'既有子目录'
    sub.mkdir()
    old_name=f.name
    origin=f
    if previous=='history-same-source':
        old_name='匿名历史异名.docx'  # source basename still identifies the receipt
    elif previous=='case-different':
        old_name=f.name.upper()
        origin=f.with_name(f.name.upper())
    elif previous=='different-name':
        old_name='其他独立材料.docx'
        origin=f.with_name(old_name)
    saved=sub/old_name
    saved.write_bytes(f.read_bytes())
    with svc.db.connect() as c:
        c.execute('INSERT INTO work_files(project_id,source_path,path,filename,size,sha256,mtime_ns) VALUES(?,?,?,?,?,?,?)',
            (selected.project_id,str(origin),str(saved),old_name,saved.stat().st_size,
             sha256(saved.read_bytes()).hexdigest(),saved.stat().st_mtime_ns))
    assert not selected.target.exists()
    updated=svc.prepare_number_review(f,route,(snap,gen))
    ids={c.project_id for c in updated}
    assert pids[1] in ids  # independent same-name project keeps its own identity
    if previous=='different-name':
        assert pids[0] in ids  # equal bytes with an unrelated name are not by themselves a duplicate
        if when=='after-preview' and os.name!='nt':
            with pytest.raises(OSError,match='只支持 Windows'):
                svc.receive_confirmed_number(selected)
    else:
        assert pids[0] not in ids
        if when=='after-preview':
            with pytest.raises(ValueError,match='已有同名'):
                svc.receive_confirmed_number(selected)
    assert saved.read_bytes()==f.read_bytes() and not selected.target.exists()
    with svc.db.connect() as c:
        assert c.execute('SELECT COUNT(*) FROM work_files').fetchone()[0]==1
        assert c.execute('SELECT COUNT(*) FROM delivery_events').fetchone()[0]==0


@pytest.mark.parametrize('overlap',['nested','alias'])
def test_project_directory_identity_cannot_be_shared_with_another_id(tmp_path,overlap):
    svc,site,snap,pids,f,gen,route,choices=fixture(tmp_path)
    selected=next(c for c in choices if c.project_id==pids[0])
    old_dir=Path(svc.workspaces.get_workspace(pids[1])['path'])
    if overlap=='alias':
        alias=tmp_path/'anonymous-directory-alias'
        try:
            alias.symlink_to(selected.directory,target_is_directory=True)
        except OSError:
            pytest.skip('Platform does not allow a directory alias for this negative fixture')
    else:
        alias=selected.directory/'另一个项目目录'
        alias.mkdir()
    with svc.db.connect() as c:
        c.execute('UPDATE project_workspaces SET path=? WHERE project_id=?',(str(alias),pids[1]))
    result=svc.prepare_number_review(f,route,(snap,gen))
    assert selected.project_id not in {c.project_id for c in result}
    with pytest.raises(ValueError,match='目录重叠'):
        svc.receive_confirmed_number(selected)
    assert old_dir.exists() and not selected.target.exists()
    with svc.db.connect() as c:
        assert c.execute('SELECT COUNT(*) FROM work_files').fetchone()[0]==0


def numeric_version_fixture(tmp_path, weak_name, strong_name, file_name, third_name=None):
    svc=DesktopService(tmp_path/'data'/'isolated.db')
    site=OriginalSiteProjects(svc.db,svc.workspaces)
    a=Task('101',weak_name,ACCOUNT.id,Stage.READY,'r1',original_batch_id='A',original_batch_name='匿名甲')
    b=replace(a,id='102',title=strong_name,original_batch_id='B',original_batch_name='匿名乙')
    tasks=(a,b)
    if third_name:
        tasks+= (replace(b,id='103',title=third_name,original_batch_id='C',original_batch_name='匿名丙'),)
    snap=Snapshot(ACCOUNT,tasks)
    site.sync(ACCOUNT,snap.tasks)
    f=tmp_path/file_name; f.write_bytes(b'anonymous-receipt-fixture')
    return svc,site,snap,f,ReviewGeneration()


@pytest.mark.parametrize('source_suffix',['V1.0','（简称：温控）','V1.0【简称：温控】','(简称:温控) V1.0'])
@pytest.mark.parametrize('material_suffix',['.docx','_用户手册(2).docx','_代码(C++).txt','_操作手册.pdf','_备注.zip'])
def test_bf_omitted_version_or_explicit_abbreviation_is_only_weak_review(tmp_path,source_suffix,material_suffix):
    from workbox.team_delivery.personal_matching import personal_word_route
    svc,site,snap,f,gen=numeric_version_fixture(tmp_path,'3.'+TITLE+source_suffix,TITLE,TITLE+material_suffix)
    route=svc.receive_path(f,personal_account=ACCOUNT.username)['routing']
    assert route['number_review'] and route['requires_choice']
    assert {r['original_task_id'] for r in route['candidates']}=={'101','102'}
    if f.suffix=='.docx':
        personal,explicit=personal_word_route(f.name,snap)
        assert explicit and {t.id for t in personal}=={'101','102'}
    choices=svc.prepare_number_review(f,route,(snap,gen))
    assert {c.task.id for c in choices}==({'101','102'} if f.suffix!='.zip' else set())
    for account in ('different-account',None):
        limited=svc.direct_file_routing(f,personal_account=account)
        assert limited['number_review'] and not limited['candidates']
    with svc.db.connect() as c:
        assert c.execute('SELECT COUNT(*) FROM work_files').fetchone()[0]==0
        assert c.execute('SELECT COUNT(*) FROM delivery_events').fetchone()[0]==0
        assert c.execute('SELECT COUNT(*) FROM projects').fetchone()[0]==2


def test_nonwinning_explicit_omission_related_candidate_not_lost(tmp_path):
    svc,site,snap,f,gen=numeric_version_fixture(tmp_path,'3.'+TITLE+'V1.0',TITLE,TITLE+'.docx',
                                               third_name=TITLE+'V4.0')
    route=svc.receive_path(f,personal_account=ACCOUNT.username)['routing']
    assert route['number_review']
    assert {r['original_task_id'] for r in route['candidates']}=={'101','102','103'}
    assert {c.task.id for c in svc.prepare_number_review(f,route,(snap,gen))}=={'101','102','103'}


@pytest.mark.parametrize('source_suffix',['V1.0','V1.0（简称：温控）','(简称:温控) V1.0'])
def test_explicit_opposite_version_never_writable_while_matching_id_can_be_chosen(tmp_path,source_suffix):
    from workbox.storage.ordinal_intake import review_version_conflict
    svc,site,snap,f,gen=numeric_version_fixture(tmp_path,'3.'+TITLE+source_suffix,TITLE+'_V2.0',
                                               TITLE+'_V2.0_用户手册(1).docx')
    route=svc.receive_path(f,personal_account=ACCOUNT.username)['routing']
    assert route['number_review']
    assert review_version_conflict(f.name,snap.tasks[0].title)
    assert not review_version_conflict(f.name,snap.tasks[1].title)
    choices=svc.prepare_number_review(f,route,(snap,gen))
    assert {c.task.id for c in choices}=={'102'}
    with svc.db.connect() as c:
        assert c.execute('SELECT COUNT(*) FROM work_files').fetchone()[0]==0


@pytest.mark.parametrize('source_suffix',['（测试版）','(2)','【温控】'])
def test_arbitrary_bracket_or_true_suffix_not_treated_as_label(tmp_path,source_suffix):
    from workbox.team_delivery.personal_matching import personal_word_route
    svc,site,snap,f,gen=numeric_version_fixture(tmp_path,'3.'+TITLE+source_suffix,TITLE,TITLE+'.docx')
    route=svc.direct_file_routing(f,personal_account=ACCOUNT.username)
    assert not route.get('number_review')
    assert {r['original_task_id'] for r in route['candidates']}=={'102'}
    assert not personal_word_route(f.name,snap)[1]


def test_full_decimal_title_and_literal_abbreviation_not_stripped(tmp_path):
    from workbox.team_delivery.personal_matching import personal_word_route
    title='3.'+TITLE+'V1.0（简称：24温控）'
    svc,site,snap,f,gen=numeric_version_fixture(tmp_path,title,TITLE,title+'.docx')
    route=svc.direct_file_routing(f,personal_account=ACCOUNT.username)
    assert not route.get('number_review')
    assert {r['original_task_id'] for r in route['candidates']}=={'101'}
    assert not personal_word_route(f.name,snap)[1]
    short=f.with_name('24温控.docx')
    short.write_bytes(b'anonymous')
    assert not svc.direct_file_routing(short,personal_account=ACCOUNT.username).get('number_review')
    assert not personal_word_route(short.name,snap)[1]


@pytest.mark.parametrize('annotation',['_客户备注.docx','_客户说明.txt','_甲组_补充说明.docx',
                                       '_用户手册_客户备注(2).docx'])
def test_open_underscore_annotations_cannot_hide_explicit_conflicting_version(tmp_path,annotation):
    from workbox.storage.ordinal_intake import review_version_conflict
    svc,site,snap,f,gen=numeric_version_fixture(tmp_path,'3.'+TITLE+'V1.0',TITLE+'_V2.0',
        TITLE+'_V2.0'+annotation)
    route=svc.receive_path(f,personal_account=ACCOUNT.username)['routing']
    assert route['number_review']
    assert review_version_conflict(f.name,snap.tasks[0].title)
    assert not review_version_conflict(f.name,snap.tasks[1].title)
    assert {c.task.id for c in svc.prepare_number_review(f,route,(snap,gen))}=={'102'}


@pytest.mark.parametrize('annotation',['_客户备注.docx','_客户备注_V2.0.docx'])
def test_annotation_version_not_mistaken_for_different_project_version(tmp_path,annotation):
    from workbox.storage.ordinal_intake import review_version_conflict
    svc,site,snap,f,gen=numeric_version_fixture(tmp_path,'3.'+TITLE+'V1.0',TITLE+'_V1.0',
        TITLE+'_V1.0'+annotation)
    route=svc.receive_path(f,personal_account=ACCOUNT.username)['routing']
    assert route['number_review']
    assert not review_version_conflict(f.name,snap.tasks[0].title)
    assert {c.task.id for c in svc.prepare_number_review(f,route,(snap,gen))}=={'101','102'}
