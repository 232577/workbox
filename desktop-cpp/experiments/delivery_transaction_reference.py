"""Disposable reference transaction for the native queue integration test, not production."""
from contextlib import closing
from dataclasses import asdict
from hashlib import sha256
import json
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
from workbox.storage.zip_manager import inspect_zip

marker_name = "anonymous-trial.id"


def zipped(path: Path, content: bytes) -> None:
    with ZipFile(path, "w") as archive:
        archive.writestr(ZipInfo("anonymous.txt", (2026, 1, 1, 0, 0, 0)), content)


def test_snapshot(root: Path) -> tuple[WorkBox, dict[int, int]]:
    box = WorkBox(root / "fixture.sqlite3")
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


def exercise(executable: Path, *, ui: bool = False) -> None:
    with TemporaryDirectory(prefix="wb-native-delivery-oracle-") as directory:
        root=Path(directory).resolve(strict=True)
        token=uuid4().hex
        (root / marker_name).write_text(token,encoding="ascii")
        box, ids=test_snapshot(root)
        before={p:sha256(p.read_bytes()).digest() for p in root.glob("*.zip")}
        arguments = [str(executable),sys.executable,str(Path(__file__).resolve()),str(root),token]
        if ui:
            arguments.append("--ui")
        completed=subprocess.run(arguments,
                                 capture_output=True,text=True,timeout=40)
        assert completed.returncode==0, (completed.stdout,completed.stderr)
        with closing(sqlite3.connect(root/"fixture.sqlite3")) as conn:
            rows=conn.execute("SELECT id,status,delivered_zip_id FROM projects ORDER BY id").fetchall()
            assert rows==[(1,"已交付",ids[1]),(2,"待交付",None),(3,"已交付",ids[3])]
            ev=conn.execute("SELECT project_id,kind,zip_id FROM delivery_events ORDER BY id").fetchall()
            assert ev==[(1,"manual-zip",ids[1]),(3,"manual-zip",ids[3])]
            sync=conn.execute("SELECT project_id,status FROM original_site_deliveries").fetchall()
            assert sync==[(3,"pending")]
        assert before=={p:sha256(p.read_bytes()).digest() for p in root.glob("*.zip")}
        print("Real released ZIP transaction: two completed, replaced ZIP refused, existing source files preserved.")
        print("Exactly two delivery events; verified binding created one pending site item; no site contacted.")


if __name__ == "__main__":
    if len(sys.argv)==3 and sys.argv[1] in ("--exercise", "--exercise-ui"):
        exercise(Path(sys.argv[2]).resolve(strict=True), ui=sys.argv[1]=="--exercise-ui")
    elif len(sys.argv)==5 and sys.argv[1]=="--worker":
        print(json.dumps(worker(Path(sys.argv[2]).resolve(strict=True),sys.argv[3],int(sys.argv[4]))))
    elif len(sys.argv)==5 and sys.argv[1]=="--readback":
        print(json.dumps(readback(Path(sys.argv[2]).resolve(strict=True),sys.argv[3],int(sys.argv[4]))))
    else:
        raise SystemExit("This is an anonymous test harness only.")
