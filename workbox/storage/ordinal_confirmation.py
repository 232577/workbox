"""Ephemeral, single-use review confirmation for narrow, new ordinary-file receipt."""
from dataclasses import dataclass, field
from pathlib import Path
from threading import Event, Lock
from contextlib import contextmanager
import json
import os
import unicodedata
from uuid import uuid4

from workbox.projects.original_site import _AVAILABLE_BINDINGS, _account, _task
from workbox.storage.native_files import identity, path_is_within, hash_stream
from workbox.team_delivery.contracts import MATERIAL_PREPARATION_STAGES
from workbox.storage.ordinal_intake import review_version_conflict

STALE = '待核对的账号、原站任务、项目或文件已变化，未收录；请重新拖入。'


class ReviewGeneration(Event):
    """Linearize final short commits against delivery of a new local session snapshot."""
    def __init__(self):
        super().__init__()
        self._commit_lock = Lock()

    def set(self):
        with self._commit_lock:
            super().set()

    @contextmanager
    def final_commit(self):
        with self._commit_lock:
            if self.is_set():
                raise ValueError(STALE)
            yield


def _directory_key(path):
    info = path.stat()
    if not path.is_dir() or not info.st_ino:
        raise ValueError(STALE)
    return info.st_dev, info.st_ino


def _file_key(path):
    info = path.stat()
    if not path.is_file() or not info.st_ino or info.st_nlink != 1:
        raise ValueError(STALE)
    return tuple(identity(info))


def _read_binding(db, connection, account, task, project_id):
    _task(account, task)
    db._assert_intake_targets(connection, project_id)
    if not _account(account) or not account.session or task.stage not in MATERIAL_PREPARATION_STAGES:
        raise ValueError(STALE)
    row = connection.execute(_AVAILABLE_BINDINGS + ' AND b.project_id=? AND b.active_project_id=?'
                             ' AND b.task_id=? AND b.title=? AND b.stage=? AND b.revision=? AND b.source_batch_id=?',
                             (_account(account), project_id, project_id, task.id, task.title,
                              task.stage.value, task.revision, task.original_batch_id)).fetchone()
    local = connection.execute('''SELECT p.name,p.batch_id,p.status,b.name AS batch_name,w.path,w.group_path
        FROM projects p JOIN batches b ON b.id=p.batch_id JOIN project_workspaces w ON w.project_id=p.id
        WHERE p.id=? AND w.batch_id=p.batch_id''', (project_id,)).fetchone()
    if (not row or not local or local['status']=='已交付'
            or row['source_batch_name'] != task.original_batch_name
            or (row['website_completed_revision'] and row['website_completed_revision']==row['revision'])):
        raise ValueError(STALE)
    if connection.execute("""SELECT 1 FROM original_site_deliveries d JOIN original_site_bindings b
        ON b.project_id=d.project_id WHERE b.task_id=?
        AND (d.status IN ('pending','needs_check') OR (d.status='completed' AND d.round>=?)) LIMIT 1""",
        (task.id,row['round'])).fetchone():
        raise ValueError('已有正式交付或待核对同步，未执行重新收件。')
    # No new proof, no guessed role, no permissions inferred from display names.
    key = (row['project_id'], row['round'], row['return_revision'], row['source_batch_id'],
           row['source_batch_name'], row['website_completed_revision'], row['website_observed_at'],
           local['name'], local['batch_id'], local['batch_name'], local['status'],
           local['path'], local['group_path'])
    return key, local, row


@dataclass(frozen=True, slots=True)
class ReviewChoice:
    project_id: int
    account: object = field(repr=False)
    task: object = field(repr=False)
    generation: ReviewGeneration = field(repr=False)
    source: Path
    source_key: tuple = field(repr=False)
    source_digest: str = field(repr=False)
    directory: Path
    directory_key: tuple = field(repr=False)
    binding_key: tuple = field(repr=False)
    route_ids: tuple
    label: str
    used: Event = field(default_factory=Event, repr=False, compare=False)
    # Folder receipts reuse the exact same publication/rollback protocol,
    # restricting destination to a previously verified relative parent.
    relative_path: Path | None = None
    target_parent_key: tuple | None = field(default=None, repr=False)
    source_root: Path | None = None
    source_root_key: tuple | None = field(default=None, repr=False)

    @property
    def target(self):
        return self.directory / (self.relative_path if self.relative_path is not None else self.source.name)


