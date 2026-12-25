"""Disposable reference transaction for the native queue integration test, not production."""
from contextlib import closing
from dataclasses import asdict
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from uuid import uuid4
from zipfile import ZipFile, ZipInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from workbox.app import WorkBox
from workbox.desktop.desktop_service import DesktopService
from workbox.storage.zip_manager import inspect_zip

marker_name = "anonymous-trial.id"


def zipped(path: Path, content: bytes) -> None:
    with ZipFile(path, "w") as archive:
        archive.writestr(ZipInfo("anonymous.txt", (2026, 1, 1, 0, 0, 0)), content)


def test_snapshot(root: Path) -> tuple[WorkBox, dict[int, int]]:
    # A desktop fixture must include desktop-owned tables (no active workspace
    # is configured). Keep the worker on the narrowly scoped ZIP transaction.
    box = DesktopService(root / "fixture.sqlite3")
    with box.db.connect() as conn:
        conn.execute("INSERT INTO batches(id,name) VALUES (1,'Anonymous reference batch')")
        conn.execute("INSERT INTO messages(id,batch_id,raw_text) VALUES (1,1,'Anonymous reference')")
        conn.executemany("INSERT INTO projects(id,message_id,batch_id,name,status) VALUES(?,1,1,?,'待交付')",
                         [(pid,f"Anonymous reference ZIP {pid}") for pid in (1,2,3)])
        conn.execute("""INSERT INTO original_site_bindings
            (account_username,task_id,project_id,title,revision,stage)
            VALUES('fixture-account','301',3,'Anonymous reference ZIP 3','fixture-revision','进行中')""")
    records = {}
    for pid in (1,2,3):
        file = root / f"input-{pid}.zip"
        zipped(file, f"before {pid}".encode())
        row, _ = box.db.register_zip(asdict(inspect_zip(file)), pid)
        records[pid] = row["id"]
    changed = root / "input-2.zip"
    size = changed.stat().st_size
    zipped(changed, b"edited 2")
    assert changed.stat().st_size == size
    return box, records


def worker(root: Path, token: str, project: int) -> dict:
    assert root.name.startswith("wb-native-delivery-oracle-")
    assert type(project) is int and project in (1,2,3)
    assert re.fullmatch(r"[0-9a-f]{32}",token) and (root / marker_name).read_text() == token
    db = root / "fixture.sqlite3"
    assert db.is_file() and db.resolve(strict=True) == db
    box = WorkBox(db)
    attachments = box.get_project(project)["zips"]
    assert len(attachments) == 1
    row, = attachments
    source = root / f"input-{project}.zip"
    assert Path(row["path"]).resolve(strict=True) == source
    try:
        box.confirm_delivery(project, row["id"], confirmed=True)
    except ValueError:
        return {"project":project,"event":None}
    with closing(sqlite3.connect(db)) as conn:
        events=conn.execute("SELECT id FROM delivery_events WHERE project_id=?", (project,)).fetchall()
    assert len(events) == 1
    return {"project":project,"event":events[0][0]}


def readback(root: Path, token: str, project: int) -> dict:
    assert root.name.startswith("wb-native-delivery-oracle-")
    assert type(project) is int and project in (1,2,3)
    assert re.fullmatch(r"[0-9a-f]{32}",token) and (root / marker_name).read_text() == token
    db = root / "fixture.sqlite3"
    assert db.is_file() and db.resolve(strict=True) == db
    with closing(sqlite3.connect(db.as_uri()+"?mode=ro", uri=True)) as conn:
        rows = conn.execute("""
            SELECT e.id, p.status, s.status FROM delivery_events AS e
            JOIN projects AS p ON p.id=e.project_id AND p.delivered_zip_id=e.zip_id
            LEFT JOIN original_site_deliveries AS s ON s.event_id=e.id
            WHERE e.project_id=? AND e.kind='manual-zip'
        """, (project,)).fetchall()
    assert len(rows) == 1 and rows[0][1] == "已交付"
    return {"project":project,"event":rows[0][0],"site_pending":rows[0][2]=="pending"}


