"""Compact project/ZIP management, opened only on demand from the floating ball."""

import re
import sqlite3
from datetime import date, datetime
from pathlib import Path

from PySide6.QtCore import QEvent, Qt, Signal, QSize, QDate, QLocale, QPoint, QRect, QSignalBlocker, QTimer
from PySide6.QtGui import QContextMenuEvent, QActionGroup, QFontMetrics, QKeySequence
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QButtonGroup, QDialog, QFileDialog, QFrame, QGridLayout,
    QHBoxLayout, QHeaderView, QLabel, QLineEdit as QtLineEdit, QListView, QListWidget, QListWidgetItem,
    QMenu, QMessageBox, QPlainTextEdit, QProxyStyle, QScrollArea, QScrollBar,
    QSizePolicy, QSlider, QSplitter, QStackedWidget, QStyle, QStyledItemDelegate, QStyleFactory,
    QStyleOptionViewItem, QTabWidget, QTableWidget, QTableWidgetItem, QTextEdit, QVBoxLayout,
    QWidget, QWidgetAction,
)
from qfluentwidgets import FluentIcon, setCustomStyleSheet

from workbox.desktop.theme import (
    MAX_FONT_SCALE, MIN_FONT_SCALE, apply_to, apply_scrollbar, configure_project_vertical_scroll, current_font_scale, current_mode,
    font_scale_signal, scaled_font_px, set_font_scale, set_theme, theme_signal,
)
from workbox.desktop.dialog_lifecycle import transient_dialog
from workbox.desktop.ui_components import (
    CheckBox as QCheckBox,
    ComboBox as QComboBox,
    LineEdit as QLineEdit,
    SpinBox as QSpinBox,
)
from workbox.desktop.ui_components import StatusSegments, button
from workbox.desktop.control_styles import control_style
from workbox.desktop.fluent_views import (WorkbenchListWidget, WorkbenchTableWidget, configure_native_scroll,
                          batch_progress_summary, batch_progress_details, ProjectListDelegate, PROJECT_NAME_ROLE,
                          PROJECT_DETAIL_ROLE, PROJECT_BATCH_MARKERS_ROLE)
from workbox.projects.database import DELIVERY_TIMEZONE, STATUSES, project_display_label, project_display_status
from workbox.desktop.project_date_filter import ProjectDateFilter
from workbox.desktop.toolbox_board import ProjectBoard
from workbox.desktop.floating import DropSurface
from workbox.projects.parser import ParsedProject
from workbox.desktop.ui import app_icon, human_size, label as shared_label, local_timestamp

PROJECT_ADDED_DATE_ROLE = int(Qt.UserRole) + 14
PROJECT_COPY_NAME_ROLE = int(Qt.UserRole) + 15


def label(text='', name='', wrap=False):
    return shared_label(text, name, wrap)


def selected(widget):
    item = widget.currentItem()
    return item.data(Qt.UserRole) if item else None


class StandardScrollMetrics(QProxyStyle):
    """只调整 Qt 标准滑块的最小尺寸；绘制、输入与拖动仍由 Qt 实现。"""
    def pixelMetric(self, metric, option=None, widget=None):
        value = super().pixelMetric(metric, option, widget)
        return max(32, value) if metric == QStyle.PM_ScrollBarSliderMin else value


def original_task_caption(project):
    number = project.get('original_task_id')
    return f"这是家 #{number} · {project['original_account_username']}" if number else ''


def zip_delivery_hint(settings):
    if not settings.get('auto_deliver_zip', True):
        return 'ZIP 自动交付已关闭，新版本归档后为待交付；请在项目右键人工确认交付。'
    minimum = settings.get('zip_delivery_min_files', 4)
    return f'每项目至少 {minimum} 个文件自动设为已交付，少于 {minimum} 个文件设为待交付。'


class WrappedNameDelegate(QStyledItemDelegate):
    """只提供断行提示和可用宽度，测量与绘制均沿用 Qt 标准委托。"""
    def initStyleOption(self, option, index):
        super().initStyleOption(option, index)
        # Qt 的 WordWrap 不拆无空格长英文；显示选项加入零宽断行机会，模型原文不变。
        option.text = re.sub(r'[A-Za-z0-9_./\\-]{12,}',
                             lambda match: '\u200b'.join(match.group()), option.text)
        option.features |= QStyleOptionViewItem.WrapText
        option.textElideMode = Qt.ElideNone

    def sizeHint(self, option, index):
        view = self.parent()
        option = QStyleOptionViewItem(option)
        if isinstance(view, QListWidget):
            option.rect.setWidth(view.viewport().width())
        elif isinstance(view, QTableWidget):
            option.rect.setWidth(view.columnWidth(index.column()))
        self.initStyleOption(option, index)
        # 不在尺寸回调中重入QSS样式测量；原生旧视图使用保守文字内缩。
        option.rect.setWidth(max(1, option.rect.width() - 32))
        size = super().sizeHint(option, index)
        measured = QFontMetrics(option.font).boundingRect(
            QRect(0, 0, option.rect.width(), 100000), Qt.TextWordWrap, option.text)
        size.setHeight(max(size.height(), measured.height() + 24))
        if isinstance(view, QListWidget):
            size.setWidth(view.viewport().width())
        return size


class ProjectList(WorkbenchListWidget):
    """用实际右击行或键盘焦点行定位菜单，空白区域不借用旧选择。"""
    project_context_requested = Signal(int, object)

    def __init__(self, parent=None, *, show_batch_progress=True):
        super().__init__(parent)
        self.setItemDelegate(ProjectListDelegate(self, show_batch_progress=show_batch_progress))
        self.setWordWrap(True)
        self.setTextElideMode(Qt.ElideNone)
        # Width changes are reflowed below; height-only changes must not remeasure every row.
        self.setResizeMode(QListView.Fixed)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)

    def keyPressEvent(self, event):
        if self.property('projectScopePending') and event.key() not in (Qt.Key_Tab, Qt.Key_Backtab):
            event.accept()
            return
        super().keyPressEvent(event)

    def contextMenuEvent(self, event):
        if self.property('projectScopePending'):
            event.accept()
            return
        keyboard = event.reason() == QContextMenuEvent.Keyboard
        item = self.currentItem() if keyboard else self.itemAt(event.pos())
        if item is not None:
            point = self.visualItemRect(item).center() if keyboard else event.pos()
            self.project_context_requested.emit(item.data(Qt.UserRole), self.viewport().mapToGlobal(point))
        event.accept()

    def keyPressEvent(self, event):
        if event.matches(QKeySequence.Copy):
            names = [item.data(PROJECT_COPY_NAME_ROLE)
                     for item in sorted(self.selectedItems(), key=self.row)
                     if not item.isHidden()]
            names = [name for name in names if name]
            if names:
                QApplication.clipboard().setText('\n'.join(names))
            event.accept()
            return
        super().keyPressEvent(event)

    def resizeEvent(self, event):
        if event.size().width() == event.oldSize().width():
            # QListView relayouts wrapped text on *any* resize, even in Fixed mode.
            # Keep its native geometry handling without invalidating unchanged row widths.
            QAbstractItemView.resizeEvent(self, event)
            self.viewport().update()
            return
        # 宽度变化会改变换行高度；按当前正在阅读的顶行定位，不借用选中行。
        item = self.itemAt(QPoint(2, 0))
        anchor_id = item.data(Qt.UserRole) if item else None
        anchor_top = self.visualItemRect(item).top() if item else 0
        super().resizeEvent(event)
        self.doItemsLayout()
        if anchor_id is not None and not self.verticalScrollBar().isSliderDown():
            item = next((self.item(i) for i in range(self.count())
                         if self.item(i).data(Qt.UserRole) == anchor_id), None)
            if item is not None:
                self.scrollToItem(item, QAbstractItemView.PositionAtTop)
                offset = max(anchor_top, 1 - self.visualItemRect(item).height())
                self.verticalScrollBar().setValue(self.verticalScrollBar().value() - offset)