class ReceiptGuard:
    """Called inside the same SQLite writer transaction that registers a new file."""
    def __init__(self, db, choice, cancellation):
        self.db, self.choice, self.cancellation = db, choice, cancellation
        self.marker = self.marker_identity = None
        self.temp = None
        self.prepared = None
        self.gate_entered = self.committed = self.cleanup_failed = False

    def is_set(self):
        return self.choice.generation.is_set() or bool(self.cancellation and self.cancellation.is_set())

    def validate(self, connection, *, before_copy=True, check_sources=True):
        # Import lazily: workspace_manager also uses this protocol.
        from workbox.storage.workspace_manager import _path
        if self.is_set():
            raise ValueError(STALE)
        c = self.choice
        if review_version_conflict(c.source.name, c.task.title):
            raise ValueError('文件与原站任务的明确版本不同，本次未收录。')
        key, local, _ = _read_binding(self.db, connection, c.account, c.task, c.project_id)
        if (key != c.binding_key or _path(local['path']) != c.directory
                or _directory_key(c.directory) != c.directory_key
                or _file_key(_path(c.source)) != c.source_key):
            raise ValueError(STALE)
        if c.relative_path is not None:
            relative = c.relative_path
            if (relative.is_absolute() or not relative.parts or '..' in relative.parts
                    or relative.name != c.source.name or any(':' in part for part in relative.parts)
                    or not _path(c.target.parent).is_relative_to(c.directory)
                    or _directory_key(_path(c.target.parent)) != c.target_parent_key
                    or c.source_root is None or not _path(c.source).is_relative_to(_path(c.source_root))
                    or _directory_key(_path(c.source_root)) != c.source_root_key):
                raise ValueError(STALE)
        if check_sources and any(path_is_within(c.source, row[0]) for row in connection.execute(
                'SELECT path FROM project_workspaces UNION SELECT group_path FROM project_workspaces '
                'UNION SELECT path FROM workflow_archive_roots UNION SELECT path FROM document_history_roots')):
            raise ValueError('此入口只收独立来源副本，不能将现有项目目录中的材料重新归属。')
        if check_sources:
            # Textual UNIQUE constraints alone cannot exclude a physically
            # identical directory exposed via another path spelling (8.3, alias),
            # nor an accidentally nested project root.
            for other in connection.execute('SELECT path FROM project_workspaces WHERE project_id!=?', (c.project_id,)):
                if path_is_within(c.directory, other['path']) or path_is_within(other['path'], c.directory):
                    raise ValueError('目标工作目录与其他项目目录重叠，未收录。')
        if before_copy:
            if (c.target.exists() or connection.execute('SELECT 1 FROM work_files WHERE path=? COLLATE NOCASE',
                                                        (str(c.target),)).fetchone()):
                raise ValueError('目标已有同名材料或记录；本次未收录，不覆盖旧稿。')
            # Normal intake deliberately distinguishes subfolders/current versions.
            # This narrower confirmation path must not create another receipt merely
            # because a previous matching work/history file is outside the root.
            def comparison_name(value):
                return unicodedata.normalize('NFKC', Path(value).name).casefold()
            name = comparison_name(c.source)
            for record in connection.execute('''SELECT filename,source_path,path,sha256,size FROM work_files
                                                   WHERE project_id=?''', (c.project_id,)):
                if (name in {comparison_name(record[key]) for key in ('filename','source_path','path')}
                        or (record['source_path'].casefold()==str(c.source).casefold()
                            and record['sha256']==c.source_digest and record['size']==c.source_key[2])):
                    raise ValueError('此项目已有同名工作或历史材料记录，本次未收录。')

    def verify_source_content(self, digest, size):
        if digest != self.choice.source_digest or size != self.choice.source_key[2]:
            raise ValueError('来源文件内容已经变化，请重新拖入核对。')

    def begin_publication(self, connection, lifetime, lease, digest, size):
        """After long verified copy. Record an orphan witness, then hold the short gate."""
        from workbox.storage.workspace_manager import _path
        c = self.choice
        if publication_pending(self.db):
            raise RuntimeError('已有待恢复发布记录，未执行新的收件。')
        self.temp = lease.path
        root = marker_directory(self.db)
        root.mkdir(exist_ok=True)
        _path(root)
        self.marker = root / (uuid4().hex + '.json')
        payload = dict(protocol=1, project_id=c.project_id, task_id=c.task.id,
                       target=str(c.target), temporary=str(lease.path),
                       identity=identity(os.fstat(lease.stream.fileno())), sha256=digest, size=size)
        with self.marker.open('x', encoding='utf-8') as out:
            json.dump(payload, out, ensure_ascii=False)
            out.flush()
            os.fsync(out.fileno())
            info = os.fstat(out.fileno())
            self.marker_identity = (info.st_dev, info.st_ino)
        # The marker is in place before any target publication. A revoked token
        # cannot get past the final gate even if it changed while fsync ran.
        lifetime.enter_context(c.generation.final_commit())
        if isinstance(self.cancellation, ReviewGeneration):
            lifetime.enter_context(self.cancellation.final_commit())
        self.gate_entered = True
        self.validate(connection, check_sources=False)
        self.prepared = lease

    def abort_preparation(self, lease):
        """Delete only our exact verified handle; never infer by path."""
        if self.committed:
            return
        try:
            lease.remove_after_verified_commit()
        except BaseException:
            self.cleanup_failed = True
            raise RuntimeError('收件副本清理未完成；未登记材料，请保留核对记录和现场。')
        finally:
            self.prepared = None

    def close_published(self):
        # Callback while exact verified lease is still live and before gate release.
        if self.prepared is not None and not self.committed and not self.cleanup_failed:
            self.abort_preparation(self.prepared)

    def commit(self, connection):
        if not self.gate_entered or self.is_set():
            raise ValueError(STALE)
        try:
            connection.execute('PRAGMA busy_timeout=250')
            connection.commit()
        except BaseException:
            # Outcome may be uncertain. Never delete a file which might already
            # be registered; the durable witness remains and stops new writes.
            self.cleanup_failed = True
            raise
        self.committed = True

    def finish_marker(self):
        if not self.marker or self.cleanup_failed:
            return
        # Never infer permission to delete a file at a path. A surviving or
        # uninspectable temporary/target is evidence and blocks further writes.
        try:
            if not self.committed and (self.temp.exists() or self.choice.target.exists()):
                return
            info = self.marker.lstat()
            if not self.marker.is_symlink() and (info.st_dev,info.st_ino)==self.marker_identity:
                self.marker.unlink()
        except OSError:
            pass


