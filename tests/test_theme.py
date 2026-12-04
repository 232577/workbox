"""主题切换只改变显示，不重建列表或改写业务设置。"""
import importlib
import importlib.util

import pytest
import shiboken6
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication, QDialog, QListWidget, QMenu, QScrollBar


def theme_module():
    assert importlib.util.find_spec('workbox.desktop.theme') is not None, '缺少统一主题模块'
    return importlib.import_module('workbox.desktop.theme')


def test_unified_theme_module_is_available():
    theme_module()


@pytest.fixture(scope='module')
def qapp():
    app = QApplication.instance() or QApplication([])
    app.setQuitOnLastWindowClosed(False)
    return app


@pytest.fixture
def theme(qapp):
    module = theme_module()
    module.install_theme()
    yield module
    module.install_theme()


class Settings:
    def __init__(self, mode='light'):
        self.values = {'appearance_theme': mode, 'automatic_zip_delivery': False,
                       'stable_wait_seconds': 17, 'orb_position': [20, 40]}
        self.writes = []
        self.fail = False

    def get_setting(self, key, default=None):
        return self.values.get(key, default)

    def set_setting(self, key, value):
        if self.fail:
            raise OSError('隔离设置保存失败')
        self.writes.append((key, value))
        self.values[key] = value


def contrast(first, second):
    def luminance(value):
        color = QColor(value)
        channels = [color.redF(), color.greenF(), color.blueF()]
        channels = [c / 12.92 if c <= .04045 else ((c + .055) / 1.055) ** 2.4 for c in channels]
        return sum(c * w for c, w in zip(channels, [.2126, .7152, .0722]))
    low, high = sorted([luminance(first), luminance(second)])
    return (high + .05) / (low + .05)


@pytest.mark.parametrize('mode', ['light', 'dark'])
def test_text_and_semantic_colors_have_readable_contrast(theme, mode):
    colors = theme.tokens(mode)
    for foreground, background in [('ink', 'bg'), ('ink', 'surface'), ('muted', 'surface'),
                                   ('accent_text', 'accent'), ('selection_text', 'selection'),
                                   ('nav_ink', 'nav_bg'), ('nav_muted', 'nav_bg'),
                                   ('nav_accent', 'nav_selected')]:
        assert contrast(colors[foreground], colors[background]) >= 4.5, (mode, foreground)
    for state in ['state_new', 'state_pending', 'state_working', 'state_delivered']:
        assert contrast(colors[state], colors['surface']) >= 4.5, (mode, state)
    assert colors['surface'] in theme.stylesheet(mode)


@pytest.mark.parametrize('mode', ['light', 'dark'])
def test_secondary_text_and_input_boundaries_preserve_strong_contrast(theme, mode):
    colors = theme.tokens(mode)
    assert contrast(colors['muted'], colors['surface']) >= 7
    assert contrast(colors['muted'], colors['bg']) >= 7
    assert contrast(colors['selection'], colors['surface']) >= 3
    assert contrast(colors['control_border'], colors['surface']) >= 3


def test_install_reads_saved_theme_without_writing_and_keeps_other_settings(theme, qapp):
    store = Settings('dark')
    before = dict(store.values)
    theme.install_theme(store)
    assert theme.current_mode() == theme.resolved_mode() == 'dark'
    assert store.values == before and store.writes == []
    assert qapp.palette().color(QPalette.Window).name().upper() == '#19191F'
    assert qapp.font().family() == 'Microsoft YaHei UI'
    assert qapp.font().pointSize() == 10


@pytest.mark.parametrize('invalid', ['bad', None, 7, ['dark']])
def test_invalid_stored_value_falls_back_without_overwriting(theme, invalid):
    store = Settings(invalid)
    theme.install_theme(store)
    assert theme.current_mode() == theme.resolved_mode() == 'light'
    assert store.values['appearance_theme'] == invalid and store.writes == []


