"""Run the native SQLite journal in two separate processes."""
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory


if __name__ == '__main__':
    executable = Path(sys.argv[1]).resolve(strict=True)
    with TemporaryDirectory(prefix='wb-attempt-journal-') as folder:
        path = Path(folder) / 'anonymous-attempts.db'
        for phase in ('before-restart', 'after-restart'):
            subprocess.run([str(executable), str(path), phase], check=True, timeout=8)
    print('Native journal rejected an older receipt after restart and confirmed only its exact round.')