class ProjectPopup(QFrame):
    """项目清单的次要控件在独立弹层中使用，不占用列表空间。"""

    def __init__(self, parent, trigger, title, *, max_width=480, align_right=False):
        super().__init__(parent, Qt.Popup)
        self.trigger = trigger
        self.max_width = max_width
        self.align_right = align_right
        self.setObjectName('surface')
        self.setAccessibleName(title)
        self.setWindowTitle(title)
        self.setAttribute(Qt.WA_NoMouseReplay)
        apply_to(self)

    def showEvent(self, event):
        self.setFixedWidth(min(self.max_width, self.parentWidget().width() - 24))
        self.adjustSize()
        bounds = self.parentWidget().rect()
        origin = self.parentWidget().mapToGlobal(bounds.topLeft())
        anchor_x = self.trigger.width() if self.align_right else 0
        anchor = self.trigger.mapToGlobal(QPoint(anchor_x, self.trigger.height()))
        left = anchor.x() - self.width() if self.align_right else anchor.x()
        x = min(max(origin.x() + 12, left), origin.x() + bounds.width() - self.width() - 12)
        y = min(anchor.y() + 4, origin.y() + bounds.height() - self.height() - 12)
        self.move(x, max(origin.y() + 12, y))
        super().showEvent(event)

    def hideEvent(self, event):
        with QSignalBlocker(self.trigger):
            self.trigger.setChecked(False)
        super().hideEvent(event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.hide()
            event.accept()
        else:
            super().keyPressEvent(event)


def standard_list_scrolling(widget):
    """采用 Qt 官方滚动条和 Windows 标准样式，保留原生拖动、箭头及键盘行为。"""
    if getattr(widget, '_workbox_native_scroll', False):
        configure_native_scroll(widget)
        if isinstance(widget, WorkbenchListWidget):
            widget.setUniformItemSizes(False)
        # 库仍持有原Qt滚动条连接；只调整现有条，不替换或销毁它。
        for bar in (widget.verticalScrollBar(), widget.horizontalScrollBar()):
            apply_scrollbar(bar)
            bar.setTracking(True)
        widget.verticalScrollBar().setAccessibleName((widget.accessibleName() or '列表') + '滚动条')
        return
    widget.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
    widget.setHorizontalScrollMode(QAbstractItemView.ScrollPerPixel)
    if hasattr(widget,'setUniformItemSizes'):
        widget.setUniformItemSizes(not isinstance(widget, ProjectList))
    style = StandardScrollMetrics(QStyleFactory.create('Windows') or QStyleFactory.create('Fusion'))
    style.setParent(widget)
    widget._scrollbar_style = style
    bar = QScrollBar(Qt.Vertical, widget)
    bar.setStyle(style)
    bar.setAccessibleName((widget.accessibleName() or '列表') + '滚动条')
    widget.setVerticalScrollBar(bar)
    configure_project_vertical_scroll(widget)


def populate(widget, rows, caption, *, clear_selection=False):
    values = [(row['id'], caption(row)) for row in rows]
    row_by_id = {row['id']: row for row in rows}

    def project_metadata(item, pid, text):
        row = row_by_id[pid]
        raw_name = row.get('copy_name', row.get('name'))
        if item.data(PROJECT_COPY_NAME_ROLE) != raw_name:
            item.setData(PROJECT_COPY_NAME_ROLE, raw_name)
        markers = row.get('batch_markers') or []
        details = []
        for marker in markers:
            code = f"{marker.get('code', '')} ({marker.get('label', '')})"
            progress = batch_progress_details(marker)
            details.append(f'{code} {progress}' if progress else code)
        if row.get('batch_name'):
            details.append('原建项目录批次：' + row['batch_name'])
        description = text + ('\n批次：' + '；'.join(details) if details else '')
        added_date = row.get('added_on_label')
        if added_date:
            description += '\n新增日期：' + added_date
        changed = item.data(PROJECT_BATCH_MARKERS_ROLE) != markers
        if changed:
            item.setData(PROJECT_BATCH_MARKERS_ROLE, markers)
        if item.data(PROJECT_ADDED_DATE_ROLE) != added_date:
            item.setData(PROJECT_ADDED_DATE_ROLE, added_date)
            changed = True
        item.setToolTip(description)
        item.setData(Qt.AccessibleDescriptionRole, description)
        return changed
    previous = selected(widget)
    selected_ids = {item.data(Qt.UserRole) for item in widget.selectedItems()}
    bar = widget.verticalScrollBar()
    old_value = bar.value()
    anchor = widget.itemAt(QPoint(5, 5))
    anchor_id = anchor.data(Qt.UserRole) if anchor else None
    anchor_top = widget.visualItemRect(anchor).top() if anchor else 0
    if clear_selection:
        previous, selected_ids = None, set()
    same_order = [widget.item(i).data(Qt.UserRole) for i in range(widget.count())] == [pid for pid, _ in values]
    was_blocked = widget.blockSignals(True)
    try:
        if same_order:
            # 空轮询不重建模型，也不重新选择当前项，避免滚动回跳与拖动中断。
            changed = False
            for index, (_, text) in enumerate(values):
                item = widget.item(index)
                if item.text() != text:
                    item.setText(text)
                    item.setToolTip(text)
                    changed = True
                if isinstance(widget, ProjectList):
                    changed = project_metadata(item, values[index][0], text) or changed
                    name, _, details = text.partition('\n')
                    for role,value in ((PROJECT_NAME_ROLE,name),(PROJECT_DETAIL_ROLE,details)):
                        if item.data(role) != value:
                            item.setData(role,value)
                            changed = True
            if changed and isinstance(widget, ProjectList):
                widget.doItemsLayout()
                anchor = next((widget.item(i) for i in range(widget.count())
                               if widget.item(i).data(Qt.UserRole) == anchor_id), None)
                if anchor is not None:
                    widget.scrollToItem(anchor, QAbstractItemView.PositionAtTop)
                    bar.setValue(bar.value() - max(anchor_top, 1 - widget.visualItemRect(anchor).height()))
            if clear_selection:
                widget.setCurrentItem(None)
                widget.clearSelection()
                bar.setValue(0)
            return
        widget.clear()
        for pid, text in values:
            item = QListWidgetItem(text)
            item.setData(Qt.UserRole, pid)
            if isinstance(widget, ProjectList):
                name, _, details = text.partition('\n')
                item.setData(PROJECT_NAME_ROLE,name)
                item.setData(PROJECT_DETAIL_ROLE,details)
                project_metadata(item, pid, text)
            if not isinstance(widget, ProjectList):
                item.setSizeHint(QSize(0, 68))
            if not isinstance(widget, ProjectList):
                item.setToolTip(text)
            widget.addItem(item)
            if pid == previous:
                widget.setCurrentItem(item)
        for index in range(widget.count()):
            item = widget.item(index)
            item.setSelected(item.data(Qt.UserRole) in selected_ids)
        widget.doItemsLayout()
        if clear_selection:
            bar.setValue(0)
        else:
            anchor = next((widget.item(i) for i in range(widget.count()) if widget.item(i).data(Qt.UserRole) == anchor_id), None)
            if anchor is not None and widget.verticalScrollMode() == QAbstractItemView.ScrollPerPixel:
                widget.scrollToItem(anchor, QAbstractItemView.PositionAtTop)
                bar.setValue(bar.value() - anchor_top)
            else:
                bar.setValue(old_value)
    finally:
        widget.blockSignals(was_blocked)


class CompactPanel(DropSurface, QWidget):
    team_workspace_opened = Signal(object)
    data_changed = Signal()
    intake = Signal(object)
    state_requested = Signal(int, str)
    urgent_requested = Signal(int, bool)
    delivery_requested = Signal(int, object)
    board_delivery_requested = Signal(int)
    empty_delivery_requested = Signal(int)
    delivery_linkage_save_requested = Signal(str, str)
    delivery_linkage_retry_requested = Signal(int, str)
    board_file_drag_requested = Signal(int, object)
    site_delivery_sync_requested = Signal(int, str)
    copy_release_requested = Signal(int)
    copy_restore_requested = Signal(int,int)
    site_start_sync_requested = Signal(int)
    history_archive_requested = Signal(int, int)
    rename_requested = Signal(int, str)
    project_change_preview_requested = Signal(object, object)
    project_change_requested = Signal(object)
    bulk_requested = Signal(object, object)
    copied_pending_projects = Signal(object)
    bulk_delivery_requested = Signal(object)
    delete_requested = Signal(int)
    bulk_delete_requested = Signal(object)
    restore_deleted_requested = Signal(int)
    workspace_requested = Signal(int)
    scan_requested = Signal()
    approve_requested = Signal(int)
    bundle_requested = Signal(int, object)
    link_requested = Signal(int, int)
    paste_requested = Signal()
    files_requested = Signal()
    folder_requested = Signal(str)
    cancel_requested = Signal()
    quit_requested = Signal()
    update_requested = Signal()
    background_requested = Signal()
    task_text_requested = Signal(str, object, bool)
    classification_requested = Signal()
    pending_export_requested = Signal()
    personal_project_sync_requested = Signal(object)
    project_table_export_requested = Signal(object, str)

    def __init__(self, service, *, project_board_default=False):
        super().__init__()
        self.service = service
        self.window_shortcut = None
        self.busy = False
        self._delivery_queue_open = False
        self._delivery_pending = frozenset()
        self._delivery_failures = ()
        self.refreshing = False
        self._project_read_error = ''
        self._auxiliary_read_errors = {}
        self._detail_error_owner = None
        self._storage_notice = ''
        self._notice_message = ''
        self._notice_kind = 'persistent'
        self.current_project = None
        self.team_page = None
        self.team_page_container = None
        self.team_controller = None
        self._personal_site_workspace_active = False
        self.delivery_linkage_page = None
        self._project_rows = {}
        self._zip_scope = None
        self._zip_result_service = None
        self._zip_result_epoch = 0
        self._zip_page_active = False
        self._zip_reentry_pending = False
        self._zip_result_ids = frozenset()
        self._zip_menu_token = None
        self._project_board_mode = False
        self.project_scope = None
        self._requested_project_query = None
        self._project_query_generation = 0
        self._applied_project_generation = -1
        self._project_query_locked = False
        self._refresh_after_drag = False
        self.today_dialog = None
        self.setObjectName('manager')
        from workbox.updates.update_client import CURRENT_TAG
        self.setWindowTitle(f'WorkBox 工作箱 {CURRENT_TAG} · 项目管理')
        self.setWindowIcon(app_icon())
        apply_to(self)
        self.setAcceptDrops(True)
        self.resize(1200, 780)
        self.setMinimumSize(660, 480)
        shell = QVBoxLayout(self)
        shell.setContentsMargins(0, 0, 0, 0)
        shell.setSpacing(0)
        self.navigation = QFrame()
        self.navigation.setObjectName('topWorkspaceBar')
        self.navigation.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        nav = QHBoxLayout(self.navigation)
        nav.setContentsMargins(14, 6, 14, 6)
        nav.setSpacing(4)
        self.brand_row = QHBoxLayout()
        self.brand_row.setContentsMargins(0, 0, 0, 0)
        self.brand_row.setSpacing(10)
        self.brand_icon = QLabel()
        self.brand_icon.setStyleSheet('padding: 0px; border: 0px; background: transparent;')
        self.brand_icon.setAlignment(Qt.AlignCenter)
        self.brand_icon.setPixmap(app_icon().pixmap(26, 26))
        self.brand_icon.setFixedSize(26, 26)
        self.brand_icon.setAccessibleName('WorkBox 品牌图标')
        self.brand_icon.setToolTip('WorkBox 工作箱')
        self.brand_row.addWidget(self.brand_icon, 0, Qt.AlignHCenter)
        self.brand_label = label('WorkBox', 'brandName')
        self.brand_row.addWidget(self.brand_label)
        nav.addLayout(self.brand_row)
        nav.addSpacing(12)
        self.nav_projects = button('项目', 'nav')
        self.nav_projects.setIcon(FluentIcon.FOLDER)
        self.nav_zip = button('ZIP 归档', 'nav')
        self.nav_zip.setIcon(FluentIcon.ZIP_FOLDER)
        self.nav_review = button('待核对', 'nav')
        self.nav_review.setIcon(FluentIcon.EDIT)
        self.today_button = button('今日工作量 0', 'nav')
        self.today_button.setIcon(FluentIcon.CALENDAR)
        self.today_button.setCheckable(True)
        self.today_button.setAccessibleName('今日工作量')
        self.today_button.clicked.connect(self.show_today_deliveries)
        self.nav_team = button('团队交件', 'nav')
        self.nav_team.setObjectName('openTeamDelivery')
        self.nav_team.setIcon(FluentIcon.SEND)
        self.nav_team.clicked.connect(lambda: self.open_team_delivery())
        self.nav_controls = [(self.nav_projects, '项目'),
                             (self.today_button, '今日工作量'), (self.nav_team, '团队交件'), (self.nav_zip, 'ZIP 归档'),
                             (self.nav_review, '待核对')]
        # 保留原页与按钮回调，ZIP 统一从高级设置进入。
        self.nav_zip.setParent(self.navigation)
        self.nav_zip.setToolTip('ZIP 归档')
        self.nav_zip.setAccessibleName('ZIP 归档')
        self.nav_zip.hide()
        for control, caption in self.nav_controls:
            control.setProperty('softSelection', True)
            control.setMinimumWidth(0)
            control.setToolTip(caption)
            control.setAccessibleName(caption)
            nav.addWidget(control)
        nav.addStretch()
        shell.addWidget(self.navigation)
        self.workbench = QWidget()
        self.workbench.setObjectName('workbenchCanvas')
        shell.addWidget(self.workbench, 1)
        layout = self.workbench_layout = QVBoxLayout(self.workbench)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.header_surface = QFrame()
        self.header_surface.setObjectName('workbenchHeader')
        top = QHBoxLayout(self.header_surface)
        top.setContentsMargins(18, 14, 18, 14)
        top.setSpacing(12)
        self.page_title = label('项目', 'pageTitle')
        self.page_title.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.page_title.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        top.addWidget(self.page_title, 1)
        self.paste_button = button('粘贴消息')
        self.paste_button.setProperty('workboxRole', 'secondary')
        self.paste_button.setIcon(FluentIcon.PASTE)
        self.checklist_button = button('名单核对')
        self.checklist_button.setProperty('workboxRole', 'secondary')
        self.checklist_button.setAccessibleName('导入名单核对项目与材料')
        self.checklist_button.setToolTip('导入 Excel / CSV / TSV，对照已有项目和材料缺项；不新建项目。')
        self.checklist_button.clicked.connect(self.open_checklist)
        self.checklist_dialog = None
        self.files_button = button('收进文件', True)
        self.files_button.setIcon(FluentIcon.ADD)
        self.paste_button.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
        self.files_button.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
        self.settings_button = button('高级设置', 'nav-menu')
        self.settings_button.setAccessibleName('高级设置')
        self.settings_button.setCheckable(False)
        self.settings_button.setIcon(FluentIcon.SETTING)
        self.appearance_button = button('外观', 'nav-menu')
        self.appearance_button.setCheckable(False)
        self.appearance_button.setAccessibleName('外观主题')
        self.appearance_button.setToolTip('切换主题或字号，只改变界面外观。')
        theme_menu = QMenu(self.appearance_button)
        self.theme_actions = {}
        theme_group = QActionGroup(theme_menu)
        theme_group.setExclusive(True)
        for key, caption in (('light', '浅色'), ('dark', '深色'), ('system', '跟随系统')):
            action = theme_menu.addAction(caption)
            action.setCheckable(True)
            action.setData(key)
            theme_group.addAction(action)
            action.triggered.connect(lambda _checked=False, mode=key: self.change_theme(mode))
            self.theme_actions[key] = action
        theme_menu.addSeparator()
        font_menu = self.font_scale_menu = QMenu('界面字号', theme_menu)
        theme_menu.addMenu(font_menu)
        font_control = QWidget(font_menu)
        font_control.setMinimumWidth(238)
        font_layout = QVBoxLayout(font_control)
        font_layout.setContentsMargins(12, 8, 12, 8)
        font_layout.setSpacing(4)
        self.font_scale_sample = QLabel(font_control)
        self.font_scale_sample.setFixedHeight(27)
        self.font_scale_sample.setAlignment(Qt.AlignCenter)
        font_layout.addWidget(self.font_scale_sample)
        slider = self.font_scale_slider = QSlider(Qt.Horizontal, font_control)
        slider.setRange(MIN_FONT_SCALE, MAX_FONT_SCALE)
        slider.setSingleStep(1)
        slider.setPageStep(5)
        slider.setFocusPolicy(Qt.StrongFocus)
        slider.setAccessibleName('界面字号（百分比）')
        slider.setAccessibleDescription('左右方向键每次调整百分之一，拖动时预览，松手后应用')
        slider.setToolTip('拖动预览，松手后应用到整个界面')
        font_layout.addWidget(slider)
        font_action = QWidgetAction(font_menu)
        font_action.setDefaultWidget(font_control)
        font_menu.addAction(font_action)
        self._font_scale_timer = QTimer(self)
        self._font_scale_timer.setSingleShot(True)
        self._font_scale_timer.setInterval(90)
        self._font_scale_timer.timeout.connect(self._commit_font_scale)
        slider.sliderPressed.connect(self._font_scale_timer.stop)
        slider.valueChanged.connect(self._preview_font_scale)
        slider.sliderReleased.connect(self._commit_font_scale)
        self.appearance_button.setMenu(theme_menu)
        theme_menu.aboutToShow.connect(self.sync_theme_menu)
        theme_signal().connect(self.sync_theme_menu)
        font_scale_signal().connect(self.sync_theme_menu)
        self.sync_theme_menu()
        top.addStretch()
        top.addWidget(self.paste_button)
        self.checklist_button.setParent(self.header_surface)
        self.checklist_button.hide()
        top.addWidget(self.files_button)
        self.nav_controls.append((self.settings_button, '高级设置'))
        self.appearance_button.setIcon(FluentIcon.PALETTE)
        self.appearance_button.setParent(self.navigation)
        self.appearance_button.hide()
        for control, caption in self.nav_controls[-1:]:
            control.setToolTip(caption)
            control.setMinimumWidth(0)
            nav.addWidget(control)
        layout.addWidget(self.header_surface)
        self.search = QLineEdit()
        self.search.setMaxLength(1000)
        self.search.setPlaceholderText('搜索项目、备注、批次或 ZIP 名称')
        self.search.setAccessibleName('搜索项目、备注、批次或 ZIP 名称')
        self.search.setClearButtonEnabled(True)
        self.search.setMinimumHeight(32)
        self.search.setMinimumWidth(100)
        top.insertWidget(1, self.search, 2)
        self.notice = label('', 'notice')
        self.notice.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.notice.setMaximumHeight(72)
        self.notice.hide()
        self._notice_pages = ()
        self._notice_timer = QTimer(self)
        self._notice_timer.setSingleShot(True)
        self._notice_timer.setInterval(6500)
        self._notice_timer.timeout.connect(lambda: self.show_notice(''))
        layout.addWidget(self.notice)
        self.delivery_queue_status = button('')
        self.delivery_queue_status.setObjectName('deliveryQueueStatus')
        self.delivery_queue_status.setProperty('workboxRole', 'secondary')
        self.delivery_queue_status.hide()
        self.delivery_queue_status.clicked.connect(self._show_delivery_queue_details)
        self.tabs = QTabWidget()
        self.tabs.setObjectName('workbenchPages')
        self.tabs.tabBar().hide()
        self.tabs.setFocusPolicy(Qt.NoFocus)
        self.nav_projects.clicked.connect(self.show_projects_page)
        self.nav_zip.clicked.connect(lambda: self.tabs.setCurrentIndex(1))
        self.nav_review.clicked.connect(lambda: self.tabs.setCurrentIndex(2))
        for control in (self.nav_projects, self.nav_zip, self.nav_review):
            control.clicked.connect(self.sync_navigation)
        self.tabs.currentChanged.connect(self.sync_navigation)
        layout.addWidget(self.tabs, 1)
        projects = QWidget()
        pl = self.project_page_layout = QVBoxLayout(projects)
        pl.setContentsMargins(14, 14, 14, 12)
        pl.setSpacing(12)
        self.project_scope_tools = QWidget()
        scope_tools = QVBoxLayout(self.project_scope_tools)
        scope_tools.setContentsMargins(0, 0, 0, 0)
        scope_tools.setSpacing(4)
        self.status_group = QButtonGroup(self)
        self.status_buttons = {}
        self.status_segments = StatusSegments()
        setCustomStyleSheet(self.status_segments, control_style('light', 'segments'),
                            control_style('dark', 'segments'))
        self.status_segments.setMinimumWidth(0)
        self.status_segments.setAccessibleName('项目状态筛选')
        for index, state in enumerate((None, *STATUSES)):
            route = state or 'all'
            item = self.status_segments.addItem(route, (state or '全部') + '\n—')
            item.setAccessibleDescription('件数尚未读取。')
            setCustomStyleSheet(item, control_style('light', 'segments'), control_style('dark', 'segments'))
            item.setObjectName('statusFilterItem')
            item.setCheckable(True)
            self.status_group.addButton(item, index)
            self.status_buttons[state] = item
            item.toggled.connect(lambda checked, key=route: self.status_segments.setCurrentItem(key) if checked else None)
            item.clicked.connect(self._refresh_project_filters)
        self.status_segments.currentItemChanged.connect(
            lambda key: self.status_buttons[None if key == 'all' else key].setChecked(True))
        scope_tools.addWidget(self.status_segments)
        self.status_buttons[None].setChecked(True)
        self.status_buttons['待交付'].setToolTip('普通文件成功收录后设为待交付。' + zip_delivery_hint(service.workspaces.settings()))
        self.status_buttons['已交付'].setToolTip(zip_delivery_hint(service.workspaces.settings()))
        self.batch_filter = QComboBox()
        self.batch_filter.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.batch_filter.setMinimumContentsLength(8)
        self.batch_filter.setMinimumWidth(0)
        self.batch_filter.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.batch_filter.setAccessibleName('批次筛选')
        self.project_filter_button = button('更多筛选', 'filter')
        self.project_filter_button.setObjectName('projectFilterToggle')
        self.project_filter_button.setToolTip('筛选批次、类型、归档范围、截止日期和加急项目')
        top.insertWidget(2, self.project_filter_button)
        self.clear_project_filters = button('清除')
        self.clear_project_filters.setObjectName('clearProjectFilters')
        self.clear_project_filters.setAccessibleName('清除附加项目筛选')
        self.clear_project_filters.setToolTip('清除批次、归档范围、截止日期、类型和加急筛选')
        self.clear_project_filters.hide()
        top.insertWidget(3, self.clear_project_filters)
        self.added_date_filter = ProjectDateFilter(self)
        date_row = QHBoxLayout()
        date_row.setSpacing(8)
        self.project_count_context = label('首次记录\n日常项目', 'subtle')
        date_row.addWidget(self.project_count_context)
        date_row.addWidget(self.added_date_filter, 1)
        scope_tools.insertLayout(0, date_row)
        self.project_list_heading = label('项目清单', 'queueHeader')
        self.pending_export_button = button('导出名单')
        self.pending_export_button.setObjectName('pendingProjectExport')
        self.pending_export_button.setAccessibleName('导出全部待开发项目名称')
        export_scope = '导出全部未归档、未删除的待开发项目名称，不含网页已完成项目。搜索、批次和其他筛选不影响导出。'
        self.pending_export_button.setToolTip(export_scope)
        self.pending_export_button.setAccessibleDescription(export_scope)
        self.pending_export_button.clicked.connect(self.pending_export_requested)
        self.pending_export_button.setParent(self)
        self.pending_export_button.hide()
        self.project_export_button = button('导出项目表')
        self.project_export_button.setAccessibleName('导出项目表')
        self.project_export_button.setToolTip('将当前筛选结果或所选项目导出为 Excel；仅导出表格，不改变项目。')
        self.project_export_menu = QMenu(self.project_export_button)
        self.project_export_button.setMenu(self.project_export_menu)
        self.project_export_filtered_action = self.project_export_menu.addAction('导出当前筛选结果（0项）')
        self.project_export_filtered_action.triggered.connect(lambda: self.request_project_table_export('filtered'))
        self.project_export_checked_action = self.project_export_menu.addAction('导出所选项目（0项）')
        self.project_export_checked_action.triggered.connect(lambda: self.request_project_table_export('checked'))
        self.project_export_menu.addSeparator()
        self.pending_export_action = self.project_export_menu.addAction('全部待开发名单（仅名称）')
        self.pending_export_action.setToolTip(export_scope)
        self.pending_export_action.triggered.connect(self.pending_export_button.click)
        self.project_export_menu.aboutToShow.connect(self.sync_project_export_actions)
        self.project_filter_panel = ProjectPopup(self, self.project_filter_button, '更多筛选')
        views = QGridLayout(self.project_filter_panel)
        views.setContentsMargins(12, 12, 12, 12)
        views.setSpacing(8)
        self.archive_filter = QComboBox()
        self.archive_filter.setAccessibleName('项目归档筛选')
        for caption, value in (('日常项目', False), ('已归档', True), ('全部项目', None), ('已删除', 'deleted')):
            self.archive_filter.addItem(caption, value)
        self.due_filter = QComboBox()
        self.due_filter.setAccessibleName('截止日期筛选')
        for caption, value in (('所有日期', None), ('已逾期', 'overdue'), ('今天截止', 'today'), ('未来7天', 'week'), ('未设日期', 'unscheduled')):
            self.due_filter.addItem(caption, value)
        self.urgent_filter = QCheckBox('只看加急')
        self.type_filter = QComboBox()
        self.type_filter.setAccessibleName('项目类型筛选')
        self.type_filter.setMinimumWidth(0)
        self.type_filter.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.type_filter.setMinimumContentsLength(5)
        self.type_filter.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.type_filter.setToolTip('项目类型；与首次新增日期、状态和批次共同筛选。')
        self.type_filter.currentIndexChanged.connect(self._refresh_project_filters)
        views.addWidget(self.batch_filter, 0, 0)
        views.addWidget(self.type_filter, 0, 1)
        views.addWidget(self.archive_filter, 1, 0)
        views.addWidget(self.due_filter, 1, 1)
        views.addWidget(self.urgent_filter, 2, 0)
        self.project_filter_panel.hide()
        self.project_filter_button.toggled.connect(self.project_filter_panel.setVisible)
        self.clear_project_filters.clicked.connect(self.reset_project_filters)
        self.urgent_filter.setAccessibleName('只看加急')
        self.material_check_button = button('材料检查')
        self.material_check_button.setProperty('workboxRole', 'secondary')
        self.material_check_button.setIcon(FluentIcon.DOCUMENT)
        self.material_check_button.setAccessibleName('材料检查')
        self.material_check_button.setToolTip('检查所选项目的材料与缺项（Alt+M）；不改变交付状态。')
        self.material_check_button.setShortcut('Alt+M')
        self.material_check_button.clicked.connect(lambda: self.open_material_check(self.current_project['id']) if self.current_project else None)
        self.change_type_button = button('修改类型…')
        self.change_type_button.setProperty('workboxRole', 'secondary')
        self.change_type_button.setAccessibleName('修改所选项目的类型')
        self.change_type_button.setToolTip('修改当前选中项目的类型；批量选择时应用到所选项目。也可管理自定义类型。')
        self.change_type_button.clicked.connect(self.change_selected_project_types)
        self.intake_log_button = button('收录记录')
        self.intake_log_button.setProperty('workboxRole', 'secondary')
        self.intake_log_button.setAccessibleName('收录记录')
        self.intake_log_button.setToolTip('查看普通文件收录结果、所属项目与判断依据')
        self.intake_log_button.clicked.connect(self.show_intake_log)
        self.project_list = ProjectList(show_batch_progress=False)
        self.project_list.setObjectName('projectList')
        self.project_list.setMinimumHeight(72)
        self.project_list.setAccessibleName('项目列表')
        self.project_list.setAccessibleDescription(
            'Ctrl 点选增减项目，Shift 连选，Ctrl+A 全选当前结果。双击打开工作文件夹，右键或按菜单键管理。')
        standard_list_scrolling(self.project_list)
        self.empty = label('还没有项目。把消息拖到悬浮球，或点击「粘贴消息」。', 'subtle')
        self.project_splitter = QSplitter(Qt.Horizontal)
        self.project_splitter.setAccessibleName('项目与文档分栏')
        self.project_splitter.setChildrenCollapsible(False)
        self.project_splitter.setHandleWidth(8)
        self.project_splitter.setObjectName('projectWorkspaceSplit')
        project_side = self.project_side = QFrame()
        project_side.setObjectName('projectSurface')
        project_layout = self.project_card_layout = QVBoxLayout(project_side)
        project_layout.setContentsMargins(10,10,10,10)
        project_layout.setSpacing(8)
        self.project_queue_header = QFrame()
        self.project_queue_header.setObjectName('projectQueueHeader')
        project_heading = QHBoxLayout(self.project_queue_header)
        project_heading.setContentsMargins(0, 0, 0, 0)
        project_heading.setSpacing(8)
        project_heading.addWidget(self.project_list_heading, 1)
        self.project_detail_button = button('查看文件')
        self.project_detail_button.setAccessibleName('查看所选项目的文件')
        self.project_detail_button.setToolTip('查看所选项目的文件（Enter）')
        self.project_detail_button.hide()
        project_heading.addWidget(self.project_detail_button)
        project_heading.addWidget(self.project_export_button)
        self.select_all_button = button('全选')
        self.select_all_button.setAccessibleName('全选当前结果')
        self.select_all_button.setToolTip('全选当前结果（Ctrl+A）')
        self.bulk_tools_button = button('批量操作')
        self.bulk_tools_button.setCheckable(True)
        self.project_selection_tools = QStackedWidget()
        self.project_selection_tools.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.project_selection_tools.addWidget(self.select_all_button)
        self.project_selection_tools.addWidget(self.bulk_tools_button)
        project_heading.addWidget(self.project_selection_tools)
        project_layout.addWidget(self.project_queue_header)
        self.project_queue_tools = QWidget()
        self.project_queue_tools.setObjectName('projectQueueTools')
        queue_tools = QVBoxLayout(self.project_queue_tools)
        queue_tools.setContentsMargins(0, 0, 0, 0)
        queue_tools.setSpacing(8)
        queue_tools.addWidget(self.project_scope_tools)
        self.active_project_filters = QWidget()
        active_filters = QGridLayout(self.active_project_filters)
        active_filters.setContentsMargins(0, 0, 0, 0)
        active_filters.setSpacing(4)
        self.project_filter_chips = {}
        for number, key in enumerate(('batch', 'archive', 'due', 'urgent', 'type')):
            chip = button('')
            chip.setObjectName('filterChip')
            chip.setMinimumWidth(0)
            chip.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
            chip.clicked.connect(lambda _checked=False, value=key: self.clear_project_filter(value))
            active_filters.addWidget(chip, number // 2, number % 2, Qt.AlignLeft)
            chip.hide()
            self.project_filter_chips[key] = chip
        self.active_project_filters.hide()
        queue_tools.addWidget(self.active_project_filters)
        self.batch_progress_summary = label('', 'subtle', True)
        self.batch_progress_summary.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.batch_progress_summary.hide()
        views.addWidget(self.batch_progress_summary, 3, 0, 1, 2)
        project_layout.addWidget(self.project_queue_tools)
        self.intake_log_button.setParent(project_side)
        self.intake_log_button.hide()
        self.empty.setWordWrap(True)
        project_layout.addWidget(self.empty)
        self.empty_clear_filters_button = button('清除筛选')
        self.empty_clear_filters_button.setAccessibleName('清除所有项目筛选')
        self.empty_clear_filters_button.setToolTip('清除搜索、状态、批次、新增日期、类型和附加筛选，返回日常项目。')
        self.empty_clear_filters_button.clicked.connect(self.clear_all_project_filters)
        self.empty_clear_filters_button.hide()
        project_layout.addWidget(self.empty_clear_filters_button, 0, Qt.AlignLeft)
        self.deleted_note = label('原文件、归档和交付记录保留。', 'subtle', True)
        self.deleted_note.hide()
        project_layout.addWidget(self.deleted_note)
        project_layout.addWidget(self.project_list,1)
        document_side = self.document_side = QFrame()
        document_side.setObjectName('documentSurface')
        document_side.setMinimumWidth(350)
        document_layout = self.document_card_layout = QVBoxLayout(document_side)
        document_layout.setContentsMargins(14,12,14,10)
        document_layout.setSpacing(10)
        self.project_back_button = button('返回项目清单')
        self.project_back_button.setObjectName('projectBackButton')
        self.project_back_button.setIcon(FluentIcon.RETURN)
        self.project_back_button.clicked.connect(self.show_project_queue)
        self.project_back_button.hide()
        self.header_surface.layout().insertWidget(1, self.project_back_button)
        self.project_title = label('', 'selectedProjectName', True)
        self.project_title.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.document_heading = QWidget()
        self.document_heading.setObjectName('documentHeading')
        document_heading = QHBoxLayout(self.document_heading)
        document_heading.setContentsMargins(0, 0, 0, 0)
        document_heading.addWidget(self.project_title, 1)
        self.project_status_badge = label('', 'projectStatusBadge')
        self.project_status_badge.setSizePolicy(QSizePolicy.Minimum, QSizePolicy.Fixed)
        self.project_status_badge.setAccessibleName('所选项目当前状态')
        self.project_status_badge.hide()
        document_heading.addWidget(self.project_status_badge, 0, Qt.AlignTop)
        document_layout.addWidget(self.document_heading)
        self.project_metadata = label('', 'projectMetadata', True)
        self.project_metadata.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.project_metadata.hide()
        document_layout.addWidget(self.project_metadata)
        self.project_actions_button = button('项目操作')
        self.project_actions_button.setProperty('workboxRole', 'secondary')
        self.project_actions_button.setAccessibleName('所选项目操作')
        self.project_actions_button.setToolTip('开发状态、备注与日期、改名、交付和归档')
        self.project_actions_button.clicked.connect(self._open_selected_project_menu)
        self.project_actions_row = QWidget()
        self.project_actions_row.setObjectName('projectDetailActions')
        project_actions = QHBoxLayout(self.project_actions_row)
        project_actions.setContentsMargins(0, 0, 0, 0)
        project_actions.setSpacing(6)
        project_actions.addWidget(self.material_check_button)
        self.material_check_button.hide()
        self.open_workspace_button = button('打开工作目录')
        self.open_workspace_button.setIcon(FluentIcon.FOLDER)
        self.open_workspace_button.setAccessibleName('打开所选项目工作目录')
        self.open_workspace_button.clicked.connect(
            lambda: self.open_project_workspace(self.current_project['id']) if self.current_project else None)
        project_actions.addWidget(self.open_workspace_button)
        project_actions.addStretch()
        self.confirm_delivery_button = button('确认交付', True)
        self.confirm_delivery_button.setAccessibleName('确认所选项目交付')
        self.confirm_delivery_button.clicked.connect(
            lambda: self.confirm_delivery(self.current_project['id']) if self.current_project else None)
        self.confirm_delivery_button.hide()
        project_actions.addWidget(self.confirm_delivery_button)
        project_actions.addWidget(self.project_actions_button)
        document_layout.addWidget(self.project_actions_row)
        from workbox.desktop.project_documents_ui import ProjectDocumentsPane
        self.document_pane = ProjectDocumentsPane(service)
        self.document_pane.folder_requested.connect(self.folder_requested)
        self.document_pane.history_archive_requested.connect(self.archive_document)
        self.document_pane.team_requested.connect(self.open_team_delivery)
        document_layout.addWidget(self.document_pane, 1)
        self.project_splitter.addWidget(project_side)
        self.project_splitter.addWidget(document_side)
        self.project_splitter.setStretchFactor(0,0)
        self.project_splitter.setStretchFactor(1,1)
        self.project_splitter.setSizes([360,800])
        self._project_split_manual = False
        self._project_narrow = False
        self._project_detail_open = False
        self._project_wide_sizes = None
        self._project_queue_anchor = None
        self.project_splitter.splitterMoved.connect(self._remember_project_split)
        self.project_splitter.handle(1).setToolTip('左右拖动，调整项目与文件区域宽度')
        self.project_view_header = QWidget()
        self.project_view_tools = QHBoxLayout(self.project_view_header)
        self.project_view_tools.setContentsMargins(0, 0, 0, 0)
        self.project_view_tools.setSpacing(6)
        self.project_view_header.hide()
        pl.addWidget(self.project_view_header)
        self.project_query_notice = label('筛选结果尚未更新，旧项目暂不可操作。', 'subtle')
        self.project_query_notice.setAccessibleName('项目筛选状态')
        self.project_query_notice.hide()
        pl.addWidget(self.project_query_notice)
        self.project_board = ProjectBoard()
        self.project_board.project_requested.connect(self.open_board_project)
        self.project_board.project_title_clicked.connect(self.switch_board_project)
        self.project_board.delivery_requested.connect(self.deliver_from_board)
        self.project_board.file_drag_requested.connect(self._drag_from_board)
        self.project_board.context_requested.connect(self.show_project_context_menu)
        self.project_board.rework_requested.connect(self.request_site_rework)
        self.project_board.selection_changed.connect(self.update_actions)
        self.project_board.copy_requested.connect(self.copy_board_project_names)
        self.project_view_stack = QStackedWidget()
        self.project_view_stack.setFrameShape(QFrame.NoFrame)
        self.project_view_stack.setContentsMargins(0, 0, 0, 0)
        self.project_view_stack.layout().setContentsMargins(0, 0, 0, 0)
        self.project_view_stack.addWidget(self.project_board)
        self.project_view_stack.addWidget(self.project_splitter)
        self.project_view_stack.setCurrentWidget(self.project_splitter)
        self.project_splitter.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Expanding)
        pl.addWidget(self.project_view_stack, 1)
        self.bulk_bar = ProjectPopup(self, self.bulk_tools_button, '批量操作', max_width=360, align_right=True)
        bulk_layout = QVBoxLayout(self.bulk_bar)
        bulk_layout.setContentsMargins(10, 8, 10, 8)
        bulk_layout.setSpacing(6)
        selection = QHBoxLayout()
        selection.setSpacing(6)
        self.selection_count = label('已选 0 项', 'subtle')
        self.clear_selection_button = button('清空')
        self.clear_selection_button.setAccessibleName('清空选择')
        self.clear_selection_button.setToolTip('清空选择')
        self.bulk_select_all_button = button('全选')
        self.bulk_select_all_button.setAccessibleName('全选当前结果')
        selection.addWidget(self.selection_count)
        selection.addWidget(self.bulk_select_all_button)
        selection.addWidget(self.clear_selection_button)
        selection.addWidget(self.change_type_button)
        selection.addStretch()
        bulk_layout.addLayout(selection)
        bulk_actions = QHBoxLayout()
        bulk_actions.setSpacing(6)
        self.bulk_action = QComboBox()
        self.bulk_action.setAccessibleName('对所选项目执行的操作')
        self.bulk_action.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.bulk_action.setMinimumContentsLength(10)
        self.bulk_action.currentTextChanged.connect(self.bulk_action.setToolTip)
        for caption, value in (
            ('设为待开发', 'status:待开发'), ('设为开发中', 'status:开发中'),
            ('设为待交付', 'status:待交付'), ('设为已交付…', 'deliver'), ('标记加急', 'urgent'),
            ('取消加急', 'normal'), ('归档所选项目', 'archive'), ('恢复所选项目', 'restore'),
        ):
            self.bulk_action.addItem(caption, value)
        self.bulk_apply = button('应用', True)
        self.bulk_apply.setAccessibleName('应用到所选项目')
        self.bulk_apply.setToolTip('应用到所选项目')
        bulk_actions.addWidget(self.bulk_action)
        bulk_actions.addWidget(self.bulk_apply)
        bulk_actions.addStretch()
        bulk_layout.addLayout(bulk_actions)
        self.bulk_bar.hide()
        self.bulk_tools_button.toggled.connect(self.bulk_bar.setVisible)
        self.tabs.addTab(projects, '项目')
        zips = QWidget()
        zl = QVBoxLayout(zips)
        zl.setContentsMargins(12, 8, 12, 8)
        zl.setSpacing(5)
        self.unmatched = QCheckBox('只看待关联 ZIP')
        zip_head = QHBoxLayout()
        zip_head.addWidget(self.unmatched)
        zip_head.addStretch()
        self.sources_button = button('监视详情')
        zip_head.addWidget(self.sources_button)
        self.sources_button.hide()
        self.zip_menu_button = button('ZIP 操作')
        self.zip_menu_button.setObjectName('zipActionsButton')
        self.zip_menu = QMenu(self.zip_menu_button)
        self.zip_menu_button.setMenu(self.zip_menu)
        self.zip_menu.aboutToShow.connect(self._pin_zip_menu_selection)
        self.zip_locate_action = self.zip_menu.addAction('定位文件夹', lambda: self._run_zip_menu_action(self.locate_zip))
        self.approve_action = self.zip_menu.addAction('标记可用版本', lambda: self._run_zip_menu_action(self.approve_package))
        self.zip_menu.addSeparator()
        self.scan_action = self.zip_menu.addAction('检查归档', self.request_zip_scan)
        self.zip_menu.addAction('打开归档根目录',
                                lambda: self.folder_requested.emit(service.workspaces.settings()['archive_root']))
        zip_head.addWidget(self.zip_menu_button)
        zl.addLayout(zip_head)
        self.archive_status = label('', 'subtle')
        self.archive_status.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.archive_status.hide()
        zl.addWidget(self.archive_status)
        self.zip_list = WorkbenchListWidget()
        self.zip_list.setAccessibleName('ZIP 文件列表')
        zl.addWidget(self.zip_list, 1)
        row = QHBoxLayout()
        self.link_button = button('选择对应项目', True)
        self.recognize_button = button('识别包内项目', True)
        row.addWidget(self.link_button)
        row.addWidget(self.recognize_button)
        row.addStretch()
        zl.addLayout(row)
        self.tabs.addTab(zips, 'ZIP 库')
        pending = QWidget()
        rl = QVBoxLayout(pending)
        rl.setContentsMargins(12, 8, 12, 8)
        rl.setSpacing(5)
        self.review_empty = label('没有待核对的消息。', 'subtle')
        rl.addWidget(self.review_empty)
        self.receipt_list = WorkbenchListWidget()
        self.receipt_list.setAccessibleName('待核对文字')
        rl.addWidget(self.receipt_list, 1)
        review_row = QHBoxLayout()
        self.review_button = button('核对并收录', True)
        self.dismiss_button = button('不是项目，忽略')
        review_row.addWidget(self.review_button)
        review_row.addWidget(self.dismiss_button)
        review_row.addStretch()
        rl.addLayout(review_row)
        self.tabs.addTab(pending, '待核对')
        self.footer_surface = QFrame()
        self.footer_surface.setObjectName('workbenchFooter')
        footer = QHBoxLayout(self.footer_surface)
        footer.setContentsMargins(14, 2, 14, 4)
        # Queue visibility must not insert a row above the project views.
        footer.addWidget(self.delivery_queue_status)
        footer.addStretch()
        self.update_button = button('检查更新', 'nav')
        self.update_button.setCheckable(False)
        self.update_button.setIcon(FluentIcon.UPDATE)
        self.update_button.setAccessibleName('检查更新')
        self.update_button.setToolTip('检查新版本，选择更新后自动下载、备份并重启。')
        self.update_button.clicked.connect(self.update_requested)
        self.update_button.setParent(self.footer_surface)
        self.update_button.hide()
        self.setTabOrder(self.today_button, self.settings_button)
        self.setTabOrder(self.settings_button, self.search)
        self.help_button = button('使用指南')
        self.help_button.setAccessibleName('使用指南')
        self.help_button.setObjectName('使用指南')
        self.help_button.setToolTip('查看当前模式、保存位置和操作方法，不改变设置。')
        self.help_button.clicked.connect(self.show_quick_start)
        footer.addWidget(self.help_button)
        self.help_button.hide()
        self.cancel_button = button('取消处理')
        self.cancel_button.hide()
        self.exit_button = button('退出')
        self.exit_button.setToolTip('完全关闭 WorkBox，停止自动归档；下次需重新启动。')
        self.background_button = button('后台运行')
        self.background_button.setToolTip('隐藏面板和悬浮球，继续自动归档；可从系统托盘重新打开。')
        footer.addWidget(self.cancel_button)
        footer.addWidget(self.background_button)
        footer.addWidget(self.exit_button)
        for control in (self.update_button, self.help_button, self.background_button, self.exit_button):
            control.setProperty('workboxRole', 'secondary')
        layout.addWidget(self.footer_surface)
        self.paste_button.clicked.connect(self.paste_requested)
        self.files_button.clicked.connect(self.files_requested)
        self.sources_button.clicked.connect(self.show_sources)
        self.recognize_button.clicked.connect(self.recognize_package)
        self.zip_list.itemSelectionChanged.connect(self._zip_selection_changed)
        self.exit_button.clicked.connect(self.quit_requested)
        self.background_button.clicked.connect(self.background_requested)
        self.cancel_button.clicked.connect(self.cancel_requested)
        self.search.textChanged.connect(self._search_changed)
        self.batch_filter.currentIndexChanged.connect(self._refresh_project_filters)
        self.added_date_filter.changed.connect(self._refresh_project_filters)
        self.unmatched.toggled.connect(self._zip_filter_changed)
        self.project_list.itemSelectionChanged.connect(self.select_project)
        self.project_list.currentItemChanged.connect(self._preview_current_project)
        self.project_list.itemClicked.connect(self._remember_clicked_project_detail)
        self.project_list.itemActivated.connect(self.show_project_detail)
        self.project_detail_button.clicked.connect(self.show_project_detail)
        self.project_list.itemDoubleClicked.connect(
            lambda item: self.workspace_requested.emit(item.data(Qt.UserRole))
            if not self._project_query_locked and item.data(Qt.UserRole) in self._project_rows else None)
        self.project_list.project_context_requested.connect(self.show_project_context_menu)
        self.archive_filter.currentIndexChanged.connect(self._refresh_project_filters)
        self.due_filter.currentIndexChanged.connect(self._refresh_project_filters)
        self.urgent_filter.toggled.connect(self._refresh_project_filters)
        self.select_all_button.clicked.connect(self.select_all_projects)
        self.bulk_select_all_button.clicked.connect(self.select_all_projects)
        self.clear_selection_button.clicked.connect(self.clear_project_selection)
        self.bulk_apply.clicked.connect(self.apply_bulk)
        self.bulk_action.currentIndexChanged.connect(self.update_actions)
        self.link_button.clicked.connect(self.link_package)
        self.receipt_list.itemSelectionChanged.connect(self.update_actions)
        self.review_button.clicked.connect(self.review_text)
        self.receipt_list.itemDoubleClicked.connect(self.review_text)
        self.dismiss_button.clicked.connect(self.dismiss_text)
        for view in (self.zip_list, self.receipt_list):
            standard_list_scrolling(view)
        for view in (self.project_list, self.zip_list, self.receipt_list):
            view.verticalScrollBar().sliderReleased.connect(self._finish_scroll)
        for lane in self.project_board.lanes.values():
            lane.scroll.verticalScrollBar().sliderReleased.connect(self._finish_scroll)
        if project_board_default:
            self._enable_project_board()
        self._initial_read_completed = self.refresh()
        self.task_groups_page = None
        self.build_advanced_menu(theme_menu)
        self.sync_navigation()

    def can_reuse_initial_read(self):
        return (self._initial_read_completed is True and self.tabs.currentIndex() == 0
                and self._today_delivery_day == datetime.now(DELIVERY_TIMEZONE).date().isoformat())

    def build_advanced_menu(self, theme_menu):
        self.advanced_menu = QMenu(self.settings_button)
        self.advanced_actions = {}

        def add(key, caption, callback):
            action = self.advanced_menu.addAction(caption)
            action.triggered.connect(lambda _checked=False: callback())
            self.advanced_actions[key] = action

        # 普通禁用项保留 Windows 原生菜单里的分组标题；section 文字可能被样式隐藏。
        self.advanced_menu.addAction('工作与规则').setEnabled(False)
        add('settings', '工作设置…', lambda: self.edit_directories() if not self.business_page_busy() else None)
        add('original_login', '这是家自动登录…', self.show_original_login_settings)
        add('delivery_linkage', '交付联动', self.show_delivery_linkage_settings)
        add('classification', '归档分类', lambda: self.classification_requested.emit() if not self.business_page_busy() else None)
        self.advanced_menu.addSeparator()
        self.advanced_menu.addAction('核对与记录').setEnabled(False)
        add('checklist', '名单核对', self.checklist_button.click)
        add('review', '待核对', self.nav_review.click)
        add('intake_log', '收录记录', self.intake_log_button.click)
        add('zip', 'ZIP 归档库', self.nav_zip.click)
        add('sources', '监视详情', self.sources_button.click)
        self.advanced_menu.addSeparator()
        self.advanced_menu.addAction('应用').setEnabled(False)
        theme_menu.setTitle('外观')
        self.advanced_menu.addMenu(theme_menu)
        add('help', '使用指南', self.help_button.click)
        add('update', '检查更新', self.update_button.click)
        self.settings_button.setMenu(self.advanced_menu)
        self.advanced_menu.aboutToShow.connect(self.sync_advanced_actions)
        self.sync_advanced_actions()

    def business_page_busy(self):
        # 分类和交付页可占用工作槽，不一定设置面板的 busy。
        return self.busy or any(
            getattr(page, 'business_busy', getattr(page, 'worker', None) is not None)
            or getattr(page, '_shutting_down', False)
            for name in ('task_groups_page', 'archive_classification_page', 'today_dialog')
            if (page := getattr(self, name, None)) is not None)

    def sync_advanced_actions(self):
        # refresh/update_actions 在构造菜单前已会执行。
        actions = getattr(self, 'advanced_actions', {})
        busy = self.business_page_busy()
        for name in ('task_groups_page', 'archive_classification_page', 'today_dialog'):
            worker = getattr(getattr(self, name, None), 'worker', None)
            if hasattr(worker, 'finished') and not worker.property('workboxCompactBusyObserved'):
                worker.setProperty('workboxCompactBusyObserved', True)
                worker.finished.connect(self.business_worker_finished)
                if worker.isFinished():
                    self.business_worker_finished()
        self.scan_action.setEnabled(not busy)
        self.pending_export_button.setEnabled(not busy)
        self.sync_project_export_actions()
        for key in ('settings', 'original_login', 'delivery_linkage', 'classification'):
            if key in actions:
                available = True
                if key == 'classification':
                    available = hasattr(self.service, 'archive_classification')
                actions[key].setEnabled(not busy and available)
        for key, control in (('zip', self.nav_zip), ('review', self.nav_review),
                             ('checklist', self.checklist_button),
                             ('intake_log', self.intake_log_button), ('sources', self.sources_button),
                             ('help', self.help_button), ('update', self.update_button)):
            if key in actions:
                actions[key].setEnabled(control.isEnabled())

    def business_worker_finished(self):
        # 页面先消费结果并清空 worker，再恢复全局动作；只读导出不发业务 changed。
        QTimer.singleShot(0, self, self.update_actions)

    def request_zip_scan(self):
        if not self.business_page_busy():
            self.scan_requested.emit()

    def restore_team_start_page(self):
        """Restore as before; report whether startup may have touched team state."""
        from workbox.team_delivery.configuration import ORIGINAL_PROFILE_NAME
        from workbox.team_delivery.original_login_store import OriginalLoginStoreError

        directory = self.service.db.path.parent / '团队交件'
        credential = None
        unreadable = False
        try:
            credential = self._original_login_store().read()
        except OriginalLoginStoreError as error:
            self.show_notice(str(error))
            unreadable = True
        try:
            saved_original = (directory / ORIGINAL_PROFILE_NAME).is_dir()
            configured = (directory / 'workbox-url.txt').is_file()
        except OSError:
            return True
        if credential is not None:
            if self._prepare_team_delivery():
                controller = self.team_controller
                QTimer.singleShot(0, controller, lambda: controller.start_saved_original_login(credential))
        elif saved_original:
            if self._prepare_team_delivery():
                controller = self.team_controller
                QTimer.singleShot(0, controller, controller.resume_original_session)
        elif configured:
            self.open_team_delivery()
        return unreadable or credential is not None or saved_original or configured

    def _original_login_store(self):
        from workbox.team_delivery.application import LIVE_SITE_URL
        from workbox.team_delivery.original_login_store import OriginalLoginStore

        return OriginalLoginStore(self.service.db.path.parent, LIVE_SITE_URL)

    def show_original_login_settings(self):
        from workbox.team_delivery.original_login_settings import OriginalLoginSettings
        from workbox.team_delivery.original_login_store import OriginalLoginStoreError

        if self.business_page_busy() or (self.team_controller is not None
                                         and not self.team_controller.can_start_saved_original_login()):
            self.show_notice('当前操作尚未结束，请稍后设置这是家登录。')
            return
        try:
            store = self._original_login_store()
            try:
                current = store.read()
            except OriginalLoginStoreError:
                current = None
                self.show_notice('无法读取已保存的登录信息，可以重新填写。')
            username = current.username if current else None
            del current
            with transient_dialog(OriginalLoginSettings(username, self)) as dialog:
                if dialog.exec() != QDialog.Accepted:
                    return
                credential = dialog.credential
            if self.business_page_busy() or (self.team_controller is not None
                                             and not self.team_controller.can_start_saved_original_login()):
                self.show_notice('当前操作尚未结束，请稍后设置这是家登录。')
                return
            if credential is None:
                store.remove()
                if self.team_controller is not None:
                    self.team_controller.forget_saved_original_login()
                self.show_notice('已移除保存的账号和密码。')
                return
            if not self._prepare_team_delivery() or not self.team_controller.can_start_saved_original_login():
                return
            store.save(credential)
            if self.team_controller.start_saved_original_login(credential):
                self.show_notice('已保存登录信息，正在核对这是家。')
        except OriginalLoginStoreError as error:
            self.show_notice(str(error))

    def _show_saved_original_login_result(self, result, username):
        messages = {
            'ready': f'已用账号 {username} 登录这是家。',
            'unavailable': '暂时无法连接这是家，请稍后重试。',
            'manual-required': '这是家自动登录未完成。请核对账号和密码，或从「团队交件」点「打开这是家/登录」继续。',
        }
        self.show_notice(messages.get(result, messages['manual-required']))

    def _prepare_team_delivery(self):
        if self.team_page is None:
            from workbox.team_delivery.application import IntakeController, LIVE_SITE_URL
            from workbox.team_delivery.configuration import ORIGINAL_PROFILE_NAME, load_shared_root, staging_journal
            from workbox.team_delivery.desktop import DesktopWindow
            directory = self.service.db.path.parent / '团队交件'
            try:
                directory.mkdir(exist_ok=True)
                settings = directory / 'settings.json'
                material_root = load_shared_root(settings)
                if material_root is None:
                    material_root = directory / '手册留底'
                    material_root.mkdir(exist_ok=True)
                journal = staging_journal(directory, material_root)
                page = DesktopWindow()
                controller = IntakeController(page, LIVE_SITE_URL, material_root, journal, settings=settings,
                                              personal_sync_enabled=True,
                                              original_site_profile=directory / ORIGINAL_PROFILE_NAME)
            except (ValueError, OSError) as error:
                self.show_notice(f'团队交件未打开，请检查工作箱数据目录。{error}')
                return False
            container = QScrollArea()
            container.setFrameShape(QFrame.NoFrame)
            container.setWidgetResizable(True)
            container.setWidget(page)
            self.team_page_container, self.team_page, self.team_controller = container, page, controller
            self.tabs.addTab(container, '团队交件')
            controller.personal_sync_requested.connect(self.personal_project_sync_requested)
            controller.saved_original_login_result.connect(self._show_saved_original_login_result)
            controller.start()
        return True

    def activate_personal_site_workspace(self):
        if self.team_controller is not None and not self._personal_site_workspace_active:
            self._personal_site_workspace_active = True
            self.team_workspace_opened.emit(self.team_controller)

    def open_team_delivery(self, filename=None):
        if not self._prepare_team_delivery():
            return
        self.activate_personal_site_workspace()
        self.tabs.setCurrentWidget(self.team_page_container)
        if filename:
            self.team_page.offer_personal_document(filename)

    def show_archive_classification(self):
        if self.business_page_busy():
            return
        page = getattr(self, 'archive_classification_page', None)
        if page is None:
            from workbox.desktop.archive_classification_ui import ArchiveClassificationPane
            page = self.archive_classification_page = ArchiveClassificationPane(self.service, self)
            page.return_requested.connect(lambda: self.tabs.setCurrentIndex(0))
            page.statistics_changed.connect(self.refresh_today_count)
            page.statistics_changed.connect(self.data_changed.emit)
            self.tabs.addTab(page, '归档分类')
        page.set_busy(self.busy)
        self.tabs.setCurrentWidget(page)
        self.sync_navigation()

    def show_delivery_linkage_settings(self):
        if self.business_page_busy():
            return
        if self.delivery_linkage_page is None:
            from workbox.desktop.delivery_linkage_settings import DeliveryLinkageSettings

            self.delivery_linkage_page = DeliveryLinkageSettings(self.service, self)
            self.delivery_linkage_page.save_requested.connect(self.delivery_linkage_save_requested)
            self.delivery_linkage_page.retry_requested.connect(self.delivery_linkage_retry_requested)
            self.tabs.addTab(self.delivery_linkage_page, '交付联动')
        self.delivery_linkage_page.load()
        self.tabs.setCurrentWidget(self.delivery_linkage_page)

    def focus_receipt(self, receipt_id):
        self.refresh()
        self.tabs.setCurrentIndex(2)
        for index in range(self.receipt_list.count()):
            item = self.receipt_list.item(index)
            if item.data(Qt.UserRole) == receipt_id:
                self.receipt_list.setCurrentItem(item)
                self.receipt_list.scrollToItem(item)
                return True
        self.show_notice('该消息已处理或不存在，请查看收录记录。')
        return False

    def sync_navigation(self, *_):
        index = self.tabs.currentIndex()
        zip_active = index == 1
        if zip_active != self._zip_page_active:
            self._zip_page_active = zip_active
            if not zip_active:
                self._zip_reentry_pending = True
                self._discard_zip_results()  # cancel open menus and confirmations from the visit
            elif self._zip_reentry_pending:
                self._zip_reentry_pending = False
                # A full refresh while this page was hidden can populate rows, not authorize them.
                self._discard_zip_results()
                if self.refreshing:
                    QTimer.singleShot(0, self, self._refresh_zip_on_return)
        if index != 0:
            self.project_filter_panel.hide()
            self.bulk_bar.hide()
        is_classification = getattr(self, 'archive_classification_page', None) is self.tabs.currentWidget()
        is_team = self.team_page_container is not None and self.tabs.currentWidget() is self.team_page_container
        is_linkage = self.delivery_linkage_page is not None and self.tabs.currentWidget() is self.delivery_linkage_page
        self.setAcceptDrops(not (is_team or is_linkage))
        self.nav_team.setChecked(is_team)
        self.header_surface.setVisible(not (is_team or is_linkage) and
            self.tabs.currentWidget() is not getattr(self, 'delivery_page_container', None))
        self.page_title.setText('归档分类' if is_classification else ('项目', 'ZIP 归档', '待核对', '交付记录管理')[min(3, max(0, index))])
        for position, control in enumerate((self.nav_projects, self.nav_zip, self.nav_review, self.today_button)):
            control.setChecked(not (is_team or is_classification or is_linkage) and position == index)
        receipts = getattr(self, 'receipt_list', None)
        self.nav_review.setVisible((receipts is not None and receipts.count() > 0) or index == 2)
        self.sync_zip_navigation()
        intake_page = index in (0, 1) and not is_classification
        self.page_title.setVisible(not intake_page)
        self.project_filter_button.setVisible(index == 0)
        self.clear_project_filters.setVisible(index == 0 and any(
            not chip.isHidden() for chip in self.project_filter_chips.values()))
        for control in (self.search, self.paste_button, self.files_button):
            control.setVisible(intake_page)
        self._sync_project_layout()
        self.sync_notice_visibility()
        if index == 0 and hasattr(self, 'scan_action'):
            self.sync_advanced_actions()
        if (index == 1 and hasattr(self, 'scan_action') and not self.refreshing
                and getattr(self, '_zip_scope', None) != (self.search.text(), self.unmatched.isChecked())):
            self.refresh()

    def _refresh_zip_on_return(self):
        if self.tabs.currentIndex() == 1 and self._zip_scope != self._zip_query_scope():
            self.refresh()

    def refresh_type_controls(self):
        selected_type = self.type_filter.currentData()
        types = self.service.list_project_types(include_inactive=True) if hasattr(self.service, 'list_project_types') else []
        with QSignalBlocker(self.type_filter):
            self.type_filter.clear()
            self.type_filter.addItem('所有类型', None)
            self.type_filter.addItem('未分类', 0)
            for item in types:
                inactive = ' · 已停用' if not item['active'] else ''
                self.type_filter.addItem(f"{item['name']} ({item.get('project_count', 0)}){inactive}", item['id'])
                self.type_filter.setItemData(self.type_filter.count() - 1, item['name'] + inactive, Qt.ToolTipRole)
            self.type_filter.setCurrentIndex(max(0, self.type_filter.findData(selected_type)))
        action = self.bulk_action.currentData()
        with QSignalBlocker(self.bulk_action):
            for index in reversed(range(self.bulk_action.count())):
                if str(self.bulk_action.itemData(index)).startswith('type:'):
                    self.bulk_action.removeItem(index)
            self.bulk_action.addItem('项目类型：未分类', 'type:0')
            for item in types:
                if item['active']:
                    self.bulk_action.addItem('项目类型：' + item['name'], f"type:{item['id']}")
            self.bulk_action.setCurrentIndex(max(0, self.bulk_action.findData(action)))
        self.bulk_action.setToolTip(self.bulk_action.currentText())
        choices = self.bulk_action.view()
        choices.setMinimumWidth(choices.sizeHintForColumn(0) + choices.verticalScrollBar().sizeHint().width()
                                + 2 * choices.frameWidth())

    def reset_project_filters(self):
        with (QSignalBlocker(self.archive_filter), QSignalBlocker(self.due_filter),
              QSignalBlocker(self.type_filter), QSignalBlocker(self.urgent_filter),
              QSignalBlocker(self.batch_filter)):
            self.batch_filter.setCurrentIndex(0)
            self.archive_filter.setCurrentIndex(0)
            self.due_filter.setCurrentIndex(0)
            self.type_filter.setCurrentIndex(0)
            self.urgent_filter.setChecked(False)
        self.project_filter_button.setFocus()
        self._refresh_project_filters(preserve_project_position=True)

    def clear_project_filter(self, key):
        control = {'batch': self.batch_filter, 'archive': self.archive_filter, 'due': self.due_filter,
                   'type': self.type_filter, 'urgent': self.urgent_filter}[key]
        with QSignalBlocker(control):
            if key == 'urgent':
                control.setChecked(False)
            else:
                control.setCurrentIndex(0)
        self._refresh_project_filters(preserve_project_position=True)

    def clear_all_project_filters(self):
        controls = (self.search, self.batch_filter, self.added_date_filter, self.archive_filter,
                    self.due_filter, self.type_filter, self.urgent_filter, *self.status_buttons.values())
        blockers = [QSignalBlocker(control) for control in controls]
        self.search.clear()
        self.status_buttons[None].setChecked(True)
        self.added_date_filter.clear()
        for control in (self.batch_filter, self.archive_filter,
                        self.due_filter, self.type_filter):
            control.setCurrentIndex(0)
        self.urgent_filter.setChecked(False)
        del blockers
        with QSignalBlocker(self.status_segments):
            self.status_segments.setCurrentItem('all')
        self._refresh_project_filters()
        self.search.setFocus()

    def selected_project_ids(self):
        if self._project_query_locked:
            return ()
        if self._project_board_mode:
            return self.project_board.selected_ids
        return tuple(item.data(Qt.UserRole) for item in self.project_list.selectedItems() if not item.isHidden())

    def select_all_projects(self):
        if self._project_query_locked:
            return
        if self._project_board_mode:
            self.project_board.select_all()
        else:
            self.project_list.selectAll()

    def clear_project_selection(self):
        if self._project_board_mode:
            self.project_board.clear_selection()
        else:
            self.project_list.clearSelection()

    def copy_board_project_names(self):
        if self._project_query_locked:
            return
        rows = [self._project_rows[pid] for pid in self.project_board.selected_ids
                if pid in self._project_rows]
        names = [row.get('copy_name', row['name']) for row in rows]
        if names:
            QApplication.clipboard().setText('\n'.join(names))
            pending = tuple(row['id'] for row in rows
                            if row['status'] == '待开发' and project_display_status(row) == '待开发')
            if pending:
                self.copied_pending_projects.emit(pending)

    def project_export_ids(self, *, checked=False):
        if self._project_query_locked:
            return ()
        if checked:
            return self.selected_project_ids()
        if self._project_board_mode:
            return tuple(self._project_rows)
        return tuple(item.data(Qt.UserRole) for index in range(self.project_list.count())
                     if (item := self.project_list.item(index)) is not None)

    def sync_project_export_actions(self):
        count = len(self._project_rows) if self._project_board_mode else self.project_list.count()
        checked = len(self.project_export_ids(checked=True))
        available = (not self.business_page_busy() and not self._project_query_locked and not self._project_read_error
                     and not self._refresh_after_drag)
        self.project_export_button.setEnabled(not self.business_page_busy())
        self.project_export_filtered_action.setText(f'导出当前筛选结果（{count}项）')
        self.project_export_filtered_action.setEnabled(available and count > 0)
        self.project_export_checked_action.setText(f'导出所选项目（{checked}项）')
        self.project_export_checked_action.setEnabled(available and checked > 0)
        self.project_export_checked_action.setToolTip('导出当前选中项目。Ctrl 点选增减，Shift 连选。')
        self.pending_export_action.setVisible(self._project_board_mode or self.status_buttons['待开发'].isChecked())
        self.pending_export_action.setEnabled(not self.business_page_busy())

    def request_project_table_export(self, mode):
        if (mode not in ('filtered', 'checked') or self.business_page_busy() or self._project_read_error
                or self._refresh_after_drag):
            return
        project_ids = self.project_export_ids(checked=mode == 'checked')
        if not project_ids:
            return
        title = '所选项目' if mode == 'checked' else '当前筛选结果'
        state = None
        if not self._project_board_mode:
            state = next((state for state, control in self.status_buttons.items() if control.isChecked()), None)
        date_caption = self.added_date_filter.caption()
        details = [f'{title}（{len(project_ids)}项）', f'状态：{state or "全部"}',
                   f'首次新增日期（北京时间）：{date_caption}', '类型：' + self.type_filter.currentText(),
                   '批次：' + self.batch_filter.currentText(), self.archive_filter.currentText()]
        if self.search.text():
            details.append('搜索：' + self.search.text())
        if self.due_filter.currentData() is not None:
            details.append('截止日期：' + self.due_filter.currentText())
        if self.urgent_filter.isChecked():
            details.append('只看加急（按看板标记筛选，表内「加急」为本机设置）' if self._project_board_mode else '只看加急')
        self.project_table_export_requested.emit(project_ids, '；'.join(details))

    def _sync_filter_chips(self, scope):
        values = (
            ('batch', scope[2] is not None, self.batch_filter.currentText()),
            ('archive', scope[3] is not False, self.archive_filter.currentText()),
            ('due', scope[4] is not None, self.due_filter.currentText()),
            ('urgent', scope[5], '只看加急'),
            ('type', scope[6] is not None, self.type_filter.currentText()),
        )
        layout = self.active_project_filters.layout()
        visible = 0
        for key, active, caption in values:
            chip = self.project_filter_chips[key]
            chip.setText(caption + ' ×')
            chip.setToolTip('清除筛选：' + caption)
            chip.setAccessibleName('清除筛选：' + caption)
            chip.setVisible(bool(active))
            if active:
                layout.addWidget(chip, visible // 2, visible % 2, Qt.AlignLeft)
                visible += 1
        self.active_project_filters.setVisible(visible > 0)

    def _search_changed(self, *_):
        self._invalidate_changed_zip_scope()
        if self.tabs.currentIndex() == 0:
            self._refresh_project_filters()
        else:
            self.refresh()

    def _zip_filter_changed(self, *_):
        self._invalidate_changed_zip_scope()
        self.refresh()

    def _invalidate_changed_zip_scope(self):
        if self._zip_scope is not None and self._zip_scope != self._zip_query_scope():
            self._discard_zip_results()

    def _refresh_project_filters(self, *_, preserve_project_position=False):
        self.refresh(preserve_project_position=preserve_project_position, _project_only=True)

    def _project_filter_scope(self):
        status = None if self._project_board_mode else next(
            (s for s, control in self.status_buttons.items() if control.isChecked()), None)
        return (self.search.text(), status, self.batch_filter.currentData(), self.archive_filter.currentData(),
                self.due_filter.currentData(), self.urgent_filter.isChecked(), self.type_filter.currentData(),
                self.added_date_filter.selection())

    def _record_project_query(self, scope):
        key = (self.service, self._project_board_mode, scope)
        if key != self._requested_project_query:
            self._requested_project_query = key
            self._project_query_generation += 1
        return self._project_query_generation

    def _lock_project_query(self, locked):
        if self._project_query_locked == locked:
            return
        self._project_query_locked = locked
        self.project_query_notice.setVisible(locked)
        self.project_list.setProperty('projectScopePending', locked)
        # Disable result surfaces, not their scroll bars: a real held thumb must
        # still receive its release even when the currently displayed rows are stale.
        if locked:
            self._query_disabled_surfaces = [surface for surface in (
                self.project_list.viewport(), self.document_side, self.project_selection_tools,
                self.project_detail_button, self.bulk_bar, *(lane.scroll.viewport() for lane in self.project_board.lanes.values()))
                if not surface.testAttribute(Qt.WA_ForceDisabled)]
            for surface in self._query_disabled_surfaces:
                surface.setEnabled(False)
            self.bulk_bar.hide()
        else:
            for surface in self._query_disabled_surfaces:
                surface.setEnabled(True)
            self._query_disabled_surfaces = []

    def dragEnterEvent(self, event):
        if self._project_query_locked and self.tabs.currentIndex() == 0:
            event.ignore()
            return
        super().dragEnterEvent(event)

    def dropEvent(self, event):
        if self._project_query_locked and self.tabs.currentIndex() == 0:
            event.ignore()
            return
        super().dropEvent(event)

    def refresh(self, *_, preserve_project_position=False, _project_only=False):
        self._invalidate_changed_zip_scope()
        board_mode = self._project_board_mode
        generation = self._record_project_query(self._project_filter_scope())
        detail_open = self._project_detail_open
        detail_id = self.document_pane.project_id if detail_open else None
        restore_card_focus = board_mode and detail_open and self.project_board.project_has_focus(detail_id)
        views = (self.project_list, self.zip_list, self.receipt_list,
                 *(lane.scroll for lane in self.project_board.lanes.values()))
        if getattr(self, '_board_dragging', False) or any(view.verticalScrollBar().isSliderDown() for view in views):
            self._refresh_after_drag = True
            if self._applied_project_generation != generation:
                self._lock_project_query(True)
            self._deferred_refresh_full = getattr(self, '_deferred_refresh_full', False) or not _project_only
            self.sync_project_export_actions()
            return False
        self._refresh_after_drag = False
        self._deferred_refresh_full = False
        self.refreshing = True
        complete = False
        try:
            try:
                if not _project_only:
                    self.refresh_type_controls()
                batch = self.batch_filter.currentData()
                scope = self._project_filter_scope()
                deleted_view = scope[3] == 'deleted'
                snapshot = self.service.project_workbench_snapshot(
                    scope[0], scope[1], scope[2], scope[5],
                    archived=None if deleted_view else scope[3], due_filter=scope[4],
                    deleted=deleted_view, type_id=scope[6], use_board_urgency=board_mode,
                    **self.added_date_filter.filter_kwargs())
                active_batch = next((item for item in snapshot['batch_options'] if item['key'] == batch), None)
                if batch is not None and active_batch is None:
                    batch = None
                    scope = (scope[0], scope[1], None, *scope[3:])
                    snapshot = self.service.project_workbench_snapshot(
                        scope[0], scope[1], None, scope[5],
                        archived=None if deleted_view else scope[3], due_filter=scope[4],
                        deleted=deleted_view, type_id=scope[6], use_board_urgency=board_mode,
                        **self.added_date_filter.filter_kwargs())
            except (OSError, RuntimeError, sqlite3.Error, ValueError) as error:
                if not _project_only:
                    self._discard_zip_results()
                self._project_read_error = ('项目清单读取失败，保留上次结果；请调整搜索或筛选重试。\n'
                                            + str(error))
                self._lock_project_query(True)
                self._render_notice()
                self.sync_project_export_actions()
                return False
            if generation != self._project_query_generation:
                return False
            if self._project_read_error:
                self._project_read_error = ''
                self._render_notice()
            self.refresh_batch_filter(snapshot['batch_options'], batch)
            selection_mode = QAbstractItemView.SingleSelection if deleted_view else QAbstractItemView.ExtendedSelection
            if self.project_list.selectionMode() != selection_mode:
                self.project_list.setSelectionMode(selection_mode)
            rows = snapshot['projects']
            self._project_rows = {row['id']: row for row in rows}
            warnings = tuple(snapshot['warnings'])
            batch_description = self.batch_filter.currentData(Qt.ToolTipRole)
            self.batch_filter.setToolTip('\n'.join(filter(None, (batch_description, *warnings))))
            self.batch_filter.setAccessibleDescription(batch_description or '所有批次')
            progress = batch_progress_summary(active_batch) if active_batch is not None else ''
            self.batch_progress_summary.setText(progress)
            self.batch_progress_summary.setToolTip(batch_progress_details(active_batch) if active_batch is not None else '')
            self.batch_progress_summary.setVisible(bool(progress))
            if warnings and warnings != getattr(self, '_batch_warnings', ()):
                self.show_notice('批次来源存在异常：\n' + '\n'.join(warnings))
            self._batch_warnings = warnings
            active_labels = [caption for active, caption in (
                (scope[2] is not None, self.batch_filter.currentText()),
                (scope[3] is not False, self.archive_filter.currentText()),
                (scope[4] is not None, self.due_filter.currentText()),
                (scope[5], '只看加急'),
                (scope[6] is not None, self.type_filter.currentText()),
            ) if active]
            active_filters = len(active_labels)
            self.project_filter_button.setText(f'更多筛选 {active_filters}' if active_filters else '更多筛选')
            filter_description = ('生效筛选：' + '、'.join(active_labels) if active_labels
                                  else '筛选批次、类型、归档范围、截止日期和加急项目')
            self.project_filter_button.setToolTip(filter_description)
            self.project_filter_button.setAccessibleDescription(filter_description)
            self.clear_project_filters.setVisible(active_filters > 0)
            self._sync_filter_chips(scope)
            if board_mode:
                self.project_board.update_projects(
                    rows, single_selection=deleted_view, original_batch_progress=snapshot.get('original_batch_progress'),
                    batch_key=batch)
                if detail_open:
                    detail_row = self._project_rows.get(detail_id)
                    populate(self.project_list, [detail_row] if detail_row else [], self.project_caption)
            else:
                populate(self.project_list, rows, self.project_caption,
                         clear_selection=scope != self.project_scope and not preserve_project_position)
                self.project_scope = scope
            self.empty.setVisible(not rows)
            self.empty_clear_filters_button.setVisible(not rows and bool(scope[0] or scope[1] or scope[2]
                or scope[3] is not False or scope[4] or scope[5] or scope[6] is not None or scope[7]))
            if not rows:
                self.empty.setText('没有匹配的项目。可调整搜索或筛选。' if self.service.db.counts()['projects']
                                   else '还没有项目。点击「粘贴消息」开始收录。')
            self.deleted_note.setVisible(deleted_view)
            self.project_list_heading.setText(f'项目清单 · {len(rows)}件')
            self.project_list_heading.setAccessibleDescription(f'当前筛选结果 {len(rows)} 个项目')
            self.project_status_counts = snapshot['status_counts']
            for state, control in self.status_buttons.items():
                count = snapshot['total_count'] if state is None else self.project_status_counts[state]
                caption = state or '全部'
                control.setText(f'{caption}\n{count}')
                control.setAccessibleName(f'{caption} {count}件')
                control.setAccessibleDescription('所选首次记录日期及其他筛选范围内，项目的当前状态件数。')
            self.status_segments.setAccessibleDescription('按项目首次记录日期统计，分类显示当前状态；不是历史状态或剩余工作量。')
            self.project_count_context.setText('首次记录\n' + self.archive_filter.currentText())
            self.project_count_context.setToolTip('按北京时间的首次记录日期筛选项目，各状态显示当前件数。更改文件或状态不会改变首次记录日期。')
            if not _project_only:
                try:
                    complete = self._refresh_other_views()
                except (OSError, RuntimeError, sqlite3.Error) as error:
                    self._discard_zip_results()
                    self._set_auxiliary_read_error('views', 'ZIP 或待核对信息读取失败：' + str(error))
        finally:
            self.refreshing = False
        # A missing batch can normalize itself to "all" within the same read.
        # Only the exact controls/applied snapshot may unlock result actions.
        if generation != self._project_query_generation or self._project_filter_scope() != scope:
            self._record_project_query(self._project_filter_scope())
            self._lock_project_query(True)
            QTimer.singleShot(0, self, self._refresh_project_filters)
            return False
        self._requested_project_query = (self.service, board_mode, scope)
        self._applied_project_generation = generation
        self._lock_project_query(False)
        # Only a successfully applied result can prove that a failed detail left scope.
        if self._detail_error_owner is not None:
            service, failed_id = self._detail_error_owner
            if service is not self.service or failed_id not in self._project_rows:
                self._set_detail_read_error()
        if board_mode and not detail_open:
            self.update_actions()
        else:
            self.select_project()
            if restore_card_focus and not self.project_board.project_has_focus(detail_id):
                if not self.project_board.focus_project(detail_id, select=False):
                    self.search.setFocus(Qt.OtherFocusReason)
        return complete

    def _refresh_other_views(self):
        source_service = self.service
        scope = self._zip_query_scope()
        self._zip_result_epoch += 1
        read_epoch = self._zip_result_epoch
        self._zip_scope = None
        receipts = self.service.pending_receipts()
        populate(self.receipt_list, receipts, lambda r: r['raw_text'][:70].replace('\n', ' ') + '\n' + r['reason'])
        self.review_empty.setVisible(not receipts)
        self.tabs.setTabText(2, f'待核对 {len(receipts)}' if receipts else '待核对')
        self.nav_review.setToolTip(f'待核对 {len(receipts)}' if receipts else '待核对')
        self.nav_review.setAccessibleDescription(self.nav_review.toolTip())
        self._review_caption = f'待核对 {len(receipts)}' if receipts else '待核对'
        self._review_count = len(receipts)
        self.nav_review.setVisible(bool(receipts) or self.tabs.currentIndex() == 2)
        self.resize_navigation()
        zips = self.service.list_zips(*scope)
        try:
            snapshot_versions = self.service.snapshots.list_versions()
        except (OSError, RuntimeError, sqlite3.Error) as error:
            if read_epoch == self._zip_result_epoch:
                self.zip_attention_failed(error, versions=True)
            return False
        if read_epoch != self._zip_result_epoch:
            return False  # a newer request/selection owns the result
        if source_service is not self.service or scope != self._zip_query_scope():
            self._discard_zip_results()
            return False
        # A lightweight idle count cannot verify a previously unreadable version list.
        self._set_auxiliary_read_error('archive-versions', '')
        versions = {v['zip_id']: v for v in snapshot_versions}
        ordinal, totals = {}, {}
        for version in sorted(versions.values(), key=lambda v: v['zip_id']):
            key = version['project_id']
            totals[key] = totals.get(key, 0) + 1
            ordinal[version['zip_id']] = totals[key]
        populate(self.zip_list, zips, lambda z: self.zip_caption(z, versions.get(z['id'], {}), ordinal.get(z['id'])))
        for index in range(self.zip_list.count()):
            item = self.zip_list.item(index)
            version = versions.get(item.data(Qt.UserRole))
            if version:
                details = self.zip_count_details(version)
                item.setToolTip('来源：' + version['source_path'] + '\n归档：' + version['path'] + ('\n合包核对：' + version['bundle_reason'] if version.get('bundle_reason') else '') + ('\n' + details if details else ''))
        self._set_auxiliary_read_error('views', '')
        complete = self.refresh_archive_status(versions=snapshot_versions)
        if read_epoch != self._zip_result_epoch:
            return False
        if source_service is not self.service or scope != self._zip_query_scope():
            self._discard_zip_results()
            return False
        if 'archive' not in self._auxiliary_read_errors:
            self._zip_result_ids = frozenset(row['id'] for row in zips)
            self._zip_result_service = source_service
            self._zip_scope = scope
        return complete

    def _zip_query_scope(self):
        return self.search.text(), self.unmatched.isChecked()

    def _discard_zip_results(self):
        self._zip_scope = None
        self._zip_result_service = None
        self._zip_result_epoch += 1
        self._zip_result_ids = frozenset()
        self._zip_menu_token = None
        self.zip_menu.close()
        with QSignalBlocker(self.zip_list):
            self.zip_list.clear()
        self._update_zip_actions()

    def _zip_action_token(self):
        item = self.zip_list.currentItem()
        if (self.tabs.currentIndex() != 1 or self.refreshing or self._zip_result_service is not self.service
                or self._zip_scope != self._zip_query_scope()
                or item is None or not item.isSelected() or item.isHidden()):
            return None
        zid = item.data(Qt.UserRole)
        if zid in self._zip_result_ids:
            return (self.service, self._zip_result_epoch, zid)
        return None

    def _zip_selection_changed(self):
        self._zip_result_epoch += 1
        self.update_actions()

    def _pin_zip_menu_selection(self):
        self._zip_menu_token = self._zip_action_token()

    def _run_zip_menu_action(self, action):
        # A popup command belongs to the row shown when that menu was opened.
        token, self._zip_menu_token = self._zip_menu_token, None
        if token is not None and token == self._zip_action_token():
            action()

    def _zip_confirmation_current(self, token):
        if not self.busy and token is not None and token == self._zip_action_token():
            return True
        self.show_notice('ZIP 列表或选择已更新，本次操作未提交。请重新选择当前 ZIP。')
        return False

    def refresh_batch_filter(self, options, batch):
        signature = tuple((item['key'], item['label'], item['code'], batch_progress_details(item))
                          for item in options)
        if signature == getattr(self, '_batch_filter_signature', None):
            return
        with QSignalBlocker(self.batch_filter):
            self.batch_filter.clear()
            self.batch_filter.addItem('所有批次', None)
            for index, (key, label_text, code, progress) in enumerate(signature, start=1):
                self.batch_filter.addItem(label_text, key)
                description = f'{code}\n{progress}' if progress else code
                self.batch_filter.setItemData(index, description, Qt.ToolTipRole)
                self.batch_filter.setItemData(index, description, Qt.AccessibleDescriptionRole)
            self.batch_filter.setCurrentIndex(max(0, self.batch_filter.findData(batch)))
        self._batch_filter_signature = signature

    def sync_zip_navigation(self):
        review_count = getattr(self, '_zip_review_count', 0)
        error_count = getattr(self, '_zip_error_count', 0)
        unreadable = getattr(self, '_zip_attention_unreadable', False)
        details = []
        if review_count:
            details.append(f'待核对包 {review_count}')
        if error_count:
            details.append(f'归档异常 {error_count}')
        if unreadable:
            details.append('状态不可读')
        self._zip_caption = ' · '.join(details) if details else 'ZIP 归档'
        self.nav_zip.setToolTip('ZIP 归档 · ' + ' · '.join(details) if details else 'ZIP 归档')
        self.nav_zip.setAccessibleDescription(self.nav_zip.toolTip())
        self.nav_zip.setVisible(bool(details) or self.tabs.currentIndex() == 1)
        self.resize_navigation()

    def zip_attention_failed(self, error, *, versions=False):
        # 不将读取失败当作异常已清空；保留上次计数并提供可见入口。
        self._discard_zip_results()
        self._zip_attention_unreadable = True
        self.sync_zip_navigation()
        self.archive_status.setText('ZIP 归档状态暂不可读。请重新打开 ZIP 页或刷新后，再选择文件。')
        self.archive_status.setToolTip(str(error))
        self.archive_status.show()
        self.sources_button.show()
        key = 'archive-versions' if versions else 'archive'
        caption = 'ZIP 归档状态读取失败：' if versions else 'ZIP 归档统计读取失败：'
        self._set_auxiliary_read_error(key, caption + str(error))

    def refresh_archive_status(self, *, versions=None):
        try:
            if versions is None:
                review_count = self.service.snapshots.review_count()
            else:
                review_count = sum(v.get('bundle_state') == 'needs-review' for v in versions)
            sources = self.service.snapshots.list_sources()
        except (OSError, RuntimeError, sqlite3.Error) as error:
            self.zip_attention_failed(error)
            return False
        errors = sum(s.get('state') == 'error' for s in sources)
        self._zip_review_count = review_count
        self._zip_error_count = errors
        versions_error = self._auxiliary_read_errors.get('archive-versions', '')
        self._zip_attention_unreadable = bool(versions_error)
        self.sync_zip_navigation()
        pending_count = sum(s.get('state') == 'pending' for s in sources)
        settings = self.service.workspaces.settings()
        delay = settings['stable_seconds']
        status = [f'{count} 个{caption}' for count, caption in
                  ((review_count, '合包待核对'), (pending_count, '等待归档'), (errors, '归档异常')) if count]
        if versions_error:
            status.insert(0, 'ZIP 归档版本列表暂不可读。')
        self.archive_status.setText(' · '.join(status))
        self.archive_status.setToolTip(versions_error or (f'文件稳定 {delay} 秒后归档。原 ZIP 保留，归档保留原名，新内容另存版本。'
                                                         + zip_delivery_hint(settings)))
        self.archive_status.setVisible(bool(status))
        self.sources_button.setVisible(bool(versions_error) or errors > 0)
        self.status_buttons['待交付'].setToolTip('普通文件成功收录后设为待交付。' + zip_delivery_hint(settings))
        self.status_buttons['已交付'].setToolTip(zip_delivery_hint(settings) + ' 也可通过项目右键菜单人工确认。')
        self._set_auxiliary_read_error('archive', '')
        return self.refresh_today_count()

    def refresh_today_count(self):
        try:
            summary = self.service.db.today_delivery_summary()
        except (OSError, RuntimeError, sqlite3.Error) as error:
            self.today_button.setAccessibleDescription('今日工作量暂不可读，请再次点击刷新。')
            self.today_button.setToolTip(f'今日工作量读取失败：{error}。再次点击可刷新。')
            return False
        self._today_delivery_day = summary['day']
        self._today_caption = f"今日工作量 {summary['project_count']}"
        self._today_compact_caption = str(summary['project_count']) if summary['project_count']<100 else '99+'
        self.today_button.setAccessibleDescription(self._today_caption)
        self.resize_navigation()
        self.today_button.setToolTip(f"{summary['day']}（北京时间）：{summary['project_count']} 个首次交付项目计入个人工作量，{summary['event_count']} 次交付记录。每个项目只计首次有效交付；补交只保留记录。代交项目可排除个人工作量并随时恢复，项目的已交付状态不变。点击刷新并管理。")
        return True

    def show_today_deliveries(self):
        from workbox.desktop.delivery_ui import TodayDeliveryDialog
        if self.today_dialog is None:
            self.today_dialog = TodayDeliveryDialog(self.service, self, embedded=True)
            self.today_dialog.folder_requested.connect(self.folder_requested)
            self.today_dialog.statistics_changed.connect(self.refresh_today_count)
            self.today_dialog.statistics_changed.connect(self.data_changed.emit)
            self.today_dialog.operation_completed.connect(
                lambda message: self.show_notice(message, kind='page-success', page=self.delivery_page_container))
            self.today_dialog.return_requested.connect(lambda: self.tabs.setCurrentIndex(0))
            self.delivery_page_container = QScrollArea()
            self.delivery_page_container.setAccessibleName('交付记录管理页面')
            self.delivery_page_container.setWidgetResizable(True)
            self.delivery_page_container.setFrameShape(QFrame.NoFrame)
            self.delivery_page_container.setWidget(self.today_dialog)
            self.tabs.insertTab(3, self.delivery_page_container, '交付记录')
        self.today_dialog.set_busy(self.busy)
        was_visible = self.today_dialog.isVisible()
        self.tabs.setCurrentWidget(self.delivery_page_container)
        # 页面切换时由 showEvent 刷新。再次点击或在窗口隐藏时打开则主动刷新。
        if was_visible or not self.today_dialog.isVisible():
            self.today_dialog.refresh()
        self.sync_navigation()
        self.today_dialog._sync_embedded_layout()
        self.refresh_today_count()

    def _finish_scroll(self):
        if self._refresh_after_drag:
            if getattr(self, '_deferred_refresh_full', True):
                self.refresh()
            else:
                self._refresh_project_filters()

    def focus_projects(self, project_ids):
        """仅在用户点击本次收录的查看入口时清理筛选并定位，不改变项目数据。"""
        all_projects = {row['id']: row for row in self.service.list_projects(archived=None)}
        ids = list(dict.fromkeys(pid for pid in project_ids if pid in all_projects))
        if not ids:
            self.show_notice('这次收录的项目已不存在，未跳转到其他项目。')
            return False
        controls = (self.search, self.batch_filter, self.added_date_filter, self.archive_filter, self.due_filter, self.type_filter,
                    self.urgent_filter, *self.status_buttons.values())
        blockers = [QSignalBlocker(control) for control in controls]
        self.search.clear()
        self.status_buttons[None].setChecked(True)
        self.due_filter.setCurrentIndex(0)
        self.type_filter.setCurrentIndex(0)
        self.urgent_filter.setChecked(False)
        self.archive_filter.setCurrentIndex(2 if any(all_projects[pid].get('archived_at') for pid in ids) else 0)
        self.batch_filter.setCurrentIndex(0)
        self.added_date_filter.clear()
        del blockers
        self.status_segments.setCurrentItem('all')
        self.clear_project_selection()
        self.show_projects_page()
        self.refresh()
        if not self.focus_visible_project(ids[0], scroll_hint=QAbstractItemView.PositionAtCenter,
                                          open_detail=not self._project_board_mode):
            self.show_notice('项目正在更新，请再次点击查看。')
            return False
        self.show_notice(f'已定位本次收录的 {len(ids)} 个项目，当前选中：' + all_projects[ids[0]]['name'],
                         kind='page-success')
        return True

    def focus_visible_project(self, project_id, *, scroll_hint=QAbstractItemView.EnsureVisible, open_detail=False):
        """在当前筛选结果中定位项目，沿用所在页面与批次。"""
        if self._refresh_after_drag or self._project_read_error:
            return False
        if self._project_board_mode:
            if open_detail and not self.open_board_project(project_id):
                return False
            return self.project_board.focus_project(project_id)
        item = next((row for i in range(self.project_list.count())
                     if (row := self.project_list.item(i)).data(Qt.UserRole) == project_id and not row.isHidden()), None)
        if item is None:
            return False
        self.project_list.setCurrentItem(item)
        self.project_list.scrollToItem(item, scroll_hint)
        self.project_list.setFocus(Qt.OtherFocusReason)
        self.select_project()
        if open_detail:
            self.show_project_detail()
        return True

    def select_project(self, *_):
        if self.refreshing:
            return
        self.refreshing = True
        try:
            items = self.project_list.selectedItems()
            batch_preview = len(items) > 1
            item = self._project_preview_item(items)
            pid = item.data(Qt.UserRole) if item is not None else None
            self.current_project = None
            detail_error = ''
            if pid is not None and not batch_preview:
                try:
                    self.current_project = self.service.get_project(pid)
                except (OSError, RuntimeError, sqlite3.Error, KeyError) as error:
                    detail_error = '项目详情读取失败，请刷新或重新选择项目重试。\n' + str(error)
            self._set_detail_read_error(pid, detail_error)
            p = self._project_rows.get(pid) if batch_preview else self.current_project
            self.project_title.setText(p['name'] if p else '')
            self.document_heading.setVisible(p is not None)
            self.project_actions_row.setVisible(self.current_project is not None)
            self.project_status_badge.setVisible(p is not None)
            self.project_metadata.setVisible(p is not None)
            if p is not None:
                visible_status = project_display_status(p)
                self.project_status_badge.setText(project_display_label(p))
                self.project_status_badge.setToolTip(
                    '先按原站任务编号核对。确定要重做时右键选择“作为新项目重做”；不自动开工或重发。'
                    if p.get('website_ready_review') else '')
                self.project_status_badge.setProperty('state', visible_status)
                self.project_status_badge.style().unpolish(self.project_status_badge)
                self.project_status_badge.style().polish(self.project_status_badge)
                markers = item.data(PROJECT_BATCH_MARKERS_ROLE) or []
                codes = [marker.get('code', '') for marker in markers if marker.get('code')]
                metadata = '类型：' + (p.get('project_type_name') or '未分类')
                if p.get('local_rework_round'):
                    metadata += f' · 本机重做第{p["local_rework_round"]}轮（#{pid}）'
                if p.get('reworked_as_id'):
                    metadata += f' · 历史原站 #{p["historical_task_id"]} · 已另建 #{p["reworked_as_id"]}'
                added_date = item.data(PROJECT_ADDED_DATE_ROLE)
                if added_date:
                    metadata += '  ·  新增：' + added_date
                if codes:
                    metadata += '  ·  ' + ' / '.join(codes[:2])
                    if len(codes) > 2:
                        metadata += f' 等 {len(codes)} 批次'
                details = ('类型：' + (p.get('project_type_name') or '未分类')
                           + ('\n新增日期：' + added_date if added_date else '')
                           + ('\n批次：' + ' / '.join(codes) if codes else ''))
                if batch_preview:
                    caption = f'已选 {len(items)} 项 · 文件预览'
                    self.project_metadata.setText(caption + '  ·  ' + metadata)
                    self.project_metadata.setToolTip(caption + '\n' + details)
                else:
                    self.project_metadata.setText(metadata)
                    self.project_metadata.setToolTip(details)
            else:
                self._project_detail_open = False
            if p and batch_preview:
                self.project_title.setToolTip(p['name'])
            else:
                self.project_title.setToolTip('\n'.join((p['name'], '类型：' + (p.get('project_type_name') or '未分类'),
                    (p.get('workspace') or {}).get('path', '工作目录尚未创建'))) if p else '')
        finally:
            self.refreshing = False
        self.update_actions()
        self.document_pane.set_project(pid if p is not None else None, preview_only=batch_preview)
        self._sync_project_layout()

    def _project_preview_item(self, items):
        if not items:
            return None
        current = self.project_list.currentItem()
        if current in items:
            return current
        previous_id = self.document_pane.project_id
        previous = next((item for item in items if item.data(Qt.UserRole) == previous_id), None)
        return previous if previous is not None else min(items, key=self.project_list.row)

    def _preview_current_project(self, current, _previous):
        if (not self.refreshing and current is not None and current.isSelected()
                and current.data(Qt.UserRole) != self.document_pane.project_id
                and len(self.project_list.selectedItems()) > 1):
            self.select_project()

    def update_actions(self, *_):
        project = self.current_project
        can_deliver = bool(project) and self._can_queue_delivery((project['id'],)) \
            and not any(project.get(key) for key in ('archived_at', 'deleted_at', 'block_reason', 'merged_into_id'))
        self.project_actions_button.setVisible(project is not None)
        self.project_actions_button.setEnabled(bool(project) and (not self.busy or can_deliver))
        editable = bool(project) and not self.busy and not project.get('archived_at') \
            and not project.get('deleted_at') and not project.get('block_reason') \
            and project.get('merged_into_id') is None
        self.open_workspace_button.setVisible(project is not None)
        self.open_workspace_button.setEnabled(bool(project) and not self.busy
            and project.get('merged_into_id') is None
            and bool(project.get('workspace') or editable))
        self.confirm_delivery_button.setVisible(bool(project) and project['status'] == '待交付'
            and not project.get('archived_at') and not project.get('deleted_at'))
        self.confirm_delivery_button.setEnabled(can_deliver)
        self.material_check_button.setEnabled(bool(project) and not self.busy
            and not project.get('deleted_at') and not project.get('block_reason')
            and project.get('merged_into_id') is None)
        has_receipt = bool(self.receipt_list.selectedItems())
        for control in (self.review_button, self.dismiss_button):
            control.setVisible(has_receipt)
            control.setEnabled(has_receipt and not self.busy)
        selected_ids = self.selected_project_ids()
        count = len(selected_ids)
        total = self.project_board.visible_project_count if self._project_board_mode else self.project_list.count()
        self.selection_count.setText(f'已选 {count} 项')
        self.selection_count.setToolTip(f'已选 {count} 项 / 当前 {total} 项')
        self.bulk_tools_button.setToolTip(self.selection_count.toolTip())
        self.bulk_tools_button.setAccessibleDescription(self.selection_count.toolTip())
        deleted_view = self.archive_filter.currentData() == 'deleted'
        bulk_allowed = not self.busy and not deleted_view
        bulk_delivery_allowed = not deleted_view and self._can_queue_delivery(selected_ids)
        bulk_menu_allowed = bulk_allowed or bulk_delivery_allowed
        has_bulk_selection = count > 1 and not deleted_view
        self.project_selection_tools.setCurrentWidget(
            self.bulk_tools_button if has_bulk_selection else self.select_all_button)
        self.bulk_tools_button.setEnabled(bulk_menu_allowed)
        self.bulk_select_all_button.setEnabled(bulk_menu_allowed and count < total)
        if not has_bulk_selection or not bulk_menu_allowed:
            self.bulk_bar.hide()
        self.select_all_button.setEnabled((not self.busy or self._delivery_queue_open) and not deleted_view and total > 0)
        chosen_delivery = self.bulk_action.currentData() == 'deliver'
        self.bulk_apply.setEnabled(bool(count) and count <= 500 and
                                   (bulk_delivery_allowed if chosen_delivery else bulk_allowed))
        self.bulk_action.setEnabled(bulk_menu_allowed)
        type_editable = bulk_allowed and 1 <= count <= 500 and hasattr(self.service, 'set_project_types')
        if type_editable:
            # 按钮状态复用列表快照；执行修改时仍逐项核对当前项目并由服务层校验。
            if count == 1 and not self._project_board_mode:
                projects = [project] if (project is not None
                    and project['id'] == selected_ids[0]) else [None]
            else:
                projects = (self._project_rows.get(pid) for pid in selected_ids)
            type_editable = all(p is not None and not p.get('archived_at') and not p.get('deleted_at')
                                for p in projects)
        self.change_type_button.setEnabled(type_editable)
        self.sync_advanced_actions()
        self._update_zip_actions()

    def _update_zip_actions(self):
        token = self._zip_action_token()
        zid = token[2] if token is not None else None
        bundle = self.service.db.get_zip_bundle(zid) if zid is not None else None
        is_bundle = zid is not None and bool(bundle or self.service.is_bundle_candidate(self.service.db.get_zip(zid)['filename']))
        self.link_button.setVisible(zid is not None and not is_bundle)
        self.link_button.setEnabled(zid is not None and not is_bundle and not self.busy)
        self.recognize_button.setVisible(is_bundle)
        self.recognize_button.setEnabled(is_bundle and not self.busy)
        self.zip_locate_action.setEnabled(zid is not None)
        self.approve_action.setEnabled(not self.busy and zid is not None and self.service.snapshots.is_snapshot(zid)
                                       and not (bundle and bundle['state'] == 'needs-review'))

    def set_busy(self, busy):
        self.busy = busy
        self.project_board.set_busy(busy and not self._delivery_queue_open, self._delivery_pending)
        self.cancel_button.setVisible(busy)
        self.update_actions()

    def set_delivery_queue_state(self, is_open, pending, failures):
        if (is_open, pending, failures) == (self._delivery_queue_open, self._delivery_pending, self._delivery_failures):
            return
        self._delivery_queue_open, self._delivery_pending, self._delivery_failures = is_open, pending, failures
        self.project_board.set_busy(self.busy and not is_open, pending)
        parts = []
        if pending:
            parts.append(f'{len(pending)} 项交付处理中或排队')
        if failures:
            parts.append(f'{len(failures)} 项交付失败 · 查看详情')
        caption = '；'.join(parts)
        self.delivery_queue_status.setText(caption)
        self.delivery_queue_status.setToolTip('\n'.join(failures) or caption)
        self.delivery_queue_status.setEnabled(bool(failures))
        self.delivery_queue_status.setVisible(bool(parts))
        self.update_actions()

    def _show_delivery_queue_details(self):
        if self._delivery_failures:
            with transient_dialog(QMessageBox(self)) as dialog:
                dialog.setWindowTitle('交付失败详情')
                dialog.setTextFormat(Qt.PlainText)
                dialog.setText('下列项目未确认交付。请解决原因后重新点击交付。')
                dialog.setDetailedText('\n\n'.join(self._delivery_failures))
                dialog.exec()

    def _can_queue_delivery(self, ids):
        return (bool(ids) and (not self.busy or self._delivery_queue_open)
                and not self._delivery_pending.intersection(ids))

    def _action_project(self, project_id, *, editable=False, queue_delivery=False):
        if self._project_query_locked and self.tabs.currentIndex() == 0:
            return None
        if (queue_delivery and not self._can_queue_delivery((project_id,))) or (self.busy and not queue_delivery):
            return None
        try:
            project = self.service.get_project(project_id)
        except KeyError:
            return None
        if project.get('merged_into_id') is not None:
            self.show_notice('项目已合并，请刷新并选择保留项目。')
            return None
        if editable and project.get('block_reason'):
            self.show_notice('项目工作目录需要恢复，暂不能修改。')
            return None
        return None if editable and (project.get('archived_at') or project.get('deleted_at')) else project

    def project_context_menu(self, project_id):
        if self._project_query_locked:
            return None
        generation = self._project_query_generation
        try:
            project = self.service.get_project(project_id)
        except KeyError:
            return None
        if project.get('merged_into_id') is not None:
            return None
        menu = QMenu(self)
        menu.setAccessibleName(project['name'] + ' · 项目操作')
        active = not self.busy
        editable = active and not any(project.get(key) for key in ('archived_at', 'deleted_at', 'block_reason'))

        def add(parent, text, callback, enabled=True):
            item = parent.addAction(text)
            item.setEnabled(bool(enabled))
            # Menus can outlive the snapshot: even a same-text A→B→A
            # transition invalidates callbacks captured for an old selection.
            item.triggered.connect(lambda _checked=False: callback()
                                   if not self._project_query_locked and generation == self._project_query_generation
                                   else None)
            return item

        batch_ids = self.selected_project_ids()
        if len(batch_ids) < 2 or project_id not in batch_ids or project.get('deleted_at'):
            batch_ids = ()
        if batch_ids:
            batch_title = f'所选 {len(batch_ids)} 个项目'
            menu.setAccessibleName(batch_title + ' · ' + project['name'] + ' · 项目操作')
            # Windows styles can hide QMenu section text; keep batch scope visible.
            menu.addAction(batch_title).setEnabled(False)
            # Reuse list snapshots for menu state; the batch transaction revalidates every ID.
            batch_deletable = active and len(batch_ids) <= 500 and all(
                (row := self._project_rows.get(pid)) is not None
                and not any(row.get(key) for key in ('deleted_at', 'merged_into_id', 'block_reason'))
                for pid in batch_ids)
            batch_editable = batch_deletable and all(not self._project_rows[pid].get('archived_at')
                                                    for pid in batch_ids)
            for state in STATUSES[:3]:
                add(menu, '批量设为' + state,
                    lambda _checked=False, value=state: self.request_bulk(list(batch_ids), {'status': value}),
                    batch_editable)
            batch_delivery = add(
                menu, f'批量确认交付（{len(batch_ids)} 项）…',
                lambda: self.request_bulk_delivery(list(batch_ids)),
                self._can_queue_delivery(batch_ids) and all(
                    (row := self._project_rows.get(pid)) is not None and row['status'] == '待交付'
                    and not any(row.get(key) for key in ('deleted_at', 'archived_at', 'merged_into_id', 'block_reason'))
                    for pid in batch_ids))
            batch_delivery.setToolTip('归档所选项目的工作文件。所选项目须为待交付。')
            add(menu, '标记加急', lambda: self.request_bulk(list(batch_ids), {'urgent': True}), batch_editable)
            add(menu, '取消加急', lambda: self.request_bulk(list(batch_ids), {'urgent': False}), batch_editable)
            add(menu, f'批量删除（{len(batch_ids)} 项）…', lambda: self.request_bulk_delete(batch_ids), batch_deletable)
        heading_text = ('当前项目：' if batch_ids else '') + project['name']
        heading_text_elided = menu.fontMetrics().elidedText(heading_text, Qt.ElideRight, 320).replace('&', '&&')
        if batch_ids:
            menu.addSeparator()
            heading = menu.addAction(heading_text_elided)
            heading.setEnabled(False)
        else:
            heading = menu.addSection(heading_text_elided)
        heading.setToolTip(heading_text)

        add(menu, '工作目录' if project.get('workspace') else '建工作目录',
            lambda: self.open_project_workspace(project_id), active and (editable or project.get('workspace')))
        add(menu, '材料检查…', lambda: self.open_material_check(project_id),
            active and not project.get('deleted_at') and not project.get('block_reason'))
        menu.addSeparator()
        if not batch_ids:
            group = QActionGroup(menu)
            group.setExclusive(True)
            for state in STATUSES[:3]:
                item = add(menu, state, lambda _checked=False, value=state: self.change_state(project_id, value), editable)
                item.setCheckable(True)
                item.setChecked(state == project['status'])
                group.addAction(item)
            menu.addSeparator()
            urgent = add(menu, '加急', lambda: self.change_urgent(project_id, urgent.isChecked()), editable)
            urgent.setCheckable(True)
            urgent.setChecked(bool(project['urgent']))
        if hasattr(self.service, 'list_project_types'):
            type_menu = menu._type_menu = QMenu('项目类型', menu)
            menu.addMenu(type_menu)
            type_menu.setEnabled(editable)
            type_group = type_menu._type_group = QActionGroup(type_menu)
            type_group.setExclusive(True)
            available_types = self.service.list_project_types()
            choices = [{'id': None, 'name': '未分类'}, *available_types]
            current_type = project.get('project_type_id')
            if current_type and not any(item['id'] == current_type for item in available_types):
                choices.append({'id': current_type, 'name': (project.get('project_type_name') or '原类型') + '（已停用）', 'inactive': True})
            for kind in choices:
                item = add(type_menu, kind['name'].replace('&','&&'),
                           lambda _checked=False, type_id=kind['id']: self.assign_project_types([project_id], type_id),
                           editable and not kind.get('inactive'))
                item.setData(kind['id'])
                item.setCheckable(True)
                item.setChecked(kind['id'] == current_type)
                type_group.addAction(item)
        menu.addSeparator()
        add(menu, '查看备注与日期…' if project.get('archived_at') else '备注与日期…',
            lambda: self.edit_details(project_id), active)
        add(menu, '改项目名…', lambda: self.rename_project(project_id), editable)
        add(menu, '看原文', lambda: self.show_source(project_id), active)
        menu.addSeparator()
        delivery_label = '仅确认当前项目交付…' if batch_ids else '确认交付…'
        delivery = add(menu, delivery_label, lambda: self.confirm_delivery(project_id),
                       self._can_queue_delivery((project_id,)) and project['status'] == '待交付'
                       and not any(project.get(key) for key in ('archived_at', 'deleted_at', 'block_reason')))
        delivery.setToolTip('选择归档项目工作文件，或明确指定一个 ZIP 版本；首次交付计入当天统计，补交只保留记录。')
        original_task_id = project.get('original_task_id')
        if not batch_ids and editable and project['status']=='已交付':
            if project.get('copy_recovery_event_id') and not project.get('reworked_as_id'):
                add(menu,'恢复已回收工作副本…',lambda: self.copy_restore_requested.emit(
                    project_id,project['copy_recovery_event_id']))
            elif getattr(self.service,'working_copy_release_enabled',False) and not project.get('reworked_as_id'):
                add(menu,'预览工作副本回收…',lambda: self.copy_release_requested.emit(project_id))
        if not batch_ids and editable and project.get('website_ready_review') == 1:
            # An open menu must not borrow proof from a later login to the same account.
            try:
                rework_token = self.service.preview_site_rework(project_id)
            except (ValueError, KeyError, OSError, sqlite3.Error):
                rework_token = None
            add(menu, '作为新项目重做…',
                lambda: self.request_site_rework(project_id, rework_token), rework_token is not None)
        if not batch_ids and editable and project['status'] == '开发中' and original_task_id:
            action = add(menu, '补同步开工到这是家',
                         lambda: self.site_start_sync_requested.emit(project_id))
            action.setToolTip('只核对该项目是否进行中；不会提交交付或重发结果不明的开工请求。')
        if (editable and not project.get('website_completed') and not project['zips']
                and project['status'] in ('待开发', '开发中', '待交付')):
            add(menu, '确认无文件交付…', lambda: self.confirm_empty_delivery(project_id))
        if (not batch_ids and editable and project['status'] == '已交付' and original_task_id
                and not project.get('local_empty_delivery') and not project.get('website_ready_review')):
            add(menu, '补同步到这是家…',
                lambda: self.site_delivery_sync_requested.emit(project_id, original_task_id))
        positions = menu._positions_menu = QMenu('ZIP 位置', menu)
        menu.addMenu(positions)
        positions.setEnabled(active and bool(project['zips']))
        for index, version in enumerate(project['zips']):
            item = add(positions, self.project_version_caption(project, version, index),
                       lambda _checked=False, zid=version['id']: self.locate_project_zip(project_id, zid), active)
            item.setToolTip(version['path'])
        menu.addSeparator()
        if project.get('deleted_at'):
            add(menu, '恢复已删除项目', lambda: self.restore_deleted_project(project_id), active)
        else:
            add(menu, '恢复项目' if project.get('archived_at') else '归档项目',
                lambda: self.archive_project(project_id), active)
            if not batch_ids:
                add(menu, '删除项目…', lambda: self.delete_project(project_id), active)
        return menu

    def request_site_rework(self, project_id, menu_token=None):
        try:
            generation = self._project_query_generation
            token = self.service.preview_site_rework(project_id)
            if self._project_query_locked or (menu_token is not None and token != menu_token):
                self.show_notice('项目或账号已变更，请重新打开项目菜单。')
                return
            text = (f'原站 #{token.task_id} · {token.title}\n本机已交付项目 #{project_id}。\n\n'
                    '建立独立的新项目和空工作目录？旧项目、归档和工作量保留，不会补发旧材料。')
            with transient_dialog(QMessageBox(QMessageBox.Question, '作为新项目重做', text,
                                              QMessageBox.Yes | QMessageBox.No, self)) as dialog:
                dialog.setTextFormat(Qt.PlainText)
                dialog.setDefaultButton(QMessageBox.No)
                dialog.button(QMessageBox.Yes).setText('建立新项目')
                if dialog.exec() != QMessageBox.Yes:
                    return
            if self._project_query_locked or generation != self._project_query_generation:
                self.show_notice('项目范围已变更，请重新打开项目菜单。')
                return
            new = self.service.create_site_rework(token, confirmed=True)
        except (ValueError, OSError, KeyError, sqlite3.Error) as error:
            self.show_notice(str(error))
            return
        self.refresh()
        self.show_notice(f'已建立独立重做项目 #{new}，原项目 #{project_id} 保留。')

    def show_project_context_menu(self, project_id, position):
        menu = self.project_context_menu(project_id)
        if menu is not None:
            try:
                menu.exec(position)
            finally:
                menu.deleteLater()

    def _open_selected_project_menu(self):
        if self.current_project is not None and not self.busy:
            self.show_project_context_menu(self.current_project['id'],
                self.project_actions_button.mapToGlobal(self.project_actions_button.rect().bottomLeft()))

    def open_checklist(self):
        from workbox.desktop.checklist_ui import ChecklistDialog
        if self.checklist_dialog is None:
            self.checklist_dialog = ChecklistDialog(self.service, self)
        self.checklist_dialog.show()
        self.checklist_dialog.raise_()

    def open_material_check(self, project_id):
        if self._action_project(project_id) is None:
            return
        if getattr(self, 'material_dialog', None) is not None:
            self.material_dialog.raise_()
            return
        from workbox.desktop.material_check_ui import MaterialCheckDialog
        try:
            dialog = MaterialCheckDialog(self.service, project_id, self)
        except (ValueError, KeyError, sqlite3.Error) as error:
            self.show_notice('材料检查未打开：' + str(error))
            return
        self.material_dialog = dialog
        try:
            dialog.exec()
        finally:
            # Never delete an object whose reader has not safely stopped.
            dialog.shutdown()
            self.material_dialog = None
            dialog.deleteLater()

    @staticmethod
    def project_version_caption(project, version, index):
        prefix = '已交付 · ' if version['id'] == project['delivered_zip_id'] else '可用版 · ' if version.get('approved') else ''
        return prefix + f"V{len(project['zips'])-index} · " + version['filename']

    def open_project_workspace(self, project_id):
        project = self._action_project(project_id)
        if project and (not project.get('archived_at') or project.get('workspace')):
            self.workspace_requested.emit(project_id)

    def change_state(self, project_id, state):
        project = self._action_project(project_id, editable=True)
        if project and state in STATUSES[:3] and state != project['status']:
            self.state_requested.emit(project_id, state)

    def change_urgent(self, project_id, urgent):
        project = self._action_project(project_id, editable=True)
        if project:
            self.urgent_requested.emit(project_id, urgent)

    @staticmethod
    def zip_count_details(version, limit=None):
        if version.get('bundle_state') == 'needs-review':
            return ''
        counts = version.get('file_counts') or []
        if not counts:
            return ''
        shown = counts if limit is None else counts[:limit]
        parts = [f"{fact['project_name']} {fact['file_count']} 个文件 · {fact['decided_status']}" for fact in shown]
        if len(shown) < len(counts):
            parts.append(f'等 {len(counts)} 个项目')
        return '归档时：' + '；'.join(parts)

    @staticmethod
    def zip_caption(record, version, ordinal):
        prefix = ''
        if version.get('bundle_count'):
            prefix += f"{version['bundle_count']} 项目合包 · "
        if version.get('bundle_state') == 'needs-review':
            prefix += '待核对 · '
        if version.get('approved'):
            prefix += (f"可用 {version['approved_count']}/{version['project_count']} 项 · "
                       if version.get('project_count', 0) > 1 else '可用版 · ')
        if ordinal:
            prefix += f'V{ordinal} · '
        caption = prefix + record['filename'] + '\n' + f"{record['project_name'] or '待关联'}    {human_size(record['size'])}    {local_timestamp(record['created_at'])}"
        details = CompactPanel.zip_count_details(version, limit=3)
        return prefix + record['filename'] + '\n' + details if details else caption

    @staticmethod
    def project_caption(project):
        # 将核心状态/类型和来源信息分行，避免批次挤散“生成材料”等短类型名。
        status = project_display_status(project)
        metadata = [project_display_label(project), project.get('project_type_name') or '未分类']
        if project['zip_count']:
            metadata.append(f"ZIP {project['zip_count']}")
        state = ' · '.join(metadata)
        parts = []
        if original := original_task_caption(project):
            parts.append(original)
        if project.get('due_date'):
            due = date.fromisoformat(project['due_date'])
            days = (date.today() - due).days
            caption = f"截止 {project['due_date']}"
            if status != '已交付' and not project.get('archived_at'):
                caption = f'逾期 {days} 天' if days > 0 else ('今天截止' if days == 0 else caption)
            parts.append(caption)
        if project.get('notes'):
            parts.append('有备注')
        if project.get('deleted_at'):
            parts.append('已删除')
        elif project.get('archived_at'):
            parts.append('已归档')
        urgent_prefix = '加急  ' if project['urgent'] and status != '已交付' else ''
        return f"{urgent_prefix}{project['name']}\n{state}" + ('\n' + ' · '.join(parts) if parts else '')

    def edit_details(self, project_id):
        project = self._action_project(project_id)
        if project:
            with transient_dialog(ProjectDetailsDialog(self.service, project, self)) as dialog:
                if dialog.exec() == QDialog.Accepted:
                    self.refresh()
                    self.data_changed.emit()
                    self.show_notice('项目备注与截止日期已保存。', kind='page-success')

    def archive_project(self, project_id):
        project = self._action_project(project_id)
        if not project or project.get('deleted_at'):
            return
        archived = not bool(project.get('archived_at'))
        self.request_bulk([project_id], {'archived': archived})

    def delete_project(self, project_id):
        project = self._action_project(project_id)
        if not project or project.get('deleted_at'):
            return
        answer = QMessageBox.question(self, '删除项目',
            '将项目“'+project['name']+'”移入已删除？\n\n'
            '原文件、工作目录、归档和历史交付记录及统计均保留。\n'
            '可在项目筛选中的“已删除”里恢复。', QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if answer == QMessageBox.Yes:
            self.delete_requested.emit(project_id)

    def request_bulk_delete(self, project_ids):
        if self.busy or not 2 <= len(project_ids) <= 500:
            return
        answer = QMessageBox.question(self, '批量删除项目',
            f'将所选 {len(project_ids)} 个项目移入已删除？\n\n'
            '原文件、工作目录、归档和历史交付记录及统计均保留。\n'
            '可以在项目筛选中的「已删除」恢复。', QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if answer == QMessageBox.Yes and not self.busy:
            self.bulk_delete_requested.emit(project_ids)

    def restore_deleted_project(self, project_id):
        project = self._action_project(project_id)
        if project and project.get('deleted_at'):
            self.restore_deleted_requested.emit(project_id)

    def apply_bulk(self):
        ids = list(self.selected_project_ids())
        if not ids or self.archive_filter.currentData() == 'deleted':
            return
        action = self.bulk_action.currentData()
        if self.busy and action != 'deliver':
            return
        self.bulk_bar.hide()
        if action == 'deliver':
            self.request_bulk_delivery(ids)
            return
        if action.startswith('type:'):
            type_id = int(action.split(':', 1)[1])
            self.assign_project_types(ids, type_id or None)
            return
        if action.startswith('status:'):
            options = {'status': action.split(':', 1)[1]}
        elif action in ('urgent', 'normal'):
            options = {'urgent': action == 'urgent'}
        else:
            options = {'archived': action == 'archive'}
        self.request_bulk(ids, options)

    def request_bulk_delivery(self, ids):
        if not self._can_queue_delivery(ids) or not 1 <= len(ids) <= 500:
            return
        try:
            pending = {project['id']: project for project in self.service.list_projects(status='待交付')}
        except (OSError, RuntimeError, sqlite3.Error) as error:
            self.show_notice('暂时无法读取待交付项目。\n' + str(error))
            return
        if not pending.keys() >= set(ids):
            self.show_notice('批量交付要求所选项目均为日常列表中的待交付项目。')
            return
        targets = [caption for pid in ids if (caption := original_task_caption(pending[pid]))]
        site_note = ''
        if targets:
            numbers = '、'.join(targets[:5]) + (' 等' if len(targets) > 5 else '')
            site_note = (f'\n\n其中 {len(targets)} 项会提交到原站（{numbers}）。'
                         '未登录的任务会等对应材料账号重新登录后再提交。')
        answer = QMessageBox.question(
            self, '批量确认交付',
            f'归档并核对所选 {len(ids)} 个待交付项目的当前工作文件？\n\n'
            '全部核验成功后将它们设为已交付并登记交付记录。' + site_note,
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        )
        if answer == QMessageBox.Yes and self._can_queue_delivery(ids):
            self.bulk_delivery_requested.emit(ids)

    def assign_project_types(self, project_ids, type_id):
        if self.busy or not project_ids:
            return
        # 服务层原子校验仍是最终边界，触发时重新检查操作对象。
        if any(not self._action_project(pid, editable=True) or self.service.get_project(pid).get('deleted_at')
               for pid in project_ids):
            self.show_notice('项目类型未保存：请先恢复已归档或已删除的项目。')
            return
        try:
            self.service.set_project_types(project_ids, type_id)
        except (OSError, ValueError, RuntimeError, sqlite3.Error, KeyError) as error:
            self.show_notice('项目类型未保存：' + str(error))
            return
        self.refresh()
        self.data_changed.emit()
        self.show_notice(f'已更新 {len(project_ids)} 个项目的类型。', kind='page-success')

    def change_selected_project_types(self):
        from workbox.desktop.project_types_ui import choose_project_type
        if self.busy:
            return
        self.bulk_bar.hide()
        ids = list(self.selected_project_ids())
        if not 1 <= len(ids) <= 500:
            return
        try:
            projects = [self.service.get_project(pid) for pid in ids]
        except KeyError:
            self.show_notice('项目已变化，请重新选择。')
            return
        if any(p.get('archived_at') or p.get('deleted_at') for p in projects):
            self.show_notice('项目类型未保存：请先恢复已归档或已删除的项目。')
            return
        accepted, type_id = choose_project_type(self.service, self, projects)
        # 字典管理即时保存，外层取消也应刷新新名称与筛选选项。
        self.refresh()
        if accepted:
            self.assign_project_types(ids, type_id)

    def request_bulk(self, ids, options):
        if self.busy:
            return
        if options.get('archived'):
            answer = QMessageBox.question(self, '归档项目', f'归档所选 {len(ids)} 个项目？\n\n项目会移出日常列表，备注、截止日期、交付记录和 ZIP 均保留，可随时恢复。', QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if answer != QMessageBox.Yes:
                return
        elif 'status' in options:
            rows = [self._project_rows.get(pid) for pid in ids]
            if any(row is None for row in rows):
                self.show_notice('项目已变化，请刷新后重新选择。')
                return
            delivered = tuple(row['id'] for row in rows if row['status'] == '已交付')
            if delivered:
                answer = QMessageBox.question(self, '重新开始项目', '所选项目包含已交付项目。修改状态会清除这些项目当前的交付确认，ZIP 文件仍保留。\n\n继续修改？', QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
                if answer != QMessageBox.Yes:
                    return
                options = dict(options, confirmed_delivered_ids=delivered)
        if not self.busy:
            self.bulk_requested.emit(ids, options)

    def archive_document(self, row):
        project_id, file_id = row.get('project_id'), row.get('work_file_id')
        if not project_id or not file_id or not self._action_project(project_id, editable=True):
            return
        answer = QMessageBox.question(self, '移入历史文稿',
            f'将“{row.get("name", "所选文件")}”移入历史文稿？\n\n'
            '文件会从当前工作目录移出，以后交付不再包含它。可通过文件菜单的“查看历史文稿”找到它。'
            '\n已有交付归档和记录保留。',
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if answer == QMessageBox.Yes and self._action_project(project_id, editable=True):
            self.history_archive_requested.emit(project_id, file_id)

    def confirm_delivery(self, project_id):
        project = self._action_project(project_id, editable=True, queue_delivery=True)
        if not project or project['status'] != '待交付':
            return
        with transient_dialog(ProjectDeliveryDialog(project, self)) as dialog:
            if dialog.exec() != QDialog.Accepted:
                return
            project = self._action_project(project_id, editable=True, queue_delivery=True)
            if not project or project['status'] != '待交付':
                return
            zid = dialog.version_box.currentData()
            version = next((version for version in project['zips'] if version['id'] == zid), None)
            if zid is None or (version and version.get('bundle_state') != 'needs-review'):
                self.delivery_requested.emit(project_id, zid)

    def confirm_empty_delivery(self, project_id):
        project = self._action_project(project_id, editable=True, queue_delivery=True)
        if not project:
            return
        if not self.service.can_confirm_empty_delivery(project_id):
            self.show_notice('无法确认无文件交付。请检查项目状态和工作文件。')
            return
        dialog = QMessageBox(QMessageBox.Question, '确认无文件交付',
            f'将“{project["name"]}”标记为已交付？\n\n'
            '只更新本机状态和批次进度。不生成归档，不计入实际文件交付统计，也不会提交到网页。',
            QMessageBox.Yes | QMessageBox.No, self)
        dialog.button(QMessageBox.Yes).setText('确认交付')
        dialog.button(QMessageBox.No).setText('取消')
        dialog.setDefaultButton(QMessageBox.No)
        dialog.setEscapeButton(QMessageBox.No)
        if dialog.exec() == QMessageBox.Yes and self._action_project(project_id, editable=True, queue_delivery=True):
            self.empty_delivery_requested.emit(project_id)

    def deliver_from_board(self, project_id):
        if self._project_query_locked or project_id not in self._project_rows:
            return
        if not self._can_queue_delivery((project_id,)) or (not self.busy and self.business_page_busy()):
            return
        self.board_delivery_requested.emit(project_id)

    def locate_project_zip(self, project_id, zip_id):
        project = self._action_project(project_id)
        version = next((version for version in project['zips'] if version['id'] == zip_id), None) if project else None
        if version:
            self.folder_requested.emit(str(Path(version['path']).parent))

    def locate_zip(self):
        token = self._zip_action_token()
        if token is not None:
            folder = str(Path(self.service.db.get_zip(token[2])['path']).parent)
            if token == self._zip_action_token():
                self.folder_requested.emit(folder)

    def rename_project(self, project_id):
        project = self._action_project(project_id, editable=True)
        if project:
            from workbox.desktop.project_change_ui import ProjectChangeDialog
            with transient_dialog(ProjectChangeDialog(project, self)) as dialog:
                dialog.preview_requested.connect(lambda request: self.project_change_preview_requested.emit(dialog, request))
                if dialog.exec() == QDialog.Accepted and dialog.request:
                    self.project_change_requested.emit(dialog.request)

    def show_source(self, project_id):
        project = self._action_project(project_id)
        if project:
            dialog = QDialog(self)
            dialog.setWindowTitle('收录原文')
            dialog.resize(560, 400)
            layout = QVBoxLayout(dialog)
            text = QPlainTextEdit(project['raw_text'])
            text.setReadOnly(True)
            layout.addWidget(text)
            close = button('关闭')
            close.clicked.connect(dialog.accept)
            layout.addWidget(close)
            with transient_dialog(dialog):
                dialog.exec()

    def link_package(self):
        token = self._zip_action_token()
        if token is None or self.busy:
            return
        zid = token[2]
        if self.service.db.get_zip_bundle(zid) or self.service.is_bundle_candidate(self.service.db.get_zip(zid)['filename']):
            self.recognize_package()
            return
        project_id = self.choose_file_project('交付包：' + self.service.db.get_zip(zid)['filename'])
        if project_id is not None and self._zip_confirmation_current(token):
            self.link_requested.emit(zid, project_id)

    def choose_reviewed_file_project(self, filename, choices, generation):
        """One explicit project ID, immutable authorized choices; no default or fallback."""
        if not choices or generation.is_set():
            return None
        dialog = QDialog(self)
        dialog.setWindowTitle('核对数字标题收件')
        dialog.resize(670, 420)
        layout = QVBoxLayout(dialog)
        heading = label(filename, 'title', True)
        heading.setTextFormat(Qt.PlainText)
        heading.setFocusPolicy(Qt.StrongFocus)
        layout.addWidget(heading)
        excluded = len(choices[0].route_ids) - len(choices)
        note = '文件名有两种读法。请确认原站任务和本机编号；不会自动创建项目或覆盖材料。'
        if excluded>0:
            note += f' 另有 {excluded} 个候选当前未核实或此入口不支持，未列出。'
        layout.addWidget(label(note, 'subtle', True))
        rows = QListWidget()
        rows.setAccessibleName('已核实的候选项目')
        layout.addWidget(rows, 1)
        for choice in choices:
            row = QListWidgetItem(choice.label, rows)
            row.setData(Qt.UserRole, choice.project_id)
        rows.clearSelection()
        rows.setCurrentRow(-1)
        confirm = button('确认收进选择的项目', True)
        confirm.setAutoDefault(False)
        confirm.setDefault(False)
        confirm.setEnabled(False)
        layout.addWidget(confirm)
        rows.itemSelectionChanged.connect(lambda: confirm.setEnabled(
            len(rows.selectedItems())==1 and not generation.is_set()))
        confirm.clicked.connect(lambda: dialog.accept() if
                                len(rows.selectedItems())==1 and not generation.is_set() else dialog.reject())
        watch = QTimer(dialog)
        watch.timeout.connect(lambda: dialog.reject() if generation.is_set() else None)
        watch.start(50)
        heading.setFocus(Qt.OtherFocusReason)
        def no_default():
            heading.setFocus(Qt.OtherFocusReason)
            rows.clearSelection()
            rows.setCurrentItem(None)
        QTimer.singleShot(0, dialog, no_default)
        with transient_dialog(dialog):
            if dialog.exec() == QDialog.Accepted and not generation.is_set() and len(rows.selectedItems())==1:
                return rows.selectedItems()[0].data(Qt.UserRole)
        return None

    def choose_file_project(self, filename):
        dialog = QDialog(self)
        dialog.setWindowTitle('选择文件对应的项目')
        dialog.resize(560, 410)
        layout = QVBoxLayout(dialog)
        layout.addWidget(label(filename, 'title', True))
        layout.addWidget(label('无法唯一匹配时，请明确选择。原文件保持不动。', 'subtle'))
        search = QLineEdit()
        search.setAccessibleName('查找文件对应的项目')
        search.setClearButtonEnabled(True)
        search.setPlaceholderText('搜索项目或批次')
        choices = WorkbenchListWidget()
        standard_list_scrolling(choices)
        layout.addWidget(search)
        layout.addWidget(choices, 1)
        def load():
            populate(choices, [p for p in self.service.list_projects(search.text()) if not p.get('reworked_as_id')],
                     lambda p: p['name'] + '\n' + (original_task_caption(p) or p['batch_name'])
                     + (f" · 重做第{p['local_rework_round']}轮 · 本机 #{p['id']}" if p.get('local_rework_round') else ''))
        search.textChanged.connect(load)
        load()
        confirm = button('选择此项目', True)
        confirm.setEnabled(False)
        choices.itemSelectionChanged.connect(lambda: confirm.setEnabled(bool(choices.selectedItems())))
        layout.addWidget(confirm)
        confirm.clicked.connect(lambda: dialog.accept() if selected(choices) is not None else None)
        with transient_dialog(dialog):
            if dialog.exec() == QDialog.Accepted:
                return selected(choices)
        return None

    def approve_package(self):
        token = self._zip_action_token()
        if token is None or self.busy:
            return
        zid = token[2]
        count = len(self.service.db.zip_project_ids(zid))
        answer = QMessageBox.question(self, '标记可用版本', f'你已检查这个版本并确认可用？\n\n将设为关联的 {count} 个项目的可用版本。该标记不会确认交付，后续新归档不会替换此标记。', QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if answer == QMessageBox.Yes and self._zip_confirmation_current(token):
            self.approve_requested.emit(zid)

    def recognize_package(self):
        token = self._zip_action_token()
        if token is None or self.busy:
            return
        zid = token[2]
        record = self.service.db.get_zip(zid)
        bundle = self.service.db.get_zip_bundle(zid)
        dialog = QDialog(self)
        dialog.setWindowTitle('核对多项目 ZIP')
        dialog.resize(600, 380)
        layout = QVBoxLayout(dialog)
        layout.addWidget(label(record['filename'], 'title', True))
        layout.addWidget(label('按原始文件名和包内目录核对。当前新版本规则：' + zip_delivery_hint(self.service.workspaces.settings()) +
            ' 已有归档保留原判定；待核对时不猜测项目状态。', 'subtle', True))
        members = QPlainTextEdit()
        members.setReadOnly(True)
        members.setPlainText(('\n'.join(bundle['member_names']) + '\n\n' + bundle['reason']) if bundle else '此包尚未识别。点击下方按钮读取包内项目名称。')
        layout.addWidget(members, 1)
        batch = QComboBox()
        batch.setAccessibleName('合包所属批次')
        batch.addItem('自动核对唯一批次', None)
        for row in self.service.list_batches():
            batch.addItem(row['name'], row['id'])
        layout.addWidget(batch)
        row = QHBoxLayout()
        row.addStretch()
        cancel = button('取消')
        confirm = button('识别并更新项目', True)
        cancel.clicked.connect(dialog.reject)
        confirm.clicked.connect(dialog.accept)
        row.addWidget(cancel)
        row.addWidget(confirm)
        layout.addLayout(row)
        with transient_dialog(dialog):
            if dialog.exec() == QDialog.Accepted and self._zip_confirmation_current(token):
                self.bundle_requested.emit(zid, batch.currentData())

    def edit_directories(self):
        if self.business_page_busy():
            return
        open_classification = False
        with transient_dialog(DirectorySettingsDialog(self.service, self)) as dialog:
            if dialog.exec() == QDialog.Accepted:
                self.refresh()
                self.show_notice('工作设置已保存。已有文件、历史判定和交付记录保留。', kind='page-success')
            elif getattr(dialog, 'types_changed', False):
                self.refresh()
            if getattr(dialog, 'types_changed', False):
                self.data_changed.emit()
            open_classification = getattr(dialog, 'open_classification', False)
        if open_classification:
            self.show_archive_classification()

    def show_quick_start(self):
        from workbox.desktop.onboarding_ui import QuickStartDialog
        with transient_dialog(QuickStartDialog(self.service, self)) as dialog:
            dialog.exec()

    def show_intake_log(self):
        with transient_dialog(FileIntakeLogDialog(self.service, self)) as dialog:
            dialog.exec()

    def show_sources(self):
        dialog = QDialog(self)
        dialog.setWindowTitle('ZIP 自动归档监视')
        dialog.resize(650, 420)
        layout = QVBoxLayout(dialog)
        text = QPlainTextEdit()
        text.setReadOnly(True)
        states = {'pending': '等待文件稳定并归档', 'archived': '最近内容已归档', 'paused': '项目已归档或来源已暂停', 'error': '暂未归档', 'copy-retained': '工作副本未修改'}
        text.setPlainText('\n\n'.join(s['source_path'] + '\n' + states.get(s.get('state'), '等待检查') + ('\n' + s['last_error'] if s['last_error'] else '') for s in self.service.snapshots.list_sources()) or '还没有 ZIP 来源。项目工作目录内的新 ZIP 会自动发现，也可主动拖入。')
        layout.addWidget(text)
        close = button('关闭')
        close.clicked.connect(dialog.accept)
        layout.addWidget(close)
        with transient_dialog(dialog):
            dialog.exec()

    def review_text(self, *_):
        rid = selected(self.receipt_list)
        row = next((r for r in self.service.pending_receipts() if r['id'] == rid), None)
        if row:
            with transient_dialog(ReviewDialog(self.service, row, self)) as dialog:
                dialog.exec()
            self.refresh()
            self.data_changed.emit()

    def dismiss_text(self):
        rid = selected(self.receipt_list)
        if rid is not None:
            self.service.dismiss_receipt(rid)
            self.refresh()
            self.data_changed.emit()

    def show_notice(self, message, *, kind='persistent', page=None):
        self._notice_timer.stop()
        if kind == 'storage-blocked':
            self._storage_notice = message
            self._render_notice()
            return
        if (kind in ('intake-success', 'page-success')
                and (self._project_read_error or self._storage_notice or self._auxiliary_read_errors)):
            return
        self._notice_message = message
        self._notice_kind = kind
        self._notice_pages = ()
        if kind == 'intake-success':
            self._notice_pages = (self.tabs.widget(0), self.tabs.widget(1))
        elif kind == 'page-success':
            self._notice_pages = (page or self.tabs.currentWidget(),)
        self._render_notice()

    def clear_notice(self, kind):
        if self._notice_kind == kind:
            self.show_notice('')

    def _set_detail_read_error(self, project_id=None, message=''):
        self._detail_error_owner = (self.service, project_id) if message else None
        self._set_auxiliary_read_error('detail', message)

    def _set_auxiliary_read_error(self, key, message):
        if message:
            self._auxiliary_read_errors[key] = message
        elif not self._auxiliary_read_errors.pop(key, None):
            return
        self._render_notice()

    def _render_notice(self):
        # 读取/恢复错误独立于任务进度，不能被后续成功提示或计时器冲掉。
        # A selected detail and the archive overview can fail in the same refresh.
        # Keep the retry instruction first without dropping the other diagnostics.
        detail_error = self._auxiliary_read_errors.get('detail', '')
        other_errors = [message for key, message in self._auxiliary_read_errors.items() if key != 'detail']
        priority_error = '\n'.join(filter(None, (self._storage_notice, self._project_read_error,
                                                detail_error, *other_errors)))
        message = priority_error or self._notice_message
        show_details = not priority_error and self._notice_kind == 'delivery-error'
        self.notice.setWordWrap(show_details)
        self.notice.setMaximumHeight(self.maximumHeight() if show_details else 72)
        self.notice.setTextInteractionFlags(
            Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard if show_details else Qt.NoTextInteraction)
        headline = message.partition('\n')[0]
        if detail_error and other_errors and not (self._storage_notice or self._project_read_error):
            headline = ' · '.join([headline, *(error.partition('：')[0] for error in other_errors)])
        self.notice.setText(message if show_details else headline)
        self.notice.setToolTip(message)
        self.notice.setAccessibleDescription(message)
        self.sync_notice_visibility()
        if priority_error:
            self._notice_timer.stop()
        elif message and self._notice_pages:
            self._notice_timer.start()

    def sync_notice_visibility(self):
        self.notice.setVisible(bool(self.notice.toolTip()) and
                               (bool(self._storage_notice or self._project_read_error or self._auxiliary_read_errors)
                                or not self._notice_pages or self.tabs.currentWidget() in self._notice_pages))

    def closeEvent(self, event):
        self.hide()
        event.ignore()

    def hideEvent(self, event):
        self.project_filter_panel.hide()
        self.bulk_bar.hide()
        super().hideEvent(event)

    def sync_theme_menu(self, *_):
        for mode, action in self.theme_actions.items():
            action.setChecked(mode == current_mode())
        slider = self.font_scale_slider
        if slider.isSliderDown() or self._font_scale_timer.isActive():
            return
        scale = current_font_scale()
        with QSignalBlocker(slider):
            slider.setValue(scale)
        self._update_font_scale_sample(scale)

    def _update_font_scale_sample(self, scale):
        sample = self.font_scale_sample
        sample.setText(f'界面字号预览  {scale}%')
        style = f'font-size: {scaled_font_px(17, scale)}px;'
        if sample.styleSheet() != style:
            sample.setStyleSheet(style)

    def _preview_font_scale(self, scale):
        # Keep pointer motion local: no global style/layout or SQLite write.
        self._update_font_scale_sample(scale)
        if not self.font_scale_slider.isSliderDown():
            self._font_scale_timer.start()

    def _commit_font_scale(self):
        self._font_scale_timer.stop()
        self.change_font_scale(self.font_scale_slider.value())

    def change_font_scale(self, scale):
        if scale != current_font_scale():
            try:
                set_font_scale(scale, self.service)
            except (OSError, ValueError, RuntimeError, sqlite3.Error) as error:
                self.show_notice('字号未保存，原大小保留：' + str(error))
        self.sync_theme_menu()

    def change_theme(self, mode):
        try:
            set_theme(mode, self.service)
        except (OSError, ValueError, RuntimeError, sqlite3.Error) as error:
            self.show_notice('外观未保存，原主题保留：' + str(error))
        self.sync_theme_menu()

    def resize_navigation(self):
        narrow = self.width() < 900
        compact_alerts = narrow and not self.nav_zip.isHidden() and not self.nav_review.isHidden()
        margin = 4 if compact_alerts else (10 if narrow else 14)
        self.navigation.layout().setContentsMargins(margin, 6, margin, 6)
        self.navigation.layout().setSpacing(1 if compact_alerts else 4)
        self.brand_label.setVisible(not narrow)
        for control, caption in self.nav_controls:
            control.setProperty('compactNav', False)
            text = getattr(self, '_today_caption', caption) if control is self.today_button else caption
            if control is self.nav_review:
                text = getattr(self, '_review_caption', caption)
            elif control is self.nav_zip:
                text = getattr(self, '_zip_caption', caption)
            if narrow and control is self.settings_button:
                text = ''
            elif compact_alerts and control is self.nav_team:
                text = ''
            elif narrow and control is self.today_button:
                text = '今日工作量 ' + getattr(self, '_today_compact_caption', '0')
            elif narrow and control is self.nav_review and getattr(self, '_review_count', 0) > 99:
                text = '待核对 99+'
            elif narrow and control is self.nav_zip:
                if getattr(self, '_zip_attention_unreadable', False):
                    text = 'ZIP 状态不可读'
                elif getattr(self, '_zip_review_count', 0) and getattr(self, '_zip_error_count', 0):
                    text = 'ZIP 核对/异常'
            if hasattr(control, 'setCompactCount'):
                control.setCompactCount(None)
            control.setText(text)
            control.setMinimumWidth(0)
            control.setMaximumWidth(16777215)
            control.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
            control.style().unpolish(control)
            control.style().polish(control)

    def resizeEvent(self, event):
        # 小窗口优先保留操作控件和可滚动项目列表。
        compact = self.height() < 560
        narrow = self.width() < 900
        self.resize_navigation()
        density_changed = self.property('dense') != compact
        self.setProperty('dense', compact)
        self.document_pane.set_compact(compact)
        self.header_surface.layout().setContentsMargins(10 if compact else 14, 4 if compact else 6,
                                                       10 if compact else 14, 4 if compact else 6)
        self.search.setMinimumHeight(28 if compact else 32)
        self.urgent_filter.setText('加急' if narrow else '只看加急')
        self.project_page_layout.setContentsMargins(8 if compact else 12, 4 if compact else 6,
                                                   8 if compact else 12, 4 if compact else 6)
        self.project_page_layout.setSpacing(3 if compact else 5)
        self.project_card_layout.setContentsMargins(0, 0, 6 if compact else 8, 0)
        self.project_card_layout.setSpacing(2 if compact else 5)
        self.project_scope_tools.layout().setSpacing(0 if compact else 4)
        self.document_card_layout.setContentsMargins(8 if compact else 14, 4 if compact else 8,
                                                     8 if compact else 14, 4 if compact else 8)
        self.document_card_layout.setSpacing(4 if compact else 6)
        if density_changed:
            # 样式重算可能触发布局，不能在Qt仍处理resize时重入polish。
            QTimer.singleShot(0, self, self._apply_density)
        super().resizeEvent(event)
        self._sync_project_layout()
        QTimer.singleShot(0, self, self._fit_project_width)
        if self.today_dialog is not None:
            self.today_dialog._sync_embedded_layout()
        QTimer.singleShot(0, self, self._reveal_current_after_resize)

    def _remember_project_split(self, *_):
        self._project_split_manual = True
        if not self._project_narrow:
            self._project_wide_sizes = self.project_splitter.sizes()

    def _remember_clicked_project_detail(self, *_):
        if not self._project_narrow:
            self.show_project_detail()

    def _enable_project_board(self):
        self._project_board_mode = True
        self._project_detail_open = False
        self._board_blank_press = None
        self.project_board.attach_detail(self.document_side)
        self.document_side.setAccessibleName('项目详情')
        self.document_side.setAccessibleDescription('按 Esc 返回项目看板。')
        for widget in self._board_blank_surfaces():
            widget.installEventFilter(self)
        self.document_pane.table.viewport().installEventFilter(self)
        self.project_view_tools.addWidget(self.project_selection_tools)
        self.project_view_tools.addStretch()
        self.project_view_tools.addWidget(self.project_export_button)
        self.project_view_tools.addWidget(self.added_date_filter)
        self.project_board.layout().insertWidget(0, self.active_project_filters)
        self.project_board.layout().insertWidget(1, self.empty)
        self.project_board.layout().insertWidget(2, self.empty_clear_filters_button, 0, Qt.AlignLeft)
        self.project_board.layout().insertWidget(3, self.deleted_note)
        self.select_all_button.setToolTip('全选可见看板项目（Ctrl+A）。Ctrl 点选增减，Shift 连选。')
        self.project_selection_tools.show()
        self.project_export_button.show()
        self.added_date_filter.show()
        self.urgent_filter.setToolTip('按看板的紧急度标记筛选。')
        self.project_view_stack.setCurrentWidget(self.project_board)
        self._sync_project_layout()

    def show_project_board(self):
        if not self._project_board_mode:
            self._enable_project_board()
        self.show_projects_page()
        self._refresh_project_filters(preserve_project_position=True)

    def show_projects_page(self):
        self.tabs.setCurrentIndex(0)
        if self._project_board_mode:
            if self._project_detail_open:
                self.show_project_queue()
            else:
                self._set_detail_read_error()

    def switch_board_project(self, project_id):
        if self._project_detail_open and project_id != self.document_pane.project_id:
            self.open_board_project(project_id)

    def open_board_project(self, project_id):
        row = self._project_rows.get(project_id)
        if row is None or self._project_read_error or self._refresh_after_drag:
            return False
        populate(self.project_list, [row], self.project_caption)
        with QSignalBlocker(self.project_list):
            self.project_list.setCurrentRow(0)
        self.select_project()
        self.show_project_detail()
        return self.document_pane.project_id == project_id

    def _drag_from_board(self, project_id, source):
        if self.busy or self._project_query_locked or project_id not in self._project_rows:
            return
        self._board_dragging = True
        try:
            self.board_file_drag_requested.emit(project_id, source)
        finally:
            self._board_dragging = False
            QTimer.singleShot(0, self, self._finish_scroll)

    def show_project_detail(self, *_):
        if self.document_pane.project_id is None:
            return
        if self._project_board_mode:
            self._project_detail_open = True
            self._sync_project_layout()
            return
        if not self._project_detail_open:
            item = self.project_list.itemAt(QPoint(2, 0))
            self._project_queue_anchor = (item.data(Qt.UserRole), self.project_list.visualItemRect(item).top()) if item else None
        self._project_detail_open = True
        self._sync_project_layout()
        if self._project_narrow:
            self.project_back_button.setFocus(Qt.OtherFocusReason)

    def show_project_queue(self):
        self._set_detail_read_error()
        was_detail_open = self._project_detail_open
        self._project_detail_open = False
        if self._project_board_mode:
            self._board_blank_press = None
            self._sync_project_layout()
            if was_detail_open:
                self.project_board.keep_detail_dismiss_scroll()
            if not self.project_board.focus_project(self.document_pane.project_id, select=False):
                self.search.setFocus(Qt.OtherFocusReason)
            return
        self._sync_project_layout()
        self.project_list.setFocus(Qt.OtherFocusReason)
        QTimer.singleShot(0, self, self._restore_queue_anchor)

    def _can_dismiss_board_detail(self):
        return (self._project_board_mode and self._project_detail_open and self.document_side.isVisible()
                and QApplication.activePopupWidget() is None and QApplication.activeModalWidget() is None)

    def keyPressEvent(self, event):
        if (event.key() == Qt.Key_Escape and event.modifiers() == Qt.NoModifier
                and self._can_dismiss_board_detail()
                and not isinstance(self.focusWidget(), (QtLineEdit, QPlainTextEdit, QTextEdit))):
            self.show_project_queue()
            event.accept()
        else:
            super().keyPressEvent(event)

    def eventFilter(self, watched, event):
        kind = event.type()
        if (kind not in (QEvent.MouseButtonPress, QEvent.MouseButtonRelease, QEvent.MouseMove)
                or not self._can_dismiss_board_detail()):
            return super().eventFilter(watched, event)
        point = event.globalPosition().toPoint()
        if kind == QEvent.MouseButtonPress:
            self._board_blank_press = point if event.button() == Qt.LeftButton and self._is_board_blank(point) else None
        elif self._board_blank_press is not None:
            if (point - self._board_blank_press).manhattanLength() >= QApplication.startDragDistance():
                self._board_blank_press = None
            elif kind == QEvent.MouseButtonRelease:
                self._board_blank_press = None
                if event.button() == Qt.LeftButton and self._is_board_blank(point):
                    self.show_project_queue()
                    return True
        return super().eventFilter(watched, event)

    def _board_blank_surfaces(self):
        yield from (self, self.navigation, self.workbench, self.header_surface, self.project_view_header,
                    self.project_board, self.document_side, self.document_heading, self.project_actions_row,
                    self.document_pane)
        for lane in self.project_board.lanes.values():
            yield lane
            yield lane.scroll.viewport()
            if lane.scroll.widget() is not None:
                yield lane.scroll.widget()

    def _is_board_blank(self, global_point):
        local_point = self.mapFromGlobal(global_point)
        if not self.rect().contains(local_point):
            return False
        # 使用落点最上层的控件，避免鼠标事件冒泡后将文件行或按钮认作容器空白。
        widget = self.childAt(local_point) or self
        table = self.document_pane.table
        if widget is table.viewport():
            return not table.indexAt(widget.mapFromGlobal(global_point)).isValid()
        return widget in self._board_blank_surfaces()

    def _restore_queue_anchor(self):
        if not self._project_queue_anchor or self._project_detail_open:
            return
        pid, top = self._project_queue_anchor
        item = next((self.project_list.item(i) for i in range(self.project_list.count())
                     if self.project_list.item(i).data(Qt.UserRole) == pid), None)
        if item is not None:
            self.project_list.scrollToItem(item, QAbstractItemView.PositionAtTop)
            bar = self.project_list.verticalScrollBar()
            bar.setValue(bar.value() - top)

    def _sync_project_layout(self):
        if not hasattr(self, '_project_narrow'):
            return
        margins = self.project_card_layout.contentsMargins()
        filter_width = self.added_date_filter.minimumSizeHint().width() + 70
        self.project_side.setMinimumWidth(
            max(self.status_segments.sizeHint().width(), filter_width)
            + margins.left() + margins.right())
        narrow = self.workbench.width() < 900
        changed = narrow != self._project_narrow
        if changed and narrow and not self._project_wide_sizes:
            sizes = self.project_splitter.sizes()
            if all(sizes):
                self._project_wide_sizes = sizes
        self._project_narrow = narrow
        has_preview = self.document_pane.project_id is not None
        detail = self._project_detail_open and has_preview
        self.project_side.setVisible(not self._project_board_mode and (not narrow or not detail))
        if self._project_board_mode:
            if self.project_board.set_detail_project(self.document_pane.project_id if detail else None):
                self.update_actions()
            if detail:
                # 刷新看板时滚动区的内容控件会重建，重新监听当前内容的空白。
                for lane in self.project_board.lanes.values():
                    if (content := lane.scroll.widget()) is not None and lane.isVisible():
                        content.installEventFilter(self)
        else:
            self.document_side.setVisible(detail or not narrow)
        self.project_detail_button.setVisible(not self._project_board_mode and narrow and not detail and has_preview)
        self.project_view_header.setVisible(self._project_board_mode)
        detail_command = self.tabs.currentIndex() == 0 and detail and narrow and not self._project_board_mode
        if detail_command:
            self.project_filter_panel.hide()
            self.bulk_bar.hide()
        self.project_back_button.setVisible(detail_command)
        if self.tabs.currentIndex() in (0, 1):
            self.search.setVisible(not detail_command)
        self.project_filter_button.setVisible(self.tabs.currentIndex() == 0 and not detail_command)
        self.clear_project_filters.setVisible(self.tabs.currentIndex() == 0 and not detail_command
            and any(not chip.isHidden() for chip in self.project_filter_chips.values()))
        if self.files_button.property('contextSecondary') != detail_command:
            self.files_button.setProperty('contextSecondary', detail_command)
            self.files_button.style().unpolish(self.files_button)
            self.files_button.style().polish(self.files_button)
        if changed and not narrow and self._project_wide_sizes:
            self.project_splitter.setSizes(self._project_wide_sizes)

    def _apply_density(self):
        apply_to(self)
        for title in (self.page_title, self.project_title):
            title.style().unpolish(title)
            title.style().polish(title)
            title.updateGeometry()

    def _fit_project_width(self):
        if (self._project_board_mode or self._project_narrow or self._project_split_manual or not self.isVisible()
                or not self.document_side.isVisible()):
            return
        available = sum(self.project_splitter.sizes())
        if available > 420:
            width = max(360, self.project_side.minimumWidth())
            self.project_splitter.setSizes([width, available - width])

    def _reveal_current_after_resize(self):
        item = self.project_list.currentItem()
        if item and not self.project_list.verticalScrollBar().isSliderDown():
            self.project_list.doItemsLayout()
            # 仅补全当前已在视野中的选中行；选中项在屏外时保留正在阅读的顶行。
            if self.project_list.viewport().rect().intersects(self.project_list.visualItemRect(item)):
                self.project_list.scrollToItem(item, QAbstractItemView.EnsureVisible)


class ProjectDeliveryDialog(QDialog):
    """确认单个项目的交付内容。"""
    def __init__(self, project, parent=None):
        super().__init__(parent)
        self.project = project
        self.setWindowTitle('确认交付 · ' + project['name'])
        self.resize(520, 230)
        layout = QVBoxLayout(self)
        from workbox.desktop.dialog_chrome import add_header, add_actions
        apply_to(self)
        add_header(layout, '确认本次交付', project['name'], icon=FluentIcon.DOCUMENT, eyebrow='WORKBOX / 交付确认')
        if original := original_task_caption(project):
            layout.addWidget(label(f'确认后将同步提交到{original}。若未登录，工作箱会等这个材料账号重新登录后再提交。', 'subtle', True))
        caption = label('交付内容')
        layout.addWidget(caption)
        self.version_box = QComboBox()
        self.version_box.setAccessibleName('交付包版本')
        self.version_box.setMinimumContentsLength(16)
        self.version_box.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        caption.setBuddy(self.version_box)
        self.version_box.addItem('归档项目工作文件（无需 ZIP）', None)
        for index, version in enumerate(project['zips']):
            text = CompactPanel.project_version_caption(project, version, index)
            if version.get('bundle_state') == 'needs-review':
                text = '待核对 · ' + text
            self.version_box.addItem(text, version['id'])
            facts = CompactPanel.zip_count_details(version)
            self.version_box.setItemData(self.version_box.count()-1,
                version['path'] + '\nSHA256: ' + version['sha256'] + ('\n' + facts if facts else ''), Qt.ToolTipRole)
        layout.addWidget(self.version_box)
        self.explanation = label('', wrap=True)
        layout.addWidget(self.explanation)
        controls = QHBoxLayout()
        controls.addStretch()
        self.cancel_button = button('取消')
        self.confirm_button = button('确认交付', True)
        self.cancel_button.setToolTip('按 Esc 取消')
        self.confirm_button.setToolTip('按 Enter 确认交付')
        self.cancel_button.clicked.connect(self.reject)
        self.confirm_button.clicked.connect(self.confirm)
        controls.addWidget(self.cancel_button)
        controls.addWidget(self.confirm_button)
        add_actions(layout, controls)
        self.version_box.currentIndexChanged.connect(self.update_choice)
        self.update_choice()
        self.confirm_button.setDefault(True)
        self.confirm_button.setFocus(Qt.OtherFocusReason)

    def update_choice(self, *_):
        zid = self.version_box.currentData()
        version = next((version for version in self.project['zips'] if version['id'] == zid), None)
        needs_review = bool(version and version.get('bundle_state') == 'needs-review')
        if needs_review:
            text = '这个 ZIP 的包内项目尚待核对，请先在 ZIP 库完成核对，再确认交付。'
        elif zid is None:
            text = '复制归档项目工作目录中的文件与子目录，保留原件和原文件名；逐项校验成功后设为已交付。首次交付计入当天统计；补交只保留记录。'
        else:
            text = '将所选 ZIP 版本手动设为已交付，不受文件数量判断限制；首次交付计入当天统计，补交只保留记录。可用版本标记独立保留。'
        self.explanation.setText(text)
        self.confirm_button.setEnabled(not needs_review)

    def confirm(self):
        if self.confirm_button.isEnabled():
            self.accept()


class FileIntakeLogDialog(QDialog):
    """普通文件收录的只读事实，不补推旧记录的归属依据。"""

    STATUS_TEXT = {
        'copied': '已收录', 'duplicate': '内容重复', 'failed': '失败',
        'cancelled': '已取消', 'needs-choice': '待选择', 'historical': '旧记录',
    }

    def __init__(self, service, parent=None):
        super().__init__(parent)
        self.service = service
        self.rows = []
        self.setWindowTitle('普通文件收录记录')
        apply_to(self)
        self.resize(860, 610)
        self.setMinimumSize(640, 460)
        layout = QVBoxLayout(self)
        from workbox.desktop.dialog_chrome import add_header, add_actions
        add_header(layout, '收录历史', '查看来源、去向和判断依据；此窗口只读。', icon=FluentIcon.HISTORY)
        self.scope_note = label('这里只记录普通文件收录；ZIP 请查看 ZIP 版本记录。旧记录未记录判断依据。', 'subtle', True)
        layout.addWidget(self.scope_note)
        search_row = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setAccessibleName('搜索收录记录')
        self.search.setPlaceholderText('搜索文件名、项目、路径或判断依据')
        self.search.setClearButtonEnabled(True)
        self.refresh_button = button('刷新')
        self.refresh_button.setAutoDefault(False)
        search_row.addWidget(self.search, 1)
        search_row.addWidget(self.refresh_button)
        layout.addLayout(search_row)
        self.summary = label('', 'subtle', True)
        layout.addWidget(self.summary)
        self.table = WorkbenchTableWidget(0, 4)
        self.table.setAccessibleName('普通文件收录记录列表')
        self.table.setHorizontalHeaderLabels(['时间（本地）', '结果', '文件名', '项目'])
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Interactive)
        for column, width in enumerate((170, 100, 260, 180)):
            self.table.setColumnWidth(column, width)
        self.table.setMinimumHeight(130)
        layout.addWidget(self.table, 2)
        layout.addWidget(label('收录详情（可选中文字并复制）', 'subtle'))
        self.details = QPlainTextEdit()
        self.details.setAccessibleName('收录记录只读详情')
        self.details.setReadOnly(True)
        self.details.setPlaceholderText('选择一条记录，查看来源、去向与判断依据。')
        self.details.setMinimumHeight(110)
        layout.addWidget(self.details, 1)
        actions = QHBoxLayout()
        actions.addStretch()
        close = button('关闭')
        close.setAutoDefault(False)
        close.clicked.connect(self.accept)
        actions.addWidget(close)
        add_actions(layout, actions)
        self.table.itemSelectionChanged.connect(self.show_details)
        self.search.textChanged.connect(self.refresh)
        self.refresh_button.clicked.connect(self.refresh)
        self.refresh()

    def refresh(self, *_):
        self.table.setRowCount(0)
        self.details.clear()
        self.rows = []
        try:
            self.rows = self.service.intake_log.list_recent(query=self.search.text(), limit=200)
        except Exception as error:
            self.summary.setText('读取收录记录失败：' + str(error) + '。可点击「刷新」重试。')
            return
        self.table.blockSignals(True)
        self.table.setRowCount(len(self.rows))
        for index, record in enumerate(self.rows):
            values = (local_timestamp(record['created_at']),
                      self.STATUS_TEXT.get(record['status'], record['status']),
                      record['filename'], record['project_name'] or '未指定')
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setFlags(Qt.ItemIsSelectable | Qt.ItemIsEnabled)
                item.setToolTip(value)
                self.table.setItem(index, column, item)
        self.table.clearSelection()
        self.table.setCurrentCell(-1, -1)
        self.table.blockSignals(False)
        if self.rows:
            self.summary.setText(f'显示最近 {len(self.rows)} 条记录，最多 200 条；可搜索更早的记录。')
        else:
            self.summary.setText('没有匹配的收录记录。' if self.search.text().strip() else '还没有普通文件收录记录。')

    def show_details(self):
        index = self.table.currentRow()
        if not self.table.selectedItems() or not 0 <= index < len(self.rows):
            self.details.clear()
            return
        record = self.rows[index]
        historical = record['status'] == 'historical'
        manual = record['manual']
        manual_text = '未记录' if manual is None else ('是' if manual else '否')
        candidates = ', '.join(str(value) for value in record['candidate_ids'])
        candidates = candidates or ('未记录' if historical else '无')
        project = record['project_name'] or '未指定'
        if record['project_id'] is not None:
            project += f"（#{record['project_id']}）"
        self.details.setPlainText('\n'.join((
            '时间（本地）：' + local_timestamp(record['created_at']),
            '结果：' + self.STATUS_TEXT.get(record['status'], record['status']),
            '文件名：' + record['filename'],
            '项目：' + project,
            '来源：' + (record['source_path'] or '未记录'),
            '去向：' + (record['target_path'] or '未记录'),
            '判断依据：' + ('旧记录未记录判断依据' if historical else record['basis'] or '未记录'),
            '人工选择：' + manual_text,
            '候选项目：' + candidates,
            'SHA256：' + (record['sha256'] or '未记录'),
            '说明：' + (record['message'] or '无'),
        )))


class DirectorySettingsDialog(QDialog):
    def __init__(self, service, parent=None):
        super().__init__(parent)
        from qfluentwidgets import SettingCard, SettingCardGroup, CardWidget, FluentIcon
        from workbox.desktop.dialog_chrome import add_header, add_actions, InlineError, FilterEdit
        from workbox.desktop.ui_components import set_scalable_fluent_style
        self.service = service
        self.types_changed = False
        self.open_classification = False
        self.setWindowTitle('工作目录与收录规则设置')
        apply_to(self)
        available = self.screen().availableGeometry()
        self.resize(min(760, available.width() - 32), min(660, available.height() - 32))
        settings = service.workspaces.settings()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(20, 18, 20, 16)
        outer.setSpacing(12)
        add_header(outer, '工作设置', '目录与规则需保存；快捷键和类型管理单独应用。',
                   icon=FluentIcon.SETTING, eyebrow='WORKBOX / 设置中心')
        tools = QHBoxLayout()
        self.settings_search = FilterEdit()
        self.settings_search.setPlaceholderText('搜索设置，例如目录、快捷键、交付…')
        self.settings_search.setAccessibleName('搜索工作设置')
        self.settings_search.setClearButtonEnabled(True)
        self.section_filter = QComboBox()
        self.section_filter.setAccessibleName('定位设置分区')
        self.section_filter.addItem('全部设置')
        self.section_filter.setMinimumWidth(135)
        tools.addWidget(self.settings_search, 1)
        tools.addWidget(self.section_filter)
        outer.addLayout(tools)
        self.no_results = label('没有匹配设置。清除搜索或选择“全部设置”。', 'settingsNoResults', True)
        self.no_results.hide()
        outer.addWidget(self.no_results)
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(20)
        scroll = self.settings_scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setWidget(content)
        content.setAutoFillBackground(False)
        scroll.viewport().setAutoFillBackground(False)
        outer.addWidget(scroll, 1)
        self._setting_groups = []
        self._pending_card_layout = False

        def group(title):
            section = SettingCardGroup(title, content)
            section.setMinimumWidth(0)
            layout.addWidget(section)
            self._setting_groups.append((section, []))
            self.section_filter.addItem(title)
            return section

        def add_card(section, card):
            section.addSettingCard(card)
            if isinstance(card, SettingCard):
                set_scalable_fluent_style(card, 'QLabel { font-size: 14px; } QLabel#contentLabel { font-size: 11px; }')
            next(cards for existing, cards in self._setting_groups if existing is section).append(card)
            return card

        def body_card(section):
            card = add_card(section, CardWidget(section))
            body = QVBoxLayout(card)
            body.setContentsMargins(16, 14, 16, 14)
            body.setSpacing(10)
            return body

        def setting_card(section, icon, title, text, control):
            card = add_card(section, SettingCard(icon, title, text, section))
            card.setMinimumHeight(0)
            card.setMaximumHeight(16777215)
            card.hBoxLayout.setContentsMargins(16, 12, 16, 12)
            # SettingCard reserves a trailing stretch for an empty action area.
            # WorkBox supplies the control there and lets the text column fill the rest.
            card.hBoxLayout.takeAt(card.hBoxLayout.count() - 1)
            card.hBoxLayout.setStretch(2, 1)
            card.hBoxLayout.setAlignment(Qt.Alignment())
            card.hBoxLayout.setAlignment(card.iconLabel, Qt.AlignVCenter)
            card.vBoxLayout.setAlignment(Qt.Alignment())
            for text_label in (card.titleLabel, card.contentLabel):
                text_label.setWordWrap(True)
                text_label.setMinimumWidth(0)
                text_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
                card.vBoxLayout.setAlignment(text_label, Qt.Alignment())
            card.hBoxLayout.addWidget(control, 0, Qt.AlignVCenter)
            return card

        directories = group('工作目录')
        self.work_root = QLineEdit(settings['work_root'])
        self.archive_root = QLineEdit(settings['archive_root'])
        for title, edit in (('项目工作根目录', self.work_root), ('ZIP 归档根目录', self.archive_root)):
            body = body_card(directories)
            heading = label(title)
            heading.setBuddy(edit)
            edit.setAccessibleName(title)
            edit.setMinimumWidth(0)
            body.addWidget(heading)
            row = QHBoxLayout()
            row.addWidget(edit, 1)
            browse = button('选择目录')
            browse.clicked.connect(lambda _, target=edit: self.browse(target))
            row.addWidget(browse)
            body.addLayout(row)
        directory_note = body_card(directories)
        directory_note.addWidget(label('新目录用于以后创建和归档，已有文件不搬迁。', 'subtle', True))

        intake = group('收录与交付')
        create_body = body_card(intake)
        self.auto_create_projects = QCheckBox('无法匹配时自动创建项目')
        self.auto_create_projects.setChecked(settings.get('auto_create_projects', True))
        self.auto_create_projects.setToolTip('仅在名称和目录归属明确时自动创建；有歧义时始终需要选择。关闭后仍可粘贴消息创建项目。')
        create_body.addWidget(self.auto_create_projects)
        create_body.addWidget(label(self.auto_create_projects.toolTip(), 'subtle', True))
        delivery_body = body_card(intake)
        self.auto_deliver_zip = QCheckBox('根据 ZIP 文件数自动确认交付')
        self.auto_deliver_zip.setChecked(settings.get('auto_deliver_zip', True))
        delivery_body.addWidget(self.auto_deliver_zip)
        modes = QHBoxLayout()
        self.manual_mode_button = button('使用通用模式')
        self.manual_mode_button.setAccessibleName('使用通用模式')
        self.manual_mode_button.setObjectName('使用通用模式')
        self.automatic_mode_button = button('使用自动交付模式')
        self.automatic_mode_button.setAccessibleName('使用自动交付模式')
        self.automatic_mode_button.setObjectName('使用自动交付模式')
        modes.addWidget(self.manual_mode_button)
        modes.addWidget(self.automatic_mode_button)
        modes.addStretch()
        delivery_body.addLayout(modes)
        self.manual_mode_button.clicked.connect(lambda: self.auto_deliver_zip.setChecked(False))
        self.automatic_mode_button.clicked.connect(lambda: self.auto_deliver_zip.setChecked(True))
        delivery_body.addWidget(label('通用模式仍自动归档 ZIP，由你右键确认交付；普通文件人工确认交付时另存归档。自动交付模式按文件数更新状态，数量不代表质量验收。切换仅改变自动交付选项，保存后生效。', 'subtle', True))
        self.zip_delivery_min_files = QSpinBox()
        self.zip_delivery_min_files.setRange(1, 10000)
        self.zip_delivery_min_files.setSuffix(' 个')
        self.zip_delivery_min_files.setValue(settings.get('zip_delivery_min_files', 4))
        self.zip_delivery_min_files.setAccessibleName('ZIP 自动交付最少文件数')
        self.zip_delivery_min_files.setEnabled(self.auto_deliver_zip.isChecked())
        self.auto_deliver_zip.toggled.connect(self.zip_delivery_min_files.setEnabled)
        setting_card(intake, FluentIcon.DOCUMENT, '每个项目的最少文件数', '包含子目录中的实际文件，不计文件夹本身。', self.zip_delivery_min_files)

        archives = group('归档')
        self.stable_seconds = QSpinBox()
        self.stable_seconds.setRange(5, 300)
        self.stable_seconds.setSuffix(' 秒')
        self.stable_seconds.setValue(settings['stable_seconds'])
        self.stable_seconds.setAccessibleName('文件稳定等待秒数')
        setting_card(archives, FluentIcon.HISTORY, '文件稳定等待', '文件保持稳定后再复制归档；原件保留，退出后暂停监视。', self.stable_seconds)
        archive_note = body_card(archives)
        archive_note.addWidget(label('规则用于新收录、新版本；已有归档保留原判定和历史记录。', 'subtle', True))

        copy_note = body_card(archives)
        self.working_copy_release = QCheckBox('交付后可预览并回收已验证工作副本')
        self._copy_pref_at_open = service.workspaces.copy_preference_snapshot()
        self.working_copy_release.setChecked(self._copy_pref_at_open[0])
        copy_note.addWidget(self.working_copy_release)
        copy_note.addWidget(label('仅限本机 Windows NTFS。保存后仅登记新收录并完成交付的受管副本；'
                                  '不扫描旧项目，也不自动删除。右键已交付项目，按项目预览并确认。'
                                  '外部原件、归档和手工草稿保留。关闭后仍可从原项目恢复。', 'subtle', True))

        types = group('项目类型')
        self.project_types_button = button('管理项目类型…')
        self.project_types_button.setEnabled(hasattr(service, 'list_project_types'))
        self.project_types_button.clicked.connect(self.manage_project_types)
        types_body = body_card(types)
        types_body.addWidget(self.project_types_button, 0, Qt.AlignLeft)
        self.archive_rule_button = button('归档分类规则…')
        self.archive_rule_button.setEnabled(hasattr(service, 'archive_classification'))
        self.archive_rule_button.setToolTip('在主窗口配置归档分类、预览已有类型调整及撤销批次。')
        self.archive_rule_button.clicked.connect(self.request_archive_classification)
        types_body.addWidget(self.archive_rule_button, 0, Qt.AlignLeft)
        types_body.addWidget(label('归档分类独立保存；按最近有效交付的单项目文件数判断，不等于自动交付规则。', 'subtle', True))
        types_body.addWidget(label('项目类型和新项目默认类型单独保存。新增、改名、停用及默认类型选择立即生效，不受本设置窗口的取消影响。默认类型只用于以后创建的项目。', 'subtle', True))
        from workbox.desktop.shortcut_settings import ShortcutSettings
        window_section = group('窗口与快捷键')
        shortcut_body = body_card(window_section)
        self.shortcut_settings = ShortcutSettings(service, getattr(parent, 'window_shortcut', None))
        shortcut_body.addWidget(self.shortcut_settings)
        self.shortcut_settings.layout_changed.connect(self._queue_setting_card_layout)
        from workbox.desktop.logon_startup import LogonStartup
        startup_body = body_card(window_section)
        self.logon_startup_check = QCheckBox('登录 Windows 后启动 WorkBox')
        self.logon_startup_check.setObjectName('workboxLogonStartup')
        startup_body.addWidget(self.logon_startup_check)
        self.logon_startup_note = label('仅当前 Windows 账号；修改立即生效，不弹出主界面。若 Windows 已禁用该启动项，请在系统「启动应用」中核对。', 'subtle', True)
        startup_body.addWidget(self.logon_startup_note)
        try:
            self._logon_startup = LogonStartup.for_installed_app()
            self.logon_startup_check.setEnabled(self._logon_startup is not None)
            if self._logon_startup is None:
                self.logon_startup_note.setText('仅在 Windows 安装版中可设置开机自启。')
            else:
                self.logon_startup_check.setChecked(self._logon_startup.enabled())
                self.logon_startup_check.clicked.connect(self._change_logon_startup)
        except (OSError, ValueError) as exc:
            self.logon_startup_check.setEnabled(False)
            self.logon_startup_note.setText(f'无法读取自启设置：{exc}')
        layout.addStretch()
        self.error = InlineError()
        outer.addWidget(self.error)
        actions = QHBoxLayout()
        self.reset_rules_button = button('恢复默认规则')
        self.reset_rules_button.setToolTip('填回默认规则，点击保存后生效；不改变目录。')
        self.reset_rules_button.clicked.connect(self.reset_rules)
        actions.addWidget(self.reset_rules_button)
        self.pending_label = label('设置已同步', 'pendingSettings')
        self.pending_label.setAccessibleDescription('工作设置保存状态')
        actions.addWidget(self.pending_label)
        actions.addStretch()
        cancel = self.cancel_button = button('取消')
        cancel.clicked.connect(self.reject)
        save = self.save_button = button('保存设置', True)
        save.setDefault(True)
        save.clicked.connect(self.save)
        actions.addWidget(cancel)
        actions.addWidget(save)
        add_actions(outer, actions)
        # 库分组以卡片实际高度布局；正文按当前视口宽度换行，避免默认固定高度截字。
        for section, cards in self._setting_groups:
            for card in cards:
                for text_label in card.findChildren(QLabel):
                    if text_label.wordWrap():
                        text_label.setMinimumWidth(0)
                        text_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        scroll.viewport().installEventFilter(self)
        self._layout_setting_cards()
        # Index explanatory labels, never mutable paths or file contents.
        self._section_text = [
            (' '.join([self.section_filter.itemText(i + 1), *(w.text() for w in section.findChildren(QLabel)),
                       *(w.text() for w in section.findChildren(QCheckBox))])).casefold()
            for i, (section, _) in enumerate(self._setting_groups)]
        self.settings_search.textChanged.connect(self._filter_settings)
        self.section_filter.currentIndexChanged.connect(self._filter_settings)
        self._initial_values = self._form_values()
        for edit in (self.work_root, self.archive_root):
            edit.textChanged.connect(self._update_pending)
        for check in (self.auto_create_projects, self.auto_deliver_zip, self.working_copy_release):
            check.toggled.connect(self._update_pending)
        for spin in (self.stable_seconds, self.zip_delivery_min_files):
            spin.valueChanged.connect(self._update_pending)

    def _change_logon_startup(self, checked: bool) -> None:
        try:
            actual = self._logon_startup.set_enabled(checked)
        except (OSError, ValueError) as exc:
            try:
                actual = self._logon_startup.enabled()
            except (OSError, ValueError):
                actual = not checked
                self.logon_startup_check.setEnabled(False)
            self.logon_startup_note.setText(f'未能更改自启：{exc}')
        else:
            self.logon_startup_note.setText(
                '已设置登录后启动；如系统已禁用，请在 Windows「启动应用」中核对。'
                if actual else '已关闭 WorkBox 开机自启。'
            )
        self.logon_startup_check.setChecked(actual)

    def _form_values(self):
        return (self.work_root.text(), self.archive_root.text(), self.stable_seconds.value(),
                self.auto_create_projects.isChecked(), self.auto_deliver_zip.isChecked(),
                self.zip_delivery_min_files.value(), self.working_copy_release.isChecked())

    def _update_pending(self, *_):
        dirty = self._form_values() != self._initial_values
        self.pending_label.setText('有未保存的修改' if dirty else '设置已同步')
        self.archive_rule_button.setEnabled(not dirty and hasattr(self.service, 'archive_classification'))
        self.archive_rule_button.setToolTip('请先保存或取消当前修改，再打开归档分类。' if dirty else
                                          '在主窗口配置归档分类、预览已有类型调整及撤销批次。')

    def request_archive_classification(self):
        if self._form_values() != self._initial_values:
            return
        self.open_classification = True
        self.reject()

    def _filter_settings(self, *_):
        terms = self.settings_search.text().casefold().split()
        selected = self.section_filter.currentIndex()
        shown = 0
        for i, (section, _) in enumerate(self._setting_groups):
            visible = (selected == 0 or selected == i + 1) and all(term in self._section_text[i] for term in terms)
            section.setVisible(visible)
            shown += visible
        self.no_results.setVisible(shown == 0)
        self.settings_scroll.verticalScrollBar().setValue(0)
        self._layout_setting_cards()

    def eventFilter(self, watched, event):
        from PySide6.QtCore import QEvent
        if watched is self.settings_scroll.viewport() and event.type() == QEvent.Resize:
            self._queue_setting_card_layout()
        return super().eventFilter(watched, event)

    def _queue_setting_card_layout(self):
        from PySide6.QtCore import QTimer
        if not self._pending_card_layout:
            self._pending_card_layout = True
            QTimer.singleShot(0, self, self._layout_setting_cards)

    def _layout_setting_cards(self):
        self._pending_card_layout = False
        width = max(240, self.settings_scroll.viewport().width())
        for section, cards in self._setting_groups:
            for card in cards:
                card.resize(width, card.height())
                body = card.layout()
                height = body.totalHeightForWidth(width) if body.hasHeightForWidth() else body.sizeHint().height()
                card.setFixedHeight(max(58, height))
            section.setFixedHeight(46 + sum(card.height() for card in cards) + max(0, len(cards) - 1) * section.cardLayout.spacing())

    def manage_project_types(self):
        from workbox.desktop.project_types_ui import ProjectTypesDialog
        with transient_dialog(ProjectTypesDialog(self.service, self)) as dialog:
            dialog.types_changed.connect(self.mark_types_changed)
            dialog.exec()

    def mark_types_changed(self):
        self.types_changed = True

    def browse(self, edit):
        path = QFileDialog.getExistingDirectory(self, '选择本地目录', edit.text())
        if path:
            edit.setText(path)

    def reset_rules(self):
        self.auto_create_projects.setChecked(True)
        self.auto_deliver_zip.setChecked(True)
        self.zip_delivery_min_files.setValue(4)
        self.stable_seconds.setValue(10)
        self.working_copy_release.setChecked(False)

    def save(self):
        try:
            requested = self.working_copy_release.isChecked()
            changed = requested != self._copy_pref_at_open[0]
            self.service.workspaces.configure(self.work_root.text(), self.archive_root.text(), self.stable_seconds.value(),
                auto_create_projects=self.auto_create_projects.isChecked(),
                auto_deliver_zip=self.auto_deliver_zip.isChecked(),
                zip_delivery_min_files=self.zip_delivery_min_files.value(),
                working_copy_release_enabled=requested if changed else None,
                expected_copy_preference=self._copy_pref_at_open if changed else None)
        except (OSError, ValueError, RuntimeError, sqlite3.Error) as error:
            self.error.setText('设置未保存，请检查后重试：' + str(error))
            return
        self.accept()


class ProjectDetailsDialog(QDialog):
    def __init__(self, service, project, parent=None):
        super().__init__(parent)
        self.service, self.project = service, project
        self.read_only = bool(project.get('archived_at'))
        self.setWindowTitle('项目备注与截止日期')
        apply_to(self)
        self.resize(560, 420)
        layout = QVBoxLayout(self)
        from workbox.desktop.dialog_chrome import add_header, add_actions, InlineError
        add_header(layout, '备注与截止日期', project['name'], icon=FluentIcon.EDIT)
        if self.read_only:
            layout.addWidget(label('此项目已归档，恢复后可编辑。', 'subtle'))
        notes_label = label('项目备注（最多 10,000 字）')
        self.notes = QPlainTextEdit(project.get('notes', ''))
        self.notes.setAccessibleName('项目备注')
        self.notes.setReadOnly(self.read_only)
        notes_label.setBuddy(self.notes)
        layout.addWidget(notes_label)
        layout.addWidget(self.notes, 1)
        dates = QHBoxLayout()
        self.due_enabled = QCheckBox('设置截止日期')
        from workbox.desktop.date_edit import DateEdit
        self.due_date = DateEdit()
        self.due_date.setAccessibleName('截止日期')
        self.due_date.setLocale(QLocale(QLocale.Chinese, QLocale.China))
        self.due_date.setDisplayFormat('yyyy-MM-dd')
        self.due_date.setCalendarPopup(True)
        self.due_date.setDateRange(QDate(1, 1, 1), QDate(9999, 12, 31))
        self.due_enabled.setChecked(bool(project.get('due_date')))
        self.due_date.setDate(QDate.fromString(project['due_date'], 'yyyy-MM-dd') if project.get('due_date') else QDate.currentDate())
        self.due_date.setEnabled(self.due_enabled.isChecked() and not self.read_only)
        self.due_enabled.setEnabled(not self.read_only)
        self.due_enabled.toggled.connect(self.due_date.setEnabled)
        dates.addWidget(self.due_enabled)
        dates.addWidget(self.due_date)
        dates.addStretch()
        layout.addLayout(dates)
        layout.addWidget(label('取消勾选可清除日期；日期仅用于项目排序和筛选。', 'subtle', True))
        self.error = InlineError()
        layout.addWidget(self.error)
        actions = QHBoxLayout()
        actions.addStretch()
        cancel = button('关闭' if self.read_only else '取消')
        cancel.clicked.connect(self.reject)
        self.save_button = button('保存', True)
        self.save_button.setVisible(not self.read_only)
        self.save_button.clicked.connect(self.save)
        actions.addWidget(cancel)
        actions.addWidget(self.save_button)
        add_actions(layout, actions)
        self.original = self.values()

    def values(self):
        return self.notes.toPlainText(), self.due_date.pending_text() if self.due_enabled.isChecked() else None

    def save(self):
        if self.read_only:
            return
        if self.due_enabled.isChecked() and not self.due_date.commit_date():
            self.error.setText('请输入有效截止日期（YYYY-MM-DD）后再保存。')
            self.due_date.setFocus()
            return
        self.save_button.setEnabled(False)
        try:
            self.service.update_project_details(self.project['id'], *self.values())
        except Exception as error:
            self.error.setText(str(error))
            self.notes.setFocus()
            self.save_button.setEnabled(True)
            return
        self.accept()

    def reject(self):
        if not self.read_only and self.values() != self.original:
            answer = QMessageBox.question(self, '放弃未保存的修改', '备注或日期尚未保存，确定放弃这些修改？', QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if answer != QMessageBox.Yes:
                return
        super().reject()


class ReviewDialog(QDialog):
    def __init__(self, service, receipt, parent=None):
        super().__init__(parent)
        self.setWindowTitle('核对项目消息')
        apply_to(self)
        self.resize(600, 520)
        self.service, self.receipt = service, receipt
        layout = QVBoxLayout(self)
        layout.addWidget(label(receipt['reason'], 'subtle', True))
        self.raw = QPlainTextEdit(receipt['raw_text'])
        self.raw.setReadOnly(True)
        self.raw.setMaximumHeight(120)
        layout.addWidget(self.raw)
        self.table = WorkbenchTableWidget(0, 2)
        self.table.setWrapColumns({0})
        self.table.setHorizontalHeaderLabels(['项目名称（双击修正）', '加急'])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.table.verticalHeader().hide()
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        layout.addWidget(self.table, 1)
        for value in receipt['candidates']:
            self.add_row(value['name'], value['urgent'])
        self._row_layout_timer = QTimer(self)
        self._row_layout_timer.setSingleShot(True)
        self._row_layout_timer.setInterval(80)
        self._row_layout_timer.timeout.connect(self.table.resizeRowsToContents)
        self.table.itemChanged.connect(lambda *_: self._row_layout_timer.start())
        self.table.horizontalHeader().sectionResized.connect(lambda *_: self._row_layout_timer.start())
        self._row_layout_timer.start()
        controls = QHBoxLayout()
        add, remove = button('添加一行'), button('移除选中行')
        add.clicked.connect(lambda: self.add_row('', False))
        remove.clicked.connect(lambda: self.table.removeRow(self.table.currentRow()))
        controls.addWidget(add)
        controls.addWidget(remove)
        controls.addStretch()
        self.save_button = button('确认收录', True)
        self.save_button.clicked.connect(self.save)
        controls.addWidget(self.save_button)
        layout.addLayout(controls)
        self.error = label('', 'subtle', True)
        layout.addWidget(self.error)

    def add_row(self, name, urgent):
        index = self.table.rowCount()
        self.table.insertRow(index)
        self.table.setItem(index, 0, QTableWidgetItem(name))
        check = QTableWidgetItem()
        check.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled | Qt.ItemIsSelectable)
        check.setCheckState(Qt.Checked if urgent else Qt.Unchecked)
        self.table.setItem(index, 1, check)

    def save(self):
        try:
            values = [ParsedProject(self.table.item(i, 0).text(), self.table.item(i, 1).checkState() == Qt.Checked) for i in range(self.table.rowCount())]
            self.service.resolve_text(self.receipt['id'], values)
        except Exception as error:
            self.error.setText(str(error))
            return
        self.accept()
