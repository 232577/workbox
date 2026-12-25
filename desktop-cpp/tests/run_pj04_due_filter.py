"""Actual Python main 5c4e due-date query oracle and anonymous native PJ04 runner."""
from __future__ import annotations
import argparse,datetime as dt,hashlib,json,os,sqlite3,subprocess,sys,tempfile
from contextlib import closing
from pathlib import Path
if not __debug__:
 raise RuntimeError("PJ04 exact source and fixture assertions must remain enabled")
sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from workbox.desktop.desktop_service import DesktopService
from workbox.projects.database import STATUSES
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def checkpoint_fixture(dbpath):
 # sqlite3.Connection's context manager ends a transaction, not its handle.
 # Close the actual cursor and connection on success or any SQL/check failure.
 with closing(sqlite3.connect(dbpath)) as connection:
  with closing(connection.execute('PRAGMA wal_checkpoint(TRUNCATE)')) as cursor:
   result=cursor.fetchall()
   if result!=[(0,0,0)]:raise RuntimeError(f'Anonymous WAL checkpoint did not truncate: {result}')
def create(frozen):
 frozen.mkdir(parents=True,exist_ok=False);dbpath=frozen/'pj04-anonymous.db';service=DesktopService(dbpath)
 today=dt.date.today(); day=lambda offset:(today+dt.timedelta(days=offset)).isoformat()
 # Explicit synthetic rows; use actual Python schema/real query, not a rewritten oracle.
 rows=[
 (1,'匿名截止-昨日',1,'待开发',0,day(-1),'共同备注',False),
 (2,'匿名截止-今天',1,'开发中',1,day(0),'共同备注',False),
 (3,'匿名截止-第六日',1,'待交付',0,day(6),'',False),
 (4,'匿名截止-第七日',1,'待开发',0,day(7),'',False),
 (5,'匿名截止-NULL',1,'待开发',0,None,'',False),
 (6,'匿名截止-已交付',1,'已交付',0,day(0),'',False),
 (7,'匿名截止-归档今天',1,'开发中',0,day(0),'',True),
 (8,'匿名截止-归档已交',1,'已交付',0,day(0),'',True),
 (9,'匿名截止-空字符串',2,'待开发',0,'','',False),
 (10,'匿名截止-二批今天',2,'待交付',1,day(0),'共同备注',False),
 (11,'匿名截止-已删除',2,'待开发',0,day(0),'',False),
 (12,'匿名截止-已合并',1,'待开发',0,day(0),'',False),
 (13,'匿名截止-阻塞今天',2,'开发中',0,day(0),'',False),
 (14,'匿名截止-无详情',2,'待交付',0,None,'',False),
 (15,'匿名截止-跨年界限',2,'待开发',0,'2027-01-05','',False),
 (16,'匿名截止-跨年外',2,'待开发',0,'2027-01-06','',False),
 ]
 with service.db.connect() as c:
  c.executemany("INSERT INTO batches(id,name) VALUES (?,?)",[(1,'匿名期限A批'),(2,'匿名期限B批')])
  c.executemany("INSERT INTO messages(id,batch_id,raw_text) VALUES (?,?,?)",[(1,1,'匿名期限消息A'),(2,2,'匿名期限消息B')])
  c.executemany("INSERT INTO projects(id,message_id,batch_id,name,status,urgent,created_at) VALUES (?,?,?,?,?,?,?)",[(i,b,b,n,st,u,day(0)+'T00:00:00Z') for i,n,b,st,u,d,note,a in rows])
  c.executemany("INSERT INTO project_details(project_id,notes,due_date,archived_at) VALUES(?,?,?,?)",[(i,note,d,day(0)+'T00:00:00Z' if a else None) for i,n,b,st,u,d,note,a in rows if i!=14])
  c.execute("INSERT INTO project_deletions(project_id) VALUES(11)")
  c.execute("INSERT INTO project_merges(source_id,target_id,operation_id,snapshot_json) VALUES(12,1,'anonymous-pj04-merge','{}')")
  c.execute("INSERT INTO project_change_blocks VALUES(13,'anonymous-pj04-block','匿名恢复待核对')")
  c.execute("INSERT INTO intake_receipts(id,fingerprint,raw_text,candidates,state,batch_name,project_ids,batch_id,created_at) VALUES(17,'anonymous-pj04-receipt','匿名回执','[]','committed','匿名回执','[1,2,3,10,11,12]',1,?)",(day(0)+'T00:00:00Z',))
  c.execute("INSERT INTO project_types(id,name,normalized_name) VALUES(100,'匿名类型甲','匿名类型甲')")
  c.execute("INSERT INTO project_type_links(project_id,type_id) VALUES(2,100)")
 cases={
 'all':{},'overdue':{'due_filter':'overdue'},'today':{'due_filter':'today'},'week':{'due_filter':'week'},'unscheduled':{'due_filter':'unscheduled'},
 'today_dev':{'due_filter':'today','status':'开发中'},'today_search':{'due_filter':'today','query':'共同备注'},
 'archive_today':{'due_filter':'today','archived':True},'archive_all':{'archived':True},
 'receipt_week':{'due_filter':'week','batch_key':'receipt:17'},'added_today_due':{'due_filter':'today','added_on':today.isoformat()},
 'fixed_cross_year':{'due_filter':'week','today':dt.date(2026,12,30)},
 }
 out={}
 for name,kwargs in cases.items():
  args=dict(kwargs);args.setdefault('today',today)
  snap=service.project_workbench_snapshot(**args)
  out[name]={'ids':[v['id'] for v in snap['projects']], 'names':[v['name'] for v in snap['projects']],
             'counts':{s:snap['status_counts'].get(s,0) for s in STATUSES},'total':snap['total_count']}
 # Creation-batch totals are C++ original column semantics, independent of due/selected receipts.
 all_rows=service.db.list_projects(archived=None)
 totals={}
 for v in all_rows:totals[str(v['batch_id'])]=totals.get(str(v['batch_id']),0)+1
 # Python batch index alone independently derives old receipt count (all filtered views share it).
 receipt=[v for v in service.project_workbench_snapshot(today=today)['batch_options'] if v['key']=='receipt:17']
 assert len(receipt)==1
 reference={'today':today.isoformat(),'cases':out,'creation_batch_totals':totals,'project_batch':{str(i):b for i,n,b,st,u,d,note,a in rows},
 'project_names':{str(i):n for i,n,b,st,u,d,note,a in rows},'receipt_total':receipt[0]['total_count'],
 'python_type_due_fixture_only': [x['id'] for x in service.project_workbench_snapshot(today=today,due_filter='today',type_id=100)['projects']]}
 assert 9 in out['overdue']['ids'] and 9 not in out['unscheduled']['ids'] and 5 in out['unscheduled']['ids'] and 14 in out['unscheduled']['ids']
 assert 2 in out['week']['ids'] and 3 in out['week']['ids'] and 4 not in out['week']['ids']
 assert 6 not in out['today']['ids'] and 8 not in out['archive_today']['ids'] and out['receipt_week']['ids']
 assert all(11 not in v['ids'] and 12 not in v['ids'] for v in out.values())
 # Finish actual writer and freeze only the safe anonymous database file.
 checkpoint_fixture(dbpath)
 reference['fixture_sha256']=sha(dbpath)
 (frozen/'oracle.json').write_text(json.dumps(reference,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
 print('actual Python exact due oracle',json.dumps(out,ensure_ascii=False),flush=True)
def main():
 ap=argparse.ArgumentParser();ap.add_argument('--prepare',type=Path);ap.add_argument('--frozen',type=Path);ap.add_argument('--ui',type=Path);ap.add_argument('--store',type=Path);a=ap.parse_args()
 if a.prepare:create(a.prepare.resolve());return
 if not a.ui:raise ValueError('actual Qt window target required')
 with tempfile.TemporaryDirectory(prefix='workbox-pj04-') as tmp:
  frozen=a.frozen.resolve() if a.frozen else Path(tmp)/'frozen'
  if not a.frozen:create(frozen)
  db=frozen/'pj04-anonymous.db';o=frozen/'oracle.json';expected=json.loads(o.read_text(encoding='utf8'))
  assert expected['fixture_sha256']==sha(db) and expected['today']==dt.date.today().isoformat()
  env=dict(os.environ,QT_QPA_PLATFORM=os.environ.get('QT_QPA_PLATFORM','offscreen'))
  for exe in (a.store,a.ui):
   if not exe:continue
   result=subprocess.run([str(exe.resolve()),str(db),str(o)],env=env,cwd=tmp,timeout=150)
   assert sha(db)==expected['fixture_sha256'],'anonymous source database changed'
   if result.returncode:raise SystemExit(result.returncode)
  print('PJ04 exact Python fixture and source digest unchanged:',expected['fixture_sha256'])
  if not a.frozen:
   # Only the runner's own temporary fixture: verify the OS releases all DB
   # handles after both native processes and the exact original-byte checks.
   renamed=db.with_name('pj04-cleanup-proof.db')
   assert not renamed.exists()
   db.rename(renamed)
   assert not db.exists() and sha(renamed)==expected['fixture_sha256']
   renamed.unlink()
   assert not renamed.exists()
   print('PJ04 private fixture rename, exact digest and removal verified')
if __name__=='__main__':main()
