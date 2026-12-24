"""Actual Windows-only registered owner contract. No mocks, no production paths.

Provision only a new, compile-time-bound direct child of the hosted RUNNER_TEMP.
The app may never set an existing ACL. Failure to provision exact security or
exercise an expected native negative case is a failing test, not a skip.
"""
import ctypes
from ctypes import wintypes as W
from contextlib import closing
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
from time import monotonic, sleep
from uuid import uuid4

if os.name != "nt":
    raise RuntimeError("Windows NTFS actual owner contract; cannot run on another OS.")
from create_fixture import create_fixture

kernel = ctypes.WinDLL("kernel32", use_last_error=True)
advapi = ctypes.WinDLL("advapi32", use_last_error=True)
PVOID = ctypes.c_void_p
INVALID = ctypes.c_void_p(-1).value
READ, WRITE, READ_CONTROL, DELETE = 0x80000000, 0x40000000, 0x00020000, 0x00010000
SHARE_READ, SHARE_WRITE, SHARE_DELETE = 1, 2, 4
OPEN_EXISTING, CREATE_NEW = 3, 1
REPARSE, BACKUP, NORMAL = 0x00200000, 0x02000000, 0x80

class SA(ctypes.Structure):
    _fields_ = [("nLength", W.DWORD), ("lpSecurityDescriptor", PVOID), ("bInheritHandle", W.BOOL)]
class SID_AND_ATTRIBUTES(ctypes.Structure):
    _fields_ = [("Sid", PVOID), ("Attributes", W.DWORD)]
class FILE_ID_INFO(ctypes.Structure):
    _fields_ = [("VolumeSerialNumber", ctypes.c_ulonglong), ("Identifier", ctypes.c_ubyte * 16)]

def declare(dll, name, args, result):
    fn = getattr(dll, name)
    fn.argtypes, fn.restype = args, result
    return fn

GetCurrentProcess = declare(kernel,"GetCurrentProcess",[],W.HANDLE)
CloseHandle = declare(kernel,"CloseHandle",[W.HANDLE],W.BOOL)
LocalFree = declare(kernel,"LocalFree",[PVOID],PVOID)
CreateFile = declare(kernel,"CreateFileW",[W.LPCWSTR,W.DWORD,W.DWORD,ctypes.POINTER(SA),W.DWORD,W.DWORD,W.HANDLE],W.HANDLE)
CreateDirectory = declare(kernel,"CreateDirectoryW",[W.LPCWSTR,ctypes.POINTER(SA)],W.BOOL)
WriteFile = declare(kernel,"WriteFile",[W.HANDLE,PVOID,W.DWORD,ctypes.POINTER(W.DWORD),PVOID],W.BOOL)
FlushFileBuffers = declare(kernel,"FlushFileBuffers",[W.HANDLE],W.BOOL)
GetFileInfoEx = declare(kernel,"GetFileInformationByHandleEx",[W.HANDLE,ctypes.c_int,PVOID,W.DWORD],W.BOOL)
GetDriveType = declare(kernel,"GetDriveTypeW",[W.LPCWSTR],W.UINT)
MoveFile = declare(kernel,"MoveFileExW",[W.LPCWSTR,W.LPCWSTR,W.DWORD],W.BOOL)
CreateHardLink = declare(kernel,"CreateHardLinkW",[W.LPCWSTR,W.LPCWSTR,PVOID],W.BOOL)
GetVolumeInfo = declare(kernel,"GetVolumeInformationW",[W.LPCWSTR,W.LPWSTR,W.DWORD,
    ctypes.POINTER(W.DWORD),ctypes.POINTER(W.DWORD),ctypes.POINTER(W.DWORD),W.LPWSTR,W.DWORD],W.BOOL)
OpenProcessToken = declare(advapi,"OpenProcessToken",[W.HANDLE,W.DWORD,ctypes.POINTER(W.HANDLE)],W.BOOL)
GetTokenInformation = declare(advapi,"GetTokenInformation",[W.HANDLE,ctypes.c_int,PVOID,W.DWORD,ctypes.POINTER(W.DWORD)],W.BOOL)
SidToString = declare(advapi,"ConvertSidToStringSidW",[PVOID,ctypes.POINTER(PVOID)],W.BOOL)
SddlToDescriptor = declare(advapi,"ConvertStringSecurityDescriptorToSecurityDescriptorW",
    [W.LPCWSTR,W.DWORD,ctypes.POINTER(PVOID),ctypes.POINTER(W.DWORD)],W.BOOL)

