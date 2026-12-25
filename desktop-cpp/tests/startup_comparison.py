"""Compare the prototype and Python list startup on one anonymous Windows runner."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import statistics
import subprocess
import sys
import tempfile
import time

# Only the anonymous timed Python child gets a single delayed diagnostic.
# Arm before fixture/product imports so an import stall is also observable.
# Inherited stderr reaches the CI log; the watchdog never exits the process or
# creates a readiness marker. Parent deadline and child success gates remain.
_PYTHON_CHILD = __name__ == "__main__" and len(sys.argv) == 4 and sys.argv[1] == "--python-child"
if _PYTHON_CHILD:
    import faulthandler
    faulthandler.dump_traceback_later(10, repeat=False, file=sys.stderr, exit=False)

from create_fixture import create_fixture

ROWS = 700
TRIALS = 5


def python_child(database: Path, result: Path) -> int:
    from PySide6.QtCore import QEvent, QObject, QTimer
    from PySide6.QtWidgets import QApplication
    from workbox.desktop.compact_ui import CompactPanel
    from workbox.desktop.desktop_service import DesktopService
    from workbox.desktop.theme import install_theme

    app = QApplication([])
    service = DesktopService(database)
    install_theme(service)
    panel = CompactPanel(service)
    panel.resize(1280, 800)
    view = panel.project_list

    class FirstPaint(QObject):
        pending = False

        def eventFilter(self, obj, event):
            if event.type() == QEvent.Type.Paint and not self.pending:
                self.pending = True
                QTimer.singleShot(0, self.finish)
            return False

        def finish(self):
            rows = view.model().rowCount()
            if rows != ROWS or not panel.isVisible() or not view.isVisible():
                app.exit(3)
                return
            pending = result.with_suffix(".tmp")
            pending.write_text(str(rows), encoding="ascii")
            os.replace(pending, result)
            panel.document_pane.shutdown()
            panel.close()
            app.exit(0)

    probe = FirstPaint(panel)
    view.viewport().installEventFilter(probe)
    panel.show()
    QTimer.singleShot(12000, lambda: app.exit(4))
    return app.exec()


def measure(arguments, marker, environment):
    start = time.perf_counter_ns()
    with subprocess.Popen(arguments, env=environment, stdout=subprocess.DEVNULL) as child:
        try:
            while not marker.is_file() and child.poll() is None:
                if time.perf_counter_ns() - start >= 15_000_000_000:
                    raise TimeoutError("No readiness marker after 15 seconds")
                time.sleep(.001)
            end = time.perf_counter_ns()
            if child.wait(timeout=5) != 0 or not marker.is_file():
                raise RuntimeError(f"Startup test failed: {arguments[0]}, exit={child.returncode}")
            if int(marker.read_text(encoding="ascii").split()[-1]) != ROWS:
                raise RuntimeError("Startup marker has the wrong row count")
            return (end - start) / 1e6
        finally:
            if child.poll() is None:
                child.kill()
                child.wait()


def compare(executable: Path):
    with tempfile.TemporaryDirectory(prefix="workbox-comparison-") as location:
        root = Path(location)
        neutral = root / "fixture.db"
        create_fixture(neutral, extra_projects=695)
        digest = hashlib.sha256(neutral.read_bytes()).digest()
        env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_API": "pyside6"}
        python_env = dict(env)
        qt_root = env.get("WORKBOX_QT_ROOT")
        if qt_root:
            sdk_bin = os.path.normcase(os.path.normpath(str(Path(qt_root) / "bin")))
            python_env["PATH"] = os.pathsep.join(
                p for p in env["PATH"].split(os.pathsep)
                if os.path.normcase(os.path.normpath(p)) != sdk_bin
            )
        samples = {"cpp": [], "python": []}
        for index in range(TRIALS):
            order = ("cpp", "python") if index % 2 == 0 else ("python", "cpp")
            for variant in order:
                storage = root / f"{index}-{variant}"
                storage.mkdir()
                fixture = storage / "anonymous.db"
                shutil.copyfile(neutral, fixture)
                marker = storage / "first-paint.txt"
                if variant == "cpp":
                    args = [str(executable), str(fixture), "--startup-probe", str(marker)]
                    selected_env = env
                else:
                    args = [sys.executable, __file__, "--python-child", str(fixture), str(marker)]
                    selected_env = python_env
                started = time.perf_counter_ns()
                try:
                    samples[variant].append(measure(args, marker, selected_env))
                except TimeoutError as error:
                    elapsed_ms = (time.perf_counter_ns() - started) / 1e6
                    raise TimeoutError(
                        f"{variant} trial {index + 1}/{TRIALS}, elapsed={elapsed_ms:.0f} ms, "
                        f"completed samples: cpp={len(samples['cpp'])}, python={len(samples['python'])}: {error}"
                    ) from error
        if hashlib.sha256(neutral.read_bytes()).digest() != digest:
            raise RuntimeError("Shared test fixture changed")
        return {
            "rows": ROWS,
            "comparison": "Same runner, separate Qt offscreen processes; caches not flushed. Native prototype vs Python source presenter; not feature-parity or installed-app measurements.",
            "samples_ms": samples,
            "median_ms": {name: statistics.median(values) for name, values in samples.items()},
        }


if __name__ == "__main__":
    if _PYTHON_CHILD:
        try:
            status = python_child(Path(sys.argv[2]), Path(sys.argv[3]))
        finally:
            faulthandler.cancel_dump_traceback_later()
        sys.exit(status)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("executable", type=Path)
    config = parser.parse_args()
    print(json.dumps(compare(config.executable.resolve()), indent=2), flush=True)
