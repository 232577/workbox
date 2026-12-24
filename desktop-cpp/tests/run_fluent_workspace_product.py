"""Real opt-in product-library controls and settings, using anonymous fixture only."""
from pathlib import Path
from hashlib import sha256
from tempfile import TemporaryDirectory
import subprocess,sys
from create_fixture import create_fixture
if len(sys.argv)!=2:raise SystemExit('Specify actual opt-in product test executable')
with TemporaryDirectory(prefix='workbox-fluent-product-') as root:
 p=Path(root)/'fixture.db'
 create_fixture(p,695)
 before=sha256(p.read_bytes()).hexdigest()
 subprocess.run([str(Path(sys.argv[1]).resolve()),str(p)],cwd=root,check=True)
 if sha256(p.read_bytes()).hexdigest()!=before:raise AssertionError('Product UI test changed anonymous input')
