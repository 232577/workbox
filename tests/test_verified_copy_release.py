"""Anonymous tests only; native cases require a fixed Windows NTFS temp volume."""
import os
import sqlite3
from pathlib import Path

import pytest

from workbox.desktop.desktop_service import DesktopService
from workbox.storage.managed_copy_release import _fixed_ntfs


def service_at(work,enabled=True):
    svc = DesktopService(work/'data'/'synthetic.sqlite')
    if enabled:
        svc.workspaces.configure(**{**svc.workspaces.settings(), 'working_copy_release_enabled': True})
    return svc


def test_default_off_no_historical_scan_or_mutation(tmp_path):
    svc=service_at(tmp_path,False)
    pid,=svc.db.create_capture('匿名','示例',[('历史项目',False)])['project_ids']
    svc.ensure_workspaces(pid)
    draft=Path(svc.workspaces.get_workspace(pid)['path'])/'draft.docx'
    draft.write_bytes(b'not an owned working copy')
    plan=svc.preview_working_copy_release(pid)
    assert not plan.items and '未启用' in plan.reason
    with pytest.raises(ValueError):
        svc.release_working_copies(plan,confirmed=True)
    restarted=service_at(tmp_path,True)
    assert not restarted.preview_working_copy_release(pid).items and draft.read_bytes()==b'not an owned working copy'
    with svc.db.connect() as c:
        for table in ('managed_copy_births','managed_copy_release_items'):
            assert not c.execute('SELECT * FROM '+table).fetchall()


@pytest.fixture
def native(tmp_path):
    if os.name!='nt' or not _fixed_ntfs(tmp_path):
        pytest.skip('requires Windows fixed local NTFS and actual handle leases')
    svc=service_at(tmp_path)
    outside=tmp_path/'external'/'匿名工单.docx'
    outside.parent.mkdir()
    outside.write_bytes(b'original archive evidence\n'*160)
    stored=svc.receive_path(outside)['file']
    pid=stored['project_id']
    work=Path(stored['path'])
    manual=work.parent/'handwritten.txt'
    manual.write_bytes(b'manual original, no intake provenance')
    released=svc.confirm_delivery(pid,confirmed=True)
    archive=Path(released['archive']['path'])
    return svc,pid,outside,work,manual,archive,released['event_id']


@pytest.mark.parametrize('phase',['intent','released'])
def test_cannot_strand_event_scoped_recovery_by_mutating_identity_or_storage(tmp_path,phase):
    # Seed a post-intent DB state; no simulated native file deletion in this test.
    s=service_at(tmp_path)
    pid,other=s.db.create_capture('synthetic','batch',[('匿名甲',False),('匿名乙',False)])['project_ids']
    s.ensure_workspaces(pid)
    with s.db.connect() as c:
        c.execute("UPDATE projects SET status='已交付',delivered_at='2026-11-01T12:00:00.000Z' WHERE id=?",(pid,))
        eid=s.db._append_delivery_event(c,pid,'manual-files',tmp_path/'archive',archive_signature='a'*64)
        fid=c.execute('''INSERT INTO work_files(project_id,source_path,path,filename,size,sha256,mtime_ns)
                VALUES(?,?,?,?,?,?,?)''',(pid,'source','copy','copy',1,'a'*64,1)).lastrowid
        c.execute('INSERT INTO managed_copy_release_items VALUES(?,?,?,?,?,?)',(eid,fid,1,'copy','[]',phase))
    snapshot=s.workspaces.get_workspace(pid)
    assert s.get_project(pid)['copy_recovery_event_id']==eid
    assert s.preview_project_rename(pid,'匿名新名称')['kind']=='blocked'
    assert s.preview_project_rename(other,'匿名甲',pid)['kind']=='blocked'
    for op in (lambda:s.rename_project(pid,'匿名新名称'),
               lambda:s.preview_site_rework(pid),lambda:s.db.void_delivery_events([eid],confirmed=True),
               lambda:s.db.delete_project(pid,confirmed=True),
               lambda:s.bulk_update_projects([pid],archived=True),
               lambda:s.workspaces.configure(tmp_path/'new-work',tmp_path/'new-archive')):
        with pytest.raises((ValueError,sqlite3.IntegrityError),match='恢复|回收'):
            op()
    statements=[("UPDATE projects SET name='new' WHERE id=?",(pid,)),
                ("UPDATE projects SET delivered_at=NULL WHERE id=?",(pid,)),
                ("UPDATE project_workspaces SET path='moved' WHERE project_id=?",(pid,)),
                ("INSERT INTO project_merges(source_id,target_id,operation_id,snapshot_json) VALUES(?,?,'m','{}')",(pid,other)),
                ("INSERT INTO original_site_reworks(old_id,new_id,event_id,account,task_id,title,revision,observed,round_number) "
                 "VALUES(?,?,?,'fixture','711','甲','2','t',2)",(pid,other,eid))]
    for statement,args in statements:
        with pytest.raises(sqlite3.IntegrityError,match='恢复'),s.db.connect() as c:
            c.execute(statement,args)
    assert s.workspaces.get_workspace(pid)==snapshot and Path(snapshot['path']).is_dir()
    assert s.get_project(pid)['copy_recovery_event_id']==eid and s.get_project(pid)['status']=='已交付'
    assert not (tmp_path/'new-work').exists()


