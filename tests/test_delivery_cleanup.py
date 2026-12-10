import hashlib
from pathlib import Path

from workbox.storage.native_files import identity
from workbox.storage.delivery_cleanup import release_verified_working_copy


def pair(tmp_path):
    data = b"fixture" * 65536
    source, archived = tmp_path / "work.docx", tmp_path / "archive.docx"
    source.write_bytes(data)
    archived.write_bytes(data)
    return source, archived, identity(source.stat()), {"size":len(data), "sha256":hashlib.sha256(data).hexdigest()}


def test_cleanup_after_compressed_archive_readback(tmp_path):
    src, arc, original, row = pair(tmp_path)
    assert release_verified_working_copy(src, arc, original, row) == "released"
    assert not src.exists() and arc.stat().st_file_attributes & 0x800
    assert release_verified_working_copy(src, arc, original, row) == "absent"


def test_unverified_archive_and_changed_source_are_retained(tmp_path):
    src, arc, original, row = pair(tmp_path)
    arc.write_bytes(b"bad")
    assert release_verified_working_copy(src, arc, original, row) == "retained"
    assert src.exists()
    arc.write_bytes(src.read_bytes())
    src.write_bytes(b"new")
    assert release_verified_working_copy(src, arc, original, row) == "retained"
    assert src.read_bytes() == b"new"
