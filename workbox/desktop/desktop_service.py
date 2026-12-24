"""Local desktop intake: explicit text receipts and tool-managed ZIP storage."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
from collections import Counter
from concurrent.futures import CancelledError
from contextlib import ExitStack
from datetime import date, datetime, timezone
from pathlib import Path

from workbox.app import WorkBox
from workbox.projects.database import (
    Database, DELIVERY_TIMEZONE, LOCAL_EMPTY_DELIVERY_SQL, STATUSES, WEBSITE_COMPLETED_SQL,
    WEBSITE_READY_REVIEW_SQL, project_display_status,
)
from workbox.projects.project_urgency import board_urgency
from workbox.storage.ordinal_intake import REVIEW_HINT, review_material_matches, needs_numeric_check, decimal_review_matches
from workbox.storage.ordinal_confirmation import ReviewChoice, ReceiptGuard, STALE, prepare_choices, publication_pending
from workbox.storage.managed_archive import ManagedArchive
from workbox.projects.parser import (
    MAX_MESSAGE_LENGTH,
    NUMBERED,
    PROJECT_LABEL,
    TITLE,
    TITLE_END,
    ParsedProject,
    parse_message,
    split_project_lines,
)
from workbox.storage.workspace_manager import MAX_PROJECTS_PER_WORKSPACE_CALL, WorkspaceManager, _path, _zip_structure
from workbox.storage.snapshot_manager import SnapshotManager
from workbox.storage.native_files import (
    ZipLease, cancelled, hash_named_streams, hash_stream, identity, path_is_within, plain_path,
)
from workbox.storage.zip_manager import CODE as ZIP_PROJECT_CODE, match_zip_project_names
from workbox.storage.file_matcher import (
    match_annotated_project_names, match_work_file_projects, new_file_project_name, versioned_material_copy_name,
)
from workbox.storage.bundle_analyzer import analyze_bundle, bundle_hint
from workbox.projects.workflow_policy import read_policy, creation_disabled_message
from workbox.projects.site_task_import import import_site_tasks
from workbox.projects.text_intake import TextProjectConflict, create_intake_message, resolve_text_projects
from workbox.projects.project_names import (OriginalSiteNameMatch, explicit_project_version_conflicts, explicit_short_label_base,
                                            numberless_project_key, original_batch_copy_names,
                                            original_site_name_match, possible_glued_number_key,
                                            project_name_key)
from workbox.team_delivery.site_attempt import site_account
from functools import wraps

EXTENSIONS = '''
CREATE TABLE IF NOT EXISTS intake_receipts (
    id INTEGER PRIMARY KEY, fingerprint TEXT NOT NULL UNIQUE,
    raw_text TEXT NOT NULL, candidates TEXT NOT NULL,
    state TEXT NOT NULL CHECK(state IN ('needs-review','committed','dismissed')),
    reason TEXT NOT NULL DEFAULT '', batch_name TEXT NOT NULL,
    batch_id INTEGER, project_ids TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS desktop_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
'''


def classify_text(raw: str) -> tuple[list[ParsedProject], str]:
    """Only unambiguous title lists enter the project list without a review form."""
    if not isinstance(raw, str) or not raw.strip() or len(raw) > MAX_MESSAGE_LENGTH:
        raise ValueError('请拖入非空项目消息，单条最多 200,000 字符。')
    if re.search(r'(?<![A-Za-z0-9])G\d{8}-\d{3,}(?:-\d{2,})?(?!\d)', raw, re.IGNORECASE):
        return [], '消息含已有任务编号，请核对项目名称；不会将编号作为新项目名。'
    cleaned = re.sub(r'[,，]\s*加急\s*$', '（加急）', raw, flags=re.MULTILINE)
    try:
        candidates = parse_message(cleaned)
    except ValueError as error:
        return [], str(error)
    if re.search(r'https?://|(?:^|\s)[A-Za-z]:[\\/]|\.zip\b', raw, re.IGNORECASE):
        return candidates, '收到的是网址或文件名文字，不是实体 ZIP。请核对项目名，或拖入本地 ZIP 文件。'
    lines, _ = split_project_lines(cleaned)
    declared = []
    unclear = []
    titles = []
    for line in lines:
        count = re.fullmatch(r'(?:共|合计)?\s*(\d+)\s*(?:个项目|项|件)(?:可运行)?[。！!]?\s*', line)
        if count:
            declared.append(int(count.group(1)))
        elif NUMBERED.match(line) or PROJECT_LABEL.match(line) or TITLE.search(line):
            titles.append(line)
        elif TITLE_END.search(line):
            titles.append(line)
        elif re.match(r'^(说明|备注|需求|要求|功能|本批项目)\s*[:：]', line):
            continue
        else:
            unclear.append(line)
    parsed = parse_message('\n'.join(f'{index + 1}. {line}' if not (NUMBERED.match(line) or PROJECT_LABEL.match(line) or TITLE.search(line)) else line for index, line in enumerate(titles)))
    if declared and (len(set(declared)) != 1 or declared[0] != len(parsed)):
        return candidates, '消息声明的项目数量与识别结果不一致，请核对。'
    if unclear or not titles or not candidates or len(candidates) > 500:
        return candidates, '这条消息需要核对项目名称；原文已保留，不会自动生成猜测项目。'
    # Mixed plain and numbered lines must not lose unnumbered titles in the legacy parser.
    return parsed, ''


def _serialized_storage(method):
    """收件与目录变更共用锁，避免重新创建刚改名的旧路径。"""
    @wraps(method)
    def guarded(self, *args, **kwargs):
        with self.archive._lock:
            self.assert_storage_ready()
            return method(self, *args, **kwargs)
    return guarded


def _project_added_on(value):
    """SQLite 旧无时区时间按 UTC；缺失/损坏事实不猜测新增日期。"""
    try:
        if not isinstance(value, str) or not re.match(r'^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}', value):
            return None
        moment = datetime.fromisoformat(value.replace('Z', '+00:00'))
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=timezone.utc)
        return moment.astimezone(DELIVERY_TIMEZONE).date().isoformat()
    except (ValueError, TypeError, OverflowError, OSError):
        return None


def _original_copy_names(connection):
    return original_batch_copy_names(connection.execute('''
        SELECT p.id, p.name, o.title, o.available, o.account_username AS account,
               o.source_copy_alias, o.source_batch_id AS batch
        FROM original_site_active_projects o JOIN projects p ON p.id=o.active_project_id
    '''))


_EDITION_MATERIAL_TAG = re.compile(r'[^\W_][\w.\-]{0,22}版\Z')


def _material_name_keys(stem, standard):
    """Full name first, followed by at most two explicit comparison-only labels."""
    if not standard:
        return ()
    full = project_name_key(stem)
    base, _, tag = full.rpartition('_')
    if not base or not (tag == standard or _EDITION_MATERIAL_TAG.fullmatch(tag)):
        return ()
    short, _, previous = base.rpartition('_')
    if short and ((tag == standard and _EDITION_MATERIAL_TAG.fullmatch(previous))
                  or (previous == standard and _EDITION_MATERIAL_TAG.fullmatch(tag))):
        return full, base, short
    return full, base


def _material_version_conflict(stems, title, ordinal_alias=''):
    # Compare the actual names first; do not erase opposite numeric prefixes.
    if any(original_site_name_match(stem, title) >= OriginalSiteNameMatch.OMITTED_NUMBER for stem in stems):
        return False
    if any(explicit_project_version_conflicts(stem, title) for stem in stems):
        return True
    # The ordinal may be omitted only when the current packet proved this alias.
    return bool(ordinal_alias and project_name_key(ordinal_alias) == possible_glued_number_key(title)
                and any(explicit_project_version_conflicts(stem, ordinal_alias) for stem in stems))


def _annotated_original_route(db, source, rows, inside, account):
    """A documented material label is not part of the source project's identity."""
    ext = source.suffix.casefold()
    standard = {'.docx': '操作手册', '.pdf': '操作手册', '.zip': '备注'}.get(ext)
    if standard is None:
        return None
    copy_name = versioned_material_copy_name(source.name)
    keys = ((project_name_key(source.stem), project_name_key(copy_name))
            if copy_name else _material_name_keys(source.stem, standard))
    # Counters appended by transfer software describe a material only if an
    # explicit material label precedes them. Keep literal titles in the race.
    full = project_name_key(source.stem)
    counter = re.fullmatch(r'(.+?)\s*\([1-9][0-9]*\)', full)
    if counter:
        without_counter = counter[1].rstrip()
        labeled = _material_name_keys(without_counter, standard)
        if labeled:
            keys = (full, *labeled)
        elif not keys and any(any(value and (project_name_key(value) == without_counter or
                      possible_glued_number_key(value) == without_counter) for value in
                      (r['name'], r.get('copy_name'), *r.get('name_aliases', []))) for r in rows):
            keys = (full, without_counter)
    # A registered title may carry a trailing explicit abbreviation. Compare
    # against its entire remaining name; never treat the abbreviation text
    # itself, a partial title, a bare bracket, or a different version as proof.
    short_forms, ordinal_suggestions = {}, {}
    review_note = re.fullmatch(r'(.+?)_(?:修订稿|修改稿|备注)(?:\s*\([1-9][0-9]*\))?', full)
    plausible = keys or (full,)
    if review_note and review_note[1] not in plausible:
        plausible += (review_note[1],)
    # Without a recorded full title, version or material tag, a bare (2)
    # may be meaningful. Offer the label-stripped project, never auto-file it.
    uncertain_counter = counter[1].rstrip() if counter and not keys and not review_note else None
    if uncertain_counter:
        plausible += (uncertain_counter,)
    if ext != '.zip' or (not bundle_hint(source.name) and not ZIP_PROJECT_CODE.search(source.stem)):
        for row in rows:
            base = explicit_short_label_base(row['name'])
            if not base:
                continue
            if base in plausible:
                short_forms[row['id']] = base
            ordinal = numberless_project_key(base) or possible_glued_number_key(base)
            if ordinal in plausible:
                ordinal_suggestions[row['id']] = ordinal
    label_routing = bool(short_forms or ordinal_suggestions)
    if label_routing:
        keys = plausible
    if not keys and (not account or not any(
            possible_glued_number_key(row['name']) == full and not row.get('copy_name')
            for row in rows)):
        return None  # Plain local names and already-proved current packets keep the normal fast path.
    if ext == '.zip' and ZIP_PROJECT_CODE.search(source.stem):
        return None  # Explicit project codes have their own routing contract.
    with db.connect() as conn:
        bindings = {}
        for item in conn.execute('''SELECT c.canonical_id, b.title, b.available, b.account_username,
                                           b.project_id, b.source_intake_alias
                FROM original_site_bindings b JOIN project_canonical c ON c.project_id=b.project_id'''):
            bindings.setdefault(item['canonical_id'], []).append(item)
    if not keys:
        if not account or not any(b['available'] and b['source_intake_alias'] and
                   possible_glued_number_key(b['title']) == full and project_name_key(b['source_intake_alias']) == full
                   for group in bindings.values() for b in group):
            return None
        keys = (full,)
    if not label_routing and not account and not bindings and keys[0].endswith('_' + standard) and len(keys) == 2:
        return None  # Purely local intake retains its normal provisioning policy.

    def selectable(row):
        owners = bindings.get(row['id'])
        return (not row.get('archived_at') and not row.get('deleted_at') and
                (not owners or (bool(account) and all(b['account_username'] == account for b in owners))))

    for group in (keys[:1], keys[1:]):
        named, uncertain, version_conflict = {}, False, False
        for row in rows:
            known = [row['name'], short_forms.get(row['id']), row.get('copy_name'), *row.get('name_aliases', [])]
            sources = bindings.get(row['id'], [])
            if (len(sources) == 1 and sources[0]['available'] and row.get('original_task_id')
                    and sources[0]['project_id'] == row['id']
                    and project_name_key(sources[0]['title']) == project_name_key(row['name'])):
                known.append(sources[0]['source_intake_alias'])
                if row['id'] in ordinal_suggestions:
                    known.append(explicit_short_label_base(sources[0]['source_intake_alias'] or ''))
            exact = any(value and project_name_key(value) in group for value in known)
            # Source/local names may have diverged, or a batch observation may
            # have expired. Neither is sufficient evidence for automatic intake.
            suspect = any(value and (possible_glued_number_key(value) == key or
                          original_site_name_match(key, value) in (
                              OriginalSiteNameMatch.FULL, OriginalSiteNameMatch.OMITTED_NUMBER))
                          for value in (row['name'], *(s['title'] for s in sources)) for key in group)
            if not (exact or suspect or ordinal_suggestions.get(row['id']) in group):
                continue
            named[row['id']] = row
            for binding in sources:
                title, alias = binding['title'], binding['source_intake_alias']
                if binding['available'] and binding['account_username'] == account:
                    version_conflict |= _material_version_conflict(keys, title, alias)
            uncertain |= (label_routing and uncertain_counter in group) or not exact or (bool(sources) and
                (len(sources) != 1 or not row.get('original_task_id') or not sources[0]['available']
                 or sources[0]['account_username'] != account or (row['id'] in short_forms and
                     project_name_key(sources[0]['title']) != project_name_key(row['name']))))
        if named:
            named.update((r['id'], r) for r in inside)
            visible = [r for r in named.values() if selectable(r)]
            choice = version_conflict or uncertain or len(named) != 1 or len(visible) != 1
            return dict(candidates=visible, requires_choice=choice,
                        basis=('文件名与已关联的原站任务版本不同，请明确选择' if version_conflict else
                               '材料归属需要选择原项目' if choice else '材料文件名匹配已核实项目'))
    # Preserve the established local identity for explicit underscore
    # annotations like "Project_APP_备注_V2.0 (2)". This does not bypass
    # the account/version checks for any website-backed project.
    if copy_name and not account and not bindings:
        local = match_annotated_project_names(copy_name, list(rows))
        if local['candidates']:
            named = {r['id']: r for r in [*local['candidates'], *inside]}
            visible = [r for r in named.values() if selectable(r)]
            return dict(candidates=visible, requires_choice=len(named) != 1 or len(visible) != 1,
                        basis=local['basis'])
    return dict(candidates=[r for r in inside if selectable(r)], requires_choice=True,
                basis='材料文件名未对应到已核实项目，请选择原项目')