def test_save_failure_keeps_previous_mode_palette_and_widget(theme, qapp):
    store = Settings()
    theme.install_theme(store)
    dialog = QDialog()
    theme.apply_to(dialog)
    previous = (dialog.styleSheet(), qapp.styleSheet(), qapp.palette().color(QPalette.Window))
    events = []
    theme.theme_signal().connect(events.append)
    try:
        store.fail = True
        with pytest.raises(OSError, match='保存失败'):
            theme.set_theme('dark')
        assert theme.current_mode() == theme.resolved_mode() == 'light'
        assert previous == (dialog.styleSheet(), qapp.styleSheet(), qapp.palette().color(QPalette.Window))
        assert events == [] and store.writes == []
    finally:
        theme.theme_signal().disconnect(events.append)
        dialog.close()


def test_set_theme_persists_only_preference_and_rejects_invalid_values(theme):
    store = Settings()
    theme.install_theme(store)
    before = dict(store.values)
    assert theme.set_theme('dark') is True
    assert store.values == {**before, 'appearance_theme': 'dark'}
    assert store.writes == [('appearance_theme', 'dark')]
    with pytest.raises(ValueError):
        theme.set_theme('sepia')
    assert store.writes == [('appearance_theme', 'dark')]


def test_no_service_and_nonpersisting_changes_do_not_write(theme):
    assert theme.set_theme('dark') is True
    assert theme.current_mode() == 'dark'
    store = Settings()
    theme.install_theme(store)
    theme.set_theme('dark', persist=False)
    assert store.writes == [] and store.values['appearance_theme'] == 'light'


def test_live_hidden_widgets_scrollbars_and_selection_survive_switch(theme, qapp):
    dialog = QDialog()
    listing = QListWidget(dialog)
    listing.addItems([str(i) for i in range(100)])
    listing.setCurrentRow(15)
    bar = QScrollBar(Qt.Vertical)
    bar.setRange(0, 100)
    bar.setValue(36)
    theme.apply_to(dialog)
    theme.apply_scrollbar(bar)
    try:
        theme.set_theme('dark')
        assert not dialog.isVisible()
        assert dialog.palette().color(QPalette.Window) == QColor(theme.tokens()['bg'])
        assert dialog.styleSheet() == '', '窗口应继承统一主题，不能保留旧的局部皮肤'
        assert listing.currentRow() == 15 and listing.count() == 100
        assert bar.value() == 36
        colors = theme.tokens()
        for role, token in [(QPalette.Button, 'scroll_handle'), (QPalette.ButtonText, 'ink'),
                            (QPalette.Dark, 'scroll_hover'), (QPalette.Shadow, 'border'),
                            (QPalette.Window, 'bg')]:
            assert bar.palette().color(role) == QColor(colors[token])
        # 无父级新建弹窗和菜单继承应用主题。
        orphan = QDialog()
        menu = QMenu()
        assert orphan.palette().color(QPalette.Window) == QColor(colors['bg'])
        assert menu.palette().color(QPalette.WindowText) == QColor(colors['ink'])
        orphan.close()
        menu.close()
    finally:
        dialog.close()
        bar.close()


def test_destroyed_widgets_are_ignored(theme):
    dialog = QDialog()
    bar = QScrollBar()
    theme.apply_to(dialog)
    theme.apply_scrollbar(bar)
    shiboken6.delete(dialog)
    shiboken6.delete(bar)
    theme.set_theme('dark')
    theme.set_theme('light')


def test_system_color_changes_only_follow_in_system_mode(theme, qapp):
    hints = qapp.styleHints()
    events = []
    theme.manager().changed.connect(events.append)
    try:
        hints.colorSchemeChanged.emit(Qt.ColorScheme.Dark)
        assert theme.resolved_mode() == 'light'
        theme.set_theme('system', persist=False)
        assert theme.current_mode() == 'system' and theme.resolved_mode() == 'dark'
        hints.colorSchemeChanged.emit(Qt.ColorScheme.Light)
        assert theme.current_mode() == 'system' and theme.resolved_mode() == 'light'
        theme.set_theme('dark', persist=False)
        hints.colorSchemeChanged.emit(Qt.ColorScheme.Light)
        assert theme.current_mode() == theme.resolved_mode() == 'dark'
        assert events == ['dark', 'light', 'dark']
    finally:
        theme.manager().changed.disconnect(events.append)

