"""Anonymous data exercising the schema from a pinned prior official release."""
import argparse
import ast
from contextlib import closing
from hashlib import sha256
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from workbox.projects.database import Database


def historical_schema(path: Path) -> str:
    # Read only the pinned release's SQL literal. Do not run old Python code.
    module = ast.parse(path.read_text(encoding="utf-8"))
    for node in module.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(name, ast.Name) and name.id == "SCHEMA" for name in node.targets
        ):
            value = ast.literal_eval(node.value)
            if type(value) is str:
                return value
    raise AssertionError("Pinned release lacks the expected SQLite schema literal")


def verify(schema: Path, executable: Path) -> None:
    with TemporaryDirectory(prefix="wb-cpp-historical-") as temp:
        source = Path(temp) / "历史样本.db"
        with closing(sqlite3.connect(source)) as connection:
            connection.executescript(historical_schema(schema))
            assert connection.execute("PRAGMA user_version").fetchone()[0] == 1
            assert connection.execute(
                "SELECT 1 FROM sqlite_master WHERE name = 'original_site_active_projects'"
            ).fetchone() is None, "The fixture must retain the older SQLite schema"
            with connection:
                connection.execute("INSERT INTO batches(id,name) VALUES (1,'旧版匿名批次')")
                connection.execute("INSERT INTO messages(id,batch_id,raw_text) VALUES (1,1,'测试')")
                connection.execute(
                    """INSERT INTO projects(id,message_id,batch_id,name,status,urgent,delivered_at)
                       VALUES (1,1,1,'历史交付', '已交付',0,'2026-11-23T00:00:00.000Z'),
                              (2,1,1,'历史待办','待开发',1,NULL)"""
                )
                connection.execute(
                    """INSERT INTO delivery_events(project_id,project_name,batch_name,kind,archive_path,occurred_at)
                       VALUES (1,'历史交付','旧版匿名批次','manual-zip','fixture.zip','2026-11-23T00:00:00.000Z')"""
                )
        before = sha256(source.read_bytes()).digest()
        subprocess.run([str(executable), "--historical-checkpoint", str(source)], check=True)
        assert sha256(source.read_bytes()).digest() == before
        result = source.parent / "historical-output" / "workbox-trial.db"
        assert result.is_file()
        with closing(sqlite3.connect(result)) as snapshot:
            assert snapshot.execute("PRAGMA foreign_key_check").fetchone() is None
            assert snapshot.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        with Database(result).connect() as reopened:
            rows = list(map(tuple,reopened.execute("SELECT id,status FROM projects ORDER BY id")))
            assert rows == [(1,"已交付"),(2,"开发中")], rows
            events = list(map(tuple,reopened.execute(
                "SELECT project_id,project_name,kind,archive_path FROM delivery_events ORDER BY id"
            )))
            assert events == [(1,"历史交付","manual-zip","fixture.zip")], events
        print("Verified prior-release schema snapshot, C++ update, and Python replay without source changes.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pinned_database_module",type=Path)
    parser.add_argument("native_test",type=Path)
    args = parser.parse_args()
    verify(args.pinned_database_module.resolve(strict=True),args.native_test.resolve(strict=True))
