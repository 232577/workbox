"""Offline browser proof with the native executable, not the Python Qt gateway."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile


def run(probe):
    with tempfile.TemporaryDirectory(prefix="wb-native-webengine-") as scratch:
        root = Path(scratch)
        cases = (
            ("matching", {"version": 1, "locators": {"materialList": "work-items-v2"}}, 0, b"201"),
            ("default", None, 5, b""),
            ("different", {"version": 1, "locators": {"materialList": "other-view"}}, 5, b""),
            ("invalid", {"version": 2}, 3, b""),
        )
        for name, config, expected, output in cases:
            path = root / (name + ".json")
            if config is not None:
                path.write_text(json.dumps(config), encoding="utf-8")
            result = subprocess.run([probe, str(path)], capture_output=True, timeout=20)
            assert (result.returncode, result.stdout.strip()) == (expected, output), (name, result)
            print(f"{name}: {expected}")


if __name__ == "__main__":
    run(sys.argv[1])
