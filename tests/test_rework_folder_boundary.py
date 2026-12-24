"""Regression on the real WorkBox service, picker, and native working-copy entry points."""
import os
from pathlib import Path
from threading import Event
from zipfile import ZipFile

import pytest

from test_site_rework import ACCOUNT, historical_rows, prior
from workbox.storage.folder_intake import FolderIntake
from workbox.team_delivery.contracts import Snapshot


def new_round(prior):
    s, old, task, work, archive = prior
    s.sync_personal_site_snapshot(Snapshot(ACCOUNT, (task,)))
    return s, old, s.create_site_rework(s.preview_site_rework(old), confirmed=True), task, work, archive


def tree(path):
    return sorted((p.relative_to(path).as_posix(), None if p.is_dir() else p.read_bytes()) for p in path.rglob('*'))


def retries(folder):
    return [dict(source_path=str(p), root_path=str(folder), relative_path=str(p.relative_to(folder)),
                 source_relative_path=str(p.relative_to(folder)), candidate_ids=[1, 2])
            for p in folder.rglob('*') if p.is_file()]


def test_folder_plan_manual_cached_retry_and_storage_refuse_historical(prior, tmp_path):
    s, old, new, task, work, archive = new_round(prior)
    folder = tmp_path / task.title
    sub = folder / '内部'
    sub.mkdir(parents=True)
    (sub/'s.txt').write_bytes(b'new document')
    with ZipFile(sub/'s.zip','w') as z: z.writestr('v2.txt', 'v2')
    items = retries(folder)
    before = historical_rows(s, old), tree(work), tree(archive), tree(folder)
    # The folder title matches both rounds. Do not auto-route or advertise history.
    unauthenticated_claim = s.receive_path(folder, personal_account=ACCOUNT.username)
    assert unauthenticated_claim['personal_folder'] and unauthenticated_claim['needs_choice']
    assert not unauthenticated_claim['project_ids'] and not any(
        item.get('retry_path') or item.get('candidate_ids') for item in unauthenticated_claim['items'])
    # Preserve the original signed-out local folder regression.
    plan = s.receive_path(folder)
    assert plan['needs_choice']==2 and not plan['project_ids']
    assert all(row['candidate_ids']==[new] for row in plan['items'])
    for attempt in (s.receive_path(folder, old, manual=True),
                    s.receive_path(folder, old, folder_items=items, manual=True)):
        assert attempt['failed'] and attempt['copied']==attempt['watching']==0
        assert all('历史项目' in i['message'] for i in attempt['items'])
    stop = Event(); stop.set()
    assert s.receive_path(folder, old, folder_items=items, manual=True, cancel_event=stop)['cancelled']
    # The source layer must reject IDs from pre-rework menus or queued callers.
    with pytest.raises(ValueError, match='历史项目'):
        s.workspaces.import_file(sub/'s.txt',old,relative_path=Path('内部/s.txt'))
    with pytest.raises(ValueError, match='历史项目'):
        s._project_zip_copy(sub/'s.zip',old,Path('内部'))
    with pytest.raises(ValueError, match='历史项目'):
        s.snapshots.watch_zip(sub/'s.zip',old)
    assert (historical_rows(s,old),tree(work),tree(archive),tree(folder))==before
    assert not tree(Path(s.workspaces.get_workspace(new)['path']))
    with s.db.connect() as c:
        assert c.execute('SELECT COUNT(*) FROM work_files WHERE project_id=?',(old,)).fetchone()[0]==0
        assert c.execute('SELECT COUNT(*) FROM zip_sources WHERE project_id=?',(old,)).fetchone()[0]==0


def test_project_picker_search_excludes_history_but_keeps_new(prior):
    from PySide6.QtCore import QTimer, Qt
    from PySide6.QtWidgets import QApplication, QListWidget, QLineEdit
    from workbox.desktop.compact_ui import CompactPanel
    app = QApplication.instance() or QApplication([])
    s, old, new, task, work, archive = new_round(prior)
    panel = CompactPanel(s)
    observed = []
    def inspect():
        dialog = app.activeModalWidget()
        try:
            dialog.findChild(QLineEdit).setText(task.title)
            widget = dialog.findChild(QListWidget)
            observed.extend((widget.item(i).data(Qt.UserRole),widget.item(i).text()) for i in range(widget.count()))
        finally:
            dialog.reject()
    QTimer.singleShot(25,inspect)
    try:
        assert panel.choose_file_project('同名文件夹') is None
        assert [row[0] for row in observed]==[new] and '重做第2轮' in observed[0][1]
    finally:
        panel.close()


@pytest.mark.skipif(os.name!='nt',reason='positive intake requires native Windows file leases')
def test_new_round_native_retry_receives_files_and_zip_only_in_new_folder(prior,tmp_path):
    s,old,new,task,work,archive=new_round(prior)
    folder=tmp_path/task.title
    (folder/'子目录').mkdir(parents=True)
    (folder/'子目录'/'notes.txt').write_bytes(b'new record')
    with ZipFile(folder/'子目录'/'notes.zip','w') as z: z.writestr('new.txt', 'new record')
    before=historical_rows(s,old),tree(work),tree(archive),tree(folder)
    unverified=s.receive_path(folder,personal_account=ACCOUNT.username)
    assert unverified['personal_folder'] and unverified['needs_choice']
    assert not any(i.get('retry_path') or i.get('candidate_ids') for i in unverified['items'])
    # Native positive remains a verified local, signed-out retry.
    prompt=s.receive_path(folder)
    assert prompt['needs_choice']==2
    received=s.receive_path(folder,new,folder_items=prompt['items'],manual=True)
    assert received['project_ids']==[new]
    assert (received['copied'],received['watching'],received['failed'])==(1,1,0)
    new_dir=Path(s.workspaces.get_workspace(new)['path'])
    for member in ('notes.txt','notes.zip'):
        assert (new_dir/'子目录'/member).read_bytes()==(folder/'子目录'/member).read_bytes()
    assert (historical_rows(s,old),tree(work),tree(archive),tree(folder))==before


def test_bundle_batch_evidence_cannot_select_retired_member(tmp_path):
    from workbox.storage.bundle_analyzer import _match_projects, analyze_bundle
    archive=tmp_path/'项目A-2.zip'
    with ZipFile(archive,'w') as z:
        z.writestr('项目A/a.txt', 'A'); z.writestr('项目B/b.txt', 'B')
    projects=[dict(id=1,name='项目A',batch_id=1,reworked_as_id=3),
              dict(id=2,name='项目B',batch_id=1),
              dict(id=3,name='项目A',batch_id=2)]
    matches,reason=_match_projects(['项目A','项目B'],projects)
    assert matches is None and '历史重做' in reason
    if os.name!='nt': return  # Full archive parsing needs a native read lease.
    plan=analyze_bundle(archive,projects)
    assert plan['state']=='needs-review' and plan['project_ids']==[] and not plan['provision_names']
