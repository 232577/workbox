"""Independent official tar/metadata/permission verification; optionally extract to fresh private tree.
Never downloads packages, executes source, modifies licenses or accepts a replacement version.
"""
from pathlib import Path
import argparse, hashlib, json, re, shutil, tarfile
p=argparse.ArgumentParser()
p.add_argument("lock",type=Path)
p.add_argument("archive_dir",type=Path)
p.add_argument("product_license_dir",type=Path)
p.add_argument("--extract",type=Path,help="Fresh private runner source directory")
a=p.parse_args()
lock=json.loads(a.lock.read_text("utf-8"))
def require(test,msg):
    if not test:raise RuntimeError(msg)
def sha(x,algorithm="sha256"):return hashlib.new(algorithm,x).hexdigest()
reserved=re.compile(r"^(?:CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[1-9¹²³])$",re.I)
def canonical(name,top):
    parts=name.split("/")
    require(parts and parts[0]==top,"unexpected top-level folder")
    for x in parts:
        require(x and x not in (".","..") and not x.endswith(("."," ")),"unsafe name: "+name)
        require(not any(v in x for v in '\\:<>"|?*') and not any(ord(c)<32 or ord(c)==127 for c in x),"unsafe Windows name: "+name)
        require(not reserved.match(x.split(".")[0]),"device filename: "+name)
    return tuple(parts)
def verify(name):
    spec=lock[name];archive=a.archive_dir/spec["archive"]
    raw=archive.read_bytes()
    require(len(raw)==spec["bytes"] and sha(raw)==spec["sha256"],name+" archive digest differs")
    if "sha512" in spec:require(sha(raw,"sha512")==spec["sha512"],name+" archive sha512 differs")
    with tarfile.open(archive,"r:gz") as t:
        members=t.getmembers();seen={};file_count=dir_count=total=0
        for m in members:
            parts=canonical(m.name,spec["top"]);key="/".join(parts).casefold()
            require(key not in seen,"duplicate/case collision "+m.name)
            require(m.isdir() or m.isreg(),"link/nonregular tar member "+m.name)
            seen[key]=(m,parts);file_count+=int(m.isreg());dir_count+=int(m.isdir())
            require(m.size>=0 and (m.isreg() or m.size==0),"invalid tar size")
            total+=m.size
        require((len(members),file_count,dir_count,total)==tuple(spec[k] for k in ("members","regular_files","directories","expanded_file_bytes")),"archive inventory differs")
        for key,(m,parts) in seen.items():
            for i in range(1,len(parts)):
                ancestor="/".join(parts[:i]).casefold()
                require(ancestor in seen and seen[ancestor][0].isdir(),"tar missing real directory ancestor")
        def read(relative):
            m=t.getmember(spec["top"]+"/"+relative);require(m.isreg(),"not regular pinned file")
            f=t.extractfile(m);require(f is not None,"cannot read pinned file")
            with f:return f.read()
        lic=read(spec["license"])
        require(sha(lic)==spec["license_sha256"] and lic==(a.product_license_dir/spec["product_license"]).read_bytes(),"product/original license mismatch")
        for path,want in spec.get("git_blobs",{}).items():
            data=read(path)
            require(hashlib.sha1(b"blob "+str(len(data)).encode()+b"\0"+data).hexdigest()==want,"Git blob differs "+path)
        if a.extract:
            root=a.extract
            # The caller gates the parent for fixed local NTFS, no reparse and new directory.
            for m,parts in sorted(seen.values(),key=lambda pair:(not pair[0].isdir(),len(pair[1]),pair[1])):
                dst=root.joinpath(*parts)
                if m.isdir():dst.mkdir(exist_ok=False)
                else:
                    f=t.extractfile(m);require(f is not None,"unreadable source file")
                    with f,dst.open("xb") as out:shutil.copyfileobj(f,out)
                    require(dst.stat().st_size==m.size,"short extracted file")
    print(f"{name}: verified official archive, {file_count} files, {dir_count} directories, {total} expanded bytes, license and pinned source blobs")
if a.extract:
    require(a.extract.is_absolute() and a.extract.parent.is_dir(),"fresh absolute extraction root required")
    a.extract.mkdir(exist_ok=False)
for name in ("zlib","libxlsxwriter"):verify(name)
