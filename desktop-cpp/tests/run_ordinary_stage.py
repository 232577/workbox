"""NTFS disk integration: fixtures exist only below a new CTest-build temp directory."""
import pathlib
import subprocess
import sys
import tempfile

exe = pathlib.Path(sys.argv[1]).resolve(strict=True)
with tempfile.TemporaryDirectory(prefix="ordinary-intake-", dir=pathlib.Path.cwd()) as folder:
    root = pathlib.Path(folder)
    (root / "real").mkdir()
    # Fixed literal names: creates a disposable junction to another fixture dir.
    subprocess.run(["cmd.exe", "/d", "/c", "mklink", "/J", "jump", "real"],
                   cwd=root, check=True, timeout=10, stdout=subprocess.DEVNULL)
    if not (root / "jump").samefile(root / "real"):
        raise RuntimeError("fixture junction does not lead to its local fixture")
    subprocess.run([str(exe), "--anonymous-fixture"], cwd=root, check=True, timeout=45)
