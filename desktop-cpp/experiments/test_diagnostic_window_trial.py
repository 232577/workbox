"""Compare a real prototype window using the same anonymous 876-project fixture."""
from hashlib import sha256
import json
import os
from pathlib import Path
from statistics import median
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))
from create_fixture import create_fixture


def run(executable):
    native = os.name == "nt" and os.environ.get("WORKBOX_CPP_DIAGNOSTIC_NATIVE") == "1"
    env = {**os.environ, "QT_QPA_PLATFORM": "windows" if native else "offscreen"}
    samples = {mode: [] for mode in ("off", "normal", "saturated")}
    with tempfile.TemporaryDirectory(prefix="wb-log-window-") as temp:
        source = Path(temp).resolve() / "anonymous.db"
        create_fixture(source, 871)
        original = sha256(source.read_bytes()).digest()
        for i in range(3):
            order = tuple(samples)
            for mode in order[i:] + order[:i]:
                result = subprocess.run([executable, str(source), mode], env=env, capture_output=True, timeout=18)
                assert result.returncode == 0, result
                row = json.loads(result.stdout)
                assert row["mode"] == mode and row["platform"] == env["QT_QPA_PLATFORM"], row
                assert row["samples"] == 48, row
                assert row["dropped"] == (88 if mode == "saturated" else 0), row
                assert row["local_trace_pairs"] == (48 if mode == "normal" else 0), row
                samples[mode].append(row)
                assert sha256(source.read_bytes()).digest() == original
    for mode, rows in samples.items():
        metrics = {
            kind: {p: round(median(row[kind][p] for row in rows) / 1000, 3)
                   for p in ("p50_us", "p95_us")}
            for kind in ("handler", "release_to_viewport")
        }
        # These are medians of per-run percentiles, using independent window-clock
        # samples (not the subset of events that made it into a file).
        print(json.dumps({"mode": mode, "platform": env["QT_QPA_PLATFORM"], "runs": len(rows),
                          "samples_per_run": 48, "dropped_per_run": rows[0]["dropped"],
                          "complete_trace_pairs_per_run": rows[0]["local_trace_pairs"],
                          "median_run_percentiles_ms": {
                             kind: {key.replace("_us", "_ms"): value for key, value in values.items()}
                             for kind, values in metrics.items()
                          }}, sort_keys=True))


if __name__ == "__main__":
    run(sys.argv[1])