def _read_original_board_metadata(connection):
    # 同一次读取供批次统计与无编号名称使用；归档仍计入，删除不计入。
    rows = list(connection.execute(f'''
        SELECT p.id, p.name, o.title, o.available, o.account_username AS account,
            p.id IN (SELECT project_id FROM pending_managed_copy_recovery) AS recovery_blocked,
            o.source_copy_alias, o.source_batch_id AS batch, MAX(NULLIF(TRIM(o.source_batch_name), '')) OVER batch_rows AS label,
            SUM(d.deleted_at IS NULL) OVER batch_rows AS total_count,
            SUM(d.deleted_at IS NULL AND p.status='已交付') OVER batch_rows AS delivered_count,
            SUM(d.deleted_at IS NULL AND {LOCAL_EMPTY_DELIVERY_SQL}) OVER batch_rows AS local_empty_delivery_count,
            SUM(d.deleted_at IS NULL AND p.status='待交付' AND NOT {WEBSITE_COMPLETED_SQL})
                OVER batch_rows AS pending_delivery_count,
            SUM(d.deleted_at IS NULL AND p.status!='已交付' AND {WEBSITE_COMPLETED_SQL})
                OVER batch_rows AS website_completed_count,
            SUM(({WEBSITE_READY_REVIEW_SQL})=1) OVER batch_rows AS website_ready_review_count
        FROM original_site_active_projects o
        JOIN projects p ON p.id=o.active_project_id
        LEFT JOIN project_deletions d ON d.project_id=p.id
        WINDOW batch_rows AS (PARTITION BY o.source_batch_id)
    '''))
    progress = {}
    for row in rows:
        batch = row['batch']
        if not batch or batch in progress:
            continue
        progress[batch] = dict(
            label=row['label'] or f'原站批次 {batch}',
            total_count=row['total_count'],
            delivered_count=row['delivered_count'],
            pending_delivery_count=row['pending_delivery_count'],
            remaining_count=row['total_count'] - row['delivered_count'],
        )
        if row['website_completed_count']:
            progress[batch]['website_completed_count'] = row['website_completed_count']
        if row['website_ready_review_count']:
            progress[batch]['website_ready_review_count'] = row['website_ready_review_count']
        if row['local_empty_delivery_count']:
            progress[batch]['local_empty_delivery_count'] = row['local_empty_delivery_count']
    # Only a project with a current original-site row can have website_ready_review=1.
    # Collect independently of batch/alias presence; IN is a single uncorrelated set.
    return progress, original_batch_copy_names(rows), {row['id'] for row in rows if row['recovery_blocked']}


def _read_project_added_dates(connection, *, archived, deleted):
    # 日期选择只随可见域变化，不受搜索、状态或当前日期选择缩小。
    clauses = ['NOT EXISTS(SELECT 1 FROM project_merges m WHERE m.source_id=p.id)']
    if deleted is not None:
        clauses.append('x.deleted_at IS NOT NULL' if deleted else 'x.deleted_at IS NULL')
    if archived is not None and deleted is not True:
        clauses.append('d.archived_at IS NOT NULL' if archived else 'd.archived_at IS NULL')
    rows = connection.execute('''SELECT p.id,p.created_at FROM projects p
        LEFT JOIN project_details d ON d.project_id=p.id
        LEFT JOIN project_deletions x ON x.project_id=p.id WHERE ''' + ' AND '.join(clauses))
    by_project, counts = {}, {}
    for row in rows:
        added_on = _project_added_on(row['created_at'])
        by_project[row['id']] = added_on
        key = added_on or 'unknown'
        counts[key] = counts.get(key, 0) + 1
    ordered = sorted((key for key in counts if key != 'unknown'), reverse=True)
    if 'unknown' in counts:
        ordered.append('unknown')
    return by_project, [dict(added_on=key, label='日期未知' if key == 'unknown' else key,
                             total_count=counts[key]) for key in ordered]