def restore_fixture(root: Path, token: str) -> None:
    # Restore the one intentionally replaced anonymous input, never a user's file.
    assert root.name.startswith("wb-native-delivery-oracle-")
    marker = root / marker_name
    assert re.fullmatch(r"[0-9a-f]{32}", token) and marker.resolve(strict=True) == marker
    assert marker.read_text(encoding="ascii") == token
    db = root / "fixture.sqlite3"
    original = root / "input-2.zip"
    assert db.resolve(strict=True) == db and original.resolve(strict=True) == original
    with closing(sqlite3.connect(db.as_uri()+"?mode=ro", uri=True)) as conn:
        assert conn.execute("SELECT project_id FROM delivery_events ORDER BY id").fetchall() == [(1,), (3,)]
        assert conn.execute("SELECT status FROM projects WHERE id=2").fetchone() == ("待交付",)
    candidate = root / "verified-original-2.zip"
    assert not candidate.exists() and not candidate.is_symlink()
    zipped(candidate, b"before 2")
    assert candidate.stat().st_size == original.stat().st_size
    candidate.replace(original)


def check_diagnostic_delivery(stdout: str, expected_platform: str) -> None:
    envelope = json.loads(stdout)
    assert envelope["platform"] == expected_platform and envelope["dropped"] == 0
    clicks = envelope["click_us"]
    rows = envelope["metrics"]
    assert len(clicks) == 4 and len(rows) == 30, envelope
    for index, expected in enumerate(("verified", "failed", "verified", "verified"), 1):
        trio = [row for row in rows if row.get("operation") == index]
        assert all(row.keys() == {"v", "event", "operation", "elapsed_us", "outcome"} and row["v"] == 1 for row in trio)
        phases = ["preflight", "admitted", "queue_wait", "worker", "result_poll"]
        outcomes = ["ok"] * len(phases)
        if expected == "verified":
            phases.append("readback")
            outcomes.append(expected)
        phases.append("receipt")
        outcomes.append(expected)
        if expected == "verified":
            phases.append("refresh")
            outcomes.append("ok")
        assert [row["event"] for row in trio] == ["delivery." + phase for phase in phases], trio
        assert [row["outcome"] for row in trio] == outcomes, trio
        elapsed = dict(zip(phases, (row["elapsed_us"] for row in trio), strict=True))
        assert all(type(us) is int and us >= 0 for us in elapsed.values()), trio
        preflight, admitted, receipt = (elapsed[phase] for phase in ("preflight", "admitted", "receipt"))
        assert 0 <= preflight <= admitted <= receipt and admitted <= clicks[index - 1], envelope
        assert sum(elapsed.get(phase, 0) for phase in ("queue_wait", "worker", "result_poll", "readback")) <= receipt
        print(json.dumps({"attempt": index, **{phase + "_us": us for phase, us in elapsed.items()},
                          "click_handler_us": clicks[index - 1],
                          "outcome": expected, "qt_platform": expected_platform}))