@pytest.mark.parametrize('invalid', [True, 85.0, '85', None, 84, 111, [-1]])
def test_invalid_font_preference_does_not_write_or_change_display(theme, invalid):
    store = Settings('dark')
    store.values['appearance_font_scale'] = invalid
    theme.install_theme(store)
    assert theme.current_font_scale() == 100
    assert store.writes == []
    with pytest.raises(ValueError, match='字号'):
        theme.set_font_scale(invalid)


def test_font_scale_updates_existing_windows_and_lists_without_losing_selection(theme, qapp):
    from PySide6.QtCore import QRect
    from PySide6.QtWidgets import QLabel, QListWidgetItem, QStyleOptionViewItem
    from workbox.desktop.fluent_views import (
        PROJECT_DETAIL_ROLE, PROJECT_NAME_ROLE, ProjectListDelegate,
        WorkbenchListWidget, WorkbenchTableWidget,
    )
    from workbox.desktop.ui_components import CheckBox, button

    store = Settings('light')
    theme.install_theme(store)
    dialog = QDialog()
    title = QLabel('标题', dialog)
    title.setObjectName('pageTitle')
    entries = WorkbenchListWidget(dialog)
    entries.setItemDelegate(ProjectListDelegate(entries))
    table = WorkbenchTableWidget(0, 1, dialog)
    check = CheckBox('勾选', dialog)
    action = button('交付')
    action.setParent(dialog)
    row = QListWidgetItem('项目验收')
    row.setData(PROJECT_NAME_ROLE, '项目验收')
    row.setData(PROJECT_DETAIL_ROLE, '待交付 · 材料完整')
    entries.addItem(row)
    entries.setCurrentItem(row)
    index = entries.model().index(0, 0)
    option = QStyleOptionViewItem()
    option.rect = QRect(0, 0, 280, 80)
    try:
        dialog.show()
        qapp.processEvents()
        assert title.font().pixelSize() == 20
        assert check.font().pixelSize() == 14
        assert action.font().pixelSize() == 14
        baseline_height = entries.itemDelegate().sizeHint(option, index).height()

        theme.set_font_scale(85)
        qapp.processEvents()
        assert theme.current_font_scale() == 85
        assert title.font().pixelSize() == 17
        assert check.font().pixelSize() == 12
        assert action.font().pixelSize() == 12
        assert 'font-size: 10px' in table.styleSheet()
        assert entries.itemDelegate().sizeHint(option, index).height() < baseline_height
        assert entries.currentItem() is row and row.isSelected()
        assert store.writes == [('appearance_font_scale', 85)]

        theme.set_theme('dark')
        theme.install_theme(store)
        assert theme.current_mode() == 'dark'
        assert theme.current_font_scale() == 85
        assert title.font().pixelSize() == 17
        assert store.writes == [('appearance_font_scale', 85), ('appearance_theme', 'dark')]

        theme.set_font_scale(110)
        assert title.font().pixelSize() == 22
        assert entries.currentItem() is row
    finally:
        dialog.close()
        dialog.deleteLater()


def test_font_scale_remeasures_populated_wrapped_table_without_column_change(theme, qapp):
    from PySide6.QtWidgets import QHeaderView, QTableWidgetItem
    from workbox.desktop.fluent_views import WorkbenchTableWidget

    theme.install_theme(Settings())
    table = WorkbenchTableWidget(2, 2)
    table.resize(440, 240)
    table.horizontalHeader().setSectionResizeMode(QHeaderView.Fixed)
    table.setColumnWidth(0, 137)
    long_name = '仓库设备运行状态监控系统操作手册与项目材料归档核对记录20261204.docx'
    table.setItem(0, 0, QTableWidgetItem(long_name))
    table.setItem(1, 0, QTableWidgetItem('验收记录'))
    table.setWrapColumns({0})
    table.setCurrentCell(0, 0)
    try:
        table.show()
        qapp.processEvents()
        for scale in (110, 85):
            # Emulate a row whose old interactive size is still fixed when the font changes.
            table.setRowHeight(0, table.verticalHeader().minimumSectionSize())
            theme.set_font_scale(scale)
            qapp.processEvents()
            observed = table.rowHeight(0)
            table.resizeRowsToContents()
            expected = table.rowHeight(0)
            assert expected > table.verticalHeader().minimumSectionSize()
            assert observed == expected
            assert table.columnWidth(0) == 137
            assert table.currentRow() == 0 and table.item(0, 0).text() == long_name
    finally:
        table.close()
        table.deleteLater()


