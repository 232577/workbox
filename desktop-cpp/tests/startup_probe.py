"""Time process launch through the first populated Qt table paint (anonymous data)."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import statistics
import subprocess
import tempfile
import time

from create_fixture import create_fixture


def exercise(executable: Path, runs: int) -> dict:
    with tempfile.TemporaryDirectory(prefix="workbox-cpp-startup-") as tmp:
        root = Path(tmp)
        fixture = root / "anonymous.db"
        create_fixture(fixture, extra_projects=695)
        before = hashlib.sha256(fixture.read_bytes()).digest()
        records = []
        for index in range(runs):
            output = root / f"result-{index}.txt"
            started = time.perf_counter_ns()
            with subprocess.Popen(
                [str(executable), str(fixture), "--startup-probe", str(output)],
                env={**os.environ, "QT_QPA_PLATFORM": "offscreen"},
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            ) as process:
                try:
                    while not output.is_file() and process.poll() is None:
                        if time.perf_counter_ns() - started > 15_000_000_000:
                            raise TimeoutError("No readiness result from the Qt executable.")
                        time.sleep(0.001)
                    reached = time.perf_counter_ns()
                    if process.wait(timeout=5) != 0:
                        raise RuntimeError(f"Qt startup probe failed ({process.returncode}).")
                finally:
                    if process.poll() is None:
                        process.kill()
            qt_ns, setup_ns, paint_ns, rows = map(int, output.read_text(encoding="ascii").split())
            assert rows == 700, f"Expected 700 visible project rows, got {rows}"
            timings = [qt_ns, setup_ns, paint_ns]
            assert all(t > 0 for t in timings)
            records.append({
                "process_to_result_ms": (reached - started) / 1e6,
                "qt_ms": qt_ns / 1e6,
                "arguments_snapshot_and_window_ms": setup_ns / 1e6,
                "show_to_first_table_paint_ms": paint_ns / 1e6,
            })
        assert hashlib.sha256(fixture.read_bytes()).digest() == before, "Source data changed."
        return {
            "environment": "Qt offscreen; separate process each time; OS caches not flushed",
            "rows": rows,
            "samples": records,
            "median_ms": {k: statistics.median(x[k] for x in records) for k in records[0]},
        }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("executable", type=Path)
    parser.add_argument("--runs", type=int, choices=range(1, 31), default=5)
    options = parser.parse_args()
    print(json.dumps(exercise(options.executable.resolve(), options.runs), indent=2), flush=True)
