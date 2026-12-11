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

def test_desktop_confirm_releases_only_the_managed_copy(tmp_path):
    from workbox.desktop.desktop_service import DesktopService
    service = DesktopService(tmp_path / "data" / "workbox.db")
    source = tmp_path / "Anonymous.docx"
    source.write_bytes(b"anonymous" * 200)
    received = service.receive_path(source)["file"]
    delivery = service.confirm_delivery(received["project_id"], confirmed=True)
    assert not Path(received["path"]).exists()
    assert source.exists()
    assert (Path(delivery["archive"]["path"]) / source.name).read_bytes() == source.read_bytes()
    assert delivery["working_copy_cleanup"] == {"released": 1, "retained": 0, "absent": 0}

def test_failed_cleanup_retries_after_restart_without_second_delivery(tmp_path, monkeypatch):
    from workbox.desktop.desktop_service import DesktopService
    from workbox.storage.delivery_archive import ProjectDeliveryArchive
    import workbox.storage.delivery_cleanup as cleanup
    db = tmp_path / "data" / "workbox.db"
    incoming = tmp_path / "Anonymous.docx"
    incoming.write_bytes(b"retry")
    first = DesktopService(db)
    doc = first.receive_path(incoming)["file"]
    with monkeypatch.context() as m:
        m.setattr(cleanup, "_compress_once", lambda unused: (_ for _ in ()).throw(PermissionError("locked")))
        delivery = first.confirm_delivery(doc["project_id"], confirmed=True)
    assert delivery["working_copy_cleanup"]["retained"] == 1
    assert Path(doc["path"]).read_bytes() == b"retry"
    second = DesktopService(db)
    archive = ProjectDeliveryArchive(second, second.workspaces)
    repeated = second.confirm_delivery(doc["project_id"], confirmed=True)
    assert repeated["duplicate"] and repeated["event_id"] == delivery["event_id"]
    assert repeated["working_copy_cleanup"]["released"] == 1
    assert not Path(doc["path"]).exists()
    assert archive.retry_cleanup(delivery["archive"]["id"])["released"] == 0
    assert len(second.db.delivery_events_for_project(doc["project_id"])) == 1

def test_changed_revision_immediately_after_cleanup(tmp_path):
    from workbox.desktop.desktop_service import DesktopService
    service = DesktopService(tmp_path / "data" / "workbox.db")
    source = tmp_path / "Anonymous.docx"
    source.write_bytes(b"original draft")
    doc = service.receive_path(source)["file"]
    result = service.confirm_delivery(doc["project_id"], confirmed=True)
    source.write_bytes(b"changed revision")
    replace = service.receive_path(source)["file"]
    assert replace["id"] != doc["id"] and replace["project_id"] == doc["project_id"]
    assert Path(replace["path"]).read_bytes() == b"changed revision"
    assert (Path(result["archive"]["path"]) / source.name).read_bytes() == b"original draft"


