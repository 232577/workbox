"""Disposable exact-source Windows QA only. Not a production rollback command."""
from __future__ import annotations
import hashlib
import io
import json
import os
import re
import sqlite3
import subprocess
import sys
import uuid
import zipfile
import xml.etree.ElementTree as ET
from contextlib import ExitStack, closing
from pathlib import Path
from types import SimpleNamespace

SOURCE = "82caa2cc1739ed915064428741250769e64e6c8f"
TREE = "88473d07da71943f5e66850b89c04649943cba06"
BRANCH = "refs/heads/qa/workbox-h21-install-rollback-v1"
OLD_TAG = "v1.0.0.20261222.1"
OLD_SHA = "a1a543c13a9f83ff41392385108d8e28101edc2ce34bb528e69b39efc0b200b3"
OLD_SIZE = 135583164
OLD_MANIFEST = "d98d2e300928d322eadadc50b394922c8cae0cb5cee3ff5064471fe7fcf3cccd"
EXITS = {"before_rename": 90, "after_rename": 91, "after_commit": 92}
JOURNALS = ("number-review-publication", "project-change-journal", "document-version-journal")


def check_ci() -> None:
    if (os.name != "nt" or os.environ.get("GITHUB_ACTIONS") != "true"
            or os.environ.get("GITHUB_REPOSITORY") != "232577/workbox"
            or os.environ.get("GITHUB_REF") != BRANCH):
        raise RuntimeError("Disposable official repository Windows QA only")
    def git(expr):
        return subprocess.check_output(["git", "rev-parse", expr], text=True).strip()
    if git("HEAD") != SOURCE or git("HEAD^{tree}") != TREE:
        raise RuntimeError("Exact source pin mismatch")
    for p, sha in (("requirements-lock.txt", "d7e86456b55e591117d69e9e3cc6e7d9de8ae1d5"),
                   ("tests/test_ordinal_confirmed_intake.py", "f22d909eb79e769d62616bdb168528b90225a390")):
        if git("HEAD:" + p) != sha:
            raise RuntimeError("Locked source file mismatch")
    if subprocess.check_output(["git", "status", "--porcelain"]):
        raise RuntimeError("Source tree is not clean")


