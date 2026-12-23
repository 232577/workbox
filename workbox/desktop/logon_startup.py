"""Optional sign-in launch for the installed WorkBox, per Windows user."""
from __future__ import annotations

import os
from pathlib import Path
import sys

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE_NAME = "WorkBox.Desktop"

def _registry():
    import winreg
    return winreg


class LogonStartup:
    def __init__(self, executable: Path):
        executable = executable.resolve(strict=True)
        if executable.name.casefold() != "workbox.exe" or not executable.is_file():
            raise ValueError("未找到已安装的 WorkBox.exe。")
        self.command = f'"{executable}"'
        # The Windows Run command limit is 260 UTF-16 code units.
        if len(self.command.encode("utf-16-le")) > 520:
            raise ValueError("安装路径过长，无法设置开机自启。")

    @classmethod
    def for_installed_app(cls) -> LogonStartup | None:
        if sys.platform != "win32" or not getattr(sys, "frozen", False):
            return None
        exe = Path(sys.executable).resolve()
        trial_roots = {"workboxworkstationtrial", "workboxworkstationupgradetrial", "workboxunifiedtrial"}
        if any(part.casefold() in trial_roots for part in exe.parts):
            return None
        if not (exe.parent / "PACKAGE_CONTENTS.sha256").is_file() or not any(exe.parent.glob("unins*.exe")):
            return None
        return cls(exe)

    def _read(self, key):
        winreg = _registry()

        try:
            value, kind = winreg.QueryValueEx(key, VALUE_NAME)
        except FileNotFoundError:
            return False
        if kind != winreg.REG_SZ or os.path.normcase(value) != os.path.normcase(self.command):
            raise OSError("已有自启项指向其他程序位置，未覆盖或删除。")
        return True

    def enabled(self) -> bool:
        winreg = _registry()

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
                return self._read(key)
        except FileNotFoundError:
            return False

    def set_enabled(self, enabled: bool) -> bool:
        winreg = _registry()

        if self.enabled() == enabled:
            return enabled
        access = winreg.KEY_QUERY_VALUE | winreg.KEY_SET_VALUE
        if enabled:
            with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, access) as key:
                if not self._read(key):
                    winreg.SetValueEx(key, VALUE_NAME, 0, winreg.REG_SZ, self.command)
        else:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, access) as key:
                if self._read(key):
                    winreg.DeleteValue(key, VALUE_NAME)
        actual = self.enabled()
        if actual != enabled:
            raise OSError("Windows 未保留自启设置，请重新打开设置核对。")
        return actual