def marker_directory(db):
    return db.path.parent / 'number-review-publication'


def publication_pending(db):
    root = marker_directory(db)
    try:
        from workbox.storage.native_files import plain_path
        plain_path(root)
        return root.exists() and any(root.iterdir())
    except (OSError, ValueError):
        return True


def prepare_choices(service, path, routing, scope, cancel_event=None):
    """Only already bound, live, ordinary, independent-source targets can be chosen."""
    from workbox.storage.workspace_manager import _path
    if (not scope or not routing.get('number_review')
            or Path(path).suffix.casefold() not in {'.docx', '.pdf', '.txt'}):
        return ()
    snapshot, generation = scope
    if (not isinstance(generation, ReviewGeneration) or generation.is_set()
            or snapshot is None or not _account(snapshot.account)
            or _account(snapshot.account) != routing.get('review_account')):
        return ()
    account = snapshot.account
    tasks = {t.id:t for t in snapshot.tasks if t.owner_id==account.id
             and t.stage in MATERIAL_PREPARATION_STAGES}
    if len({t.id for t in snapshot.tasks}) != len(snapshot.tasks):
        return ()
    choices = []
    # No Qt state is queried on the worker; use only the two captured events.
    class PreviewCancellation:
        def is_set(self):
            return generation.is_set() or bool(cancel_event and cancel_event.is_set())
    try:
        source = _path(path)
        source_key = _file_key(source)
        # Detect a same-size, same-inode replacement even if mtime was restored.
        # Hash the default data stream in the worker, then compare it again under
        # the original Windows source lease before any bytes can be published.
        with source.open('rb') as review_stream:
            if tuple(identity(os.fstat(review_stream.fileno()))) != source_key:
                return ()
            source_digest, size = hash_stream(review_stream, cancel_event=PreviewCancellation())
        if _file_key(source) != source_key or size != source_key[2]:
            return ()
        route_ids = tuple(sorted(r['id'] for r in routing['candidates']))
        with service.db.connect() as conn:
            conn.execute('BEGIN')
            for r in routing['candidates']:
                task = tasks.get(r.get('original_task_id'))
                if task is None or r.get('original_account_username') != _account(account):
                    continue  # Local-only and other-account rows cannot authorize a write.
                try:
                    key, local, row = _read_binding(service.db, conn, account, task, r['id'])
                    directory = _path(local['path'])
                    choice = ReviewChoice(r['id'], account, task, generation, source, source_key,
                        source_digest, directory, _directory_key(directory), key, route_ids,
                        f"本机 #{r['id']}：{local['name']} ｜ 原站 #{task.id}：{task.title} ｜ 第{row['round']}轮\n"
                        f"原站批次：{row['source_batch_name'] or '未标注'} [{row['source_batch_id'] or '未标注'}] ｜ 本机批次：{local['batch_name']}")
                    ReceiptGuard(service.db, choice, None).validate(conn)
                    choices.append(choice)
                except (OSError, KeyError, ValueError, RuntimeError):
                    continue
    except (OSError, KeyError, ValueError, RuntimeError):
        return ()
    return tuple(choices) if not PreviewCancellation().is_set() else ()