def dump(path, value):
    with path.open("x", encoding="utf-8") as f:
        json.dump(value, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def typed_path(path, root):
    from workbox.storage.native_files import plain_path
    p, root = plain_path(path), plain_path(root)
    if not p.is_relative_to(root):
        raise ValueError("Outside own anonymous QA root")
    return p


def root_check(path):
    from workbox.storage.native_files import plain_path
    root = plain_path(path)
    temp = plain_path(os.environ["RUNNER_TEMP"])
    if root.parent != temp or not re.fullmatch(r"wb-h21-qa-[a-f0-9]{32}", root.name):
        raise ValueError("Not this protocol's dedicated runner-temp root")
    if not root.is_dir():
        raise ValueError("Own QA root absent")
    return root


def fixed_ntfs(root):
    import ctypes
    from ctypes import wintypes as w
    api = ctypes.WinDLL("kernel32", use_last_error=True)
    api.GetDriveTypeW.argtypes = [w.LPCWSTR]
    api.GetDriveTypeW.restype = w.UINT
    api.GetVolumeInformationW.argtypes = [w.LPCWSTR, w.LPWSTR, w.DWORD, ctypes.c_void_p,
                                           ctypes.c_void_p, ctypes.c_void_p, w.LPWSTR, w.DWORD]
    api.GetVolumeInformationW.restype = w.BOOL
    fs = ctypes.create_unicode_buffer(32)
    if api.GetDriveTypeW(root.anchor) != 3 or not api.GetVolumeInformationW(
            root.anchor, None, 0, None, None, None, fs, len(fs)) or fs.value != "NTFS":
        raise RuntimeError("Requires actual local fixed NTFS runner-temp volume")


def file_record(path):
    from workbox.storage.native_files import ZipLease, hash_stream, hash_named_streams
    with ZipLease(path, movable=False) as lease, ExitStack() as streams:
        sha, size = hash_stream(lease.stream)
        return {"sha256": sha, "size": size, "mtime_ns": os.fstat(lease.stream.fileno()).st_mtime_ns,
                "ads": hash_named_streams(lease, streams)}


def snapshot(root, *, session_lock=None):
    """Actual data/ADS and empty-directory manifest; intentionally not ACL/owner proof."""
    from workbox.storage.native_files import plain_path
    files, dirs = {}, []
    def visit(folder):
        plain_path(folder)
        for child in sorted(folder.iterdir(), key=lambda p: p.name.casefold()):
            # Only the exact own QLockFile held by this call is excluded.
            if session_lock is not None and child == session_lock:
                if plain_path(child) != child or not child.is_file():
                    raise RuntimeError("Invalid session lock entry")
                continue
            plain_path(child)
            rel = str(child.relative_to(root))
            if child.is_dir():
                dirs.append(rel)
                visit(child)
            elif child.is_file():
                if child.stat().st_nlink != 1:
                    raise RuntimeError("Unexpected hardlink in anonymous QA data")
                files[rel] = file_record(child)
            else:
                raise RuntimeError("Unexpected file type")
    visit(root)
    return {"dirs": dirs, "files": files}


def clone_snapshot(src, dst, before):
    from workbox.storage.workspace_manager import copy_verified
    dst.mkdir(exist_ok=False)
    for name in before["dirs"]:
        (dst / name).mkdir(parents=True, exist_ok=True)
    for name, info in before["files"].items():
        copy_verified(src / name, dst / name, expected_named_streams=info["ads"])
    if snapshot(dst) != before:
        raise RuntimeError("Anonymous backup/restore file and stream evidence differs")


def check_anon_db(db, row_keys):
    # Use only a restored copy or explicitly clean anonymous DB, never unresolved original data.
    with closing(sqlite3.connect(db)) as c:
        if c.execute("PRAGMA integrity_check").fetchone() != ("ok",) or c.execute("PRAGMA foreign_key_check").fetchall():
            raise RuntimeError("SQLite restored copy failed integrity or FK check")
        got = dict(c.execute("SELECT key,value FROM release_acceptance_sentinel"))
        if got != {k: k.encode("ascii") for k in row_keys}:
            raise RuntimeError("Anonymous database sentinel lost")


def hold_reason(db):
    from workbox.storage.native_files import plain_path
    from workbox.storage.ordinal_confirmation import publication_pending
    if publication_pending(SimpleNamespace(path=db)):
        return "number-review-publication HOLD"
    for name in JOURNALS[1:]:
        try:
            p = plain_path(db.parent / name)
            if p.exists() and (not p.is_dir() or any(p.iterdir())):
                return name + " HOLD"
        except (OSError, ValueError):
            return name + " uninspectable HOLD"
    return None


def own_lock(root, db):
    from workbox.desktop.data_session import DesktopDataSession
    db = typed_path(db, root)
    if not db.is_file() or db.stat().st_nlink != 1:
        raise RuntimeError("Expected exact anonymous database")
    session = DesktopDataSession(db)
    if session.path != db or not session.try_acquire(activate_existing=False):
        raise RuntimeError("Exclusive desktop data lease not obtained; HOLD")
    return session


def prove_lock(root, db):
    child = subprocess.run([sys.executable, __file__, "contender", str(root), str(db)], timeout=20)
    if child.returncode != 17:
        raise RuntimeError("Independent process did not observe locked database")


def dispatch_locked(root, db, lock, action):
    # Same real coordinator for the marker HOLD test and clean old-Setup call.
    if not lock.lock.isLocked() or lock.path != typed_path(db, root):
        raise RuntimeError("External data lease missing")
    if reason := hold_reason(db):
        return {"allowed": False, "reason": reason}
    action()
    return {"allowed": True}


def prepare_docx(path):
    payload = io.BytesIO()
    with zipfile.ZipFile(payload, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml",
                   '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                   '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                   '<Default Extension="xml" ContentType="application/xml"/>'
                   '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>')
        z.writestr("_rels/.rels",
                   '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>')
        z.writestr("word/document.xml",
                   '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>Anonymous fixture</w:t></w:r></w:p></w:body></w:document>')
    with path.open("wb") as f:
        f.write(payload.getvalue())
        f.flush()
        os.fsync(f.fileno())
    add_ads(path)


def add_ads(path):
    for name, value in (("Zone.Identifier", b"[ZoneTransfer]\r\nZoneId=3\r\n"),
                        ("AnonymousQA", b"anonymous-stream-proof")):
        with open(str(path) + ":" + name, "xb") as f:
            f.write(value)
            f.flush()
            os.fsync(f.fileno())


def crash_child(root, case, phase):
    # Exercise the published H2.1 fixture and actual native publication path, no
    # fake rename, fake DB or fake marker. Source-level fault injection only.
    from workbox.desktop.data_session import DesktopDataSession
    from workbox.storage.ordinal_confirmation import ReceiptGuard
    sys.path.insert(0, str(Path.cwd() / "tests"))
    from test_ordinal_confirmed_intake import fixture, ACCOUNT
    case = typed_path(case, root)
    if case.parent != root or case.name != phase or phase not in EXITS or not case.is_dir():
        raise RuntimeError("Invalid anonymous fault fixture")
    db = case / "data" / "isolated.db"
    session = DesktopDataSession(db)
    if not session.try_acquire(activate_existing=False):
        raise RuntimeError("Fault child lock denied")
    svc, site, snap, pids, source, gen, _, _ = fixture(case)
    prepare_docx(source)
    route = svc.receive_path(source, personal_account=ACCOUNT.username)["routing"]
    choices = svc.prepare_number_review(source, route, (snap, gen))
    choice = next(c for c in choices if c.project_id == pids[1])
    other = Path(svc.workspaces.get_workspace(pids[0])["path"]) / source.name
    for p in (source, choice.target, other, svc.db.path):
        typed_path(p, case)
    dump(case / "expected.json", {"db": str(svc.db.path), "source": str(source),
         "target": str(choice.target), "other": str(other), "pid": choice.project_id,
         "source_record": file_record(source)})
    old_begin, old_validate, old_commit = ReceiptGuard.begin_publication, ReceiptGuard.validate, ReceiptGuard.commit
    if phase == "before_rename":
        def begin(self, *args, **kw):
            old_begin(self, *args, **kw)
            if self.prepared is None or self.choice.target.exists() or not self.temp.is_file():
                raise RuntimeError("Unexpected before-rename boundary")
            os._exit(EXITS[phase])
        ReceiptGuard.begin_publication = begin
    elif phase == "after_rename":
        def validate(self, *args, **kw):
            result = old_validate(self, *args, **kw)
            if kw.get("before_copy", True) is False:
                if not self.choice.target.is_file() or self.temp.exists():
                    raise RuntimeError("Expected real published path before registration")
                os._exit(EXITS[phase])
            return result
        ReceiptGuard.validate = validate
    else:
        def commit(self, *args, **kw):
            old_commit(self, *args, **kw)
            if not self.committed or not self.choice.target.is_file() or not self.marker.is_file():
                raise RuntimeError("Expected actual commit with retained marker")
            os._exit(EXITS[phase])
        ReceiptGuard.commit = commit
    svc.receive_confirmed_number(choice)
    raise RuntimeError("Fault boundary not reached")


def examine_fault(root, phase):
    from workbox.storage.native_files import identity
    from workbox.storage.workspace_manager import copy_verified
    case = root / phase
    case.mkdir(exist_ok=False)
    result = subprocess.run([sys.executable, __file__, "crash", str(root), str(case), phase], timeout=150)
    if result.returncode != EXITS[phase]:
        raise RuntimeError("Child did not reach exact fault point")
    facts = json.loads((case / "expected.json").read_text(encoding="utf-8"))
    db, source, target, other = [typed_path(facts[k], case) for k in ("db", "source", "target", "other")]
    lock = own_lock(root, db)
    try:
        prove_lock(root, db)
        lock_path = Path(str(db) + ".session.lock")
        before = snapshot(case, session_lock=lock_path)
        markers = list((db.parent / "number-review-publication").glob("*.json"))
        if len(markers) != 1:
            raise RuntimeError("Expected one retained native witness")
        marker = json.loads(markers[0].read_text(encoding="utf-8"))
        temp = typed_path(marker["temporary"], case)
        present = temp if phase == "before_rename" else target
        absent = target if phase == "before_rename" else temp
        if (marker["target"] != str(target) or marker["project_id"] != facts["pid"]
                or other.exists() or absent.exists() or not present.is_file()
                or file_record(source) != facts["source_record"]
                or file_record(present) != facts["source_record"]
                or marker["identity"] != identity(present.stat())
                or marker["sha256"] != facts["source_record"]["sha256"]
                or marker["size"] != facts["source_record"]["size"]):
            raise RuntimeError("Native publication bytes, ADS, identity or distinct ID mismatch")
        # This is the actual external refusal path used by the clean leg below,
        # under the real app lock. Old Setup must not be invoked in a HOLD case.
        calls = []
        def forbidden_setup():
            calls.append("invoked")
            raise RuntimeError("Unexpected Setup callback in HOLD fixture")
        decision = dispatch_locked(root, db, lock, forbidden_setup)
        if decision != {"allowed": False, "reason": "number-review-publication HOLD"} or calls:
            raise RuntimeError("Expected actual external-gate refusal")
        reason, rollback_calls = decision["reason"], len(calls)
        if snapshot(case, session_lock=lock_path) != before:
            raise RuntimeError("Hold changed original data evidence")
        # Inspect SQLite and all existing sidecars on a separate verified copy.
        inspect = root / (phase + "-readback")
        inspect.mkdir(exist_ok=False)
        sidecars = {}
        for p in (db, Path(str(db) + "-wal"), Path(str(db) + "-shm")):
            if p.exists():
                record = file_record(p)
                sidecars[p.name] = record
                copy_verified(p, inspect / p.name, expected_named_streams=record["ads"])
                if file_record(inspect / p.name) != record:
                    raise RuntimeError("SQLite evidence copy mismatch")
        if phase == "after_commit" and (db.name + "-wal" not in sidecars or
                sidecars[db.name + "-wal"]["size"] == 0):
            raise RuntimeError("Committed process-exit fixture lacks actual WAL bytes")
        with closing(sqlite3.connect(inspect / db.name)) as c:
            counts = {table: c.execute("SELECT count(*) FROM " + table).fetchone()[0]
                      for table in ("work_files", "delivery_events", "original_site_deliveries")}
            rows = c.execute("SELECT project_id,path,sha256 FROM work_files").fetchall()
            if (c.execute("PRAGMA integrity_check").fetchone() != ("ok",) or
                    c.execute("PRAGMA foreign_key_check").fetchall()):
                raise RuntimeError("Recovered copy failed SQLite integrity")
        expected_rows = [(facts["pid"], str(target), facts["source_record"]["sha256"])] if phase == "after_commit" else []
        if rows != expected_rows or counts != {"work_files": len(expected_rows), "delivery_events": 0, "original_site_deliveries": 0}:
            raise RuntimeError("Fault transaction did not reach expected real state")
        if snapshot(case, session_lock=lock_path) != before:
            raise RuntimeError("Copied SQLite analysis changed original evidence")
        return {"phase": phase, "exit": result.returncode, "native_identity_equal": True,
                "source_and_copy": facts["source_record"], "marker_sha256": digest(markers[0]),
                "marker_size": markers[0].stat().st_size, "sqlite_sidecars": sidecars, "counts": counts,
                "lock_contender_refused": True, "rollback_calls": rollback_calls,
                "external_gate": reason, "original_data_unchanged": True}
    finally:
        lock.release()


def gated_install(root, db, installer, target, out, *, rows):
    from scripts.verify_installer_windows import install
    lock = own_lock(root, db)
    try:
        prove_lock(root, db)
        if reason := hold_reason(db):
            raise RuntimeError(reason)
        lock_path = Path(str(db) + ".session.lock")
        before = snapshot(db.parent, session_lock=lock_path)
        backup, restored = out / "backup", out / "restore-readback"
        out.mkdir(exist_ok=False)
        clone_snapshot(db.parent, backup, before)
        clone_snapshot(backup, restored, before)
        check_anon_db(restored / db.name, rows)
        if hold_reason(db) or snapshot(db.parent, session_lock=lock_path) != before:
            raise RuntimeError("External gate recheck failed; no Setup called")
        decision = dispatch_locked(root, db, lock,
            lambda: install(installer, target, out / "setup.log", upgrade=True))
        if decision != {"allowed": True}:
            raise RuntimeError("Setup held by external gate")
        if hold_reason(db) or snapshot(db.parent, session_lock=lock_path) != before:
            raise RuntimeError("Setup affected protected anonymous data; stop")
        return {"actual_setup": True, "backup_restore_manifest_matches": True,
                "lock_contender_refused": True, "anonymous_data_unchanged": True,
                "backup_file_count": len(before["files"]), "backup_scope": "file bytes/mtime/ADS/empty dirs, not ACL"}
    finally:
        lock.release()


# Frozen ordinary CI 51555604871: same H2.1 tree, four complete desktop shards.
# Keep its four conditional skips as skips; supplementary evidence is separate.
BUILD_NODE_COUNT = 4673
BUILD_NODE_SHA256 = "b09175912e45502b029241064544bb2b5f2586b29b1f568e8e25d76c63e2f888"
BUILD_SKIPS = {
    ("tests.test_ordinal_confirmed_intake", "test_native_windows_requirement_not_bypassed"),
    ("tests.test_shared_file_support", "test_real_unc_copy_uses_only_isolated_files_and_preserves_metadata[.docx]"),
    ("tests.test_shared_file_support", "test_real_unc_copy_uses_only_isolated_files_and_preserves_metadata[.zip]"),
    ("tests.test_update_helper", "test_full_install_report_accepts_same_temporary_directory_short_name"),
}


def verify_frozen_build_junit(data):
    """Fail closed on drift, unknown node, unknown skip, xfail, failure or error."""
    tests = ET.fromstring(data)
    if tests.tag not in ("testsuite", "testsuites"):
        raise RuntimeError("Invalid full-suite JUnit root")
    nodes = list(tests.iter("testcase"))
    identities = [(n.get("classname"), n.get("name")) for n in nodes]
    if (len(nodes) != BUILD_NODE_COUNT or len(set(identities)) != BUILD_NODE_COUNT
            or not all(all(identity) for identity in identities)):
        raise RuntimeError("Frozen desktop suite collection/count drift")
    signature = hashlib.sha256(json.dumps(sorted(identities), ensure_ascii=False,
        separators=(",", ":")).encode("utf-8")).hexdigest()
    if signature != BUILD_NODE_SHA256:
        raise RuntimeError("Frozen desktop suite node identity drift")
    skipped = set()
    for identity, n in zip(identities, nodes):
        entries = n.findall("skipped")
        if entries:
            if len(entries) != 1 or entries[0].get("type") != "pytest.skip":
                raise RuntimeError("Frozen desktop suite non-ordinary or duplicate skip")
            skipped.add(identity)
    if skipped != BUILD_SKIPS or len(list(tests.iter("skipped"))) != len(BUILD_SKIPS):
        raise RuntimeError("Frozen desktop suite conditional skip set drift")
    if next(tests.iter("failure"), None) is not None or next(tests.iter("error"), None) is not None:
        raise RuntimeError("Frozen desktop suite reported failure/error")
    suites = list(tests.iter("testsuite"))
    if (not suites or sum(int(q.attrib["tests"]) for q in suites) != BUILD_NODE_COUNT
            or sum(int(q.attrib["skipped"]) for q in suites) != len(BUILD_SKIPS)
            or any(int(q.attrib["failures"]) or int(q.attrib["errors"]) for q in suites)):
        raise RuntimeError("Frozen desktop JUnit suite counter mismatch")
    return {"junit_sha256": hashlib.sha256(data).hexdigest(), "node_identity_sha256": signature,
            "total": len(nodes), "pass": len(nodes)-len(skipped),
            "skipped_nodes": [{"class": cls, "name": name} for cls, name in sorted(skipped)],
            "ordinary_reference_run": 51555604871,
            "separate_platform_coverage": {"actual_windows_supplement_run": 51703951664,
                                           "actual_nonwindows_negative": "separate exact-source evidence"}}


def clean_install(root, candidate_dir, old_installer):
    from scripts.verify_installer_windows import (registration_exists, install, probe,
                                                  verify_installed_payload, _manifest_records, _verify_legacy_busy_upgrade)
    if registration_exists():
        raise RuntimeError("Existing WorkBox registration; refusing to alter anything")
    old_installer = typed_path(old_installer, root)
    candidate_dir = typed_path(candidate_dir, root)
    if old_installer.stat().st_size != OLD_SIZE or digest(old_installer) != OLD_SHA:
        raise RuntimeError("Official old installer pin mismatch")
    info = json.loads((candidate_dir / "BUILD_INFO.json").read_text(encoding="utf-8"))
    build_xml = Path(".local/workstation-freeze/final-tests.xml")
    build_tests = verify_frozen_build_junit(build_xml.read_bytes())
    installer = candidate_dir / "output/WorkBox-1.0.0-Workstation-Setup-x64.exe"
    candidate_manifest_file = candidate_dir / "payload/PACKAGE_CONTENTS.sha256"
    if (info.get("desktop_source_commit") != SOURCE or info.get("package_role") != "workstation"
            or "release_tag" in info or info.get("contains_user_data") is not False
            or digest(installer) != info["installer_sha256"] or installer.stat().st_size != info["installer_size"]
            or digest(candidate_manifest_file) != info["payload_manifest_sha256"]):
        raise RuntimeError("Generic candidate build provenance mismatch")
    manifest = candidate_manifest_file.read_text(encoding="utf-8-sig")
    app_sha = info["app_sha256"]
    target = root / "installed"
    install(old_installer, target, root / "old-install.log")
    old_manifest_path = target / "PACKAGE_CONTENTS.sha256"
    if digest(old_manifest_path) != OLD_MANIFEST:
        raise RuntimeError("Old installed manifest differs from public released asset")
    old_manifest = old_manifest_path.read_text(encoding="utf-8-sig")
    old_app_sha = _manifest_records(old_manifest)["WorkBox.exe"]
    if old_app_sha == app_sha:
        raise RuntimeError("Expected two distinct reviewed program payloads")
    verify_installed_payload(target, old_manifest, old_app_sha, require_updater=True)
    if probe(target / "WorkBox.exe", root / "old-info.json")["release_tag"] != OLD_TAG:
        raise RuntimeError("Old runtime identity mismatch")
    # Reuse the existing official busy-legacy fixture unchanged. It terminates
    # only its own anonymous Popen child; this is NOT a normal GUI close proof.
    legacy_busy = _verify_legacy_busy_upgrade(installer, target, old_manifest, old_app_sha, root)
    data = target / "data"
    db = data / "workbox.db"
    subprocess.run([str(target / "WorkBox.exe"), "--check", "--data-dir", str(data)], check=True, timeout=45)
    with closing(sqlite3.connect(db)) as c:
        c.execute("CREATE TABLE release_acceptance_sentinel (key TEXT PRIMARY KEY, value BLOB NOT NULL)")
        c.execute("INSERT INTO release_acceptance_sentinel VALUES (?, ?)", ("old", b"old"))
        c.commit()
    first = data / "anonymous-old.txt"
    first.write_bytes(b"old material")
    add_ads(first)
    old_record = file_record(first)
    dump(root / "install-before.json", {"old_installer_sha256": OLD_SHA,
       "old_app_sha256": old_app_sha, "candidate_app_sha256": app_sha,
       "candidate_installer_sha256": digest(installer), "official_busy_legacy_fixture": legacy_busy})
    upgraded = gated_install(root, db, installer, target, root / "upgrade-proof", rows=["old"])
    verify_installed_payload(target, manifest, app_sha, require_updater=True)
    if probe(target / "WorkBox.exe", root / "candidate-info.json")["release_tag"] != OLD_TAG:
        raise RuntimeError("Candidate should remain exact same build tag; no formal release claim")
    subprocess.run([str(target / "WorkBox.exe"), "--check", "--data-dir", str(data)], check=True, timeout=45)
    check_anon_db(db, ["old"])
    if file_record(first) != old_record:
        raise RuntimeError("Older material changed")
    dump(root / "install-forward.json", upgraded)
    with closing(sqlite3.connect(db)) as c:
        c.execute("INSERT INTO release_acceptance_sentinel VALUES (?, ?)", ("later", b"later"))
        c.commit()
    later = data / "anonymous-later.txt"
    later.write_bytes(b"new material must survive offline rollback")
    add_ads(later)
    later_record = file_record(later)
    rolled = gated_install(root, db, old_installer, target, root / "rollback-proof", rows=["old", "later"])
    verify_installed_payload(target, old_manifest, old_app_sha, require_updater=True)
    if probe(target / "WorkBox.exe", root / "restored-old-info.json")["release_tag"] != OLD_TAG:
        raise RuntimeError("Old actual runtime restored identity mismatch")
    subprocess.run([str(target / "WorkBox.exe"), "--check", "--data-dir", str(data)], check=True, timeout=45)
    check_anon_db(db, ["old", "later"])
    if file_record(first) != old_record or file_record(later) != later_record:
        raise RuntimeError("Old or later material lost after actual clean rollback")
    dump(root / "install-back.json", rolled)
    return {"previous_installer_sha256": OLD_SHA, "candidate_generic_installer_sha256": digest(installer),
            "old_app_sha256": old_app_sha, "candidate_app_sha256": app_sha,
            "same_tag": OLD_TAG, "frozen_build_tests": build_tests,
            "official_busy_legacy_fixture": legacy_busy,
            "anonymous_BuildInfo_and_check_exit": True, "real_GUI_normal_close_verified": False,
            "anonymous_same_tag_manual_install": upgraded,
            "clean_rollback_to_previous_program": rolled,
            "old_and_later_rows_and_ads_preserved": True, "production_release_accepted": False}


def main():
    check_ci()  # Refuse normal local invocation before paths/Qt or any mutable action.
    sys.path.insert(0, str(Path.cwd()))
    from PySide6.QtCore import QCoreApplication
    app = QCoreApplication.instance() or QCoreApplication([])
    mode = sys.argv[1]
    root = root_check(Path(sys.argv[2]))
    fixed_ntfs(root)
    if mode == "contender":
        from workbox.desktop.data_session import DesktopDataSession
        db = typed_path(Path(sys.argv[3]), root)
        child_lock = DesktopDataSession(db)
        if child_lock.try_acquire(activate_existing=False):
            child_lock.release()
            return 18
        return 17
    if mode == "crash":
        crash_child(root, Path(sys.argv[3]), sys.argv[4])
    elif mode == "marker":
        phases = []
        for phase in EXITS:
            entry = examine_fault(root, phase)
            dump(root / ("marker-" + phase + ".json"), entry)
            phases.append(entry)
        result = {"scope": "source fault injections, native Windows SQLite/NTFS", "phases": phases,
                  "source": SOURCE, "tree": TREE}
    elif mode == "install":
        result = clean_install(root, Path(sys.argv[3]), Path(sys.argv[4]))
        result.update(scope="disposable Windows installer same-tag fixture, not signed release or user install",
                      source=SOURCE, tree=TREE)
    else:
        raise RuntimeError("Unknown mode")
    dump(root / "receipt.json", result)
    print("PASS:", mode, "exact source", SOURCE)
    return 0


if __name__ == "__main__":
    open_args = sys.argv[1:]
    if len(open_args) < 2:
        raise SystemExit("usage: fixture.py MODE RUNNER_ROOT [mode-specific args]")
    try:
        raise SystemExit(main())
    except Exception as ex:
        # Report sanitized control-flow location, never fixture paths or contents.
        import traceback
        where = [{"file": Path(x.filename).name, "line": x.lineno, "function": x.name}
                 for x in traceback.extract_tb(ex.__traceback__)[-4:]]
        failure = {"error_type": type(ex).__name__, "location": where}
        print("FAIL:", json.dumps(failure), file=sys.stderr)
        if sys.argv[1] in {"marker", "install"}:
            try:
                check_ci()
                sys.path.insert(0, str(Path.cwd()))
                dump(root_check(Path(sys.argv[2])) / "failure.json", failure)
            except Exception:
                pass
        raise SystemExit(1) from None
