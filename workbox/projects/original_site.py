"""Local project identity and durable submission state for original-site material tasks."""

from dataclasses import dataclass
from re import fullmatch
from uuid import uuid4

from workbox.projects.database import SITE_OPERATION_SQL
from workbox.projects.project_names import original_batch_copy_names, original_site_name_match
from workbox.projects.site_task_import import create_site_task_project, import_site_tasks, source_project_links
from workbox.team_delivery.contracts import Account, MATERIAL_PREPARATION_STAGES, SITE_LOCAL_CLOCK_PREFIX, Stage, Task
from workbox.team_delivery.site_attempt import site_account


_REVIEW = '任务已变化，请在原站按编号核对。'
_SUPERSEDED = '此交付已由更新的本地确认替代。'
_EDITABLE_PROJECT = '''
    d.archived_at IS NULL
    AND NOT EXISTS (SELECT 1 FROM project_deletions x WHERE x.project_id=p.id)
    AND NOT EXISTS (SELECT 1 FROM project_merges m WHERE m.source_id=p.id)
    AND NOT EXISTS (SELECT 1 FROM project_change_blocks x WHERE x.project_id=p.id)
'''
_AVAILABLE_BINDINGS = f'''
    SELECT b.* FROM original_site_active_projects b JOIN projects p ON p.id=b.active_project_id
    LEFT JOIN project_details d ON d.project_id=p.id
    WHERE b.account_username=? AND b.available=1 AND {_EDITABLE_PROJECT}
'''
_DELIVERY = '''
    SELECT s.*, e.project_id AS event_project_id,a.active_project_id,b.account_username,b.task_id,b.available,b.revision,
           b.title AS observed_title,b.stage AS observed_stage,b.round AS current_round,
           b.return_revision AS observed_return_revision
    FROM original_site_deliveries s JOIN original_site_bindings b ON b.project_id=s.project_id
    JOIN delivery_events e ON e.id=s.event_id
    LEFT JOIN original_site_active_projects a ON a.project_id=b.project_id
'''


@dataclass(frozen=True)
class SiteBinding:
    project_id: int
    account_username: str
    task_id: str
    title: str
    stage: Stage
    revision: str
    available: bool


@dataclass(frozen=True)
class SiteDelivery:
    event_id: int
    project_id: int
    account_username: str
    task_id: str
    title: str
    status: str
    receipt_id: str
    reason: str
    claim_token: str
    round_id: int
    source_revision: str


@dataclass(frozen=True)
class SiteDeliverySyncPreview:
    event_id: int
    occurred_at: str


def _account(account):
    if (isinstance(account, Account) and account.role == 'material'
            and isinstance(account.id, str) and account.id and isinstance(account.username, str)):
        return site_account(account.username)
    return ''


def _task(account, task):
    if (not isinstance(task, Task) or task.owner_id != account.id
            or not isinstance(task.id, str) or not fullmatch(r'[1-9][0-9]{0,15}', task.id)
            or int(task.id) > 2**53 - 1 or not isinstance(task.stage, Stage)
            or not isinstance(task.title, str) or not 0 < len(task.title.strip()) <= 200
            or any(character in task.title.strip() for character in '\0\r\n')
            or not isinstance(task.revision, str) or not task.revision):
        raise ValueError('原站任务编号、标题、负责人或工序不完整。')
    return task


def _editable(connection, project_id):
    return connection.execute(f'''
        SELECT 1 FROM projects p LEFT JOIN project_details d ON d.project_id=p.id
        WHERE p.id=? AND {_EDITABLE_PROJECT}
    ''', (project_id,)).fetchone() is not None


def is_original_site_project(connection, project_id):
    """Keep personal-site confirmation rules after any explicit project merge."""
    return connection.execute('''
        SELECT 1 FROM original_site_bindings b JOIN project_canonical c ON c.project_id=b.project_id
        WHERE c.canonical_id=? UNION ALL SELECT 1 FROM original_site_reworks WHERE old_id=? LIMIT 1
    ''', (project_id, project_id)).fetchone() is not None