def checked(ok, label):
    if not ok:
        raise OSError(ctypes.get_last_error(), label)

def current_sid():
    token = W.HANDLE()
    checked(OpenProcessToken(GetCurrentProcess(),0x0008,ctypes.byref(token)),"TokenUser")
    try:
        n = W.DWORD()
        GetTokenInformation(token,1,None,0,ctypes.byref(n))
        assert 0 < n.value < 65536
        buf = ctypes.create_string_buffer(n.value)
        checked(GetTokenInformation(token,1,buf,n.value,ctypes.byref(n)),"TokenUser buffer")
        tup = ctypes.cast(buf,ctypes.POINTER(SID_AND_ATTRIBUTES)).contents
        sid = PVOID()
        checked(SidToString(tup.Sid,ctypes.byref(sid)),"token SID string")
        try:
            value=ctypes.wstring_at(sid)
            assert value and value!="S-1-5-18","distinct ordinary QA user required"
            return value
        finally:LocalFree(sid)
    finally:CloseHandle(token)

SID=current_sid()

class Descriptor:
    def __init__(self,broad=False):
        # Explicit protected owner DACL only on a NEW test fixture. No ACL
        # alteration of existing directories or other users' files.
        self.descriptor=PVOID()
        sddl=f"O:{SID}D:P(A;;FA;;;{SID})(A;;FA;;;SY)" + ("(A;;FA;;;WD)" if broad else "")
        checked(SddlToDescriptor(sddl,1,ctypes.byref(self.descriptor),None),"create protected fixture DACL")
        self.attrs=SA(ctypes.sizeof(SA),self.descriptor,False)
    def close(self):
        if self.descriptor:
            LocalFree(self.descriptor);self.descriptor=PVOID()

def mkdir(path,broad=False):
    attrs=Descriptor(broad)
    try:checked(CreateDirectory(str(path),ctypes.byref(attrs.attrs)),"new explicit-DACL QA directory")
    finally:attrs.close()
    return path

def newfile(path, data):
    attrs=Descriptor()
    try:h=CreateFile(str(path),READ|WRITE,0,ctypes.byref(attrs.attrs),CREATE_NEW,NORMAL|REPARSE,None)
    finally:attrs.close()
    if h==INVALID:raise OSError(ctypes.get_last_error(),"CREATE_NEW explicit-DACL fixture file")
    try:
        buffer=ctypes.create_string_buffer(data)
        done=W.DWORD()
        checked(WriteFile(h,buffer,len(data),ctypes.byref(done),None),"write trusted fixture")
        assert done.value==len(data)
        checked(FlushFileBuffers(h),"flush trusted fixture")
    finally:CloseHandle(h)
    return path

def identity(path,directory=False):
    flags=REPARSE|(BACKUP if directory else NORMAL)
    h=CreateFile(str(path),READ_CONTROL|0x80,SHARE_READ|SHARE_WRITE|SHARE_DELETE,None,OPEN_EXISTING,flags,None)
    if h==INVALID:raise OSError(ctypes.get_last_error(),"open fixture identity")
    try:
        f=FILE_ID_INFO()
        checked(GetFileInfoEx(h,18,ctypes.byref(f),ctypes.sizeof(f)),"actual ntfs FileIdInfo")
        assert f.VolumeSerialNumber and any(f.Identifier)
        return f"{f.VolumeSerialNumber}:{bytes(f.Identifier).hex()}"
    finally:CloseHandle(h)

def snapshot(root):
    return {p.name:(p.read_bytes(),identity(p)) for p in root.iterdir() if p.is_file()}