class DesktopService(WorkBox):
    def __init__(self, database_path):
        super().__init__(database_path)
        with self.db.connect() as connection:
            connection.executescript(EXTENSIONS)
        self.archive = ManagedArchive(self, self.db.path.parent / 'packages')
        self.workspaces = WorkspaceManager(self)
        self.intake_log = self.workspaces.intake_log
        self.snapshots = SnapshotManager(self, self.workspaces)
        from workbox.storage.project_directory_changes import ProjectDirectoryChanges
        from workbox.projects.project_changes import ProjectChanges
        self.directory_changes = ProjectDirectoryChanges(self.db, self.workspaces, self.archive._lock)
        self.project_changes = ProjectChanges(self, self.directory_changes)
        # 应用还未取得单实例锁；此处不能恢复另一个运行实例的目录变更。
        self.project_change_errors = []
        self._project_changes_ready = False
        from workbox.projects.task_groups import TaskGroups
        self.task_groups = TaskGroups(self)
        from workbox.projects.archive_classification import ArchiveClassification
        self.archive_classification = ArchiveClassification(self.db)
        from workbox.storage.delivery_linkage import DeliveryLinkage
        self.delivery_linkage = DeliveryLinkage(self)

    def recover_project_changes(self):
        with self.archive._lock:
            if publication_pending(self.db):
                reason = '核实收件存在待恢复发布记录；请保留现场核对。'
                self.project_change_errors = [dict(global_block=True, error=reason, message=reason)]
                self._project_changes_ready = True
                return self.project_change_errors
            self.project_change_errors = self.directory_changes.recover()
            self.project_change_errors.extend(self.workspaces.document_versions.recover())
            self._project_changes_ready = True
            return self.project_change_errors

    @property
    def storage_blocked(self):
        """当前恢复保护状态；界面查询不取得文件锁或触发磁盘恢复。"""
        return (any(error.get('global_block') for error in self.project_change_errors)
                or bool(self.workspaces.document_versions.blocked)
                or (not getattr(self, "_number_review_running", False) and publication_pending(self.db)))

    def assert_storage_ready(self):
        with self.archive._lock:
            if publication_pending(self.db):
                raise RuntimeError('核实收件存在待恢复发布记录。请保留现场核对，暂不写入。')
            if not self._project_changes_ready:
                self.recover_project_changes()
            if self.storage_blocked:
                raise RuntimeError('项目目录或文档版本记录需要恢复，暂不能收录或修改文件。请保留现场并检查恢复记录。')

    def list_projects(self, *args, **kwargs):
        projects = super().list_projects(*args, **kwargs)
        aliases = {}
        for row in self.db.list_project_aliases():
            aliases.setdefault(row['project_id'], []).append(row['alias_name'])
        merged_ids = {}
        with self.db.connect() as connection:
            copy_names = _original_copy_names(connection)
            for row in connection.execute('SELECT project_id,canonical_id FROM project_canonical WHERE project_id!=canonical_id ORDER BY project_id'):
                merged_ids.setdefault(row['canonical_id'], []).append(row['project_id'])
        for project in projects:
            if project['id'] in copy_names:
                project['copy_name'] = copy_names[project['id']]
            if project['id'] in aliases:
                project['name_aliases'] = aliases[project['id']]
            if project['id'] in merged_ids:
                project['merged_project_ids'] = merged_ids[project['id']]
        return projects

    def project_workbench_snapshot(self, query='', status=None, batch_key=None, urgent_only=False,
                                   *, archived=False, due_filter=None, today=None, deleted=False,
                                   type_id=None, added_on=None, added_from=None, added_to=None,
                                   use_board_urgency=False):
        """项目、批次和别名取自同一读取事务，保留项目排序并按当前视图筛选紧急度。"""
        from workbox.projects.project_batches import read_project_batch_index
        if not isinstance(query, str) or len(query) > 1000:
            raise ValueError('搜索文字过长。')
        if batch_key is not None and not isinstance(batch_key, str):
            raise ValueError('批次筛选编号无效。')
        if status is not None and status not in STATUSES:
            raise ValueError('无效的项目状态。')
        has_range = added_from is not None or added_to is not None
        if has_range:
            if added_on is not None:
                raise ValueError('单日新增日期与新增日期范围不能同时设置。')
            try:
                for value in (added_from, added_to):
                    if not isinstance(value, str) or date.fromisoformat(value).isoformat() != value:
                        raise ValueError
            except (ValueError, TypeError):
                raise ValueError('新增日期范围必须同时提供 YYYY-MM-DD 格式的开始和结束日期。') from None
            if added_from > added_to:
                raise ValueError('新增日期范围的开始日期不能晚于结束日期。')
        if added_on not in (None, 'unknown'):
            try:
                if not isinstance(added_on, str) or date.fromisoformat(added_on).isoformat() != added_on:
                    raise ValueError
            except (ValueError, TypeError):
                raise ValueError('新增日期筛选必须为 YYYY-MM-DD、日期未知或全部。') from None
        # 状态汇总与当前列表共用日期和其他条件，选中的状态仅决定显示哪些项目。
        filter_board_urgency = urgent_only and use_board_urgency
        filters = dict(status=None, urgent_only=urgent_only and not use_board_urgency, archived=archived,
                       due_filter=due_filter, today=today, deleted=deleted, type_id=type_id)
        with self.db.connect() as connection:
            connection.execute('BEGIN')
            query = query.strip()
            if query:
                # BEGIN is deferred: establish the read snapshot before metadata
                # readers run, without constructing every project's full detail.
                connection.execute('SELECT id FROM projects LIMIT 1').fetchone()
            else:
                projects = self.db.list_projects(connection=connection, **filters)
            index = read_project_batch_index(connection)
            if query:
                # by_project contains references to the exact same options, so
                # casefold marker text once per key instead of per matching row.
                needle = query.casefold()
                marker_keys = {m['key'] for m in index['options'] if any(
                    needle in str(m[field]).casefold() for field in ('key', 'code', 'label'))}
                marker_ids = (tuple(pid for pid, markers in index['by_project'].items()
                                    if any(m['key'] in marker_keys for m in markers))
                              if marker_keys else ())
                try:
                    projects = self.db.list_projects(query=query, connection=connection,
                                                     _matching_marker_ids=marker_ids, **filters)
                except sqlite3.OperationalError as error:
                    if not marker_ids or str(error) != 'no such table: json_each':
                        raise
                    # An older SQLite build without JSON1 can still search the
                    # original sources. Keep the same read transaction/ordering
                    # and never widen the result when a predicate is unavailable.
                    matched = set(marker_ids)
                    matched.update(r['id'] for r in self.db.list_projects(
                        query=query, connection=connection, **filters))
                    projects = [r for r in self.db.list_projects(connection=connection, **filters)
                                if r['id'] in matched]
            original_batch_progress, copy_names, recovery_blocked = _read_original_board_metadata(connection)
            added_dates, date_choices = _read_project_added_dates(connection, archived=archived, deleted=deleted)
            aliases, merged_ids = {}, {}
            for row in connection.execute('''SELECT DISTINCT c.canonical_id AS project_id,a.name AS alias_name
                    FROM project_name_aliases a JOIN project_canonical c ON c.project_id=a.project_id
                    ORDER BY project_id,alias_name'''):
                aliases.setdefault(row['project_id'], []).append(row['alias_name'])
            for row in connection.execute('SELECT project_id,canonical_id FROM project_canonical WHERE project_id!=canonical_id ORDER BY project_id'):
                merged_ids.setdefault(row['canonical_id'], []).append(row['project_id'])
            result = []
            status_counts = Counter(dict.fromkeys(STATUSES, 0))
            total_count = 0
            for project in projects:
                if filter_board_urgency and not board_urgency(project):
                    continue
                pid = project['id']
                if pid in recovery_blocked and project.get('website_ready_review') == 1:
                    project['website_ready_review'] = 2
                if pid in copy_names:
                    project['copy_name'] = copy_names[pid]
                project['added_on'] = added_dates.get(pid)
                project['added_on_label'] = project['added_on'] or '日期未知'
                if added_on is not None and (project['added_on'] or 'unknown') != added_on:
                    continue
                if has_range and (project['added_on'] is None
                                  or not added_from <= project['added_on'] <= added_to):
                    continue
                markers = index['by_project'].get(pid, [])
                if batch_key is not None and not any(m['key'] == batch_key for m in markers):
                    continue
                # 网页已完成只计入“全部”，不占用四个本机状态的筛选计数。
                total_count += 1
                visible_status = project_display_status(project)
                if visible_status in status_counts:
                    status_counts[visible_status] += 1
                if status is not None and visible_status != status:
                    continue
                project['batch_markers'] = markers
                if pid in aliases:
                    project['name_aliases'] = aliases[pid]
                if pid in merged_ids:
                    project['merged_project_ids'] = merged_ids[pid]
                result.append(project)
        return dict(projects=result, batch_options=index['options'], added_date_choices=date_choices,
                    warnings=index['warnings'], status_counts=dict(status_counts),
                    total_count=total_count, original_batch_progress=original_batch_progress)

    @staticmethod
    def _receipt(row, *, duplicate=False):
        value = dict(row)
        value['receipt_id'] = value['id']
        value['project_ids'] = json.loads(value['project_ids'])
        value['candidates'] = json.loads(value['candidates'])
        value['duplicate'] = duplicate
        return value

    @staticmethod
    def _commit_text(connection, receipt, projects):
        # Resolve every name before creating any batch/project. The caller owns
        # the write transaction, including review confirmation and queued intake.
        planned = resolve_text_projects(connection, projects, raw_text=receipt['raw_text'])
        batch_id, batch_name, message_id = create_intake_message(connection, receipt['batch_name'], receipt['raw_text'])
        connection.execute('UPDATE intake_receipts SET batch_name=? WHERE id=?', (batch_name, receipt['id']))
        ids, created, reused = [], [], []
        for project, existing_id in planned:
            if existing_id is None:
                pid = connection.execute('INSERT INTO projects(message_id,batch_id,name,urgent) VALUES (?,?,?,?)',
                    (message_id, batch_id, project.name.strip(), int(project.urgent))).lastrowid
                created.append(pid)
            else:
                pid = existing_id
                if pid not in reused:
                    reused.append(pid)
            if pid not in ids:
                ids.append(pid)
        if created:
            Database._assign_default_project_type(connection, created)
        reason = f'沿用 {len(reused)} 个已有项目，原状态、批次和工作目录保持。' if reused else ''
        connection.execute("UPDATE intake_receipts SET state='committed',batch_id=?,project_ids=?,reason=? WHERE id=?",
                           (batch_id, json.dumps(ids), reason, receipt['id']))
        return dict(created_project_ids=created, reused_project_ids=reused)

    @_serialized_storage
    def receive_text(self, text):
        projects, reason = classify_text(text)
        fingerprint = hashlib.sha256(text.strip().encode('utf-8')).hexdigest()
        changes = {}
        with self.db.connect() as connection:
            connection.execute('BEGIN IMMEDIATE')
            row = connection.execute('SELECT * FROM intake_receipts WHERE fingerprint=?', (fingerprint,)).fetchone()
            if row and (row['state'] != 'needs-review' or reason):
                result = self._receipt(row, duplicate=True)
            else:
                candidates = json.dumps([{'name': p.name, 'urgent': p.urgent} for p in projects], ensure_ascii=False)
                if row:
                    # 仅在用户重投时重评旧待核对项，保留原收件身份及原文。
                    receipt_id = row['id']
                    connection.execute('UPDATE intake_receipts SET candidates=? WHERE id=?', (candidates, receipt_id))
                else:
                    receipt_id = connection.execute("INSERT INTO intake_receipts(fingerprint,raw_text,candidates,state,reason,batch_name) VALUES (?,?,?,'needs-review',?,'')", (fingerprint, text, candidates, reason)).lastrowid
                    moment = datetime.now()
                    batch_name = f'{moment:%m}月{moment:%d}日 {moment:%H:%M} 收件 #{receipt_id}'
                    connection.execute('UPDATE intake_receipts SET batch_name=? WHERE id=?', (batch_name, receipt_id))
                receipt = connection.execute('SELECT * FROM intake_receipts WHERE id=?', (receipt_id,)).fetchone()
                if not reason:
                    try:
                        changes = self._commit_text(connection, receipt, projects)
                    except TextProjectConflict as error:
                        connection.execute('UPDATE intake_receipts SET reason=? WHERE id=?', (str(error), receipt_id))
                result = self._receipt(connection.execute('SELECT * FROM intake_receipts WHERE id=?', (receipt_id,)).fetchone())
                if row and changes:
                    result.update(self.task_groups.receipt_resolved(connection, receipt_id, result['project_ids']))
        result.update(changes)
        return self._attach_workspaces(result)

    @_serialized_storage
    def sync_site_tasks(self, tasks, *, cancel_event=None):
        """Import the verified original-site tasks selected by the desktop workflow."""
        cancelled(cancel_event)
        with self.db.connect() as connection:
            connection.execute('BEGIN IMMEDIATE')
            result = import_site_tasks(connection, tasks)
            cancelled(cancel_event)
        return self._attach_workspaces(result)

    @_serialized_storage
    def receive_task_text(self, text, *, group_id=None, new_round=False, request_id=None):
        return self.task_groups.receive(text, group_id=group_id, new_round=new_round,
                                        request_id=request_id)

    def _attach_workspaces(self, result):
        # 消息先提交；目录失败不能回滚或丢失已收录的需求。
        if result.get('project_ids'):
            try:
                original = list(result['project_ids'])
                result['project_ids'] = list(dict.fromkeys(self.db.canonical_project_id(pid) for pid in original))
                if result['project_ids'] != original:
                    result['original_project_ids'] = original
                workspaces = []
                project_ids = result['project_ids']
                for start in range(0, len(project_ids), MAX_PROJECTS_PER_WORKSPACE_CALL):
                    workspaces.extend(self.workspaces.ensure_projects(
                        project_ids[start:start + MAX_PROJECTS_PER_WORKSPACE_CALL]))
                result['workspaces'] = workspaces
            except (OSError, ValueError, RuntimeError) as error:
                result['workspace_error'] = str(error)
        return result

    @_serialized_storage
    def capture_message(self, raw_text, batch_name, projects=None):
        return self._attach_workspaces(super().capture_message(raw_text, batch_name, projects))

    @_serialized_storage
    def ensure_workspaces(self, project_id):
        project = self.get_project(project_id)
        with self.db.connect() as connection:
            self.db._assert_projects_editable(connection, project_id)
            ids = [row[0] for row in connection.execute('''SELECT p.id FROM projects p
                LEFT JOIN project_details d ON d.project_id=p.id
                LEFT JOIN project_deletions x ON x.project_id=p.id
                WHERE p.batch_id=? AND d.archived_at IS NULL AND x.deleted_at IS NULL
                AND NOT EXISTS(SELECT 1 FROM project_merges m WHERE m.source_id=p.id) ORDER BY p.id''', (project['batch_id'],))]
        return self.workspaces.ensure_projects(ids)

    @_serialized_storage
    def sync_personal_site_snapshot(self, snapshot, *, observe=True):
        from workbox.projects.original_site import OriginalSiteProjects
        if observe:
            self.db.observe_ready_snapshot(snapshot)
        return OriginalSiteProjects(self.db, self.workspaces).sync(snapshot.account, snapshot.tasks)

    @_serialized_storage
    def bind_personal_site_task(self, account, task, project_id):
        from workbox.projects.original_site import OriginalSiteProjects
        projects = OriginalSiteProjects(self.db, self.workspaces)
        if project_id is None:
            return projects.create_for_selected(account, task, confirmed=True)
        return projects.bind_existing(account, task, project_id, confirmed=True)

    def preview_site_rework(self, project_id):
        from workbox.projects.site_rework import preview_rework
        with self.db._ready_lock, self.db.connect() as connection:
            connection.execute('BEGIN')
            return preview_rework(connection, project_id, self.db._ready_epoch)

    @property
    def working_copy_release_enabled(self):
        from workbox.storage.managed_copy_release import preference_enabled
        with self.db.connect() as connection:
            return preference_enabled(connection)

    def preview_working_copy_release(self, project_id, *, cancel_event=None):
        from workbox.storage.managed_copy_release import preview
        return preview(self, project_id, cancel_event=cancel_event)

    def release_working_copies(self, plan, *, confirmed=False, cancel_event=None):
        from workbox.storage.managed_copy_release import release
        return release(self, plan, confirmed=confirmed, cancel_event=cancel_event)

    def restore_working_copies(self, project_id, *, event_id, confirmed=False,cancel_event=None):
        from workbox.storage.managed_copy_release import restore
        return restore(self, project_id, event_id=event_id, confirmed=confirmed,cancel_event=cancel_event)

    @_serialized_storage
    def create_site_rework(self, preview, *, confirmed=False):
        from workbox.projects.site_rework import create_rework
        return create_rework(self, preview, confirmed=confirmed)

    def get_project(self, project_id):
        result = super().get_project(project_id)
        if hasattr(self, 'workspaces'):
            result['workspace'] = self.workspaces.get_workspace(project_id)
            from workbox.storage.managed_copy_release import recovery_event
            with self.db.connect() as c:
                result['copy_recovery_event_id'] = recovery_event(c,project_id)
            if result['copy_recovery_event_id'] and result.get('website_ready_review') == 1:
                result['website_ready_review'] = 2
        if hasattr(self, 'snapshots'):
            versions = {row['zip_id']: row for row in self.snapshots.list_versions(project_id)}
            for package in result['zips']:
                package['approved'] = bool(versions.get(package['id'], {}).get('approved'))
                package['file_counts'] = versions.get(package['id'], {}).get('file_counts', [])
                package['bundle_state'] = versions.get(package['id'], {}).get('bundle_state')
                if package['bundle_state'] is None:
                    bundle = self.db.get_zip_bundle(package['id'])
                    package['bundle_state'] = bundle['state'] if bundle else None
        return result

    def pending_receipts(self):
        with self.db.connect() as connection:
            return [self._receipt(row) for row in connection.execute("SELECT * FROM intake_receipts WHERE state='needs-review' ORDER BY id DESC")]

    @_serialized_storage
    def resolve_text(self, receipt_id, projects):
        with self.db.connect() as connection:
            connection.execute('BEGIN IMMEDIATE')
            receipt = connection.execute('SELECT * FROM intake_receipts WHERE id=?', (receipt_id,)).fetchone()
            if receipt is None or receipt['state'] != 'needs-review':
                raise ValueError('这条收件已处理，请刷新。')
            changes = self._commit_text(connection, receipt, projects)
            result = self._receipt(connection.execute('SELECT * FROM intake_receipts WHERE id=?', (receipt_id,)).fetchone())
            result.update(self.task_groups.receipt_resolved(connection, receipt_id, result['project_ids']))
        result.update(changes)
        return self._attach_workspaces(result)

    def dismiss_receipt(self, receipt_id):
        with self.db.connect() as connection:
            connection.execute("UPDATE intake_receipts SET state='dismissed' WHERE id=? AND state='needs-review'", (receipt_id,))

    def get_setting(self, key, default=None):
        with self.db.connect() as connection:
            row = connection.execute('SELECT value FROM desktop_settings WHERE key=?', (key,)).fetchone()
            return json.loads(row[0]) if row else default

    def set_setting(self, key, value):
        if key == 'orb_size':
            from workbox.desktop.floating_settings import validate_floating_size
            value = validate_floating_size(value)
        elif key == 'window_shortcut':
            from workbox.desktop.global_shortcut import validate_shortcut
            value = validate_shortcut(value)
        elif key == 'manager_window_state':
            if (type(value) is not str or not 0 < len(value) <= 4096 or len(value) % 2
                    or any(character not in '0123456789abcdef' for character in value)):
                raise ValueError('无效的窗口恢复设置。')
        elif key == 'appearance_theme':
            if type(value) is not str or value not in ('light', 'dark', 'system'):
                raise ValueError('外观只支持浅色、深色或跟随系统。')
        elif key == 'appearance_font_scale':
            from workbox.desktop.theme import validate_font_scale
            value = validate_font_scale(value)
        elif key == 'delivery_panel_sizes':
            if not isinstance(value, list) or len(value) != 2 or not all(
                    type(size) is int and 0 < size <= 100000 for size in value):
                raise ValueError('无效的交付列表高度设置。')
        elif key not in {'orb_position', 'manager_geometry'} or not isinstance(value, list) or not all(type(v) is int for v in value) or len(value) not in (2, 4):
            raise ValueError('无效的窗口位置设置。')
        with self.db.connect() as connection:
            connection.execute('INSERT INTO desktop_settings(key,value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value', (key, json.dumps(value)))

    @_serialized_storage
    def import_zip(self, path, *, cancel_event=None, progress=None):
        routing = self.file_routing(path)
        if routing.get('requires_choice'):
            raise ValueError('文件归属未确定，请恢复项目或选择文件对应的项目。')
        candidates = routing['candidates']
        project_id = candidates[0]['id'] if len(candidates) == 1 else None
        return self.snapshots.archive_now(path, project_id, cancel_event=cancel_event, progress=progress)

    def file_candidates(self, path):
        return self.file_routing(path)['candidates']

    def file_routing(self, path, *, personal_account=None):
        account = site_account(personal_account) if personal_account else None
        return self._scope_file_routing(self._file_routing(path, account), account)

    @staticmethod
    def _scope_file_routing(routing, account):
        if any(row.get('reworked_as_id') for row in routing['candidates']):
            return dict(candidates=[row for row in routing['candidates']
                                    if not row.get('reworked_as_id') and (not account or
                                       row.get('original_account_username') in ('', None, account))],
                        requires_choice=True, basis='存在同名历史交付；请按原站编号和本机轮次选择新项目。')
        if not account or routing.get('requires_choice'):
            return routing
        candidates = routing['candidates']
        owned = [row for row in candidates if row.get('original_account_username') in ('', None, account)]
        if len(owned) != len(candidates):
            return dict(candidates=owned, requires_choice=True,
                        basis='文件匹配其他原站账号的项目，请明确选择')
        if any(row.get('original_account_username') and not row.get('original_task_available') for row in owned):
            return dict(candidates=owned, requires_choice=True, unavailable_site_match=len(owned) == 1,
                        basis='文件匹配的原站任务不在当前核实待办中，请明确选择')
        return routing

    def direct_file_routing(self, path, *, personal_account=None):
        """File-drop preview only; no alternate title is an assignment or a new project."""
        if not needs_numeric_check(Path(path).name):
            context = self.personal_folder_context()
            # Preserve the legacy local callback signature, not a new authorization path.
            if personal_account is None and (context is None or
                    (context[0] is None and not context[1].is_set())):
                return self.file_routing(path)
            return self.file_routing(path, personal_account=personal_account)
        account = site_account(personal_account) if personal_account else None
        routing = self._file_routing(path, account, number_review=True)
        return routing if routing.get('number_review') else self._scope_file_routing(routing, account)

    @staticmethod
    def _numeric_review(path, account, normal, active):
        # Reuse this routing pass's already-loaded active projects. No new scan or persisted proof.
        weak, seen = [], False
        for row in active:
            # The existing active/canonical projection owns account, task ID and availability.
            title = row.get('original_task_title')
            if (not title or not row.get('original_task_available') or row.get('reworked_as_id')
                    or not decimal_review_matches(Path(path).name, title)):
                continue
            seen = True
            if account and row['original_account_username'] == account:
                weak.append(row)
        if not seen:
            return normal
        # Expand only review candidates, not strong/automatic routing. Where a
        # weak number exists the other current, related version-labelled IDs
        # must not be silently lost behind the highest ranked exact title.
        related = [row for row in active if account and row.get('original_account_username') == account
                   and row.get('original_task_available') and row.get('original_task_title')
                   and review_material_matches(Path(path).name, row['original_task_title'])]
        current = {r['id']: r for r in [*normal['candidates'], *weak, *related]
                   if account and not (r.get('archived_at') or r.get('deleted_at') or r.get('reworked_as_id'))
                   and (not r.get('original_account_username') or
                       (r['original_account_username'] == account and r['original_task_available']))}
        return dict(requires_choice=True, number_review=True, review_account=account,
                    candidates=list(current.values()), basis=REVIEW_HINT)

    @_serialized_storage
    def prepare_number_review(self, path, routing, scope, *, cancel_event=None):
        if not scope or scope[1].is_set():
            return ()
        fresh = self.direct_file_routing(path, personal_account=routing.get('review_account'))
        if (not fresh.get('number_review') or
                {r['id'] for r in fresh['candidates']} != {r['id'] for r in routing['candidates']}):
            return ()
        return prepare_choices(self, path, fresh, scope, cancel_event)

    @_serialized_storage
    def receive_confirmed_number(self, choice, *, cancel_event=None, progress=None):
        if not isinstance(choice, ReviewChoice) or choice.used.is_set():
            raise ValueError(STALE)
        choice.used.set()     # Only this exact preview may be used; retries must re-confirm.
        guard = ReceiptGuard(self.db, choice, cancel_event)
        if guard.is_set():
            raise ValueError(STALE)
        routing = self.direct_file_routing(choice.source, personal_account=choice.account.username)
        ids = tuple(sorted(r['id'] for r in routing['candidates']))
        if not routing.get('number_review') or ids != choice.route_ids or choice.project_id not in ids:
            raise ValueError(STALE)
        with self.db.connect() as conn:
            guard.validate(conn)
        self._number_review_running = True
        try:
            return self.workspaces.import_file(choice.source, choice.project_id,
                cancel_event=guard, progress=progress, review_guard=guard,
                routing=dict(basis='数字标题经人工核对当前原站任务与本机编号',
                             candidate_ids=ids, manual=True))
        finally:
            self._number_review_running = False

    def _file_routing(self, path, personal_account, *, number_review=False):
        source = plain_path(path, allow_network=True)
        all_projects = {row['id']: row for row in self.list_projects(archived=None, deleted=None)}
        def protected_source(route):
            if not number_review:
                return route
            active = [row for row in all_projects.values()
                      if not row.get('archived_at') and not row.get('deleted_at')]
            reviewed = self._numeric_review(source, personal_account, route, active)
            if not reviewed.get('number_review'):
                return route
            # A previously protected source must not bypass numeric review by
            # falling into the old unrestricted manual chooser. No write target.
            reviewed['candidates'] = []
            reviewed['basis'] = '数字标题来源位于受保护的项目目录，本次未收录；请保留原件并核对来源归属。'
            return reviewed

        registered = [row for row in self.workspaces.list_workspaces(include_archived=True)
                      if path_is_within(source, row['path'])]
        registered_paths = [Path(row['path']) for row in registered]
        with self.db.connect() as connection:
            retired = [dict(row) for row in connection.execute('''SELECT w.path,c.canonical_id
                FROM project_workspaces w JOIN project_merges m ON m.source_id=w.project_id
                JOIN project_canonical c ON c.project_id=w.project_id''')]
        retained_ids = set()
        for row in retired:
            root = Path(row['path'])
            # 旧布局有活动项目登记在保留目录下，归属以其独立登记边界为准。
            if path_is_within(source, root) and not any(
                    directory != root and directory.is_relative_to(root) for directory in registered_paths):
                retained_ids.add(row['canonical_id'])
        if retained_ids:
            return protected_source(dict(candidates=[row for pid, row in all_projects.items() if pid in retained_ids
                                    and not row.get('archived_at') and not row.get('deleted_at')],
                        basis='来源位于已合并项目的保留备份目录，请明确选择保留项目后再收录。', requires_choice=True))
        protected = [all_projects.get(row['project_id'], {}) for row in registered]
        if any(row.get('deleted_at') for row in protected):
            return protected_source(dict(candidates=[], basis='来源位于已删除项目工作目录，请恢复项目或人工选择', requires_choice=True))
        if any(row.get('archived_at') for row in protected):
            return protected_source(dict(candidates=[], basis='来源位于已归档项目工作目录，请恢复项目或人工选择', requires_choice=True))
        retained = [row for row in all_projects.values() if not row.get('deleted_at')]
        active = self.list_projects()
        by_id = {row['id']: row for row in active}
        inside = [by_id[row['project_id']] for row in registered if row['project_id'] in by_id]
        normal = self._normal_file_name_route(source, all_projects, retained, inside, personal_account)
        return self._numeric_review(source, personal_account, normal, active) if number_review else normal

    def _normal_file_name_route(self, source, all_projects, retained, inside, personal_account):
        annotated = _annotated_original_route(self.db, source, all_projects.values(), inside, personal_account)
        if annotated is not None:
            return annotated
        plain = project_name_key(source.stem)
        alternates = [row for row in all_projects.values() if row.get('copy_name')
                      and project_name_key(row['copy_name']) == plain]
        confirmed_ids = {row['id'] for row in alternates}
        possible = [row for row in all_projects.values()
                    if row['id'] not in confirmed_ids and possible_glued_number_key(row['name']) == plain]

        def review_ambiguous_name(named_rows, recognized=()):
            # Keep the full stem and any actual match before treating an attachment label as part of the title.
            stems = (plain, *recognized)
            conflict = (ext in ('.docx', '.pdf', '.zip') and not (ext == '.zip' and ZIP_PROJECT_CODE.search(source.stem))
                        and any(row.get('original_task_title') and _material_version_conflict(stems, row['original_task_title'])
                                for row in named_rows + inside))
            if not possible and not conflict:
                return None
            candidates = {row['id']: row for row in named_rows + inside + possible
                          if not row.get('archived_at') and not row.get('deleted_at')
                          and (not personal_account or row.get('original_account_username') in ('', None, personal_account))}
            return dict(candidates=list(candidates.values()), requires_choice=True,
                        basis='文件名与已关联的原站任务版本不同，请明确选择' if conflict else
                              '文件名可能省略了项目序号，无法自动确认，请选择原项目')

        def include_numberless(named_rows):
            ids = {row['id'] for row in named_rows}
            additional = [row for row in alternates if row['id'] not in ids]
            if not additional:
                return named_rows, False
            unsafe = (not personal_account or any(
                row['original_account_username'] != personal_account for row in additional))
            return named_rows + additional, bool(unsafe or len(ids) + len(additional) > 1)

        ext = source.suffix.casefold()
        if ext == '.zip':
            named, recognized = match_zip_project_names(source.name, retained, include_annotations=False)
            if not named:
                named, recognized = match_zip_project_names(source.name, list(all_projects.values()))
            original_named = {row['id'] for row in named}
            named, choice = include_numberless(named)
            if recognized is None and personal_account and any(
                    row.get('original_account_username') for row in named + inside):
                candidates = {row['id']: row for row in named + inside if not row.get('archived_at')
                              and not row.get('deleted_at')
                              and row.get('original_account_username') in ('', None, personal_account)}
                return dict(candidates=list(candidates.values()), requires_choice=True,
                            basis='ZIP 批次标签与原站项目无法同时核对，请明确选择')
            if review := review_ambiguous_name(named, recognized or ()):
                return review
            if any(row.get('archived_at') or row.get('deleted_at') for row in named):
                return dict(candidates=[row for row in named if not row.get('archived_at') and not row.get('deleted_at')],
                    basis='ZIP 名称涉及已归档或已删除项目，请恢复项目或人工选择', requires_choice=True)
            if choice or {row['id'] for row in named} != original_named:
                # A saved directory and the name must not point at distinct projects.
                candidates = {row['id']: row for row in named + inside}
                return dict(candidates=list(candidates.values()), basis='ZIP 文件名匹配无编号项目名',
                            requires_choice=choice or len(candidates) > 1)
            return dict(candidates=inside or named, basis='ZIP 专门匹配规则')
        named = match_work_file_projects(source.name, retained, include_annotations=False)
        if not named['candidates']:
            # 明确材料规则仍可纠正已删除的误建名称；开放附注则必须先比较所有长名。
            named = match_work_file_projects(source.name, list(all_projects.values()))
        recognized = (named['recognized_name'],) if named['recognized_name'] else ()
        if ext == '.docx':
            ranked = [(original_site_name_match(source.stem, row['original_task_title']), row)
                      for row in all_projects.values() if row.get('original_task_title')]
            best = max((rank for rank, _ in ranked), default=OriginalSiteNameMatch.NONE)
            original = {row['id']: row for rank, row in ranked if rank and rank == best}
            if original:
                basis = {
                    OriginalSiteNameMatch.FULL: '文件名匹配已关联的原站任务全名',
                    OriginalSiteNameMatch.FORMATTED_NUMBER: '文件名与已关联原站任务的列表编号格式不同',
                    OriginalSiteNameMatch.OMITTED_NUMBER: '文件名与已关联原站任务仅有列表编号差异',
                    OriginalSiteNameMatch.OMITTED_VERSION: '文件名省略已关联原站任务的版本号',
                }[best]
                fallback = best != OriginalSiteNameMatch.FULL
                candidates = {row['id']: row for row in named['candidates']}
                candidates.update(original)
                named = dict(candidates=list(candidates.values()), basis=basis)
                if fallback and len(original) > 1:
                    named['requires_choice'] = True
                if fallback and personal_account and any(
                        row['original_account_username'] != personal_account for row in original.values()):
                    named.update(requires_choice=True,
                                 basis=basis + '，涉及其他原站账号的项目，请明确选择')
        combined, choice = include_numberless(named['candidates'])
        if combined is not named['candidates']:
            named = dict(candidates=combined, requires_choice=bool(choice or named.get('requires_choice')),
                         basis='文件名匹配项目的无编号名称')
        if review := review_ambiguous_name(named['candidates'], recognized):
            return review
        if any(row.get('archived_at') or row.get('deleted_at') for row in named['candidates']):
            return dict(candidates=[row for row in named['candidates'] if not row.get('archived_at') and not row.get('deleted_at')],
                basis=named['basis'] + '，涉及已归档或已删除项目，请恢复项目或人工选择', requires_choice=True)
        if not inside or named.get('requires_choice'):
            return named
        if not named['candidates']:
            return dict(candidates=inside, basis='已登记的项目工作目录')
        inside_ids = {row['id'] for row in inside}
        common = [row for row in named['candidates'] if row['id'] in inside_ids]
        if common:
            return dict(candidates=common, basis=named['basis'] + '，与工作目录一致')
        return dict(candidates=named['candidates'] + inside, basis='文件名与工作目录冲突，需人工选择')

    def record_file_decision(self, path, status, routing, *, project_id=None, manual=None, message=''):
        candidates = routing.get('candidates', [])
        project = next((row for row in candidates if row['id'] == project_id), None)
        if project is None and project_id is not None:
            with self.db.connect() as connection:
                project = connection.execute('SELECT name FROM projects WHERE id=?', (project_id,)).fetchone()
        return self.intake_log.append(path, status, project_id=project_id,
            project_name=project['name'] if project else '', basis=routing.get('basis', ''),
            candidate_ids=[row['id'] for row in candidates], manual=manual, message=message)

    def is_bundle_candidate(self, filename):
        if not bundle_hint(filename):
            return False
        stem = project_name_key(Path(filename).stem)
        return not any(project_name_key(name) == stem for p in self.list_projects(archived=None, deleted=None)
                       for name in [p['name'], p.get('copy_name', p['name']), *p.get('name_aliases', [])])

    def _capture_file_projects(self, source, names):
        """名称检查与收件提交共用事务，重复拖入不能产生第二组项目。"""
        wanted = {project_name_key(name) for name in names}
        if not names or len(names) > 500 or len(wanted) != len(names):
            raise ValueError('项目名称或项目数量无效。')
        with self.db.connect() as connection:
            connection.execute('BEGIN IMMEDIATE')
            if not read_policy(connection)['auto_create_projects']:
                raise ValueError(creation_disabled_message(bool(connection.execute('SELECT 1 FROM projects LIMIT 1').fetchone())))
            existing = [dict(row) for row in connection.execute('''SELECT p.id,p.name,d.archived_at,x.deleted_at
                FROM projects p LEFT JOIN project_details d ON d.project_id=p.id
                LEFT JOIN project_deletions x ON x.project_id=p.id
                WHERE NOT EXISTS(SELECT 1 FROM project_merges m WHERE m.source_id=p.id)''')
                if project_name_key(row['name']) in wanted]
            if existing:
                if len(names) == 1 and len(existing) == 1 and not existing[0]['archived_at'] and not existing[0]['deleted_at']:
                    return dict(project_ids=[existing[0]['id']], created_project_ids=[])
                # 合包中已经存在的项目不能另建、拼接或迁移到新批次。
                return dict(project_ids=[], created_project_ids=[])
            raw = '文件自动收件：' + str(source)
            candidates = json.dumps([dict(name=name, urgent=False) for name in names], ensure_ascii=False)
            seed = str(source) + candidates + datetime.now().isoformat(timespec='microseconds')
            fingerprint = hashlib.sha256(seed.encode('utf-8')).hexdigest()
            receipt_id = connection.execute('''INSERT INTO intake_receipts
                (fingerprint,raw_text,candidates,state,reason,batch_name) VALUES (?,?,?,'needs-review','','')''',
                (fingerprint, raw, candidates)).lastrowid
            moment = datetime.now()
            batch = f'{moment:%m}月{moment:%d}日 {moment:%H:%M} 文件收件 #{receipt_id}'
            connection.execute('UPDATE intake_receipts SET batch_name=? WHERE id=?', (batch, receipt_id))
            receipt = connection.execute('SELECT * FROM intake_receipts WHERE id=?', (receipt_id,)).fetchone()
            self._commit_text(connection, receipt, [ParsedProject(name) for name in names])
            result = self._receipt(connection.execute('SELECT * FROM intake_receipts WHERE id=?', (receipt_id,)).fetchone())
        result['created_project_ids'] = result['project_ids']
        result = self._attach_workspaces(result)
        if result.get('workspace_error'):
            raise RuntimeError('项目已建立，工作目录创建失败：' + result['workspace_error'])
        return result

    def _project_zip_copy(self, source, project_id, relative_parent=Path('.'), *, bundle_ids=(),
                          cancel_event=None, progress=None):
        """Check the live target and copy under the same DB writer gate as rework."""
        with self.db.connect() as c:
            self.db._assert_intake_targets(c, project_id, *bundle_ids)
        workspace = self.workspaces.get_workspace(project_id) or self.workspaces.ensure_projects([project_id])[0]
        with self.archive._lock, self.db.connect() as c:
            c.execute('BEGIN IMMEDIATE')
            self.db._assert_intake_targets(c, project_id, *bundle_ids)
            key = 'group_path' if bundle_ids else 'path'
            recorded = c.execute('SELECT path,group_path FROM project_workspaces WHERE project_id=?', (project_id,)).fetchone()
            root = _path(workspace[key])
            if not recorded or _path(recorded[key]) != root:
                raise ValueError('工作目录已变化，请重新选择项目。')
            directory = _path(root / relative_parent)
            if not directory.is_relative_to(root):
                raise ValueError('ZIP 收录相对路径超出项目工作目录。')
            directory.mkdir(parents=True, exist_ok=True)
            return self._working_zip_copy(source, directory, cancel_event=cancel_event, progress=progress)

    def _working_zip_copy(self, source, directory, *, cancel_event=None, progress=None):
        """复制明确归属的 ZIP；同内容复用，同名新内容另放收件版本目录。"""
        from workbox.storage.workspace_manager import _hash_stream, copy_verified
        directory = _path(directory)
        with self.archive._lock, ZipLease(source, movable=False) as lease:
            if not directory.is_dir():
                raise ValueError('项目工作目录不存在，ZIP 尚未收录。')
            _zip_structure(lease.stream, cancel_event)
            digest, size = _hash_stream(lease.stream, cancel_event=cancel_event)

            def same_content(candidate):
                candidate = _path(candidate)
                if not candidate.is_file():
                    return False
                with ZipLease(candidate, movable=False) as saved:
                    return _hash_stream(saved.stream, cancel_event=cancel_event) == (digest, size)

            target = _path(directory / source.name)
            if target == source or same_content(target):
                return dict(path=str(target), sha256=digest)
            if target.exists():
                versions = _path(directory / 'ZIP收件版本')
                versions.mkdir(exist_ok=True)
                index = 1
                while True:
                    folder = _path(versions / (digest[:16] + (f' ({index})' if index > 1 else '')))
                    target = _path(folder / source.name)
                    if not folder.exists():
                        folder.mkdir()
                        break
                    if same_content(target):
                        return dict(path=str(target), sha256=digest)
                    index += 1
            metadata = copy_verified(source, target, cancel_event=cancel_event, progress=progress, require_zip=True)
            if (metadata['sha256'], metadata['size']) != (digest, size):
                raise RuntimeError('ZIP 来源在收录期间变化，工作副本未通过核对。')
            return metadata

    def _already_delivered_word(self, source, routing, personal_account, *, project_id=None, cancel_event=None):
        """An unavailable binding may acknowledge only a proven repeat, never import new bytes."""
        if source.suffix.casefold() != '.docx' or not routing.get('unavailable_site_match'):
            return None
        candidate, = routing['candidates']
        pid = candidate['id']
        account = site_account(personal_account)
        if not account or project_id not in (None, pid) or candidate['original_account_username'] != account:
            return None

        from workbox.projects.archive_facts import delivery_archive_facts
        from workbox.projects.original_site import current_confirmed_file_delivery

        with self.db.connect() as connection:
            connection.execute('BEGIN IMMEDIATE')
            event = current_confirmed_file_delivery(connection, pid, account, candidate['original_task_id'])
            if event is None:
                return None
            fact = delivery_archive_facts(connection, (event,))[event['id']]
            if not fact['known']:
                return None
            archive = connection.execute('SELECT source_root,manifest FROM project_delivery_archives '
                                         'WHERE id=? AND project_id=?', (fact['source_id'], pid)).fetchone()
            if archive is None:
                return None
            entries = [item for item in json.loads(archive['manifest'])
                       if item['path'].casefold() == source.name.casefold()
                       and item.get('is_dir') is not True and item.get('type') != 'directory']
            if len(entries) != 1:
                return None
            entry, = entries
            digest, size = entry['sha256'], entry['size']
            original_target = Path(archive['source_root']) / source.name
            matches = [row for row in connection.execute('''
                SELECT * FROM work_files w WHERE w.project_id=? AND w.sha256=? AND w.size=?
                    AND NOT EXISTS (SELECT 1 FROM work_file_supersessions h WHERE h.old_file_id=w.id)
            ''', (pid, digest, size))
                if Path(row['path']) == original_target
                and Path(row['source_path']).name.casefold() == source.name.casefold()]
            if len(matches) != 1:
                return None
            work_file, = matches
            try:
                with ExitStack() as leases:
                    lease = leases.enter_context(ZipLease(source, movable=False))
                    if (lease.initial.st_size != size
                            or hash_stream(lease.stream, cancel_event=cancel_event) != (digest, size)):
                        return None
                    if hash_named_streams(lease, leases, cancel_event=cancel_event) != entry.get('streams', {}):
                        return None
                    if (identity(os.fstat(lease.stream.fileno())) != identity(lease.initial)
                            or identity(source.stat()) != identity(lease.initial)):
                        return None
                    cancelled(cancel_event)
            except (OSError, RuntimeError, ValueError):
                # 缺失、占用、可能变化或无法核对的文件仍需选择，不尝试复制。
                return None
            self.intake_log.append(source, 'duplicate', project_id=pid, project_name=candidate['name'],
                target_path=work_file['path'], sha256=digest, work_file_id=work_file['id'],
                basis='原站同账号同一任务已确认交付相同 Word，未重复收件', candidate_ids=(pid,),
                manual=False, connection=connection)
            return dict(kind='delivered_word_duplicate', file=dict(work_file), duplicate=True,
                        source_preserved=True, created_project_ids=[])

    def observe_personal_folder_context(self, snapshot, generation):
        # Written by the GUI's actual personal snapshot observation, not by
        # routing arguments; workers read one immutable tuple and its event.
        self._personal_folder_context = (snapshot, generation)

    def personal_folder_context(self):
        return getattr(self, '_personal_folder_context', None)

    @_serialized_storage
    def receive_path(self, path, project_id=None, *, cancel_event=None, progress=None, manual=None,
                     folder_items=None, personal_account=None, folder_scope=None, folder_generation=None, folder_expected=False):
        """在后台判断文件/目录与归属；需要人工选择时返回事实，界面线程再提问。"""
        routing = {}
        account_options = {'personal_account': personal_account} if personal_account else {}
        try:
            context = self.personal_folder_context()
            personal_folder = (personal_account is not None or folder_scope is not None
                               or (context is not None and (context[0] is not None or context[1].is_set())))
            if folder_items is not None:
                if not personal_folder and (manual is not True or project_id is None):
                    raise ValueError('请明确选择文件夹材料对应的项目。')
                from workbox.storage.folder_intake import FolderIntake
                result = FolderIntake(self).receive_items(folder_items, project_id,
                    cancel_event=cancel_event, progress=progress, personal_account=personal_account,
                    folder_scope=folder_scope, folder_generation=folder_generation)
                result['folder_generation'] = folder_generation or (context[1] if context else None)
                return result
            source = _path(path, allow_network=True)
            if not (personal_folder and (folder_expected or source.is_dir())):
                cancelled(cancel_event)
                self.workspaces.assert_current_source(source)
            if folder_expected or source.is_dir():
                from workbox.storage.folder_intake import FolderIntake
                result = FolderIntake(self).receive(source, project_id, cancel_event=cancel_event,
                    progress=progress, manual=manual, personal_account=personal_account,
                    folder_scope=folder_scope, folder_generation=folder_generation)
                result['manual_choice_attempted'] = manual is True
                return result
            if project_id is None and not self.is_bundle_candidate(source.name):
                routing = self.direct_file_routing(source, **account_options)
                if routing.get('number_review'):
                    # No file copy, provisional project, intake log or queued manual write.
                    return {'intake_choice': str(source), 'routing': routing}
                candidates = routing['candidates']
                if routing.get('requires_choice') or len(candidates) > 1:
                    duplicate = self._already_delivered_word(source, routing, personal_account, cancel_event=cancel_event)
                    if duplicate is not None:
                        return duplicate
                    self.record_file_decision(source, 'needs-choice', routing)
                    return {'intake_choice': str(source), 'routing': routing}
                if not candidates and not self.workspaces.settings()['auto_create_projects']:
                    routing.update(requires_choice=True, basis=creation_disabled_message(bool(self.list_projects())))
                    self.record_file_decision(source, 'needs-choice', routing)
                    return {'intake_choice': str(source), 'routing': routing}
                project_id = candidates[0]['id'] if len(candidates) == 1 else None
                manual = False
        except Exception as error:
            if personal_folder and folder_expected:
                from workbox.storage.folder_intake import FolderIntake
                return FolderIntake(self)._personal_result(path,held=True)
            self.record_file_decision(path, 'cancelled' if isinstance(error, CancelledError) else 'failed',
                routing, project_id=project_id, manual=manual, message=str(error))
            raise
        return self.receive_file(source, project_id, cancel_event=cancel_event, progress=progress, manual=manual,
                                 **account_options)

    @_serialized_storage
    def receive_file(self, path, project_id=None, *, cancel_event=None, progress=None, manual=None, personal_account=None):
        if project_id is not None:
            with self.db.connect() as c:
                self.db._assert_intake_targets(c, project_id)
        ordinary = Path(path).suffix.casefold() != '.zip'
        routing, failure_status, created = {}, 'failed', {}
        account_options = {'personal_account': personal_account} if personal_account else {}
        try:
            source = _path(path, allow_network=True)
            cancelled(cancel_event)
            self.workspaces.assert_current_source(source)
            if not source.is_file():
                raise ValueError('请选择本机普通文件，不能收录目录。')
            # ZIP 登记前先验证结构；坏包不能留下根据文件名生成的空项目。
            if not ordinary:
                source = self.snapshots._source(source)
            with ZipLease(source, movable=False) as lease:
                if not ordinary:
                    _zip_structure(lease.stream, cancel_event)
            routing = self.file_routing(source, **account_options)
            if routing.get('requires_choice') and (project_id is None or manual is False):
                duplicate = self._already_delivered_word(source, routing, personal_account,
                                                        project_id=project_id, cancel_event=cancel_event)
                if duplicate is not None:
                    return duplicate
                failure_status = 'needs-choice'
                raise ValueError('文件归属未确定，请恢复已归档项目或选择文件对应的项目。')
            if self.is_bundle_candidate(source.name):
                plan = analyze_bundle(source, self.list_projects(archived=None, deleted=None))
                if plan['state'] != 'matched' and not self.workspaces.settings()['auto_create_projects']:
                    routing.update(requires_choice=True, basis=creation_disabled_message(bool(self.list_projects())))
                    self.record_file_decision(source, 'needs-choice', routing)
                    return {'intake_choice': str(source), 'routing': routing}
                if plan['provision_names'] and not routing.get('requires_choice'):
                    created = self._capture_file_projects(source, plan['provision_names'])
                    plan = analyze_bundle(source, self.list_projects(archived=None, deleted=None))
                working = None
                if plan['state'] == 'matched':
                    self.ensure_workspaces(plan['project_ids'][0])
                    copied = self._project_zip_copy(source, plan['project_ids'][0], bundle_ids=plan['project_ids'],
                        cancel_event=cancel_event, progress=progress)
                    working = copied['path']
                # 合包稳定后按包内全部项目统一关联。
                result = self.snapshots.watch_zip(source, None)
                if working and Path(working) != source:
                    self.snapshots.watch_work_copy(working, source, None, baseline_sha256=copied['sha256'])
                result['created_project_ids'] = created.get('created_project_ids', [])
                result['working_zip_path'] = working
                return result
            choices = routing['candidates']
            if project_id is None:
                manual = False
                if len(choices) == 1 and not routing.get('requires_choice'):
                    project_id = choices[0]['id']
                elif len(choices) > 1 or routing.get('requires_choice'):
                    failure_status = 'needs-choice'
                    raise ValueError('文件归属未确定，请选择文件对应的项目。')
                else:
                    if not self.workspaces.settings()['auto_create_projects']:
                        failure_status = 'needs-choice'
                        raise ValueError(creation_disabled_message(bool(self.list_projects())))
                    name = new_file_project_name(source.name) if ordinary else source.stem.strip()
                    if not name or len(name) > 200:
                        raise ValueError('项目名称需要 1 至 200 个字符，请调整文件名。')
                    created = self._capture_file_projects(source, [name])
                    routing = self.file_routing(source, **account_options)
                    choices = routing['candidates']
                    if len(choices) != 1 or routing.get('requires_choice') or not created['project_ids']:
                        failure_status = 'needs-choice'
                        raise ValueError('文件归属发生变化，请重新选择对应项目。')
                    project_id = choices[0]['id']
                    if created.get('created_project_ids'):
                        routing['basis'] += '，根据文件名自动新建项目'
            elif manual is False and (routing.get('requires_choice') or len(choices) != 1 or choices[0]['id'] != project_id):
                # 文件可能在队列等待期间改名、移动或出现同名项目，不能使用过期判断。
                raise ValueError('文件归属发生变化，请重新选择对应项目。')
            self.ensure_workspaces(project_id)
            if not ordinary:
                copied = self._project_zip_copy(source, project_id,
                    cancel_event=cancel_event, progress=progress)
                working = copied['path']
                result = self.snapshots.watch_zip(source, project_id)
                if Path(working) != source:
                    self.snapshots.watch_work_copy(working, source, project_id, baseline_sha256=copied['sha256'])
                result['working_zip_path'] = working
            else:
                result = self.workspaces.import_file(source, project_id, cancel_event=cancel_event, progress=progress,
                    routing=dict(basis=routing['basis'], candidate_ids=[row['id'] for row in choices], manual=manual))
            result['created_project_ids'] = created.get('created_project_ids', [])
            return result
        except Exception as error:
            try:
                self.record_file_decision(path, 'cancelled' if isinstance(error, CancelledError) else failure_status,
                    routing, project_id=project_id, manual=manual, message=str(error))
            except Exception as log_error:
                error.add_note('收录记录写入失败：' + str(log_error))
            raise

    @_serialized_storage
    def scan_archives(self, now=None, *, cancel_event=None, progress=None):
        return self.snapshots.scan(now, cancel_event=cancel_event, progress=progress)

    def link_zip(self, zip_id, project_id):
        if self.snapshots.is_snapshot(zip_id):
            return self.snapshots.link_zip(zip_id, project_id)
        return self.archive.link_zip(zip_id, project_id)

    @_serialized_storage
    def archive_work_file(self, project_id, work_file_id, *, confirmed=False, cancel_event=None, progress=None):
        return self.workspaces.archive_existing(project_id, work_file_id,
            confirmed=confirmed, cancel_event=cancel_event)

    def _empty_delivery_project(self, project_id):
        from workbox.storage.delivery_archive import ProjectDeliveryArchive

        project = self.get_project(project_id)
        if (project['status'] not in ('待开发', '开发中', '待交付') or any(
                project.get(key) for key in ('archived_at', 'deleted_at', 'merged_into_id',
                    'block_reason', 'website_completed', 'delivered_at', 'delivered_zip_id', 'zips'))):
            raise ValueError('只有没有材料、尚未交付的项目可作本地确认。')
        with self.db.connect() as connection:
            if connection.execute('SELECT 1 FROM work_files WHERE project_id=? LIMIT 1', (project_id,)).fetchone():
                raise ValueError('项目已有登记的工作材料，请核对文件后按正常方式交付。')
        if project.get('workspace'):
            root, excluded, _ = ProjectDeliveryArchive._source(self, self.workspaces, project_id)
            if ProjectDeliveryArchive._files(root, excluded, include_temporary=True):
                raise ValueError('项目有工作文件，请按正常方式交付。')
        return project

    def can_confirm_empty_delivery(self, project_id):
        try:
            self._empty_delivery_project(project_id)
        except (KeyError, OSError, ValueError):
            return False
        return True

    @_serialized_storage
    def confirm_empty_delivery(self, project_id, *, confirmed=False):
        if confirmed is not True:
            raise ValueError('无文件交付需要你明确确认。')
        with self.db.connect() as connection:
            connection.execute('BEGIN IMMEDIATE')
            self.db._assert_projects_editable(connection, project_id)
            project = self._empty_delivery_project(project_id)
            connection.execute("""UPDATE projects SET status='已交付',
                updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id=?""", (project_id,))
            connection.execute('INSERT INTO local_empty_deliveries(project_id,previous_status) VALUES (?,?)',
                               (project_id, project['status']))
        return project_id

    @_serialized_storage
    def confirm_delivery(self, project_id, zip_id=None, *, confirmed=False, cancel_event=None, progress=None):
        self._guard_website_completed((project_id,))
        if zip_id is not None:
            return super().confirm_delivery(project_id, zip_id, confirmed=confirmed,
                cancel_event=cancel_event, progress=progress)
        from workbox.storage.delivery_archive import ProjectDeliveryArchive
        return ProjectDeliveryArchive(self, self.workspaces).confirm(project_id, confirmed=confirmed,
            cancel_event=cancel_event, progress=progress)

    @_serialized_storage
    def confirm_project_deliveries(self, project_ids, *, confirmed=False, cancel_event=None, progress=None) -> dict:
        """Copy and verify each project's work files before recording all deliveries."""
        project_ids = self.db._validated_project_ids(project_ids)
        self._guard_website_completed(project_ids)
        from workbox.storage.delivery_archive import ProjectDeliveryArchive
        return ProjectDeliveryArchive(self, self.workspaces).confirm_many(project_ids, confirmed=confirmed,
            cancel_event=cancel_event, progress=progress)

    def _guard_website_completed(self, project_ids):
        selection = tuple(pid for pid in project_ids if type(pid) is int and pid > 0)
        if selection:
            with self.db.connect() as connection:
                if any(connection.execute(f'''SELECT 1 FROM original_site_active_projects o
                        JOIN projects p ON p.id=o.active_project_id WHERE o.active_project_id=?
                        AND {WEBSITE_COMPLETED_SQL}
                        AND p.status!='已交付' ''', (pid,)).fetchone() for pid in selection):
                    raise ValueError('原站已完成；不能作为新的本机交付重复办理。')

    def preview_project_rename(self, project_id, name, merge_target_id=None, *, cancel_event=None, progress=None):
        return self.project_changes.preview(project_id, name, merge_target_id,
                                            cancel_event=cancel_event, progress=progress)

    def _commit_project_change(self, plan, operation_id, mapping, result, *, cancel_event=None):
        return self.project_changes.commit(plan, operation_id, mapping, result, cancel_event=cancel_event)

    def rename_project(self, project_id, name, *, expected_token=None, merge_target_id=None,
                       confirmed_merge=False, cancel_event=None, progress=None):
        return self.project_changes.execute(project_id, name, expected_token=expected_token,
            merge_target_id=merge_target_id, confirmed_merge=confirmed_merge,
            cancel_event=cancel_event, progress=progress)
