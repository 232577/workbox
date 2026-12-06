"""Verify previously bound WorkBox projects against an isolated copy of the stable schema."""
from contextlib import closing
import hashlib
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))
from create_fixture import create_fixture
from workbox.storage.workspace_manager import SCHEMA as WORKSPACE_SCHEMA


def run(probe):
    with tempfile.TemporaryDirectory(prefix="wb-identity-") as directory:
        root = Path(directory)
        source = root / "baseline.db"
        copy = root / "anonymous-copy.db"
        packet = root / "snapshot.json"
        create_fixture(source)
        owned = root / "Existing anonymous project"
        owned.mkdir()
        content = owned / "original.txt"
        content.write_text("anonymous existing material", encoding="utf-8")
        with closing(sqlite3.connect(source)) as db, db:
            db.executescript(WORKSPACE_SCHEMA)
            db.execute("UPDATE projects SET name='Old local title' WHERE id=2")
            db.execute("UPDATE projects SET name='Duplicate title' WHERE id IN (1,3)")
            db.execute("INSERT INTO original_site_bindings "
                       "(account_username,task_id,project_id,title,revision,stage) VALUES (?,?,?,?,?,?)",
                       ("fixture-a", "201", 2, "Old site title", "r1", "待制作"))
            db.execute("INSERT INTO original_site_bindings "
                       "(account_username,task_id,project_id,title,revision,stage) VALUES (?,?,?,?,?,?)",
                       ("fixture-a", "208", 8, "Blocked local project", "r1", "待制作"))
            db.execute("INSERT INTO original_site_bindings "
                       "(account_username,task_id,project_id,title,revision,stage) VALUES (?,?,?,?,?,?)",
                       ("fixture-a", "209", 1, "Conflicted by a merged binding", "r1", "待制作"))
            db.execute("INSERT INTO project_workspaces(project_id,path,group_path,batch_id) VALUES (?,?,?,1)",
                       (2, str(owned), str(root)))
            db.execute("INSERT INTO delivery_events(project_id,project_name,batch_name,kind,archive_path) "
                       "VALUES (2,'Old local title','Anonymous','manual-zip','fixture-sample.zip')")
        shutil.copy2(source, copy)
        hash_before = {file: hashlib.sha256(file.read_bytes()).digest() for file in (source, copy, content)}
        account = {"username": " FIXTURE-A ", "name": "Alias", "role": "材料", "version": 1}
        data = [{"id": task, "title": title, "owner": "Alias", "updated": "", "status": state}
                for task, title, state in (
                    ("201", "Renamed at site", "待制作"), ("205", "Duplicate title", "待制作"),
                    ("206", "New unmatched", "待制作"), ("202", "Duplicate title", "待制作"),
                    ("208", "Blocked local project", "待制作"), ("209", "Conflicted by a merged binding", "待制作"),
                    ("203", "Completed", "已完成"))]
        def attempt(expected, identity=account, rows=data):
            packet.write_text(json.dumps({"account": identity, "rows": rows}), encoding="utf-8")
            result = subprocess.run([probe, copy, packet], capture_output=True, timeout=15)
            if expected is None:
                assert result.returncode != 0 and not result.stdout, result
            else:
                assert result.returncode == 0 and json.loads(result.stdout) == expected, result

        expected = [
            {"task": "201", "disposition": "existing", "project": "2"},
            {"task": "205", "disposition": "review"},
            {"task": "206", "disposition": "unmatched"},
            {"task": "202", "disposition": "review"},
            {"task": "208", "disposition": "review"},
            {"task": "209", "disposition": "review"},
        ]
        attempt(expected)
        attempt(expected, rows=[{**data[0], "title": "Another title"}, *data[1:]])
        attempt([{"task": "201", "disposition": "review"}],
                {**account, "username": "fixture-b"}, data[:1])
        attempt(None, rows=data + data[:1])
        attempt(None, {**account, "role": "代码"}, data)
        assert hash_before == {file: hashlib.sha256(file.read_bytes()).digest() for file in (source, copy, content)}
        with closing(sqlite3.connect(copy)) as db:
            assert db.execute("SELECT id,name FROM projects WHERE id=2").fetchone() == (2, "Old local title")
            assert db.execute("SELECT path FROM project_workspaces WHERE project_id=2").fetchone() == (str(owned),)
            assert db.execute("SELECT project_id,archive_path FROM delivery_events WHERE project_id=2").fetchall() == [
                (2, "fixture-sample.zip")]
    print("5 read-only identity trials; name change kept local ID and workspace; no history or file changes")


if __name__ == "__main__":
    run(sys.argv[1])