def _latest_event(connection, project_id):
    return connection.execute('''
        SELECT e.id,e.kind,e.occurred_at,e.project_id,e.zip_id,e.archive_path,e.archive_signature
        FROM delivery_events e JOIN projects p ON p.id=e.project_id
        WHERE p.id=? AND p.status='已交付' AND p.delivered_at=e.occurred_at
          AND NOT COALESCE((SELECT a.voided FROM delivery_event_actions a
                            WHERE a.event_id=e.id ORDER BY a.id DESC LIMIT 1),0)
          AND NOT EXISTS (SELECT 1 FROM project_merges m
                          WHERE m.target_id=p.id AND m.created_at>=e.occurred_at)
        ORDER BY e.id DESC LIMIT 1
    ''', (project_id,)).fetchone()


def current_confirmed_file_delivery(connection, project_id, account_username, task_id):
    """Read only the current real file delivery with a same-task, same-round site receipt."""
    event = _latest_event(connection, project_id)
    if (event is None or event['kind'] != 'manual-files' or event['zip_id'] is not None
            or not _editable(connection, project_id)):
        return None
    proof = connection.execute(_DELIVERY + '''
        WHERE s.event_id=? AND s.status='completed' AND s.receipt_id!=''
          AND a.active_project_id=e.project_id AND b.project_id=e.project_id
          AND b.account_username=? AND b.task_id=? AND b.available=0
          AND s.round=b.round AND s.return_revision=b.return_revision AND s.title=b.title
    ''', (event['id'], account_username, task_id)).fetchone()
    return event if proof is not None and proof['receipt_id'].strip() else None


def _remote_blocked(connection, row):
    return connection.execute('''
        SELECT 1 FROM original_site_deliveries s
        JOIN original_site_bindings b ON b.project_id=s.project_id
        WHERE b.task_id=? AND s.event_id!=? AND (
            s.status='needs_check' OR (s.status='completed' AND (b.account_username!=? OR s.round>=?))
        ) LIMIT 1
    ''', (row['task_id'], row['event_id'], row['account_username'], row['round'])).fetchone() is not None


def enqueue_delivery(connection, project_id, event_id):
    """Attach a real manual delivery inside the transaction that recorded it."""
    binding = connection.execute(
        'SELECT * FROM original_site_active_projects WHERE active_project_id=?', (project_id,)
    ).fetchone()
    if binding is None:
        return
    event = _latest_event(connection, project_id)
    if event is None or event['id'] != event_id or event['kind'] not in ('manual-files', 'manual-zip'):
        return
    round_id = binding['round']
    binding_project_id = binding['project_id']
    blocked = connection.execute('''
        SELECT 1 FROM original_site_deliveries
        WHERE project_id=? AND event_id!=? AND (status='needs_check' OR (round=? AND status='completed'))
    ''', (binding_project_id, event_id, round_id)).fetchone()
    if blocked:
        connection.execute('''
            INSERT OR IGNORE INTO original_site_deliveries(event_id,project_id,title,round,return_revision,status,reason)
            VALUES (?,?,?,?,?,'superseded','原站同轮已确认或上次请求仍待核对。')
        ''', (event_id, binding_project_id, binding['title'], round_id, binding['return_revision']))
        return
    connection.execute('''
        UPDATE original_site_deliveries SET status='superseded',reason=?
        WHERE project_id=? AND event_id!=? AND status='pending'
    ''', (_SUPERSEDED, binding_project_id, event_id))
    connection.execute('''
        INSERT INTO original_site_deliveries(event_id,project_id,title,round,return_revision,status)
        VALUES (?,?,?,?,?,'pending')
        ON CONFLICT(event_id) DO UPDATE SET status='pending',reason=''
        WHERE original_site_deliveries.status='superseded' AND original_site_deliveries.round=excluded.round
    ''', (event_id, binding_project_id, binding['title'], round_id, binding['return_revision']))


def _delivery(row, *, needs_review=False):
    return SiteDelivery(
        row['event_id'], row['event_project_id'], row['account_username'], row['task_id'], row['title'],
        'needs_check' if needs_review else row['status'], row['receipt_id'],
        row['reason'] or (_REVIEW if needs_review else ''), row['claim_token'],
        row['round'], row['claim_revision'],
    )