def test_failed_font_preference_save_keeps_style_and_emits_no_signal(theme, qapp):
    store = Settings()
    theme.install_theme(store)
    previous = qapp.styleSheet()
    events = []
    signal = theme.font_scale_signal()
    signal.connect(events.append)
    try:
        store.fail = True
        with pytest.raises(OSError, match='保存失败'):
            theme.set_font_scale(85)
        assert theme.current_font_scale() == 100
        assert qapp.styleSheet() == previous
        assert store.writes == [] and events == []
    finally:
        signal.disconnect(events.append)


def test_font_css_scaling_does_not_change_geometry_or_colors(theme):
    css = 'QWidget { font-size: 14px; min-height: 14px; color: #123456; }'
    assert theme.scale_font_sizes(css, 100) == css
    assert theme.scale_font_sizes(css, 85) == css.replace('font-size: 14px', 'font-size: 12px')


def test_settings_font_slider_persists_in_sqlite_without_refreshing_projects(theme, qapp, tmp_path, monkeypatch):
    from workbox.desktop.compact_ui import CompactPanel
    from workbox.desktop.desktop_service import DesktopService

    db_path = tmp_path / 'font-workbox.db'
    service = DesktopService(db_path)
    theme.install_theme(service)
    panel = CompactPanel(service)
    try:
        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QStyle, QStyleOptionSlider

        refresh_calls = []
        monkeypatch.setattr(panel, 'refresh', lambda *args, **kwargs: refresh_calls.append(True))
        writes = []
        original = service.set_setting
        def record_write(key, value):
            writes.append((key, value))
            return original(key, value)
        monkeypatch.setattr(service, 'set_setting', record_write)
        appearance = next(a.menu() for a in panel.advanced_menu.actions() if a.text() == '外观')
        font_menu = next(a.menu() for a in appearance.actions() if a.text() == '界面字号')
        slider = panel.font_scale_slider
        panel.project_board.update_projects([
            {'id': i, 'name': f'字号验收项目 {i:03}', 'status': '已交付'}
            for i in range(1, 121)
        ])
        lane = panel.project_board.lanes['已完成']
        cards = lane.rows.copy()
        assert len(cards) == 120
        assert slider.value() == 100
        assert font_menu.actions()[0].defaultWidget() is slider.parent()
        assert (slider.minimum(), slider.maximum(), slider.singleStep()) == (85, 110, 1)
        font_menu.popup(QPoint(100, 100))
        qapp.processEvents()
        slider.setFocus()
        option = QStyleOptionSlider()
        slider.initStyleOption(option)
        handle = slider.style().subControlRect(QStyle.CC_Slider, option, QStyle.SC_SliderHandle, slider).center()
        QTest.mousePress(slider, Qt.LeftButton, pos=handle)
        assert slider.isSliderDown()
        css_before = qapp.styleSheet()
        for x in range(handle.x() - 20, handle.x() + 61, 4):
            QTest.mouseMove(slider, QPoint(x, handle.y()))
        qapp.processEvents()
        target = slider.value()
        assert 100 < target < 110
        assert panel.font_scale_sample.text().endswith(f'{target}%')
        assert theme.current_font_scale() == 100 and writes == []
        assert qapp.styleSheet() == css_before
        QTest.mouseRelease(slider, Qt.LeftButton, pos=QPoint(handle.x() + 60, handle.y()))
        assert font_menu.isVisible()
        assert theme.current_font_scale() == target
        assert writes == [('appearance_font_scale', target)]
        # Keyboard adjustments stay responsive and collapse to a single write.
        QTest.keyClick(slider, Qt.Key_Left)
        QTest.keyClick(slider, Qt.Key_Left)
        assert len(writes) == 1
        QTest.qWait(150)
        assert theme.current_font_scale() == target - 2
        assert writes[-1] == ('appearance_font_scale', target - 2)
        assert len(writes) == 2
        assert lane.rows.keys() == cards.keys()
        assert all(lane.rows[i] is widget for i, widget in cards.items())
        font_menu.hide()
        assert not refresh_calls
        reopened = DesktopService(db_path)
        assert reopened.get_setting('appearance_font_scale') == target - 2
        theme.install_theme()
        assert theme.current_font_scale() == 100
        theme.install_theme(reopened)
        assert theme.current_font_scale() == target - 2
        assert reopened.db.counts() == {'projects': 0, 'batches': 0, 'zips': 0}
        with pytest.raises(ValueError, match='字号'):
            reopened.set_setting('appearance_font_scale', True)
        assert reopened.get_setting('appearance_font_scale') == target - 2
    finally:
        panel.document_pane.shutdown()
        panel.close()
        panel.deleteLater()


