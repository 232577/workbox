"""Maintain the same current-user shortcut as the Windows installer."""

from __future__ import annotations

import os
import stat
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from workbox.storage.native_files import plain_path


STARTUP_LINK = 'WorkBox 工作箱.lnk'
TRIAL_ROOTS = frozenset({
    'workboxworkstationtrial', 'workboxworkstationupgradetrial', 'workboxunifiedtrial',
})


def _shell_link():
    import pythoncom
    from win32com.shell import shell

    link = pythoncom.CoCreateInstance(shell.CLSID_ShellLink, None,
                                     pythoncom.CLSCTX_INPROC_SERVER, shell.IID_IShellLink)
    return link, link.QueryInterface(pythoncom.IID_IPersistFile)


class LoginStartup:
    def __init__(self, executable: Path, startup_dir: Path | None = None):
        self.executable = executable
        self.startup_dir = startup_dir

    @classmethod
    def installed(cls):
        if sys.platform != 'win32' or not getattr(sys, 'frozen', False):
            return None
        executable = Path(sys.executable)
        if executable.name.casefold() != 'workbox.exe' or any(
                parent.name.casefold() in TRIAL_ROOTS for parent in executable.parents):
            return None
        return cls(executable)

    def _shortcut(self) -> Path:
        folder = self.startup_dir
        if folder is None:
            from pywintypes import com_error
            from win32com.shell import shell, shellcon

            try:
                value = shell.SHGetFolderPath(0, shellcon.CSIDL_STARTUP, 0, 0)
            except com_error as error:
                raise OSError('无法读取当前用户的 Windows 启动目录。') from error
            if not value:
                raise OSError('当前用户的 Windows 启动目录不可用。')
            folder = Path(value)
        return plain_path(folder / STARTUP_LINK)

    def _owned_identity(self, shortcut: Path) -> tuple | None:
        from pywintypes import com_error

        try:
            info = shortcut.lstat()
        except FileNotFoundError:
            return None
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError('同名启动项不是可管理的 WorkBox 快捷方式，未更改。')
        try:
            link, persist = _shell_link()
            persist.Load(str(shortcut), 0)
            target, _ = link.GetPath(4)  # SLGP_RAWPATH, do not resolve or execute.
            if (not target or os.path.normcase(target) != os.path.normcase(str(self.executable))
                    or link.GetArguments()):
                raise ValueError('同名启动项属于其他位置或带有启动参数，未更改。')
        except com_error as error:
            raise ValueError('无法核对同名启动项，未更改。') from error
        return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns

    def is_enabled(self) -> bool:
        return self._owned_identity(self._shortcut()) is not None

    def set_enabled(self, enabled: bool) -> None:
        from pywintypes import com_error

        shortcut = self._shortcut()
        existing = self._owned_identity(shortcut)
        if enabled and existing is None:
            exe = plain_path(self.executable)
            if not exe.is_file():
                raise OSError('未找到当前 WorkBox 程序，未添加启动项。')
            try:
                with TemporaryDirectory(prefix='.workbox-', dir=shortcut.parent) as folder:
                    staged = Path(folder) / STARTUP_LINK
                    link, persist = _shell_link()
                    link.SetPath(str(exe))
                    link.SetWorkingDirectory(str(exe.parent))
                    link.SetDescription('WorkBox 工作箱')
                    persist.Save(str(staged), 0)
                    if self._owned_identity(staged) is None:
                        raise OSError('无法验证新的 WorkBox 快捷方式。')
                    # A Windows rename refuses a destination created concurrently.
                    staged.rename(shortcut)
            except com_error as error:
                raise OSError('无法添加 WorkBox 的 Windows 启动项。') from error
        elif not enabled and existing is not None:
            if self._owned_identity(shortcut) != existing:
                raise OSError('启动项已被修改，请重新打开设置后再试。')
            shortcut.unlink()
