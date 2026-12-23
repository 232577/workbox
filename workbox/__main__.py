"""WorkBox v1.0 desktop entry point and local database health check."""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

from workbox.app import VERSION, WorkBox


def default_data_dir() -> Path:
    base = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parents[1]
    return base / "data"


def _main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="WorkBox 工作箱 v1.0 · 项目收件与 ZIP 持续归档")
    parser.add_argument("--version", action="version", version=f"WorkBox {VERSION}")
    parser.add_argument("--build-info", action="store_true", help="输出构建标识，不打开数据或联网")
    parser.add_argument("--build-info-output", type=Path, help="将构建标识写入新的JSON文件，仅与--build-info共用")
    parser.add_argument("--data-dir", type=Path, default=None, help="指定本地数据目录；默认是程序目录下的 data")
    parser.add_argument("--check", action="store_true", help="独占初始化/检查数据库，输出计数后退出，不打开窗口")
    parser.add_argument("--panel", action="store_true", help="启动时展开管理面板；默认仅显示悬浮球")
    parser.add_argument("--no-tray", action="store_true", help="不用系统托盘，仍可从球右键退出")
    args = parser.parse_args(argv)
    if args.build_info_output is not None and not args.build_info:
        parser.error('--build-info-output requires --build-info')
    if args.build_info:
        from workbox.updates.update_client import CURRENT_TAG
        info = {'version': VERSION, 'release_tag': CURRENT_TAG}
        if args.build_info_output is not None:
            from workbox.storage.native_files import plain_path
            try:
                destination = plain_path(args.build_info_output)
                info['data_dir'] = str((args.data_dir if args.data_dir is not None else default_data_dir()).resolve())
                with destination.open('x', encoding='utf-8') as stream:
                    json.dump(info, stream, ensure_ascii=False)
            except (OSError, ValueError):
                return 1
        elif sys.stdout is not None:
            print(json.dumps(info))
        return 0
    data_dir = args.data_dir if args.data_dir is not None else default_data_dir()
    from workbox.desktop.data_session import DesktopDataSession
    if args.check:
        session = None
        try:
            session = DesktopDataSession(data_dir / "workbox.db")
            if not session.try_acquire():
                print("WorkBox 数据会话已被占用；检查会写入数据，请关闭当前实例后再试。", file=sys.stderr)
                return 1
            service = WorkBox(session.path)
            print(json.dumps({"version": VERSION, "database": str(service.db.path), "counts": service.db.counts()}, ensure_ascii=False))
            return 0
        except (OSError, sqlite3.Error, ValueError, RuntimeError) as exc:
            print(str(exc), file=sys.stderr)
            return 1
        finally:
            if session is not None:
                session.release()
    from PySide6.QtWidgets import QApplication, QDialog, QMessageBox
    from workbox.desktop.desktop_service import DesktopService
    from workbox.desktop.desktop_controller import FloatingController
    from workbox.desktop.onboarding_ui import FirstRunDialog
    from workbox.desktop.theme import install_theme
    from workbox.desktop.dialog_lifecycle import transient_dialog

    application = QApplication(sys.argv[:1])
    application.setApplicationName("WorkBox")
    application.setApplicationVersion(VERSION)
    application.setOrganizationName("WorkBox")
    application.setStyle("Fusion")
    application.setQuitOnLastWindowClosed(False)
    controller = None
    session = None
    try:
        session = DesktopDataSession(data_dir / "workbox.db")
        if not session.try_acquire(activate_existing=True):
            return 0
        # Listen before migration so a second launch can queue activation
        # while the database is opening; the controller handles it when ready.
        session.listen()
        service = DesktopService(session.path)
        install_theme(service)
        controller = FloatingController(service, tray_enabled=not args.no_tray, project_board_default=True,
                                        data_session=session)
        controller.exit_requested.connect(application.quit)
        def first_run_setup():
            with transient_dialog(FirstRunDialog(service)) as dialog:
                return dialog.exec() == QDialog.Accepted
        if not controller.start(setup_callback=first_run_setup, show_panel_on_start=args.panel):
            return 0
        return application.exec()
    except (OSError, sqlite3.Error, ValueError, RuntimeError) as exc:
        if controller is None and session is not None:
            # No running controller can service activation. Release this failed
            # startup before displaying a blocking error dialog.
            session.release()
            session = None
        QMessageBox.critical(None, "WorkBox 无法启动", f"无法打开本地数据。请确认程序所在目录可以写入。\n\n{exc}\n\n未重置或覆盖原有数据。")
        return 1
    finally:
        if controller is not None:
            controller.shutdown()
            controller.dispose_ui()
            try:
                controller.launch_pending_update()
            except (OSError, ValueError, RuntimeError) as error:
                QMessageBox.critical(None, '升级未执行', str(error) + '\n下载和数据库恢复点已保留，请重新启动WorkBox检查。')
        elif session is not None:
            # The controller owns the lease once constructed. If shutdown
            # fails while it is live, never unlock it from this outer scope.
            session.release()


def _startup_error(message):
    """未打开业务数据库时也能说明恢复边界，不依赖 Qt 运行库可用。"""
    if sys.platform == 'win32':
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, message, 'WorkBox 程序更新恢复', 0x10)
    elif sys.stderr is not None:
        print(message, file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    read_only = any(value in arguments for value in ('--build-info', '--version', '--help', '-h'))
    if not getattr(sys, 'frozen', False) or read_only:
        return _main(arguments)
    from workbox.updates.incremental_apply import runtime_guard, has_pending_update
    app_dir = Path(sys.executable).resolve().parent
    try:
        with runtime_guard(app_dir):
            if has_pending_update(app_dir):
                raise RuntimeError('检测到尚未完成的程序更新。请运行程序目录中的 WorkBoxUpdater.exe 进行恢复。')
            return _main(arguments)
    except (OSError, ValueError, RuntimeError) as error:
        _startup_error(str(error) + '\n未打开、重置或覆盖业务数据。')
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
