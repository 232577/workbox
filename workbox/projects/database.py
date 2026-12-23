"""Small, local SQLite store. Every connection is short-lived and thread-local."""

from __future__ import annotations

import sqlite3
import re
import json
import hashlib
import os
from threading import RLock
from datetime import date, datetime, time, timedelta, timezone
from contextlib import ExitStack, contextmanager, nullcontext
from pathlib import Path, PurePosixPath
from typing import Iterator
from workbox.projects.workflow_policy import read_policy
from workbox.projects.project_names import project_name_key

STATUSES = ("待开发", "开发中", "待交付", "已交付")
DELIVERY_TIMEZONE = timezone(timedelta(hours=8))
# Keep local-clock evidence out of the legacy UTC ordering/marker columns. A
# downgraded client must still be able to accept a fresh absolute observation.
SITE_OPERATION_MATCH_SQL = """c.task_id=o.task_id AND c.project_id=o.project_id
      AND c.account_username=o.account_username AND c.title=o.title AND c.revision=o.revision
      AND c.stage=o.stage AND c.round=o.round AND c.return_revision=o.return_revision
      AND o.website_observed_at='' AND o.website_completed_revision=''"""
SITE_OPERATION_SQL = f"""(SELECT c.observed_at FROM original_site_operation_clock c
    WHERE c.active_project_id=o.active_project_id AND {SITE_OPERATION_MATCH_SQL})"""
# Always join the unique active project as o. No binding or a stale revision is not a completion.
WEBSITE_COMPLETED_SQL = f"""((o.website_completed_revision IS NOT NULL AND o.website_completed_revision != ''
                             AND o.website_completed_revision=o.revision)
                         OR (o.stage='材料完成' AND {SITE_OPERATION_SQL} IS NOT NULL))"""
LOCAL_EMPTY_DELIVERY_SQL = """(p.status='已交付' AND COALESCE(p.delivered_at,'')=''
    AND COALESCE(p.delivered_zip_id,0)=0 AND EXISTS (
        SELECT 1 FROM local_empty_deliveries e WHERE e.project_id=p.id))"""


READY_REVIEW_LABEL = '原站待制作 / 本机曾交付·待核对'
READY_ORDER_LABEL = '原站待制作 / 历史交付待核对'

# A board projection, not delivery authorization. Only the current effective
# local FILE event with no original-site delivery request qualifies.
WEBSITE_READY_REVIEW_SQL = f"""CASE WHEN p.status='已交付' AND o.available=1
    AND o.stage='待制作' AND o.project_id=p.id AND o.title=p.name
    AND COALESCE(p.delivered_at,'')!='' AND p.delivered_zip_id IS NULL
    AND NOT EXISTS (SELECT 1 FROM project_details pd WHERE pd.project_id=p.id AND pd.archived_at IS NOT NULL)
    AND NOT EXISTS (SELECT 1 FROM project_change_blocks cb WHERE cb.project_id=p.id)
    AND NOT EXISTS (SELECT 1 FROM project_deletions del WHERE del.project_id=p.id)
    AND NOT EXISTS (SELECT 1 FROM project_merges pm WHERE pm.target_id=p.id OR pm.source_id=p.id)
    AND NOT EXISTS (SELECT 1 FROM original_site_deliveries s WHERE s.project_id=p.id)
    AND EXISTS (SELECT 1 FROM delivery_events e WHERE e.project_id=p.id
        AND e.occurred_at=p.delivered_at AND e.kind='manual-files' AND e.project_name=p.name
        AND e.archive_path!='' AND e.archive_signature IS NOT NULL AND e.zip_id IS NULL
        AND e.id=(SELECT max(le.id) FROM delivery_events le WHERE le.project_id=p.id)
        AND NOT COALESCE((SELECT a.voided FROM delivery_event_actions a WHERE a.event_id=e.id
                          ORDER BY a.id DESC LIMIT 1),0))
    THEN CASE WHEN ready_review(o.account_username,o.task_id,o.title,o.revision,
        COALESCE(NULLIF(o.website_observed_at,''),{SITE_OPERATION_SQL}),p.delivered_at)=1
        AND o.return_revision=''
        AND EXISTS (SELECT 1 FROM site_task_project_links sl WHERE sl.task_id=o.task_id AND sl.project_id=p.id)
        AND NOT EXISTS (SELECT 1 FROM original_site_bindings b WHERE b.task_id=o.task_id AND b.project_id!=p.id)
        AND NOT EXISTS (SELECT 1 FROM original_site_reworks rw WHERE rw.old_id=p.id)
        THEN 1
        WHEN ready_review(o.account_username,o.task_id,o.title,o.revision,
            COALESCE(NULLIF(o.website_observed_at,''),{SITE_OPERATION_SQL}),p.delivered_at)!=0
        THEN 2 ELSE 0 END
    ELSE 0 END"""


def _ready_order(proofs, account, task_id, title, revision, observed, delivered):
    if not observed or proofs.get((account, task_id, title, revision)) != observed:
        return 0
    try:
        event = datetime.fromisoformat(delivered.replace('Z', '+00:00'))
        if event.tzinfo is None:
            return 0
        if observed.startswith('site-local:'):
            wall = datetime.strptime(observed[11:], '%Y-%m-%d %H:%M:%S')
            # Legal UTC offsets are strictly inside +/-24h. For overlapping
            # intervals no order can be established: keep the historical lane.
            gap = wall - event.astimezone(timezone.utc).replace(tzinfo=None)
            return 1 if gap > timedelta(days=1) else 2 if gap > -timedelta(days=1) else 0
        source = datetime.fromisoformat(observed.replace('Z', '+00:00'))
        return int(source.tzinfo is not None and source > event)
    except (TypeError, ValueError, OverflowError):
        return 0


def project_display_status(project):
    """网页完成是已验证的显示标记，不改写本机状态，也不代表本机已交付。"""
    if project.get('website_completed') and project['status'] != '已交付':
        return '网页已完成'
    return project['status']


def project_display_label(project):
    if project.get('website_ready_review'):
        return READY_REVIEW_LABEL if project['website_ready_review'] == 1 else READY_ORDER_LABEL
    if project.get('local_empty_delivery'):
        return '无文件确认'
    return project_display_status(project)


SCHEMA = """
BEGIN IMMEDIATE;
CREATE TABLE IF NOT EXISTS batches (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL COLLATE NOCASE UNIQUE CHECK(length(trim(name)) > 0),
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY,
    batch_id INTEGER NOT NULL REFERENCES batches(id),
    raw_text TEXT NOT NULL CHECK(length(trim(raw_text)) > 0),
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
CREATE TABLE IF NOT EXISTS projects (
    id INTEGER PRIMARY KEY,
    message_id INTEGER NOT NULL REFERENCES messages(id),
    batch_id INTEGER NOT NULL REFERENCES batches(id),
    name TEXT NOT NULL CHECK(length(trim(name)) > 0),
    status TEXT NOT NULL DEFAULT '待开发'
        CHECK(status IN ('待开发','开发中','待交付','已交付')),
    urgent INTEGER NOT NULL DEFAULT 0 CHECK(urgent IN (0,1)),
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    delivered_at TEXT,
    delivered_zip_id INTEGER REFERENCES zips(id)
);
CREATE TABLE IF NOT EXISTS zips (
    id INTEGER PRIMARY KEY,
    project_id INTEGER REFERENCES projects(id),
    path TEXT NOT NULL,
    filename TEXT NOT NULL,
    size INTEGER NOT NULL CHECK(size > 0),
    sha256 TEXT NOT NULL CHECK(length(sha256) = 64),
    mtime_ns INTEGER NOT NULL,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    UNIQUE(path, sha256)
);
CREATE INDEX IF NOT EXISTS idx_projects_batch ON projects(batch_id);
CREATE INDEX IF NOT EXISTS idx_projects_status ON projects(status);
CREATE INDEX IF NOT EXISTS idx_projects_message ON projects(message_id);
CREATE INDEX IF NOT EXISTS idx_zips_project ON zips(project_id);
CREATE TABLE IF NOT EXISTS project_details (
    project_id INTEGER PRIMARY KEY REFERENCES projects(id),
    notes TEXT NOT NULL DEFAULT '',
    due_date TEXT,
    archived_at TEXT
);
CREATE TABLE IF NOT EXISTS local_empty_deliveries (
    id INTEGER PRIMARY KEY,
    project_id INTEGER NOT NULL REFERENCES projects(id),
    previous_status TEXT NOT NULL,
    confirmed_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
CREATE INDEX IF NOT EXISTS idx_local_empty_delivery_project ON local_empty_deliveries(project_id);
CREATE TABLE IF NOT EXISTS project_deletions (
    project_id INTEGER PRIMARY KEY REFERENCES projects(id),
    deleted_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    previous_archived_at TEXT
);
CREATE TABLE IF NOT EXISTS project_merges (
    source_id INTEGER PRIMARY KEY REFERENCES projects(id),
    target_id INTEGER NOT NULL REFERENCES projects(id) CHECK(source_id!=target_id),
    operation_id TEXT NOT NULL UNIQUE,
    snapshot_json TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
CREATE TRIGGER IF NOT EXISTS project_merges_no_update BEFORE UPDATE ON project_merges
BEGIN SELECT RAISE(ABORT,'项目合并记录仅允许追加，不能修改。'); END;
CREATE TRIGGER IF NOT EXISTS project_merges_no_delete BEFORE DELETE ON project_merges
BEGIN SELECT RAISE(ABORT,'项目合并记录仅允许追加，不能删除。'); END;
CREATE TABLE IF NOT EXISTS project_change_commits (
    operation_id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    source_id INTEGER NOT NULL REFERENCES projects(id),
    target_id INTEGER REFERENCES projects(id),
    new_name TEXT NOT NULL,
    committed_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
CREATE TABLE IF NOT EXISTS project_change_blocks (
    project_id INTEGER PRIMARY KEY REFERENCES projects(id),
    operation_id TEXT NOT NULL,
    reason TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS project_name_aliases (
    id INTEGER PRIMARY KEY,
    project_id INTEGER NOT NULL REFERENCES projects(id),
    name TEXT NOT NULL,
    normalized_name TEXT NOT NULL,
    operation_id TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    UNIQUE(project_id,normalized_name,operation_id)
);
CREATE INDEX IF NOT EXISTS idx_project_alias_normalized ON project_name_aliases(normalized_name);
CREATE VIEW IF NOT EXISTS project_canonical AS
    WITH RECURSIVE chain(project_id,canonical_id) AS (
        SELECT id,id FROM projects
        UNION ALL
        SELECT c.project_id,m.target_id FROM chain c JOIN project_merges m ON m.source_id=c.canonical_id
    )
    SELECT project_id,canonical_id FROM chain c
    WHERE NOT EXISTS (SELECT 1 FROM project_merges m WHERE m.source_id=c.canonical_id);
CREATE TABLE IF NOT EXISTS zip_bundles (
    zip_id INTEGER PRIMARY KEY REFERENCES zips(id),
    declared_count INTEGER,
    member_names TEXT NOT NULL,
    match_state TEXT NOT NULL CHECK(match_state IN ('matched','needs-review')),
    reason TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS zip_bundle_members (
    zip_id INTEGER NOT NULL REFERENCES zips(id),
    project_id INTEGER NOT NULL REFERENCES projects(id),
    PRIMARY KEY(zip_id,project_id)
);
CREATE INDEX IF NOT EXISTS idx_zip_bundle_project ON zip_bundle_members(project_id);
CREATE VIEW IF NOT EXISTS zip_project_links AS
    SELECT id AS zip_id,project_id FROM zips WHERE project_id IS NOT NULL
    UNION SELECT zip_id,project_id FROM zip_bundle_members;
CREATE TABLE IF NOT EXISTS zip_project_approvals (
    project_id INTEGER PRIMARY KEY REFERENCES projects(id),
    zip_id INTEGER NOT NULL REFERENCES zips(id)
);
CREATE TABLE IF NOT EXISTS zip_approval_migrations (
    name TEXT PRIMARY KEY
);
CREATE TABLE IF NOT EXISTS zip_project_file_counts (
    zip_id INTEGER NOT NULL REFERENCES zips(id),
    project_id INTEGER NOT NULL REFERENCES projects(id),
    file_count INTEGER NOT NULL CHECK(typeof(file_count)='integer' AND file_count >= 0),
    decided_status TEXT NOT NULL CHECK(decided_status IN ('待交付','已交付')),
    rule TEXT NOT NULL CHECK(rule='zip-file-count-v1'),
    checked_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    PRIMARY KEY(zip_id,project_id)
);
CREATE TABLE IF NOT EXISTS zip_file_count_policies (
    zip_id INTEGER NOT NULL REFERENCES zips(id),
    project_id INTEGER NOT NULL REFERENCES projects(id),
    auto_deliver_zip INTEGER NOT NULL CHECK(auto_deliver_zip IN (0,1)),
    zip_delivery_min_files INTEGER NOT NULL CHECK(zip_delivery_min_files BETWEEN 1 AND 10000),
    PRIMARY KEY(zip_id,project_id)
);
CREATE TABLE IF NOT EXISTS delivery_events (
    id INTEGER PRIMARY KEY,
    project_id INTEGER NOT NULL REFERENCES projects(id),
    project_name TEXT NOT NULL,
    batch_name TEXT NOT NULL,
    kind TEXT NOT NULL CHECK(kind IN ('auto-zip','manual-zip','manual-files','legacy')),
    zip_id INTEGER REFERENCES zips(id),
    archive_path TEXT NOT NULL,
    archive_signature TEXT,
    occurred_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    legacy_source_key TEXT UNIQUE
);
CREATE INDEX IF NOT EXISTS idx_delivery_events_time ON delivery_events(occurred_at DESC,id DESC);
CREATE INDEX IF NOT EXISTS idx_delivery_events_project ON delivery_events(project_id,occurred_at DESC,id DESC);
CREATE TRIGGER IF NOT EXISTS delivery_events_no_update BEFORE UPDATE ON delivery_events
BEGIN SELECT RAISE(ABORT,'交付事实仅允许追加，不能修改。'); END;
CREATE TRIGGER IF NOT EXISTS delivery_events_no_delete BEFORE DELETE ON delivery_events
BEGIN SELECT RAISE(ABORT,'交付事实仅允许追加，不能删除。'); END;
CREATE TABLE IF NOT EXISTS delivery_event_actions (
    id INTEGER PRIMARY KEY,
    event_id INTEGER NOT NULL REFERENCES delivery_events(id),
    voided INTEGER NOT NULL CHECK(voided IN (0,1)),
    reason TEXT NOT NULL DEFAULT '' CHECK(length(reason)<=1000),
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
CREATE INDEX IF NOT EXISTS idx_delivery_event_actions_event ON delivery_event_actions(event_id,id DESC);
CREATE TRIGGER IF NOT EXISTS delivery_event_actions_no_update BEFORE UPDATE ON delivery_event_actions
BEGIN SELECT RAISE(ABORT,'交付管理记录仅允许追加，不能修改。'); END;
CREATE TRIGGER IF NOT EXISTS delivery_event_actions_no_delete BEFORE DELETE ON delivery_event_actions
BEGIN SELECT RAISE(ABORT,'交付管理记录仅允许追加，不能删除。'); END;
CREATE TABLE IF NOT EXISTS project_delivery_history_markers (
    id INTEGER PRIMARY KEY,
    project_id INTEGER NOT NULL REFERENCES projects(id),
    effective_day TEXT NOT NULL CHECK(length(effective_day)=10 AND
        effective_day GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'),
    active INTEGER NOT NULL CHECK(active IN (0,1)),
    reason TEXT NOT NULL DEFAULT '' CHECK(length(reason)<=1000),
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
CREATE INDEX IF NOT EXISTS idx_project_delivery_history_markers_project
    ON project_delivery_history_markers(project_id,id DESC);
CREATE TRIGGER IF NOT EXISTS project_delivery_history_markers_no_update
    BEFORE UPDATE ON project_delivery_history_markers
BEGIN SELECT RAISE(ABORT,'历史交付统计规则仅允许追加，不能修改。'); END;
CREATE TRIGGER IF NOT EXISTS project_delivery_history_markers_no_delete
    BEFORE DELETE ON project_delivery_history_markers
BEGIN SELECT RAISE(ABORT,'历史交付统计规则仅允许追加，不能删除。'); END;
CREATE TABLE IF NOT EXISTS project_delivery_count_actions (
    id INTEGER PRIMARY KEY,
    project_id INTEGER NOT NULL REFERENCES projects(id),
    included INTEGER NOT NULL CHECK(included IN (0,1)),
    reason TEXT NOT NULL DEFAULT '' CHECK(length(reason)<=1000),
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
CREATE INDEX IF NOT EXISTS idx_project_delivery_count_actions_project
    ON project_delivery_count_actions(project_id,id DESC);
CREATE TRIGGER IF NOT EXISTS project_delivery_count_actions_no_update
    BEFORE UPDATE ON project_delivery_count_actions
BEGIN SELECT RAISE(ABORT,'任务量资格记录仅允许追加，不能修改。'); END;
CREATE TRIGGER IF NOT EXISTS project_delivery_count_actions_no_delete
    BEFORE DELETE ON project_delivery_count_actions
BEGIN SELECT RAISE(ABORT,'任务量资格记录仅允许追加，不能删除。'); END;
CREATE TABLE IF NOT EXISTS project_types (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL CHECK(length(trim(name)) BETWEEN 1 AND 40),
    normalized_name TEXT NOT NULL UNIQUE,
    active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1)),
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
CREATE TABLE IF NOT EXISTS project_type_links (
    project_id INTEGER PRIMARY KEY REFERENCES projects(id),
    type_id INTEGER NOT NULL REFERENCES project_types(id),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
CREATE INDEX IF NOT EXISTS idx_project_type_links_type ON project_type_links(type_id);
CREATE TABLE IF NOT EXISTS project_type_migrations (
    name TEXT PRIMARY KEY,
    seeded_types TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS project_type_defaults (
    id INTEGER PRIMARY KEY CHECK(id=1),
    type_id INTEGER REFERENCES project_types(id),
    is_factory INTEGER NOT NULL CHECK(is_factory IN (0,1))
);
CREATE TABLE IF NOT EXISTS delivery_event_migrations (
    name TEXT PRIMARY KEY
);
CREATE TABLE IF NOT EXISTS site_task_project_links (
    task_id TEXT PRIMARY KEY NOT NULL,
    project_id INTEGER NOT NULL REFERENCES projects(id)
);
CREATE INDEX IF NOT EXISTS idx_site_task_project_links_project ON site_task_project_links(project_id);
CREATE TABLE IF NOT EXISTS original_site_bindings (
    account_username TEXT NOT NULL,
    task_id TEXT NOT NULL,
    project_id INTEGER NOT NULL UNIQUE REFERENCES projects(id),
    title TEXT NOT NULL,
    revision TEXT NOT NULL,
    stage TEXT NOT NULL,
    round INTEGER NOT NULL DEFAULT 1 CHECK(round>=1),
    return_revision TEXT NOT NULL DEFAULT '',
    available INTEGER NOT NULL DEFAULT 1 CHECK(available IN (0,1)),
    source_batch_id TEXT NOT NULL DEFAULT '',
    source_batch_name TEXT NOT NULL DEFAULT '',
    source_urgency TEXT NOT NULL DEFAULT '',
    source_copy_alias TEXT,
    source_intake_alias TEXT NOT NULL DEFAULT '',
    website_completed_revision TEXT NOT NULL DEFAULT '',
    website_observed_at TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (account_username,task_id)
);
CREATE INDEX IF NOT EXISTS idx_original_site_bindings_task ON original_site_bindings(task_id);
-- Historical association, never an active routing or submission authority.
CREATE TABLE IF NOT EXISTS original_site_reworks (
    old_id INTEGER PRIMARY KEY REFERENCES projects(id),
    new_id INTEGER NOT NULL UNIQUE REFERENCES projects(id),
    event_id INTEGER NOT NULL UNIQUE REFERENCES delivery_events(id),
    account TEXT NOT NULL, task_id TEXT NOT NULL, title TEXT NOT NULL,
    revision TEXT NOT NULL, observed TEXT NOT NULL,
    round_number INTEGER NOT NULL CHECK(round_number>=2),
    CHECK(old_id!=new_id), UNIQUE(account,task_id,round_number)
);
CREATE TRIGGER IF NOT EXISTS original_site_reworks_no_update BEFORE UPDATE ON original_site_reworks
BEGIN SELECT RAISE(ABORT,'重做记录不可修改'); END;
CREATE TRIGGER IF NOT EXISTS original_site_reworks_no_delete BEFORE DELETE ON original_site_reworks
BEGIN SELECT RAISE(ABORT,'重做记录不可删除'); END;
CREATE TABLE IF NOT EXISTS original_site_operation_clock (
    task_id TEXT PRIMARY KEY NOT NULL,
    project_id INTEGER NOT NULL UNIQUE REFERENCES original_site_bindings(project_id) ON DELETE CASCADE,
    active_project_id INTEGER NOT NULL,
    account_username TEXT NOT NULL,
    title TEXT NOT NULL,
    revision TEXT NOT NULL,
    stage TEXT NOT NULL,
    round INTEGER NOT NULL,
    return_revision TEXT NOT NULL,
    observed_at TEXT NOT NULL CHECK(observed_at!='')
);
-- INSERT also fires on REPLACE, even with recursive_triggers off.
CREATE TRIGGER IF NOT EXISTS original_site_clock_new_binding AFTER INSERT ON original_site_bindings
BEGIN
    DELETE FROM original_site_operation_clock WHERE task_id=NEW.task_id OR project_id=NEW.project_id;
END;
CREATE VIEW IF NOT EXISTS original_site_active_projects AS
    WITH candidates AS (
        SELECT b.*, c.canonical_id AS active_project_id
        FROM original_site_bindings b JOIN project_canonical c ON c.project_id=b.project_id
    ), unique_projects AS (
        SELECT active_project_id FROM candidates GROUP BY active_project_id HAVING COUNT(*)=1
    )
    SELECT b.* FROM candidates b JOIN unique_projects u USING(active_project_id)
    WHERE NOT EXISTS (
        SELECT 1 FROM site_task_project_links l JOIN project_canonical c ON c.project_id=l.project_id
        WHERE c.canonical_id=b.active_project_id AND l.task_id!=b.task_id
    );
CREATE TABLE IF NOT EXISTS original_site_deliveries (
    event_id INTEGER PRIMARY KEY REFERENCES delivery_events(id),
    project_id INTEGER NOT NULL REFERENCES original_site_bindings(project_id),
    title TEXT NOT NULL,
    round INTEGER NOT NULL CHECK(round>=1),
    status TEXT NOT NULL CHECK(status IN ('pending','needs_check','completed','superseded')),
    claim_token TEXT NOT NULL DEFAULT '',
    claim_revision TEXT NOT NULL DEFAULT '',
    approved_revision TEXT NOT NULL DEFAULT '',
    return_revision TEXT NOT NULL DEFAULT '',
    receipt_id TEXT NOT NULL DEFAULT '',
    reason TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_original_site_deliveries_project ON original_site_deliveries(project_id,round,event_id);
PRAGMA user_version = 1;
COMMIT;
"""


