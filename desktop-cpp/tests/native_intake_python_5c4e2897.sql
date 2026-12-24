-- Exact 5c4e2897bcbcc919e767a0b2a877a17052826f89:workbox/projects/database.py SCHEMA
-- source SHA256: a76e6fe85eaa5c1eec878daab690779367df997b39b021d519ff67fd419a1c8e
-- SCHEMA UTF8 SHA256: 835c958ca5c27fc2d579c9599be9572c874aade90c195a73b600fb582c66f18c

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

-- Exact 5c4e2897bcbcc919e767a0b2a877a17052826f89:workbox/storage/workspace_manager.py SCHEMA
-- source SHA256: 4d6f22cfe4bb9fd24a5c4c8f1562882c05c0a98c081a65e9ca1f293c6f3886f7
-- SCHEMA UTF8 SHA256: 68531c2faab997d238abf149104d1c3af471d11ce034af32c88f3d6f6f6be932

CREATE TABLE IF NOT EXISTS workflow_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
-- Track effective changes, including writes by older clients sharing this database.
CREATE TABLE IF NOT EXISTS copy_release_preference_clock (
    singleton INTEGER PRIMARY KEY CHECK(singleton=1), revision INTEGER NOT NULL
);
INSERT OR IGNORE INTO copy_release_preference_clock VALUES(1,0);
CREATE TRIGGER IF NOT EXISTS copy_release_pref_insert AFTER INSERT ON workflow_settings
WHEN NEW.key='working_copy_release_enabled' AND NEW.value='true'
BEGIN UPDATE copy_release_preference_clock SET revision=revision+1 WHERE singleton=1; END;
CREATE TRIGGER IF NOT EXISTS copy_release_pref_update AFTER UPDATE OF value ON workflow_settings
WHEN NEW.key='working_copy_release_enabled' AND (NEW.value='true') != (OLD.value='true')
BEGIN UPDATE copy_release_preference_clock SET revision=revision+1 WHERE singleton=1; END;
CREATE TRIGGER IF NOT EXISTS copy_release_pref_delete AFTER DELETE ON workflow_settings
WHEN OLD.key='working_copy_release_enabled' AND OLD.value='true'
BEGIN UPDATE copy_release_preference_clock SET revision=revision+1 WHERE singleton=1; END;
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
CREATE TABLE IF NOT EXISTS managed_copy_births (
    file_id INTEGER PRIMARY KEY REFERENCES work_files(id), identity TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS managed_copy_release_items (
    event_id INTEGER NOT NULL REFERENCES delivery_events(id), file_id INTEGER NOT NULL REFERENCES work_files(id),
    archive_id INTEGER NOT NULL, relative TEXT NOT NULL, identity TEXT NOT NULL,
    phase TEXT NOT NULL DEFAULT 'ready' CHECK(phase IN ('ready','intent','released','restored')),
    PRIMARY KEY(event_id,file_id), UNIQUE(event_id,relative)
);
CREATE INDEX IF NOT EXISTS idx_managed_copy_release_file ON managed_copy_release_items(file_id);
CREATE VIEW IF NOT EXISTS pending_managed_copy_recovery AS SELECT DISTINCT e.project_id,i.event_id
    FROM managed_copy_release_items i JOIN delivery_events e ON e.id=i.event_id
    WHERE i.phase IN ('intent','released');
CREATE TABLE IF NOT EXISTS managed_copy_event_inventory (
    event_id INTEGER PRIMARY KEY REFERENCES delivery_events(id), identities TEXT NOT NULL
);
-- Never start a new partial delivery by changing the status of an evicted
-- workspace. The archive itself is always kept. Applies to older DB writers too.
CREATE TRIGGER IF NOT EXISTS protect_released_materials BEFORE UPDATE OF status ON projects
WHEN NEW.status!=OLD.status AND EXISTS (
 SELECT 1 FROM managed_copy_release_items i JOIN delivery_events e ON e.id=i.event_id
 WHERE e.project_id=OLD.id AND i.phase IN ('intent','released'))
BEGIN SELECT RAISE(ABORT,'此项目有已回收工作副本，请先明确恢复工作副本。'); END;
CREATE TRIGGER IF NOT EXISTS managed_copy_guard_event_pointer BEFORE UPDATE OF delivered_at,delivered_zip_id ON projects
WHEN (OLD.delivered_at,OLD.delivered_zip_id) IS NOT (NEW.delivered_at,NEW.delivered_zip_id)
    AND EXISTS(SELECT 1 FROM pending_managed_copy_recovery WHERE project_id=OLD.id)
BEGIN SELECT RAISE(ABORT,'请先恢复已回收的工作副本，再变更当前交付。'); END;
CREATE TRIGGER IF NOT EXISTS managed_copy_guard_delivery BEFORE INSERT ON delivery_events
WHEN EXISTS(SELECT 1 FROM pending_managed_copy_recovery WHERE project_id=NEW.project_id)
BEGIN SELECT RAISE(ABORT,'请先恢复已回收的工作副本，再登记新交付。'); END;
CREATE TRIGGER IF NOT EXISTS managed_copy_guard_undo BEFORE INSERT ON delivery_event_actions
WHEN NEW.voided=1 AND EXISTS(SELECT 1 FROM pending_managed_copy_recovery WHERE event_id=NEW.event_id)
BEGIN SELECT RAISE(ABORT,'请先恢复已回收的工作副本，再撤销该交付。'); END;
CREATE TRIGGER IF NOT EXISTS managed_copy_guard_name BEFORE UPDATE OF name ON projects
WHEN NEW.name!=OLD.name AND EXISTS(SELECT 1 FROM pending_managed_copy_recovery WHERE project_id=OLD.id)
BEGIN SELECT RAISE(ABORT,'请先恢复已回收的工作副本，再改名。'); END;
CREATE TRIGGER IF NOT EXISTS managed_copy_guard_merge BEFORE INSERT ON project_merges
WHEN EXISTS(SELECT 1 FROM pending_managed_copy_recovery WHERE project_id IN (NEW.source_id,NEW.target_id))
BEGIN SELECT RAISE(ABORT,'请先恢复已回收的工作副本，再合并。'); END;
CREATE TRIGGER IF NOT EXISTS managed_copy_guard_archive_new BEFORE INSERT ON project_details
WHEN NEW.archived_at IS NOT NULL AND EXISTS(SELECT 1 FROM pending_managed_copy_recovery WHERE project_id=NEW.project_id)
BEGIN SELECT RAISE(ABORT,'请先恢复已回收的工作副本，再归档项目。'); END;
CREATE TRIGGER IF NOT EXISTS managed_copy_guard_archive_edit BEFORE UPDATE OF archived_at ON project_details
WHEN NEW.archived_at IS NOT NULL AND EXISTS(SELECT 1 FROM pending_managed_copy_recovery WHERE project_id=NEW.project_id)
BEGIN SELECT RAISE(ABORT,'请先恢复已回收的工作副本，再归档项目。'); END;
CREATE TRIGGER IF NOT EXISTS managed_copy_guard_delete BEFORE INSERT ON project_deletions
WHEN EXISTS(SELECT 1 FROM pending_managed_copy_recovery WHERE project_id=NEW.project_id)
BEGIN SELECT RAISE(ABORT,'请先恢复已回收的工作副本，再删除项目。'); END;
CREATE TRIGGER IF NOT EXISTS managed_copy_guard_rework BEFORE INSERT ON original_site_reworks
WHEN EXISTS(SELECT 1 FROM pending_managed_copy_recovery WHERE project_id IN (NEW.old_id,NEW.new_id))
BEGIN SELECT RAISE(ABORT,'请先恢复已回收的工作副本，再单独建立新轮。'); END;
CREATE TRIGGER IF NOT EXISTS managed_copy_guard_workspace BEFORE UPDATE OF path,group_path ON project_workspaces
WHEN (OLD.path,OLD.group_path) IS NOT (NEW.path,NEW.group_path) AND EXISTS(
    SELECT 1 FROM pending_managed_copy_recovery WHERE project_id=OLD.project_id)
BEGIN SELECT RAISE(ABORT,'请先恢复已回收的工作副本，再移动项目目录。'); END;

-- Exact 5c4e2897bcbcc919e767a0b2a877a17052826f89:workbox/storage/document_versions.py SCHEMA
-- source SHA256: 5951701b3843105003d3b971bac23b59da3b86e74893ec5d989f3f70c3406e06
-- SCHEMA UTF8 SHA256: 72aff81f7d7816519e429d92f36d7a00bf02dc55a7771ecf0178ec4b1ee98d72

CREATE TABLE IF NOT EXISTS document_version_commits (
    operation_id TEXT PRIMARY KEY,
    project_id INTEGER NOT NULL REFERENCES projects(id)
);
CREATE TABLE IF NOT EXISTS document_history_roots (
    id INTEGER PRIMARY KEY,
    path TEXT NOT NULL COLLATE NOCASE UNIQUE,
    volume_device INTEGER NOT NULL,
    directory_inode TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
CREATE TABLE IF NOT EXISTS work_file_supersessions (
    old_file_id INTEGER PRIMARY KEY REFERENCES work_files(id),
    new_file_id INTEGER REFERENCES work_files(id),
    operation_id TEXT NOT NULL REFERENCES document_version_commits(operation_id),
    history_root_id INTEGER NOT NULL REFERENCES document_history_roots(id),
    relative_path TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
CREATE INDEX IF NOT EXISTS idx_work_file_supersessions_new ON work_file_supersessions(new_file_id);

-- Exact 5c4e2897bcbcc919e767a0b2a877a17052826f89:workbox/storage/intake_log.py SCHEMA
-- source SHA256: 1b9f4a3601f99bbd240d9cbbbdbaa5fef6f887d73bd0ab8cb83dd8dae1199773
-- SCHEMA UTF8 SHA256: c77f75034e5b4516cda14519ea4c3d8bf4ecc1eb28fd0a40efa54bdba5595fed

CREATE TABLE IF NOT EXISTS file_intake_events (
    id INTEGER PRIMARY KEY,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    status TEXT NOT NULL CHECK(status IN ('copied','duplicate','failed','cancelled','needs-choice')),
    source_path TEXT NOT NULL,
    filename TEXT NOT NULL,
    target_path TEXT NOT NULL DEFAULT '',
    project_id INTEGER,
    project_name TEXT NOT NULL DEFAULT '',
    basis TEXT NOT NULL DEFAULT '',
    candidate_ids TEXT NOT NULL DEFAULT '[]',
    manual INTEGER CHECK(manual IS NULL OR manual IN (0,1)),
    message TEXT NOT NULL DEFAULT '',
    sha256 TEXT NOT NULL DEFAULT '',
    work_file_id INTEGER
);
CREATE INDEX IF NOT EXISTS idx_file_intake_events_created
    ON file_intake_events(created_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS idx_file_intake_events_work_file
    ON file_intake_events(work_file_id, status);
