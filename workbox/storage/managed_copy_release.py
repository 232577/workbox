"""Explicit, per-event release of demonstrably owned duplicates. No startup sweep.

Reuses the reviewed archive/working-handle verification from 8f55e10, without
its automatic release or mutation of the archive's compression attributes.
"""
from __future__ import annotations

import ctypes
import json
import os
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from workbox.projects.archive_facts import material_archive_signature
from workbox.storage.native_files import ZipLease, cancelled, hash_stream, identity, plain_path


@dataclass(frozen=True)
class ReleasePlan:
    project_id: int
    event_id: int
    archive_id: int
    signature: str
    # (immutable registered file ID, relative name, logical bytes, digest)
    items: tuple
    retained: int
    reason: str = ''

    @property
    def logical_bytes(self):
        return sum(item[2] for item in self.items)


def _fixed_ntfs(path):
    if os.name != 'nt':
        return False
    from ctypes import wintypes as w
    api = ctypes.WinDLL('kernel32', use_last_error=True)
    volume = ctypes.create_unicode_buffer(max(1024,len(str(path))+2))
    filesystem = ctypes.create_unicode_buffer(64)
    api.GetVolumePathNameW.argtypes = [w.LPCWSTR,w.LPWSTR,w.DWORD]
    api.GetDriveTypeW.argtypes = [w.LPCWSTR]
    api.GetVolumeInformationW.argtypes = [w.LPCWSTR,w.LPWSTR,w.DWORD,ctypes.POINTER(w.DWORD),
        ctypes.POINTER(w.DWORD),ctypes.POINTER(w.DWORD),w.LPWSTR,w.DWORD]
    return bool(api.GetVolumePathNameW(str(path), volume, len(volume))
        and api.GetDriveTypeW(volume.value)==3
        and api.GetVolumeInformationW(volume.value,None,0,None,None,None,filesystem,len(filesystem))
        and filesystem.value.upper()=='NTFS')


def preference_enabled(connection):
    # The existing settings store serializes a Python bool as the JSON literals
    # true/false. Anything else (missing, malformed, numeric, quoted) is OFF.
    row = connection.execute(
        "SELECT value FROM workflow_settings WHERE key='working_copy_release_enabled'"
    ).fetchone()
    return row is not None and row[0] == 'true'


def register_event(c, eid, aid, pid, root, manifest, identities):
    rows = c.execute('''SELECT w.*, b.identity FROM work_files w JOIN managed_copy_births b ON b.file_id=w.id
        WHERE w.project_id=? AND NOT EXISTS(SELECT 1 FROM work_file_supersessions h WHERE h.old_file_id=w.id)''',
        (pid,)).fetchall()
    pool = {row['path']: row for row in rows}
    recorded = False
    for item in manifest:
        name = item['path']
        row = pool.get(str(root / name))
        if (row is None or item.get('streams') or item['size']<=0 or not identities.get(name)
                or not identities[name][1] or json.loads(row['identity'])!=identities[name]
                or row['source_path']==row['path'] or (row['size'],row['sha256'])!=(item['size'], item['sha256'])):
            continue
        c.execute('''INSERT INTO managed_copy_release_items(event_id,file_id,archive_id,relative,identity)
            VALUES(?,?,?,?,?)''', (eid,row['id'],aid,name,row['identity']))
        recorded = True
    if recorded:
        c.execute('INSERT INTO managed_copy_event_inventory VALUES (?,?)', (eid,json.dumps(identities)))


def recovery_event(c,pid):
    if not c.execute("SELECT 1 FROM sqlite_master WHERE name='managed_copy_release_items'").fetchone():
        return None
    row = c.execute("""SELECT DISTINCT i.event_id FROM managed_copy_release_items i JOIN delivery_events e
        ON e.id=i.event_id WHERE e.project_id=? AND i.phase IN ('intent','released')""", (pid,)).fetchall()
    if len(row)>1:
        raise ValueError('存在多笔未完成的回收记录，停止操作，请核对备份和事件。')
    return row[0][0] if row else None


def assert_no_unrestored_release(c,pid):
    if recovery_event(c,pid):
        raise ValueError('工作副本已回收或待核对，请先在项目菜单恢复；原交付仍有效。要重做，请恢复后再建新轮，旧文件不会进入新工作目录。')