def canonical_database_path(path: str | Path) -> Path:
    """Canonical identity shared by SQLite, desktop leases and activation."""
    return Path(path).expanduser().resolve()


class Database:
    def __init__(self, path: str | Path):
        self._ready_proofs = {}
        self._ready_session = None
        self._ready_lock = RLock()
        self._ready_epoch = 0
        self.path = canonical_database_path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as connection:
            version = connection.execute("PRAGMA user_version").fetchone()[0]
            if version not in (0, 1):
                raise ValueError(f"不支持的数据库版本 {version}，未修改已有数据。")
            connection.execute("PRAGMA journal_mode=WAL")
            connection.executescript(SCHEMA)
            connection.execute('BEGIN IMMEDIATE')
            columns = connection.execute('PRAGMA table_info(original_site_deliveries)').fetchall()
            if not any(row['name'] == 'approved_revision' for row in columns):
                connection.execute("ALTER TABLE original_site_deliveries ADD COLUMN approved_revision TEXT NOT NULL DEFAULT ''")
            binding_columns = {row['name'] for row in connection.execute('PRAGMA table_info(original_site_bindings)')}
            for column in ('source_batch_id', 'source_batch_name', 'source_urgency'):
                if column not in binding_columns:
                    connection.execute(f"ALTER TABLE original_site_bindings ADD COLUMN {column} TEXT NOT NULL DEFAULT ''")
            if 'source_copy_alias' not in binding_columns:
                connection.execute("ALTER TABLE original_site_bindings ADD COLUMN source_copy_alias TEXT")
            if 'source_intake_alias' not in binding_columns:
                connection.execute("ALTER TABLE original_site_bindings ADD COLUMN source_intake_alias TEXT NOT NULL DEFAULT ''")
                connection.execute("UPDATE original_site_bindings SET source_intake_alias=source_copy_alias WHERE available=1 AND source_copy_alias IS NOT NULL")
            if 'website_completed_revision' not in binding_columns:
                connection.execute("ALTER TABLE original_site_bindings ADD COLUMN website_completed_revision TEXT NOT NULL DEFAULT ''")
            if 'website_observed_at' not in binding_columns:
                connection.execute("ALTER TABLE original_site_bindings ADD COLUMN website_observed_at TEXT NOT NULL DEFAULT ''")
            # Also invalidate after an older writer changes the generation and
            # changes it back. Install only after upgrading pre-observation DBs.
            connection.execute('''CREATE TRIGGER IF NOT EXISTS original_site_clock_changed_binding
                AFTER UPDATE ON original_site_bindings
                BEGIN
                    DELETE FROM original_site_operation_clock WHERE task_id IN (OLD.task_id, NEW.task_id)
                    AND ((OLD.account_username, OLD.task_id, OLD.project_id, OLD.title, OLD.revision, OLD.stage,
                          OLD.round, OLD.return_revision, OLD.website_completed_revision, OLD.website_observed_at)
                     IS NOT (NEW.account_username, NEW.task_id, NEW.project_id, NEW.title, NEW.revision, NEW.stage,
                             NEW.round, NEW.return_revision, NEW.website_completed_revision, NEW.website_observed_at)
                         OR (NEW.available=1 AND project_id!=NEW.project_id));
                END''')
            # An explicitly confirmed merge can change the canonical project
            # without changing the remote task. Carry only the surviving unique
            # binding, in the merge transaction, even for a downgraded writer.
            connection.execute(f'''CREATE TRIGGER IF NOT EXISTS original_site_clock_merge
                AFTER INSERT ON project_merges
                BEGIN
                    UPDATE original_site_operation_clock SET active_project_id=NEW.target_id
                    WHERE active_project_id=NEW.source_id AND project_id IN (
                        SELECT c.project_id FROM original_site_active_projects o
                        JOIN original_site_operation_clock c ON {SITE_OPERATION_MATCH_SQL}
                        WHERE o.active_project_id=NEW.target_id);
                END''')
            self._migrate_delivery_events(connection)
            self._migrate_project_type_presets(connection)
            self._migrate_default_project_type(connection)

    def observe_ready_snapshot(self, snapshot):
        from workbox.team_delivery.contracts import Stage
        from workbox.team_delivery.site_attempt import site_account
        account = snapshot.account if snapshot is not None else None
        proofs = {}
        if account and account.id and account.session and account.role == 'material' and account.username:
            ids = [t.id for t in snapshot.tasks]
            if len(ids) == len(set(ids)) and all(t.owner_id == account.id for t in snapshot.tasks):
                proofs = {(site_account(account.username), t.id, t.title, t.revision): t.website_observed_at
                          for t in snapshot.tasks if t.stage is Stage.READY and t.revision
                          and t.website_verified_revision == t.revision and t.website_observed_at}
        session = (account.id, account.username, account.session) if account and proofs else None
        with self._ready_lock:
            changed = proofs != self._ready_proofs or session != self._ready_session
            if changed:
                self._ready_epoch += 1
            self._ready_session, self._ready_proofs = session, proofs
            return changed

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(self.path, timeout=15)
        proofs = self._ready_proofs
        connection.create_function('ready_review', 6, lambda *args: _ready_order(proofs, *args))
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys=ON")
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def counts(self) -> dict[str, int]:
        with self.connect() as connection:
            result = {
                table: connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                for table in ("projects", "batches", "zips")
            }
            result['projects'] = connection.execute('''SELECT COUNT(*) FROM projects p
                WHERE NOT EXISTS (SELECT 1 FROM project_deletions x WHERE x.project_id=p.id)
                AND NOT EXISTS (SELECT 1 FROM project_merges m WHERE m.source_id=p.id)''').fetchone()[0]
            return result

    def count_pending_projects(self) -> int:
        with self.connect() as connection:
            return connection.execute(f'''SELECT COUNT(*) FROM projects p
                LEFT JOIN project_details d ON d.project_id=p.id
                LEFT JOIN original_site_active_projects o ON o.active_project_id=p.id
                WHERE p.status!='已交付'
                AND d.archived_at IS NULL AND NOT {WEBSITE_COMPLETED_SQL}
                AND NOT EXISTS (SELECT 1 FROM project_deletions x WHERE x.project_id=p.id)
                AND NOT EXISTS (SELECT 1 FROM project_merges m WHERE m.source_id=p.id)''').fetchone()[0]

    @staticmethod
    def _canonical_project_id(connection, project_id):
        if type(project_id) is not int or project_id <= 0:
            raise ValueError('项目编号必须是正整数。')
        row = connection.execute('SELECT canonical_id FROM project_canonical WHERE project_id=?', (project_id,)).fetchone()
        if row is None:
            raise KeyError('项目不存在，请刷新列表。')
        return row['canonical_id']

    def canonical_project_id(self, project_id: int) -> int:
        with self.connect() as connection:
            return self._canonical_project_id(connection, project_id)

    def project_family_ids(self, project_id: int) -> list[int]:
        with self.connect() as connection:
            target = self._canonical_project_id(connection, project_id)
            return [row[0] for row in connection.execute(
                'SELECT project_id FROM project_canonical WHERE canonical_id=? ORDER BY project_id', (target,))]

    def list_project_aliases(self) -> list[dict]:
        with self.connect() as connection:
            return [dict(row) for row in connection.execute('''SELECT DISTINCT c.canonical_id AS project_id,a.name AS alias_name
                FROM project_name_aliases a JOIN project_canonical c ON c.project_id=a.project_id
                ORDER BY project_id,alias_name''')]

    @staticmethod
    def _assert_project_change_allowed(connection, *project_ids):
        """旧任务不能写入已合并项目或目录恢复尚未完成的项目。"""
        unique_ids = tuple(sorted(set(project_ids) - {None}))
        for start in range(0, len(unique_ids), 500):
            batch = unique_ids[start:start + 500]
            marks = ','.join('?' for _ in batch)
            row = connection.execute(f'''SELECT m.source_id, b.reason FROM projects p
                LEFT JOIN project_merges m ON m.source_id=p.id
                LEFT JOIN project_change_blocks b ON b.project_id=p.id
                WHERE p.id IN ({marks}) AND (m.source_id IS NOT NULL OR b.project_id IS NOT NULL)
                ORDER BY p.id LIMIT 1''', batch).fetchone()
            if row is None:
                continue
            if row['source_id'] is not None:
                raise ValueError('项目已合并，请刷新列表并重新选择目标项目。')
            raise ValueError('项目工作目录需要恢复，暂不能修改：' + row['reason'])

    def _assert_project_merge_ready(self, connection, source_id, target_id):
        """预览与事务提交共用只读检查，不迁移或修写未完成的归档操作。"""
        if (type(source_id) is not int or type(target_id) is not int or source_id <= 0
                or target_id <= 0 or source_id == target_id):
            raise ValueError('请选择两个不同的有效项目。')
        self._assert_projects_editable(connection, source_id, target_id)
        personal = connection.execute('''
            SELECT b.task_id FROM original_site_bindings b JOIN project_canonical c ON c.project_id=b.project_id
            WHERE c.canonical_id IN (?,?)
        ''', (source_id, target_id)).fetchall()
        if personal and (len(personal) > 1 or connection.execute('''
            SELECT 1 FROM site_task_project_links l JOIN project_canonical c ON c.project_id=l.project_id
            WHERE c.canonical_id IN (?,?) AND l.task_id!=? LIMIT 1
        ''', (source_id, target_id, personal[0]['task_id'])).fetchone()):
            raise ValueError('两个项目关联了不同的原站办理记录，请保持项目独立并核对原站编号和账号。')
        if connection.execute('''SELECT 1 FROM zip_project_links s JOIN zip_project_links t ON t.zip_id=s.zip_id
                WHERE s.project_id=? AND t.project_id=? LIMIT 1''', (source_id, target_id)).fetchone():
            raise ValueError('两个项目共同关联同一 ZIP，请先核对组合包归属，不能直接合并。')
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for table, terminal in (('zip_snapshot_attempts', 'registered'), ('managed_transfers', 'complete'),
                                ('project_delivery_archive_attempts', 'registered')):
            if table not in tables:
                continue
            conditions = ['a.project_id IN (?,?)']
            parameters = [terminal, source_id, target_id]
            if table == 'zip_snapshot_attempts' and 'zip_sources' in tables:
                conditions.append('EXISTS (SELECT 1 FROM zip_sources s WHERE s.id=a.source_id AND s.project_id IN (?,?))')
                parameters.extend((source_id, target_id))
            if table in ('zip_snapshot_attempts', 'managed_transfers'):
                conditions.append('EXISTS (SELECT 1 FROM zip_project_links l WHERE l.zip_id=a.zip_id AND l.project_id IN (?,?))')
                parameters.extend((source_id, target_id))
            if connection.execute(f'SELECT 1 FROM {table} a WHERE a.state!=? AND ('
                    + ' OR '.join(conditions) + ') LIMIT 1', parameters).fetchone():
                raise ValueError('项目存在未完成的归档操作，请先完成恢复或核对，再合并项目。')
            if table == 'zip_snapshot_attempts':
                # 合包尚未登记 ZIP links 时，次成员的归属仅保存在复制计划中。
                for attempt in connection.execute('SELECT metadata FROM zip_snapshot_attempts WHERE state!=?', (terminal,)):
                    try:
                        metadata = json.loads(attempt['metadata'])
                    except (TypeError, ValueError):
                        continue
                    bundle = metadata.get('bundle', {}) if isinstance(metadata, dict) else {}
                    members = bundle.get('project_ids', []) if isinstance(bundle, dict) else []
                    if isinstance(members, list) and any(pid in (source_id, target_id) for pid in members):
                        raise ValueError('项目参与的组合包存在未完成的归档操作，请先完成恢复或核对，再合并项目。')
        batches = {row['id']: row['batch_id'] for row in connection.execute(
            'SELECT id,batch_id FROM projects WHERE id IN (?,?)', (source_id, target_id))}
        if batches[source_id] != batches[target_id] and connection.execute('''
            SELECT 1 FROM zip_project_links l JOIN zip_bundles b ON b.zip_id=l.zip_id
            WHERE l.project_id=? AND (b.declared_count>1 OR
                (SELECT COUNT(*) FROM zip_project_links p WHERE p.zip_id=l.zip_id)>1) LIMIT 1''', (source_id,)).fetchone():
            raise ValueError('跨批次多项目合包暂不能直接合并，请先核对归属。')

    def _merge_project_records(self, connection, source_id, target_id, *, operation_id, result_status, snapshot):
        """仅加入调用方事务；文件复制、路径更新及提交标记由调用方协调。"""
        if not connection.in_transaction:
            raise ValueError('项目合并必须在调用方事务中执行。')
        if (type(source_id) is not int or type(target_id) is not int or source_id <= 0
                or target_id <= 0 or source_id == target_id):
            raise ValueError('请选择两个不同的有效项目。')
        if (not isinstance(operation_id, str) or not operation_id.strip()
                or result_status not in STATUSES or not isinstance(snapshot, dict)):
            raise ValueError('项目合并计划无效。')
        self._assert_project_merge_ready(connection, source_id, target_id)
        if connection.execute('SELECT 1 FROM project_merges WHERE operation_id=?', (operation_id,)).fetchone():
            raise ValueError('项目合并操作已提交，请刷新列表。')
        rows = {row['id']: row for row in connection.execute('''SELECT p.*,COALESCE(d.notes,'') AS notes,d.due_date
            FROM projects p LEFT JOIN project_details d ON d.project_id=p.id WHERE p.id IN (?,?)''', (source_id, target_id))}
        source, target = rows[source_id], rows[target_id]
        notes = target['notes']
        if source['notes']:
            notes += ('\n\n' if notes else '') + f'【合并自 {source["name"]}（项目 #{source_id}）】\n' + source['notes']
        if len(notes) > 10000:
            raise ValueError('合并后备注超过 10000 个字符，请先整理备注。')
        due = min((value for value in (source['due_date'], target['due_date']) if value), default=None)
        # 所有可能拒绝的语义检查先完成，再转移可变归属。源目录登记作为恢复边界保留。
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for table in ('work_files', 'zips', 'zip_bundle_members', 'zip_project_file_counts',
                      'zip_file_count_policies', 'zip_sources', 'project_delivery_archives'):
            if table in tables:
                connection.execute(f'UPDATE {table} SET project_id=? WHERE project_id=?', (target_id, source_id))
        connection.execute('''INSERT OR IGNORE INTO zip_project_approvals(project_id,zip_id)
            SELECT ?,zip_id FROM zip_project_approvals WHERE project_id=?''', (target_id, source_id))
        connection.execute('''INSERT INTO project_details(project_id,notes,due_date) VALUES (?,?,?)
            ON CONFLICT(project_id) DO UPDATE SET notes=excluded.notes,due_date=excluded.due_date''', (target_id, notes, due))
        delivered_at, delivered_zip_id = target['delivered_at'], target['delivered_zip_id']
        if result_status != '已交付':
            delivered_at = delivered_zip_id = None
        elif not delivered_at and source['status'] == '已交付':
            delivered_at, delivered_zip_id = source['delivered_at'], source['delivered_zip_id']
        connection.execute('''UPDATE projects SET status=?,urgent=?,delivered_at=?,delivered_zip_id=?,
            updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id=?''',
            (result_status, int(bool(source['urgent'] or target['urgent'])), delivered_at, delivered_zip_id, target_id))
        qualifications = {row['project_id']: bool(row['included']) for row in connection.execute('''
            SELECT a.project_id,a.included FROM project_delivery_count_actions a
            WHERE a.project_id IN (?,?) AND a.id=(SELECT MAX(id) FROM project_delivery_count_actions WHERE project_id=a.project_id)''',
            (source_id, target_id))}
        if not qualifications.get(source_id, True) and qualifications.get(target_id, True):
            connection.execute('''INSERT INTO project_delivery_count_actions(project_id,included,reason)
                VALUES (?,0,?)''', (target_id, f'合并继承：原项目 #{source_id} 不计入个人任务量。'))
        markers = [dict(row) for row in connection.execute('''SELECT m.* FROM project_delivery_history_markers m
            WHERE m.project_id IN (?,?) AND m.id=(SELECT MAX(id) FROM project_delivery_history_markers WHERE project_id=m.project_id)''',
            (source_id, target_id))]
        active_markers = [row for row in markers if row['active']]
        if active_markers:
            earliest = min(row['effective_day'] for row in active_markers)
            current = next((row for row in markers if row['project_id'] == target_id), None)
            if not current or not current['active'] or current['effective_day'] != earliest:
                connection.execute('''INSERT INTO project_delivery_history_markers(project_id,effective_day,active,reason)
                    VALUES (?,?,1,?)''', (target_id, earliest, f'合并继承原有历史交付规则（项目 #{source_id}、#{target_id}）。'))
        connection.execute('''INSERT INTO project_merges(source_id,target_id,operation_id,snapshot_json)
            VALUES (?,?,?,?)''', (source_id, target_id, operation_id, json.dumps(snapshot, ensure_ascii=False)))
        connection.execute('''
            UPDATE original_site_deliveries SET status='superseded',reason='项目已合并，请确认合并后的新交付。'
            WHERE status='pending' AND event_id IN (SELECT id FROM delivery_events WHERE project_id IN (?,?))
        ''', (source_id, target_id))
        normalized = project_name_key(source['name'])
        connection.execute('''INSERT INTO project_name_aliases(project_id,name,normalized_name,operation_id)
            VALUES (?,?,?,?)''', (source_id, source['name'], normalized, operation_id))
        return dict(source_id=source_id, target_id=target_id, operation_id=operation_id, status=result_status)

    @staticmethod
    def _migrate_project_type_presets(connection: sqlite3.Connection) -> None:
        """只补一次普通预设类型；不覆盖已有字典，也不推断历史项目分类。"""
        marker = 'editable-project-type-presets-v1'
        if connection.execute('SELECT 1 FROM project_type_migrations WHERE name=?', (marker,)).fetchone():
            return
        seeded_types = {}
        for name in ('生成材料', '可运行'):
            if not connection.execute('SELECT 1 FROM project_types WHERE normalized_name=?',
                                      (name.casefold(),)).fetchone():
                type_id = connection.execute('INSERT INTO project_types(name,normalized_name) VALUES (?,?)',
                                             (name, name.casefold())).lastrowid
                seeded_types[str(type_id)] = name
        connection.execute('INSERT INTO project_type_migrations(name,seeded_types) VALUES (?,?)',
                           (marker, json.dumps(seeded_types, ensure_ascii=False, sort_keys=True)))

    @staticmethod
    def _migrate_default_project_type(connection: sqlite3.Connection) -> None:
        """只初始化一次新建项目偏好，保留旧类型及全部既有项目关系。"""
        marker = 'default-generated-project-type-v1'
        if connection.execute('SELECT 1 FROM project_type_migrations WHERE name=?', (marker,)).fetchone():
            return
        row = connection.execute('SELECT id,active FROM project_types WHERE normalized_name=?',
                                 ('生成材料',)).fetchone()
        seeded_types = {}
        if row is None:
            type_id = connection.execute('INSERT INTO project_types(name,normalized_name) VALUES (?,?)',
                                         ('生成材料', '生成材料')).lastrowid
            seeded_types[str(type_id)] = '生成材料'
        else:
            # 同名停用记录是用户选择，不能偷偷启用或借用另一个类型。
            type_id = row['id'] if row['active'] else None
        connection.execute('INSERT OR IGNORE INTO project_type_defaults(id,type_id,is_factory) VALUES (1,?,1)',
                           (type_id,))
        connection.execute('INSERT INTO project_type_migrations(name,seeded_types) VALUES (?,?)',
                           (marker, json.dumps(seeded_types, ensure_ascii=False, sort_keys=True)))

    @staticmethod
    def _migrate_delivery_events(connection: sqlite3.Connection) -> None:
        """只迁移升级前仍保存着具体交付时间的当前事实，不推测已清除历史。"""
        marker = 'saved-current-deliveries-v1'
        if connection.execute('SELECT 1 FROM delivery_event_migrations WHERE name=?', (marker,)).fetchone():
            return
        rows = connection.execute('''SELECT p.id,p.name,b.name AS batch_name,p.delivered_at,
            p.delivered_zip_id,COALESCE(z.path,'') AS archive_path
            FROM projects p JOIN batches b ON b.id=p.batch_id
            LEFT JOIN zips z ON z.id=p.delivered_zip_id
            WHERE p.status='已交付' AND p.delivered_at IS NOT NULL''').fetchall()
        for row in rows:
            try:
                saved = datetime.fromisoformat(row['delivered_at'].replace('Z', '+00:00'))
            except (ValueError, TypeError):
                continue
            if saved.tzinfo is None or saved.utcoffset() != timedelta(0):
                continue
            occurred_at = saved.astimezone(timezone.utc).isoformat(timespec='milliseconds').replace('+00:00', 'Z')
            if connection.execute('SELECT 1 FROM delivery_events WHERE project_id=? AND occurred_at=?',
                                  (row['id'], occurred_at)).fetchone():
                continue
            connection.execute('''INSERT OR IGNORE INTO delivery_events(
                project_id,project_name,batch_name,kind,zip_id,archive_path,occurred_at,legacy_source_key)
                VALUES (?,?,?,'legacy',?,?,?,?)''',
                (row['id'], row['name'], row['batch_name'], row['delivered_zip_id'], row['archive_path'],
                 occurred_at, 'saved-current-project:' + str(row['id'])))
        connection.execute('INSERT INTO delivery_event_migrations(name) VALUES (?)', (marker,))

    @staticmethod
    def _delivery_day_bounds(day: date | None):
        current = datetime.now(DELIVERY_TIMEZONE).date() if day is None else day
        if type(current) is not date:
            raise ValueError('交付统计日期必须是日期。')
        start = datetime.combine(current, time.min, tzinfo=DELIVERY_TIMEZONE).astimezone(timezone.utc)
        finish = start + timedelta(days=1)
        return (current.isoformat(), start.isoformat(timespec='milliseconds').replace('+00:00', 'Z'),
                finish.isoformat(timespec='milliseconds').replace('+00:00', 'Z'))

    def today_delivery_summary(self, day: date | None = None) -> dict:
        """项目只在全历史首次有效交付的北京日期计数；补交和撤销仍保留。"""
        current, _, _ = self._delivery_day_bounds(day)
        result = self.delivery_history(date.fromisoformat(current))
        projects = {}
        for event in result['events']:
            pid = event['project_id']
            if pid not in projects:
                projects[pid] = dict(project_id=pid, project_name=event['project_name'],
                    batch_name=event['batch_name'], delivery_count=0, latest_at=event['occurred_at'],
                    archive_path=event['archive_path'], kind=event['kind'], counted=False,
                    first_at=event['first_at'], repeat_count=0, voided_count=0,
                    last_action_id=event['last_action_id'], last_action=event['last_action'],
                    management_reason=event['management_reason'], managed_at=event['managed_at'],
                    prior_delivery=event['prior_delivery'], prior_delivery_reason=event['prior_delivery_reason'],
                    included_in_workload=event['included_in_workload'],
                    count_exclusion_reason=event['count_exclusion_reason'],
                    count_action_id=event['count_action_id'], count_managed_at=event['count_managed_at'],
                    project_type_id=event['project_type_id'], project_type_name=event['project_type_name'],
                    project_type_active=event['project_type_active'],
                    project_archived=event['project_archived'], project_deleted=event['project_deleted'])
            projects[pid]['delivery_count'] += 1
            projects[pid]['counted'] |= event['counted']
            projects[pid]['repeat_count'] += event['counting_role'] == 'repeat'
            projects[pid]['voided_count'] += event['voided']
        return {key: value for key, value in result.items() if key != 'events'} | dict(projects=list(projects.values()))

    def delivery_events_for_project(self, project_id: int, day: date | None = None) -> list[dict]:
        if type(project_id) is not int or project_id <= 0:
            raise ValueError('项目编号无效。')
        current, _, _ = self._delivery_day_bounds(day)
        return self.delivery_history(date.fromisoformat(current), project_id=project_id)['events']

    def delivery_history(self, day: date | None = None, keyword: str = '', project_id: int | None = None,
                         *, connection: sqlite3.Connection | None = None) -> dict:
        """day=None 查询全部历史。排序和首次认定始终在筛选之前按真实时间及 ID 计算。"""
        if not isinstance(keyword, str) or len(keyword) > 200:
            raise ValueError('交付历史关键词不能超过 200 个字符。')
        if project_id is not None and (type(project_id) is not int or project_id <= 0):
            raise ValueError('项目编号无效。')
        current, conditions, parameters = None, [], []
        if day is not None:
            current, start, finish = self._delivery_day_bounds(day)
            conditions.append('julianday(e.occurred_at)>=julianday(?) AND julianday(e.occurred_at)<julianday(?)')
            parameters.extend((start, finish))
        if project_id is not None:
            conditions.append('e.project_id=?')
            parameters.append(project_id)
        keyword = keyword.strip()
        if keyword:
            conditions.append('(instr(lower(e.project_name),lower(?))>0 OR instr(lower(e.batch_name),lower(?))>0)')
            parameters.extend((keyword, keyword))
        where = ' WHERE ' + ' AND '.join(conditions) if conditions else ''
        supplied_connection = connection is not None
        if supplied_connection:
            if not isinstance(connection, sqlite3.Connection) or not connection.in_transaction:
                raise ValueError('交付历史共用连接需要已开始的读取事务。')
            main_path = next((row[2] for row in connection.execute('PRAGMA database_list')
                              if row[1] == 'main'), '')
            if not main_path or Path(main_path).resolve() != self.path:
                raise ValueError('交付历史连接不是当前工作箱数据库。')
        with (nullcontext(connection) if supplied_connection else self.connect()) as connection:
            # 导出可共用调用方快照读取归档事实；不提交、回滚或关闭调用方的事务。
            if not supplied_connection:
                connection.execute('BEGIN')
            if project_id is not None:
                # 旧交付入口仍可查看合并后的完整历史；只读归一不授权旧 ID 写入。
                canonical = self._canonical_project_id(connection, project_id)
                parameters[2 if day is not None else 0] = canonical
            # 撤销状态来自独立追加日志，不改写真实交付事件或文件关联。
            rows = connection.execute('''WITH legacy_site_links AS (
                SELECT root.canonical_id,MIN(l.task_id) AS task_id
                FROM (SELECT task_id,project_id FROM site_task_project_links
                      UNION SELECT task_id,old_id FROM original_site_reworks) l
                JOIN project_canonical root ON root.project_id=l.project_id
                GROUP BY root.canonical_id HAVING COUNT(*)=1
            ), effective AS (
                SELECT d.id,c.canonical_id AS project_id,d.project_id AS original_project_id,
                    CASE WHEN c.canonical_id=d.project_id AND NOT EXISTS (
                        SELECT 1 FROM project_merges pm WHERE pm.target_id=c.canonical_id)
                        THEN d.project_name ELSE cp.name END AS project_name,
                    d.project_name AS original_project_name,d.batch_name,d.batch_name AS original_batch_name,
                    d.kind,d.zip_id,d.archive_path,d.archive_signature,d.occurred_at,d.legacy_source_key,
                    COALESCE(ob.task_id,sl.task_id) AS site_task_id,
                    COALESCE(a.voided,0) AS voided,a.id AS last_action_id,
                    CASE WHEN a.id IS NULL THEN NULL WHEN a.voided=1 THEN 'void' ELSE 'restore' END AS last_action,
                    COALESCE(a.reason,'') AS management_reason,a.created_at AS managed_at
                FROM delivery_events d JOIN project_canonical c ON c.project_id=d.project_id
                JOIN projects cp ON cp.id=c.canonical_id LEFT JOIN delivery_event_actions a ON a.id=(
                    SELECT MAX(id) FROM delivery_event_actions WHERE event_id=d.id)
                LEFT JOIN original_site_deliveries od ON od.event_id=d.id
                LEFT JOIN original_site_bindings ob ON ob.project_id=od.project_id
                LEFT JOIN legacy_site_links sl ON sl.canonical_id=c.canonical_id
            ), ranked AS (
                SELECT id,project_id,occurred_at,
                    ROW_NUMBER() OVER (PARTITION BY project_id ORDER BY julianday(occurred_at),id) AS position
                FROM effective WHERE voided=0
            ), site_ranked AS (
                SELECT id,site_task_id,occurred_at,
                    ROW_NUMBER() OVER (PARTITION BY site_task_id ORDER BY julianday(occurred_at),id) AS position
                FROM effective WHERE site_task_id IS NOT NULL AND voided=0
            ), firsts AS (SELECT id,project_id,occurred_at FROM ranked WHERE position=1), prior_rules AS (
                SELECT m.project_id,m.reason FROM project_delivery_history_markers m
                LEFT JOIN firsts f ON f.project_id=m.project_id
                WHERE m.id=(SELECT MAX(id) FROM project_delivery_history_markers WHERE project_id=m.project_id)
                    AND m.active=1 AND (f.id IS NULL OR date(f.occurred_at,'+8 hours')>=m.effective_day)
            )
            SELECT e.*,CASE WHEN p.project_id IS NOT NULL THEN NULL
                WHEN julianday(sf.occurred_at)<julianday(f.occurred_at) THEN sf.occurred_at
                ELSE f.occurred_at END AS first_at,
                CASE WHEN e.voided=1 THEN 'voided' WHEN p.project_id IS NOT NULL THEN 'repeat'
                    WHEN e.id=f.id AND COALESCE(sf.id,e.id)=e.id THEN 'first' ELSE 'repeat' END AS counting_role,
                p.project_id IS NOT NULL AS prior_delivery,COALESCE(p.reason,'') AS prior_delivery_reason,
                COALESCE(c.included,1) AS included_in_workload,
                CASE WHEN c.included=0 THEN c.reason ELSE '' END AS count_exclusion_reason,
                c.id AS count_action_id,c.created_at AS count_managed_at,
                tl.type_id AS project_type_id,COALESCE(pt.name,'') AS project_type_name,
                pt.active AS project_type_active,
                pd.archived_at IS NOT NULL AS project_archived,
                px.project_id IS NOT NULL AS project_deleted
            FROM effective e LEFT JOIN firsts f ON f.project_id=e.project_id
                LEFT JOIN site_ranked sf ON sf.site_task_id=e.site_task_id AND sf.position=1
                LEFT JOIN prior_rules p ON p.project_id=e.project_id
                LEFT JOIN project_type_links tl ON tl.project_id=e.project_id
                LEFT JOIN project_types pt ON pt.id=tl.type_id
                LEFT JOIN project_details pd ON pd.project_id=e.project_id
                LEFT JOIN project_deletions px ON px.project_id=e.project_id
                LEFT JOIN project_delivery_count_actions c ON c.id=(
                    SELECT MAX(id) FROM project_delivery_count_actions WHERE project_id=e.project_id)''' + where +
                ' ORDER BY julianday(e.occurred_at) DESC,e.id DESC', parameters).fetchall()
            active_types = connection.execute('SELECT id,name FROM project_types WHERE active=1 ORDER BY id').fetchall()
        type_counts = {row['id']: dict(type_id=row['id'], type_name=row['name'], active=True, project_count=0)
                       for row in active_types}
        type_counts[None] = dict(type_id=None, type_name='未分类', active=None, project_count=0)
        counted_projects = set()
        events = []
        for row in rows:
            event = dict(row)
            event.pop('site_task_id')
            event['voided'] = bool(event['voided'])
            event['prior_delivery'] = bool(event['prior_delivery'])
            event['included_in_workload'] = bool(event['included_in_workload'])
            event['project_type_active'] = (None if event['project_type_active'] is None
                                            else bool(event['project_type_active']))
            event['project_archived'] = bool(event['project_archived'])
            event['project_deleted'] = bool(event['project_deleted'])
            event['counted'] = event['counting_role'] == 'first' and event['included_in_workload']
            if event['counted'] and event['project_id'] not in counted_projects:
                counted_projects.add(event['project_id'])
                type_id = event['project_type_id']
                if type_id not in type_counts:
                    type_counts[type_id] = dict(type_id=type_id, type_name=event['project_type_name'],
                                                active=event['project_type_active'], project_count=0)
                type_counts[type_id]['project_count'] += 1
            events.append(event)
        return dict(day=current, project_count=len(counted_projects), type_counts=list(type_counts.values()),
            event_count=len(events), repeat_count=sum(event['counting_role'] == 'repeat' for event in events),
            voided_count=sum(event['voided'] for event in events),
            valid_event_count=sum(not event['voided'] for event in events), events=events)

    @staticmethod
    def _validated_project_ids(project_ids):
        if (not isinstance(project_ids, (list, tuple, set)) or not 1 <= len(project_ids) <= 500
                or any(type(pid) is not int or pid <= 0 for pid in project_ids)
                or len(set(project_ids)) != len(project_ids)):
            raise ValueError('请选择 1 至 500 个不同的有效项目。')
        return sorted(project_ids)

    def set_project_delivery_counting(self, project_ids, included: bool, *, confirmed: bool = False,
                                      reason: str = '') -> dict:
        """只追加项目的个人任务量资格；交付事实、项目状态与文件保持不变。"""
        selected = self._validated_project_ids(project_ids)
        if type(included) is not bool or type(confirmed) is not bool:
            raise ValueError('任务量资格和确认标记必须是是/否。')
        if not isinstance(reason, str) or len(reason) > 1000:
            raise ValueError('任务量调整说明不能超过 1000 个字符。')
        result = dict(changed_count=0, project_ids=selected, changed_project_ids=[],
                      included=included, confirmed=confirmed)
        if not confirmed:
            return result
        with self.connect() as connection:
            connection.execute('BEGIN IMMEDIATE')
            marks = ','.join('?' for _ in selected)
            existing = connection.execute(f'SELECT id FROM projects WHERE id IN ({marks})', selected).fetchall()
            if len(existing) != len(selected):
                raise ValueError('所选项目不存在，未修改任何任务量资格。')
            self._assert_project_change_allowed(connection, *selected)
            current = {row['project_id']: bool(row['included']) for row in connection.execute(f'''
                SELECT c.project_id,c.included FROM project_delivery_count_actions c
                WHERE c.project_id IN ({marks}) AND c.id=(
                    SELECT MAX(id) FROM project_delivery_count_actions WHERE project_id=c.project_id)
                ''', selected)}
            for pid in selected:
                if current.get(pid, True) == included:
                    continue
                connection.execute('INSERT INTO project_delivery_count_actions(project_id,included,reason) VALUES (?,?,?)',
                                   (pid, int(included), reason.strip()))
                result['changed_project_ids'].append(pid)
        result['changed_count'] = len(result['changed_project_ids'])
        return result

    def set_prior_delivery_projects(self, project_ids, *, effective_day: date, active: bool = True,
                                    confirmed: bool = False, reason: str = '') -> dict:
        """追加首次交付日期未知的统计规则；生效日不是交付日期，不改项目与交付事实。"""
        if (not isinstance(project_ids, (list, tuple, set)) or not 1 <= len(project_ids) <= 500
                or any(type(pid) is not int or pid <= 0 for pid in project_ids)
                or len(set(project_ids)) != len(project_ids)):
            raise ValueError('请选择 1 至 500 个不同的有效项目。')
        if type(effective_day) is not date:
            raise ValueError('统计规则生效日必须是日期。')
        if type(active) is not bool or type(confirmed) is not bool:
            raise ValueError('启用和确认标记必须是是/否。')
        if not isinstance(reason, str) or len(reason) > 1000:
            raise ValueError('历史交付统计原因不能超过 1000 个字符。')
        selected, day = sorted(project_ids), effective_day.isoformat()
        result = dict(changed_count=0, project_ids=selected, changed_project_ids=[], active=active,
                      confirmed=confirmed, effective_day=day)
        if not confirmed:
            return result
        with self.connect() as connection:
            # 写锁内校验整批存在性与当前规则，避免并发重复追加或部分保存。
            connection.execute('BEGIN IMMEDIATE')
            placeholders = ','.join('?' for _ in selected)
            existing = connection.execute(f'SELECT id FROM projects WHERE id IN ({placeholders})', selected).fetchall()
            if len(existing) != len(selected):
                raise ValueError('所选项目不存在，未修改任何统计规则。')
            self._assert_project_change_allowed(connection, *selected)
            markers = {row['project_id']: row for row in connection.execute(f'''
                SELECT m.* FROM project_delivery_history_markers m
                WHERE m.project_id IN ({placeholders}) AND m.id=(
                    SELECT MAX(id) FROM project_delivery_history_markers WHERE project_id=m.project_id)
                ''', selected)}
            for pid in selected:
                previous = markers.get(pid)
                if not active and (previous is None or not previous['active']):
                    continue
                if active and previous is not None and previous['active'] and previous['effective_day'] == day:
                    continue
                connection.execute('''INSERT INTO project_delivery_history_markers(
                    project_id,effective_day,active,reason) VALUES (?,?,?,?)''', (pid, day, int(active), reason.strip()))
                result['changed_project_ids'].append(pid)
        result['changed_count'] = len(result['changed_project_ids'])
        return result

    def set_delivery_events_voided(self, event_ids, *, voided: bool, confirmed: bool = False, reason: str = '') -> dict:
        """撤销统计与退回待交付同事务提交；恢复只恢复统计，保留原事件和归档。"""
        if not isinstance(event_ids, (list, tuple, set)) or not 1 <= len(event_ids) <= 500:
            raise ValueError('请选择 1 至 500 条交付记录。')
        if any(type(value) is not int or value <= 0 for value in event_ids):
            raise ValueError('交付记录编号无效。')
        if type(voided) is not bool or type(confirmed) is not bool:
            raise ValueError('撤销和确认标记必须是是/否。')
        if not isinstance(reason, str) or len(reason) > 1000:
            raise ValueError('交付管理原因不能超过 1000 个字符。')
        selected = sorted(set(event_ids))
        result = dict(changed_count=0, event_ids=selected, changed_event_ids=[], reset_project_ids=[],
                      voided=voided, confirmed=confirmed)
        if not confirmed:
            return result
        with self.connect() as connection:
            # 获取写锁后读取当前状态，使并发重复操作也只追加一次。
            connection.execute('BEGIN IMMEDIATE')
            placeholders = ','.join('?' for _ in selected)
            existing = {row['id']: row for row in connection.execute(f'''
                SELECT e.id,e.project_id,COALESCE((SELECT a.voided FROM delivery_event_actions a
                    WHERE a.event_id=e.id ORDER BY a.id DESC LIMIT 1),0) AS voided
                FROM delivery_events e WHERE e.id IN ({placeholders})''', selected)}
            if len(existing) != len(selected):
                raise ValueError('所选交付记录不存在，未修改任何记录。')
            affected_projects = {self._canonical_project_id(connection, row['project_id']) for row in existing.values()}
            self._assert_project_change_allowed(connection, *affected_projects)
            for event_id in selected:
                if bool(existing[event_id]['voided']) == voided:
                    continue
                connection.execute('INSERT INTO delivery_event_actions(event_id,voided,reason) VALUES (?,?,?)',
                    (event_id, int(voided), reason.strip()))
                result['changed_event_ids'].append(event_id)
            if voided:
                # 只处理本次真正撤销的事件，重复撤销不能覆盖其后发生的新交付。
                project_ids = sorted({self._canonical_project_id(connection, existing[eid]['project_id'])
                                      for eid in result['changed_event_ids']})
                for project_id in project_ids:
                    changed = connection.execute('''
                        UPDATE projects SET status='待交付',delivered_at=NULL,delivered_zip_id=NULL,
                            updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now')
                        WHERE id=? AND (status!='待交付' OR delivered_at IS NOT NULL OR delivered_zip_id IS NOT NULL)
                    ''', (project_id,)).rowcount
                    if changed:
                        result['reset_project_ids'].append(project_id)
        result['changed_count'] = len(result['changed_event_ids'])
        return result

    def void_delivery_events(self, event_ids, *, confirmed: bool = False, reason: str = '') -> dict:
        return self.set_delivery_events_voided(event_ids, voided=True, confirmed=confirmed, reason=reason)

    def restore_delivery_events(self, event_ids, *, confirmed: bool = False, reason: str = '') -> dict:
        return self.set_delivery_events_voided(event_ids, voided=False, confirmed=confirmed, reason=reason)

    @staticmethod
    def _append_delivery_event(connection, project_id, kind, archive_path, *, zip_id=None, archive_signature=None):
        project = connection.execute('''SELECT p.name,b.name AS batch_name,p.delivered_at
            FROM projects p JOIN batches b ON b.id=p.batch_id WHERE p.id=?''', (project_id,)).fetchone()
        if project is None or project['delivered_at'] is None:
            raise ValueError('交付时间尚未保存，不能记录交付事实。')
        event_id = connection.execute('''INSERT INTO delivery_events(
            project_id,project_name,batch_name,kind,zip_id,archive_path,archive_signature,occurred_at)
            VALUES (?,?,?,?,?,?,?,?)''', (project_id, project['name'], project['batch_name'], kind,
            zip_id, str(archive_path), archive_signature, project['delivered_at'])).lastrowid
        # 新交付的派生类型与任务就绪关联共用原事务；不改旧交付事实。
        from workbox.projects.archive_classification import classify_new_delivery
        from workbox.projects.task_groups import observe_delivery_event
        classify_new_delivery(connection, event_id)
        observe_delivery_event(connection, event_id)
        if kind in ('manual-files', 'manual-zip'):
            from workbox.projects.original_site import enqueue_delivery
            enqueue_delivery(connection, project_id, event_id)
        return event_id

    def _complete_file_delivery(self, connection, project_id: int, verified_archive: dict) -> int:
        """调用方复制归档后，复核清单及副本，再共用其事务保存人工交付事实。"""
        from workbox.projects.archive_facts import material_archive_signature, valid_material_streams
        from workbox.storage.native_files import ZipLease, identity, plain_path
        from workbox.storage.workspace_manager import _hash_named_streams

        if type(project_id) is not int or project_id <= 0 or not isinstance(verified_archive, dict):
            raise ValueError('请提供项目及已经验证的文件归档清单。')
        self._assert_projects_editable(connection, project_id)
        root_value, signature = verified_archive.get('path'), verified_archive.get('signature')
        manifest, file_count = verified_archive.get('manifest'), verified_archive.get('file_count')
        if (not isinstance(root_value, (str, Path)) or not Path(root_value).is_absolute()
                or not isinstance(signature, str) or not re.fullmatch('[0-9a-fA-F]{64}', signature)
                or not isinstance(manifest, list) or not manifest
                or type(file_count) is not int or file_count != len(manifest)):
            raise ValueError('文件归档路径、签名或清单不完整。')
        root = plain_path(root_value)
        if not root.is_dir():
            raise ValueError('文件归档目录不存在。')
        checked, keys = [], set()
        for item in manifest:
            if not isinstance(item, dict):
                raise ValueError('归档文件清单无效。')
            relative, size, digest = item.get('path'), item.get('size'), item.get('sha256')
            if (not isinstance(relative, str) or not relative or '\\' in relative
                    or PurePosixPath(relative).is_absolute() or any(part in ('', '.', '..') for part in relative.split('/'))
                    or type(size) is not int or size < 0
                    or not isinstance(digest, str) or not re.fullmatch('[0-9a-fA-F]{64}', digest)):
                raise ValueError('归档文件路径、大小或散列无效。')
            if 'streams' in item and not valid_material_streams(item['streams']):
                raise ValueError('归档文件的命名数据流清单无效。')
            target = plain_path(root.joinpath(*PurePosixPath(relative).parts))
            key = relative.casefold()
            if not target.is_relative_to(root) or key in keys:
                raise ValueError('归档文件超出目录或清单包含重复路径。')
            keys.add(key)
            checked.append((target, size, digest.casefold(), item.get('streams', {})))
        if any(streams for _, _, _, streams in checked):
            if material_archive_signature(manifest) != signature.casefold():
                raise ValueError('命名数据流清单与归档签名不一致。')
        actual = set()
        for path in root.rglob('*'):
            path = plain_path(path)
            if path.is_file():
                actual.add(path.relative_to(root).as_posix().casefold())
            elif not path.is_dir():
                raise ValueError('归档中存在未验证的特殊文件。')
        if actual != keys:
            raise ValueError('归档目录实际文件与已验证清单不一致。')
        with ExitStack() as leases:
            for path, size, digest, streams in checked:
                lease = leases.enter_context(ZipLease(path, movable=False))
                if lease.initial.st_size != size:
                    raise ValueError('归档文件大小已变化，未标记交付。')
                hasher = hashlib.sha256()
                for block in iter(lambda: lease.stream.read(1024 * 1024), b''):
                    hasher.update(block)
                if hasher.hexdigest() != digest or identity(os.fstat(lease.stream.fileno())) != identity(lease.initial):
                    raise ValueError('归档文件散列已变化，未标记交付。')
                if _hash_named_streams(lease, leases) != streams:
                    raise ValueError('归档文件的命名数据流已变化，未标记交付。')
            project = connection.execute('SELECT * FROM projects WHERE id=?', (project_id,)).fetchone()
            previous = connection.execute('SELECT * FROM delivery_events WHERE project_id=? ORDER BY id DESC LIMIT 1', (project_id,)).fetchone()
            signature = signature.casefold()
            if (project['status'] == '已交付' and project['delivered_zip_id'] is None and project['delivered_at']
                    and previous is not None and previous['kind'] == 'manual-files'
                    and previous['archive_path'] == str(root) and previous['archive_signature'] == signature):
                return previous['id']
            connection.execute('''UPDATE projects SET status='已交付',delivered_zip_id=NULL,
                delivered_at=strftime('%Y-%m-%dT%H:%M:%fZ','now'),
                updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id=?''', (project_id,))
            return self._append_delivery_event(connection, project_id, 'manual-files', root, archive_signature=signature)

    def create_capture(
        self, raw_text: str, batch_name: str, projects: list[tuple[str, bool]]
    ) -> dict:
        if not isinstance(raw_text, str) or not raw_text.strip() or len(raw_text) > 200_000:
            raise ValueError("请填写项目消息（最多 200,000 个字符）。")
        if not isinstance(batch_name, str) or not batch_name.strip() or len(batch_name.strip()) > 100:
            raise ValueError("请填写批次名称（最多 100 个字符）。")
        if not projects or len(projects) > 500:
            raise ValueError("请在预览中保留 1 至 500 个项目。")
        cleaned: dict[str, tuple[str, bool]] = {}
        for name, urgent in projects:
            if not isinstance(name, str) or not name.strip() or len(name.strip()) > 200:
                raise ValueError("项目名称不能为空，且不能超过 200 个字符。")
            if type(urgent) is not bool:
                raise ValueError("加急标记必须是是/否。")
            name = name.strip()
            key = name.casefold()
            cleaned[key] = (name, urgent or cleaned.get(key, (name, False))[1])
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute("INSERT OR IGNORE INTO batches(name) VALUES (?)", (batch_name.strip(),))
            batch_id = connection.execute("SELECT id FROM batches WHERE name=?", (batch_name.strip(),)).fetchone()[0]
            if connection.execute(
                "SELECT 1 FROM messages WHERE batch_id=? AND raw_text=?", (batch_id, raw_text)
            ).fetchone():
                raise ValueError("该消息在此批次中已收录，请勿重复提交。")
            message_id = connection.execute(
                "INSERT INTO messages(batch_id,raw_text) VALUES (?,?)", (batch_id, raw_text)
            ).lastrowid
            project_ids = []
            for name, urgent in cleaned.values():
                project_ids.append(connection.execute(
                    "INSERT INTO projects(message_id,batch_id,name,urgent) VALUES (?,?,?,?)",
                    (message_id, batch_id, name, int(urgent)),
                ).lastrowid)
            self._assign_default_project_type(connection, project_ids)
            return {"message_id": message_id, "batch_id": batch_id, "project_ids": project_ids}

    def register_zip(self, metadata: dict, project_id: int | None) -> tuple[dict, bool]:
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            self._assert_projects_editable(connection, project_id)
            existing = connection.execute(
                "SELECT * FROM zips WHERE path=? COLLATE NOCASE AND sha256=?",
                (metadata["path"], metadata["sha256"]),
            ).fetchone()
            if existing:
                return dict(existing), True
            if project_id is not None and not connection.execute(
                "SELECT 1 FROM projects WHERE id=?", (project_id,)
            ).fetchone():
                raise KeyError("待关联的项目不存在。")
            zip_id = connection.execute("""
                INSERT INTO zips(project_id,path,filename,size,sha256,mtime_ns)
                VALUES (?,?,?,?,?,?)
            """, (project_id, metadata["path"], metadata["filename"], metadata["size"],
                  metadata["sha256"], metadata["mtime_ns"])).lastrowid
            if project_id is not None:
                connection.execute("""
                    UPDATE projects SET status='待交付',
                        updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now')
                    WHERE id=? AND status!='已交付'
                """, (project_id,))
            return dict(connection.execute("SELECT * FROM zips WHERE id=?", (zip_id,)).fetchone()), False

    def list_zips(self, query: str = "", unmatched_only: bool = False) -> list[dict]:
        sql = """SELECT z.*,
            (SELECT group_concat(name,'、') FROM (SELECT p.name FROM projects p
                JOIN zip_project_links l ON l.project_id=p.id WHERE l.zip_id=z.id ORDER BY p.id)) AS project_name,
            (SELECT group_concat(name,'、') FROM (SELECT DISTINCT b.name FROM batches b
                JOIN projects p ON p.batch_id=b.id JOIN zip_project_links l ON l.project_id=p.id
                WHERE l.zip_id=z.id ORDER BY b.id)) AS batch_name
            FROM zips z WHERE 1=1"""
        parameters = []
        if query.strip():
            sql += """ AND (instr(lower(z.filename),lower(?))>0
                OR EXISTS (SELECT 1 FROM zip_project_links l JOIN projects p ON p.id=l.project_id
                    JOIN batches b ON b.id=p.batch_id WHERE l.zip_id=z.id
                    AND (instr(lower(p.name),lower(?))>0 OR instr(lower(b.name),lower(?))>0)))"""
            parameters.extend([query.strip()] * 3)
        if unmatched_only:
            sql += " AND NOT EXISTS (SELECT 1 FROM zip_project_links l WHERE l.zip_id=z.id)"
        with self.connect() as connection:
            return [dict(row) for row in connection.execute(sql + " ORDER BY z.id DESC", parameters)]

    def get_zip(self, zip_id: int) -> dict:
        with self.connect() as connection:
            row = connection.execute("SELECT * FROM zips WHERE id=?", (zip_id,)).fetchone()
            if row is None:
                raise KeyError("ZIP 记录不存在。")
            return dict(row)

    def zip_project_ids(self, zip_id: int) -> list[int]:
        with self.connect() as connection:
            return [row[0] for row in connection.execute(
                'SELECT project_id FROM zip_project_links WHERE zip_id=? ORDER BY project_id', (zip_id,))]

    def zip_belongs_to_project(self, zip_id: int, project_id: int) -> bool:
        with self.connect() as connection:
            return connection.execute('SELECT 1 FROM zip_project_links WHERE zip_id=? AND project_id=?',
                                      (zip_id, project_id)).fetchone() is not None

    def get_zip_file_counts(self, zip_id: int, *, include_unlinked=False) -> list[dict]:
        """返回实际收录时的自动判断事实；旧 ZIP 没有记录时返回空列表。"""
        with self.connect() as connection:
            rows = connection.execute('''
                SELECT f.*,p.name AS project_name,
                    COALESCE(policy.auto_deliver_zip,1) AS auto_deliver_zip,
                    COALESCE(policy.zip_delivery_min_files,4) AS zip_delivery_min_files
                FROM zip_project_file_counts f JOIN projects p ON p.id=f.project_id
                LEFT JOIN zip_file_count_policies policy ON policy.zip_id=f.zip_id AND policy.project_id=f.project_id
                WHERE f.zip_id=? AND (? OR EXISTS (
                    SELECT 1 FROM zip_project_links l WHERE l.zip_id=f.zip_id AND l.project_id=f.project_id))
                ORDER BY f.project_id
            ''', (zip_id, include_unlinked))
            return [dict(row, auto_deliver_zip=bool(row['auto_deliver_zip'])) for row in rows]

    def _zip_file_counts_many(self, connection, zip_ids):
        """在版本列表的同一读取快照内批读事实；缺失仍为空，不猜测零。"""
        if not isinstance(connection, sqlite3.Connection) or not connection.in_transaction:
            raise ValueError('版本文件计数需要已开始的读取事务。')
        result = {}
        ids = list(dict.fromkeys(zip_ids))
        # 兼容 SQLite 较低的变量上限，不为每个版本重新连接或查询。
        for offset in range(0, len(ids), 500):
            chunk = ids[offset:offset + 500]
            placeholders = ','.join('?' for _ in chunk)
            rows = connection.execute('''
                SELECT f.*,p.name AS project_name,
                    COALESCE(policy.auto_deliver_zip,1) AS auto_deliver_zip,
                    COALESCE(policy.zip_delivery_min_files,4) AS zip_delivery_min_files
                FROM zip_project_file_counts f JOIN projects p ON p.id=f.project_id
                LEFT JOIN zip_file_count_policies policy ON policy.zip_id=f.zip_id AND policy.project_id=f.project_id
                WHERE f.zip_id IN (''' + placeholders + ''') AND (
                    EXISTS (SELECT 1 FROM zips z WHERE z.id=f.zip_id AND z.project_id=f.project_id)
                    OR EXISTS (SELECT 1 FROM zip_bundle_members m
                        WHERE m.zip_id=f.zip_id AND m.project_id=f.project_id))
                ORDER BY f.zip_id,f.project_id
            ''', chunk)
            for row in rows:
                result.setdefault(row['zip_id'], []).append(
                    dict(row, auto_deliver_zip=bool(row['auto_deliver_zip'])))
        return result

    def _mark_work_file_pending(
        self, connection: sqlite3.Connection, project_id: int, work_file_id: int,
        duplicate: bool = False,
    ) -> None:
        """与工作文件及收录日志共用调用方事务。"""
        if type(project_id) is not int or project_id <= 0 or type(work_file_id) is not int or work_file_id <= 0:
            raise ValueError('工作文件及项目编号无效。')
        if type(duplicate) is not bool:
            raise ValueError('重复收录标记必须为是或否。')
        self._assert_projects_editable(connection, project_id)
        if not connection.execute('SELECT 1 FROM work_files WHERE id=? AND project_id=?',
                                  (work_file_id, project_id)).fetchone():
            raise ValueError('工作文件尚未收录到指定项目。')
        if duplicate:
            from workbox.projects.original_site import is_original_site_project
            if is_original_site_project(connection, project_id) and connection.execute(
                "SELECT 1 FROM projects WHERE id=? AND status='已交付'", (project_id,)
            ).fetchone():
                return
        connection.execute('''
            UPDATE projects SET status='待交付',delivered_at=NULL,delivered_zip_id=NULL,
                updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now')
            WHERE id=? AND (status!='待交付' OR delivered_at IS NOT NULL OR delivered_zip_id IS NOT NULL)
        ''', (project_id,))

    def _apply_zip_file_counts(
        self, connection: sqlite3.Connection, zip_id: int, counts: dict[int, int],
    ) -> None:
        """在收录事务中按每个项目实际文件数判断状态，不修改人工可用版。"""
        if type(zip_id) is not int or zip_id <= 0:
            raise ValueError('ZIP 编号无效。')
        if (not isinstance(counts, dict) or not counts
                or any(type(pid) is not int or pid <= 0 or type(count) is not int or count < 0
                       for pid, count in counts.items())):
            raise ValueError('项目文件数量必须是非负整数。')
        record = connection.execute('SELECT * FROM zips WHERE id=?', (zip_id,)).fetchone()
        if record is None:
            raise KeyError('ZIP 记录不存在。')
        if connection.execute("SELECT 1 FROM zip_bundles WHERE zip_id=? AND match_state='needs-review'", (zip_id,)).fetchone():
            raise ValueError('组合包尚待核对，不能自动判断交付状态。')
        linked = {row[0] for row in connection.execute(
            'SELECT project_id FROM zip_project_links WHERE zip_id=?', (zip_id,))}
        if set(counts) != linked:
            raise ValueError('文件数量必须覆盖 ZIP 的全部关联项目。')
        self._assert_projects_editable(connection, *linked)
        # 验证全部项目后再写入；判断事实与项目状态由调用方一次提交。
        from workbox.projects.original_site import is_original_site_project
        policy = read_policy(connection)
        for pid, count in sorted(counts.items()):
            site_bound = is_original_site_project(connection, pid)
            auto_deliver = policy['auto_deliver_zip'] and not site_bound
            # 判定事实不可改写；设置变化时，旧内容不能被当成使用新规则的新版本。
            previous = connection.execute('''SELECT f.decided_status,
                    COALESCE(p.auto_deliver_zip,1) AS auto_deliver_zip,
                    COALESCE(p.zip_delivery_min_files,4) AS zip_delivery_min_files
                FROM zip_project_file_counts f LEFT JOIN zip_file_count_policies p
                    ON p.zip_id=f.zip_id AND p.project_id=f.project_id
                WHERE f.zip_id=? AND f.project_id=?''', (zip_id, pid)).fetchone()
            if previous:
                if not site_bound and (bool(previous['auto_deliver_zip']) != auto_deliver
                                       or previous['zip_delivery_min_files'] != policy['zip_delivery_min_files']):
                    continue
                # 沿用明确重复收件的既有行为，但使用原判定而非重算历史事实。
                delivered = not site_bound and previous['decided_status'] == '已交付'
            else:
                delivered = auto_deliver and count >= policy['zip_delivery_min_files']
                status = '已交付' if delivered else '待交付'
                connection.execute('''
                    INSERT INTO zip_project_file_counts(zip_id,project_id,file_count,decided_status,rule)
                    VALUES (?,?,?,?,'zip-file-count-v1')
                ''', (zip_id, pid, count, status))
                connection.execute('''INSERT INTO zip_file_count_policies
                    (zip_id,project_id,auto_deliver_zip,zip_delivery_min_files) VALUES (?,?,?,?)''',
                    (zip_id, pid, int(auto_deliver), policy['zip_delivery_min_files']))
            if delivered:
                changed = connection.execute('''
                    UPDATE projects SET status='已交付',delivered_zip_id=?,
                        delivered_at=strftime('%Y-%m-%dT%H:%M:%fZ','now'),
                        updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now')
                    WHERE id=? AND (status!='已交付' OR delivered_zip_id IS NOT ? OR delivered_at IS NULL)
                ''', (zip_id, pid, zip_id)).rowcount
                if changed:
                    self._append_delivery_event(connection, pid, 'auto-zip', record['path'], zip_id=zip_id)
            else:
                connection.execute('''
                    UPDATE projects SET status='待交付',delivered_at=NULL,delivered_zip_id=NULL,
                        updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now')
                    WHERE id=? AND (status!='待交付' OR delivered_at IS NOT NULL OR delivered_zip_id IS NOT NULL)
                      AND (NOT ? OR status!='已交付')
                ''', (pid, site_bound and previous is not None))

    def get_zip_bundle(self, zip_id: int) -> dict | None:
        with self.connect() as connection:
            row = connection.execute('SELECT * FROM zip_bundles WHERE zip_id=?', (zip_id,)).fetchone()
            if row is None:
                return None
            result = dict(row)
            result.update(is_bundle=True, state=row['match_state'], member_names=json.loads(row['member_names']))
            result['project_ids'] = [item[0] for item in connection.execute(
                'SELECT project_id FROM zip_project_links WHERE zip_id=? ORDER BY project_id', (zip_id,))]
            return result

    def apply_zip_bundle(self, zip_id: int, plan: dict) -> dict:
        with getattr(self, '_operation_lock', nullcontext()), self.connect() as connection:
            connection.execute('BEGIN IMMEDIATE')
            return self._apply_zip_bundle(connection, zip_id, plan)

    def _apply_zip_bundle(self, connection: sqlite3.Connection, zip_id: int, plan: dict) -> dict:
        record = connection.execute('SELECT * FROM zips WHERE id=?', (zip_id,)).fetchone()
        if record is None:
            raise KeyError('ZIP 记录不存在。')
        if connection.execute('''SELECT 1 FROM zip_project_links l JOIN original_site_reworks r
                ON r.old_id=l.project_id WHERE l.zip_id=? LIMIT 1''', (zip_id,)).fetchone():
            raise ValueError('交付包已关联历史重做项目，保留原记录，不能重新关联。')
        state = plan.get('state')
        names, count = plan.get('member_names'), plan.get('declared_count')
        if plan.get('is_bundle') is not True or state not in ('matched', 'needs-review'):
            raise ValueError('无效的组合包识别结果。')
        if not isinstance(names, list) or any(not isinstance(name, str) or not name.strip() for name in names):
            raise ValueError('组合包项目名称无效。')
        if count is not None and (type(count) is not int or count <= 0):
            raise ValueError('组合包声明的项目数量无效。')
        if state == 'matched':
            project_ids, matches = plan.get('project_ids'), plan.get('matches')
            if (not isinstance(project_ids, list) or not project_ids
                    or any(type(pid) is not int or pid <= 0 for pid in project_ids)
                    or len(set(project_ids)) != len(project_ids)
                    or count != len(project_ids) or len(names) != count
                    or len(set(names)) != len(names)
                    or not isinstance(matches, list) or len(matches) != count):
                raise ValueError('组合包项目数量或关联结果不一致，请重新识别。')
            if (any(not isinstance(match, dict) for match in matches)
                    or sorted(match.get('project_id', -1) for match in matches) != sorted(project_ids)
                    or sorted(match.get('folder_name', '') for match in matches) != sorted(names)):
                raise ValueError('组合包名称与关联结果不一致，请重新识别。')
            self._assert_intake_targets(connection, *project_ids)
            batch_ids = set()
            for match in matches:
                project = connection.execute('SELECT name,batch_id FROM projects WHERE id=?', (match['project_id'],)).fetchone()
                if project['name'] != match.get('project_name') or project['batch_id'] != match.get('batch_id'):
                    raise ValueError('项目名称或批次已变化，请重新识别组合包。')
                batch_ids.add(project['batch_id'])
            if len(batch_ids) != 1:
                raise ValueError('组合包项目必须来自同一批次。')
            confirmed = {row[0] for row in connection.execute('SELECT id FROM projects WHERE delivered_zip_id=?', (zip_id,))}
            if not confirmed.issubset(project_ids):
                raise ValueError('组合包包含已确认交付的项目，不能移除其关联。')
            # 全部校验通过后再写入，调用者已有事务时也不会留下半组关联。
            connection.execute('DELETE FROM zip_bundle_members WHERE zip_id=?', (zip_id,))
            connection.executemany('INSERT INTO zip_bundle_members(zip_id,project_id) VALUES (?,?)',
                                   [(zip_id, pid) for pid in project_ids])
            primary = record['project_id'] if record['project_id'] in project_ids else project_ids[0]
            connection.execute('UPDATE zips SET project_id=? WHERE id=?', (primary, zip_id))
            marks = ','.join('?' for _ in project_ids)
            connection.execute(f"UPDATE projects SET status='待交付',updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id IN ({marks}) AND status!='已交付'", project_ids)
            connection.execute(f'DELETE FROM zip_project_approvals WHERE zip_id=? AND project_id NOT IN ({marks})', [zip_id, *project_ids])
        connection.execute('''INSERT INTO zip_bundles(zip_id,declared_count,member_names,match_state,reason)
            VALUES (?,?,?,?,?) ON CONFLICT(zip_id) DO UPDATE SET declared_count=excluded.declared_count,
            member_names=excluded.member_names,match_state=excluded.match_state,reason=excluded.reason''',
            (zip_id, count, json.dumps(names, ensure_ascii=False), state, str(plan.get('reason') or '')))
        return dict(connection.execute('SELECT * FROM zips WHERE id=?', (zip_id,)).fetchone())

    def migrate_zip_approvals(self, connection: sqlite3.Connection) -> None:
        if not connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='zip_snapshots'").fetchone():
            return
        if connection.execute("SELECT 1 FROM zip_approval_migrations WHERE name='snapshot-approved-v1'").fetchone():
            return
        connection.execute('''INSERT OR IGNORE INTO zip_project_approvals(project_id,zip_id)
            SELECT l.project_id,max(l.zip_id) FROM zip_project_links l
            JOIN zip_snapshots s ON s.zip_id=l.zip_id WHERE s.approved=1 GROUP BY l.project_id''')
        connection.execute("INSERT INTO zip_approval_migrations(name) VALUES ('snapshot-approved-v1')")

    def _approve_zip_for_projects(self, connection: sqlite3.Connection, zip_id: int) -> None:
        if connection.execute("SELECT 1 FROM zip_bundles WHERE zip_id=? AND match_state='needs-review'", (zip_id,)).fetchone():
            raise ValueError('组合包尚待核对，请完整匹配项目后再标记可用版本。')
        project_ids = [row[0] for row in connection.execute('SELECT project_id FROM zip_project_links WHERE zip_id=?', (zip_id,))]
        if not project_ids:
            raise ValueError('请先关联项目，再标记可用版本。')
        self._assert_projects_editable(connection, *project_ids)
        connection.executemany('''INSERT INTO zip_project_approvals(project_id,zip_id) VALUES (?,?)
            ON CONFLICT(project_id) DO UPDATE SET zip_id=excluded.zip_id''', [(pid, zip_id) for pid in project_ids])

    def approved_zip_for_project(self, project_id: int) -> int | None:
        with self.connect() as connection:
            row = connection.execute('''SELECT a.zip_id FROM zip_project_approvals a JOIN zip_project_links l
                ON l.zip_id=a.zip_id AND l.project_id=a.project_id WHERE a.project_id=?
                AND NOT EXISTS (SELECT 1 FROM zip_bundles b WHERE b.zip_id=a.zip_id AND b.match_state='needs-review')''', (project_id,)).fetchone()
            return row[0] if row else None

    def link_zip(self, zip_id: int, project_id: int) -> None:
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute("SELECT * FROM zips WHERE id=?", (zip_id,)).fetchone()
            if row is None or not connection.execute("SELECT 1 FROM projects WHERE id=?", (project_id,)).fetchone():
                raise KeyError("项目或 ZIP 记录不存在。")
            if connection.execute('SELECT COUNT(*) FROM zip_project_links WHERE zip_id=?', (zip_id,)).fetchone()[0] > 1:
                raise ValueError('组合包关联多个项目，不能单独改关联；请按组合包整体重新识别。')
            if connection.execute('SELECT 1 FROM zip_bundles WHERE zip_id=? AND declared_count>1', (zip_id,)).fetchone():
                raise ValueError('组合包声明包含多个项目，不能单独改关联；请按组合包整体重新识别。')
            self._assert_intake_targets(connection, row['project_id'], project_id)
            if row["project_id"] == project_id:
                return
            if connection.execute("SELECT 1 FROM projects WHERE delivered_zip_id=?", (zip_id,)).fetchone():
                raise ValueError("该 ZIP 已用于确认交付，不能重新关联；请先将原项目退回开发状态。")
            connection.execute("UPDATE zips SET project_id=? WHERE id=?", (project_id, zip_id))
            connection.execute('DELETE FROM zip_bundle_members WHERE zip_id=?', (zip_id,))
            connection.execute('DELETE FROM zip_bundles WHERE zip_id=?', (zip_id,))
            connection.execute('DELETE FROM zip_project_approvals WHERE zip_id=?', (zip_id,))
            connection.execute("""
                UPDATE projects SET status='待交付', updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now')
                WHERE id=? AND status!='已交付'
            """, (project_id,))

    def complete_delivery(self, project_id: int, zip_id: int, verified: dict) -> None:
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            project = connection.execute("SELECT * FROM projects WHERE id=?", (project_id,)).fetchone()
            record = connection.execute("SELECT * FROM zips WHERE id=?", (zip_id,)).fetchone()
            if project is None or record is None:
                raise KeyError("项目或 ZIP 记录不存在。")
            if connection.execute("SELECT 1 FROM zip_bundles WHERE zip_id=? AND match_state='needs-review'", (zip_id,)).fetchone():
                raise ValueError('组合包尚待核对，请完整匹配项目后再确认交付。')
            self._assert_projects_editable(connection, project_id)
            linked = connection.execute('SELECT 1 FROM zip_project_links WHERE zip_id=? AND project_id=?', (zip_id, project_id)).fetchone()
            if project["status"] != "待交付" or not linked:
                raise ValueError("项目状态或 ZIP 关联已变化，请刷新后重新确认。")
            if any(record[key] != verified[key] for key in ("path", "size", "sha256")):
                raise ValueError("ZIP 元数据已变化，无法确认交付。")
            connection.execute("""
                UPDATE projects SET status='已交付', delivered_zip_id=?,
                    delivered_at=strftime('%Y-%m-%dT%H:%M:%fZ','now'),
                    updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id=?
            """, (zip_id, project_id))
            self._append_delivery_event(connection, project_id, 'manual-zip', record['path'], zip_id=zip_id)

    @staticmethod
    def _project_type_id(type_id):
        if type(type_id) is not int or type_id <= 0:
            raise ValueError('项目类型编号必须是正整数。')
        return type_id

    @staticmethod
    def _project_type_name(name):
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 40 or name.strip() == '未分类':
            raise ValueError('项目类型名称需要 1 至 40 个字符，且不能使用“未分类”。')
        return name.strip()

    @staticmethod
    def _project_type_row(connection, type_id):
        row = connection.execute('''SELECT t.id,t.name,t.active,
            (SELECT COUNT(*) FROM project_type_links l WHERE l.type_id=t.id AND NOT EXISTS
                (SELECT 1 FROM project_deletions x WHERE x.project_id=l.project_id) AND NOT EXISTS
                (SELECT 1 FROM project_merges m WHERE m.source_id=l.project_id)) AS project_count
            FROM project_types t WHERE t.id=?''', (type_id,)).fetchone()
        if row is None:
            raise KeyError('项目类型不存在，请刷新列表。')
        return dict(row) | {'active': bool(row['active'])}

    def list_project_types(self, *, include_inactive: bool = False) -> list[dict]:
        if type(include_inactive) is not bool:
            raise ValueError('停用类型筛选必须为是或否。')
        with self.connect() as connection:
            rows = connection.execute('SELECT id FROM project_types' +
                ('' if include_inactive else ' WHERE active=1') + ' ORDER BY id').fetchall()
            return [self._project_type_row(connection, row['id']) for row in rows]

    @staticmethod
    def _default_project_type(connection) -> int | None:
        rows = connection.execute('SELECT id,type_id,is_factory FROM project_type_defaults').fetchall()
        if (len(rows) != 1 or rows[0]['id'] != 1 or rows[0]['is_factory'] not in (0, 1)):
            raise RuntimeError('默认项目类型设置缺失或损坏，未自动重置。')
        type_id = rows[0]['type_id']
        if type_id is not None:
            row = connection.execute('SELECT active FROM project_types WHERE id=?', (type_id,)).fetchone()
            if row is None or not row['active']:
                raise RuntimeError('默认项目类型不存在或已停用，请重新设置。')
        return type_id

    def get_default_project_type(self) -> int | None:
        with self.connect() as connection:
            return self._default_project_type(connection)

    def set_default_project_type(self, type_id: int | None) -> int | None:
        if type_id is not None:
            self._project_type_id(type_id)
        with self.connect() as connection:
            connection.execute('BEGIN IMMEDIATE')
            self._default_project_type(connection)
            if type_id is not None and not self._project_type_row(connection, type_id)['active']:
                raise ValueError('该项目类型已停用，请先恢复类型或选择其他类型。')
            connection.execute('UPDATE project_type_defaults SET type_id=?,is_factory=0 WHERE id=1', (type_id,))
        return type_id

    @staticmethod
    def _assign_default_project_type(connection, project_ids) -> None:
        """调用方已开启建项事务；类型关系写入失败时整个建项回滚。"""
        type_id = Database._default_project_type(connection)
        if type_id is not None:
            connection.executemany('INSERT INTO project_type_links(project_id,type_id) VALUES (?,?)',
                                   [(project_id, type_id) for project_id in project_ids])

    def create_project_type(self, name: str) -> dict:
        name = self._project_type_name(name)
        with self.connect() as connection:
            connection.execute('BEGIN IMMEDIATE')
            try:
                type_id = connection.execute('INSERT INTO project_types(name,normalized_name) VALUES (?,?)',
                                             (name, name.casefold())).lastrowid
            except sqlite3.IntegrityError as error:
                raise ValueError('同名项目类型已存在，请使用其他名称或恢复原类型。') from error
            return self._project_type_row(connection, type_id)

    def rename_project_type(self, type_id: int, name: str) -> dict:
        self._project_type_id(type_id)
        name = self._project_type_name(name)
        with self.connect() as connection:
            connection.execute('BEGIN IMMEDIATE')
            current = self._project_type_row(connection, type_id)
            if current['name'] != name:
                try:
                    connection.execute('''UPDATE project_types SET name=?,normalized_name=?,
                        updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id=?''',
                        (name, name.casefold(), type_id))
                except sqlite3.IntegrityError as error:
                    raise ValueError('同名项目类型已存在，请使用其他名称。') from error
            return self._project_type_row(connection, type_id)

    def set_project_type_active(self, type_id: int, active: bool) -> dict:
        self._project_type_id(type_id)
        if type(active) is not bool:
            raise ValueError('项目类型启用标记必须为是或否。')
        with self.connect() as connection:
            connection.execute('BEGIN IMMEDIATE')
            current = self._project_type_row(connection, type_id)
            if current['active'] != active:
                connection.execute('''UPDATE project_types SET active=?,
                    updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id=?''', (int(active), type_id))
            if not active:
                connection.execute('UPDATE project_type_defaults SET type_id=NULL,is_factory=0 WHERE type_id=?',
                                   (type_id,))
            return self._project_type_row(connection, type_id)

    def set_project_types(self, project_ids, type_id: int | None) -> dict:
        selected = self._validated_project_ids(project_ids)
        if type_id is not None:
            self._project_type_id(type_id)
        result = dict(project_ids=selected, type_id=type_id, changed_count=0, changed_project_ids=[])
        with getattr(self, '_operation_lock', nullcontext()), self.connect() as connection:
            connection.execute('BEGIN IMMEDIATE')
            self._assert_projects_editable(connection, *selected)
            if type_id is not None:
                kind = self._project_type_row(connection, type_id)
                if not kind['active']:
                    raise ValueError('该项目类型已停用，请先恢复类型或选择其他类型。')
            marks = ','.join('?' for _ in selected)
            current = {row['project_id']: row['type_id'] for row in connection.execute(
                f'SELECT project_id,type_id FROM project_type_links WHERE project_id IN ({marks})', selected)}
            from workbox.projects.archive_classification import record_manual_type_selection
            record_manual_type_selection(connection, selected, current, type_id)
            for pid in selected:
                if current.get(pid) == type_id:
                    continue
                if type_id is None:
                    connection.execute('DELETE FROM project_type_links WHERE project_id=?', (pid,))
                else:
                    connection.execute('''INSERT INTO project_type_links(project_id,type_id) VALUES (?,?)
                        ON CONFLICT(project_id) DO UPDATE SET type_id=excluded.type_id,
                        updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now')''', (pid, type_id))
                result['changed_project_ids'].append(pid)
        result['changed_count'] = len(result['changed_project_ids'])
        return result

    def list_projects(
        self, query: str = "", status: str | None = None,
        batch_id: int | None = None, urgent_only: bool = False,
        *, archived: bool | None = False, due_filter: str | None = None,
        today: date | None = None, deleted: bool | None = False, type_id: int | None = None,
        connection: sqlite3.Connection | None = None,
        _matching_marker_ids: tuple[int, ...] = (),
    ) -> list[dict]:
        clauses = ["NOT EXISTS (SELECT 1 FROM project_merges pm WHERE pm.source_id=p.id)"]
        parameters: list = []
        if query.strip():
            clauses.append("""(instr(lower(p.name),lower(?)) > 0
                OR instr(lower(b.name),lower(?)) > 0
                OR instr(lower(COALESCE(d.notes,'')),lower(?)) > 0
                OR EXISTS (SELECT 1 FROM zips z JOIN zip_project_links l ON l.zip_id=z.id WHERE l.project_id=p.id
                    AND instr(lower(z.filename),lower(?)) > 0))""")
            parameters.extend([query.strip()] * 4)
            identifier = query.strip().removeprefix('#')
            if re.fullmatch(r'[1-9][0-9]{0,15}', identifier):
                clauses[-1] = ('(' + clauses[-1] + ' OR o.task_id=? OR EXISTS '
                    '(SELECT 1 FROM original_site_reworks rw WHERE rw.old_id=p.id AND rw.task_id=?))')
                parameters.extend((identifier, identifier))
            if _matching_marker_ids:
                # Include computed batch-label matches alongside all existing lexical and
                # original-site (including historical rework) identities. One bound
                # value, regardless of how many project IDs the batch contains.
                clauses[-1] = '(' + clauses[-1] + ' OR p.id IN (SELECT value FROM json_each(?)))'
                parameters.append(json.dumps(_matching_marker_ids, separators=(',', ':')))
        if archived is not None and type(archived) is not bool:
            raise ValueError('归档筛选必须为是、否或全部。')
        if deleted is not None and type(deleted) is not bool:
            raise ValueError('删除筛选必须为是、否或全部。')
        if type_id is not None:
            if type(type_id) is not int or type_id < 0:
                raise ValueError('项目类型筛选必须为全部、未分类或有效类型编号。')
            if type_id == 0:
                clauses.append('tl.type_id IS NULL')
            else:
                clauses.append('tl.type_id=?')
                parameters.append(type_id)
        if deleted is not None:
            clauses.append('x.deleted_at IS NOT NULL' if deleted else 'x.deleted_at IS NULL')
        if archived is not None and deleted is not True:
            clauses.append('d.archived_at IS NOT NULL' if archived else 'd.archived_at IS NULL')
        if due_filter not in (None, 'overdue', 'today', 'week', 'unscheduled'):
            raise ValueError('无效的截止日期筛选。')
        if today is not None and type(today) is not date:
            raise ValueError('基准日期必须是日期。')
        if due_filter is not None:
            current = today or date.today()
            clauses.append("p.status!='已交付'")
            if due_filter == 'unscheduled':
                clauses.append('d.due_date IS NULL')
            elif due_filter == 'overdue':
                clauses.append('d.due_date < ?')
                parameters.append(current.isoformat())
            elif due_filter == 'today':
                clauses.append('d.due_date = ?')
                parameters.append(current.isoformat())
            else:
                clauses.append('d.due_date BETWEEN ? AND ?')
                parameters.extend((current.isoformat(), (current + timedelta(days=6)).isoformat()))
        if status is not None:
            if status not in STATUSES:
                raise ValueError("无效的项目状态。")
            clauses.append("p.status=?")
            parameters.append(status)
        if batch_id is not None:
            clauses.append("p.batch_id=?")
            parameters.append(batch_id)
        if urgent_only:
            clauses.append("p.urgent=1")
        sql = f"""SELECT p.*, b.name AS batch_name, COALESCE(d.notes,'') AS notes,
            d.due_date, d.archived_at, x.deleted_at,tl.type_id AS project_type_id,
            COALESCE(pb.reason,'') AS block_reason,
            COALESCE(pt.name,'') AS project_type_name,
            COALESCE(o.task_id,'') AS original_task_id, COALESCE(o.account_username,'') AS original_account_username,
            COALESCE(o.title,'') AS original_task_title,
            COALESCE(o.available,0) AS original_task_available,
            {WEBSITE_COMPLETED_SQL} AS website_completed,
            {WEBSITE_READY_REVIEW_SQL} AS website_ready_review,
            (SELECT rw.task_id FROM original_site_reworks rw WHERE rw.old_id=p.id) AS historical_task_id,
            (SELECT rw.new_id FROM original_site_reworks rw WHERE rw.old_id=p.id) AS reworked_as_id,
            (SELECT rw.round_number FROM original_site_reworks rw WHERE rw.new_id=p.id) AS local_rework_round,
            {LOCAL_EMPTY_DELIVERY_SQL} AS local_empty_delivery,
            COALESCE(o.source_batch_id,'') AS original_batch_id, COALESCE(o.source_batch_name,'') AS original_batch_name,
            COALESCE(o.source_urgency,'') AS original_urgency,
            (SELECT COUNT(*) FROM zip_project_links l WHERE l.project_id=p.id) AS zip_count,
            (SELECT filename FROM zips z JOIN zip_project_links l ON l.zip_id=z.id WHERE l.project_id=p.id ORDER BY z.id DESC LIMIT 1) AS zip_name
            FROM projects p JOIN batches b ON b.id=p.batch_id
            LEFT JOIN project_details d ON d.project_id=p.id
            LEFT JOIN project_deletions x ON x.project_id=p.id
            LEFT JOIN project_change_blocks pb ON pb.project_id=p.id
            LEFT JOIN project_type_links tl ON tl.project_id=p.id
            LEFT JOIN original_site_active_projects o ON o.active_project_id=p.id
            LEFT JOIN project_types pt ON pt.id=tl.type_id WHERE """
        sql += " AND ".join(clauses) + " ORDER BY p.urgent DESC, d.due_date IS NULL, d.due_date ASC, p.id DESC"
        supplied_connection = connection is not None
        if supplied_connection:
            if not isinstance(connection, sqlite3.Connection) or not connection.in_transaction:
                raise ValueError('项目列表共用连接需要已开始的读取事务。')
            main_path = next((row[2] for row in connection.execute('PRAGMA database_list')
                              if row[1] == 'main'), '')
            if not main_path or Path(main_path).resolve() != self.path:
                raise ValueError('项目列表连接不是当前工作箱数据库。')
        with (nullcontext(connection) if supplied_connection else self.connect()) as connection:
            return [dict(row, website_completed=bool(row['website_completed']),
                         local_empty_delivery=bool(row['local_empty_delivery']),
                         original_task_available=bool(row['original_task_available']))
                    for row in connection.execute(sql, parameters)]

    def list_batches(self) -> list[dict]:
        with self.connect() as connection:
            return [dict(row) for row in connection.execute("""
                SELECT b.*, COUNT(p.id) AS project_count,
                    COALESCE(SUM(p.status='已交付'),0) AS delivered_count
                FROM batches b LEFT JOIN projects p ON p.batch_id=b.id
                    AND NOT EXISTS (SELECT 1 FROM project_merges pm WHERE pm.source_id=p.id)
                GROUP BY b.id ORDER BY b.id DESC
            """)]

    def get_project(self, project_id: int) -> dict:
        with self.connect() as connection:
            row = connection.execute(f"""
                SELECT p.*, b.name AS batch_name, m.raw_text,
                    COALESCE(d.notes,'') AS notes, d.due_date, d.archived_at, x.deleted_at,
                    tl.type_id AS project_type_id,COALESCE(pt.name,'') AS project_type_name,
                    COALESCE(o.task_id,'') AS original_task_id, COALESCE(o.account_username,'') AS original_account_username,
                    {WEBSITE_COMPLETED_SQL} AS website_completed,
                    {WEBSITE_READY_REVIEW_SQL} AS website_ready_review,
                    (SELECT rw.task_id FROM original_site_reworks rw WHERE rw.old_id=p.id) AS historical_task_id,
                    (SELECT rw.new_id FROM original_site_reworks rw WHERE rw.old_id=p.id) AS reworked_as_id,
                    (SELECT rw.round_number FROM original_site_reworks rw WHERE rw.new_id=p.id) AS local_rework_round,
                    {LOCAL_EMPTY_DELIVERY_SQL} AS local_empty_delivery,
                    COALESCE(o.source_batch_id,'') AS original_batch_id, COALESCE(o.source_batch_name,'') AS original_batch_name,
                    COALESCE(o.source_urgency,'') AS original_urgency,
                    pm.target_id AS merged_into_id,COALESCE(pb.reason,'') AS block_reason FROM projects p
                JOIN batches b ON b.id=p.batch_id JOIN messages m ON m.id=p.message_id
                LEFT JOIN project_details d ON d.project_id=p.id
                LEFT JOIN project_deletions x ON x.project_id=p.id
                LEFT JOIN project_type_links tl ON tl.project_id=p.id
                LEFT JOIN project_types pt ON pt.id=tl.type_id
                LEFT JOIN project_merges pm ON pm.source_id=p.id
                LEFT JOIN project_change_blocks pb ON pb.project_id=p.id
                LEFT JOIN original_site_active_projects o ON o.active_project_id=p.id
                WHERE p.id=?
            """, (project_id,)).fetchone()
            if row is None:
                raise KeyError("项目不存在，请刷新列表。")
            result = dict(row)
            result['website_completed'] = bool(row['website_completed'])
            result['local_empty_delivery'] = bool(row['local_empty_delivery'])
            result["zips"] = [dict(item) for item in connection.execute(
                "SELECT z.* FROM zips z JOIN zip_project_links l ON l.zip_id=z.id WHERE l.project_id=? ORDER BY z.id DESC", (project_id,)
            )]
            return result

    def delete_project(self, project_id: int, *, confirmed: bool = False) -> dict:
        if type(project_id) is not int or project_id <= 0:
            raise ValueError('项目编号必须是正整数。')
        result = self.delete_projects([project_id], confirmed=confirmed)
        return dict(project_id=project_id, deleted=True, changed=bool(result['deleted_project_ids']), archived=True)

    def delete_projects(self, project_ids, *, confirmed: bool = False) -> dict:
        selected = self._validated_project_ids(project_ids)
        if confirmed is not True:
            raise ValueError('删除项目必须由你明确确认。')
        # 与文件归档共用操作锁；只记录删除边界，不接触磁盘和原始项目事实。
        with getattr(self, '_operation_lock', nullcontext()), self.connect() as connection:
            connection.execute('BEGIN IMMEDIATE')
            self._assert_project_change_allowed(connection, *selected)
            marks = ','.join('?' for _ in selected)
            rows = connection.execute(f'''SELECT p.id,d.archived_at,x.deleted_at FROM projects p
                LEFT JOIN project_details d ON d.project_id=p.id
                LEFT JOIN project_deletions x ON x.project_id=p.id WHERE p.id IN ({marks})''', selected).fetchall()
            if len(rows) != len(selected):
                raise KeyError('部分项目不存在，请刷新列表。')
            by_id = {row['id']: row for row in rows}
            changed = [pid for pid in selected if by_id[pid]['deleted_at'] is None]
            if changed:
                connection.executemany('INSERT INTO project_deletions(project_id,previous_archived_at) VALUES (?,?)',
                                       [(pid, by_id[pid]['archived_at']) for pid in changed])
                connection.executemany('INSERT OR IGNORE INTO project_details(project_id) VALUES (?)',
                                       [(pid,) for pid in changed])
                changed_marks = ','.join('?' for _ in changed)
                connection.execute(f"""UPDATE project_details
                    SET archived_at=COALESCE(archived_at,strftime('%Y-%m-%dT%H:%M:%fZ','now'))
                    WHERE project_id IN ({changed_marks})""", changed)
            return dict(deleted_project_ids=changed)

    def restore_deleted_project(self, project_id: int) -> dict:
        if type(project_id) is not int or project_id <= 0:
            raise ValueError('项目编号必须是正整数。')
        with getattr(self, '_operation_lock', nullcontext()), self.connect() as connection:
            connection.execute('BEGIN IMMEDIATE')
            self._assert_project_change_allowed(connection, project_id)
            row = connection.execute('''SELECT p.id,d.archived_at,x.deleted_at,x.previous_archived_at FROM projects p
                LEFT JOIN project_details d ON d.project_id=p.id
                LEFT JOIN project_deletions x ON x.project_id=p.id WHERE p.id=?''', (project_id,)).fetchone()
            if row is None:
                raise KeyError('项目不存在，请刷新列表。')
            changed = row['deleted_at'] is not None
            archived_at = row['previous_archived_at'] if changed else row['archived_at']
            if changed:
                connection.execute('UPDATE project_details SET archived_at=? WHERE project_id=?', (archived_at, project_id))
                connection.execute('DELETE FROM project_deletions WHERE project_id=?', (project_id,))
            return dict(project_id=project_id, deleted=False, changed=changed, archived=archived_at is not None)

    def set_status(self, project_id: int, status: str) -> None:
        self.bulk_update_projects([project_id], status=status)

    def set_urgent(self, project_id: int, urgent: bool) -> None:
        self.bulk_update_projects([project_id], urgent=urgent)

    def update_project_details(self, project_id: int, notes: str, due_date: str | None) -> None:
        if not isinstance(notes, str) or len(notes) > 10000:
            raise ValueError('备注必须是文本，且不能超过 10,000 个字符。')
        if due_date == '':
            due_date = None
        if due_date is not None:
            if not isinstance(due_date, str) or not re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}', due_date):
                raise ValueError('截止日期需要 YYYY-MM-DD 格式。')
            try:
                date.fromisoformat(due_date)
            except ValueError as error:
                raise ValueError('截止日期不是有效日期。') from error
        with self.connect() as connection:
            connection.execute('BEGIN IMMEDIATE')
            self._assert_projects_editable(connection, project_id)
            connection.execute('INSERT INTO project_details(project_id,notes,due_date) VALUES (?,?,?) ON CONFLICT(project_id) DO UPDATE SET notes=excluded.notes,due_date=excluded.due_date', (project_id, notes, due_date))
            connection.execute("UPDATE projects SET updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id=?", (project_id,))

    def start_copied_projects(self, project_ids: tuple[int, ...]) -> tuple[int, ...]:
        """Advance only the copied, still-pending projects; never reset delivery or archive state."""
        ids = tuple(dict.fromkeys(project_ids))
        if not ids or any(type(pid) is not int or pid <= 0 for pid in ids):
            return ()
        with getattr(self, '_operation_lock', nullcontext()), self.connect() as connection:
            connection.execute('BEGIN IMMEDIATE')
            changed = []
            for pid in ids:
                result = connection.execute(f"""UPDATE projects
                    SET status='开发中', updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now')
                    WHERE id=? AND status='待开发' AND delivered_at IS NULL AND delivered_zip_id IS NULL
                    AND NOT EXISTS (SELECT 1 FROM project_details WHERE project_id=? AND archived_at IS NOT NULL)
                    AND NOT EXISTS (SELECT 1 FROM project_deletions WHERE project_id=?)
                    AND NOT EXISTS (SELECT 1 FROM project_change_blocks WHERE project_id=?)
                    AND NOT EXISTS (SELECT 1 FROM original_site_active_projects o
                        WHERE o.active_project_id=? AND {WEBSITE_COMPLETED_SQL})""",
                    (pid, pid, pid, pid, pid))
                if result.rowcount:
                    changed.append(pid)
            return tuple(changed)

    def bulk_update_projects(self, project_ids, *, status=None, urgent=None, archived=None,
                             confirmed_delivered_ids=None) -> None:
        if not isinstance(project_ids, (list, tuple)) or not 1 <= len(project_ids) <= 500 or any(type(pid) is not int or pid <= 0 for pid in project_ids) or len(set(project_ids)) != len(project_ids):
            raise ValueError('请选择 1 至 500 个不同的有效项目。')
        if status is not None and status not in STATUSES[:3]:
            raise ValueError('仅可批量设置待开发、开发中或待交付；已交付由项目ZIP文件数判断，也可手动确认。')
        if urgent is not None and type(urgent) is not bool:
            raise ValueError("加急标记必须是是/否。")
        if archived is not None and type(archived) is not bool:
            raise ValueError('归档标记必须是是/否。')
        if archived is not None and (status is not None or urgent is not None):
            raise ValueError('归档和恢复不能与状态或加急更新同时执行。')
        if status is None and urgent is None and archived is None:
            raise ValueError('请选择需要更新的内容。')
        # 托管归档共享此锁：先结束文件操作，再改变项目归档边界。
        with getattr(self, '_operation_lock', nullcontext()), self.connect() as connection:
            connection.execute('BEGIN IMMEDIATE')
            marks = ','.join('?' for _ in project_ids)
            rows = connection.execute(f'''SELECT p.id,p.status,d.archived_at,x.deleted_at FROM projects p
                LEFT JOIN project_details d ON d.project_id=p.id
                LEFT JOIN project_deletions x ON x.project_id=p.id WHERE p.id IN ({marks})''', project_ids).fetchall()
            if len(rows) != len(project_ids):
                raise KeyError('部分项目不存在，请刷新列表。')
            self._assert_project_change_allowed(connection, *project_ids)
            if any(row['deleted_at'] is not None for row in rows):
                raise ValueError('请先从已删除中恢复项目，再编辑或归档。')
            if archived is None and any(row['archived_at'] is not None for row in rows):
                raise ValueError('请先恢复归档项目，再编辑。')
            if status is not None and confirmed_delivered_ids is not None:
                permitted = set(confirmed_delivered_ids)
                if any(row['status'] == '已交付' and row['id'] not in permitted for row in rows):
                    raise ValueError('有项目已交付，请核对更新后的清单，再确认是否重设状态。')
            if archived is not None:
                for pid in project_ids:
                    connection.execute('INSERT OR IGNORE INTO project_details(project_id) VALUES (?)', (pid,))
                value = "COALESCE(archived_at,strftime('%Y-%m-%dT%H:%M:%fZ','now'))" if archived else 'NULL'
                connection.execute(f'UPDATE project_details SET archived_at={value} WHERE project_id IN ({marks})', project_ids)
            else:
                changes, values = [], []
                if status is not None:
                    changes.extend(('status=?', 'delivered_at=NULL', 'delivered_zip_id=NULL'))
                    values.append(status)
                if urgent is not None:
                    changes.append('urgent=?')
                    values.append(int(urgent))
                changes.append("updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now')")
                connection.execute(f'UPDATE projects SET {",".join(changes)} WHERE id IN ({marks})', [*values, *project_ids])

    @staticmethod
    def _assert_intake_targets(connection, *project_ids):
        """A superseded processing round is never a destination for new material."""
        Database._assert_projects_editable(connection, *project_ids)
        for pid in set(project_ids) - {None}:
            if connection.execute('SELECT 1 FROM original_site_reworks WHERE old_id=?', (pid,)).fetchone():
                raise ValueError('这是重做前的历史项目；请明确选择新的本机项目编号。')

    @staticmethod
    def _assert_projects_editable(connection, *project_ids):
        Database._assert_project_change_allowed(connection, *project_ids)
        for project_id in set(project_ids) - {None}:
            row = connection.execute('''SELECT p.id,d.archived_at,x.deleted_at FROM projects p
                LEFT JOIN project_details d ON d.project_id=p.id
                LEFT JOIN project_deletions x ON x.project_id=p.id WHERE p.id=?''', (project_id,)).fetchone()
            if row is None:
                raise KeyError('项目不存在，请刷新列表。')
            if row['deleted_at'] is not None:
                raise ValueError('请先从已删除中恢复项目，再编辑或交付。')
            if row['archived_at'] is not None:
                raise ValueError('请先恢复归档项目，再编辑或交付。')
