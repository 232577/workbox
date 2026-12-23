"""Explicit local rework. No network I/O; a stored historical ID is not a capability."""
from dataclasses import dataclass
from pathlib import Path

from workbox.projects.database import SITE_OPERATION_SQL, WEBSITE_READY_REVIEW_SQL
from workbox.projects.site_task_import import create_site_task_project


@dataclass(frozen=True)
class ReworkPreview:
    old_id: int
    event_id: int
    account: str
    task_id: str
    title: str
    revision: str
    observed: str
    epoch: int


def preview_rework(c, old_id, epoch):
    from workbox.storage.managed_copy_release import assert_no_unrestored_release
    assert_no_unrestored_release(c,old_id)
    if type(old_id) is not int or old_id < 1:
        raise ValueError('需要有效的本机项目编号。')
    row = c.execute(f'''SELECT p.id AS old_id,
            (SELECT MAX(e.id) FROM delivery_events e WHERE e.project_id=p.id) AS event_id,
            o.account_username AS account,o.task_id,o.title,o.revision,
            COALESCE(NULLIF(o.website_observed_at,''),{SITE_OPERATION_SQL}) AS observed
        FROM projects p JOIN original_site_active_projects o ON o.active_project_id=p.id
        JOIN site_task_project_links sl ON sl.task_id=o.task_id AND sl.project_id=p.id
        WHERE p.id=? AND ({WEBSITE_READY_REVIEW_SQL})=1 AND o.return_revision=''
          AND NOT EXISTS(SELECT 1 FROM original_site_bindings b WHERE b.task_id=o.task_id AND b.project_id!=p.id)
          AND NOT EXISTS(SELECT 1 FROM original_site_reworks rw WHERE rw.old_id=p.id)''', (old_id,)).fetchone()
    if row is None:
        raise ValueError('任务、账号、时间或本机交付证据不满足独立重做条件，请刷新核对。')
    return ReworkPreview(**dict(row), epoch=epoch)


def create_rework(service, token, *, confirmed):
    if type(token) is not ReworkPreview or confirmed is not True:
        raise ValueError('请先核对并明确确认作为新项目重做。')
    db, workspaces = service.db, service.workspaces
    created = []
    try:
        with db._ready_lock, db.connect() as c:
            c.execute('BEGIN IMMEDIATE')
            key = (token.account, token.task_id, token.title, token.revision)
            if db._ready_epoch != token.epoch or db._ready_proofs.get(key) != token.observed:
                raise ValueError('登录账号或原站任务已变化，请重新核对。')
            prior = c.execute('''SELECT rw.new_id FROM original_site_reworks rw
                JOIN original_site_active_projects o ON o.active_project_id=rw.new_id
                WHERE rw.old_id=? AND rw.event_id=? AND rw.account=? AND rw.task_id=? AND rw.title=?
                  AND rw.revision=? AND rw.observed=? AND o.available=1 AND o.stage='待制作'
                  AND o.account_username=rw.account AND o.task_id=rw.task_id AND o.revision=rw.revision
                  AND o.title=rw.title''', (token.old_id, token.event_id, *key, token.observed)).fetchone()
            if prior:
                return prior['new_id']
            if token != preview_rework(c, token.old_id, db._ready_epoch):
                raise ValueError('重做预览已过期，没有建立项目。')
            n = c.execute('SELECT COALESCE(MAX(round_number),1)+1 FROM original_site_reworks '
                          'WHERE account=? AND task_id=?', key[:2]).fetchone()[0]
            new = create_site_task_project(c, token.task_id, token.title)
            db._assign_default_project_type(c, [new])
            # Allocate a new sibling, never a child/copy of the old workspace.
            work_root = Path(workspaces.settings()['work_root'])
            dest = workspaces._allocate(work_root, token.title, created)
            workspaces._assert_workspace_history(dict(path=str(dest), group_path=str(dest)))
            c.execute('''INSERT INTO project_workspaces(project_id,path,group_path,batch_id)
                         SELECT id,?,?,batch_id FROM projects WHERE id=?''', (str(dest), str(dest), new))
            c.execute('''INSERT INTO original_site_reworks(old_id,new_id,event_id,account,task_id,title,
                      revision,observed,round_number) VALUES (?,?,?,?,?,?,?,?,?)''',
                      (token.old_id, new, token.event_id, *key, token.observed, n))
            # No existing site submission references the old binding (preview
            # guaranteed it in this write transaction). Preserve historical
            # workload identity via the immutable predecessor row, never by
            # fabricating a remote submission or incrementing the REMOTE round.
            local_clock = token.observed.startswith('site-local:')
            if local_clock:
                c.execute('DELETE FROM original_site_operation_clock WHERE project_id=?', (token.old_id,))
            c.execute('UPDATE original_site_bindings SET project_id=? WHERE project_id=?', (new, token.old_id))
            c.execute('UPDATE site_task_project_links SET project_id=? WHERE task_id=? AND project_id=?',
                      (new, token.task_id, token.old_id))
            if local_clock:
                c.execute('''INSERT INTO original_site_operation_clock(task_id,project_id,active_project_id,
                    account_username,title,revision,stage,round,return_revision,observed_at)
                    SELECT task_id,project_id,project_id,account_username,title,revision,stage,round,return_revision,?
                    FROM original_site_bindings WHERE project_id=?''', (token.observed, new))
        return new
    except BaseException:
        # Never remove existing/nonempty folders on failure.
        for folder in reversed(created):
            try:
                folder.rmdir()
            except OSError:
                pass
        raise
