"""Single-instance native lifecycle and sequential, cancellable intake jobs."""

from collections import deque
import sqlite3
from pathlib import Path
import weakref

from PySide6.QtCore import QByteArray, QCoreApplication, QEvent, QObject, QPoint, QRect, Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QRegion
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QFrame, QHBoxLayout, QMessageBox, QPlainTextEdit, QSystemTrayIcon, QVBoxLayout
import shiboken6

from workbox.storage.ordinal_intake import needs_numeric_check
from workbox.desktop.compact_ui import CompactPanel, zip_delivery_hint
from workbox.desktop.floating import FloatingBall, decode_mime
from workbox.desktop.floating_settings import DEFAULT_FLOATING_SIZE, validate_floating_size
from workbox.desktop.project_delivery_choice import resolve_board_delivery
from workbox.desktop.ui import FileJob, app_icon, label
from workbox.desktop.ui_components import button
from workbox.storage.native_files import plain_path
from workbox.desktop.theme import apply_to
from workbox.desktop.dialog_lifecycle import transient_dialog
from workbox.desktop.window_environment import DesktopEnvironmentWatcher
from workbox.desktop.global_shortcut import GlobalShortcut
from workbox.desktop.data_session import DesktopDataSession

STORAGE_RECOVERY_NOTICE = ('项目目录或文档版本需要恢复，收录与修改已暂停。\n'
                           '未开始的任务已取消；请保留现场并检查恢复记录。')
BULK_DELIVERY_CANCELLED = '已取消批量交付，所选项目的交付状态未变更。'


def screen_for_rect(rect):
    screens = QApplication.screens()
    # Retain the screen containing most of the window, including negative origins.
    def score(screen):
        area = screen.availableGeometry()
        overlap = area.intersected(rect)
        distance = (area.center() - rect.center()).manhattanLength()
        return overlap.width() * overlap.height() if not overlap.isEmpty() else 0, -distance
    return max(screens, key=score)


def clamp_position(position, size):
    point = QPoint(*position)
    screen = screen_for_rect(QRect(point, size))
    area = screen.availableGeometry().adjusted(6, 6, -6, -6)
    return QPoint(max(area.left(), min(point.x(), area.right()-size.width()+1)),
                  max(area.top(), min(point.y(), area.bottom()-size.height()+1)))


class FeedbackBubble(QFrame):
    open_requested = Signal()
    cancel_requested = Signal()

    def __init__(self):
        super().__init__(None, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint)
        self.setWindowTitle('WorkBox 收件反馈')
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.navigation_target = None
        self._notice_kind = None
        apply_to(self, 'feedback')
        self.setFixedWidth(318)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        self.text = label('', 'title', True)
        layout.addWidget(self.text)
        row = QHBoxLayout()
        view = button('查看')
        close = button('收起')
        self.cancel = button('取消处理')
        view.clicked.connect(self.open_requested)
        self.cancel.clicked.connect(self.cancel_requested)
        close.clicked.connect(self.hide)
        row.addWidget(view)
        row.addWidget(self.cancel)
        row.addWidget(close)
        layout.addLayout(row)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.hide)

    def show_message(self, text, orb, busy=False, *, target=None, kind='persistent'):
        self.navigation_target = target
        self._notice_kind = kind
        self.text.setText(text[:260])
        self.text.setToolTip(text)
        self.cancel.setVisible(busy)
        self.adjustSize()
        area = orb.screen().availableGeometry()
        x = orb.x()-self.width()-10 if orb.x() > area.center().x() else orb.x()+orb.width()+10
        self.move(clamp_position([x, orb.y()], self.size()))
        self.show()
        if busy:
            self.timer.stop()
        else:
            self.timer.start(6000)

    def clear_notice(self, kind):
        if self._notice_kind == kind:
            self._notice_kind = None
            self.navigation_target = None
            self.timer.stop()
            self.hide()