def test_project_scrollbar_gutter_and_thumb_are_consistent(theme, qapp):
    from PySide6.QtCore import QPoint
    from PySide6.QtWidgets import QListWidgetItem, QStyle, QStyleOptionSlider
    from PySide6.QtTest import QTest
    from workbox.desktop.compact_ui import ProjectList, standard_list_scrolling
    from workbox.desktop.fluent_views import WorkbenchTableWidget
    from workbox.desktop.toolbox_board import ProjectBoard

    board, project_list, table = ProjectBoard(), ProjectList(), WorkbenchTableWidget(100, 2)
    standard_list_scrolling(project_list)
    standard_list_scrolling(project_list)  # Existing Qt bar, repeatable.
    statuses = ('待开发', '待交付', '已交付')
    rows = [dict(id=1000*j+i, name=f'Anonymous project {j}-{i}', status=status)
            for j, status in enumerate(statuses) for i in range(100)]
    board.resize(1060, 450)
    for i in range(100):
        project_list.addItem(QListWidgetItem(f'Anonymous project {i}'))
    for widget in (project_list, table):
        widget.resize(260, 310)
        widget.show()
    board.show()
    lanes = list(board.lanes.values())
    areas = [x.scroll for x in lanes] + [project_list, table]

    def rects(bar):
        opt = QStyleOptionSlider()
        bar.initStyleOption(opt)
        return [bar.style().subControlRect(QStyle.CC_ScrollBar, opt, control, bar)
                for control in (QStyle.SC_ScrollBarSlider, QStyle.SC_ScrollBarGroove)]

    try:
        for mode, scale in (('light', 100), ('dark', 85), ('light', 110)):
            theme.set_theme(mode, persist=False)
            theme.set_font_scale(scale, persist=False)
            board.update_projects(rows)
            qapp.processEvents()
            bars = [view.verticalScrollBar() for view in areas]
            assert all(bar.isVisible() and bar.isEnabled() for bar in bars)
            assert {bar.width() for bar in bars} == {16}
            assert {rects(bar)[0].width() for bar in bars} == {16}
            assert all(32 <= rects(bar)[0].height() < rects(bar)[1].height() for bar in bars)
            widths = [lane.scroll.viewport().width() for lane in lanes]
            board.update_projects([])
            qapp.processEvents()
            assert [lane.scroll.viewport().width() for lane in lanes] == widths
            assert all(lane.scroll.verticalScrollBar().isVisible() and
                       not lane.scroll.verticalScrollBar().isEnabled() for lane in lanes)
        board.update_projects(rows)
        qapp.processEvents()
        bar = lanes[-1].scroll.verticalScrollBar()
        handle = rects(bar)[0].center()
        QTest.mousePress(bar, Qt.LeftButton, pos=handle)
        QTest.mouseMove(bar, handle + QPoint(0, 65))
        QTest.mouseRelease(bar, Qt.LeftButton, pos=handle + QPoint(0, 65))
        assert bar.value() > 0 and bar.width() == 16
    finally:
        for widget in (board, project_list, table):
            widget.hide()
            widget.deleteLater()
        qapp.processEvents()