_CURRENT = """SELECT a.*,e.id AS event_id FROM delivery_events e
    JOIN projects p ON p.id=e.project_id JOIN project_delivery_archives a ON a.project_id=p.id
        AND a.path=e.archive_path AND a.signature=e.archive_signature
    JOIN project_workspaces w ON w.project_id=p.id AND w.path=a.source_root
    WHERE p.id=? AND e.kind='manual-files' AND p.delivered_at=e.occurred_at AND p.status='已交付'
        AND p.delivered_zip_id IS NULL AND e.id=(SELECT MAX(d.id) FROM delivery_events d WHERE d.project_id=p.id)
        AND NOT COALESCE((SELECT v.voided FROM delivery_event_actions v WHERE v.event_id=e.id
                          ORDER BY v.id DESC LIMIT 1),0)
        AND NOT EXISTS(SELECT 1 FROM project_merges m WHERE m.source_id=p.id OR m.target_id=p.id)
        AND NOT EXISTS(SELECT 1 FROM project_deletions d WHERE d.project_id=p.id)
        AND NOT EXISTS(SELECT 1 FROM project_details d WHERE d.project_id=p.id AND d.archived_at IS NOT NULL)
        AND NOT EXISTS(SELECT 1 FROM project_change_blocks b WHERE b.project_id=p.id)"""

_RELEASE_ONLY = """ AND NOT EXISTS(SELECT 1 FROM original_site_reworks r WHERE r.old_id=p.id OR r.new_id=p.id)
        AND NOT EXISTS(SELECT 1 FROM original_site_bindings b WHERE b.project_id=p.id AND b.available=1)
        AND NOT EXISTS(SELECT 1 FROM original_site_deliveries s WHERE s.project_id=p.id
                    AND s.status IN ('pending','needs_check'))"""

_ITEMS = """SELECT i.*,w.project_id,w.path,w.source_path,w.sha256,w.size FROM managed_copy_release_items i
    JOIN work_files w ON w.id=i.file_id JOIN managed_copy_births b ON b.file_id=w.id AND b.identity=i.identity
    WHERE i.event_id=? AND i.archive_id=? AND w.project_id=? AND NOT EXISTS(
        SELECT 1 FROM work_file_supersessions h WHERE h.old_file_id=w.id) ORDER BY i.file_id"""


def _context(service, pid, c, *, for_restore=False):
    from workbox.storage.delivery_archive import ProjectDeliveryArchive
    if not c.execute("SELECT 1 FROM sqlite_master WHERE name='project_delivery_archives'").fetchone():
        raise ValueError('没有已核实的文件归档。')
    record = c.execute(_CURRENT + ('' if for_restore else _RELEASE_ONLY), (pid,)).fetchone()
    if not record:
        raise ValueError('无合格的当前文件交付，或项目正在重做、同步、恢复。')
    rows = c.execute(_ITEMS, (record['event_id'],record['id'],pid)).fetchall()
    if not rows:
        raise ValueError('没有启用工作副本回收后有完整来源记录的受管副本，不处理历史文件。')
    root, excluded, archive_root = ProjectDeliveryArchive._source(service,service.workspaces,pid)
    target = plain_path(record['path'])
    manifest = json.loads(record['manifest'])
    if (material_archive_signature(manifest)!=record['signature'] or root!=plain_path(record['source_root'])
            or target==archive_root or not target.is_relative_to(archive_root)
            or not _fixed_ntfs(root) or not _fixed_ntfs(target)):
        raise ValueError('无法确认清单、目录或本机固定 NTFS 卷，不处理。')
    inventory = c.execute('SELECT identities FROM managed_copy_event_inventory WHERE event_id=?',
                          (record['event_id'],)).fetchone()
    return record, rows, root, excluded, target, manifest, json.loads(inventory[0]) if inventory else {}


def _member(row, ctx):
    rec, _, root, excluded, target, manifest, _ = ctx
    name = row['relative']
    if (not name or '\\' in name or ':' in name or PurePosixPath(name).is_absolute()
            or any(p in ('','.','..') for p in name.split('/'))):
        raise ValueError('不安全的清单成员。')
    item, = [m for m in manifest if m['path']==name]
    work, archived = plain_path(root/name), plain_path(target/name)
    if (work!=plain_path(row['path']) or not work.is_relative_to(root) or not archived.is_relative_to(target)
            or any(work.is_relative_to(p) for p in excluded) or item.get('streams')
            or (item['size'],item['sha256'])!=(row['size'],row['sha256']) or item['size']<=0
            or not _fixed_ntfs(work.parent) or not _fixed_ntfs(archived.parent)):
        raise ValueError('文件归属、路径或清单不一致。')
    return work, archived


