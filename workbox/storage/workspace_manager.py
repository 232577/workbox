"""本地项目目录与保留原件的文件收录。"""

from __future__ import annotations

import hashlib
import ctypes
import json
import os
import re
import stat
import struct
import threading
import uuid
from collections import OrderedDict
from contextlib import ExitStack
from functools import partial, wraps
from pathlib import Path
from zipfile import BadZipFile, ZipFile

from workbox.storage.native_files import (
    ZipLease, cancelled, hash_named_streams as _hash_named_streams, hash_stream as _hash_stream,
    identity, plain_path, path_is_within,
)
from workbox.storage.intake_log import FileIntakeLog
from workbox.storage.first_run import (
    initialize as initialize_first_run,
    setup_required as read_setup_required,
    complete as complete_first_run,
)
from workbox.projects.workflow_policy import (
    DEFAULTS as POLICY_DEFAULTS,
    read_policy,
    validate as validate_policy,
)
from workbox.storage.document_versions import DocumentVersions
from workbox.projects.archive_facts import material_archive_signature, valid_material_streams


MAX_PROJECTS_PER_WORKSPACE_CALL = 500


def _workspace_operation(method):
    @wraps(method)
    def guarded(self, *args, **kwargs):
        with self.db._operation_lock:
            return method(self, *args, **kwargs)
    return guarded


SCHEMA = '''
CREATE TABLE IF NOT EXISTS workflow_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS workflow_archive_roots (
    path TEXT PRIMARY KEY COLLATE NOCASE,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
CREATE TABLE IF NOT EXISTS project_workspaces (
    project_id INTEGER PRIMARY KEY REFERENCES projects(id),
    path TEXT NOT NULL COLLATE NOCASE UNIQUE,
    group_path TEXT NOT NULL, batch_id INTEGER NOT NULL REFERENCES batches(id)
);
CREATE TABLE IF NOT EXISTS work_files (
    id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES projects(id),
    source_path TEXT NOT NULL, path TEXT NOT NULL COLLATE NOCASE,
    filename TEXT NOT NULL, size INTEGER NOT NULL, sha256 TEXT NOT NULL,
    mtime_ns INTEGER NOT NULL,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    UNIQUE(project_id,path,sha256)
);
CREATE INDEX IF NOT EXISTS idx_work_files_project_hash ON work_files(project_id,sha256);
'''


def _is_remote_path(path):
    if str(path).startswith('\\\\'):
        return True
    if os.name != 'nt':
        return False
    api = ctypes.WinDLL('kernel32', use_last_error=True)
    api.GetDriveTypeW.argtypes = [ctypes.c_wchar_p]
    api.GetDriveTypeW.restype = ctypes.c_uint
    return api.GetDriveTypeW(path.anchor) == 4


def _path(value, *, allow_network=False):
    if not isinstance(value, (str, Path)) or not str(value).strip():
        raise ValueError('请选择本机有效路径。')
    # 在转为绝对路径前检查，避免把网络或设备路径折叠为本机路径。
    if not allow_network and str(value).startswith(('\\\\', '//')):
        raise ValueError('不接受网络路径或设备路径。')
    path = plain_path(value, allow_network=allow_network)
    if not allow_network and _is_remote_path(path):
        raise ValueError('不接受映射的网络磁盘，请选择本机目录。')
    return path


def _assert_intake_stream_set(lease, expected):
    if expected is not None and list(expected) != lease.named_stream_names():
        raise RuntimeError('材料的命名数据流在登记期间发生变化，未完成收录。')