def test_compression_does_not_hold_ui_storage_or_sqlite_write_locks(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    import workbox.storage.delivery_cleanup as cleanup
    from workbox.desktop.desktop_service import DesktopService
    service = DesktopService(tmp_path / "data" / "workbox.db")
    incoming = tmp_path / "Anonymous.docx"
    incoming.write_bytes(b"fixture")
    doc = service.receive_path(incoming)["file"]
    started, resume = Event(), Event()
    compress = cleanup._compress_once
    def staged(path):
        started.set()
        if not resume.wait(8):
            raise TimeoutError()
        compress(path)
    monkeypatch.setattr(cleanup, "_compress_once", staged)
    with ThreadPoolExecutor(1) as worker:
        result = worker.submit(service.confirm_delivery, doc["project_id"], confirmed=True)
        try:
            assert started.wait(5)
            assert service.archive._lock.acquire(timeout=.5)
            service.archive._lock.release()
            with service.db.connect() as connection:
                connection.execute("PRAGMA busy_timeout=200")
                connection.execute("BEGIN IMMEDIATE")
        finally:
            resume.set()
    assert result.result()["working_copy_cleanup"]["released"] == 1


def test_crash_after_disposition_before_ack_recovers_without_duplicate(tmp_path):
    import subprocess
    import sys
    from workbox.desktop.desktop_service import DesktopService
    database = tmp_path / "data" / "workbox.db"
    service = DesktopService(database)
    source = tmp_path / "Anonymous.docx"
    source.write_bytes(b"recover after crash")
    entry = service.receive_path(source)["file"]
    child = """
import os, sys
from workbox.desktop.desktop_service import DesktopService
from workbox.storage.native_files import ZipLease
remove = ZipLease.remove_after_verified_commit
def terminate(self):
    remove(self)
    os._exit(71)
ZipLease.remove_after_verified_commit = terminate
DesktopService(sys.argv[1]).confirm_delivery(int(sys.argv[2]), confirmed=True)
"""
    ran = subprocess.run([sys.executable, "-c", child, str(database), str(entry["project_id"])], timeout=20)
    assert ran.returncode == 71 and not Path(entry["path"]).exists()
    fresh = DesktopService(database)
    retried = fresh.confirm_delivery(entry["project_id"], confirmed=True)
    assert retried["duplicate"] and retried["working_copy_cleanup"]["absent"] == 1
    assert (Path(retried["archive"]["path"]) / source.name).read_bytes() == source.read_bytes()
    assert len(fresh.db.delivery_events_for_project(entry["project_id"])) == 1

def test_operator_undo_restores_cleaned_copy_but_never_overwrites_replacement(tmp_path):
    from workbox.desktop.desktop_service import DesktopService
    service = DesktopService(tmp_path / "data" / "workbox.db")
    incoming = tmp_path / "Anonymous.docx"
    incoming.write_bytes(b"undo")
    doc = service.receive_path(incoming)["file"]
    result = service.confirm_delivery(doc["project_id"], confirmed=True)
    working = Path(doc["path"])
    assert not working.exists()
    undone = service.set_delivery_events_voided([result["event_id"]], voided=True, confirmed=True)
    assert undone["reset_project_ids"] == [doc["project_id"]]
    assert working.read_bytes() == b"undo"
    again = service.confirm_delivery(doc["project_id"], confirmed=True)
    working.write_bytes(b"new unregistered draft")
    service.set_delivery_events_voided([again["event_id"]], voided=True, confirmed=True)
    assert working.read_bytes() == b"new unregistered draft"


def test_stat_without_windows_file_attributes_retains_working_copy(tmp_path, monkeypatch):
    from types import SimpleNamespace
    import workbox.storage.delivery_cleanup as cleanup

    source = tmp_path / "working.txt"
    archived = tmp_path / "archived.txt"
    source.write_bytes(b"retained")
    archived.write_bytes(source.read_bytes())
    before = identity(source.stat())

    class UnsupportedArchive:
        def stat(self):
            native = archived.stat()
            return SimpleNamespace(st_nlink=1, st_ino=native.st_ino, st_dev=native.st_dev)

        def __fspath__(self):
            return str(archived)

    monkeypatch.setattr(cleanup, "plain_path", lambda path: UnsupportedArchive() if path == archived else path)
    assert cleanup.release_verified_working_copy(source, archived, before, {}) == "retained"
    assert source.read_bytes() == archived.read_bytes() == b"retained"


def test_unavailable_compression_and_postcommit_errors_keep_delivery_successful(tmp_path, monkeypatch):
    from workbox.desktop.desktop_controller import FloatingController
    from workbox.desktop.desktop_service import DesktopService
    from workbox.storage.delivery_archive import ProjectDeliveryArchive
    import workbox.storage.delivery_cleanup as cleanup
    service = DesktopService(tmp_path / "data" / "workbox.db")
    source = tmp_path / "Anonymous.docx"
    source.write_bytes(b"retained")
    doc = service.receive_path(source)["file"]
    with monkeypatch.context() as m:
        def unsupported(unused):
            raise OSError("compression is not supported on this volume")
        m.setattr(cleanup, "_compress_once", unsupported)
        first = service.confirm_delivery(doc["project_id"], confirmed=True)
    assert first["working_copy_cleanup"]["retained"] == 1 and FloatingController._cleanup_warning(first)
    with monkeypatch.context() as m:
        def unavailable(self, archive_id):
            raise RuntimeError("journal temporarily unavailable")
        m.setattr(ProjectDeliveryArchive, "retry_cleanup", unavailable)
        second = service.confirm_delivery(doc["project_id"], confirmed=True)
    assert second["event_id"] == first["event_id"] and second["working_copy_cleanup"]["deferred"]
    assert FloatingController._cleanup_warning(second) and Path(doc["path"]).read_bytes() == b"retained"
    assert len(service.db.delivery_events_for_project(doc["project_id"])) == 1
