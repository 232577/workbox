import sys

import pytest
from PySide6.QtWidgets import QApplication

from workbox.desktop.compact_ui import DirectorySettingsDialog
from workbox.desktop.login_startup import LoginStartup, STARTUP_LINK
from workbox.desktop.desktop_service import DesktopService


pytestmark = pytest.mark.skipif(sys.platform != 'win32', reason='Uses Windows shell links')


def make_startup(tmp_path):
    exe = tmp_path / '已安装的工具' / 'WorkBox.exe'
    exe.parent.mkdir()
    exe.write_bytes(b'anonymous link target, never executed')
    folder = tmp_path / 'startup'
    folder.mkdir()
    return exe, folder, LoginStartup(exe, folder)


def test_windows_link_round_trip_and_idempotent_toggle(tmp_path):
    exe, folder, startup = make_startup(tmp_path)
    assert not startup.is_enabled()
    startup.set_enabled(True)
    shortcut = folder / STARTUP_LINK
    assert shortcut.is_file() and startup.is_enabled()
    original = shortcut.read_bytes()
    startup.set_enabled(True)
    assert shortcut.read_bytes() == original
    assert list(folder.iterdir()) == [shortcut]
    startup.set_enabled(False)
    assert not startup.is_enabled() and not shortcut.exists()
    startup.set_enabled(False)


def test_foreign_startup_entry_is_not_changed(tmp_path):
    exe, folder, startup = make_startup(tmp_path)
    foreign = tmp_path / 'different' / exe.name
    foreign.parent.mkdir()
    foreign.write_bytes(b'anonymous second install')
    LoginStartup(foreign, folder).set_enabled(True)
    existing = (folder / STARTUP_LINK).read_bytes()
    for enabled in (False, True):
        with pytest.raises(ValueError, match='其他'):
            startup.set_enabled(enabled)
        assert (folder / STARTUP_LINK).read_bytes() == existing


def test_recognizes_and_removes_existing_standard_windows_shortcut(tmp_path):
    import pythoncom
    from win32com.shell import shell

    exe, folder, startup = make_startup(tmp_path)
    path = folder / STARTUP_LINK
    shortcut = pythoncom.CoCreateInstance(shell.CLSID_ShellLink, None,
                                         pythoncom.CLSCTX_INPROC_SERVER, shell.IID_IShellLink)
    shortcut.SetPath(str(exe))
    shortcut.SetWorkingDirectory(str(exe.parent))
    shortcut.QueryInterface(pythoncom.IID_IPersistFile).Save(str(path), 0)
    assert startup.is_enabled()
    startup.set_enabled(False)
    assert not path.exists()


def test_installed_backend_uses_the_current_frozen_executable_only(tmp_path, monkeypatch):
    exe, _, _ = make_startup(tmp_path)
    monkeypatch.setattr(sys, 'executable', str(exe))
    monkeypatch.setattr(sys, 'frozen', False, raising=False)
    assert LoginStartup.installed() is None
    monkeypatch.setattr(sys, 'frozen', True)
    assert LoginStartup.installed().executable == exe
    for name in ('WorkBoxUnifiedTrial', 'WorkBoxWorkstationTrial', 'WorkBoxWorkstationUpgradeTrial'):
        monkeypatch.setattr(sys, 'executable', str(tmp_path / name / 'program' / exe.name))
        assert LoginStartup.installed() is None


def test_work_settings_can_apply_login_startup_without_saving_directories(tmp_path):
    app = QApplication.instance() or QApplication([])
    _, folder, startup = make_startup(tmp_path)
    service = DesktopService(tmp_path / 'data' / 'workbox.db')
    settings_before = service.workspaces.settings()
    dialog = DirectorySettingsDialog(service, login_startup=startup)
    try:
        assert not dialog.login_startup_checkbox.isChecked()
        dialog.work_root.setText(str(tmp_path / 'never write this'))
        dialog.login_startup_checkbox.setChecked(True)
        assert not (folder / STARTUP_LINK).exists()
        dialog.login_startup_apply.click()
        assert (folder / STARTUP_LINK).is_file()
        assert service.workspaces.settings() == settings_before
        dialog.reject()
        assert startup.is_enabled()
        reopened = DirectorySettingsDialog(service, login_startup=startup)
        try:
            assert reopened.login_startup_checkbox.isChecked()
            reopened.login_startup_checkbox.setChecked(False)
            reopened.login_startup_apply.click()
            assert not startup.is_enabled()
        finally:
            reopened.close()
    finally:
        dialog.close()
        app.processEvents()