def test_readonly_preview_release_and_roundtrip(native):
    s,pid,original,work,manual,archive,eid=native
    original_bytes=original.read_bytes()
    before=s.db.delivery_history()
    p=s.preview_working_copy_release(pid)
    assert p.event_id==eid and [i[1] for i in p.items]==[work.name]
    assert p.retained==1 and p.logical_bytes==len(original_bytes)
    assert work.exists() and (archive/work.name).read_bytes()==original_bytes
    with pytest.raises(ValueError):
        s.release_working_copies(p,confirmed=False)
    assert work.exists()
    assert s.release_working_copies(p,confirmed=True)['released']==1
    assert not work.exists() and original.read_bytes()==(archive/work.name).read_bytes()==original_bytes
    assert manual.exists() and s.db.delivery_history()==before
    assert not s.preview_working_copy_release(pid).items
    with pytest.raises(ValueError):
        s.confirm_delivery(pid,confirmed=True)
    with pytest.raises((ValueError,sqlite3.IntegrityError)):
        s.db.void_delivery_events([eid],confirmed=True)
    assert s.db.delivery_history()==before
    with pytest.raises(ValueError):
        s.restore_working_copies(pid,event_id=eid+1,confirmed=True)
    s.workspaces.configure(**{**s.workspaces.settings(), 'working_copy_release_enabled': False})
    fresh=DesktopService(s.db.path)
    assert not fresh.working_copy_release_enabled
    assert fresh.restore_working_copies(pid,event_id=eid,confirmed=True)['restored']==1
    assert work.read_bytes()==original_bytes and manual.exists() and fresh.db.delivery_history()==before


@pytest.mark.parametrize('change',['replace-id','changed-work','changed-archive','new-draft','missing-original','alternate-stream',
                                   'new-sync','new-round'])
def test_changed_conditions_keep_work(native,change):
    s,pid,original,work,manual,archive,eid=native
    p=s.preview_working_copy_release(pid)
    assert len(p.items)==1
    if change=='replace-id':
        st=work.stat()
        other=work.with_suffix('.temp')
        other.write_bytes(work.read_bytes())
        os.utime(other,ns=(st.st_atime_ns,st.st_mtime_ns))
        os.replace(other,work)
    elif change=='changed-work':
        work.write_bytes(b'new draft')
    elif change=='changed-archive':
        (archive/manual.name).write_bytes(b'other member damaged')
    elif change=='new-draft':
        (work.parent/'new-not-yet-delivered.txt').write_bytes(b'keep the current workspace intact')
    elif change=='missing-original':
        original.rename(original.with_suffix('.moved'))
    elif change=='alternate-stream':
        with open(str(work)+':notes','wb') as stream:
            stream.write(b'keep these notes')
    elif change=='new-sync':
        with s.db.connect() as c:
            c.execute("INSERT INTO original_site_bindings(account_username,task_id,project_id,title,revision,stage) "
                      "VALUES('anonymous','711',?,'匿名','v2','待制作')",(pid,))
    else:
        new,=s.db.create_capture('匿名新轮','演练',[('匿名重做',False)])['project_ids']
        with s.db.connect() as c:
            c.execute('INSERT INTO original_site_reworks(old_id,new_id,event_id,account,task_id,title,revision,observed,round_number) '
                      "VALUES(?,?,?,'anonymous','711','匿名','v2','fixture',2)",(pid,new,eid))
    with pytest.raises(ValueError):
        s.release_working_copies(p,confirmed=True)
    assert work.is_file() and manual.is_file()


def test_different_new_file_never_overwritten_on_restore(native):
    s,pid,_,work,_,archive,eid=native
    s.release_working_copies(s.preview_working_copy_release(pid),confirmed=True)
    work.write_bytes(b'new handwritten draft')
    with pytest.raises(ValueError):
        s.restore_working_copies(pid,event_id=eid,confirmed=True)
    assert work.read_bytes()==b'new handwritten draft' and (archive/work.name).read_bytes()!=work.read_bytes()


def test_native_disabling_after_preview_blocks_stale_plan(native):
    svc, pid, original, work, manual, archive, eid = native
    plan = svc.preview_working_copy_release(pid)
    assert plan.items
    current = svc.workspaces.settings()
    svc.workspaces.configure(**{**current, 'working_copy_release_enabled': False})
    with pytest.raises(ValueError):
        svc.release_working_copies(plan, confirmed=True)
    assert original.read_bytes() == work.read_bytes() == (archive/work.name).read_bytes()
    assert manual.exists() and not svc.get_project(pid)['copy_recovery_event_id']