def _held(path, stack, expected, *, movable=False,cancel_event=None):
    lease = stack.enter_context(ZipLease(path,movable=movable))
    snap = os.fstat(lease.stream.fileno())
    if (not snap.st_ino or snap.st_nlink!=1 or lease.named_stream_names()
            or hash_stream(lease.stream,cancel_event=cancel_event)!=expected or identity(path.stat())!=identity(snap)):
        raise ValueError('数据流、标识或回读不一致，保留副本。')
    return lease


def _verified(row, ctx, stack, *, movable=False,cancel_event=None):
    work, archived = _member(row,ctx)
    source = plain_path(row['source_path'])
    if not _fixed_ntfs(source) or source.is_relative_to(ctx[2]) or source.is_relative_to(ctx[4]):
        raise ValueError('无法独立核验外部原件。')
    expected = (row['sha256'],row['size'])
    originals = [_held(p,stack,expected,cancel_event=cancel_event) for p in (source,archived)]
    lease = _held(work,stack,expected,movable=movable,cancel_event=cancel_event)
    opened = [*originals,lease]
    if (len({(l.initial.st_dev,l.initial.st_ino) for l in opened})!=3
            or identity(lease.initial)!=json.loads(row['identity'])):
        raise ValueError('不是已登记的独立工作副本。')
    return opened


def _full_archive(service, ctx, stack, *, cancel_event=None):
    # Re-read the WHOLE registered archive, not merely candidates for eviction.
    from workbox.storage.delivery_archive import ProjectDeliveryArchive
    ProjectDeliveryArchive._hold_verified_archive(stack,ctx[4],ctx[5],cancel_event=cancel_event)


def _inventory(ctx, *, cancel_event=None):
    from workbox.storage.delivery_archive import ProjectDeliveryArchive
    _, rows, root, excluded, _, manifest, identities = ctx
    evicted = {r['relative'] for r in rows if r['phase']=='released'}
    if any(r['phase']=='restored' for r in rows):
        raise ValueError('该次交付已执行过恢复，不重新回收。')
    actual = {p.relative_to(root).as_posix():identity(p.stat())
              for p in ProjectDeliveryArchive._files(root,excluded,cancel_event=cancel_event,include_temporary=True)}
    if ({r['path'] for r in manifest} != set(identities) or
            actual!={name:ident for name,ident in identities.items() if name not in evicted}):
        raise ValueError('交付后出现新增、缺失或变化的工作文件，整项保留，请核对新稿。')


def preview(service, pid, *, cancel_event=None):
    if type(pid) is not int or pid<=0:
        raise ValueError('项目编号无效。')
    if not service.working_copy_release_enabled:
        return ReleasePlan(pid,0,0,'',(),0,'工作副本回收未启用，所有工作副本保留。')
    try:
        with service.db.connect() as c, ExitStack() as held:
            c.execute('BEGIN')
            ctx = _context(service,pid,c)
            record, rows = ctx[:2]
            _inventory(ctx,cancel_event=cancel_event)
            _full_archive(service,ctx,held,cancel_event=cancel_event)
            items = []
            for row in rows:
                if row['phase']!='ready':
                    continue
                try:
                    with ExitStack() as reads:
                        _verified(row,ctx,reads,cancel_event=cancel_event)
                    items.append((row['file_id'],row['relative'],row['size'],row['sha256']))
                except (OSError, ValueError, RuntimeError):
                    continue
            return ReleasePlan(pid,record['event_id'],record['id'],record['signature'],tuple(items),
                               len(ctx[5])-len(items))
    except (OSError,ValueError,RuntimeError,KeyError,TypeError) as error:
        return ReleasePlan(pid,0,0,'',(),0,str(error))


def _matching(ctx,plan):
    r = ctx[0]
    if (r['event_id'],r['id'],r['signature'])!=(plan.event_id,plan.archive_id,plan.signature):
        raise ValueError('当前交付已变化；没有继续，请重新预览。')