def _zip_structure(stream, cancel_event=None):
    """只核对中央目录和本地成员结构，不解压或声称通过 CRC 校验。"""
    try:
        stream.seek(0)
        if stream.read(4) not in (b'PK\x03\x04', b'PK\x05\x06'):
            raise ValueError('没有可识别的 ZIP 文件头。')
        with ZipFile(stream) as archive:
            entries = archive.infolist()
            ranges = []
            for entry in entries:
                cancelled(cancel_event)
                offset = entry.header_offset
                if offset < 0 or offset + 30 > archive.start_dir:
                    raise ValueError('ZIP 成员偏移无效。')
                stream.seek(offset)
                header = stream.read(30)
                if len(header) != 30 or header[:4] != b'PK\x03\x04':
                    raise ValueError('ZIP 成员头不完整。')
                name_size, extra_size = struct.unpack_from('<HH', header, 26)
                local_name = stream.read(name_size)
                flags, method = struct.unpack_from('<HH', header, 6)
                try:
                    decoded_name = local_name.decode('utf-8' if flags & 0x800 else 'cp437')
                except UnicodeDecodeError as error:
                    raise ValueError('ZIP 成员文件名编码无效。') from error
                if decoded_name != entry.orig_filename or method != entry.compress_type:
                    raise ValueError('ZIP 本地成员与中央目录不一致。')
                end = offset + 30 + name_size + extra_size + entry.compress_size
                if end > archive.start_dir:
                    raise ValueError('ZIP 成员数据超出中央目录边界。')
                ranges.append((offset, end))
            ranges.sort()
            if any(left[1] > right[0] for left, right in zip(ranges, ranges[1:])):
                raise ValueError('ZIP 成员数据存在重叠。')
    except (BadZipFile, EOFError, struct.error) as error:
        raise ValueError('ZIP 中央目录或成员结构不完整。') from error
    finally:
        stream.seek(0)


def copy_verified(source, target, *, cancel_event=None, progress=None, require_zip=False,
                  expected_named_streams=None, destination_leases=None, allow_network_destination=False):
    """稳定读取原件，校验副本，再以无覆盖的原子改名发布。原件始终保留。"""
    preserve_named_streams = expected_named_streams is not None
    source = _path(source, allow_network=True)
    target = _path(target, allow_network=allow_network_destination)
    cancelled(cancel_event)
    if not source.is_file():
        raise ValueError('请选择本机普通文件，不能收录目录。')
    if source == target or target.exists():
        raise FileExistsError('目标已存在，不覆盖已有文件。')
    target.parent.mkdir(parents=True, exist_ok=True)
    _path(target.parent, allow_network=allow_network_destination)
    temporary = target.parent / ('~$workbox-' + uuid.uuid4().hex + '.partial')
    created_identity = None
    try:
        with ZipLease(source, movable=False) as lease, ExitStack() as stream_leases:
            before = os.fstat(lease.stream.fileno())
            if require_zip:
                _zip_structure(lease.stream, cancel_event)
            zone = None if preserve_named_streams else lease.zone_metadata()
            digest, size = hashlib.sha256(), 0
            lease.stream.seek(0)
            with temporary.open('xb') as output:
                opened = os.fstat(output.fileno())
                if not opened.st_ino:
                    raise OSError('无法核对临时副本的文件标识，未发布。')
                created_identity = (opened.st_dev, opened.st_ino)
                while True:
                    cancelled(cancel_event)
                    block = lease.stream.read(1024 * 1024)
                    if not block:
                        break
                    output.write(block)
                    digest.update(block)
                    size += len(block)
                    if progress:
                        progress(size, before.st_size)
                output.flush()
                os.fsync(output.fileno())
                cancelled(cancel_event)
                if size != before.st_size or identity(before) != identity(os.fstat(lease.stream.fileno())):
                    raise RuntimeError('读取期间文件发生变化，副本未发布。')
                if zone is not None:
                    with open(str(temporary) + ':Zone.Identifier', 'xb') as stream:
                        stream.write(zone)
                        stream.flush()
                        os.fsync(stream.fileno())
                if preserve_named_streams:
                    named_streams = _hash_named_streams(
                        lease, stream_leases, cancel_event=cancel_event, copy_to=temporary)
                    if named_streams != expected_named_streams:
                        raise RuntimeError('材料的命名数据流在复制期间变化，副本未发布。')
                os.utime(temporary, ns=(before.st_atime_ns, before.st_mtime_ns))
            with ExitStack() as verified_leases:
                copied = verified_leases.enter_context(ZipLease(temporary, allow_network_move=allow_network_destination))
                if (copied.initial.st_dev, copied.initial.st_ino) != created_identity:
                    raise RuntimeError('临时副本在校验前被替换，未发布。')
                copied_digest, copied_size = _hash_stream(copied.stream, cancel_event=cancel_event)
                if (copied_digest, copied_size) != (digest.hexdigest(), size):
                    raise RuntimeError('副本校验不一致，未完成收录。')
                if preserve_named_streams:
                    copied_streams = _hash_named_streams(copied, verified_leases, cancel_event=cancel_event)
                    if copied_streams != named_streams or list(named_streams) != lease.named_stream_names():
                        raise RuntimeError('副本命名数据流核对不一致，副本未发布。')
                elif copied.zone_metadata() != zone:
                    raise RuntimeError('文件来源标记未能保留，副本未发布。')
                cancelled(cancel_event)
                # 用校验默认数据流的同一句柄发布，且不覆盖已有目标。
                copied.rename_to(_path(target, allow_network=allow_network_destination))
                created_identity = None
                published = os.fstat(copied.stream.fileno())
                metadata = dict(path=str(target), source_path=str(source), filename=source.name,
                                size=size, sha256=copied_digest, mtime_ns=published.st_mtime_ns,
                                identity=identity(published))
                if destination_leases is not None:
                    # 调用方将刚核验的文件和数据流租约保留至登记事务结束。
                    destination_leases.enter_context(verified_leases.pop_all())
                    metadata['_verified_copy_lease'] = copied
                    metadata['_verified_named_streams'] = expected_named_streams
                return metadata
    finally:
        if created_identity is not None:
            try:
                with ZipLease(temporary, allow_network_move=allow_network_destination) as owned:
                    if (owned.initial.st_dev, owned.initial.st_ino) == created_identity:
                        owned.remove_after_verified_commit()
            except (OSError, RuntimeError, ValueError):
                # 路径失效、被替换或占用时保留现场及原异常。
                pass


