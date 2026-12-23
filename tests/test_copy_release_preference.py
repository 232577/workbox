"""Persistent preview preference, real Qt settings and anonymous local data only."""
from pathlib import Path

import pytest
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from workbox.desktop.compact_ui import CompactPanel, DirectorySettingsDialog
from workbox.desktop.desktop_service import DesktopService


KEY = 'working_copy_release_enabled'


def test_absent_invalid_and_legacy_environment_never_enable(tmp_path, monkeypatch):
    monkeypatch.setenv('WORKBOX_VERIFIED_COPY_RELEASE_PILOT', '1')
    service = DesktopService(tmp_path/'data/workbox.sqlite')
    assert not service.working_copy_release_enabled
    with service.db.connect() as con:
        assert not con.execute('SELECT 1 FROM workflow_settings WHERE key=?', (KEY,)).fetchone()
    for value in ('bad json', '1', '"true"', '[]', 'false'):
        with service.db.connect() as con:
            con.execute('INSERT OR REPLACE INTO workflow_settings VALUES(?,?)', (KEY, value))
        assert not service.working_copy_release_enabled
        assert service.workspaces.settings()[KEY] is False
    with pytest.raises(ValueError, match='布尔值'):
        service.workspaces.configure(tmp_path/'new-work', tmp_path/'new-archive', **{KEY: 1})
    assert not (tmp_path/'new-work').exists()


def test_real_settings_menu_opt_in_survives_reopen_no_historical_action(tmp_path):
    app = QApplication.instance() or QApplication([])
    service = DesktopService(tmp_path/'data/workbox.sqlite')
    pid, = service.db.create_capture('anonymous', 'batch', [('匿名项目', False)])['project_ids']
    service.ensure_workspaces(pid)
    draft = Path(service.workspaces.get_workspace(pid)['path'])/'draft.docx'
    draft.write_bytes(b'retain this unregistered file')
    before = service.db.delivery_history()
    panel = CompactPanel(service)
    observed = []

    def visit(save, new_value):
        def interact():
            dialog = app.activeModalWidget()
            if not isinstance(dialog, DirectorySettingsDialog):
                observed.append('wrong dialog')
                if dialog: dialog.reject()
                return
            dialog.settings_search.setText('回收')
            observed.append((dialog.working_copy_release.isChecked(), dialog.working_copy_release.isVisible()))
            dialog.working_copy_release.setChecked(new_value)
            if save: dialog.save_button.click()
            else: dialog.cancel_button.click()
        QTimer.singleShot(25, interact)
        panel.advanced_actions['settings'].trigger()
    try:
        visit(False, True)
        assert not service.working_copy_release_enabled
        visit(True, True)
        fresh = DesktopService(service.db.path)
        assert fresh.working_copy_release_enabled and service.working_copy_release_enabled
        old = fresh.workspaces.settings()
        # Older caller, as in an upgrade migration: does not specify the new option.
        fresh.workspaces.configure(old['work_root'], old['archive_root'], stable_seconds=17)
        assert service.working_copy_release_enabled
        assert not fresh.preview_working_copy_release(pid).items
        visit(False, False)
        assert service.working_copy_release_enabled
        visit(True, False)
        assert not fresh.working_copy_release_enabled
        assert observed == [(False, True), (False, True), (True, True), (True, True)]
        assert draft.read_bytes() == b'retain this unregistered file'
        assert service.db.delivery_history() == before
        with fresh.db.connect() as c:
            for table in ('managed_copy_births','managed_copy_release_items'):
                assert c.execute('SELECT count(*) FROM '+table).fetchone()[0] == 0
    finally:
        panel.close()
        panel.deleteLater()
        app.processEvents()


def test_reset_or_invalid_form_does_not_disable_until_saved(tmp_path):
    app = QApplication.instance() or QApplication([])
    svc = DesktopService(tmp_path/'data/workbox.db')
    svc.workspaces.configure(**{**svc.workspaces.settings(), KEY: True})
    form = DirectorySettingsDialog(svc)
    form.reset_rules_button.click()
    assert not form.working_copy_release.isChecked() and svc.working_copy_release_enabled
    form.archive_root.setText(form.work_root.text())
    form.save_button.click()
    assert form.error.text() and svc.working_copy_release_enabled
    form.reject()


@pytest.mark.parametrize('initial', [False, True])
def test_untouched_checkbox_preserves_concurrent_enable_or_disable(tmp_path, initial):
    app = QApplication.instance() or QApplication([])
    a = DesktopService(tmp_path/'shared'/'test.db')
    b = DesktopService(a.db.path)
    a.workspaces.configure(**{**a.workspaces.settings(), KEY: initial})
    older, newer = DirectorySettingsDialog(a), DirectorySettingsDialog(b)
    newer.working_copy_release.setChecked(not initial)
    newer.save_button.click()
    assert newer.result() == newer.DialogCode.Accepted
    older.stable_seconds.setValue(25)
    older.save_button.click()
    assert older.result() == older.DialogCode.Accepted
    assert b.workspaces.settings()['stable_seconds'] == 25
    assert a.working_copy_release_enabled is (not initial)


@pytest.mark.parametrize('initial', [False, True])
def test_stale_explicit_preference_edit_rejected_even_after_roundtrip(tmp_path, initial):
    app = QApplication.instance() or QApplication([])
    a = DesktopService(tmp_path/'shared'/'test.db')
    b = DesktopService(a.db.path)
    a.workspaces.configure(**{**a.workspaces.settings(), KEY: initial})
    stale = DirectorySettingsDialog(a)
    stale.working_copy_release.setChecked(not initial)
    stale.stable_seconds.setValue(26)
    # The checkbox goes away and back via an older compatible database writer.
    with b.db.connect() as con:
        for value in (not initial, initial):
            con.execute('UPDATE workflow_settings SET value=? WHERE key=?', ('true' if value else 'false', KEY))
    stale.save_button.click()
    assert '其他窗口' in stale.error.text()
    assert stale.result() != stale.DialogCode.Accepted
    assert a.working_copy_release_enabled is initial and b.workspaces.settings()['stable_seconds'] != 26
    stale.reject()
    fresh = DirectorySettingsDialog(a)
    fresh.working_copy_release.setChecked(not initial)
    fresh.save_button.click()
    assert fresh.result() == fresh.DialogCode.Accepted
    assert b.working_copy_release_enabled is (not initial)
