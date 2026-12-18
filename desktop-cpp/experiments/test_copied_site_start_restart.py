"""Replay a pending copied-project start in a new native process, without a website."""
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory


if __name__ == '__main__':
    native = Path(sys.argv[1]).resolve(strict=True)
    with TemporaryDirectory(prefix='wb-copy-start-mock-') as folder:
        journal = Path(folder) / 'anonymous-copy-start.db'
        for phase in ('before-restart', 'after-restart'):
            subprocess.run([str(native), str(journal), phase], check=True, timeout=7)
    print('Durable mock start reservation blocked replay after process restart.')
