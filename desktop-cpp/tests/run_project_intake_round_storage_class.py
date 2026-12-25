"""Actual ProjectStore storage-class regression in disposable real-schema fixtures.

No source paths accepted, no live data, no production writes. The existing
create_fixture/Database initializes the seed; use normal SQLite backups and
verify full raw file sets before and after each native read/transaction.
"""
from contextlib import closing
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import sqlite3
import stat
import subprocess
import sys

from create_fixture import create_fixture

ACCOUNT = "anonymous-owner"
TITLE = "匿名C++绑定系统"
OTHER = "匿名C++第二绑定系统"
REV = "anonymous-revision"
REV2 = "anonymous-revision-2"
MAX = 2**63 - 1


def require(ok, message):
    if not ok:
        raise AssertionError(message)


def plain(path, directory=False):
    s = path.lstat()
    require(stat.S_ISDIR(s.st_mode) if directory else stat.S_ISREG(s.st_mode), "not a plain fixture")
    require(not getattr(s, "st_file_attributes", 0) & 0x400, "fixture reparse point")
    if not directory:
        require(s.st_nlink == 1, "fixture hard link")


def raw(db):
    plain(db)
    files = {p.name: (p.stat().st_size, sha256(p.read_bytes()).hexdigest()) for p in db.parent.iterdir()}
    require(files.keys() == {db.name}, "unexpected fixture files/sidecars")
    require(db.read_bytes()[18:20] == b"\x01\x01", "fixture rollback header")
    return files


def rollback_mode(conn):
    require(conn.execute("PRAGMA journal_mode=DELETE").fetchone() == ("delete",), "closed rollback fixture")


def rework(conn, old_id, new_id, task, title, revision, value):
    event = conn.execute("""INSERT INTO delivery_events
        (project_id,project_name,batch_name,kind,archive_path)
        VALUES (?,'匿名历史','Sample 测试批次','manual-zip','anonymous-history')""",
        (old_id,)).lastrowid
    conn.execute("""INSERT INTO original_site_reworks
        (old_id,new_id,event_id,account,task_id,title,revision,observed,round_number)
        VALUES (?,?,?,?,?,?,?,'anonymous-observation',?)""",
        (old_id,new_id,event,ACCOUNT,task,title,revision,value))


def storage(conn, table, field, key, value, kind, expected):
    row = conn.execute(f"SELECT typeof({field}),{field} FROM {table} WHERE {key}=?", (value,)).fetchone()
    require(row == (kind, expected), f"actual {table}.{field} storage class/value differs")


def projection(local, remote, disamb=False):
    return f"visible=101:{local},;bindings=101:{local}:{remote},;disamb={int(disamb)};ordinal=0;aliases=0"


