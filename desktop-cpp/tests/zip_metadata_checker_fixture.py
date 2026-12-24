"""Deterministic anonymous ZIP32 metadata fixtures; never extract."""
import argparse
import ctypes
import hashlib
import io
import json
import os
import pathlib
import shutil
import stat
import struct
import subprocess
import tempfile
import unicodedata
import warnings
import zipfile
import zlib

if not __debug__:
    raise RuntimeError("This verification runner requires assertions enabled.")
FIXED_TIME=(2020,1,2,3,4,6)
REFERENCE=pathlib.Path(__file__).with_name("zip_metadata_checker_expected.json")
MiB=1024*1024

def hash_file(path):
    sha=hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda:handle.read(65536),b""):
            sha.update(block)
    return sha.hexdigest()

def info_for(name, compression):
    obj=zipfile.ZipInfo(name,FIXED_TIME)
    obj.create_system=3
    obj.external_attr=(stat.S_IFREG|0o644)<<16
    obj.compress_type=compression
    return obj

def per_member(path):
    with zipfile.ZipFile(path) as archive:
        result=[]
        for entry in archive.infolist():
            name=entry.orig_filename
            directory=entry.is_dir() or stat.S_ISDIR(entry.external_attr>>16) or bool(entry.external_attr&0x10)
            parts=name.rstrip("/").split("/")
            keys=[" ".join(unicodedata.normalize("NFKC",p).split()).casefold() for p in parts]
            countable=not directory and not any(k in ("__macosx",".ds_store") for k in keys)
            result.append({"utf8_name":name,"normalized_key":"/".join(keys),"directory":directory,
                           "countable":countable,"compressed_bytes":entry.compress_size,"declared_bytes":entry.file_size})
        return result

