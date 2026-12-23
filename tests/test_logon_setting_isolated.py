"""Anonymous registry double only. Never write an actual Windows Run key."""
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace

import pytest

from workbox.desktop import logon_startup as logon


@pytest.fixture
def shortcut(tmp_path, monkeypatch):
    exe = tmp_path / '含 空格' / 'WorkBox.exe'
    exe.parent.mkdir()
    exe.touch()
    store = {}
    ops = []
    value = logon.VALUE_NAME
    denied = set()
    def open_key(hive, path, *options):
        assert (hive, path)==('current',logon.RUN_KEY)
        return nullcontext('handle')
    def read(handle, key):
        assert key == value and handle == 'handle'
        if key not in store: raise FileNotFoundError(key)
        return store[key]
    def write(handle,key,reserved,kind,command):
        assert handle=='handle' and reserved==0 and key==value
        if 'write' in denied: raise PermissionError('write refused')
        store[key]=(command,kind)
        ops.append(('write',key))
    def delete(handle,key):
        assert handle=='handle' and key==value
        del store[key]
        ops.append(('delete',key))
    fake=SimpleNamespace(HKEY_CURRENT_USER='current',REG_SZ=1,KEY_QUERY_VALUE=1,KEY_SET_VALUE=2,
        OpenKey=open_key,CreateKeyEx=open_key,QueryValueEx=read,SetValueEx=write,DeleteValue=delete)
    # Avoid replacing the process-wide registry module while Qt/FluentWidgets
    # imports its unrelated read-only theme APIs on Windows.
    monkeypatch.setattr(logon, '_registry', lambda: fake)
    return exe,store,ops,denied


def test_mock_registry_opt_in_reopen_disable_and_preserve_foreign(shortcut):
    exe,store,ops,denied=shortcut
    setting=logon.LogonStartup(exe)
    assert setting.enabled() is False and not ops
    assert setting.set_enabled(True)
    assert store=={logon.VALUE_NAME:(f'"{exe}"',1)}
    assert logon.LogonStartup(exe).set_enabled(True) and len(ops)==1
    assert not logon.LogonStartup(exe).set_enabled(False) and not store
    assert not setting.set_enabled(False) and len(ops)==2
    denied.add('write')
    with pytest.raises(PermissionError): setting.set_enabled(True)
    assert not store
    for foreign in ((f'"{exe}" --extra',1), (f'"{exe}"',2)):
        store[logon.VALUE_NAME]=foreign
        for state in (True,False):
            with pytest.raises(OSError,match='其他程序'): setting.set_enabled(state)
        assert store[logon.VALUE_NAME]==foreign and len(ops)==2


def test_only_recognized_packaged_install_is_eligible(shortcut, monkeypatch):
    exe,store,ops,_=shortcut
    fake=SimpleNamespace(executable=str(exe), platform='win32', frozen=False)
    monkeypatch.setattr(logon,'sys',fake)
    assert logon.LogonStartup.for_installed_app() is None
    fake.frozen=True
    assert logon.LogonStartup.for_installed_app() is None
    (exe.parent/'PACKAGE_CONTENTS.sha256').touch()
    (exe.parent/'unins000.exe').touch()
    assert logon.LogonStartup.for_installed_app().command == f'"{exe}"'
    fake.platform='linux'
    assert logon.LogonStartup.for_installed_app() is None
    fake.platform='win32'
    fake.executable=str(exe.parent/'WorkBoxWorkstationTrial'/'WorkBox.exe')
    assert logon.LogonStartup.for_installed_app() is None
    assert not store and not ops


def test_settings_dialog_reads_without_write_toggles_and_preserves_opt_out(shortcut, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication
    from workbox.desktop.compact_ui import DirectorySettingsDialog
    from workbox.desktop.desktop_service import DesktopService
    app=QApplication.instance() or QApplication([])
    exe, store, ops, denied=shortcut
    monkeypatch.setattr(logon.LogonStartup,'for_installed_app',classmethod(lambda cls:cls(exe)))
    svc=DesktopService(tmp_path/'data'/'workbox.db')
    original=svc.workspaces.settings()
    def open_dialog():
        return DirectorySettingsDialog(svc)
    dlg=open_dialog()
    assert dlg.logon_startup_check.isEnabled() and not dlg.logon_startup_check.isChecked() and not ops
    dlg.logon_startup_check.click();dlg.reject()
    dlg=open_dialog()
    assert dlg.logon_startup_check.isChecked() and len(ops)==1
    dlg.logon_startup_check.click();dlg.reject()
    dlg=open_dialog()
    assert not dlg.logon_startup_check.isChecked() and len(ops)==2
    denied.add('write');dlg.logon_startup_check.click()
    assert not dlg.logon_startup_check.isChecked() and '未能更改' in dlg.logon_startup_note.text()
    dlg.reject();app.processEvents()
    assert svc.workspaces.settings()==original and not store


def test_installer_never_turns_startup_on_and_uninstall_matches_installation():
    text = (Path(__file__).resolve().parents[1]/'packaging'/'workbox.iss').read_text()
    scope = text.partition('procedure CurUninstallStepChanged(')[2].split('procedure CurStepChanged(',1)[0]
    assert 'RegWrite' not in text and 'logonstartup' not in text.lower()
    assert 'RegQueryStringValue(HKCU' in scope and 'CompareText(CurrentCommand, ExpectedCommand) = 0' in scope
    assert 'RegDeleteValue(HKCU' in scope and 'WorkBox.Desktop' in scope