def main():
    require(len(sys.argv) == 2, "expected only test executable")
    exe = Path(sys.argv[1]).resolve(strict=True)
    require(exe.is_file(), "missing native test executable")
    marker = (Path(__file__).with_name("native_intake_fixture_journal.sql")
              .read_text(encoding="utf-8").split(";", 1)[0] + ";")
    require("CREATE TABLE wb_cpp_intake_fixture_scope(" in marker, "existing native marker missing")
    # (label, selected/other side, raw value, real storage type, int in frozen packet)
    cases = [
        ("int1", "remote", 1, "integer", 1),
        ("intmax", "both", MAX, "integer", MAX),
        ("affinity-int", "remote", "1", "integer", 1),
        ("packet-valid", "other-both", 2, "integer", 2),
        ("remote-real", "remote", 1.9, "real", 1),
        ("remote-text", "remote", "1invalid", "text", 1),
        ("remote-blob", "remote", b"1", "blob", 1),
        ("local-real", "local", 2.9, "real", 2),
        ("packet-remote-real", "other-remote", 1.9, "real", 1),
        ("packet-remote-text", "other-remote", "1invalid", "text", 1),
        ("packet-remote-blob", "other-remote", b"1", "blob", 1),
        ("packet-local-real", "other-local", 2.9, "real", 2),
        ("foreign-real", "foreign", 1.9, "real", 1),
        ("missing-reworks", "old-shape", 1, "integer", 1),
    ]
    failures = []
    with TemporaryDirectory(prefix="workbox-intake-round-") as folder:
        root = Path(folder).resolve(strict=True)
        plain(root, True)
        seed_dir = root / "seed"
        seed_dir.mkdir(mode=0o700)
        seed = seed_dir / "seed.sqlite"
        create_fixture(seed)
        with closing(sqlite3.connect(seed)) as conn:
            rollback_mode(conn)
            require(conn.execute("PRAGMA user_version").fetchone() == (1,), "fixture schema version")
            require(conn.execute("SELECT count(*) FROM sqlite_schema WHERE name='original_site_reworks'").fetchone()
                    == (1,), "actual current merged schema has reworks")
        seed_before = raw(seed)
        for label, side, value, kind, frozen in cases:
            case = root / ("cpp-intake-fixture-" + label)
            case.mkdir(mode=0o700)
            plain(case, True)
            db = case / "fixture.sqlite"
            with db.open("xb"):
                pass
            with closing(sqlite3.connect(seed.as_uri()+"?mode=ro", uri=True)) as source, \
                 closing(sqlite3.connect(db)) as conn:
                source.backup(conn)
                rollback_mode(conn)
                conn.execute("PRAGMA foreign_keys=ON")
                multi = side.startswith("other-")
                foreign = side == "foreign"
                local = frozen if side in ("local", "both") else 1
                remote = frozen if side in ("remote", "both") else 1
                other_local = frozen if side in ("other-local", "other-both") else 1
                other_remote = frozen if side in ("other-remote", "other-both") else 1
                actual = frozen if kind == "integer" else value
                with conn:
                    conn.executemany("INSERT INTO projects(id,message_id,batch_id,name) VALUES (?,1,1,?)",
                                     [(101,TITLE),(102,TITLE if foreign else OTHER),
                                      (103,"匿名旧历史甲"),(104,"匿名旧历史乙")])
                    conn.execute("""INSERT INTO original_site_bindings
                        (account_username,task_id,project_id,title,revision,stage,round)
                        VALUES (?,'401',101,?,?,'待制作',?)""",
                        (ACCOUNT,TITLE,REV,value if side in ("remote","both") else 1))
                    if multi or foreign:
                        conn.execute("""INSERT INTO original_site_bindings
                            (account_username,task_id,project_id,title,revision,stage,round)
                            VALUES (?,?,?,?,?,'待制作',?)""",
                            ("anonymous-other" if foreign else ACCOUNT,"402",102,TITLE if foreign else OTHER,
                             REV2,value if side in ("other-remote","foreign","other-both") else 1))
                    if side in ("local","both"):
                        rework(conn,103,101,"401",TITLE,REV,value)
                    if side in ("other-local","other-both"):
                        rework(conn,104,102,"402",OTHER,REV2,value)
                    if side == "old-shape":
                        conn.execute("DROP TABLE original_site_reworks")
                    conn.execute(marker)
                    conn.execute("INSERT INTO wb_cpp_intake_fixture_scope VALUES"
                        "(1,'anonymous-copy-redrop-v2',?,'anonymous-owner',1,1,1)",(str(case),))
                # Independently check actual SQL storage classes, not Python argument types.
                if side in ("remote","both"):
                    storage(conn,"original_site_bindings","round","project_id",101,kind,actual)
                if side in ("local","both"):
                    storage(conn,"original_site_reworks","round_number","new_id",101,kind,actual)
                if side in ("other-remote","foreign","other-both"):
                    storage(conn,"original_site_bindings","round","project_id",102,kind,actual)
                if side in ("other-local","other-both"):
                    storage(conn,"original_site_reworks","round_number","new_id",102,kind,actual)
                require(conn.execute("PRAGMA integrity_check").fetchone() == ("ok",), "fixture integrity")
                require(conn.execute("PRAGMA foreign_key_check").fetchall() == [], "fixture FK")
            before = raw(db)
            require(raw(seed) == seed_before, "immutable seed changed")
            try:
                proc = subprocess.run([str(exe),str(local),str(remote),str(int(multi)),
                                       str(other_local),str(other_remote)],
                                      cwd=case,capture_output=True,timeout=20)
                out = proc.stdout.decode("utf-8")
                require(proc.returncode == 0, f"native exit {proc.returncode}: "
                        +proc.stderr.decode("utf-8",errors="replace"))
                actual_out = dict(line.split("=",1) for line in out.splitlines())
                valid = projection(local,remote,foreign)
                expected_exact = valid
                expected_packet = valid
                if (kind != "integer" and side in ("remote","local")) or side == "old-shape":
                    expected_exact = expected_packet = "nullopt"
                elif kind != "integer" and multi:
                    expected_packet = "nullopt"
                want = {"EXACT":expected_exact,"FILE_UNSEALED":expected_exact,
                        "FILE_PACKET":expected_packet,"TXN_FILE":expected_packet,
                        "SCOPE_FENCE":"1","CLOSED_FIXTURE":"1"}
                require(len(out.splitlines()) == len(want) and actual_out == want,
                        f"unexpected projection: {actual_out!r}; expected {want!r}")
                print(f"PASS {label} actual {kind}: {actual_out}",flush=True)
            except (AssertionError, subprocess.TimeoutExpired, UnicodeDecodeError, ValueError) as error:
                failures.append(label)
                print(f"FAIL {label}: {error}",flush=True)
            finally:
                require(raw(db) == before and raw(seed) == seed_before, "fixture raw fileset changed")
        require(not failures, "round guard failed: "+", ".join(failures))
        print(f"{len(cases)}/{len(cases)} actual storage/packet/txn fixtures; seed/input bytes and sidecars unchanged",
              flush=True)


if __name__ == "__main__":
    main()
