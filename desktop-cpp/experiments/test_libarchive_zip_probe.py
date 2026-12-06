"""Anonymous libarchive API fixtures. Inspect only; never extract a member."""
from hashlib import sha256
from pathlib import Path
import os
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED


def test_read_only(executable: Path) -> None:
    with TemporaryDirectory(prefix="workbox-libarchive-fixture-") as folder:
        root = Path(folder)

        def fixture(name, entries):
            path = root / name
            with ZipFile(path, "x", ZIP_DEFLATED) as archive:
                for member, data in entries:
                    archive.writestr(member, data)
            return path

        normal = fixture("匿名正常.zip", [
            ("匿名材料/操作手册.txt", b"anonymous"),
            ("README.txt", b"read only"),
        ])
        truncated = root / "truncated.zip"
        truncated.write_bytes(normal.read_bytes()[:24])
        plain = root / "plain.zip"
        plain.write_bytes(b"not an archive")
        escape = fixture("escape.zip", [("../outside-fixture.txt", b"must not extract")])
        drive = fixture("drive.zip", [("C:/unsafe-fixture.txt", b"must not extract")])
        link = ZipInfo("link")
        link.create_system = 3
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        symlink = fixture("link.zip", [(link, b"README.txt")])
        large = fixture("over-budget.zip", [(f"member-{index}.txt", b"") for index in range(4097)])
        cases = {
            normal: ["0", "匿名材料/操作手册.txt", "README.txt"],
            truncated: ["1"], plain: ["1"], escape: ["2"], drive: ["2"],
            symlink: ["2"], large: ["3"],
        }

        def inventory():
            return {path.name: sha256(path.read_bytes()).digest() for path in root.iterdir()}

        before = inventory()
        for path, expected in cases.items():
            result = subprocess.run(
                [str(executable), str(path)], capture_output=True, check=True,
                encoding="utf-8", timeout=6, env={**os.environ, "LC_ALL": "C.UTF-8"},
            )
            assert result.stdout.splitlines() == expected, (path.name, result.stdout, result.stderr)
        assert inventory() == before
        assert not (root.parent / "outside-fixture.txt").exists()


if __name__ == "__main__":
    test_read_only(Path(sys.argv[1]).resolve(strict=True))
