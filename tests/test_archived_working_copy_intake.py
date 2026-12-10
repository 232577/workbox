from pathlib import Path
import os

import pytest

from workbox.desktop.desktop_service import DesktopService


def intake(tmp_path, streams=False):
    service = DesktopService(tmp_path / 'data' / 'workbox.db')
    source = tmp_path / 'Anonymous.docx'
    source.write_bytes(b'anonymous word fixture')
    if streams:
        Path(str(source) + ':metadata').write_bytes(b'fixture stream')
    first = service.receive_path(source)['file']
    return service, source, first


def snapshot(service, pid):
    with service.db.connect() as connection:
        return (
            dict(service.db.get_project(pid)),
            [tuple(row) for row in connection.execute('SELECT * FROM project_delivery_archives')],
            service.db.delivery_events_for_project(pid),
        )


def test_redrop_cleaned_working_copy_reuses_delivered_record(tmp_path):
    service, source, first = intake(tmp_path)
    pid = first['project_id']
    archive = Path(service.confirm_delivery(pid, confirmed=True)['archive']['path']) / source.name
    working = Path(first['path'])
    assert archive.read_bytes() == source.read_bytes()
    assert not working.exists()
    before = snapshot(service, pid)
    for unused in range(2):
        result = service.receive_path(source)
        assert result['duplicate'] and result['file']['id'] == first['id']
        assert working.read_bytes() == archive.read_bytes() == source.read_bytes()
        assert snapshot(service, pid) == before
    source.write_bytes(b'a genuinely new revision')
    changed = service.receive_path(source)
    assert not changed['duplicate'] and changed['file']['id'] != first['id']
    assert archive.read_bytes() != working.read_bytes() == source.read_bytes()


@pytest.mark.parametrize('evidence', ['unarchived', 'missing', 'corrupt', 'voided'])
def test_missing_working_file_rejects_unproven_archive(tmp_path, evidence):
    service, source, first = intake(tmp_path)
    pid = first['project_id']
    working = Path(first['path'])
    if evidence != 'unarchived':
        delivery = service.confirm_delivery(pid, confirmed=True)
        archived = Path(delivery['archive']['path']) / source.name
        if evidence == 'missing':
            archived.unlink()
        elif evidence == 'corrupt':
            archived.write_bytes(b'corrupt'.ljust(len(source.read_bytes()), b'!'))
        else:
            service.db.void_delivery_events([delivery['event_id']], confirmed=True)
    if evidence == 'unarchived':
        working.unlink()
    assert not working.exists()
    before = service.db.get_project(pid)
    with pytest.raises(ValueError):
        service.receive_path(source)
    assert not working.exists()
    assert service.db.get_project(pid) == before
    with service.db.connect() as con:
        assert [r[0] for r in con.execute('SELECT id FROM work_files')] == [first['id']]


@pytest.mark.skipif(os.name != 'nt', reason='Windows named data streams')
@pytest.mark.parametrize('bad_stream', [None, 'source', 'archive'])
def test_named_streams_are_preserved_and_required(tmp_path, bad_stream):
    service, source, first = intake(tmp_path, streams=True)
    pid = first['project_id']
    archived = Path(service.confirm_delivery(pid, confirmed=True)['archive']['path']) / source.name
    working = Path(first['path'])
    working.unlink()
    before = snapshot(service, pid)
    if bad_stream:
        target = source if bad_stream == 'source' else archived
        Path(str(target) + ':metadata').write_bytes(b'changed stream')
        with pytest.raises(ValueError):
            service.receive_path(source)
        assert not working.exists()
    else:
        restored = service.receive_path(source)
        assert restored['file']['id'] == first['id'] and restored['duplicate']
        assert Path(str(working) + ':metadata').read_bytes() == b'fixture stream'
    assert snapshot(service, pid) == before


def test_existing_unregistered_replacement_is_not_overwritten(tmp_path):
    service, source, first = intake(tmp_path)
    pid = first['project_id']
    archived = Path(service.confirm_delivery(pid, confirmed=True)['archive']['path']) / source.name
    working = Path(first['path'])
    working.write_bytes(b'unregistered replacement')
    before = snapshot(service, pid)
    with pytest.raises((ValueError, RuntimeError)):
        service.receive_path(source)
    assert working.read_bytes() == b'unregistered replacement'
    assert archived.read_bytes() == source.read_bytes()
    assert snapshot(service, pid) == before


def test_failed_intake_log_rolls_back_only_restored_copy(tmp_path, monkeypatch):
    service, source, first = intake(tmp_path)
    pid = first['project_id']
    archived = Path(service.confirm_delivery(pid, confirmed=True)['archive']['path']) / source.name
    working = Path(first['path'])
    assert not working.exists()
    before = snapshot(service, pid)

    def fail_log(*args, **kwargs):
        assert working.is_file()
        raise RuntimeError('synthetic intake log failure')

    monkeypatch.setattr(service.workspaces.intake_log, 'append', fail_log)
    with pytest.raises(RuntimeError, match='synthetic intake log failure'):
        service.receive_path(source)
    assert not working.exists()
    assert archived.read_bytes() == source.read_bytes() == b'anonymous word fixture'
    assert snapshot(service, pid) == before