def exercise(executable: Path, *, ui: bool = False, diagnostic: bool = False) -> None:
    with TemporaryDirectory(prefix="wb-native-delivery-oracle-") as directory:
        root=Path(directory).resolve(strict=True)
        token=uuid4().hex
        (root / marker_name).write_text(token,encoding="ascii")
        box, ids=test_snapshot(root)
        source_id = box.get_project(2)["zips"][0]["sha256"]
        before={p:sha256(p.read_bytes()).digest() for p in root.glob("*.zip")}
        arguments = [str(executable),sys.executable,str(Path(__file__).resolve()),str(root),token]
        env = dict(os.environ)
        if diagnostic:
            env["QT_QPA_PLATFORM"] = ("windows" if os.name == "nt" and env.get("WORKBOX_CPP_DIAGNOSTIC_NATIVE") == "1"
                                      else "offscreen")
            arguments.append("--ui-logged")
        elif ui:
            arguments.append("--ui")
        completed=subprocess.run(arguments,
                                 capture_output=True,text=True,timeout=40,env=env)
        if (completed.returncode==17 and ui and not diagnostic
                and env.get("WORKBOX_CPP_DELIVERY_WAKE_TRIAL")=="fallback"):
            # Diagnose only the real failed anonymous case, after child exit;
            # never turn missing/failed diagnostics or a nonzero exit into a pass.
            try:
                with closing(sqlite3.connect((root/"fixture.sqlite3").as_uri()+"?mode=ro", uri=True)) as conn:
                    with closing(conn.execute("""
                        SELECT p.id, p.status='待交付', p.status='已交付', p.delivered_zip_id IS NOT NULL,
                          (SELECT count(*) FROM delivery_events e WHERE e.project_id=p.id AND e.kind='manual-zip'),
                          (SELECT count(*) FROM original_site_deliveries s WHERE s.project_id=p.id AND s.status='pending')
                        FROM projects p WHERE p.id IN (1,2,3) ORDER BY p.id
                    """)) as cursor:
                        rows=cursor.fetchall()
                after={p:sha256(p.read_bytes()).digest() for p in root.glob("*.zip")}
                source_hashes={}
                for pid in (1,2,3):
                    path=root/f"input-{pid}.zip"
                    source_hashes[str(pid)]={
                        "before":before[path].hex() if path in before else None,
                        "after":after[path].hex() if path in after else None}
                print("fallback fixture readback:", json.dumps({
                    "fields":["anonymous_id","ready","delivered","has_delivered_zip","manual_zip_events","site_pending"],
                    "rows":rows, "fixture_file_sha256":sha256((root/"fixture.sqlite3").read_bytes()).hexdigest(),
                    "source_zip_sha256":source_hashes,"source_zip_bytes_unchanged":before==after
                }), file=sys.stderr, flush=True)
            except (sqlite3.Error,OSError) as exc:
                print("fallback fixture readback unavailable:",type(exc).__name__,
                      getattr(exc,"sqlite_errorcode",None),file=sys.stderr,flush=True)
        assert completed.returncode==0, (completed.returncode, completed.stdout, completed.stderr)
        proof_trial = env.get("WORKBOX_CPP_DELIVERY_PROOF_TRIAL") if ui and not diagnostic else None
        if proof_trial in ("verified", "mismatch", "deferred", "inline-id"):
            assert re.fullmatch(rf"proof={proof_trial} platform=\w+\s*", completed.stdout), completed.stdout
            with closing(sqlite3.connect(root/"fixture.sqlite3")) as conn:
                assert conn.execute("SELECT delivered_zip_id FROM projects ORDER BY id").fetchall() == [
                    (ids[1],), (None,), (ids[3],)]
                assert conn.execute("SELECT project_id,kind,zip_id FROM delivery_events ORDER BY id").fetchall() == [
                    (1, "manual-zip", ids[1]), (3, "manual-zip", ids[3])]
                assert conn.execute("SELECT project_id,status FROM original_site_deliveries").fetchall() == [(3, "pending")]
            assert before=={p:sha256(p.read_bytes()).digest() for p in root.glob("*.zip")}
            print(completed.stdout.strip())
            return
        exit_trial = env.get("WORKBOX_CPP_DELIVERY_EXIT_TRIAL") if ui and not diagnostic else None
        if exit_trial in ("before", "after"):
            assert re.fullmatch(r"quit_us=\d+ platform=\w+\s*", completed.stdout), completed.stdout
            after = exit_trial == "after"
            with closing(sqlite3.connect(root/"fixture.sqlite3")) as conn:
                assert conn.execute("SELECT delivered_zip_id FROM projects ORDER BY id").fetchall() == [
                    (None,), (None,), (ids[3] if after else None,)]
                assert conn.execute("SELECT project_id,kind,zip_id FROM delivery_events").fetchall() == (
                    [(3, "manual-zip", ids[3])] if after else [])
                assert conn.execute("SELECT project_id,status FROM original_site_deliveries").fetchall() == (
                    [(3, "pending")] if after else [])
            assert before=={p:sha256(p.read_bytes()).digest() for p in root.glob("*.zip")}
            print(f"{exit_trial}: {completed.stdout.strip()} (archive and pending linkage verified)")
            return
        if diagnostic:
            check_diagnostic_delivery(completed.stdout, env["QT_QPA_PLATFORM"])
        with closing(sqlite3.connect(root/"fixture.sqlite3")) as conn:
            rows=conn.execute("SELECT id,status,delivered_zip_id FROM projects ORDER BY id").fetchall()
            target_2 = (2, "已交付", ids[2]) if ui else (2, "待交付", None)
            assert rows == [(1,"已交付",ids[1]),target_2,(3,"已交付",ids[3])]
            ev=conn.execute("SELECT project_id,kind,zip_id FROM delivery_events ORDER BY id").fetchall()
            expected = [(1,"manual-zip",ids[1]),(3,"manual-zip",ids[3])]
            if ui:
                expected.append((2,"manual-zip",ids[2]))
            assert ev == expected
            sync=conn.execute("SELECT project_id,status FROM original_site_deliveries").fetchall()
            assert sync==[(3,"pending")]
        if ui:
            original_2 = root / "input-2.zip"
            with ZipFile(original_2) as archive:
                assert archive.read("anonymous.txt") == b"before 2"
            before[original_2] = bytes.fromhex(source_id)
            print("The failed board item was retried from its verified original; exactly one event per project.")
        else:
            print("Real released ZIP transaction: two completed, replaced ZIP refused, existing source files preserved.")
        assert before=={p:sha256(p.read_bytes()).digest() for p in root.glob("*.zip")}
        print("Verified binding created one pending site item; no site contacted.")


