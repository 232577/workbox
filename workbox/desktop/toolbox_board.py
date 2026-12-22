"""Compact project lanes for the everyday desktop workflow."""

from collections import Counter

from PySide6.QtCore import QEvent, QPoint, QRect, Qt, QTimer, Signal
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import (
    QApplication, QFrame, QHBoxLayout, QLabel, QMenu, QPushButton, QScrollArea,
    QSizePolicy, QVBoxLayout, QWidget,
)

from workbox.desktop.completed_lane_geometry import CompletedLaneGeometry, ReadingAnchor
from workbox.desktop.fluent_views import batch_progress_details, batch_progress_summary
from workbox.desktop.theme import (
    DEFAULT_FONT_SCALE, configure_project_vertical_scroll, current_font_scale, font_scale_signal, scale_font_sizes,
    scaled_font_px, theme_signal, tokens,
)
from workbox.projects.database import (READY_ORDER_LABEL, READY_REVIEW_LABEL, project_display_label,
                                       project_display_status as _board_status)
from workbox.projects.project_urgency import board_urgency


_LANES = (
    ('待开发', ('待开发', '开发中')),
    ('待交付', ('待交付',)),
    ('已完成', ('已交付', '网页已完成')),
)
_SELECTION_MODIFIERS = Qt.ControlModifier | Qt.ShiftModifier
_COMPLETED_WINDOW_THRESHOLD = 250


def _label(text, name):
    label = QLabel(text)
    label.setTextFormat(Qt.PlainText)
    label.setObjectName(name)
    return label


def _board_project_name(project):
    # Pending and developing cards share the verified clipboard alias. The
    # source title and project ID still drive all matching and actions.
    if _board_status(project) in _LANES[0][1]:
        return project.get("copy_name") or project["name"]
    return project["name"]


def _project_batch(project, original_progress, *, batch_key):
    local = project.get('batch_markers') or ()
    selected = next((marker for marker in local if marker['key'] == batch_key), None) if batch_key else None
    original_id = project.get('original_batch_id')
    if selected is None and original_id:
        identity = str(original_id)
        progress = original_progress.get(identity, {})
        name = progress.get('label') or str(project.get('original_batch_name') or '').strip()
        details = batch_progress_details(progress)
        return (('original', identity), name, batch_progress_summary(progress, include_total=False),
                '按本机已同步项目统计。' + details if details else '', progress.get('total_count'))
    # A site task without a verified site batch is not a named site batch.
    marker = selected or (next(iter(local), None) if not project.get('original_task_id') else None)
    if marker:
        return (('local', marker['key']), marker['label'], batch_progress_summary(marker, include_total=False),
                batch_progress_details(marker), marker.get('total_count'))
    return (None, '未分批', '', '', None)


class ProjectTitle(QPushButton):
    drag_requested = Signal(int, object)
    selection_requested = Signal(int, object)
    detail_requested = Signal(int)
    select_all_requested = Signal()
    copy_requested = Signal()
    context_requested = Signal(int, object)

    def __init__(self, project_id, name, urgency, *, progress='', draggable):
        super().__init__()
        self.setObjectName('projectBoardTitle')
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Minimum)
        self.setMinimumHeight(34)
        self.setAccessibleName('，'.join(filter(None, (name, urgency, progress))))
        self.setAccessibleDescription('双击或按 Enter 查看详情，详情打开后单击可切换项目。')
        self.setToolTip(name + '\n双击查看详情，打开后单击切换'
                        + ('\n拖动项目名可取出当前文件' if draggable else ''))
        self._project_id = project_id
        self._drag_enabled = draggable
        self._press = None
        self._modifiers = Qt.NoModifier
        self.clicked.connect(lambda: self.selection_requested.emit(self._project_id, self._modifiers))
        row = QHBoxLayout(self)
        row.setContentsMargins(7, 5, 6, 5)
        row.setSpacing(4)
        title = _label(name, 'projectBoardName')
        title.setWordWrap(True)
        title.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        title.setAttribute(Qt.WA_TransparentForMouseEvents)
        row.addWidget(title, 1)
        if urgency or progress:
            badges = QVBoxLayout()
            badges.setSpacing(2)
            for caption, style in ((urgency, 'projectBoardUrgency'), (progress, 'projectBoardProgress')):
                if caption:
                    badge = _label(caption, style)
                    if style == 'projectBoardUrgency':
                        badge.setProperty('urgencyLevel', {'非常紧急': 'critical', '比较紧急': 'high'}.get(caption, 'local'))
                    badge.setAttribute(Qt.WA_TransparentForMouseEvents)
                    badges.addWidget(badge, 0, Qt.AlignRight)
            row.addLayout(badges)

    def mousePressEvent(self, event):
        if (self._drag_enabled and event.button() == Qt.LeftButton
                and not event.modifiers() & _SELECTION_MODIFIERS):
            self._press = event.position().toPoint()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        self._press = None
        self._modifiers = event.modifiers()
        try:
            super().mouseReleaseEvent(event)
        finally:
            self._modifiers = Qt.NoModifier

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.LeftButton and event.modifiers() == Qt.NoModifier:
            self._press = None
            self.setDown(False)
            self.detail_requested.emit(self._project_id)
            event.accept()
        else:
            super().mouseDoubleClickEvent(event)

    def nextCheckState(self):
        # 选中状态由看板统一更新，避免普通按钮点击先反转勾选状态。
        pass

    def keyPressEvent(self, event):
        modifiers = event.modifiers()
        if event.matches(QKeySequence.Copy):
            self.copy_requested.emit()
        elif event.key() == Qt.Key_A and modifiers == Qt.ControlModifier:
            self.select_all_requested.emit()
        elif event.key() == Qt.Key_Menu or (event.key() == Qt.Key_F10 and modifiers == Qt.ShiftModifier):
            self.context_requested.emit(self._project_id, self.mapToGlobal(self.rect().center()))
        elif event.key() in (Qt.Key_Return, Qt.Key_Enter) and modifiers in (Qt.NoModifier, Qt.KeypadModifier):
            if not event.isAutoRepeat():
                self.detail_requested.emit(self._project_id)
        else:
            super().keyPressEvent(event)
            return
        event.accept()

    def keyReleaseEvent(self, event):
        self._modifiers = event.modifiers()
        try:
            super().keyReleaseEvent(event)
        finally:
            self._modifiers = Qt.NoModifier

    def contextMenuEvent(self, event):
        self.context_requested.emit(self._project_id, event.globalPos())
        event.accept()

    def mouseMoveEvent(self, event):
        if (self._press is not None and event.buttons() & Qt.LeftButton
                and (event.position().toPoint() - self._press).manhattanLength() >= QApplication.startDragDistance()):
            self._press = None
            self.setDown(False)
            self.drag_requested.emit(self._project_id, self)
            return
        super().mouseMoveEvent(event)