def _folder_name(name):
    value = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', name).strip().rstrip('. ')
    if not value:
        value = '未命名项目'
    if value.split('.')[0].upper() in {'CON', 'PRN', 'AUX', 'NUL', *(f'COM{i}' for i in range(1, 10)), *(f'LPT{i}' for i in range(1, 10))}:
        value = '_' + value
    return value[:160].rstrip('. ')


class WorkspaceManager:
    @staticmethod
    def _delivered_file_archive(connection, project_id, directory, saved, digest, size, streams):
        """Resolve only the same file in this project's current valid manual delivery."""
        if connection.execute("""SELECT 1 FROM sqlite_master WHERE type='table'
                AND name='project_delivery_archives'""").fetchone() is None:
            return None
        archived = connection.execute("""SELECT a.path, a.source_root, a.manifest, a.signature
            FROM projects p JOIN delivery_events e ON e.project_id=p.id
            JOIN project_delivery_archives a ON a.project_id=p.id AND a.path=e.archive_path
                AND a.signature=e.archive_signature
            WHERE p.id=? AND p.status='已交付' AND p.delivered_zip_id IS NULL
                AND p.delivered_at=e.occurred_at AND e.kind='manual-files'
                AND e.id=(SELECT MAX(d.id) FROM delivery_events d WHERE d.project_id=p.id)
                AND COALESCE((SELECT v.voided FROM delivery_event_actions v
                    WHERE v.event_id=e.id ORDER BY v.id DESC LIMIT 1), 0)=0""", (project_id,)).fetchone()
        if archived is None or _path(archived['source_root']) != directory:
            return None
        relative = saved.relative_to(directory).as_posix()
        try:
            manifest = json.loads(archived['manifest'])
            entries = [entry for entry in manifest if entry['path'].casefold() == relative.casefold()]
            if material_archive_signature(manifest) != archived['signature'] or len(entries) > 1:
                raise ValueError
            if not entries:
                return None
            entry = entries[0]
            expected = entry.get('streams', {})
            if ('streams' in entry and not valid_material_streams(expected)
                    or entry['path'] != relative):
                raise ValueError
        except (AttributeError, KeyError, TypeError, ValueError) as error:
            raise ValueError('原交付归档清单不完整或文件归属不唯一，未恢复。') from error
        if (entry.get('sha256'), entry.get('size')) != (digest, size):
            return None
        if streams is None or streams != expected:
            raise ValueError('无法确认文件的命名数据流与原交付相同，未恢复。')
        root = _path(archived['path'])
        registered_roots = [_path(row['path']) for row in connection.execute(
            'SELECT path FROM workflow_archive_roots')]
        if not any(root != parent and root.is_relative_to(parent) for parent in registered_roots):
            raise ValueError('原交付归档不在已登记的归档目录内，未恢复。')
        archived_file = _path(root / relative)
        if (not archived_file.is_relative_to(root) or archived_file.is_relative_to(directory)
                or not archived_file.is_file()):
            raise ValueError('原交付归档中的文件已缺失或路径异常，未恢复。')
        return archived_file

    def __init__(self, service):
        self.service, self.db = service, service.db
        if not hasattr(self.db, '_operation_lock'):
            self.db._operation_lock = threading.RLock()
        with self.db.connect() as connection:
            initialize_first_run(connection)
        with self.db.connect() as connection:
            connection.executescript(SCHEMA)
        self.intake_log = FileIntakeLog(self.db)
        # 默认归档可能已在首次配置前使用；升级时也保留已保存的当前目录。
        roots = {str(self.db.path.parent / 'ZIP归档'), self.settings()['archive_root']}
        with self.db.connect() as connection:
            connection.executemany('INSERT OR IGNORE INTO workflow_archive_roots(path) VALUES (?)',
                                   [(str(Path(os.path.abspath(root))),) for root in sorted(roots)])
        self.document_versions = DocumentVersions(self.db)

    def setup_required(self):
        with self.db.connect() as connection:
            return read_setup_required(connection)

    def settings(self):
        defaults = dict(work_root=str(self.db.path.parent / '工作项目'),
                        archive_root=str(self.db.path.parent / 'ZIP归档'), stable_seconds=10,
                        **POLICY_DEFAULTS)
        with self.db.connect() as connection:
            for row in connection.execute('SELECT key,value FROM workflow_settings'):
                if row['key'] in defaults:
                    defaults[row['key']] = json.loads(row['value'])
        return defaults

    def archive_roots(self):
        """供自动扫描持续排除当前和历史归档目录，不迁移或删除历史内容。"""
        with self.db.connect() as connection:
            return [row['path'] for row in connection.execute('SELECT path FROM workflow_archive_roots ORDER BY rowid')]

    def history_roots(self):
        """固定登记的文稿历史位置，不随工作根设置改变。"""
        with self.db.connect() as connection:
            return [row['path'] for row in connection.execute('SELECT path FROM document_history_roots ORDER BY id')]

    def assert_current_source(self, path):
        source = _path(path, allow_network=True)
        if any(path_is_within(source, Path(root)) for root in self.history_roots()):
            raise ValueError('历史文稿仅供查看；如需重新收录，请先复制到独立来源位置。')

    def _assert_workspace_history(self, workspace):
        roots = [Path(path) for path in self.history_roots()]
        if any(self._overlap(Path(workspace[key]), root) for key in ('path', 'group_path') for root in roots):
            raise ValueError('项目或分组目录与文稿历史区重叠，未收录或创建项目。')

    @staticmethod
    def _overlap(left, right):
        return left == right or left.is_relative_to(right) or right.is_relative_to(left)

    def configure(self, work_root, archive_root, stable_seconds=10, *, auto_create_projects=None,
                  auto_deliver_zip=None, zip_delivery_min_files=None, complete_setup=False):
        if type(complete_setup) is not bool:
            raise ValueError('首次设置完成标记必须是布尔值。')
        policy_changes = dict(auto_create_projects=auto_create_projects, auto_deliver_zip=auto_deliver_zip,
                              zip_delivery_min_files=zip_delivery_min_files)
        validate_policy({key: POLICY_DEFAULTS[key] if value is None else value
                         for key, value in policy_changes.items()})
        work, archive = _path(work_root), _path(archive_root)
        if self._overlap(work, archive):
            raise ValueError('工作目录与 ZIP 归档目录必须独立，不能相同或互相包含。')
        if type(stable_seconds) is not int or not 5 <= stable_seconds <= 300:
            raise ValueError('稳定等待时间应为 5 至 300 秒。')
        settings = dict(work_root=str(work), archive_root=str(archive), stable_seconds=stable_seconds)
        with self.db.connect() as connection:
            connection.execute('BEGIN IMMEDIATE')
            for row in connection.execute('SELECT path FROM document_history_roots'):
                history_root = Path(row['path'])
                if work == history_root or work.is_relative_to(history_root) or self._overlap(archive, history_root):
                    raise ValueError('工作根目录不能位于文稿历史区内，归档库不能与文稿历史区重叠。')
            read_setup_required(connection)
            policy = read_policy(connection)
            policy.update({key: value for key, value in policy_changes.items() if value is not None})
            settings.update(policy)
            history = [Path(row['path']) for row in connection.execute('SELECT path FROM workflow_archive_roots')]
            if any(self._overlap(work, root) for root in history):
                raise ValueError('工作目录不能与当前或历史 ZIP 归档目录相同或互相包含。')
            for row in connection.execute('SELECT path,group_path FROM project_workspaces'):
                if work == Path(row['path']) or work.is_relative_to(Path(row['path'])):
                    raise ValueError('工作根目录不能等于或位于已有项目工作目录内部。')
                if any(self._overlap(archive, Path(row[key])) for key in ('path', 'group_path')):
                    raise ValueError('ZIP 归档目录不能与已登记的项目工作目录或分组目录相同或互相包含。')
            for root in (work, archive):
                root.mkdir(parents=True, exist_ok=True)
                _path(root)
            connection.execute('INSERT OR IGNORE INTO workflow_archive_roots(path) VALUES (?)', (str(archive),))
            connection.executemany('INSERT INTO workflow_settings(key,value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',
                                   [(key, json.dumps(value, ensure_ascii=False)) for key, value in settings.items()])
            if complete_setup:
                complete_first_run(connection)
        return settings

    def get_workspace(self, project_id):
        with self.db.connect() as connection:
            row = connection.execute('SELECT w.*,p.name FROM project_workspaces w JOIN projects p ON p.id=w.project_id WHERE w.project_id=?', (project_id,)).fetchone()
            return dict(row) if row else None

    def list_workspaces(self, include_archived=False):
        with self.db.connect() as connection:
            sql = 'SELECT w.*,p.name FROM project_workspaces w JOIN projects p ON p.id=w.project_id LEFT JOIN project_details d ON d.project_id=p.id'
            sql += ' WHERE NOT EXISTS (SELECT 1 FROM project_merges m WHERE m.source_id=p.id)'
            if not include_archived:
                sql += ' AND d.archived_at IS NULL'
            return [dict(row) for row in connection.execute(sql + ' ORDER BY p.id')]

    @staticmethod
    def _allocate(parent, name, created):
        parent = _path(parent)
        parent.mkdir(parents=True, exist_ok=True)
        base, suffix = _folder_name(name), 1
        while True:
            candidate = _path(parent / (base if suffix == 1 else f'{base} ({suffix})'))
            if not candidate.is_relative_to(parent):
                raise ValueError('目录超出指定工作目录。')
            try:
                candidate.mkdir()
                created.append(candidate)
                return candidate
            except FileExistsError:
                suffix += 1

    @_workspace_operation
    def ensure_projects(self, project_ids):
        if (not project_ids or len(project_ids) > MAX_PROJECTS_PER_WORKSPACE_CALL
                or any(type(pid) is not int or pid < 1 for pid in project_ids)):
            raise ValueError('请选择 1 至 500 个有效项目。')
        ids = list(dict.fromkeys(project_ids))
        groups, result, created = OrderedDict(), {}, []
        try:
            with self.db.connect() as connection:
                connection.execute('BEGIN IMMEDIATE')
                for pid in ids:
                    self.db._assert_projects_editable(connection, pid)
                    row = connection.execute('SELECT id,name,batch_id FROM projects WHERE id=?', (pid,)).fetchone()
                    if row is None:
                        raise KeyError('项目不存在。')
                    groups.setdefault(row['batch_id'], []).append(dict(row))
                root = _path(self.settings()['work_root'])
                for batch_id, rows in groups.items():
                    # 已合并项目的路径用于保护旧材料，不能再为同批项目分配目录。
                    existing = connection.execute('''SELECT w.* FROM project_workspaces w WHERE w.batch_id=?
                        AND NOT EXISTS (SELECT 1 FROM project_merges m WHERE m.source_id=w.project_id)
                        ORDER BY w.project_id LIMIT 1''', (batch_id,)).fetchone()
                    group = _path(existing['group_path']) if existing else None
                    if existing:
                        self._assert_workspace_history(existing)
                    multiple = len(rows) > 1
                    for row in rows:
                        registered = connection.execute('SELECT project_id,path,group_path FROM project_workspaces WHERE project_id=?', (row['id'],)).fetchone()
                        if registered:
                            self._assert_workspace_history(registered)
                            _path(registered['path'])
                            result[row['id']] = dict(registered)
                            continue
                        if multiple and group is None:
                            group = self._allocate(root, rows[0]['name'], created)
                        path = self._allocate(group if multiple or existing else root, row['name'], created)
                        if group is None:
                            group = path
                        self._assert_workspace_history(dict(path=str(path), group_path=str(group)))
                        connection.execute('INSERT INTO project_workspaces(project_id,path,group_path,batch_id) VALUES (?,?,?,?)',
                                           (row['id'], str(path), str(group), batch_id))
                        result[row['id']] = dict(project_id=row['id'], path=str(path), group_path=str(group))
            return [result[pid] for pid in ids]
        except BaseException:
            for path in reversed(created):
                try:
                    path.rmdir()
                except (OSError, ValueError):
                    pass
            raise

    @_workspace_operation
    def archive_existing(self, project_id, work_file_id, *, confirmed=False, cancel_event=None):
        if confirmed is not True:
            raise ValueError('将文稿移入历史必须由你明确确认。')
        if type(project_id) is not int or project_id < 1 or type(work_file_id) is not int or work_file_id < 1:
            raise ValueError('项目或工作文件编号无效。')
        workspace = self.get_workspace(project_id)
        if workspace is None:
            raise ValueError('项目尚未登记工作目录。')
        self._assert_workspace_history(workspace)
        with self.document_versions.operation(project_id) as versions:
            cancelled(cancel_event)
            versions.prepare_existing(work_file_id)
            with self.db.connect() as connection:
                connection.execute('BEGIN IMMEDIATE')
                self.db._assert_projects_editable(connection, project_id)
                return versions.archive_existing(connection, work_file_id, cancel_event=cancel_event)

    @_workspace_operation
    def import_file(self, source, project_id, *, cancel_event=None, progress=None, routing=None, relative_path=None):
        if type(project_id) is not int or project_id < 1:
            raise ValueError('请先明确选择文件所属项目。')
        with self.document_versions.operation(project_id) as versions:
            return self._import_file(source, project_id, cancel_event=cancel_event, progress=progress,
                                     routing=routing, relative_path=relative_path, versions=versions)

    def _import_file(self, source, project_id, *, cancel_event=None, progress=None, routing=None, relative_path=None, versions):
        if type(project_id) is not int or project_id < 1:
            raise ValueError('请先明确选择文件所属项目。')
        source = _path(source, allow_network=True)
        self.assert_current_source(source)
        if not source.is_file():
            raise ValueError('请选择本机普通文件，不能收录目录。')
        with self.db.connect() as connection:
            self.db._assert_projects_editable(connection, project_id)
        workspace = self.get_workspace(project_id) or self.ensure_projects([project_id])[0]
        self._assert_workspace_history(workspace)
        directory = _path(workspace['path'])
        directory.mkdir(parents=True, exist_ok=True)
        relative = Path(relative_path) if relative_path is not None else None
        if relative is not None:
            if (relative.is_absolute() or not relative.parts or '..' in relative.parts
                    or relative.name != source.name or any(':' in part for part in relative.parts)):
                raise ValueError('收录相对路径无效，不能越出项目工作目录或改写文件名。')
            parent = _path(directory / relative.parent)
            if not parent.is_relative_to(directory):
                raise ValueError('收录相对路径超出项目工作目录。')
            parent.mkdir(parents=True, exist_ok=True)
            _path(parent)
        else:
            parent = directory
        ordinary = source.suffix.casefold() != '.zip'
        in_workspace = source.is_relative_to(directory)
        own_copy = None
        try:
            with ZipLease(source, movable=False) as lease, ExitStack() as stream_leases:
                digest, size = _hash_stream(lease.stream, cancel_event=cancel_event)
                named_streams = (_hash_named_streams(lease, stream_leases, cancel_event=cancel_event)
                                 if ordinary and not _is_remote_path(source) else None)
                copy_material = (copy_verified if named_streams is None
                                 else partial(copy_verified, expected_named_streams=named_streams,
                                              destination_leases=stream_leases))
                if not in_workspace and ordinary and not (parent / source.name).exists():
                    destination = parent / source.name
                    with self.db.connect() as recovery_db:
                        previous = recovery_db.execute("""SELECT w.* FROM work_files w WHERE w.project_id=?
                            AND w.path=? AND NOT EXISTS(SELECT 1 FROM work_file_supersessions h
                                WHERE h.old_file_id=w.id) ORDER BY w.id DESC LIMIT 1""",
                            (project_id, str(destination))).fetchone()
                        if previous and (previous['sha256'], previous['size']) != (digest, size):
                            archived = self._delivered_file_archive(recovery_db, project_id, directory, destination,
                                previous['sha256'], previous['size'], {})
                            if archived:
                                with ZipLease(archived, movable=False) as held:
                                    if (_hash_stream(held.stream, cancel_event=cancel_event)
                                            != (previous['sha256'], previous['size']) or held.named_stream_names()):
                                        raise ValueError("Archived prior revision does not match its record")
                                    # Restore the previous validated baseline so normal history rotation can
                                    # preserve its identity. A later intake failure leaves this valid copy in place.
                                    copy_verified(archived, destination, cancel_event=cancel_event,
                                                  expected_named_streams={})
                if not in_workspace and ordinary and (parent / source.name).exists():
                    versions.prepare_history(parent / source.name, digest, size)
                with self.db.connect() as connection:
                    connection.execute('BEGIN IMMEDIATE')
                    self.db._assert_projects_editable(connection, project_id)
                    project_name = connection.execute('SELECT name FROM projects WHERE id=?', (project_id,)).fetchone()[0]
                    def record(file_row, status):
                        decision = routing or {}
                        self.intake_log.append(source, status, project_id=project_id, project_name=project_name,
                            target_path=file_row['path'], sha256=digest, work_file_id=file_row['id'],
                            basis=decision.get('basis', '调用方指定项目'),
                            candidate_ids=decision.get('candidate_ids', ()), manual=decision.get('manual'),
                            connection=connection)
                    for row in connection.execute('''SELECT * FROM work_files w
                        WHERE project_id=? AND sha256=? AND size=? AND NOT EXISTS(
                            SELECT 1 FROM work_file_supersessions h WHERE h.old_file_id=w.id) ORDER BY id''',
                        (project_id, digest, size)):
                        saved = _path(row['path'])
                        if ordinary and not in_workspace and saved != parent / source.name:
                            # 历史副本内容相同也不是当前稿；本次收件应恢复标准名。
                            continue
                        if Path(row['source_path']).name.casefold() != source.name.casefold():
                            continue
                        if relative is not None and saved.parent != parent:
                            continue
                        exact = ordinary and saved.is_relative_to(directory) and saved == parent / source.name
                        archived = (self._delivered_file_archive(connection, project_id, directory, saved,
                            digest, size, named_streams) if exact else None)
                        if archived is not None:
                            archive_lease = stream_leases.enter_context(ZipLease(archived, movable=False))
                            if (_hash_stream(archive_lease.stream, cancel_event=cancel_event) != (digest, size)
                                    or _hash_named_streams(archive_lease, stream_leases,
                                                           cancel_event=cancel_event) != named_streams):
                                raise ValueError('原交付归档的文件或数据流校验不一致，未恢复。')
                        if not saved.is_file():
                            if not ordinary:
                                continue
                            if archived is None:
                                raise ValueError('登记的工作副本已缺失，无法核实为原交付归档，不会新建版本。')
                            own_copy = copy_material(archived, saved, cancel_event=cancel_event, progress=progress)
                            if (own_copy['sha256'], own_copy['size']) != (digest, size):
                                raise ValueError('恢复的工作副本未通过内容核对。')
                            cancelled(cancel_event)
                            _assert_intake_stream_set(lease, named_streams)
                            _assert_intake_stream_set(archive_lease, named_streams)
                            _assert_intake_stream_set(own_copy['_verified_copy_lease'], named_streams)
                            record(row, 'duplicate')
                            return dict(file=dict(row), duplicate=True, source_preserved=True, restored_from_archive=True)
                        with ExitStack() as candidate_leases:
                            saved_lease = candidate_leases.enter_context(ZipLease(saved, movable=False))
                            if _hash_stream(saved_lease.stream, cancel_event=cancel_event) != (digest, size):
                                if archived is not None:
                                    raise ValueError('同名工作文件已有不同内容，未覆盖现有文件。')
                                continue
                            if named_streams is not None and saved != source:
                                saved_streams = _hash_named_streams(saved_lease, candidate_leases,
                                                                  cancel_event=cancel_event)
                                if saved_streams != named_streams:
                                    if in_workspace:
                                        continue
                                    raise ValueError('同名文档正文相同但命名数据流不同，原件和现有文档均已保留。')
                            record(row, 'duplicate')
                            if archived is None:
                                self.db._mark_work_file_pending(connection, project_id, row['id'], duplicate=True)
                            _assert_intake_stream_set(lease, named_streams)
                            _assert_intake_stream_set(saved_lease, named_streams)
                            stream_leases.enter_context(candidate_leases.pop_all())
                            return dict(file=dict(row), duplicate=True, source_preserved=True)
                    if in_workspace:
                        metadata = dict(path=str(source), source_path=str(source), filename=source.name, size=size,
                                        sha256=digest, mtime_ns=source.stat().st_mtime_ns)
                    else:
                        target = parent / source.name
                        if target.exists() and ordinary:
                            metadata = versions.publish(connection, source, target, digest, size, copy_material,
                                                        cancel_event=cancel_event, progress=progress)
                        else:
                            if target.exists():
                                target = parent / f'{source.stem} ({digest[:8]}){source.suffix}'
                            index = 2
                            while target.exists():
                                target = parent / f'{source.stem} ({digest[:8]}) ({index}){source.suffix}'
                                index += 1
                            metadata = copy_material(source, target, cancel_event=cancel_event, progress=progress)
                            own_copy = metadata
                    cancelled(cancel_event)
                    file_id = connection.execute('INSERT INTO work_files(project_id,source_path,path,filename,size,sha256,mtime_ns) VALUES (?,?,?,?,?,?,?)',
                                                 (project_id, metadata['source_path'], metadata['path'], metadata['filename'], metadata['size'], metadata['sha256'], metadata['mtime_ns'])).lastrowid
                    versions.register(connection, file_id)
                    file_row = dict(connection.execute('SELECT * FROM work_files WHERE id=?', (file_id,)).fetchone())
                    record(file_row, 'copied')
                    self.db._mark_work_file_pending(connection, project_id, file_id)
                    _assert_intake_stream_set(lease, named_streams)
                    if not in_workspace and named_streams is not None:
                        _assert_intake_stream_set(metadata['_verified_copy_lease'], named_streams)
                return dict(file=file_row, duplicate=False, source_preserved=True)
        except BaseException:
            if own_copy is not None:
                try:
                    with ExitStack() as cleanup:
                        copied = cleanup.enter_context(ZipLease(own_copy['path'], movable=True))
                        if (identity(copied.initial) == own_copy['identity']
                                and (named_streams is None or _hash_named_streams(copied, cleanup) == named_streams)):
                            copied.remove_after_verified_commit()
                except (OSError, RuntimeError, ValueError):
                    # 文件已经被外部替换或占用时保留现场，不删除不属于本次操作的文件。
                    pass
            raise
