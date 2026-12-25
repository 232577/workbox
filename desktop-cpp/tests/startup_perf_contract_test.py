"""Pure parser and exact anonymous fixture checks; never launches a process or browser."""
import json
from pathlib import Path
import sqlite3
import unittest
from contextlib import closing

import startup_perf_fixture_driver as d

REPO = Path(__file__).resolve().parents[2]

def records(mode="board", rows=100):
    events={name:i*100 for i,name in enumerate(d.EVENTS)}
    if mode=="list":
        events["board_begin"]=events["board_done"]=None
    ids=[1,3,4] if mode=="board" else [1]
    statuses=[(rows+3-i)//4 for i in range(4)]
    frame={"kind":"frame","schema":2,"rows":rows,"mode":mode,
           "completed_paint_ids":ids[:],"child_ns":events["frame_ready"]}
    interaction={"kind":"interaction","schema":2,"rows":rows,"mode":mode,
                 "selected_id":1,"child_ns":events["input_verified"]}
    result={"kind":"result","schema":2,"rows":rows,"mode":mode,"db_sha256":"a"*64,"selected_id":1,
            "qt_version":"6.8.3","sqlite_version":"3.49.1","events_ns":events,
            "completed_paint_ids":ids[:],"gesture":"qt-double-click" if mode=="board" else "qt-click",
            "memory":{"working_set_bytes":100,"peak_working_set_bytes":120,"private_commit_bytes":150},
            "projection":{"table_ids":rows,"status_counts":statuses,
                          "board_ids":rows if mode=="board" else None,
                          "lane_counts":[statuses[0]+statuses[1],statuses[2],statuses[3]] if mode=="board" else None},
            "runtime_paths":{name:"C:/anonymous/runtime/"+name for name in d.REQUIRED_RUNTIME}}
    return frame,interaction,result

def lines(*records):
    return [json.dumps(x,separators=(",",":"),ensure_ascii=True).encode()+b"\n" for x in records]

class Contract(unittest.TestCase):
    def validate(self,f,i,r,times=(3000,4000,5000),mode="board",rows=100):
        return d.validate_records(lines(f,i,r),times,rows=rows,mode=mode,db_hash="a"*64)

    def test_board_and_list_distinct_event_profiles(self):
        for mode in d.KINDS:
            out=self.validate(*records(mode),mode=mode)
            self.assertEqual(out["frame_parent_ns"],3000)
            self.assertEqual(out["interaction_parent_ns"],4000)
            self.assertEqual(out["completion_marker_parent_ns"],5000)
            self.assertEqual(out["input_latency_child_ns"],100)
            for absent in ("T3_safety_shell","T7_engine","T8_authoritative_site","T9_idle_stable"):
                self.assertIsNone(out["T0_to_T9"][absent])

    def test_missing_extra_and_duplicate_markers(self):
        encoded=lines(*records())
        for bad in (encoded[:1],encoded[:2],encoded[::-1],encoded+[b"{}\n"],
                    [b'{"kind":"frame","kind":"frame"}\n',*encoded[1:]]):
            with self.assertRaises(d.Rejected):
                d.validate_records(bad,(3000,4000,5000),rows=100,mode="board",db_hash="a"*64)

    def test_frame_context_and_run_identity(self):
        for key,val in (("rows",99),("schema",True),("mode","list"),("child_ns",123)):
            f,i,r=records();f[key]=val
            with self.assertRaises(d.Rejected): self.validate(f,i,r)
        for key,val in (("db_sha256","b"*64),("selected_id",0),("selected_id",101),("qt_version","6.8.2")):
            f,i,r=records();r[key]=val
            with self.assertRaises(d.Rejected): self.validate(f,i,r)
        f,i,r=records();i["selected_id"]=2
        with self.assertRaises(d.Rejected): self.validate(f,i,r)

    def test_timing_order_and_missing_fields(self):
        for key,val in (("frame_ready",False),("input_verified",-1),("input_verified",None),
                        ("main_entered",1),("database_ready",99999),("board_done",None),
                        ("row_paint_completed",None),("row_paint_completed",99999)):
            f,i,r=records();r["events_ns"][key]=val
            with self.assertRaises(d.Rejected): self.validate(f,i,r)
        f,i,r=records();del r["events_ns"]["input_dispatch"]
        with self.assertRaises(d.Rejected): self.validate(f,i,r)
        f,i,r=records("list");r["events_ns"]["board_begin"]=1000
        with self.assertRaises(d.Rejected): self.validate(f,i,r,mode="list")

    def test_real_paint_identity_contract_rejects_empty_and_layout_only_markers(self):
        # This is the parser-side negative case; the native paint-contract-only
        # executable test separately drives real empty paint + layout + repaint.
        for bad in ([],[1,3],[0,3,4],[1,1,4],[1,4,3],[False,3,4]):
            f,i,r=records();f["completed_paint_ids"]=bad;r["completed_paint_ids"]=bad
            with self.assertRaises(d.Rejected): self.validate(f,i,r)
        f,i,r=records();f["completed_paint_ids"]=[1,7,4]
        with self.assertRaises(d.Rejected): self.validate(f,i,r)
        f,i,r=records();f["completed_paint_ids"]=[5,3,4];r["completed_paint_ids"]=[5,3,4]
        with self.assertRaises(d.Rejected): self.validate(f,i,r)

    def test_view_count_and_actual_gesture_must_match_mode(self):
        for mode,wrong in (("list",[1,3,4]),("board",[1])):
            f,i,r=records(mode);f["completed_paint_ids"]=wrong
            with self.assertRaises(d.Rejected): self.validate(f,i,r,mode=mode)
            f,i,r=records(mode);r["completed_paint_ids"]=wrong
            with self.assertRaises(d.Rejected): self.validate(f,i,r,mode=mode)
            f,i,r=records(mode);r["gesture"]="unknown"
            with self.assertRaises(d.Rejected): self.validate(f,i,r,mode=mode)

    def test_same_mode_is_stable_but_cross_mode_never_paired(self):
        chosen={}
        d.remember_selection(chosen,"list",595,700)
        d.remember_selection(chosen,"board",357,700)
        d.remember_selection(chosen,"list",595,700)
        with self.assertRaises(d.Rejected): d.remember_selection(chosen,"list",357,700)
        self.assertEqual(chosen,{"list":595,"board":357})
        policy=d.comparison_policy(chosen)
        self.assertFalse(policy["same_target"])
        self.assertFalse(policy["cross_mode_delta_allowed"])
        policy=d.comparison_policy({"list":85,"board":85})
        self.assertTrue(policy["same_target"])
        self.assertFalse(policy["cross_mode_delta_allowed"])
        self.assertFalse(d.comparison_policy({"list":1})["cross_mode_delta_allowed"])

    def test_full_projection_untimed_and_wrong_counts_reject_sample(self):
        for rows in d.SCALES:
            f,i,r=records("board",rows)
            self.validate(f,i,r,rows=rows)
            for key,bad in (("table_ids",rows-1),("board_ids",rows+1),
                            ("status_counts",[rows,0,0,0]),("lane_counts",[rows,0,0])):
                f,i,r=records("board",rows);r["projection"][key]=bad
                with self.assertRaises(d.Rejected): self.validate(f,i,r,rows=rows)
        f,i,r=records("list");r["projection"]["board_ids"]=100
        with self.assertRaises(d.Rejected):self.validate(f,i,r,mode="list")

    def test_runtime_module_lock_and_loaded_path_identity(self):
        from unittest.mock import patch
        f,i,r=records()
        modules={name:{"path":path,"sha256":"b"*64} for name,path in r["runtime_paths"].items()}
        self.validate(f,i,r)
        with patch.object(d,"plain_path",side_effect=lambda path,kind:path),patch.object(d,"file_hash",return_value="b"*64):
            d.check_runtime_lock(modules,r["runtime_paths"])
            wrong=dict(r["runtime_paths"]);wrong["qoffscreen.dll"]="C:/other/qoffscreen.dll"
            with self.assertRaises(d.Rejected):d.check_runtime_lock(modules,wrong)
            wrong=dict(r["runtime_paths"]);wrong["qt6extra.dll"]="C:/other/qt6extra.dll"
            with self.assertRaises(d.Rejected):d.check_runtime_lock(modules,wrong)
        with patch.object(d,"plain_path",side_effect=lambda path,kind:path),patch.object(d,"file_hash",return_value="c"*64):
            with self.assertRaises(d.Rejected):d.check_runtime_lock(modules)
        for bad in ("../qoffscreen.dll","\\server\\qoffscreen.dll","C:/runtime/qoffscreen.dll:ads","C:/runtime/other.dll"):
            f,i,r=records();r["runtime_paths"]["qoffscreen.dll"]=bad
            with self.assertRaises(d.Rejected): self.validate(f,i,r)
        f,i,r=records();del r["runtime_paths"]["qoffscreen.dll"]
        with self.assertRaises(d.Rejected): self.validate(f,i,r)

    def test_technical_stderr_bound(self):
        import io
        data=b"x"*(d.MAX_STDERR+1234)
        retain=bytearray()
        self.assertEqual(d.drain_technical_stderr(io.BytesIO(data),retain),len(data))
        self.assertEqual(retain,data[:d.MAX_STDERR])

    def test_runtime_lock_single_bounded_read_and_hash(self):
        import io,hashlib
        from unittest.mock import patch,Mock
        _,_,r=records()
        modules={name:{"path":path,"sha256":"b"*64} for name,path in r["runtime_paths"].items()}
        raw=json.dumps({"schema":1,"modules":modules},separators=(",",":")).encode()
        class OneRead(io.BytesIO):
            reads=0
            def read(self,limit):
                self.reads+=1
                if self.reads!=1 or limit!=d.MAX_LINE+1:raise RuntimeError("lock read changed")
                return super().read(limit)
        stream=OneRead(raw)
        path=Mock();path.open.return_value=stream
        with patch.object(d,"plain_path",return_value=path),patch.object(d,"file_hash",side_effect=RuntimeError("must not reread lock")),patch.object(d,"check_runtime_lock") as check_lock:
            self.assertEqual(d.read_runtime_lock(Path("lock"),hashlib.sha256(raw).hexdigest()),modules)
            self.assertEqual(path.open.call_count,1)
            self.assertEqual(stream.reads,1)
            check_lock.assert_called_once_with(modules)
        for bad in (raw+b" ",b"x"*(d.MAX_LINE+1)):
            p=Mock();p.open.return_value=OneRead(bad)
            with patch.object(d,"plain_path",return_value=p),patch.object(d,"check_runtime_lock") as check_lock:
                with self.assertRaises(d.Rejected):d.read_runtime_lock(Path("lock"),hashlib.sha256(raw).hexdigest())
                check_lock.assert_not_called()

    def test_bounded_extra_stdout_is_drained_but_never_accepted(self):
        import io
        stream=io.BytesIO(b"one\n"+b"x"*(d.MAX_LINE*2)+b"\n"+b"two\n")
        out=[];times=[];fail=set()
        d.drain_markers(stream,1,lambda:1,out,times,fail)
        self.assertEqual(out,[b"one\n"])
        self.assertEqual(times,[1])
        self.assertEqual(fail,{"oversized/extra marker"})
        self.assertEqual(stream.tell(),len(stream.getvalue()))

    def test_paint_contract_has_actual_module_identity_and_three_required_checks(self):
        _,_,r=records()
        proof={"kind":"paint-contract","schema":2,"empty_paint_rejected":True,"layout_only_rejected":True,
               "completed_visible_row":1,"qt_version":"6.8.3","sqlite_version":"3.49.1","runtime_paths":r["runtime_paths"]}
        encoded=lambda p:json.dumps(p).encode()
        self.assertEqual(d.validate_paint_contract(encoded(proof)),proof)
        for field,val in (("empty_paint_rejected",False),("layout_only_rejected",False),
                          ("completed_visible_row",2),("schema",1),("runtime_paths",{})):
            with self.assertRaises(d.Rejected):d.validate_paint_contract(encoded({**proof,field:val}))

    def test_invalid_parent_chronology_and_memory(self):
        for ts in ((10,20,30),(4000,3000,5000),(True,4000,5000),(-1,5000,6000),(3000,4000,3500)):
            with self.assertRaises(d.Rejected): self.validate(*records(),times=ts)
        for key,val in (("working_set_bytes",0),("peak_working_set_bytes",99),("private_commit_bytes",False)):
            f,i,r=records();r["memory"][key]=val
            with self.assertRaises(d.Rejected): self.validate(f,i,r)

    def test_bad_json_and_unbounded_marker(self):
        for bad in (b"\xf0",b'{"x":NaN}',b'[]',b' '*(d.MAX_LINE+1),b'{"a":1,"a":2}'):
            with self.assertRaises(d.Rejected): d.json_object(bad)

class Determinism(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.schemas=d.read_schema(REPO)

    def test_exact_schema_source_identity_rejects_changes(self):
        with self.assertRaises(d.Rejected): d.schema_objects((b"SCHEMA=''",b"EXTENSIONS=''"))

    def test_all_scales_and_repeated_fixture_determinism(self):
        for rows in d.SCALES:
            hashes=[]
            for _ in range(2):
                with closing(sqlite3.connect(":memory:")) as conn:
                    hashes.append(d.seed(conn,self.schemas,rows))
                    self.assertEqual(conn.execute("SELECT count(*) FROM projects").fetchone()[0],rows+3)
                    self.assertEqual(conn.execute("SELECT count(*) FROM project_merges").fetchone()[0],1)
                    self.assertEqual(conn.execute("SELECT count(*) FROM project_deletions").fetchone()[0],1)
                    self.assertEqual(conn.execute("SELECT count(*) FROM project_details WHERE archived_at IS NOT NULL").fetchone()[0],1)
                    self.assertEqual(conn.execute("SELECT count(DISTINCT status) FROM projects").fetchone()[0],4)
                    self.assertEqual(conn.execute("PRAGMA foreign_key_check").fetchone(),None)
                    self.assertEqual(conn.execute("SELECT count(*) FROM original_site_bindings WHERE account_username!='p0-anonymous'").fetchone()[0],0)
            self.assertEqual(hashes[0],hashes[1])

    def test_bad_scale_and_existing_database_fail_closed(self):
        with closing(sqlite3.connect(":memory:")) as conn:
            with self.assertRaises(d.Rejected): d.seed(conn,self.schemas,99)
            conn.execute("CREATE TABLE occupied(id INTEGER)")
            with self.assertRaises(d.Rejected): d.seed(conn,self.schemas,100)

if __name__=="__main__":
    unittest.main()
