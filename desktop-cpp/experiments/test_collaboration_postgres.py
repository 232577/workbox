"""Native HTTP replay against a real, disposable PostgreSQL store on Windows."""
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory

from test_collaboration_http import run


def command(*args, **kwargs):
    return subprocess.run([str(arg) for arg in args], check=True, **kwargs)


def trial(binary: Path, native_test: Path):
    binary = binary.resolve(strict=True)
    assert all((binary / f'{name}.exe').is_file() for name in ('initdb','pg_ctl','psql'))
    with TemporaryDirectory(prefix='wb-native-pg-') as folder:
        root = Path(folder).resolve()
        data = root / 'pgdata'
        password_file = root / 'seed-password'
        password = secrets.token_hex(24)
        password_file.write_text(password, encoding='ascii')
        command(binary/'initdb.exe', '-D', data, '--username', 'wb_native',
                '--auth=scram-sha-256', '--encoding=UTF8', '--no-locale', '--pwfile', password_file,
                timeout=50, capture_output=True)
        password_file.unlink()
        with socket.socket() as socket_probe:
            socket_probe.bind(('127.0.0.1',0))
            port = socket_probe.getsockname()[1]
        environment = {name:value for name,value in os.environ.items() if not name.upper().startswith('PG')}
        environment.update(PGPASSWORD=password, PGCONNECT_TIMEOUT='4', PGCLIENTENCODING='UTF8')

        def sql(query):
            return command(binary/'psql.exe', '-X', '-v', 'ON_ERROR_STOP=1', '-Atq',
                           '-h','127.0.0.1','-p',port,'-U','wb_native','-d','postgres','-c',query,
                           env=environment, timeout=8,capture_output=True,text=True).stdout.strip()

        try:
            with (root/'pg-start.log').open('wb') as output:
                command(binary/'pg_ctl.exe', '-D', data, '-l', root/'postgres.log',
                        '-o', f'-h 127.0.0.1 -p {port}', '-w','-t','12','start',
                        stdout=output,stderr=subprocess.STDOUT,timeout=24)
            sql("""CREATE TABLE request_receipt(
                request_id uuid PRIMARY KEY, project_id uuid NOT NULL,
                expected_revision bigint NOT NULL, digest text NOT NULL,
                event_id bigint GENERATED ALWAYS AS IDENTITY (START WITH 99) UNIQUE
            )""")

            def persist(item):
                # Static SQL only: the bearer and payload are verified anonymous fixtures.
                assert item == {'request':'00000000-0000-0000-0000-000000000001',
                                'project':'00000000-0000-0000-0000-000000000002',
                                'revision':4,'digest':'a'*64}
                sql("""INSERT INTO request_receipt(request_id,project_id,expected_revision,digest)
                       VALUES ('00000000-0000-0000-0000-000000000001',
                               '00000000-0000-0000-0000-000000000002',4,repeat('a',64))
                       ON CONFLICT(request_id) DO NOTHING""")
                assert sql("SELECT count(*) || ':' || min(event_id) FROM request_receipt") == "1:99"

            run(native_test.resolve(strict=True), persist=persist)
            assert sql("SELECT count(*) || ':' || min(event_id) FROM request_receipt") == "1:99"
            print('Real PostgreSQL native restart replay persisted exactly one event.')
        finally:
            if (data/'postmaster.pid').exists():
                with (root/'pg-stop.log').open('wb') as output:
                    command(binary/'pg_ctl.exe', '-D', data, '-w','-t','12','stop','-m','fast',
                            stdout=output,stderr=subprocess.STDOUT,timeout=20)
            assert not (data/'postmaster.pid').exists()


if __name__ == '__main__':
    trial(Path(sys.argv[1]), Path(sys.argv[2]))