class FloatingController(QObject):
    exit_requested = Signal()

    def __init__(self, service, *, tray_enabled=True, project_board_default=False, data_session=None):
        super().__init__()
        self.service = service
        self.tray_enabled = tray_enabled
        self.project_board_default = project_board_default
        self.orb = self.panel = self.bubble = self.tray = self.server = None
        self.personal_site = None
        self.worker = None
        self.queue = deque()
        self._delivery_jobs = {}
        self._delivery_failures = {}
        self.errors = []
        self.closed = False
        self.quitting = False
        if data_session is not None and (data_session.path != service.db.path or not data_session.lock.isLocked()):
            raise ValueError('无法接管未持有或属于其他数据库的 WorkBox 会话锁。')
        self._data_session = data_session if data_session is not None else DesktopDataSession(service.db.path)
        self.owns_lock = data_session is not None
        self._startup_ready = False
        self.silent_current = False
        self.background_mode = False
        self.choosing_intake = False
        self.choosing_pending_export = False
        self.storage_blocked = False
        self.update_dialog = None
        self.pending_update = None
        self.update_backup = None
        self._page_wait_scheduled = False
        self._panel_placed = False
        self.shortcut = GlobalShortcut(self)
        self.shortcut.activated.connect(self.toggle_panel)
        self.environment = DesktopEnvironmentWatcher(self)
        self.environment.display_changed.connect(self._recover_desktop)
        self.environment.tray_lost.connect(self._recover_tray_entry)
        self.monitor_timer = QTimer(self)
        self.monitor_timer.setInterval(2000)
        self.monitor_timer.timeout.connect(lambda: self.check_archives(silent=True))
        self.lock = self._data_session.lock
        self.server_name = self._data_session.server_name

    @property
    def busy(self):
        return (self.choosing_intake or self.choosing_pending_export or self.worker is not None
                or bool(self.queue) or self._page_busy())

    def _business_pages(self):
        return [page for name in ('archive_classification_page', 'today_dialog')
                if (page := getattr(self.panel, name, None)) is not None]

    def _page_busy(self):
        return any(getattr(page, 'business_busy', getattr(page, 'worker', None) is not None)
                   for page in self._business_pages())

    @property
    def foreground_busy(self):
        # 监视仍占用同一个串行任务槽，但不能每两秒禁用界面。
        return (self.storage_blocked or self.choosing_intake or self.choosing_pending_export
                or (self.worker is not None and not self.silent_current)
                or any(not item[2] for item in self.queue))

    def _sync_panel_busy(self):
        busy = self.foreground_busy
        pending = frozenset(pid for ids in self._delivery_jobs.values() for pid in ids)
        self.panel.set_delivery_queue_state(self._can_queue_delivery(), pending,
                                            tuple(self._delivery_failures.values()))
        if self.panel.busy != busy:
            self.panel.set_busy(busy)
        for page in self._business_pages():
            if hasattr(page, 'set_busy'):
                page.set_busy(busy)

    def _sync_storage_blocked(self):
        previous = self.storage_blocked
        self.storage_blocked = self.service.storage_blocked
        if self.storage_blocked:
            self.monitor_timer.stop()
            # 恢复阻断时连静默扫描也要取消，不能沿用“仅取消排队导出”的特例。
            self.cancel_jobs(shutting_down=True)
        elif previous and not self.closed and not self.quitting:
            self.monitor_timer.start()
        if self.panel is not None:
            if self.storage_blocked or previous:
                self.panel.show_notice(STORAGE_RECOVERY_NOTICE if self.storage_blocked else '', kind='storage-blocked')
            self._sync_panel_busy()
        return self.storage_blocked

    def start(self, *, setup_callback=None, show_panel_on_start=False):
        if not self.owns_lock:
            if not self._data_session.try_acquire(activate_existing=True):
                return False
            self.owns_lock = True
        try:
            self.server = self._data_session.listen()
        except OSError:
            self._data_session.release()
            self.owns_lock = False
            raise
        self.server.setParent(self)
        self.server.newConnection.connect(self._activate)
        # 目录恢复必须在单实例锁之后，避免第二次启动回滚正在执行的变更。
        recovery_errors = self.service.recover_project_changes()
        self.storage_blocked = self.service.storage_blocked
        # 持有单实例锁后才打开首次向导；此时没有收件入口或监视任务。
        needs_setup = setup_callback is not None and self.service.workspaces.setup_required()
        if needs_setup:
            if not setup_callback():
                self.shutdown()
                return False
            if self.service.workspaces.setup_required():
                raise ValueError('首次设置尚未保存，未启动收件与归档。')
        self.orb = FloatingBall()
        try:
            saved_size = validate_floating_size(self.service.get_setting('orb_size', DEFAULT_FLOATING_SIZE))
        except (TypeError, ValueError):
            saved_size = DEFAULT_FLOATING_SIZE
        self.orb.set_orb_size(saved_size)
        self.panel = CompactPanel(self.service, project_board_default=self.project_board_default)
        self.panel.team_workspace_opened.connect(self._connect_personal_site)
        self.panel.window_shortcut = self.shortcut
        self._panel_minimum = self.panel.minimumSize()
        self.panel.installEventFilter(self)
        self.bubble = FeedbackBubble()
        if recovery_errors and not self.storage_blocked:
            self.panel.show_notice('项目目录需要恢复，相关写操作已暂停。请保留文件并检查恢复记录。')
        self.orb.intake.connect(self.receive)
        self.panel.intake.connect(self.receive)
        self.panel.classification_requested.connect(self.panel.show_archive_classification)
        self.panel.pending_export_requested.connect(self.export_pending_projects)
        self.panel.project_table_export_requested.connect(self.export_project_table)
        self.panel.personal_project_sync_requested.connect(self.sync_personal_projects)
        self.orb.open_requested.connect(self.show_panel)
        self.bubble.open_requested.connect(self.show_feedback)
        for signal in (self.orb.paste_requested, self.panel.paste_requested):
            signal.connect(self.paste)
        for signal in (self.orb.files_requested, self.panel.files_requested):
            signal.connect(self.choose_files)
        for signal in (self.orb.quit_requested, self.panel.quit_requested):
            signal.connect(self.request_quit)
        self.panel.update_requested.connect(self.show_updates)
        for signal in (self.orb.background_requested, self.panel.background_requested):
            signal.connect(self.run_in_background)
        self.orb.folder_requested.connect(lambda: self.open_folder(self.service.workspaces.settings()['archive_root']))
        self.panel.folder_requested.connect(self.open_folder)
        self.panel.cancel_requested.connect(self.cancel_jobs)
        self.panel.data_changed.connect(self.refresh)
        self.bubble.cancel_requested.connect(self.cancel_jobs)
        self.orb.position_changed.connect(self.save_position)
        self.orb.size_requested.connect(self.change_orb_size)
        self.orb.hint_changed.connect(self.drop_hint)
        self.panel.state_requested.connect(lambda pid, state: self.enqueue('状态已更新', lambda **_: self.service.set_status(pid, state)))
        self.panel.urgent_requested.connect(lambda pid, urgent: self.enqueue('加急标记已更新', lambda **_: self.service.set_urgent(pid, urgent)))
        self.panel.rename_requested.connect(lambda pid, name: self.enqueue('项目名称已更新', lambda **_: self.service.rename_project(pid, name)))
        self.panel.project_change_preview_requested.connect(self.preview_project_change)
        self.panel.project_change_requested.connect(self.apply_project_change)
        self.panel.bulk_requested.connect(self.update_projects)
        self.panel.copied_pending_projects.connect(self.start_copied_projects)
        self.panel.bulk_delivery_requested.connect(self.deliver_projects)
        self.panel.delete_requested.connect(lambda pid: self.set_project_deleted(pid, True))
        self.panel.bulk_delete_requested.connect(self.delete_projects)
        self.panel.restore_deleted_requested.connect(lambda pid: self.set_project_deleted(pid, False))
        self.panel.workspace_requested.connect(self.open_workspace)
        self.panel.scan_requested.connect(lambda: self.check_archives(silent=False))
        self.panel.approve_requested.connect(lambda zid: self.enqueue('已标记为可用版本', lambda **_: self.service.snapshots.approve_version(zid)))
        self.panel.bundle_requested.connect(lambda zid, batch: self.enqueue('核对包内项目', lambda **kw: self.service.snapshots.recognize_bundle(zid, batch_id=batch, **kw)))
        self.panel.delivery_requested.connect(self.deliver_project)
        self.panel.board_delivery_requested.connect(self.deliver_board_project)
        self.panel.empty_delivery_requested.connect(self.deliver_empty_project)
        self.panel.board_file_drag_requested.connect(self.drag_project_file)
        self.panel.delivery_linkage_save_requested.connect(self.save_delivery_linkage)
        self.panel.delivery_linkage_retry_requested.connect(self.retry_delivery_linkage)
        self.panel.site_delivery_sync_requested.connect(self.request_site_delivery_sync)
        self.panel.copy_release_requested.connect(self.preview_copy_release)
        self.panel.copy_restore_requested.connect(self.restore_copy_release)
        self.panel.site_start_sync_requested.connect(self.request_site_start_sync)
        self.panel.history_archive_requested.connect(lambda pid, fid: self.enqueue(
            '移入历史文稿',
            lambda **kw: self.service.archive_work_file(pid, fid, confirmed=True, **kw)))
        self.panel.link_requested.connect(lambda zid, pid: self.enqueue('关联交付包', lambda **_: self._link_zip(zid, pid)))
        available = QApplication.primaryScreen().availableGeometry()
        saved = self.service.get_setting('orb_position', [available.right()-100, available.center().y()])
        self.orb.move(clamp_position(saved, self.orb.size()))
        self._restore_panel_geometry()
        team_idle = self.panel.restore_team_start_page() is False
        self.orb.show()
        # CompactPanel already populated its views during construction.
        self._sync_storage_blocked()
        self.orb.set_summary(self.service.db.count_pending_projects())
        # 即使外壳暂未就绪也注册图标；Qt 会在托盘恢复可用时自动添加。
        if self.tray_enabled:
            self.tray = QSystemTrayIcon(app_icon(), self)
            self.tray.setToolTip('WorkBox 工作箱 · 收项目建目录，ZIP 保留原件自动归档')
            self.tray.setContextMenu(self.orb.context_menu())
            self.tray.activated.connect(lambda reason: self.show_panel() if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick) else None)
            self.tray.show()
        self.environment.start()
        with self.service.db.connect() as connection:
            pending = connection.execute("SELECT COUNT(*) FROM managed_transfers WHERE state!='complete'").fetchone()[0]
        if pending:
            self.enqueue('检查上次归档结果', lambda **_: self.service.archive.recover())
        self._sync_storage_blocked()
        if not self.storage_blocked:
            self.monitor_timer.start()
        saved_shortcut = self.service.get_setting('window_shortcut', '')
        if saved_shortcut:
            try:
                self.shortcut.apply(saved_shortcut)
            except (ValueError, OSError) as error:
                self.notify('快捷键未启用：' + str(error))
        self._startup_ready = True
        activated = self._activate()
        if show_panel_on_start and not activated:
            # Only this same synchronous startup may reuse the constructor's
            # successful read. Keep every later user/IPC opening on show_panel.
            if (not needs_setup and not recovery_errors and not pending and team_idle
                    and not self.storage_blocked and not self.busy
                    and self.panel.can_reuse_initial_read()):
                self._show_panel(reuse_initial_read=True)
            else:
                self.show_panel()
        return True

    def check_archives(self, *, silent=True):
        if self.closed or self.quitting:
            return
        if self._sync_storage_blocked() or self.busy or QApplication.activeModalWidget() is not None:
            return
        self.enqueue('检查 ZIP 归档', self.service.scan_archives, silent=silent)

    def open_workspace(self, project_id):
        def operation(**_):
            rows = self.service.ensure_workspaces(project_id)
            return {'open_folder': next(row['path'] for row in rows if row['project_id'] == project_id)}
        project = self.service.get_project(project_id)
        if project.get('workspace') and Path(project['workspace']['path']).is_dir():
            self.open_folder(project['workspace']['path'])
        elif project.get('archived_at'):
            self.notify('此项目已归档且工作目录不存在，请先恢复项目或检查目录位置。')
        elif not self.foreground_busy:
            self.enqueue('创建项目工作目录', operation)
        else:
            self.notify('正在处理文件，工作目录尚未就绪，请稍后再试。')

    def _activate(self):
        if self.closed or self.quitting:
            return
        # A queued startup activation may raise the existing first-run dialog,
        # but cannot open the project panel before startup has completed.
        if not self._startup_ready and QApplication.activeModalWidget() is None:
            return
        raised = False
        while self.server.hasPendingConnections():
            socket = self.server.nextPendingConnection()
            socket.readyRead.connect(lambda s=socket: s.readAll())
            socket.disconnected.connect(socket.deleteLater)
            raised = self.show_panel() or raised
        return raised

    def refresh(self, *, project_only=False):
        if self.panel is None or self.closed:
            return
        self._sync_storage_blocked()
        if project_only:
            self.panel._refresh_project_filters()
        else:
            self.panel.refresh()
        self.orb.set_summary(self.service.db.count_pending_projects())
        self._sync_panel_busy()

    def update_projects(self, project_ids, options):
        if self.foreground_busy:
            return
        ids, changes = list(project_ids), dict(options)
        if 'status' in changes:
            changes.setdefault('confirmed_delivered_ids', ())
            self.enqueue(
                f'正在更新 {len(ids)} 个项目',
                lambda **_: self.service.bulk_update_projects(ids, **changes),
                on_complete=lambda worker: self._complete_bulk_status(worker, len(ids), changes['status']),
                on_cancel=lambda: self.notify('已取消批量状态更新。'),
            )
            return
        operation = '已归档' if changes.get('archived') else ('已恢复' if changes.get('archived') is False else '已更新')
        self.enqueue(f'{operation} {len(ids)} 个项目', lambda **_: self.service.bulk_update_projects(ids, **changes))

    def _complete_bulk_status(self, worker, count, status):
        if self.quitting:
            return
        if worker.cancelled:
            self.notify('已取消批量状态更新。')
            return
        self.refresh(project_only=True)
        if worker.error:
            self.notify('批量状态未更新。' + worker.error)
        else:
            self.notify(f'已将 {count} 个项目设为「{status}」。', kind='page-success')

    def start_copied_projects(self, project_ids):
        ids = tuple(project_ids)

        def complete(worker):
            if self.closed or self.quitting or worker.cancelled:
                return
            if worker.error:
                self.notify('已复制名称，但未能更新本机状态。' + worker.error)
            elif worker.result:
                self.refresh(project_only=True)
                self.notify(f'已复制名称，{len(worker.result)} 项在本机标为开发中。', kind='page-success')
                if self.personal_site is not None:
                    self.personal_site.queue_copied_starts(worker.result)
                else:
                    self.notify('本机已开工，网页未同步。请先连接这是家的材料账号。')

        queued = self.enqueue('更新所复制项目的状态', lambda **_: self.service.db.start_copied_projects(ids),
                              silent=True, on_complete=complete)
        if not queued and not self.closed and not self.quitting:
            self.notify('已复制名称，但未更新本机状态。请解除当前阻塞后重新复制。')

    def _connect_personal_site(self, site):
        from workbox.desktop.personal_site_workspace import PersonalSiteWorkspace
        self.personal_site = PersonalSiteWorkspace(self, site)

    def preview_copy_release(self,pid):
        if self.foreground_busy or self.closed or self.quitting:
            return
        def show(worker):
            if worker.error or worker.cancelled or self.closed or self.quitting:
                if worker.error:
                    self.notify(worker.error)
                return
            plan=worker.result
            if not plan.items:
                self.notify(plan.reason or '没有符合条件的受管工作副本，未回收。')
                return
            text=(f'项目 #{pid} · 交付事件 #{plan.event_id}\n'
                  f'可回收 {len(plan.items)} 个受管工作副本，逻辑大小 {plan.logical_bytes:,} 字节。'
                  f'保留 {plan.retained} 项。外部原件和交付归档均不改动。\n\n'
                  '可在项目菜单恢复，不覆盖同名新稿。要回收这些工作副本吗？')
            with transient_dialog(QMessageBox(QMessageBox.Question,'工作副本回收预览',text,
                                              QMessageBox.Yes|QMessageBox.No,self.panel)) as dialog:
                dialog.setTextFormat(Qt.PlainText)
                dialog.setDetailedText('\n'.join(f'{name}  ({size:,} 字节)' for _,name,size,_ in plan.items))
                dialog.button(QMessageBox.Yes).setText('仅回收已核验副本')
                dialog.setDefaultButton(QMessageBox.No)
                if dialog.exec()!=QMessageBox.Yes:
                    return
            self.enqueue('复核并回收受管工作副本',lambda cancel_event=None,**_:
                self.service.release_working_copies(plan,confirmed=True,cancel_event=cancel_event),
                on_complete=self._copy_release_done)
        self.enqueue('只读核对原件、受管副本与交付归档',lambda cancel_event=None,**_:
            self.service.preview_working_copy_release(pid,cancel_event=cancel_event),on_complete=show)

    def restore_copy_release(self,pid,event_id):
        if self.foreground_busy or self.closed or self.quitting:
            return
        if QMessageBox.question(self.panel,'恢复工作副本',f'从交付事件 #{event_id} 恢复到项目 #{pid} 的原工作目录？'
                '不替换任何同名新文件。',QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:
            return
        self.enqueue('核验归档并恢复工作副本',lambda cancel_event=None,**_:
            self.service.restore_working_copies(pid,event_id=event_id,confirmed=True,cancel_event=cancel_event),
            on_complete=self._copy_release_done)

    def _copy_release_done(self,worker):
        self.refresh()
        if worker.error or worker.cancelled:
            self.notify('操作已停止；已完成部分保留，请在项目菜单核对或恢复。'+str(worker.error or ''))
        elif 'released' in worker.result:
            self.notify(f'已回收 {worker.result["released"]} 个已核验的工作副本；原件和交付归档保留。')
        else:
            self.notify(f'已核对/恢复 {worker.result["restored"]} 个工作副本。')

    def request_site_delivery_sync(self, project_id, task_id):
        if self.foreground_busy or self.closed or self.quitting:
            return
        self.panel.activate_personal_site_workspace()
        if self.personal_site is not None and self.personal_site.site.current_personal_snapshot() is not None:
            self.personal_site.request_delivery_sync(project_id, task_id)
            return
        self.panel.open_team_delivery()
        self.notify('请在团队交件登录「这是家」材料账号并刷新任务，再对该项目补同步。')

    def request_site_start_sync(self, project_id):
        if self.closed or self.quitting:
            return
        self.panel.activate_personal_site_workspace()
        if self.personal_site is not None and self.personal_site.site.current_personal_snapshot() is not None:
            self.personal_site.queue_copied_starts((project_id,))
            return
        self.panel.open_team_delivery()
        self.notify('请登录这是家材料账号并刷新，再使用「补同步开工到这是家」。')

    def _can_queue_delivery(self):
        if (self.closed or self.quitting or self.storage_blocked or self.choosing_intake
                or self.choosing_pending_export or self._page_busy()):
            return False
        if self.worker and not self.silent_current and self.worker.operation not in self._delivery_jobs:
            return False
        return all(silent or operation in self._delivery_jobs
                   for _, operation, silent, _, _ in self.queue)

    def _queue_delivery(self, ids, caption, operation, complete, cancel_notice):
        pending = {pid for projects in self._delivery_jobs.values() for pid in projects}
        if not ids or not self._can_queue_delivery():
            return
        if pending.intersection(ids):
            self.notify('所选项目中已有交付进行中或排队，请勿重复提交。')
            return
        rows = self.panel._project_rows
        names = {pid: rows.get(pid, {}).get('name') or f'项目 #{pid}' for pid in ids}
        self._delivery_jobs[operation] = ids

        def cancelled():
            self._delivery_jobs.pop(operation, None)
            self.notify(cancel_notice)

        def finished(worker):
            self._delivery_jobs.pop(operation, None)
            for pid, name in names.items():
                if worker.error:
                    self._delivery_failures[pid] = f'{name}：{worker.error}'
                elif not worker.cancelled:
                    self._delivery_failures.pop(pid, None)
            self._sync_panel_busy()
            complete(worker)

        if not self.enqueue(caption, operation, on_cancel=cancelled, on_complete=finished):
            self._delivery_jobs.pop(operation, None)
            self._sync_panel_busy()

    def deliver_projects(self, project_ids):
        ids = tuple(dict.fromkeys(project_ids))

        def confirm(**kwargs):
            result = self.service.confirm_project_deliveries(ids, confirmed=True, **kwargs)
            event_results = ((pid, {'event_id': eid}) for pid, eid in
                             zip(result['project_ids'], result['event_ids'], strict=True))
            return self._with_linkage_plan(result, event_results)

        self._queue_delivery(
            ids,
            f'正在归档并核对 {len(ids)} 个项目',
            confirm,
            self._complete_bulk_delivery,
            BULK_DELIVERY_CANCELLED,
        )

    def deliver_project(self, project_id, zip_id):
        self._deliver_project(project_id, lambda: zip_id)

    def deliver_board_project(self, project_id):
        def source():
            project = self.service.get_project(project_id)
            if (project.get('status') != '待交付' or
                    any(project.get(key) for key in ('archived_at', 'deleted_at', 'merged_into_id', 'block_reason'))):
                raise ValueError('项目已不在待交付状态，不能重复交付。')
            return resolve_board_delivery(self.service, project_id)
        self._deliver_project(project_id, source)

    def deliver_empty_project(self, project_id):
        def confirm(cancel_event=None, **_):
            if cancel_event is not None and cancel_event.is_set():
                from concurrent.futures import CancelledError
                raise CancelledError()
            return self.service.confirm_empty_delivery(project_id, confirmed=True)

        def complete(worker):
            self._refresh_after_delivery()
            if worker.cancelled:
                self.notify('已取消无文件交付。')
            elif worker.error:
                self.notify('确认无文件交付失败：' + worker.error, kind='delivery-error')
            else:
                self.notify('已在本机确认交付，没有提交到网页。')

        self._queue_delivery((project_id,), '正在确认无文件交付', confirm, complete, '已取消无文件交付。')

    def _deliver_project(self, project_id, source):
        def confirm(**kwargs):
            result = self.service.confirm_delivery(project_id, source(), confirmed=True, **kwargs)
            return self._with_linkage_plan(result, ((project_id, result),))

        self._queue_delivery(
            (project_id,),
            '正在确认交付',
            confirm,
            self._complete_project_delivery,
            '已取消确认交付。',
        )

    def drag_project_file(self, project_id, source):
        from workbox.desktop.project_file_drag import drag_project_file

        try:
            drag_project_file(self.service, project_id, source)
        except (OSError, RuntimeError, sqlite3.Error, ValueError) as error:
            self.panel.show_notice(str(error))

    def save_delivery_linkage(self, server, wechat):
        page = self.panel.delivery_linkage_page
        def done(worker):
            if worker.cancelled:
                page.show_result('已取消保存。')
            elif worker.error:
                page.show_result('保存交付联动失败。' + worker.error)
            else:
                page.show_result('已保存。', reload=True)
        if not self.enqueue('保存交付联动', lambda **_: self.service.delivery_linkage.configure(server, wechat),
                            silent=True, on_complete=done,
                            on_cancel=lambda: page.show_result('已取消保存。')):
            page.show_result('当前无法保存。')

    @staticmethod
    def _linkage_message(results):
        names = {'server': '服务器目录', 'wechat': '微信待发送目录'}
        outcomes = {'completed': '已复制', 'failed': '复制失败', 'cancelled': '已取消'}
        messages = [f"{names[row['target']]}{outcomes[row['status']]}" for row in results]
        if any(row['status'] != 'completed' for row in results):
            messages.append('可在「高级设置 → 交付联动」重试')
        return '。'.join(messages) + '。'

    def retry_delivery_linkage(self, event_id, target):
        page = self.panel.delivery_linkage_page
        def done(worker):
            if worker.cancelled:
                page.show_result('已取消复制。', reload=True)
            elif worker.error:
                page.show_result('复制失败。' + worker.error, reload=True)
            else:
                page.show_result(self._linkage_message([worker.result]), reload=True)
        if not self.enqueue('重试交付联动', lambda **kw: self.service.delivery_linkage.retry(event_id, target, **kw),
                            on_complete=done, on_cancel=lambda: page.show_result('已取消复制。', reload=True)):
            page.show_result('当前无法重试。')

    def _with_linkage_plan(self, result, deliveries):
        jobs, errors = [], []
        for project_id, delivery in deliveries:
            try:
                jobs.extend(self.service.delivery_linkage.plan_delivery(project_id, delivery))
            except (OSError, sqlite3.Error, ValueError) as error:
                errors.append(f'项目 #{project_id} 的交付联动记录失败。{error}')
        return dict(result, linkage_jobs=jobs, linkage_errors=errors)

    def _start_delivery_linkage(self, worker):
        if self.quitting:
            return
        jobs = worker.result.get('linkage_jobs')
        errors = worker.result.get('linkage_errors') or []
        if errors:
            self.notify('本机已交付。\n' + '\n'.join(errors), kind='delivery-error')
        if not jobs:
            return

        def cancelled():
            if not self.quitting:
                self.notify('本机已交付，复制已取消。可在「交付联动」重试。')

        if worker.cancel_event.is_set():
            cancelled()
            return

        def copy(**kwargs):
            return [self.service.delivery_linkage.retry(row['event_id'], row['target'], **kwargs) for row in jobs]

        def done(worker):
            self._delivery_jobs.pop(copy, None)
            self._sync_panel_busy()
            if self.quitting:
                return
            if page := self.panel.delivery_linkage_page:
                page.load()
            if worker.cancelled:
                cancelled()
            elif worker.error:
                self.notify('本机已交付，交付联动失败。' + worker.error)
            else:
                message = self._linkage_message(worker.result)
                self.notify(message + ('\n' + '\n'.join(errors) if errors else ''),
                            kind='delivery-error' if errors else 'persistent')

        def cancel_copy():
            self._delivery_jobs.pop(copy, None)
            cancelled()

        self._delivery_jobs[copy] = ()
        if not self.enqueue('本机已交付，正在复制交付文件', copy, on_complete=done, on_cancel=cancel_copy):
            self._delivery_jobs.pop(copy, None)

    def _wake_confirmed_site_delivery(self):
        self.panel.activate_personal_site_workspace()
        if self.personal_site is not None:
            self.personal_site.wake()

    def _refresh_after_delivery(self):
        if self.panel.tabs.currentIndex() == 0:
            # Refresh the visible project view and today count now; reload ZIPs when opened.
            self.panel._zip_scope = None
            self.refresh(project_only=True)
            self.panel.refresh_today_count()
        else:
            self.refresh()

    def _complete_project_delivery(self, worker):
        self._refresh_after_delivery()
        if worker.cancelled:
            self.notify('已取消确认交付。')
            return
        if worker.error:
            self.notify('确认交付失败：' + worker.error, kind='delivery-error')
            return
        result = worker.result
        self._wake_confirmed_site_delivery()
        if 'archive' not in result:
            self.notify('已确认交付。')
            self._start_delivery_linkage(worker)
            return
        event = next(
            (row for row in self.service.db.delivery_events_for_project(result['project']['id'])
             if row['id'] == result['event_id']),
            None,
        )
        if event and not event.get('included_in_workload', True):
            counting = '该项目不计入个人工作量，交付记录已保留。'
        elif event and event['counted']:
            counting = '本次首次交付已计入今日统计。'
        elif event and event['counting_role'] == 'repeat':
            counting = '本次为补交，不增加今日首次交付数。'
        else:
            counting = '交付记录已保存。'
        self.notify(
            '项目工作文件已按原名归档，已设为已交付。' + counting + '\n' + result['archive']['path'],
            target=self._result_target(result),
        )
        self._start_delivery_linkage(worker)

    def _complete_bulk_delivery(self, worker):
        self._refresh_after_delivery()
        if worker.cancelled:
            self.notify(BULK_DELIVERY_CANCELLED)
        elif worker.error:
            self.notify('批量交付未完成。\n' + worker.error)
        else:
            ids = worker.result['project_ids']
            self.notify(f'已归档并确认交付 {len(ids)} 个项目。', kind='page-success')
            self._wake_confirmed_site_delivery()
            self._start_delivery_linkage(worker)

    def set_project_deleted(self, project_id, deleted):
        if self.foreground_busy:
            return
        def change(**_):
            result = self.service.delete_project(project_id, confirmed=True) if deleted else self.service.restore_deleted_project(project_id)
            return {'project_lifecycle': result}
        self.enqueue('正在删除项目' if deleted else '正在恢复项目', change)

    def delete_projects(self, project_ids):
        if not self.foreground_busy:
            ids = tuple(project_ids)
            self.enqueue(f'正在删除 {len(ids)} 个项目',
                         lambda **_: self.service.delete_projects(ids, confirmed=True))

    def _restore_panel_geometry(self):
        saved = self.service.get_setting('manager_window_state')
        if isinstance(saved, str) and len(saved) <= 4096:
            try:
                self._panel_placed = self.panel.restoreGeometry(QByteArray(bytes.fromhex(saved)))
            except ValueError:
                pass
        if not self._panel_placed:
            geometry = self.service.get_setting('manager_geometry')
            if (isinstance(geometry, list) and len(geometry) == 4
                    and all(type(value) is int and abs(value) < 100000 for value in geometry)
                    and geometry[2] > 0 and geometry[3] > 0):
                self.panel.setGeometry(QRect(*geometry))
                self._panel_placed = True

    def _save_panel_geometry(self):
        if self.closed or not self.owns_lock or not self._panel_placed:
            return
        geometry = self.panel.normalGeometry()
        if not geometry.isValid():
            geometry = self.panel.geometry()
        self.service.set_setting('manager_geometry', [geometry.x(), geometry.y(), geometry.width(), geometry.height()])
        self.service.set_setting('manager_window_state', bytes(self.panel.saveGeometry()).hex())

    def eventFilter(self, watched, event):
        if watched is self.panel and event.type() == QEvent.Close:
            self._save_panel_geometry()
        return super().eventFilter(watched, event)

    @staticmethod
    def _raise_window(window):
        # Clearing only minimized preserves a maximized window's normal geometry.
        if window.isMinimized():
            window.setWindowState(window.windowState() & ~Qt.WindowMinimized)
        window.show()
        window.raise_()
        window.activateWindow()

    def _constrain_panel(self, screen=None):
        if self.panel.isMaximized() or self.panel.isFullScreen():
            return  # Qt owns maximized geometry and restores it on screen removal.
        frame = self.panel.frameGeometry()
        area = (screen or screen_for_rect(frame)).availableGeometry().adjusted(6, 6, -6, -6)
        border_width = max(0, frame.width() - self.panel.width())
        border_height = max(0, frame.height() - self.panel.height())
        width, height = max(1, area.width() - border_width), max(1, area.height() - border_height)
        self.panel.setMinimumSize(min(self._panel_minimum.width(), width), min(self._panel_minimum.height(), height))
        if screen is None:
            available = QRegion()
            for display in QApplication.screens():
                available = available.united(QRegion(display.availableGeometry()))
            # A user may deliberately span adjacent monitors or touch a screen edge.
            if QRegion(self.panel.frameGeometry()).subtracted(available).isEmpty():
                return
        if self.panel.width() > width or self.panel.height() > height:
            self.panel.resize(min(self.panel.width(), width), min(self.panel.height(), height))
        frame = self.panel.frameGeometry()
        position = QPoint(max(area.left(), min(frame.x(), area.right() - frame.width() + 1)),
                          max(area.top(), min(frame.y(), area.bottom() - frame.height() + 1)))
        if position != frame.topLeft():
            self.panel.move(position)

    def _recover_desktop(self):
        if self.closed or self.quitting or self.orb is None:
            return
        self.save_position([self.orb.x(), self.orb.y()])
        if self._panel_placed:
            self._constrain_panel()
        if self.bubble.isVisible():
            self.bubble.move(clamp_position([self.bubble.x(), self.bubble.y()], self.bubble.size()))

    def _recover_tray_entry(self):
        if self.closed or self.quitting or not self.background_mode:
            return
        self.background_mode = False
        self.environment.set_background_tray(None)
        self.save_position([self.orb.x(), self.orb.y()])
        self.orb.show()
        self.notify('系统托盘暂不可用，已恢复悬浮球入口；后台任务继续运行。')

    def show_panel(self):
        return self._show_panel()

    def _show_panel(self, *, reuse_initial_read=False):
        if self.closed or self.quitting:
            return False
        modal = QApplication.activeModalWidget()
        if modal is not None:
            self._raise_window(modal)
            return False
        if self.panel is None:
            return False
        self.background_mode = False
        self.environment.set_background_tray(None)
        self.orb.show()
        if not reuse_initial_read or self._sync_storage_blocked():
            self.refresh()
        self.bubble.hide()
        if not self._panel_placed:
            area = self.orb.screen().availableGeometry()
            self._constrain_panel(self.orb.screen())
            self.panel.resize(min(self.panel.width(), max(1, area.width() - 24)),
                              min(self.panel.height(), max(1, area.height() - 48)))
            x = self.orb.x()-self.panel.width()-10
            if x < area.left():
                x = self.orb.x()+self.orb.width()+10
            self.panel.move(clamp_position([x, self.orb.y()-100], self.panel.frameGeometry().size()))
            self._panel_placed = True
        self._raise_window(self.panel)
        self._constrain_panel()
        return True

    def toggle_panel(self):
        if self.closed or self.quitting or self.panel is None:
            return
        if QApplication.activeModalWidget() is not None:
            self.show_panel()
        elif QApplication.activePopupWidget() is not None:
            return
        elif (self.panel.isVisible() and not self.panel.isMinimized()
                and self.panel.isActiveWindow()):
            self._save_panel_geometry()
            self.panel.hide()
            self.bubble.hide()
            self.bubble.timer.stop()
            self.background_mode = False
            self.environment.set_background_tray(None)
            self.orb.show()
        else:
            self.show_panel()

    @staticmethod
    def _folder_result_stale(result, personal_site):
        if not isinstance(result,dict) or result.get('kind')!='folder_result':
            return False
        token=result.get('folder_generation')
        if token is not None:
            return token.is_set() or bool(personal_site and personal_site.intake_generation() is not token)
        return bool(personal_site and personal_site.intake_account() is not None)

    @staticmethod
    def _stale_folder_message(result):
        return (f"账号或待办已变化。文件夹已确认收进 {result['copied']} 个文件、"
                f"重复 {result['duplicate']} 个、ZIP 待归档 {result['watching']} 个；"
                "原件及已提交记录保留，其余请核对。不会打开先前会话的项目。")

    def show_feedback(self):
        target = self.bubble.navigation_target
        if not self.show_panel() or target is None:
            return
        kind, value = target
        if kind == 'folder-result':
            target, token = value
            if FloatingController._folder_result_stale(
                    dict(kind='folder_result',folder_generation=token), getattr(self,'personal_site',None)):
                return
            kind,value = target
        if kind == 'projects':
            self.panel.focus_projects(value)
        elif kind == 'receipt':
            self.panel.focus_receipt(value)
        elif kind == 'tab':
            self.panel.tabs.setCurrentIndex(value)

    def run_in_background(self):
        if self.closed or self.quitting or self.panel is None or QApplication.activeModalWidget() is not None:
            return False
        self._save_panel_geometry()
        self.panel.hide()
        self.bubble.hide()
        self.bubble.timer.stop()
        if (self.tray is None or not shiboken6.isValid(self.tray)
                or not self.tray.isVisible() or not QSystemTrayIcon.isSystemTrayAvailable()):
            self.background_mode = False
            self.environment.set_background_tray(None)
            self.orb.show()
            self.notify('系统托盘当前不可用，已保留悬浮球入口；自动归档继续运行。')
            return False
        self.background_mode = True
        self.environment.set_background_tray(self.tray)
        self.orb.hide()
        return True

    def change_orb_size(self, size):
        try:
            size = validate_floating_size(size)
            self.service.set_setting('orb_size', size)
        except (ValueError, OSError, sqlite3.Error) as error:
            self.notify(f'无法保存悬浮窗尺寸，已保留原尺寸：{error}')
            return
        self.orb.set_orb_size(size)
        self.orb.move(clamp_position([self.orb.x(), self.orb.y()], self.orb.size()))

    def save_position(self, position):
        self.orb.move(clamp_position(position, self.orb.size()))
        self.service.set_setting('orb_position', [self.orb.x(), self.orb.y()])

    def drop_hint(self, hint):
        if hint:
            self.bubble.show_message(hint, self.orb)
        elif not self.busy:
            self.bubble.hide()

    def notify(self, text, *, busy=False, target=None, kind='persistent'):
        # 目标属于当前这条反馈；忙碌、错误和普通提示不得沿用上一条成功结果。
        self.bubble.navigation_target = target
        if busy or kind == 'persistent':
            self.panel.show_notice(text)
        else:
            self.panel.show_notice(text, kind=kind)
        if not self.panel.isVisible() and not self.background_mode:
            self.bubble.show_message(text, self.orb, busy, target=target, kind=kind)

    def clear_notice(self, kind):
        self.panel.clear_notice(kind)
        self.bubble.clear_notice(kind)

    def paste(self):
        # User requested this read; never connect clipboard.dataChanged or poll it.
        mime = QApplication.clipboard().mimeData()
        data = decode_mime(mime)
        if data['kind'] == 'files':
            self.notify('剪贴板里是文件，尚未收进。请主动拖入，或点击「收进文件」。')
            return
        if data['kind'] != 'unsupported':
            self.receive(data)
        else:
            dialog = QDialog(self.panel)
            dialog.setWindowTitle('粘贴项目消息')
            apply_to(dialog)
            dialog.resize(560, 340)
            layout = QVBoxLayout(dialog)
            edit = QPlainTextEdit()
            edit.setPlaceholderText('在这里粘贴或输入项目消息')
            layout.addWidget(edit)
            confirm = button('收录项目', True)
            layout.addWidget(confirm)
            confirm.clicked.connect(dialog.accept)
            with transient_dialog(dialog):
                if dialog.exec() == QDialog.Accepted:
                    self.receive({'kind': 'text', 'text': edit.toPlainText()})

    def choose_files(self):
        paths, _ = QFileDialog.getOpenFileNames(self.panel if self.panel.isVisible() else self.orb,
            '选择要收进项目的文件；原件保留', '', '所有文件 (*)')
        if paths:
            self.receive({'kind': 'files', 'paths': paths})

    def open_folder(self, path):
        folder = Path(path)
        roots = self.service.workspaces.settings()
        if str(folder) in (roots['work_root'], roots['archive_root']):
            try:
                plain_path(folder).mkdir(parents=True, exist_ok=True)
            except (OSError, ValueError) as error:
                self.notify('无法创建目录：' + str(error))
                return
        if not folder.is_dir():
            self.notify('文件夹不存在，未打开任何 ZIP。')
        elif not QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder.resolve()))):
            self.notify('无法打开文件夹：' + str(folder))

    def receive(self, payload):
        if self.quitting or self.closed:
            return
        if not self.busy:
            self.errors.clear()
        if payload.get('kind') == 'text':
            text = payload.get('text', '')
            if payload.get('group_id') is not None or payload.get('new_round', False):
                self.notify('现在按项目状态管理，请直接收录项目消息。')
                return
            self.enqueue('收录项目消息', lambda **_: self.service.receive_text(text))
        elif payload.get('kind') == 'files':
            paths = payload.get('paths', [])
            if not paths or len(paths) > 100 or len(self.queue)+len(paths) > 100:
                self.notify('一次最多接收 100 个文件或文件夹。')
                return
            for path in dict.fromkeys(paths):
                if self.personal_site is not None and self.personal_site.resolve_dropped_file(path):
                    continue
                account = self.personal_site.intake_account() if self.personal_site is not None else None
                account_options = {'personal_account': account} if account else {}
                generation = (self.personal_site.intake_generation()
                              if self.personal_site else None)
                scope = self.personal_site.review_scope() if generation else None
                numeric = needs_numeric_check(path)
                expected_folder = Path(path).is_dir() if self.personal_site else False
                def intake(p=path, options=account_options, token=generation, review_scope=scope,
                           numeric_path=numeric, folder_expected=expected_folder, **kw):
                    # The existing direct numeric guard and the new per-folder
                    # authority share the captured generation, not live Qt.
                    if token and token.is_set() and (numeric_path or folder_expected):
                        raise ValueError('账号或待办已变化，原件保留。')
                    folder_options = (dict(folder_generation=token, folder_scope=review_scope,
                                           folder_expected=folder_expected) if token else {})
                    result = self.service.receive_path(p, **options, **folder_options, **kw)
                    if isinstance(result, dict) and result.get('kind') == 'folder_result':
                        result['folder_generation'] = token
                        result['folder_account'] = options.get('personal_account')
                    if isinstance(result, dict) and result.get('routing', {}).get('number_review'):
                        result['review_generation'] = token if numeric_path else None
                        result['review_scope'] = review_scope
                        result['review_choices'] = self.service.prepare_number_review(
                            p, result['routing'], review_scope, cancel_event=kw.get('cancel_event'))
                    return result
                self.enqueue('收进文件或文件夹：' + Path(path).name, intake,
                    on_cancel=lambda p=path: self.service.record_file_decision(p, 'cancelled', {},
                        message='已取消尚未开始的收录，尚未判断归属；原件保留'))
        else:
            self.notify(payload.get('message', '没有收到项目文字或本地文件。'))

    def sync_personal_projects(self, tasks):
        if self.closed or self.quitting:
            return

        team = self.panel.team_controller
        queued = self.enqueue(
            '同步到个人项目',
            lambda cancel_event, **_: self.service.sync_site_tasks(tasks, cancel_event=cancel_event),
            on_cancel=lambda: team.set_personal_sync_result('同步已取消。'),
            on_complete=self._complete_personal_project_sync,
        )
        if not queued:
            team.set_personal_sync_result('项目目录待恢复，暂时无法同步。')

    def _complete_personal_project_sync(self, worker):
        if worker.cancelled:
            message = '同步已取消。'
        elif worker.error:
            message = f'同步未完成。{worker.error}'
        else:
            result = worker.result
            conflicts = result['conflicts']
            created = len(result['created_project_ids'])
            linked = len(result['linked_project_ids'])
            unchanged = len(result['unchanged_project_ids'])
            message = f'本次同步新建 {created} 项，关联 {linked} 项，已有 {unchanged} 项，待核对 {len(conflicts)} 项。'
            if created:
                message += '新项目可在「项目 → 待开发」查看。'
            if result.get('workspace_error'):
                message += f"\n部分工作目录待创建。{result['workspace_error']}"
            for conflict in conflicts[:5]:
                message += f"\n#{conflict['task_id']} {conflict['title']} · {conflict['reason']}"
            if len(conflicts) > 5:
                message += f'\n另有 {len(conflicts) - 5} 项待核对。'
        self.panel.team_controller.set_personal_sync_result(message)
        if not (worker.cancelled or worker.error):
            self.refresh()

    def preview_project_change(self, dialog, request):
        reference = weakref.ref(dialog)
        local_cancel = request['cancel_event']
        def preview(**kwargs):
            try:
                outer_cancel = kwargs['cancel_event']
                class CombinedCancel:
                    def is_set(self):
                        return local_cancel.is_set() or outer_cancel.is_set()
                kwargs['cancel_event'] = CombinedCancel()
                plan = self.service.preview_project_rename(request['project_id'], request['name'],
                    merge_target_id=request['target_id'], **kwargs)
                return {'project_change_preview': (reference, request['serial'], plan, None)}
            except Exception as error:
                return {'project_change_preview': (reference, request['serial'], None, str(error))}
        def cancelled():
            current = reference()
            if current is not None and shiboken6.isValid(current) and current.isVisible():
                current.show_preview(request['serial'], error='检查已取消，请重新检查。')
        self.enqueue('检查项目变更', preview, silent=True, on_cancel=cancelled)

    def apply_project_change(self, request):
        self.enqueue('项目变更已完成', lambda **kw: self.service.rename_project(
            request['project_id'], request['name'], expected_token=request['expected_token'],
            merge_target_id=request['merge_target_id'], confirmed_merge=request['confirmed_merge'], **kw))

    def export_pending_projects(self):
        if self.closed or self.quitting or self.foreground_busy or self._page_busy():
            return
        button = self.panel.pending_export_button
        if (not self.panel.project_export_button.isVisible() or not button.isEnabled()
                or not self.panel.status_buttons['待开发'].isChecked()):
            return
        from workbox.desktop.export_ui import choose_workbook_destination

        self.choosing_pending_export = True
        self._sync_panel_busy()
        try:
            chosen = choose_workbook_destination(self.panel, prefix='待开发项目名单')
        except (OSError, ValueError) as error:
            chosen = None
            if not self.quitting:
                self.notify(f'导出名单未完成。{error} 可重试。')
        finally:
            self.choosing_pending_export = False
            if not self.closed:
                self._sync_panel_busy()
        if self.quitting or chosen is None:
            self._next()
            return
        target, target_identity = chosen

        def export(**kwargs):
            from workbox.storage.delivery_export import export_pending_projects
            return export_pending_projects(self.service.db, target,
                replace_existing=target_identity is not None,
                expected_target_identity=target_identity, **kwargs)

        self.enqueue('正在导出待开发项目名单', export, on_complete=self._pending_export_finished,
                     on_cancel=lambda: self.notify('已取消导出名单。'))

    def _pending_export_finished(self, worker):
        if self.quitting:
            return
        if worker.cancelled:
            self.notify('已取消导出名单。')
        elif worker.error:
            self.notify(f'导出名单未完成。{worker.error} 可重试。')
        else:
            from workbox.desktop.export_ui import workbook_export_message
            self.notify(workbook_export_message(worker.result))

    def export_project_table(self, project_ids, scope_label):
        if self.closed or self.quitting or self.foreground_busy or self._page_busy():
            return
        if (not self.panel.project_export_button.isVisible() or self.panel._project_read_error
                or not isinstance(project_ids, tuple) or not project_ids):
            return
        from workbox.desktop.export_ui import choose_workbook_destination

        scope_title = scope_label.split('；', 1)[0]
        self.choosing_pending_export = True
        self._sync_panel_busy()
        try:
            chosen = choose_workbook_destination(self.panel, prefix='项目表_' + scope_title)
        except (OSError, ValueError) as error:
            chosen = None
            if not self.quitting:
                self.notify(f'导出项目表未完成。{error} 可重试。')
        finally:
            self.choosing_pending_export = False
            if not self.closed:
                self._sync_panel_busy()
        if self.quitting or chosen is None:
            self._next()
            return
        target, target_identity = chosen

        def export(**kwargs):
            from workbox.storage.delivery_export import export_project_table
            result = export_project_table(self.service.db, target, project_ids=project_ids,
                scope_label=scope_label, replace_existing=target_identity is not None,
                expected_target_identity=target_identity, **kwargs)
            return dict(result, scope_label=scope_label)

        self.enqueue('正在导出项目表 · ' + scope_title, export,
                     on_complete=self._project_table_export_finished,
                     on_cancel=lambda: self.notify('已取消导出项目表。'))

    def _project_table_export_finished(self, worker):
        if self.quitting:
            return
        if worker.cancelled:
            self.notify('已取消导出项目表。')
        elif worker.error:
            self.notify(f'导出项目表未完成。{worker.error} 可重试。')
        else:
            from workbox.desktop.export_ui import workbook_export_message
            self.notify(workbook_export_message(worker.result) + '\n导出范围：' + worker.result['scope_label'])

    def enqueue(self, caption, operation, *, silent=False, on_cancel=None, on_complete=None):
        if self.quitting or self.closed:
            return False
        if self._sync_storage_blocked():
            return False
        if not self.busy:
            self.errors.clear()
        self.queue.append((caption, operation, silent, on_cancel, on_complete))
        self._sync_panel_busy()
        if self.worker is None and not self.choosing_intake:
            self._next()
        return True

    def _next(self):
        # 页面等待回调可能晚于另一轮enqueue；已有任务时绝不能替换其引用。
        if self.worker is not None or self.closed or self.choosing_pending_export:
            return
        if not self.quitting and self._sync_storage_blocked():
            self.orb.set_progress(False)
            return
        if self._page_busy() and not self.closed and not self.quitting:
            if not self._page_wait_scheduled:
                self._page_wait_scheduled = True
                def resume():
                    self._page_wait_scheduled = False
                    self._next()
                QTimer.singleShot(100, self, resume)
            return
        if self.choosing_intake:
            return
        if self.quitting or not self.queue:
            if self.orb.busy:
                self.orb.set_progress(False)
            self._sync_panel_busy()
            if self.quitting:
                self._finish_quit()
            return
        self.caption, operation, self.silent_current, _, on_complete = self.queue.popleft()
        self.worker = FileJob(operation, self)
        self.worker.on_complete = on_complete
        if not self.silent_current:
            # wait() 结束后仍可能有已排队进度；停机后不再访问已释放的窗口。
            self.worker.progress_changed.connect(
                lambda percent: self.orb.set_progress(True, percent) if not self.closed else None)
        self.worker.finished.connect(self._completed)
        if not self.silent_current or self.orb.busy:
            self.orb.set_progress(not self.silent_current)
        self._sync_panel_busy()
        if not self.silent_current:
            # An empty project tuple is a linkage-copy job, not a visible queue row.
            if not self._delivery_jobs.get(operation):
                self.notify(self.caption + '…', busy=True)
            elif not self.panel.isVisible() and not self.background_mode:
                # The open workbench already has fixed-position queue feedback.
                self.bubble.navigation_target = None
                self.bubble.show_message(self.caption + '…', self.orb, True)
        self.worker.start()

    def _completed(self):
        if self.closed or self.worker is None:
            return
        worker = self.worker
        self.worker = None
        caption = self.caption
        try:
            if not self.quitting:
                self._sync_storage_blocked()
            self._show_completed(worker)
        except Exception as error:
            message = '处理结果显示失败，已完成的操作保留；请刷新重试。\n' + (str(error) or type(error).__name__)
            self.errors.append(caption + '：' + (str(error) or type(error).__name__))
            self.notify(message)
        finally:
            worker.deleteLater()
            self._next()

    def _show_completed(self, worker):
        if on_complete := getattr(worker, 'on_complete', None):
            on_complete(worker)
            return
        if isinstance(worker.result, dict) and 'project_change_preview' in worker.result:
            reference, serial, plan, error = worker.result['project_change_preview']
            dialog = reference()
            if dialog is not None and shiboken6.isValid(dialog) and dialog.isVisible():
                dialog.show_preview(serial, plan, error)
            return
        stale_folder = FloatingController._folder_result_stale(worker.result,getattr(self,'personal_site',None))
        target = None if worker.cancelled or worker.error or stale_folder else self._result_target(worker.result)
        notice_kind = 'persistent'
        changed_project_id = None
        keep_project_detail = False
        if worker.cancelled:
            message = '已取消未完成的处理；已成功入库的文件保留。'
        elif worker.error:
            message = '处理失败：' + worker.error
            self.errors.append(self.caption + '：' + worker.error)
        elif isinstance(worker.result, dict) and 'intake_choice' in worker.result:
            message = ('' if worker.result.get('routing', {}).get('number_review')
                       else '请为文件选择对应的项目；原件保留。')
        elif isinstance(worker.result, dict) and worker.result.get('kind') == 'folder_result':
            result = worker.result
            folder_state = ('已取消' if result.get('cancelled') else
                            ('已停止，待核对' if result.get('personal_folder') and result['needs_choice'] else '完成'))
            message = (f"文件夹处理{folder_state}："
                       f"收进 {result['copied']} 个文件，重复 {result['duplicate']} 个，"
                       f"ZIP 待归档 {result['watching']} 个，"
                       f"失败 {result['failed']} 个，待选择 {result['needs_choice']} 个。原件保留。")
            if stale_folder:
                message = FloatingController._stale_folder_message(result)
            else:
                if result['watching']:
                    message += '\nZIP 稳定后复制归档。' + zip_delivery_hint(self.service.workspaces.settings())
                details = [item.get('source_path', '') + '：' + item.get('message', '')
                           for item in result.get('items', []) if item.get('status') in ('failed', 'needs_choice')]
                if details:
                    message += '\n' + '\n'.join(details[:20])
                if result['failed']:
                    self.errors.append(message)
                if (not result.get('cancelled') and not result['failed'] and not result['needs_choice']
                        and not result['watching'] and result['copied'] + result['duplicate'] > 0):
                    notice_kind = 'intake-success'
        elif isinstance(worker.result, dict) and 'state' in worker.result:
            result = worker.result
            message = '已保留消息，请点击「待核对」检查项目名。' if result['state'] == 'needs-review' else f"{'已收录过，未重复创建' if result.get('duplicate') else '已收录'} {len(result['project_ids'])} 个项目。"
            if result.get('reason'):
                message += '\n' + result['reason']
            if result.get('workspace_error'):
                message = (f"工作目录创建失败；已收录 {len(result['project_ids'])} 个项目，"
                           '选择项目后点击「工作目录」可重试。\n' + result['workspace_error'])
                if result.get('reason'):
                    message += '\n' + result['reason']
            elif result.get('workspaces'):
                message += ' 工作目录已就绪。'
            if (result['state'] == 'committed' and result.get('project_ids')
                    and not result.get('workspace_error') and not result.get('reason')):
                notice_kind = 'intake-success'
        elif isinstance(worker.result, dict) and worker.result.get('watching'):
            message = '已开始观察 ZIP，原件保留。文件稳定后自动复制归档，保留原名。'
            if worker.result.get('working_zip_path'):
                message = 'ZIP 已按原名收进工作目录，原件保留。文件稳定后自动复制归档，保留原名。'
            message += ' ' + zip_delivery_hint(self.service.workspaces.settings())
            if self.service.is_bundle_candidate(Path(worker.result.get('source_path', '')).name):
                message += ' 合包先核对全部项目，待核对时不修改项目状态。'
            elif worker.result.get('project_id') is None:
                message += ' 归档后可在 ZIP 库选择对应项目。'
        elif isinstance(worker.result, dict) and worker.result.get('kind') == 'delivered_word_duplicate':
            message = '这份 Word 已收过并交付，未重复处理。原件保留。'
            notice_kind = 'intake-success'
        elif isinstance(worker.result, dict) and 'file' in worker.result:
            project = self.service.db.get_project(worker.result['file']['project_id'])
            status = '已设为待交付' if project['status'] == '待交付' else '项目当前' + project['status']
            message = '文件已收进项目，' + status + '，原件保留。\n' + worker.result['file']['path']
            notice_kind = 'intake-success'
        elif isinstance(worker.result, dict) and 'open_folder' in worker.result:
            self.open_folder(worker.result['open_folder'])
            message = '工作目录已打开。'
        elif isinstance(worker.result, dict) and 'archived_file_ids' in worker.result:
            message = '已移入历史文稿，以后交付仅包含当前文件。可在文件操作中查看历史文稿。'
        elif isinstance(worker.result, dict) and worker.result.get('operation') in ('rename', 'merge'):
            message = worker.result.get('message') or '项目变更已完成。'
            if len(self.panel.selected_project_ids()) <= 1:
                changed_project_id = worker.result.get('project_id')
                keep_project_detail = self.panel._project_detail_open
        elif isinstance(worker.result, dict) and 'deleted_project_ids' in worker.result:
            count = len(worker.result['deleted_project_ids'])
            message = f'已将 {count} 个项目移入已删除。可在「已删除」中恢复。'
            notice_kind = 'page-success'
        elif isinstance(worker.result, dict) and 'project_lifecycle' in worker.result:
            result = worker.result['project_lifecycle']
            message = ('项目已移入已删除，原文件、归档和历史交付记录保留。' if result['deleted'] else
                       '项目已恢复到已归档列表，原文件保留。' if result['archived'] else
                       '项目已恢复到日常列表，原文件保留。')
        elif isinstance(worker.result, dict) and 'archived' in worker.result:
            result = worker.result
            message = '' if self.silent_current else f"本次归档 {len(result['archived'])} 个版本，{result['pending']} 个文件等待稳定。"
            if result['archived']:
                message = f"已保存 {len(result['archived'])} 个 ZIP 归档版本，原件和历史版本保留。"
                bundles = [self.service.db.get_zip_bundle(z['id']) for z in result['archived']]
                matched = [b for b in bundles if b and b['state'] == 'matched']
                pending = [b for b in bundles if b and b['state'] == 'needs-review']
                if matched:
                    message += f" 已匹配 {len(set(pid for b in matched for pid in b['project_ids']))} 个项目。"
                details = self._archive_state_summary(result['archived'])
                if details:
                    message += ' ' + details
                if pending:
                    message += '\n合包需要核对：' + '；'.join(b['reason'] for b in pending) + ' 可在 ZIP 库点击「识别包内项目」。'
            if result['errors']:
                message = '部分 ZIP 暂未归档，原件及已有版本保留。\n' + '\n'.join(item['source_path'] + '：' + item['error'] for item in result['errors'])
        elif isinstance(worker.result, dict) and 'zip' in worker.result:
            result = worker.result
            bundle = result.get('bundle') or self.service.db.get_zip_bundle(result['zip']['id'])
            if bundle:
                message = (f"已核对 {len(bundle['project_ids'])} 个项目。"
                           if bundle['state'] == 'matched' else '项目状态未修改：' + bundle['reason'])
            else:
                message = 'ZIP 已归档，原件保留。' if result.get('source_preserved') else 'ZIP 关联已更新。'
            if not bundle and result['zip']['project_id'] is None:
                message += ' 请在 ZIP 库选择对应项目。'
            details = self._archive_state_summary([result['zip']])
            if details:
                message += ' ' + details
        elif isinstance(worker.result, list) and worker.result:
            message = '有归档未完成，请查看以下位置；不会自动删除不明确的文件。\n' + '\n'.join(
                item.get('error', '') + '\n来源：' + item['source'] + '\n目标：' + item['destination'] for item in worker.result)
        else:
            message = self.caption
        if (not stale_folder and isinstance(worker.result, dict) and worker.result.get('created_project_ids')
                and not worker.result.get('workspace_error') and not worker.error and not worker.cancelled):
            message = f"已新建 {len(worker.result['created_project_ids'])} 个项目及工作目录。" + message
        if (self.silent_current and isinstance(worker.result, dict) and 'archived' in worker.result
                and not worker.result['archived']
                and not worker.error and not worker.cancelled):
            # 无业务变化时只更新归档等待信息，避免打断筛选弹窗、列表拖动与项目详情。
            self.panel.refresh_archive_status()
        else:
            self.refresh()
        if changed_project_id and self.panel.tabs.currentIndex() == 0:
            self.panel.focus_visible_project(changed_project_id, open_detail=keep_project_detail)
        if not self.queue and self.errors:
            if len(self.errors) == 1:
                message = f'处理失败：{worker.error or self.errors[0]}'
            else:
                message = f'本次有 {len(self.errors)} 项失败，其余文件独立处理。\n' + '\n'.join(self.errors)
            target = None
            notice_kind = 'persistent'
        if isinstance(worker.result,dict) and worker.result.get('kind')=='folder_result':
            # Refresh and a later click can both follow a session change;
            # retain confirmed counts without carrying old account targets.
            if FloatingController._folder_result_stale(worker.result,getattr(self,'personal_site',None)):
                target=None
                message=FloatingController._stale_folder_message(worker.result)
                notice_kind='persistent'
            elif target is not None and worker.result.get('folder_generation') is not None:
                target=('folder-result',(target,worker.result['folder_generation']))
        if message:
            self.notify(message, target=target, kind=notice_kind)
        if (not self.storage_blocked and not worker.cancelled and not worker.error
                and isinstance(worker.result, dict)):
            self._resolve_intake_choices(worker.result)

    def _resolve_intake_choices(self, result):
        if self.quitting or self.closed:
            return
        routing = result.get('routing') or {}
        if routing.get('number_review'):
            token = result.get('review_generation')
            if (not self.personal_site or not token or token.is_set()
                    or self.personal_site.intake_account() != routing['review_account']):
                self.notify('当前账号未核实或待办已变化，本次未收录，原件保留。')
                return
            choices = result.get('review_choices', ())
            scope = result.get('review_scope')
            if not choices or not scope or self.personal_site.review_scope() != scope:
                ids = []
                if scope and self.personal_site.review_scope() == scope and not token.is_set():
                    snapshot = scope[0]
                    from workbox.team_delivery.contracts import MATERIAL_PREPARATION_STAGES
                    live = {(t.id,t.title) for t in snapshot.tasks if t.owner_id==snapshot.account.id
                            and t.stage in MATERIAL_PREPARATION_STAGES}
                    ids = ['原站 #' + r['original_task_id'] + ' / 本机 #' + str(r['id'])
                           for r in routing['candidates']
                           if r.get('original_account_username')==routing['review_account']
                           and (r.get('original_task_id'),r.get('original_task_title')) in live][:10]
                self.notify(routing['basis'] + ' 仅支持当前已绑定项目的新 Word/PDF/TXT；已有同名、未核实目录或任务变化均未收录。'
                            + (' 当前候选：' + '、'.join(ids) if ids else ''))
                return
            self.choosing_intake = True
            self._sync_panel_busy()
            try:
                picked = self.panel.choose_reviewed_file_project(Path(result['intake_choice']).name, choices, token)
                if picked is None:
                    self.notify('已取消项目核对，原件保留。')
                    return
                if (self.quitting or self.closed or token.is_set()
                        or self.personal_site.review_scope() != scope):
                    self.notify('当前账号或待办已变化，本次未收录，原件保留。')
                    return
                choice = next((c for c in choices if c.project_id == picked), None)
                if choice is None:
                    self.notify('候选项目已变化，本次未收录，原件保留。')
                    return
                self.enqueue('收件核对：' + Path(result['intake_choice']).name,
                    lambda c=choice, **kw: self.service.receive_confirmed_number(c, **kw))
            finally:
                self.choosing_intake = False
                self._sync_panel_busy()
            return
        folder_token = None
        if result.get('kind') == 'folder_result':
            # A personal result (including a stale/blocked result) cannot open
            # the unrelated unrestricted local chooser or manufacture a retry.
            current = self.personal_site.intake_account() if self.personal_site else None
            folder_token = result.get('folder_generation')
            if (result.get('personal_folder') or result.get('folder_account') is not None
                    or current is not None or (folder_token and folder_token.is_set())):
                return
            if not folder_token and self.personal_site:
                folder_token = self.personal_site.intake_generation()
        if (result.get('intake_choice') or result.get('needs_choice')) and not self.service.list_projects():
            self.notify('还没有可选项目。请先用「粘贴消息」创建项目，或恢复已有项目，再收进文件；原件保留。')
            return
        pending = []
        if result.get('intake_choice'):
            pending.append((result['intake_choice'], result['routing'], '', None))
        elif (result.get('kind') == 'folder_result' and not result.get('cancelled')
                and not result.get('manual_choice_attempted')):
            groups = {}
            for item in result.get('items', []):
                if item.get('status') == 'needs_choice' and item.get('retry_path'):
                    key = (item.get('root_path', item['retry_path']),
                           str(Path(item.get('relative_path', '.')).parent),
                           tuple(sorted(item.get('candidate_ids', []))))
                    groups.setdefault(key, []).append(item)
            for items in groups.values():
                item = items[0]
                pending.append((item['retry_path'], {'basis': item.get('basis', ''), 'candidates': []},
                                item.get('message', ''), items))
        self.choosing_intake = bool(pending)
        self._sync_panel_busy()
        try:
            seen = set()
            for path, routing, explanation, folder_items in pending:
                if self.quitting or self.closed or path in seen:
                    continue
                seen.add(path)
                title = Path(path).name + ('\n' + explanation if explanation else '')
                if folder_items and len(folder_items) > 1:
                    title = f"同目录的 {len(folder_items)} 个待选择文件\n" + '\n'.join(
                        Path(item['retry_path']).name for item in folder_items[:5]) + '\n' + explanation
                if folder_items and ((folder_token and folder_token.is_set()) or
                        (self.personal_site and self.personal_site.intake_account() is not None)):
                    self.notify('文件夹核对期间账号已变化，原件保留。')
                    continue
                project_id = self.panel.choose_file_project(title)
                if folder_items and ((folder_token and folder_token.is_set()) or
                        (self.personal_site and self.personal_site.intake_account() is not None)):
                    self.notify('文件夹核对期间账号已变化，原件保留。')
                    continue
                if project_id is None:
                    for cancelled_path in ([item['retry_path'] for item in folder_items] if folder_items else [path]):
                        self.service.record_file_decision(cancelled_path, 'cancelled', routing,
                            message='已取消项目选择；原件保留')
                    self.notify('已取消该项，原件保留：' + Path(path).name)
                else:
                    self.enqueue('收进文件或文件夹：' + Path(path).name,
                        lambda p=path, pid=project_id, items=folder_items, tok=folder_token, **kw:
                            self.service.receive_path(p, pid, manual=True, folder_items=items,
                                                      **({'folder_generation':tok} if items and tok else {}), **kw))
        finally:
            self.choosing_intake = False
            self._sync_panel_busy()

    def _link_zip(self, zip_id, project_id):
        self.service.link_zip(zip_id, project_id)
        return {'zip': self.service.db.get_zip(zip_id)}

    def _archive_state_summary(self, records):
        """旧版本只提供归档事实；反馈状态始终读取本次全部提交后的项目。"""
        latest = {}
        for record in sorted(records, key=lambda item: item['id'], reverse=True):
            bundle = self.service.db.get_zip_bundle(record['id'])
            if bundle and bundle['state'] == 'needs-review':
                continue
            for fact in self.service.db.get_zip_file_counts(record['id']):
                latest.setdefault(fact['project_id'], fact)
        lines = []
        for pid, fact in sorted(latest.items()):
            project = self.service.db.get_project(pid)
            status = '当前' + project['status']
            if project['status'] != fact['decided_status']:
                status = '归档时' + fact['decided_status'] + '；' + status
            lines.append(f"{project['name']}：{fact['file_count']} 个文件，{status}")
        return '；'.join(lines)

    def _result_target(self, result):
        if not isinstance(result, dict):
            return None
        if FloatingController._folder_result_stale(result,getattr(self,'personal_site',None)):
            return None
        if result.get('state') == 'needs-review' and result.get('receipt_id'):
            return ('receipt', result['receipt_id'])
        if result.get('state') == 'committed' and result.get('project_ids'):
            # 同一条消息中的复用项目和新项目都属于本次收件结果。
            return ('projects', tuple(dict.fromkeys(result['project_ids'])))
        if result.get('created_project_ids'):
            return ('projects', tuple(result['created_project_ids']))
        if isinstance(result.get('project'), dict) and result['project'].get('id'):
            return ('projects', (result['project']['id'],))
        if result.get('kind') == 'folder_result':
            ids = result.get('project_ids') or []
        elif 'state' in result:
            if result['state'] == 'needs-review':
                return ('tab', 2)
            ids = result.get('project_ids') or []
        elif result.get('watching'):
            ids = [result['project_id']] if result.get('project_id') is not None else []
            if not ids:
                return ('tab', 1)
        elif 'file' in result:
            pid = result['file'].get('project_id')
            ids = [pid] if pid is not None else []
        elif 'zip' in result:
            bundle = result.get('bundle') or self.service.db.get_zip_bundle(result['zip']['id'])
            if bundle:
                if bundle['state'] != 'matched':
                    return ('tab', 1)
                ids = bundle.get('project_ids') or []
            else:
                pid = result['zip'].get('project_id')
                ids = [pid] if pid is not None else []
            if not ids:
                return ('tab', 1)
        elif 'archived' in result:
            if result.get('errors'):
                return ('tab', 1)
            ids = []
            for archive in result['archived']:
                bundle = self.service.db.get_zip_bundle(archive['id'])
                if bundle:
                    if bundle['state'] != 'matched':
                        return ('tab', 1)
                    ids.extend(bundle.get('project_ids') or [])
                elif archive.get('project_id') is not None:
                    ids.append(archive['project_id'])
                else:
                    return ('tab', 1)
        else:
            return None
        return ('projects', tuple(dict.fromkeys(ids))) if ids else None

    def cancel_jobs(self, *, shutting_down=False):
        pending = list(self.queue)
        # 仅取消排队中的交付或导出时，正在运行的静默扫描可以继续。
        cancel_queued_action_only = (self.worker is not None and self.silent_current
                                     and self.worker.operation == self.service.scan_archives
                                     and not (self.quitting or shutting_down) and len(pending) == 1
                                     and (pending[0][1] in self._delivery_jobs
                                          or pending[0][4] in (self._pending_export_finished,
                                                          self._project_table_export_finished,
                                                          self._complete_personal_project_sync,
                                                          self._complete_bulk_delivery)))
        if self.worker and not cancel_queued_action_only:
            self.worker.cancel_event.set()
        self.queue.clear()
        for _, _, _, on_cancel, _ in pending:
            if on_cancel:
                try:
                    on_cancel()
                except Exception as error:
                    self.notify('取消收录的记录写入失败：' + str(error))
        if cancel_queued_action_only:
            self._sync_panel_busy()

    def show_updates(self):
        from PySide6.QtWidgets import QDialog, QMessageBox
        from workbox.desktop.dialog_lifecycle import transient_dialog
        from workbox.desktop.update_ui import UpdateDialog
        from workbox.team_delivery import TEAM_UPGRADE_MESSAGE, uses_team_installer
        if self.closed or self.quitting or self.update_dialog is not None:
            return
        manual_instructions = TEAM_UPGRADE_MESSAGE if uses_team_installer() else None
        selected = None
        try:
            with transient_dialog(UpdateDialog(self.panel, manual_instructions=manual_instructions)) as dialog:
                self.update_dialog = dialog
                try:
                    dialog.check()
                    if dialog.exec() == QDialog.Accepted:
                        selected = (dialog.release, dialog.installer)
                finally:
                    dialog.shutdown()
                    self.update_dialog = None
            if selected is not None:
                self.prepare_update_install(*selected)
        except (OSError, ValueError, RuntimeError) as error:
            QMessageBox.warning(self.panel, '升级未执行', str(error) + '\n下载文件保留，现有数据未重置。')

    def prepare_update_install(self, release, installer):
        import sys
        from workbox.team_delivery import TEAM_UPGRADE_MESSAGE, uses_team_installer
        if uses_team_installer():
            raise ValueError(TEAM_UPGRADE_MESSAGE)
        if sys.platform != 'win32' or not getattr(sys, 'frozen', False):
            raise ValueError('只有Windows安装版可以退出并安装；源码运行不会替换开发目录。')
        if self.closed or self.quitting or self.busy or self.storage_blocked:
            raise RuntimeError('仍有文件任务或恢复事项未完成，请处理完毕后再升级。')
        from workbox.updates.incremental_update import verify_downloaded_update
        verify_downloaded_update(installer, release, Path(sys.executable).resolve().parent)
        delivery = getattr(self.panel, 'today_dialog', None)
        delivery_visible = delivery is not None and delivery.isVisible()
        self.pending_update = (release, installer)
        self.update_backup = None
        try:
            self.request_quit()
        except Exception:
            self.pending_update = None
            self.quitting = False
            if not self.closed:
                self.monitor_timer.start()
                self.panel.document_pane.resume_after_failed_update()
                for page in self._business_pages():
                    if hasattr(page, 'resume_after_failed_update'):
                        page.resume_after_failed_update()
                self._sync_panel_busy()
                if delivery_visible:
                    delivery.show()
            raise

    def launch_pending_update(self):
        if self.pending_update is None:
            return
        if not self.closed or self.owns_lock or self.update_backup is None:
            raise RuntimeError('安全停机和数据库恢复点尚未完成，拒绝安装。')
        from workbox.updates.update_install import launch_installer
        release, installer = self.pending_update
        launch_installer(installer, release, self.service.db.path.parent)
        self.pending_update = None

    def request_quit(self):
        self.quitting = True
        self.monitor_timer.stop()
        self.cancel_jobs()
        if not self.worker and not self.choosing_pending_export:
            self._finish_quit()
        else:
            self.notify('正在结束当前文件操作，完成后退出。', busy=True)

    def _finish_quit(self):
        try:
            self.shutdown()
        except (OSError, RuntimeError) as error:
            # Installation has its own recovery handler and must see the failure.
            if self.pending_update is not None:
                raise
            self.quitting = False
            if not self.storage_blocked:
                self.monitor_timer.start()
            self.panel.document_pane.resume_after_failed_update()
            for page in self._business_pages():
                if hasattr(page, 'resume_after_failed_update'):
                    page.resume_after_failed_update()
            self._sync_panel_busy()
            self.background_mode = False
            self.environment.set_background_tray(None)
            self.orb.show()
            self.notify('退出未完成：' + str(error) + '\n窗口和数据会话仍保留，可稍后再次点击“退出”。')
            return False
        self.exit_requested.emit()
        return True

    def shutdown(self):
        if self.closed:
            return
        if self.choosing_pending_export:
            raise RuntimeError('请先关闭导出名单的保存窗口。')
        self.monitor_timer.stop()
        self.cancel_jobs(shutting_down=True)
        if self.worker and not self.worker.wait(15000):
            raise RuntimeError('文件操作仍未结束，窗口与文件锁保持，不强制退出。')
        self.worker = None
        if self.update_dialog is not None:
            self.update_dialog.shutdown()
        material_dialog = getattr(self.panel, 'material_dialog', None)
        if material_dialog is not None:
            material_dialog.shutdown()
        checklist_dialog = getattr(self.panel, 'checklist_dialog', None)
        if checklist_dialog is not None:
            checklist_dialog.shutdown()
        if self.panel is not None and getattr(self.panel, 'today_dialog', None) is not None:
            self.panel.today_dialog.shutdown()
        for name in ('archive_classification_page',):
            page = getattr(self.panel, name, None)
            if page is not None:
                page.shutdown()
        if self.panel is not None:
            self.panel.document_pane.shutdown()
        if self.orb:
            self.save_position([self.orb.x(), self.orb.y()])
            self._save_panel_geometry()
            if self.pending_update is not None and self.update_backup is None:
                if not self.owns_lock:
                    raise RuntimeError('升级备份必须持有数据会话锁。')
                from workbox.updates.update_install import backup_database
                self.update_backup = backup_database(self.service.db.path,
                    self.service.db.path.parent / '升级恢复点')
        team_controller = getattr(self.panel, 'team_controller', None)
        if team_controller is not None:
            team_controller.stop()
        # Keep the effective shortcut if a reader, setting save or backup aborts
        # shutdown. Activation is already suppressed while quitting.
        self.shortcut.stop()
        if self.orb:
            self.environment.stop()
            for widget in (self.orb, self.panel, self.bubble):
                widget.hide()
            self.bubble.timer.stop()
        if self.tray is not None and shiboken6.isValid(self.tray):
            self.tray.hide()
        if self.owns_lock:
            self._data_session.release()
            self.owns_lock = False
        self.closed = True

    def dispose_ui(self):
        """真实入口在安全停机之后、QApplication 仍存活时释放本控制器的根窗口。"""
        if not self.closed:
            raise RuntimeError('请先完成业务停机，再释放窗口。')
        application = QApplication.instance()
        if application is None or QThread.currentThread() != application.thread():
            raise RuntimeError('窗口必须在 QApplication 存活的界面线程中释放。')
        roots = [widget for widget in (self.orb, self.panel, self.bubble)
                 if widget is not None and shiboken6.isValid(widget)]
        threads = self.findChildren(QThread)
        for widget in roots:
            threads.extend(widget.findChildren(QThread))
        if self.worker is not None or any(thread.isRunning() for thread in threads):
            raise RuntimeError('后台任务尚未结束，窗口保持，不强制释放。')
        if self.tray is not None and shiboken6.isValid(self.tray):
            # 托盘菜单归悬浮球所有；先解除平台托盘对该菜单的引用。
            self.tray.setContextMenu(None)
        for widget in roots:
            widget.close()
            widget.deleteLater()
        # 主事件循环已返回，必须在 QApplication 析构前消费 Qt 延迟销毁事件。
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
