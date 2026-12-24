"""Fail-closed folder authority; no project ID is inferred from an account string."""
from pathlib import Path
import os

from workbox.storage.native_files import hash_stream, identity
from workbox.storage.ordinal_confirmation import (
    ReceiptGuard, ReviewChoice, ReviewGeneration, _directory_key, _file_key, _read_binding,
)
from workbox.team_delivery.site_attempt import site_account


HOLD = ('个人文件夹归属或待办未核实，原件保留。只可收录同一当前有效项目的新普通材料；'
        '不自动建项、覆盖、跨项目或收录 ZIP。请分别核对后拖入单件。')


class FolderHold(ValueError):
    def __init__(self):
        super().__init__(HOLD)


class CombinedCancel:
    def __init__(self, event, generation):
        self.event, self.generation = event, generation

    def is_set(self):
        return bool((self.event and self.event.is_set()) or
                    (self.generation and self.generation.is_set()))


def authorization(service, personal_account, scope=None, generation=None):
    """Return (verified personal scope or None, captured local generation).
    The service's live observation is authoritative for whether local legacy
    routing is available. Omission of a caller field never switches modes.
    """
    actual = service.personal_folder_context()
    if actual is None:
        if personal_account is not None or scope is not None or (generation and generation.is_set()):
            raise FolderHold()
        return None, generation
    snapshot, token = actual
    if not isinstance(token, ReviewGeneration) or token.is_set() or (generation is not None and generation is not token):
        raise FolderHold()
    if snapshot is None:
        if personal_account is not None or scope is not None:
            raise FolderHold()
        return None, token
    if (not scope or scope != actual or generation is not token
            or not snapshot.account or not personal_account
            or site_account(personal_account) != site_account(snapshot.account.username)):
        raise FolderHold()
    if not snapshot.account.session or len({t.id for t in snapshot.tasks}) != len(snapshot.tasks):
        raise FolderHold()
    return actual, token


def current_binding(service, connection, scope, row):
    snapshot, generation = scope
    if generation.is_set() or service.personal_folder_context() != scope:
        raise FolderHold()
    tasks = [t for t in snapshot.tasks if t.id == row.get('original_task_id')
             and t.owner_id == snapshot.account.id]
    if len(tasks) != 1 or row.get('original_account_username') != site_account(snapshot.account.username):
        raise FolderHold()
    try:
        key, local, _ = _read_binding(service.db, connection, snapshot.account, tasks[0], row['id'])
    except (KeyError, ValueError):
        raise FolderHold() from None
    return key, local, tasks[0]


def prepare_choice(service, root, item, scope, cancel_event):
    """Only new ordinary material under an existing, proven workspace parent."""
    from workbox.storage.workspace_manager import _path
    source = _path(item['source'])
    relative = item['relative_path']
    row = item['routing']['candidates'][0]
    snapshot, generation = scope
    source_key = _file_key(source)
    with source.open('rb') as stream:
        if tuple(identity(os.fstat(stream.fileno()))) != source_key:
            raise FolderHold()
        digest, size = hash_stream(stream, cancel_event=CombinedCancel(cancel_event, generation))
    if _file_key(source) != source_key or size != source_key[2] or not source.is_relative_to(root):
        raise FolderHold()
    with service.db.connect() as c:
        c.execute('BEGIN')
        key, local, task = current_binding(service, c, scope, row)
        directory = _path(local['path'])
        parent = _path(directory / relative.parent)
        if (relative.is_absolute() or not relative.parts or '..' in relative.parts
                or relative.name != source.name or not parent.is_relative_to(directory)):
            raise FolderHold()
        choice = ReviewChoice(row['id'], snapshot.account, task, generation, source, source_key, digest,
            directory, _directory_key(directory), key, (row['id'],), '',
            relative_path=relative, target_parent_key=_directory_key(parent),
            source_root=root, source_root_key=_directory_key(root))
        ReceiptGuard(service.db, choice, cancel_event).validate(c)
        return choice
