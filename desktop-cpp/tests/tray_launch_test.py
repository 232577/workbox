"""Check background launch fails safely when it cannot provide a tray route."""
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory


def check(executable: Path) -> None:
    with TemporaryDirectory(prefix="workbox tray fixture ") as directory:
        db = Path(directory) / "anonymous missing.sqlite3"
        result = Path(directory) / "unused result.json"
        for options, expected in (
            (["--background"], 2),
            (["--background", "--startup-probe", str(result), str(db)], 2),
            (["--background", str(db)], 5),  # Offscreen platform has no system tray.
        ):
            command = subprocess.run([str(executable), *options], capture_output=True, timeout=5)
            assert command.returncode == expected, (command.returncode, command.stderr)
        assert not list(Path(directory).iterdir()), "Invalid invocation created local files"


if __name__ == "__main__":
    check(Path(sys.argv[1]).resolve(strict=True))