class ProjectBatchLayout(QVBoxLayout):
    """Pack batch cards by their own wrapped heights, without sharing spare pixels."""

    def _measure(self, width):
        left, top, right, bottom = self.getContentsMargins()
        width = max(0, width - left - right)
        items = []
        for index in range(self.count()):
            item = self.itemAt(index)
            if item is None or item.isEmpty():
                continue
            height = item.heightForWidth(width) if item.hasHeightForWidth() else -1
            if height < 0:
                height = item.sizeHint().height()
            items.append((item, max(item.minimumSize().height(), height)))
        return left, top, bottom, width, items

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        _, top, bottom, _, items = self._measure(width)
        return top + bottom + sum(height for _, height in items) + self.spacing() * max(0, len(items) - 1)

    def minimumHeightForWidth(self, width):
        return self.heightForWidth(width)

    def setGeometry(self, rect):
        super().setGeometry(rect)
        left, top, _, width, items = self._measure(rect.width())
        y = rect.y() + top
        for item, height in items:
            item.widget().setGeometry(QRect(rect.x() + left, y, width, height))
            y += height + self.spacing()


class ProjectLane(QFrame):
    def __init__(self, title):
        super().__init__()
        self.setObjectName('projectBoardLane')
        self.setAccessibleName(title)
        self.setMinimumWidth(185)
        self.rows = {}
        self.actions = {}
        self._group_frames = {}
        self._group_rows = {}
        self._signature = None
        self._reading_anchor = None
        self._resize_anchor = None
        self._scroll_input_epoch = 0
        self._can_window = title == '已完成'
        self._window_geometry = None
        self._window_entries = {}
        self._window_board = None
        self._window_reflow = QTimer(self)
        self._window_reflow.setSingleShot(True)
        self._window_reflow.timeout.connect(self._reflow_completed)
        if self._can_window:
            font_scale_signal().connect(self._schedule_completed_reflow)
        section = QVBoxLayout(self)
        section.setContentsMargins(6, 5, 6, 5)
        section.setSpacing(5)
        heading = QHBoxLayout()
        heading.setContentsMargins(3, 0, 3, 1)
        heading.setSpacing(7)
        heading.addWidget(_label(title, 'projectBoardHeading'))
        self.count = _label('0', 'projectBoardCount')
        heading.addWidget(self.count)
        heading.addStretch()
        section.addLayout(heading)
        self.scroll = QScrollArea()
        self.scroll.setObjectName('projectBoardScroll')
        self.scroll.setAccessibleName(title + '项目')
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        configure_project_vertical_scroll(self.scroll)
        self.scroll.verticalScrollBar().valueChanged.connect(self._remember_scroll_anchor)
        if self._can_window:
            self.scroll.verticalScrollBar().valueChanged.connect(self._paint_completed_window)
        self.scroll.verticalScrollBar().actionTriggered.connect(self._scroll_action)
        section.addWidget(self.scroll, 1)

    def project_ids(self):
        return self._window_geometry.ids if self._window_geometry is not None else self.rows

    def _schedule_completed_reflow(self, *_):
        if self._window_geometry is not None:
            self._window_reflow.start(0)

    def _open_completed_window(self, entries, board):
        bar = self.scroll.verticalScrollBar()
        fallback = bar.value()
        previous = self._window_geometry
        anchor = previous.anchor(fallback) if previous else None
        if previous is None:
            old_anchor = self._scroll_anchor()
            if old_anchor is not None:
                anchor = ReadingAnchor(old_anchor[0], -old_anchor[1])
            content = QWidget()
            content.setObjectName('projectBoardContent')
            self.rows = {}
            self.scroll.setWidget(content)
        self._window_board = board
        before = self._window_entries
        self._window_entries = {entry[0]: entry for entry in entries}
        for pid in tuple(self.rows):
            if self._window_entries.get(pid) != before.get(pid):
                self._remove_window_row(pid)
        self.count.setText(str(len(entries)))
        self.setAccessibleDescription(f'{len(entries)} 个项目')
        self._reflow_completed(anchor=anchor, previous=previous, fallback=fallback)

    def _reflow_completed(self, *, anchor=None, previous=None, fallback=None):
        if not self._window_entries or self._window_board is None:
            return
        bar = self.scroll.verticalScrollBar()
        if fallback is None:
            fallback = bar.value()
        if previous is None:
            previous = self._window_geometry
        if anchor is None and previous is not None:
            anchor = previous.anchor(fallback)
        viewport = self.scroll.viewport()
        self._window_geometry = self._measure_completed(max(viewport.width(), 48))
        self.scroll.widget().setFixedHeight(self._window_geometry.height)
        if not bar.isSliderDown():
            bar.setValue(self._window_geometry.scroll_to_anchor(anchor, viewport.height(),
                                                               previous=previous, fallback=fallback))
        self._paint_completed_window()

    def _measure_completed(self, width):
        # Reuse the actual Qt card layout for each badge style. Font-metric
        # estimates wrap Chinese and mixed-language titles differently.
        holder = QWidget(self.scroll.widget())
        holder.hide()
        prototypes = {}
        view = []
        try:
            for pid, entry in self._window_entries.items():
                name, urgency = entry[1:3]
                if urgency not in prototypes:
                    probe = ProjectTitle(0, '', urgency, draggable=False)
                    probe.setParent(holder)
                    probe.show()
                    label = probe.findChild(QLabel, 'projectBoardName')
                    probe.ensurePolished()
                    label.ensurePolished()
                    prototypes[urgency] = (probe, label)
                probe, label = prototypes[urgency]
                label.setText(name)
                layout = probe.layout()
                layout.invalidate()
                height = layout.totalHeightForWidth(max(10, width - 1))
                view.append((pid, max(probe.minimumHeight(), height)))
        finally:
            holder.deleteLater()
        return CompletedLaneGeometry(view, spacing=5, padding=1)

    def _remove_window_row(self, pid):
        title = self.rows.pop(pid)
        title.hide()
        title.deleteLater()

    def _paint_completed_window(self, *_):
        geom = self._window_geometry
        if geom is None:
            return
        viewport = self.scroll.viewport()
        bar = self.scroll.verticalScrollBar()
        current = geom.visible_rows(bar.value(), viewport.height())
        visible = {pid for pid, _, _ in current}
        focus = QApplication.focusWidget()
        if focus in self.rows.values():
            # Keep the focused widget alive while navigating with the keyboard.
            visible.update(pid for pid, title in self.rows.items() if title is focus)
        for pid in tuple(self.rows):
            if pid not in visible or pid not in self._window_entries:
                self._remove_window_row(pid)
        content = self.scroll.widget()
        selected = set(self._window_board.selected_ids)
        for pid, top, height in current:
            title = self.rows.get(pid)
            if title is None:
                title = self._project_title(self._window_entries[pid], self._window_board, selected)
                title.setParent(content)
                title.installEventFilter(self)
                self.rows[pid] = title
            title.setGeometry(0, top, max(10, viewport.width()-1), height)
            title.show()

    def eventFilter(self, watched, event):
        geom = self._window_geometry
        if (geom is not None and event.type() == QEvent.KeyPress
                and event.key() in (Qt.Key_Tab, Qt.Key_Backtab)
                and not event.modifiers() & (Qt.ControlModifier | Qt.AltModifier | Qt.MetaModifier)):
            current = next((pid for pid, row in self.rows.items() if row is watched), None)
            if current in geom.by_id:
                reverse = event.key() == Qt.Key_Backtab or bool(event.modifiers() & Qt.ShiftModifier)
                target = geom.by_id[current] + (-1 if reverse else 1)
                if 0 <= target < len(geom.ids):
                    title = self.ensure_project_materialized(geom.ids[target])
                    if title is not None:
                        title.setFocus(Qt.BacktabFocusReason if reverse else Qt.TabFocusReason)
                        self._paint_completed_window()
                        return True
        return super().eventFilter(watched, event)

    def ensure_project_materialized(self, project_id):
        geom = self._window_geometry
        if geom is not None and project_id in geom.by_id:
            bar = self.scroll.verticalScrollBar()
            bounds = geom.by_id[project_id]
            if (geom.tops[bounds] < bar.value() or
                    geom.bottoms[bounds] > bar.value() + self.scroll.viewport().height()):
                bar.setValue(geom.scroll_to_anchor(ReadingAnchor(project_id, 0),
                                                  self.scroll.viewport().height()))
            self._paint_completed_window()
        return self.rows.get(project_id)

    def _scroll_action(self, *_):
        self._scroll_input_epoch += 1

    def _scroll_anchor(self):
        content = self.scroll.widget()
        position = self.scroll.verticalScrollBar().value()
        first = next(iter(self.rows.values()), None)
        if not position or content is None or first is None or not content.isAncestorOf(first):
            return None
        for pid, row in self.rows.items():
            top = row.mapTo(content, QPoint()).y() - position
            if top + row.height() > 0:
                return pid, top
        return None

    def _remember_scroll_anchor(self, *_):
        self._reading_anchor = self._scroll_anchor()

    def _restore_scroll(self, anchor, fallback):
        if anchor is not None and (row := self.rows.get(anchor[0])) is not None:
            top = max(anchor[1], 1 - row.height())
            fallback = row.mapTo(self.scroll.widget(), QPoint()).y() - top
        self.scroll.verticalScrollBar().setValue(fallback)
        self._remember_scroll_anchor()

    def resizeEvent(self, event):
        if self._window_geometry is not None:
            super().resizeEvent(event)
            self._schedule_completed_reflow()
            return
        if self._resize_anchor is None and event.size().width() != event.oldSize().width():
            # Qt reflows the scroll area's rows before delivering the frame's resize event.
            self._resize_anchor = self._reading_anchor
            if self._resize_anchor is not None:
                anchor = self._resize_anchor
                QTimer.singleShot(0, self, lambda: self._restore_resized_scroll(anchor))
        super().resizeEvent(event)

    def _restore_resized_scroll(self, anchor):
        if self._resize_anchor is not anchor:
            return
        self._resize_anchor = None
        self._restore_scroll(anchor, self.scroll.verticalScrollBar().value())

    def cancel_resize_anchor(self):
        self._resize_anchor = None

    @staticmethod
    def _project_title(entry, board, selected_ids):
        pid, name, urgency, status, archived, _ = entry
        review = status in (READY_ORDER_LABEL, READY_REVIEW_LABEL)
        progress = status if review or status in ('开发中', '网页已完成', '无文件确认') else ''
        title = ProjectTitle(pid, name, urgency, progress=progress,
                             draggable=not review and status not in ('待开发', '网页已完成') and not archived)
        title.setChecked(pid in selected_ids)
        title.selection_requested.connect(board.select_title)
        title.detail_requested.connect(board.open_project)
        title.select_all_requested.connect(board.select_all)
        title.copy_requested.connect(board.copy_requested)
        title.context_requested.connect(board.open_context)
        title.drag_requested.connect(board.file_drag_requested)
        return title

    def _patch_plain_rows(self, entries, board):
        previous = self._signature
        content = self.scroll.widget()
        if not previous or not entries or self.actions or content is None:
            return False
        if any(row[-1] is not None for row in previous):
            return False
        before = {entry[0]: entry for entry in previous}
        after = {entry[0]: entry for entry in entries}
        retained = {pid for pid, entry in after.items() if before.get(pid) == entry}
        if not retained or tuple(pid for pid in before if pid in retained) != tuple(
                pid for pid in after if pid in retained):
            return False
        fallback = self.scroll.verticalScrollBar().value()
        anchor = self._scroll_anchor()
        layout = content.layout()
        focus = QApplication.focusWidget()
        focused_id = None
        for pid, title in self.rows.items():
            if pid in retained:
                continue
            if focus is title:
                focused_id = pid
            layout.removeWidget(title)
            title.hide()
            title.deleteLater()
        selected = set(board.selected_ids)
        rows = {}
        for index, entry in enumerate(entries):
            pid = entry[0]
            if pid in retained:
                rows[pid] = self.rows[pid]
            else:
                rows[pid] = self._project_title(entry, board, selected)
                layout.insertWidget(index, rows[pid])
                rows[pid].show()
        self.rows = rows
        self.count.setText(str(len(entries)))
        self.setAccessibleDescription(f'{len(entries)} 个项目')
        if focused_id in rows:
            rows[focused_id].setFocus(Qt.OtherFocusReason)
        layout.activate()
        self._restore_scroll(anchor, fallback)
        if anchor is not None:
            bar = self.scroll.verticalScrollBar()
            initial = bar.value()

            def settle_anchor():
                # QScrollArea can reflow once more when the added/removed child is laid out.
                # Never restore an old request over a later change or an active scroll.
                if (self._signature is entries and bar.value() == initial
                        and not bar.isSliderDown()):
                    self._restore_scroll(anchor, fallback)

            QTimer.singleShot(0, self, settle_anchor)
        return True

    def update_projects(self, projects, duplicates, board, *, batch_info=None):
        entries = []
        for project in projects:
            archived = bool(project.get('archived_at') or project.get('deleted_at'))
            pid = project['id']
            name = _board_project_name(project)
            if duplicates[name] > 1:
                label = f"原站 #{project['original_task_id']}" if project.get('original_task_id') else f'工作箱 #{pid}'
                name = f'{name} · {label}'
            if project.get('local_rework_round'):
                name += f' · 本机第{project["local_rework_round"]}轮（#{pid}）'
            if project.get('reworked_as_id'):
                name += f' · 历史交付（#{pid}）'
            entries.append((pid, name, board_urgency(project), project_display_label(project), archived,
                            batch_info[pid] if batch_info is not None else None))
        signature = tuple(entries)
        if signature == self._signature:
            return
        # Keep the windowed layout when filtering a large lane to a smaller nonempty list.
        # Rebuilding hundreds of widgets at the threshold would bring the pause back.
        if (self._can_window and batch_info is None and signature
                and (len(signature) >= _COMPLETED_WINDOW_THRESHOLD or self._window_geometry is not None)):
            self._signature = signature
            self._open_completed_window(signature, board)
            return
        if self._window_geometry is not None:
            self._window_reflow.stop()
            self._window_geometry = None
            self._window_entries.clear()
            self._window_board = None
            self._signature = None
        if batch_info is None and self._patch_plain_rows(signature, board):
            self._signature = signature
            return
        if batch_info is not None and self._patch_group_removals(signature):
            self._signature = signature
            return
        self._signature = signature
        bar = self.scroll.verticalScrollBar()
        selected_ids = set(board.selected_ids)
        scroll_position = bar.value()
        anchor = self._scroll_anchor()
        focus = QApplication.focusWidget()
        focused_row = next((pid for pid, row in self.rows.items() if row is focus), None)
        focused_action = next((pid for pid, action in self.actions.items() if action is focus), None)
        content = QWidget()
        content.setObjectName('projectBoardContent')
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 1, 1)
        layout.setSpacing(5)
        self.rows.clear()
        self.actions.clear()
        self._group_frames.clear()
        self._group_rows.clear()
        self.count.setText(str(len(projects)))
        self.setAccessibleDescription(f'{len(projects)} 个项目')
        groups, batch_headers = self._partition(entries)
        for batch_id, group in groups.items():
            target = layout
            if batch_info is not None:
                batch_frame = QFrame()
                batch_frame.setObjectName('projectBoardBatch')
                batch_frame.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
                target = ProjectBatchLayout(batch_frame)
                target.setContentsMargins(5, 4, 5, 5)
                target.setSpacing(4)
                group_title = _label('', 'projectBoardBatchTitle')
                self._set_group_heading(batch_id, batch_frame, group_title, batch_headers[batch_id])
                group_title.setWordWrap(True)
                group_title.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
                target.addWidget(group_title)
                layout.addWidget(batch_frame)
                self._group_frames[batch_id] = batch_frame, group_title
            for entry in group:
                pid, name, _, status, archived, _ = entry
                title = self._project_title(entry, board, selected_ids)
                self.rows[pid] = title
                if status == '待交付' and not archived:
                    row_widget = QWidget()
                    row_widget.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
                    row = QHBoxLayout(row_widget)
                    row.setContentsMargins(0, 0, 0, 0)
                    row.setSpacing(4)
                    action = QPushButton('交付')
                    action.setObjectName('projectBoardDeliver')
                    action.setAccessibleName('交付 ' + name)
                    action.setCursor(Qt.PointingHandCursor)
                    action.setFocusPolicy(Qt.TabFocus)
                    board.update_delivery_button(pid, action)
                    action.clicked.connect(lambda _checked=False, value=pid: board.delivery_requested.emit(value))
                    row.addWidget(title, 1)
                    row.addWidget(action, 0, Qt.AlignVCenter)
                    target.addWidget(row_widget)
                    self.actions[pid] = action
                else:
                    target.addWidget(title)
                    row_widget = title
                if batch_info is not None:
                    self._group_rows[pid] = row_widget
        if not entries:
            empty = _label('没有项目', 'projectBoardCount')
            empty.setContentsMargins(4, 4, 0, 0)
            layout.addWidget(empty)
        layout.addStretch()
        self.scroll.setWidget(content)
        focused = self.rows.get(focused_row) or self.actions.get(focused_action)
        if focused is not None:
            focused.setFocus(Qt.OtherFocusReason)
        layout.activate()
        self._restore_scroll(anchor, scroll_position)

    @staticmethod
    def _partition(entries):
        groups, headers = {}, {}
        for entry in entries:
            info = entry[-1]
            batch_id = info[0] if info is not None else None
            if info is not None and (batch_id not in headers or not headers[batch_id][1]):
                headers[batch_id] = info
            groups.setdefault(batch_id, []).append(entry)
        return groups, headers

    @staticmethod
    def _set_group_heading(batch_id, frame, label, info):
        _, batch_name, progress, details, total = info
        batch_name = batch_name or (f'原站批次 {batch_id[1]}' if batch_id else '未分批')
        frame.setAccessibleName(batch_name)
        title = f'{batch_name}  共{total} 项' if type(total) is int and total >= 0 else batch_name
        label.setText(f'{title} · {progress}' if progress else title)
        label.setToolTip(details)
        label.setAccessibleDescription(details)

    def _patch_group_removals(self, entries):
        previous = self._signature
        content = self.scroll.widget()
        if not previous or not entries or not self._group_frames or content is None:
            return False
        # Compare card data and batch identity, not changing batch totals/progress.
        anchor_keys = lambda entry: (*entry[:-1], entry[-1][0])
        keep = {entry[0] for entry in entries}
        if any(entry[-1] is None for entry in previous) or tuple(map(anchor_keys, entries)) != tuple(
                anchor_keys(entry) for entry in previous if entry[0] in keep):
            return False
        fallback = self.scroll.verticalScrollBar().value()
        anchor = self._scroll_anchor()
        layout = content.layout()
        groups, headers = self._partition(entries)
        if anchor and self._reading_anchor and anchor[0] == self._reading_anchor[0]:
            # Queue feedback can reflow the viewport without moving the scrollbar.
            # Keep the chosen card's last reading offset instead of that temporary geometry.
            anchor = self._reading_anchor
        if anchor is not None and anchor[0] not in keep:
            old_batch = next(entry[-1][0] for entry in previous if entry[0] == anchor[0])
            ordered = iter(self.rows)
            for pid in ordered:
                if pid == anchor[0]:
                    break
            same_group = {entry[0] for entry in groups.get(old_batch, ())}
            successor = next((pid for pid in ordered if pid in same_group), None)
            anchor = (successor, anchor[1]) if successor is not None else None
        for batch_id, (frame, label) in tuple(self._group_frames.items()):
            if batch_id not in groups:
                self._group_frames.pop(batch_id)
                layout.removeWidget(frame)
                frame.hide()
                frame.deleteLater()
            else:
                self._set_group_heading(batch_id, frame, label, headers[batch_id])
        for pid in tuple(self.rows):
            if pid not in keep:
                widget = self._group_rows.pop(pid)
                self.rows.pop(pid)
                self.actions.pop(pid, None)
                frame = widget.parentWidget()
                group_layout = frame.layout()
                group_layout.removeWidget(widget)
                widget.hide()
                widget.deleteLater()
                # The scroll gutter no longer changes width to trigger a resize.
                # Refresh the group's size hint before laying out the next batch.
                group_layout.invalidate()
                frame.updateGeometry()
        self.count.setText(str(len(entries)))
        self.setAccessibleDescription(f'{len(entries)} 个项目')
        layout.invalidate()
        layout.activate()
        self._restore_scroll(anchor, fallback)
        if anchor is not None:
            bar = self.scroll.verticalScrollBar()
            epoch = self._scroll_input_epoch

            def settle_anchor():
                if (self._signature is entries and self._scroll_input_epoch == epoch
                        and not bar.isSliderDown()):
                    self._restore_scroll(anchor, fallback)

            QTimer.singleShot(0, self, settle_anchor)
        return True