def release(service, plan, *, confirmed,cancel_event=None):
    if (type(plan) is not ReleasePlan or not plan.items or confirmed is not True
            or not service.working_copy_release_enabled):
        raise ValueError('必须启用工作副本回收、预览单个项目并明确确认。')
    if preview(service,plan.project_id,cancel_event=cancel_event)!=plan:
        raise ValueError('候选已变化；未回收，请重新预览。')
    done = 0
    with service.db.connect() as c, ExitStack() as archive_handles:
        ctx = _context(service,plan.project_id,c)
        _matching(ctx,plan)
        _inventory(ctx,cancel_event=cancel_event)
        _full_archive(service,ctx,archive_handles,cancel_event=cancel_event)
        by_id = {r['file_id']:r for r in ctx[1]}
        for fid,name,size,digest in plan.items:
            row = by_id[fid]
            with ExitStack() as stack:
                opened = _verified(row,ctx,stack,movable=True,cancel_event=cancel_event)
                cancelled(cancel_event)
                # Durable intent BEFORE handle disposition. Restart reads do not
                # continue automatically; explicit restore can reconcile either state.
                with service.db.connect() as tx:
                    tx.execute('BEGIN IMMEDIATE')
                    if not preference_enabled(tx):
                        raise ValueError('回收已关闭，未继续。')
                    current = _context(service,plan.project_id,tx)
                    _matching(current,plan)
                    if not any(r['file_id']==fid and r['phase']=='ready' and
                            r['path']==row['path'] and r['source_path']==row['source_path']
                            for r in current[1]):
                        raise ValueError('文件登记已改变；未继续。')
                    tx.execute("UPDATE managed_copy_release_items SET phase='intent' WHERE event_id=? AND file_id=?",
                               (plan.event_id,fid))
                with service.db.connect() as tx:
                    tx.execute('BEGIN IMMEDIATE')
                    if not preference_enabled(tx):
                        raise ValueError('回收已关闭，未继续；可通过原项目恢复。')
                    final = _context(service,plan.project_id,tx)
                    _matching(final,plan)
                    _inventory(final,cancel_event=cancel_event)
                    if (not any(r['file_id']==fid and r['phase']=='intent' for r in final[1])
                            or _member(row,final)!=_member(row,ctx)
                            or any(l.named_stream_names() or l.path.stat().st_nlink!=1
                                   or identity(l.path.stat())!=identity(l.initial) for l in opened)):
                        raise ValueError('回收前文件或归属已变化。')
                    opened[-1].remove_after_verified_commit()
                    tx.execute("UPDATE managed_copy_release_items SET phase='released' WHERE event_id=? AND file_id=?",
                               (plan.event_id,fid))
                    done += 1
    return dict(released=done, logical_bytes=plan.logical_bytes)


def restore(service, pid, *, event_id, confirmed,cancel_event=None):
    if confirmed is not True or type(pid) is not int or type(event_id) is not int:
        raise ValueError('恢复需要核对项目及原交付事件后确认。')
    from workbox.storage.workspace_manager import copy_verified
    count = 0
    with service.db.connect() as c, ExitStack() as held:
        c.execute('BEGIN IMMEDIATE')
        ctx = _context(service,pid,c,for_restore=True)
        if event_id!=ctx[0]['event_id']:
            raise ValueError('只能恢复所选项目这一笔当前交付。')
        if c.execute('SELECT 1 FROM original_site_reworks WHERE old_id=?', (pid,)).fetchone():
            raise ValueError('此项目已另建新轮；旧档案保留，不往新旧工作目录回填。')
        _full_archive(service,ctx,held,cancel_event=cancel_event)
        for row in ctx[1]:
            if row['phase'] not in ('intent','released'):
                continue
            dest, source = _member(row,ctx)
            if not dest.exists():
                copy_verified(source,dest,expected_named_streams={},destination_leases=held,cancel_event=cancel_event)
            else:
                _held(dest,held,(row['sha256'],row['size']),cancel_event=cancel_event)
            c.execute("UPDATE managed_copy_release_items SET phase='restored' WHERE event_id=? AND file_id=?",
                      (event_id,row['file_id']))
            count += 1
    return dict(restored=count)
