"""Current desktop contract: hydrate only matching projects, not two full copies."""
import sqlite3
from workbox.desktop.desktop_service import DesktopService


def test_narrow_hydration_and_same_text_fresh_read(tmp_path,monkeypatch):
    s=DesktopService(tmp_path/'case.db')
    s.db.create_capture('匿名','batch short',[(f'Project-{i:05d}',False) for i in range(240)])
    spy=[]; original=s.db.list_projects
    def measured(*a,**kw):
        rows=original(*a,**kw);spy.append(len(rows));return rows
    monkeypatch.setattr(s.db,'list_projects',measured)
    query='Project-00134'
    snap=s.project_workbench_snapshot(query=query)
    assert [row['id'] for row in snap['projects']]==[135]
    assert spy==[1], 'full rows hydrated: '+str(spy)
    # This is an ordinary SQLite read: a subsequent call to the same text sees commits.
    with s.db.connect() as con:
        con.execute("INSERT INTO project_details(project_id,notes) VALUES (?,?)",(1,query))
    spy.clear()
    assert [r['id'] for r in s.project_workbench_snapshot(query)['projects']]==[135,1]
    assert spy==[2]


def test_union_not_intersection_keeps_displayed_sql_order_and_global_facets(tmp_path):
    s=DesktopService(tmp_path/'case.db')
    s.db.create_capture('匿名一','one',[('identical',False)])
    s.db.create_capture('匿名二','one',[('identical',False)])
    s.db.create_capture('匿名','two',[('notes hit',False),('not in marker',False)])
    with s.db.connect() as c:
        c.execute("INSERT INTO project_details(project_id,notes,due_date) VALUES (3, 'batch:1', '2027-02-01')")
        c.execute("INSERT INTO project_name_aliases(project_id,name,normalized_name,operation_id) VALUES (3,'old alias','oldalias','fixture')")
    all_=s.project_workbench_snapshot()
    hits=s.project_workbench_snapshot('BaTcH:1')
    assert [r['id'] for r in hits['projects']]==[3,2,1]
    assert hits['projects'][0]['name_aliases']==['old alias']
    assert s.project_workbench_snapshot('old alias')['projects']==[]
    assert hits['total_count']==3 and hits['status_counts']['待开发']==3
    assert hits['added_date_choices']==all_['added_date_choices'] and hits['batch_options']==all_['batch_options']
    assert [r['id'] for r in s.project_workbench_snapshot('BaTcH:1',batch_key='batch:2')['projects']]==[3]
    assert len(s.project_workbench_snapshot('identical')['projects'])==2


def test_bound_marker_fallback_exact_and_unrelated_error_not_suppressed(tmp_path,monkeypatch):
    s=DesktopService(tmp_path/'case.db')
    s.db.create_capture('first','one',[('a',False),('b',True)])
    s.db.create_capture('second','two',[('batch:1',False),('unmatched',False)])
    expected=s.project_workbench_snapshot('batch:1')
    raw=s.db.list_projects
    errors=['no such table: json_each','anonymous unrelated error']
    def old_sqlite(*a,**kw):
        if kw.get('_matching_marker_ids'):
            raise sqlite3.OperationalError(errors.pop(0))
        return raw(*a,**kw)
    monkeypatch.setattr(s.db,'list_projects',old_sqlite)
    assert s.project_workbench_snapshot('batch:1')==expected
    import pytest
    with pytest.raises(sqlite3.OperationalError,match='anonymous unrelated error'):
        s.project_workbench_snapshot('batch:1')


def test_nonempty_query_pins_snapshot_before_concurrent_metadata_write(tmp_path,monkeypatch):
    from workbox.projects import project_batches
    s=DesktopService(tmp_path/'case.db')
    s.db.create_capture('first','one',[('alpha',False)])
    read=project_batches.read_project_batch_index
    def late_marker(conn):
        with s.db.connect() as writer:
            writer.execute("""INSERT INTO intake_receipts(fingerprint,raw_text,candidates,state,batch_name,project_ids)
                            VALUES ('anon-1','anonymous','[]','committed','anon','[1]')""")
        return read(conn)
    monkeypatch.setattr(project_batches,'read_project_batch_index',late_marker)
    assert s.project_workbench_snapshot('receipt:1')['projects']==[]
    monkeypatch.setattr(project_batches,'read_project_batch_index',read)
    assert [p['id'] for p in s.project_workbench_snapshot('receipt:1')['projects']]==[1]