def _current_local_event(connection, row):
    project_id = row['event_project_id']
    if project_id != row['active_project_id'] or not _editable(connection, project_id):
        return False
    event = _latest_event(connection, project_id)
    return event is not None and event['id'] == row['event_id']


def _approved_revision_is_current(row):
    return not row['approved_revision'] or (
        row['approved_revision'] == row['revision'] and not row['observed_return_revision']
        and row['observed_stage'] in (Stage.READY.value, Stage.WORKING.value)
    )


def _writable(connection, row):
    return (row['available'] and row['round'] == row['current_round']
            and row['title'] == row['observed_title'] and _approved_revision_is_current(row)
            and not _remote_blocked(connection, row))


class OriginalSiteProjects:
    def __init__(self, database, workspaces=None):
        self.db = database
        self.workspaces = workspaces

    @staticmethod
    def _observe(connection, username, task, project_id, *, packet_alias=None):
        previous = connection.execute('''
            SELECT round,return_revision,title,revision,project_id,source_batch_id,available,source_copy_alias FROM original_site_bindings WHERE task_id=? AND account_username=?
        ''', (task.id, username)).fetchone()
        available = task.stage in MATERIAL_PREPARATION_STAGES
        if packet_alias is None:
            # A single-task refresh is not independent batch evidence.
            same = (previous and previous['available'] and previous['title'] == task.title
                    and previous['source_batch_id'] == task.original_batch_id)
            packet_alias = previous['source_copy_alias'] if same else ''
        if not available:
            packet_alias = ''
        if previous and not (available and previous['available'] and previous['project_id'] == project_id
                             and previous['title'] == task.title and previous['revision'] == task.revision
                             and previous['source_batch_id'] == task.original_batch_id):
            connection.execute("UPDATE original_site_bindings SET source_intake_alias='' WHERE account_username=? AND task_id=? AND source_intake_alias!=''",
                               (username, task.id))
        round_id = previous['round'] if previous else 1
        return_revision = previous['return_revision'] if previous else ''
        if task.stage is Stage.RETURNED and task.revision != return_revision:
            completed = connection.execute('''
                SELECT 1 FROM original_site_deliveries s
                JOIN original_site_bindings b ON b.project_id=s.project_id
                WHERE b.task_id=? AND b.account_username=? AND s.round=? AND s.status='completed'
                LIMIT 1
            ''', (task.id, username, round_id)).fetchone()
            known_return = connection.execute('''
                SELECT 1 FROM original_site_deliveries s
                JOIN original_site_bindings b ON b.project_id=s.project_id
                WHERE b.task_id=? AND b.account_username=? AND ? IN (s.claim_revision,s.return_revision) LIMIT 1
            ''', (task.id, username, task.revision)).fetchone()
            if completed and not known_return:
                round_id += 1
            if not known_return:
                return_revision = task.revision
        connection.execute('''
            UPDATE original_site_bindings SET available=0,source_copy_alias='',source_intake_alias=''
            WHERE task_id=? AND account_username!=? AND available=1
        ''', (task.id, username))
        return connection.execute('''
            INSERT INTO original_site_bindings(account_username,task_id,project_id,title,revision,stage,round,
                                               return_revision,available,source_batch_id,source_batch_name,source_urgency,source_copy_alias)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(account_username,task_id) DO UPDATE SET title=excluded.title,revision=excluded.revision,
                stage=excluded.stage,round=excluded.round,return_revision=excluded.return_revision,
                available=excluded.available,source_batch_id=excluded.source_batch_id,
                source_batch_name=excluded.source_batch_name,source_urgency=excluded.source_urgency,
                source_copy_alias=excluded.source_copy_alias
            WHERE (title,revision,stage,round,return_revision,available,source_batch_id,source_batch_name,source_urgency,source_copy_alias) IS NOT
                (excluded.title,excluded.revision,excluded.stage,excluded.round,
                 excluded.return_revision,excluded.available,excluded.source_batch_id,
                 excluded.source_batch_name,excluded.source_urgency,excluded.source_copy_alias)
        ''', (username, task.id, project_id, task.title, task.revision, task.stage.value,
              round_id, return_revision, available, task.original_batch_id, task.original_batch_name,
              task.original_urgency, packet_alias)).rowcount

    def _ensure_workspaces(self, project_ids):
        if self.workspaces is not None:
            for start in range(0, len(project_ids), 500):
                self.workspaces.ensure_projects(project_ids[start:start + 500])

    def _bind_new_tasks(self, connection, existing, observed):
        waiting = {task.id: task for task in observed.values()
                   if task.id not in existing and task.stage in MATERIAL_PREPARATION_STAGES}
        if not waiting:
            return {}
        reassigned = {row['task_id'] for row in connection.execute(
            'SELECT DISTINCT task_id FROM original_site_bindings'
        ) if row['task_id'] in waiting}
        candidates = [(task_id, task.title) for task_id, task in waiting.items() if task_id not in reassigned]
        importing = {task_id for task_id, _ in candidates}
        result = import_site_tasks(connection, candidates, strict_identity=True, other_titles=(
            task.title for task in observed.values()
            if task.id not in importing and task.stage in MATERIAL_PREPARATION_STAGES
        ))
        conflicts = {row['task_id'] for row in result['conflicts']}
        projects = {task_id: project_id for task_id, project_id in source_project_links(connection).items()
                    if task_id in importing and task_id not in conflicts}
        if reassigned:
            created = {task_id: create_site_task_project(connection, task_id, waiting[task_id].title.strip())
                       for task_id in waiting if task_id in reassigned}
            self.db._assign_default_project_type(connection, list(created.values()))
            projects.update(created)
        return projects

    def sync(self, account, tasks):
        username = _account(account)
        if not username:
            return 0
        observed = {}
        for task in tasks:
            _task(account, task)
            if task.id in observed:
                raise ValueError('原站本人待办存在重复任务编号。')
            observed[task.id] = task
        # Use the whole owner-validated packet only for proof, never for intake.
        packet_aliases = original_batch_copy_names(
            dict(id=t.id, name=t.title, title=t.title, available=True,
                 account=username, batch=t.original_batch_id) for t in observed.values()
        )
        changes, missing_workspaces = 0, []
        intake_proofs = packet_aliases
        with self.db.connect() as connection:
            connection.execute('BEGIN IMMEDIATE')
            existing = {row['task_id']: row for row in connection.execute(
                f'''SELECT b.*, o.active_project_id, {SITE_OPERATION_SQL} AS site_clock FROM original_site_bindings b
                   LEFT JOIN original_site_active_projects o ON o.project_id=b.project_id
                   WHERE b.account_username=?''', (username,)
            )}
            for task_id, row in existing.items():
                if task_id not in observed and row['available']:
                    changes += connection.execute(
                        "UPDATE original_site_bindings SET available=0,source_copy_alias='',source_intake_alias='' WHERE project_id=?", (row['project_id'],)
                    ).rowcount
            new_projects = self._bind_new_tasks(connection, existing, observed)
            # A partial batch may reuse previously proved ordinals only when every
            # observed member still has its exact source identity and generation.
            contradicted_batches = set()
            for task in observed.values():
                prior = existing.get(task.id)
                if not (prior and prior['available'] and prior['source_intake_alias']
                        and prior['title'] == task.title and prior['revision'] == task.revision
                        and prior['source_batch_id'] == task.original_batch_id
                        and prior['active_project_id'] == prior['project_id']):
                    contradicted_batches.add(task.original_batch_id)
            for task_id, task in observed.items():
                row = existing.get(task_id)
                project_id = row['project_id'] if row else new_projects.get(task_id)
                if project_id is None:
                    continue
                # A newer, verified active rename keeps the same account/task binding.
                # A renamed completion or reopen still cannot change completion evidence.
                previous = (row['site_clock'] or row['website_observed_at']) if row else ''
                completed = row and (row['website_completed_revision'] or (
                    row['site_clock'] and row['stage'] == Stage.COMPLETED.value))
                active_rename = (row is not None and not completed
                                 and bool(task.website_observed_at)
                                 and task.stage in MATERIAL_PREPARATION_STAGES)
                verified = (task.website_verified_revision == task.revision
                            and (row is None or (row['active_project_id'] is not None
                                                and (row['title'] == task.title or active_rename))))
                if verified and not task.website_observed_at and (
                        task.stage is not Stage.COMPLETED or previous):
                    continue  # Unordered completion cannot replace an ordered website observation.
                if completed and not previous:
                    # Neither a new phase nor an old timestamp can safely anchor an unordered completion.
                    continue
                current = task.website_observed_at
                site_clock = current.startswith(SITE_LOCAL_CLOCK_PREFIX)
                if verified and previous:
                    if site_clock != bool(row['site_clock']):
                        continue  # No reliable order between a site wall clock and UTC.
                    if current < previous or (current == previous and
                            (task.stage.value, task.revision, task.title) != (row['stage'], row['revision'], row['title'])):
                        continue  # A delayed observation cannot invert a newer verified transition.
                if (previous or completed) and not (verified and (
                        task.stage is Stage.COMPLETED or task.stage in MATERIAL_PREPARATION_STAGES)):
                    # An omitted, unchecked or renamed record cannot retract verified completion.
                    continue
                if row and task.stage is Stage.COMPLETED and row['title'] != task.title:
                    continue
                connection.execute('INSERT OR IGNORE INTO site_task_project_links(task_id,project_id) VALUES (?,?)',
                                   (task_id, project_id))
                observed_change = self._observe(connection, username, task, project_id,
                                                packet_alias=packet_aliases.get(task_id, ''))
                intake_alias = intake_proofs.get(task_id, '')
                if not intake_alias and task.original_batch_id and task.original_batch_id not in contradicted_batches:
                    intake_alias = row['source_intake_alias']
                if task.stage not in MATERIAL_PREPARATION_STAGES:
                    intake_alias = ''
                if intake_alias or (row and row['source_intake_alias']):
                    observed_change = max(observed_change, connection.execute(
                        '''UPDATE original_site_bindings SET source_intake_alias=?
                           WHERE account_username=? AND task_id=? AND source_intake_alias!=?''',
                        (intake_alias, username, task_id, intake_alias)).rowcount)
                if verified and site_clock:
                    if current != previous:
                        active_id = row['active_project_id'] if row else project_id
                        connection.execute('''INSERT OR REPLACE INTO original_site_operation_clock
                            (task_id,project_id,active_project_id,account_username,title,revision,stage,round,
                             return_revision,observed_at)
                            SELECT task_id,project_id,?,account_username,title,revision,stage,round,return_revision,?
                            FROM original_site_bindings WHERE project_id=?''', (active_id, current, project_id))
                        observed_change = 1
                elif verified:
                    marker = task.revision if task.stage is Stage.COMPLETED else ''
                    marker_change = connection.execute('''UPDATE original_site_bindings
                        SET website_completed_revision=?, website_observed_at=? WHERE project_id=?
                        AND (website_completed_revision,website_observed_at) IS NOT (?,?)''',
                        (marker, task.website_observed_at, project_id, marker, task.website_observed_at)).rowcount
                    observed_change = max(observed_change, marker_change)
                changes += observed_change
                workspace_id = row['active_project_id'] if row else project_id
                if (self.workspaces is not None and task.stage in MATERIAL_PREPARATION_STAGES
                        and _editable(connection, workspace_id) and not connection.execute(
                            'SELECT 1 FROM project_workspaces WHERE project_id=?', (workspace_id,)
                        ).fetchone()):
                    missing_workspaces.append(workspace_id)
                    if not observed_change:
                        changes += 1
        self._ensure_workspaces(missing_workspaces)
        return changes

    def bind_existing(self, account, task, project_id, *, confirmed=False):
        username = _account(account)
        if confirmed is not True or not username:
            raise ValueError('请确认要关联的原站本人项目。')
        _task(account, task)
        if task.stage not in MATERIAL_PREPARATION_STAGES:
            raise ValueError('该原站项目当前不能关联。')
        with self.db.connect() as connection:
            connection.execute('BEGIN IMMEDIATE')
            self.db._assert_projects_editable(connection, project_id)
            local = connection.execute('SELECT name FROM projects WHERE id=?', (project_id,)).fetchone()
            if not original_site_name_match(local['name'], task.title):
                raise ValueError('本机项目名称须与原站全名一致，或仅有列表编号、末尾版本号差异。')
            if connection.execute('''
                SELECT 1 FROM original_site_bindings b JOIN project_canonical c ON c.project_id=b.project_id
                WHERE c.canonical_id=? OR b.task_id=?
            ''', (project_id, task.id)).fetchone():
                raise ValueError('本地项目或原站编号已有绑定。')
            links = source_project_links(connection)
            if ((task.id in links and links[task.id] != project_id)
                    or any(identifier != task.id and pid == project_id for identifier, pid in links.items())):
                raise ValueError('本地项目或原站编号已有绑定。')
            connection.execute('INSERT OR IGNORE INTO site_task_project_links(task_id,project_id) VALUES (?,?)',
                               (task.id, project_id))
            self._observe(connection, username, task, project_id)
        self._ensure_workspaces([project_id])
        return project_id

    def create_for_selected(self, account, task, *, confirmed=False):
        """Create an independent project after the user confirms the exact upstream task."""
        username = _account(account)
        if confirmed is not True or not username:
            raise ValueError('请确认选中的原站本人任务。')
        _task(account, task)
        if task.stage not in MATERIAL_PREPARATION_STAGES:
            raise ValueError('该原站任务当前不能新建个人项目。')
        with self.db.connect() as connection:
            connection.execute('BEGIN IMMEDIATE')
            existing = connection.execute('''
                SELECT b.project_id,a.active_project_id FROM original_site_bindings b
                LEFT JOIN original_site_active_projects a ON a.project_id=b.project_id
                WHERE b.account_username=? AND b.task_id=?
            ''', (username, task.id)).fetchone()
            if existing:
                project_id = existing['active_project_id']
                if project_id is None:
                    raise ValueError('该编号的本机项目关联需要核对。')
                self.db._assert_projects_editable(connection, project_id)
            else:
                if connection.execute('''
                    SELECT 1 FROM site_task_project_links WHERE task_id=?
                    UNION ALL SELECT 1 FROM original_site_bindings WHERE task_id=? LIMIT 1
                ''', (task.id, task.id)).fetchone():
                    raise ValueError('该编号已有本机项目关联。请先核对并恢复原关联项目，再继续办理。')
                project_id = create_site_task_project(connection, task.id, task.title.strip())
                self.db._assign_default_project_type(connection, [project_id])
                connection.execute('INSERT INTO site_task_project_links(task_id,project_id) VALUES (?,?)',
                                   (task.id, project_id))
            self._observe(connection, username, task, existing['project_id'] if existing else project_id)
        self._ensure_workspaces([project_id])
        return project_id

    def unlinked_tasks(self, account, tasks):
        username = _account(account)
        if not username:
            return ()
        eligible = tuple(task for task in (_task(account, item) for item in tasks)
                         if task.stage in MATERIAL_PREPARATION_STAGES)
        if not eligible:
            return ()
        with self.db.connect() as connection:
            current = {(row['task_id'], row['title'], row['stage'], row['revision'])
                       for row in connection.execute(_AVAILABLE_BINDINGS, (username,))}
        return tuple(task for task in eligible if (task.id, task.title, task.stage.value, task.revision) not in current)

    def binding_for(self, project_id, account=None):
        with self.db.connect() as connection:
            row = connection.execute(
                'SELECT * FROM original_site_active_projects WHERE active_project_id=?', (project_id,)
            ).fetchone()
            if row is None or (account is not None and _account(account) != row['account_username']):
                return None
            return SiteBinding(
                project_id, row['account_username'], row['task_id'], row['title'], Stage(row['stage']),
                row['revision'], bool(row['available'] and _editable(connection, project_id)),
            )

    def binding_for_task(self, account, task):
        username = _account(account)
        if not username or task is None:
            return None
        _task(account, task)
        if task.stage not in MATERIAL_PREPARATION_STAGES:
            return None
        with self.db.connect() as connection:
            row = connection.execute(
                _AVAILABLE_BINDINGS + ' AND b.task_id=? AND b.title=? AND b.stage=? AND b.revision=?',
                (username, task.id, task.title, task.stage.value, task.revision),
            ).fetchone()
            return row['active_project_id'] if row else None

    def pending(self, account):
        username = _account(account)
        if not username:
            return ()
        with self.db.connect() as connection:
            rows = connection.execute(
                _DELIVERY + " WHERE b.account_username=? AND s.status IN ('pending','needs_check') ORDER BY s.event_id",
                (username,),
            ).fetchall()
            return tuple(
                _delivery(row, needs_review=row['status'] == 'pending' and not _writable(connection, row))
                for row in rows if row['status'] == 'needs_check' or _current_local_event(connection, row)
            )

    def delivery_for_event(self, event_id):
        with self.db.connect() as connection:
            row = connection.execute(_DELIVERY + ' WHERE s.event_id=?', (event_id,)).fetchone()
            return _delivery(row) if row else None

    @staticmethod
    def _delivery_to_sync(connection, project_id, account, task):
        from workbox.projects.database import WEBSITE_READY_REVIEW_SQL
        if connection.execute(f'''SELECT 1 FROM projects p JOIN original_site_active_projects o
                ON o.active_project_id=p.id WHERE p.id=? AND ({WEBSITE_READY_REVIEW_SQL})!=0''',
                (project_id,)).fetchone():
            raise ValueError('原站待制作与历史交付不一致，请核对本次任务，不可补发旧材料。')
        username = _account(account)
        if not username:
            raise ValueError('请先登录这是家的材料账号。')
        _task(account, task)
        if task.stage is Stage.RETURNED:
            raise ValueError('原站已退回，请先确认本轮材料。')
        if task.stage not in (Stage.READY, Stage.WORKING):
            raise ValueError('原站任务当前不需要提交，请核对原站状态。')
        binding = connection.execute(
            _AVAILABLE_BINDINGS + ' AND b.active_project_id=? AND b.task_id=? AND b.title=?'
            ' AND b.stage=? AND b.revision=?',
            (username, project_id, task.id, task.title, task.stage.value, task.revision),
        ).fetchone()
        if binding is None:
            raise ValueError('当前项目或原站待办已变化，请刷新后核对关联。')
        if binding['round'] != 1 or binding['return_revision']:
            raise ValueError('原站已有退回记录，请先确认本轮材料。')
        event = _latest_event(connection, project_id)
        if event is None or event['kind'] not in ('manual-files', 'manual-zip'):
            raise ValueError('找不到该项目当前有效的人工交付记录。')
        prior = connection.execute(
            'SELECT status FROM original_site_deliveries WHERE event_id=?', (event['id'],),
        ).fetchone()
        if prior is not None:
            message = {
                'pending': '这笔交付已在同步队列中。',
                'needs_check': '这笔交付已有待核对的原站请求，请先核对回执。',
                'completed': '原站已确认这笔交付。',
                'superseded': '这笔交付已有同步记录，请核对原站状态。',
            }
            raise ValueError(message[prior['status']])
        if _remote_blocked(connection, dict(binding, event_id=event['id'])) or connection.execute('''
            SELECT 1 FROM original_site_deliveries s
            JOIN original_site_bindings b ON b.project_id=s.project_id
            WHERE b.task_id=? AND s.status='pending' LIMIT 1
        ''', (task.id,)).fetchone():
            raise ValueError('此原站任务已有提交或排队记录，请先核对原站结果。')
        return event

    def preview_delivery_sync(self, project_id, account, task):
        """Read the exact existing local delivery available for explicit submission."""
        with self.db.connect() as connection:
            connection.execute('BEGIN')
            event = self._delivery_to_sync(connection, project_id, account, task)
            return SiteDeliverySyncPreview(event['id'], event['occurred_at'])

    def queue_existing_delivery(self, project_id, account, task, *, expected_event_id, confirmed=False):
        """Attach an existing delivery to the ordinary verified submission queue."""
        if confirmed is not True:
            raise ValueError('请先确认补同步的项目和交付记录。')
        with self.db.connect() as connection:
            connection.execute('BEGIN IMMEDIATE')
            event = self._delivery_to_sync(connection, project_id, account, task)
            if type(expected_event_id) is not int or event['id'] != expected_event_id:
                raise ValueError('本机交付记录已变化，请重新核对。')
            enqueue_delivery(connection, project_id, event['id'])
            connection.execute('UPDATE original_site_deliveries SET approved_revision=? WHERE event_id=?',
                               (task.revision, event['id']))
            return _delivery(connection.execute(_DELIVERY + ' WHERE s.event_id=?', (event['id'],)).fetchone())

    def claim(self, event_id, account, current_task):
        username = _account(account)
        if not username or current_task is None:
            return None
        _task(account, current_task)
        if current_task.stage not in MATERIAL_PREPARATION_STAGES:
            return None
        with self.db.connect() as connection:
            connection.execute('BEGIN IMMEDIATE')
            row = connection.execute(_DELIVERY + ' WHERE s.event_id=?', (event_id,)).fetchone()
            if (row is None or row['account_username'] != username or row['task_id'] != current_task.id
                    or row['title'] != current_task.title or row['revision'] != current_task.revision
                    or row['observed_stage'] != current_task.stage.value
                    or row['status'] != 'pending' or not _current_local_event(connection, row)
                    or not _writable(connection, row)):
                return None
            connection.execute('''
                UPDATE original_site_deliveries SET status='needs_check',claim_token=?,claim_revision=?,reason=?
                WHERE event_id=?
            ''', (uuid4().hex, current_task.revision, '原站请求待回执。', event_id))
            return _delivery(connection.execute(_DELIVERY + ' WHERE s.event_id=?', (event_id,)).fetchone())

    def claim_is_current(self, claim, account):
        """Recheck local eligibility before the caller sends a network phase."""
        if not claim.claim_token or claim.account_username != _account(account):
            return False
        with self.db.connect() as connection:
            connection.execute('BEGIN')
            row = connection.execute(_DELIVERY + ' WHERE s.event_id=?', (claim.event_id,)).fetchone()
            return bool(row and row['status'] == 'needs_check' and row['claim_token'] == claim.claim_token
                        and _current_local_event(connection, row) and _writable(connection, row))

    def mark_not_sent(self, claim):
        if not claim.claim_token:
            return False
        with self.db.connect() as connection:
            connection.execute('BEGIN IMMEDIATE')
            row = connection.execute(_DELIVERY + ' WHERE s.event_id=?', (claim.event_id,)).fetchone()
            if row is None or row['status'] != 'needs_check' or row['claim_token'] != claim.claim_token:
                return False
            if _current_local_event(connection, row):
                status, reason = 'pending', ''
            else:
                status, reason = 'superseded', _SUPERSEDED
            changed = connection.execute('''
                UPDATE original_site_deliveries SET status=?, claim_token='',claim_revision='',reason=?
                WHERE event_id=? AND status='needs_check' AND claim_token=?
            ''', (status, reason, claim.event_id, claim.claim_token)).rowcount
            if changed:
                project_id = row['active_project_id']
                latest = _latest_event(connection, project_id)
                if latest and latest['id'] != claim.event_id:
                    enqueue_delivery(connection, project_id, latest['id'])
            return bool(changed)

    def mark_needs_check(self, claim, reason):
        if not claim.claim_token:
            return False
        with self.db.connect() as connection:
            return bool(connection.execute('''
                UPDATE original_site_deliveries SET reason=?
                WHERE event_id=? AND status='needs_check' AND claim_token=?
            ''', (str(reason)[:500] or _REVIEW, claim.event_id, claim.claim_token)).rowcount)

    def record_receipt(self, event_id, *, account_username, task_id, delivery_id):
        if (not isinstance(account_username, str) or not isinstance(delivery_id, str)
                or not delivery_id.strip() or len(delivery_id) > 500):
            return False
        with self.db.connect() as connection:
            connection.execute('BEGIN IMMEDIATE')
            row = connection.execute(_DELIVERY + ' WHERE s.event_id=?', (event_id,)).fetchone()
            if (row is None or row['account_username'] != site_account(account_username)
                    or row['task_id'] != task_id):
                return False
            if row['status'] == 'completed':
                return row['receipt_id'] == delivery_id
            if row['status'] != 'needs_check' and (
                    row['status'] != 'pending' or row['round'] != row['current_round']
                    or not _approved_revision_is_current(row)
                    or not _current_local_event(connection, row) or _remote_blocked(connection, row)):
                return False
            connection.execute('''
                UPDATE original_site_deliveries SET status='completed',claim_token='',receipt_id=?,reason=''
                WHERE event_id=?
            ''', (delivery_id, event_id))
            return True