def probe_pending_zip(executable: Path) -> None:
    with TemporaryDirectory(prefix="wb-native-delivery-oracle-") as folder:
        root = Path(folder).resolve(strict=True)
        token = uuid4().hex
        (root / marker_name).write_text(token, encoding="ascii")
        _, ids = test_snapshot(root)
        database = root / "fixture.sqlite3"

        def native(project, zip_id, event):
            args = [str(executable), "--pending-zip-site-proof", str(database),
                    str(project), str(zip_id), str(event)]
            reply = subprocess.run(args, cwd=root, capture_output=True, text=True, check=True, timeout=7)
            return reply.stdout.strip()

        assert native(3, ids[3], 1) == "refused"
        event = worker(root, token, 3)["event"]
        assert event and readback(root, token, 3)["site_pending"]
        accepted = f"{event} 1 fixture-account 301 fixture-revision"
        assert native(3, ids[3], event) == accepted
        assert native(1, ids[3], event) == native(3, ids[1], event) == native(3, ids[3], event+1) == "refused"
        with closing(sqlite3.connect(database)) as conn:
            archive = Path(conn.execute("SELECT archive_path FROM delivery_events WHERE id=?", (event,)).fetchone()[0])
            assert archive.resolve(strict=True) == archive and archive.is_relative_to(root)
        original = archive.read_bytes()
        try:
            archive.write_bytes(bytes([original[0] ^ 1])+original[1:])
            assert native(3, ids[3], event) == "refused"
        finally:
            archive.write_bytes(original)
        assert native(3, ids[3], event) == accepted
        with closing(sqlite3.connect(database)) as conn, conn:
            conn.execute("INSERT INTO delivery_event_actions(event_id,voided,reason) VALUES(?,1,'anonymous test')", (event,))
        assert native(3, ids[3], event) == "refused"
        print("Native read-only proof: real ZIP event and verified archive, wrong IDs/corrupted bytes/revocation refused.")


if __name__ == "__main__":
    if len(sys.argv)==3 and sys.argv[1] in ("--exercise", "--exercise-ui", "--exercise-ui-logged"):
        exercise(Path(sys.argv[2]).resolve(strict=True), ui=sys.argv[1]!="--exercise",
                 diagnostic=sys.argv[1]=="--exercise-ui-logged")
    elif len(sys.argv)==5 and sys.argv[1]=="--worker":
        print(json.dumps(worker(Path(sys.argv[2]).resolve(strict=True),sys.argv[3],int(sys.argv[4]))))
    elif len(sys.argv)==5 and sys.argv[1]=="--readback":
        print(json.dumps(readback(Path(sys.argv[2]).resolve(strict=True),sys.argv[3],int(sys.argv[4]))))
    elif len(sys.argv)==4 and sys.argv[1]=="--restore-fixture":
        restore_fixture(Path(sys.argv[2]).resolve(strict=True), sys.argv[3])
    elif len(sys.argv)==3 and sys.argv[1]=="--exercise-site-proof":
        probe_pending_zip(Path(sys.argv[2]).resolve(strict=True))
    else:
        raise SystemExit("This is an anonymous test harness only.")