def make_workspace(qa_root,seed_bytes,*,broad=False,mutate=None):
    uid=uuid4().hex
    root=mkdir(qa_root/("cpp-registered-win-workspace-"+uid),broad=broad)
    source=newfile(root/"fixture.sqlite",seed_bytes)
    lease=newfile(root/"anonymous-owner.lease",("anonymous-owner-v1:"+uid+"\n").encode())
    info={
        "kind":"workbox-anonymous-owner-readonly-win-v1","workspace_id":uid,"workspace_path":root.as_posix(),
        "owner_sid":SID,"qa_root_identity":identity(qa_root,True),"workspace_identity":identity(root,True),
        "database":"fixture.sqlite","database_identity":identity(source),
        "database_sha256":sha256(source.read_bytes()).hexdigest(),
        "lease":"anonymous-owner.lease","lease_identity":identity(lease),
        "lease_sha256":sha256(lease.read_bytes()).hexdigest()}
    if mutate:mutate(info)
    data=json.dumps(info,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()
    record=newfile(root/"workspace.json",data)
    return root,record,sha256(data).hexdigest()

def run(args,expected,*,env):
    result=subprocess.run([str(x) for x in args],env=env,capture_output=True,timeout=30)
    assert result.returncode==expected,(args[1:4],result.returncode,result.stderr.decode(errors="replace"))
    return result

def probe_path(qa_root):
    return qa_root/"probe-results"/("probe-"+uuid4().hex+".txt")

def args(app,record,pin,probe=None,hold=False):
    a=[app,"--anonymous-workspace-win",pin]
    if probe is not None:a+=["--startup-probe",probe]
    if hold:a+=["--registered-owner-hold"]
    return a+[record]

def wait_paint(probe,child):
    deadline=monotonic()+15
    while monotonic()<deadline:
        if probe.exists():
            cols=probe.read_text().split()
            if len(cols)==4:
                assert int(cols[3])==5
                return
        assert child.poll() is None,"owner exited before actual table paint"
        sleep(.08)
    raise AssertionError("actual first table paint probe missing")

def main(app,window_test,root):
    root=Path(root)
    parent=Path(os.environ["RUNNER_TEMP"]).resolve(strict=True)
    assert root.is_absolute() and root.parent.resolve(strict=True)==parent and not root.exists()
    assert re.fullmatch(r"wb-native-owner-qa-[0-9a-f]{32}",root.name)
    assert GetDriveType(root.anchor)==3
    fs=ctypes.create_unicode_buffer(32)
    checked(GetVolumeInfo(root.anchor,None,0,None,None,None,fs,len(fs)),"fixed fixture volume")
    assert fs.value.upper()=="NTFS"
    mkdir(root);mkdir(root/"chooser-settings");mkdir(root/"probe-results");mkdir(root/"seed-preparation")
    # Actual existing Python WorkBox fixture source, only in private QA root.
    seed=root/"seed-preparation"/"anonymous-seed.sqlite"
    create_fixture(seed)
    with closing(sqlite3.connect(seed)) as c:
        assert c.execute("PRAGMA journal_mode=DELETE").fetchone()[0]=="delete"
        assert c.execute("PRAGMA quick_check").fetchall()==[("ok",)]
        assert c.execute("PRAGMA foreign_key_check").fetchall()==[]
    data=seed.read_bytes()
    assert data[:16]==b"SQLite format 3\x00" and data[18:20]==b"\x01\x01"
    before_seed=sha256(data).hexdigest()
    env=dict(os.environ,QT_QPA_PLATFORM="offscreen")
    # Same real binary retains the old ordinary CLI on an unrelated new
    # anonymous root. It cannot open the reserved registered seed bare.
    ordinary=mkdir(parent/("wb-native-owner-ordinary-"+uuid4().hex))
    ordinary_db=newfile(ordinary/"ordinary.sqlite",data)
    ordinary_before=(ordinary_db.read_bytes(),identity(ordinary_db))
    ordinary_probe=ordinary/"ordinary-first-paint.txt"
    run([app,"--startup-probe",ordinary_probe,ordinary_db],0,env=env)
    assert int(ordinary_probe.read_text().split()[3])==5
    assert (ordinary_db.read_bytes(),identity(ordinary_db))==ordinary_before
    assert {x.name for x in ordinary.iterdir()}=={"ordinary.sqlite","ordinary-first-paint.txt"}
    print("PASS same real binary retained old ordinary anonymous fixture CLI")
    first=make_workspace(root,data);second=make_workspace(root,data)
    pristine={first[0]:snapshot(first[0]),second[0]:snapshot(second[0])}
    def preserved(held=None):
        for folder,b in pristine.items():
            assert {p.name for p in folder.iterdir()}==set(b),folder
            if folder == held:
                # The actual share-zero lease deliberately denies reading its
                # bytes during ownership; verify the other input objects now,
                # then all bytes/identities when the child has released it.
                for name,value in b.items():
                    if name!="anonymous-owner.lease":
                        item=folder/name
                        assert (item.read_bytes(),identity(item))==value
            else:
                assert snapshot(folder)==b,folder
        assert sha256(seed.read_bytes()).hexdigest()==before_seed
    # Real normal ordinary list paint, close and re-open same registration.
    for _ in range(2):
        p=probe_path(root)
        run(args(app,first[1],first[2],p),0,env=env)
        assert int(p.read_text().split()[3])==5
        preserved()
    print("PASS two actual ordinary list paints and normal close/reopen, source and lease byte/identity exact")
    # Actual board Qt model/click/read-only dialog and real chooser cancel.
    run([window_test,first[1],first[2]],0,env=env);preserved()
    print("PASS actual native Qt board and picker cancellation")
    p=probe_path(root)
    child=subprocess.Popen([str(x) for x in args(app,first[1],first[2],p,hold=True)],env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
    try:
        wait_paint(p,child)
        busy=probe_path(root)
        run(args(app,first[1],first[2],busy),73,env=env)
        assert not busy.exists()
        independent=probe_path(root)
        run(args(app,second[1],second[2],independent),0,env=env)
        assert int(independent.read_text().split()[3])==5
        # Attempt real, unauthorized concurrent source write/delete/rename in
        # this self-created QA fixture only. The owner MUST deny them.
        db=first[0]/"fixture.sqlite"
        for access in (WRITE,DELETE):
            attempt=CreateFile(str(db),access,SHARE_READ|SHARE_WRITE|SHARE_DELETE,None,OPEN_EXISTING,NORMAL,None)
            if attempt!=INVALID:
                CloseHandle(attempt)
                raise AssertionError("held real source allowed competing write/delete handle")
        dest=first[0]/"unexpected-rename.sqlite"
        assert not MoveFile(str(db),str(dest),0),"held source allowed real rename"
        assert not dest.exists()
        # A hardlink created during hold is a real negative; preserve incident
        # and fail if it unexpectedly succeeds rather than reporting green.
        unexpected=first[0]/"unexpected-hardlink.sqlite"
        assert not CreateHardLink(str(unexpected),str(db),None),"held source allowed competing hardlink"
        assert not unexpected.exists()
        preserved(held=first[0])
    finally:
        if child.poll() is None:child.kill()  # only own test child, true abnormal termination
        child.communicate(timeout=10)
    p=probe_path(root);run(args(app,first[1],first[2],p),0,env=env)
    assert int(p.read_text().split()[3])==5
    preserved()
    print("PASS true same physical lease two-process contention, independent root, held-source competitors and own-child abnormal recovery")
    def rejected(w,expected=2,pin_override=None):
        folder,record,pin=w
        before=snapshot(folder);names={x.name for x in folder.iterdir()}
        p=probe_path(root)
        run(args(app,record,pin if pin_override is None else pin_override,p),expected,env=env)
        assert not p.exists() and snapshot(folder)==before and {x.name for x in folder.iterdir()}==names
    rejected(first,pin_override="0"*64)
    # The same ordinary executable must never route an incomplete registered
    # request or direct registered-root SQLite path to the legacy source path.
    for incomplete in (
        [app,first[1]],
        [app,first[0]/"fixture.sqlite"],
        [app,str(first[0]/"fixture.sqlite")+":unexpected-stream"],
        [app,"\\\\?\\"+str(first[0]/"fixture.sqlite")],
        [app,"--registered-owner-hold",first[1]],
        [app,"--anonymous-workspace-win=",first[1]],
        [app,"--anonymous-workspace-win",first[2],"--anonymous-workspace-win",first[2],first[1]],
        [app,"--anonymous-workspace-win",first[2],"--background",first[1]],
    ):
        run(incomplete,2,env=env)
        preserved()
    p,q=probe_path(root),probe_path(root)
    repeated=[app,"--anonymous-workspace-win",first[2],"--startup-probe",p,
              "--startup-probe",q,first[1]]
    run(repeated,2,env=env);assert not p.exists() and not q.exists();preserved()
    run([app,"--startup-probe",p,ordinary_db],2,env=env);assert not p.exists();preserved()
    run([app,"--anonymous-workspace-win",first[2],"--startup-probe",p,
         "--registered-owner-hold","--registered-owner-hold",first[1]],2,env=env)
    assert not p.exists();preserved()
    # No output overwrite even with an otherwise valid registration.
    occupied=probe_path(root);newfile(occupied,b"anonymous preexisting result")
    run(args(app,first[1],first[2],occupied),2,env=env)
    assert occupied.read_bytes()==b"anonymous preexisting result"
    # A separately valid self-pinned layout outside the *compiled* QA root
    # is still unauthorized. This test fixture belongs to this runner only.
    outside=mkdir(parent/("wb-native-owner-qa-"+uuid4().hex))
    foreign=make_workspace(outside,data)
    foreign_before=snapshot(foreign[0]);p=probe_path(root)
    run(args(app,foreign[1],foreign[2],p),2,env=env)
    assert not p.exists() and snapshot(foreign[0])==foreign_before
    rejected(make_workspace(root,data,broad=True))
    rejected(make_workspace(root,data,mutate=lambda d:d.update(owner_sid="S-1-5-21-1-2-3-999")))
    rejected(make_workspace(root,data,mutate=lambda d:d.update(database_identity="1:0123456789abcdef0123456789abcdef")))
    wal=bytearray(data);wal[18:20]=b"\x02\x02"
    rejected(make_workspace(root,bytes(wal)))
    for suffix in ("-wal","-shm","-journal",".session.lock"):
        bad=make_workspace(root,data)
        newfile(bad[0]/("fixture.sqlite"+suffix),b"anonymous preexisting sentinel")
        rejected(bad)
    bad=make_workspace(root,data)
    checked(CreateHardLink(str(bad[0]/"other-link.sqlite"),str(bad[0]/"fixture.sqlite"),None),"own anonymous negative hard link fixture")
    rejected(bad)
    bad=make_workspace(root,data)
    with open(str(bad[0]/"fixture.sqlite")+":Zone.Identifier","xb") as stream:stream.write(b"anonymous ADS fixture")
    rejected(bad)
    with open(str(bad[0]/"fixture.sqlite")+":Zone.Identifier","rb") as stream:
        assert stream.read()==b"anonymous ADS fixture"
    # Existing actual SQLite fixture graph (valid integrity and FK but a true
    # recursive cycle) must fail through the same owner-backed store guard.
    from run_project_store_merge_cycle import fixture as graph_fixture
    graph=root/"seed-preparation"/"cycle.sqlite"
    graph_fixture(graph,4,[(1,2),(2,1)])
    cycle=make_workspace(root,graph.read_bytes())
    rejected(cycle,expected=1)
    # Real isolated directory junction to a different anonymous registration.
    alias=root/("cpp-registered-win-workspace-"+uuid4().hex)
    subprocess.run(["cmd.exe","/d","/c","mklink","/J",str(alias),str(second[0])],check=True,capture_output=True,timeout=10)
    p=probe_path(root)
    run(args(app,alias/"workspace.json",second[2],p),2,env=env)
    assert not p.exists()
    # Same known genuine registration but outside compiled authorized layout;
    # only the local fixture files are referenced.
    p=probe_path(root)
    run(args(app,root/"seed-preparation"/"fixture.sqlite","0"*64,p),2,env=env)
    assert not p.exists()
    preserved()
    print("PASS exact pin, actual broad ACL, SID/id mismatch, WAL/sidecars/foreign lock, hardlink, ADS and real junction refused; no source mutation")
    print("PASS registered Windows anonymous owner contract; not production identity or durable writer")

if __name__=="__main__":
    if len(sys.argv)!=4:raise SystemExit("app qt-window-test compiled-QA-root")
    main(Path(sys.argv[1]).resolve(strict=True),Path(sys.argv[2]).resolve(strict=True),Path(sys.argv[3]))