class ProjectBoard(QWidget):
    project_requested = Signal(int)
    project_title_clicked = Signal(int)
    delivery_requested = Signal(int)
    file_drag_requested = Signal(int, object)
    selection_changed = Signal()
    copy_requested = Signal()
    context_requested = Signal(int, object)
    rework_requested = Signal(int)

    def __init__(self):
        super().__init__()
        self.setAccessibleName('项目看板')
        self.selected_ids = ()
        self._selection_anchor = None
        self._single_selection = False
        self._detail_widget = None
        self._detail_lane = None
        self.busy = False
        self._pending_deliveries = frozenset()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(3)
        self.rework_notice = QPushButton()
        self.rework_notice.setObjectName('projectBoardReworkNotice')
        self.rework_notice.setAccessibleName('可重做项目')
        self.rework_notice.setToolTip('历史项目仍在已完成。确认另建后才会进入普通待开发。')
        self.rework_menu = QMenu(self.rework_notice)
        self.rework_notice.setMenu(self.rework_menu)
        self.rework_notice.hide()
        self._rework_entries = ()
        outer.addWidget(self.rework_notice)
        self.columns = QHBoxLayout()
        self.columns.setSpacing(8)
        outer.addLayout(self.columns, 1)
        self.lanes = {name: ProjectLane(name) for name, _ in _LANES}
        for lane in self.lanes.values():
            self.columns.addWidget(lane, 1)
        self._apply_theme()
        theme_signal().connect(self._apply_theme)
        font_scale_signal().connect(self._apply_theme)

    def _apply_theme(self, *_):
        style = scale_font_sizes('''
            QFrame#projectBoardLane {
                background: %(subtle_surface)s; border: 1px solid %(border)s; border-radius: 6px;
            }
            QFrame#projectBoardBatch {
                background: %(raised)s; border: 1px solid %(border)s; border-radius: 4px;
            }
            QScrollArea#projectBoardScroll, QWidget#projectBoardContent {
                background: %(subtle_surface)s; border: none;
            }
            QLabel#projectBoardHeading { font-size: 14px; font-weight: 600; }
            QLabel#projectBoardCount { font-size: 12px; color: %(muted)s; }
            QLabel#projectBoardBatchTitle { font-size: 12px; font-weight: 600; color: %(muted)s; }
            QLabel#projectBoardName { font-size: 13px; }
            QLabel#projectBoardUrgency {
                background: %(info_bg)s; color: %(state_working)s; font-size: 11px;
                border-radius: 3px; padding: 1px 3px;
            }
            QLabel#projectBoardUrgency[urgencyLevel="high"] {
                background: %(warning_bg)s; color: %(state_pending)s;
            }
            QLabel#projectBoardUrgency[urgencyLevel="critical"] {
                background: %(error_bg)s; color: %(error)s;
            }
            QLabel#projectBoardProgress {
                background: %(notice_bg)s; color: %(ink)s; font-size: 11px;
                border-radius: 3px; padding: 1px 3px;
            }
            QPushButton#projectBoardTitle {
                background: %(surface)s; border: 1px solid %(border)s; border-radius: 4px; padding: 0;
            }
            QPushButton#projectBoardTitle:hover { background: %(hover)s; }
            QPushButton#projectBoardTitle:checked { background: %(row_selected)s; border-color: %(accent)s; }
            QPushButton#projectBoardTitle:focus, QPushButton#projectBoardDeliver:focus {
                border-color: %(accent)s;
            }
            QPushButton#projectBoardDeliver {
                color: %(accent)s; background: %(surface)s; border: 1px solid %(button_border)s;
                border-radius: 4px; padding: 1px 5px; min-width: 25px; min-height: 24px; font-size: 12px;
            }
            QPushButton#projectBoardDeliver:hover { background: %(notice_bg)s; }
            QPushButton#projectBoardDeliver:disabled { color: %(disabled)s; background: %(disabled_bg)s; }
        ''' % tokens())
        delivery_width = scaled_font_px(38)
        style += f'''
            QPushButton#projectBoardDeliver {{ min-width: {delivery_width}px; max-width: {delivery_width}px; }}
        '''
        if current_font_scale() != DEFAULT_FONT_SCALE:
            # CSS owns the children's rendered heights; preserve the default rule verbatim.
            style += f'''
                QPushButton#projectBoardTitle {{ min-height: {scaled_font_px(26)}px; }}
                QPushButton#projectBoardDeliver {{ min-height: {scaled_font_px(24)}px; }}
            '''
        self.setStyleSheet(style)

    def update_projects(self, projects, *, single_selection=False, original_batch_progress=None, batch_key=None):
        self._single_selection = single_selection
        entries = tuple((p['id'], p['name'], p.get('original_task_id', '')) for p in projects
                        if p.get('website_ready_review') == 1 and not p.get('archived_at')
                        and not p.get('deleted_at') and not p.get('block_reason'))
        if entries != self._rework_entries:
            self._rework_entries = entries
            self.rework_menu.clear()
            for pid, title, task in entries:
                self.rework_menu.addAction(
                    f'{title} · 原站 #{task} · 旧项目 #{pid}',
                    lambda checked=False, selected=pid: self.rework_requested.emit(selected))
        self.rework_notice.setText(f'可重做 {len(entries)} 项（确认后另建）')
        self.rework_notice.setVisible(bool(entries))
        duplicates = Counter(_board_project_name(project) for project in projects)
        original_progress = original_batch_progress or {}
        for name, states in _LANES:
            rows = [project for project in projects if _board_status(project) in states]
            batch_info = None if name == '已完成' else {
                row['id']: _project_batch(row, original_progress, batch_key=batch_key)
                for row in rows
            }
            self.lanes[name].update_projects(rows, duplicates, self, batch_info=batch_info)
        visible_ids = tuple(pid for lane in self.lanes.values() for pid in lane.project_ids())
        previous_selection = set(self.selected_ids)
        selected_ids = tuple(pid for pid in visible_ids if pid in previous_selection)
        self._set_selection(selected_ids[:1] if single_selection else selected_ids)
        if self._selection_anchor not in visible_ids:
            self._selection_anchor = next(iter(self.selected_ids), None)

    def attach_detail(self, widget):
        self._detail_widget = widget
        self.columns.addWidget(widget, 2)
        widget.hide()

    def set_detail_project(self, project_id):
        lane = next((lane for lane in self.lanes.values() if project_id in lane.project_ids()), None)
        if lane is self._detail_lane:
            return False
        self._detail_lane = lane
        if lane is not None:
            # 已完成列保持在右侧，其余选中列放在详情左侧。
            self.columns.removeWidget(self._detail_widget)
            position = 0 if lane is self.lanes['已完成'] else self.columns.count()
            self.columns.insertWidget(position, self._detail_widget, 2)
        for column in self.lanes.values():
            column.setVisible(lane is None or column is lane)
        self._detail_widget.setVisible(lane is not None)
        self.columns.activate()
        if lane is not None:
            self._set_selection(tuple(pid for pid in self.selected_ids if pid in lane.project_ids()))
        return True

    def _displayed_lanes(self):
        return (self._detail_lane,) if self._detail_lane is not None else self.lanes.values()

    def _visible_ids(self):
        return tuple(pid for lane in self._displayed_lanes() for pid in lane.project_ids())

    @property
    def visible_project_count(self):
        return sum(len(lane.project_ids()) for lane in self._displayed_lanes())

    def project_has_focus(self, project_id):
        focus = self.window().focusWidget()
        return focus is not None and any(
            focus in (lane.rows.get(project_id), lane.actions.get(project_id))
            for lane in self._displayed_lanes()
        )

    def _set_selection(self, project_ids):
        if self.selected_ids == project_ids:
            return
        self.selected_ids = project_ids
        selected = set(project_ids)
        for lane in self.lanes.values():
            for row_id, title in lane.rows.items():
                title.setChecked(row_id in selected)
        self.selection_changed.emit()

    def select(self, project_id, modifiers=Qt.NoModifier):
        visible_ids = self._visible_ids()
        if project_id not in visible_ids:
            return False
        if self._single_selection or not modifiers & _SELECTION_MODIFIERS:
            self._selection_anchor = project_id
            self._set_selection((project_id,))
        elif modifiers & Qt.ShiftModifier:
            anchor = self._selection_anchor if self._selection_anchor in visible_ids else project_id
            start, end = sorted((visible_ids.index(anchor), visible_ids.index(project_id)))
            selected = set(visible_ids[start:end + 1])
            if modifiers & Qt.ControlModifier:
                selected.update(self.selected_ids)
            self._set_selection(tuple(pid for pid in visible_ids if pid in selected))
        else:
            self._selection_anchor = project_id
            selected = set(self.selected_ids) ^ {project_id}
            self._set_selection(tuple(pid for pid in visible_ids if pid in selected))
        return True

    def select_title(self, project_id, modifiers):
        if self.select(project_id, modifiers) and modifiers == Qt.NoModifier:
            self.project_title_clicked.emit(project_id)

    def open_project(self, project_id):
        if self.select(project_id):
            self.project_requested.emit(project_id)

    def select_all(self):
        if not self._single_selection:
            self._set_selection(self._visible_ids())

    def clear_selection(self):
        self._selection_anchor = None
        self._set_selection(())

    def keep_detail_dismiss_scroll(self):
        # Closing details expands each lane; keep its actual scrollbar position
        # rather than applying a stale card offset on the next event-loop turn.
        for lane in self.lanes.values():
            lane.cancel_resize_anchor()

    def focus_project(self, project_id, *, select=True):
        for lane in self._displayed_lanes():
            title = lane.ensure_project_materialized(project_id)
            if title is not None:
                if select and project_id not in self.selected_ids:
                    self._selection_anchor = project_id
                    self._set_selection((project_id,))
                viewport = lane.scroll.viewport()
                bounds = QRect(title.mapTo(viewport, QPoint()), title.size())
                if not viewport.rect().intersects(bounds):
                    lane._scroll_action()
                    lane.scroll.ensureWidgetVisible(title, 0, 0)
                title.setFocus(Qt.OtherFocusReason)
                return True
        return False

    def open_context(self, project_id, position):
        if self.focus_project(project_id):
            self.context_requested.emit(project_id, position)

    def update_delivery_button(self, project_id, action):
        pending = project_id in self._pending_deliveries
        action.setEnabled(not self.busy and not pending)
        action.setText('排队中' if pending else '交付')
        action.setToolTip('交付已在后台处理或排队' if pending else '')

    def set_busy(self, busy, pending_deliveries=frozenset()):
        self.busy = busy
        self._pending_deliveries = pending_deliveries
        for pid, action in self.lanes['待交付'].actions.items():
            self.update_delivery_button(pid, action)