def sparse_file(path):
    """A real ZIP32 with a valid CRC for a 32MiB stored zero member; sparse NTFS data extent."""
    import msvcrt
    from ctypes import wintypes
    file=path.open("xb")
    try:
        k=ctypes.WinDLL("kernel32",use_last_error=True)
        ioctl=k.DeviceIoControl
        ioctl.restype=wintypes.BOOL
        ioctl.argtypes=[wintypes.HANDLE,wintypes.DWORD,wintypes.LPVOID,wintypes.DWORD,
                        wintypes.LPVOID,wintypes.DWORD,ctypes.POINTER(wintypes.DWORD),wintypes.LPVOID]
        returned=wintypes.DWORD()
        if not ioctl(msvcrt.get_osfhandle(file.fileno()),0x000900C4,None,0,None,0,ctypes.byref(returned),None):
            raise OSError(ctypes.get_last_error(),"FSCTL_SET_SPARSE rejected: no oversized fixture fallback")
        size=32*MiB
        crc=0
        zero=b"\0"*65536
        for _ in range(size//len(zero)):crc=zlib.crc32(zero,crc)
        name=b"large.bin"
        date=((2020-1980)<<9)|(1<<5)|2
        local=struct.pack("<IHHHHHIIIHH",0x04034b50,20,0,0,0,date,crc,size,size,len(name),0)+name
        central=struct.pack("<IHHHHHHIIIHHHHHII",0x02014b50,0x0314,20,0,0,0,date,crc,size,size,
              len(name),0,0,0,0,(stat.S_IFREG|0o644)<<16,0)+name
        offset=len(local)+size
        file.write(local);file.seek(offset);file.write(central)
        file.write(struct.pack("<IHHHHIIH",0x06054b50,0,0,1,1,len(central),offset,0))
    finally:
        file.close()
    assert path.stat().st_size>32*MiB
    with zipfile.ZipFile(path) as z:
        assert len(z.infolist())==1 and z.infolist()[0].file_size==32*MiB
        assert z.testzip() is None # exact CRC proof for this fixture, independent of native checker
    get_size=k.GetCompressedFileSizeW
    get_size.restype=wintypes.DWORD
    get_size.argtypes=[wintypes.LPCWSTR,ctypes.POINTER(wintypes.DWORD)]
    high=wintypes.DWORD()
    ctypes.set_last_error(0)
    low=get_size(str(path),ctypes.byref(high))
    if low==0xffffffff and ctypes.get_last_error()!=0:
        raise OSError(ctypes.get_last_error(),"cannot determine sparse fixture allocation")
    allocated=(high.value<<32)|low
    if allocated>=MiB:
        raise RuntimeError(f"Expected sparse allocation <1MiB; actual {allocated}")
    print(f"Oversize valid ZIP: logical={path.stat().st_size} allocated={allocated}",flush=True)

def fixtures(root):
    manifest={}
    def register(name,state):
        file=root/name
        result={"state":state,"sha256":hash_file(file),"size":file.stat().st_size}
        if state=="ready":
            entries=per_member(file)
            result.update(members=entries,counted=sum(m["countable"] for m in entries))
        manifest[name]=result

    def make(name,entries,result="ready",compression=zipfile.ZIP_DEFLATED):
        file=root/name
        with warnings.catch_warnings():
            warnings.simplefilter("ignore",UserWarning)
            with zipfile.ZipFile(file,"x",compression) as archive:
                for member,data in entries:
                    if isinstance(member,str):member=info_for(member,compression)
                    else:member.date_time=FIXED_TIME
                    archive.writestr(member,data)
        register(name,result)
        return file

    def changed(name,data,result):
        (root/name).write_bytes(data)
        register(name,result)
    directory=zipfile.ZipInfo("匿名项目/",FIXED_TIME)
    directory.create_system=3
    directory.external_attr=((stat.S_IFDIR|0o755)<<16)|0x10
    make("normal.zip",[(directory,b""),("匿名项目/说明.txt",b"anonymous"),("匿名项目/空.txt",b""),
         ("README.txt",b"read only"),("__MACOSX/m",b"x"),(".DS_Store",b"x")])
    make("unicode-key.zip",[("ＡＩ　文档/Ｓtraße.txt",b"named")])
    base=make("base.zip",[("safe.txt",b"data for CRC")])
    raw=bytearray(base.read_bytes());central=raw.index(b"PK\x01\x02");eocd=raw.rindex(b"PK\x05\x06")
    make("empty.zip",[])
    changed("late-ads.zip",raw,"ready")
    make("cancel-mid.zip",[("stored.bin",b"anonymous chunk "*10000)],compression=zipfile.ZIP_STORED)
    changed("truncated.zip",raw[:24],"invalid-structure")
    changed("plain.zip",b"not an archive at all 12345","invalid-structure")
    a=raw[:];a[30]^=1;changed("local-name-mismatch.zip",a,"invalid-structure")
    a=raw[:];struct.pack_into("<H",a,8,99);changed("local-method-mismatch.zip",a,"invalid-structure")
    a=raw[:];struct.pack_into("<H",a,6,1);struct.pack_into("<H",a,central+8,1);changed("encrypted.zip",a,"unsupported")
    a=raw[:];a[30]=0;a[central+46]=0;changed("nul.zip",a,"unsafe-member")
    a=raw[:];a[30]=0x82;a[central+46]=0x82;changed("unguessed-codepage.zip",a,"unsupported")
    a=raw[:];struct.pack_into("<HH",a,eocd+8,0xffff,0xffff);changed("zip64-marker.zip",a,"unsupported")
    a=raw[:];struct.pack_into("<I",a,22,512*MiB+1);struct.pack_into("<I",a,central+24,512*MiB+1)
    changed("declared-bomb.zip",a,"over-budget")
    a=raw[:];crc=struct.unpack_from("<I",a,14)[0]^1
    struct.pack_into("<I",a,14,crc);struct.pack_into("<I",a,central+16,crc)
    changed("wrong-member-crc.zip",a,"ready")
    with zipfile.ZipFile(root/"wrong-member-crc.zip") as bad:
        assert bad.testzip()=="safe.txt" # independent evidence that actual CRC differs
    for name,member in [
        ("escape.zip","../outside.txt"),("absolute.zip","/outside.txt"),("drive.zip","C:/outside.txt"),
        ("ads-member.zip","a.txt:stream"),("nfkc-escape.zip","\uFF0E\uFF0E/outside.txt"),
        ("device.zip","CON .txt"),("separator.zip","bad\\path.txt"),("dos-alias.zip","PROGRA~1/file.txt"),
        ("bidi.zip","report\u202Etxt.exe"),("zero-width.zip","safe\u200b.txt")]:
        make(name,[(member,b"x")],"unsafe-member")
    make("normalized-dupe.zip",[("Ａ.txt",b"one"),("a.txt",b"two")],"unsafe-member")
    make("duplicate.zip",[("dup.txt",b"one"),("dup.txt",b"two")],"unsafe-member")
    make("parent-alias.zip",[("Folder/a.txt",b"x"),("folder/b.txt",b"y")],"unsafe-member")
    make("file-directory.zip",[("folder",b"x"),("folder/b.txt",b"y")],"unsafe-member")
    for name,mode in [("symlink.zip",stat.S_IFLNK),("special.zip",stat.S_IFIFO)]:
        info=zipfile.ZipInfo("member",FIXED_TIME);info.create_system=3;info.external_attr=(mode|0o777)<<16
        make(name,[(info,b"sentinel")],"unsafe-member")
    info=zipfile.ZipInfo("member",FIXED_TIME);info.extra=struct.pack("<HH",0x7075,0)
    make("path-extra.zip",[(info,b"x")],"unsupported")
    make("depth.zip",[("/".join(["a"]*129),b"x")],"over-budget")
    make("member-budget.zip",[(f"member-{i}.txt",b"") for i in range(4097)],"over-budget")
    # Central directory exceeds 8MiB using real bounded per-entry ZIP comments.
    comments=[]
    for i in range(129):
        obj=info_for(f"comment-{i:03}.txt",zipfile.ZIP_STORED)
        obj.comment=b"\0"*65535;comments.append((obj,b""))
    bigcentral=make("central-budget.zip",comments,"over-budget",zipfile.ZIP_STORED)
    with bigcentral.open("rb") as z:
        z.seek(-22,os.SEEK_END);tail=z.read(22)
    assert tail[:4]==b"PK\x05\x06" and struct.unpack_from("<I",tail,12)[0]>8*MiB
    # Very deep independent safe paths consume the aggregate path-prefix
    # budget without requiring big archives or many files on the host.
    prefixes=[]
    for i in range(50):
        parts=[f"root-{i:03}-"+"a"*20]+[f"layer-{j:03}-"+"b"*21 for j in range(99)]
        name="/".join(parts)+"/payload.txt"
        assert len(name.encode())<4096
        prefixes.append((name,b"x"))
    make("prefix-budget.zip",prefixes,"over-budget",zipfile.ZIP_STORED)
    sparse_file(root/"input-budget.zip");register("input-budget.zip","over-budget")
    both=make("two-stored.zip",[("first.txt",b"abc"),("second.txt",b"xyz")],compression=zipfile.ZIP_STORED)
    a=bytearray(both.read_bytes());c=a.index(b"PK\x01\x02")
    for at in [18,22,c+20,c+24]:struct.pack_into("<I",a,at,10)
    changed("overlap.zip",a,"invalid-structure")
    class Unseekable(io.BytesIO):
        def seek(self,*_):raise OSError("not seekable")
    sink=Unseekable()
    with zipfile.ZipFile(sink,"w",zipfile.ZIP_DEFLATED) as z:
        z.writestr(info_for("descriptor.txt",zipfile.ZIP_DEFLATED),"test")
    changed("descriptor.zip",sink.getvalue(),"unsupported")
    return manifest

def wanted_lines(facts):
    result=[facts["state"]]
    if facts["state"]=="ready":
        result.extend([facts["sha256"],str(len(facts["members"])),str(facts["counted"])])
        for m in facts["members"]:
            result.append("\t".join(["member",m["utf8_name"].encode("utf-8").hex(),m["normalized_key"].encode("utf-8").hex(),
                "dir" if m["directory"] else "file","1" if m["countable"] else "0",
                str(m["compressed_bytes"]),str(m["declared_bytes"])]))
    return result

def verify_runtime(exe,root,sdk_bin):
    # Strict historical comparison only. The SDK bin path is supplied by the
    # independently hash-checked, pinned CI install, never inferred from PATH.
    sdk_bin=sdk_bin.resolve(strict=True)
    result=subprocess.run([str(exe),"--runtime"],cwd=root,capture_output=True,text=True,encoding="utf-8",check=True,timeout=15)
    items=[line.split("=",1) for line in result.stdout.splitlines()]
    assert all(len(item)==2 for item in items) and len(items)==12
    v=dict(items)
    assert len(v)==12
    expected={"archive-header":"3007004","archive-runtime":"3007004","archive-version":"libarchive 3.7.4",
              "archive-details":"libarchive 3.7.4 zlib/1.3.1","archive-zlib-header":"1.3.1",
              "zlib-header":"1.3.1","zlib-runtime":"1.3.1"}
    assert all(v[key]==value for key,value in expected.items()),v
    assert int(v["icu-unicode"].split(".")[0])>=14,v
    for key in ("archive","zlib","icu"):
        raw=pathlib.Path(bytes.fromhex(v[key+"-dll-hex"]).decode("utf-8"))
        dll=raw.resolve(strict=True)
        assert dll.is_file() and dll.suffix.lower()==".dll",dll
        if key=="icu":
            assert dll==(pathlib.Path(os.environ["WINDIR"])/"System32"/"icu.dll").resolve(strict=True),dll
        else:
            # The actual module holding the imported export must come from
            # the exe's own directory and be byte-exact to the selected SDK.
            assert dll.parent==exe.parent,dll
            expected_dll=(sdk_bin/dll.name).resolve(strict=True)
            assert expected_dll.parent==sdk_bin and hash_file(dll)==hash_file(expected_dll),dll
        print(f"{key} runtime DLL {dll} SHA256={hash_file(dll)}")
    print(result.stdout,end="")

def run(exe,sdk_bin):
    expected=json.loads(REFERENCE.read_text(encoding="utf-8"))
    with tempfile.TemporaryDirectory(prefix="cpp-zip-metadata-fixture-",dir=pathlib.Path.cwd()) as folder:
        root=pathlib.Path(folder)
        regenerated=fixtures(root)
        assert regenerated==expected,"fixture hash/member specification differs from sealed reference; not running native tests"
        verify_runtime(exe,root,sdk_bin)
        def inventory():return {p.name:hash_file(p) for p in root.iterdir()}
        def invoke(args,wanted):
            result=subprocess.run([str(exe),*args],cwd=root,capture_output=True,text=True,encoding="utf-8",check=True,timeout=15)
            assert result.stdout.splitlines()==wanted,(args,result.stdout.splitlines(),wanted,result.stderr)
        before=inventory()
        for name,facts in expected.items():invoke([name],wanted_lines(facts))
        invoke(["base.zip","--cancel"],["cancelled"])
        invoke(["base.zip","--no-icu"],["unsupported"])
        invoke(["cancel-mid.zip","--cancel-mid"],["cancelled"])
        invoke(["late-ads.zip","--late-ads"],["changed"])
        assert pathlib.Path(str(root/"late-ads.zip")+":late").read_bytes()==b"late"
        # Distinct additional replay-time failure: raw compressed bytes remain
        # identical while the newly written named stream invalidates proof.
        late=root/"late-ready.zip";shutil.copyfile(root/"base.zip",late)
        invoke([late.name,"--late-ads-after-ready"],wanted_lines(expected["base.zip"])+
               ["late-ready-ads: invalidated, preserved, reinspection-refused"])
        assert hash_file(late)==expected["base.zip"]["sha256"]
        assert pathlib.Path(str(late)+":late_ready").read_bytes()==b"late"
        late.unlink() # this anonymous copied fixture, including its stream
        # Real ancestor rename must fail while held, succeed after release,
        # and preserve the same object and sentinel. Never use an external path.
        parent=root/"parentA";parent.mkdir()
        leaf=parent/"leaf.zip";shutil.copyfile(root/"base.zip",leaf)
        sentinel=parent/"sentinel.txt";sentinel.write_bytes(b"parent-proof")
        invoke(["parentA/leaf.zip","--parent-rename-release"],wanted_lines(expected["base.zip"])+
               ["parent-rename: held-refused, released-success, bytes-preserved"])
        assert not (root/"parentB").exists() and hash_file(leaf)==expected["base.zip"]["sha256"]
        assert sentinel.read_bytes()==b"parent-proof" and {p.name for p in parent.iterdir()}=={"leaf.zip","sentinel.txt"}
        leaf.unlink();sentinel.unlink();parent.rmdir()
        invoke(["base.zip","--lease-reuse"],wanted_lines(expected["base.zip"]))
        invoke(["parent-budget.zip","--parent-depth"],["over-budget"])
        real=root/"real";real.mkdir()
        shutil.copyfile(root/"base.zip",real/"ancestor.zip")
        subprocess.run(["cmd.exe","/d","/c","mklink","/J","jump","real"],cwd=root,check=True,timeout=10,stdout=subprocess.DEVNULL)
        assert (root/"jump").samefile(real)
        invoke(["jump/ancestor.zip"],["unsafe-source"])
        os.rmdir(root/"jump") # fixture-only junction; do not traverse it
        (real/"ancestor.zip").unlink();real.rmdir()
        orig=root/"hard-original.zip";alias=root/"hardlink.zip"
        shutil.copyfile(root/"base.zip",orig);os.link(orig,alias)
        assert orig.samefile(alias) and orig.stat().st_nlink==2
        invoke(["hardlink.zip"],["unsafe-source"])
        alias.unlink();orig.unlink()
        assert inventory()==before # no extraction, no default-stream modification, no extra material
        print(f"native ZIP metadata: {len(expected)} sealed cases, 10 lease/fault cases, read-only default-stream fixture")

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    modes=parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--prepare",type=pathlib.Path)
    modes.add_argument("--test",type=pathlib.Path)
    parser.add_argument("--sdk-bin",type=pathlib.Path,help="verified pinned Windows x64 release SDK bin, required with --test")
    args=parser.parse_args()
    if args.prepare is not None:
        if args.sdk_bin is not None:parser.error("--sdk-bin only applies to --test")
        args.prepare.mkdir(exist_ok=False)
        results=fixtures(args.prepare)
        (args.prepare/"expected.json").write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding="utf-8")
        print(f"Prepared {len(results)} anonymous deterministic ZIP32 fixtures, no native execution")
    else:
        if args.sdk_bin is None:parser.error("--test requires --sdk-bin")
        run(args.test.resolve(strict=True),args.sdk_bin)
