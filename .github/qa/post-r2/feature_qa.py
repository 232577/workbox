"""One-use #146 post-R2 native QA only; no product writes, release or live-site access."""
from __future__ import annotations
import argparse
import ctypes
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import xml.etree.ElementTree as ET

HERE = Path(__file__).resolve().parent
REL = ".github/qa/post-r2/"
WORKFLOW = ".github/workflows/cpp-prototype.yml"
TITLE = {
    "group1": "test: verify #146 post-R2 group1 native 43",
    "final": "test: verify #146 post-R2 optional native XLSX and materials",
    "merge_guard": "test: verify #146 post-B merge graph resource guard",
    "registered_owner": 'test: verify #146 registered anonymous Windows owner A',
}
NATIVE = {
    "group1": ("9e66591491f8ec8f7f76d14e63e9a32355b5e398", "854056521fa4cf3f7ec6c104e0ae83397ac942d5"),
    "final": ("0ca657073229ab49bc16d153a030226c1f293cb9", "7a97e66960f7496f8e0217bd1ad7f17b8e3be610"),
    "merge_guard": ("df305f189968f696bb2d13691a9114eaf44961cb", "d818b923d78759449205bd7b6d532a75687badd3"),
    "registered_owner": ('b707e12b2b8655d45b3e355e914c69ac6c07bdf6', '0122801105dbe5a69f5cb692e11cf987d94f45e6'),
}
ALLOWED = {
    "group1": {WORKFLOW, REL+"feature_qa.py", REL+"ctest-expected.json", REL+"gate-lock.json"},
    "final": {WORKFLOW, REL+"gate-lock.json", REL+"feature_qa.py", REL+"optin_qa.py", REL+"xlsx-dependencies.json",
              REL+"verify-xlsx-dependencies.py", REL+"official-source-files.tsv", REL+"xlsx-reader-wheel-lock.txt"},
    "merge_guard": {WORKFLOW, REL+"gate-lock.json", REL+"feature_qa.py", REL+"optin_qa.py", REL+"ctest-expected.json"},
    "registered_owner": {WORKFLOW, REL+"gate-lock.json", REL+"feature_qa.py", REL+"optin_qa.py", REL+"ctest-expected.json"},
}
GUARD_PREVIOUS_B = {'head': '428b9fd5aeca818e9321db6a5e4ff4622a77b933', 'head_tree': '62b26a24db6dd50971b7b852a146dfa61a7b89e3', 'signed_merge': '4977bb437c1eb0ff4fbca5a8407373a3894aea44', 'signed_merge_tree': '625df955528d087108d40785caac977dee7c2532'}
GUARD_PRODUCT_TREE = "755607ad15f277cc20c73b6f96fb47d6e9ecdab4"
GUARD_PRODUCT_PATHS = {'desktop-cpp/CMakeLists.txt': '6312083fbb0c148a5aa3299ee00d69b09dc00a4e', 'desktop-cpp/src/project_store.cpp': '276290f1db15944ada6c31c0e3d628ae508201e0', 'desktop-cpp/tests/project_store_merge_cycle_test.cpp': '29619f139faac07be30bb355abecb27a701eb1be', 'desktop-cpp/tests/run_project_store_merge_cycle.py': 'a006ddbd81153121db48160f2c19b4aca0f68c50'}
GUARD_ACTUAL_BASE = "5c4e2897bcbcc919e767a0b2a877a17052826f89"
GUARD_EVENT_BASES = ["5c4e2897bcbcc919e767a0b2a877a17052826f89", "c298e53d6a46f22f8ebfb28ca781f11bd7bd19e8"]
GUARD_CTEST = {"merge_guard_default": ("final_default", 44), "merge_guard_xlsx_on": ("final_xlsx_on", 46), "merge_guard_material_on": ("final_material_on", 46)}
GUARD_OLD_INVENTORY_SHA256 = "c4412c61541a194565ccc6793e973c69ee78bc5a7c08c5ddbb3e908e918ee666"
OWNER_PREVIOUS_GUARD = {'head': 'b101025592fe2f93d25b56576441d56a9a59fdf2', 'head_tree': 'c7c44907f01adaa726c1c66d8780946729e56d8a', 'signed_merge': '17cab448b3901e516b27a8982c46d8b4068ce578', 'signed_merge_tree': 'd3c3e0c3acefbb766074c9846b725021ee1ae3b7'}
OWNER_PRODUCT_TREE = '59b27fc7835b7700297e270f2c68ee90700d7d24'
OWNER_PRODUCT_PATHS = {'desktop-cpp/CMakeLists.txt': '3de2184cad79b2830595a518df407a780ed45597', 'desktop-cpp/src/main.cpp': 'e2a4148800e91e3a25e06495f55c3881a66361b6', 'desktop-cpp/src/project_store.cpp': 'd1e9789f7d9185c658774183a7a1e1173b55f76f', 'desktop-cpp/src/project_store.hpp': '7ad34faab00cde5e3cc84c607f723e6ed4f3b00d', 'desktop-cpp/src/prototype_window.cpp': 'e1dcbea2313f6d5d29e115e8b9cb3f3e1f6236b1', 'desktop-cpp/src/prototype_window.hpp': '8b314268b529fed8fa04148a6170c4992db992df', 'desktop-cpp/src/registered_workspace_manifest.cpp': 'a3de1eb1c675be605dedb1395fe66c77d37407da', 'desktop-cpp/src/registered_workspace_manifest.hpp': '7d4cfbc757c5bb36d7638fb11f554538ac0b66b1', 'desktop-cpp/src/registered_workspace_win.cpp': 'de35912941b6a3a4b9f2acdd74c59d323e45b539', 'desktop-cpp/src/registered_workspace_win.hpp': 'dc8c9c5e4a8714432fa70dc1cb18db10bbcad2d6', 'desktop-cpp/src/registered_workspace_win_config.hpp.in': '5707dd13bc2df9c1997ae7b7d457bdf961ef46a2', 'desktop-cpp/tests/registered_workspace_manifest_test.cpp': '3fbd924ea969125413315e83967ef4d09ca2f2b9', 'desktop-cpp/tests/registered_workspace_win_window_test.cpp': '0c50f5088d8a8605ddeac30f97ef6a9140aba4ad', 'desktop-cpp/tests/run_registered_workspace_win_entry.py': 'c461445b33f986d574b8605e7b0e59a59cc85695'}
OWNER_CTEST = {'registered_owner_default': ('merge_guard_default', 44, []), 'registered_owner_xlsx_on': ('merge_guard_xlsx_on', 46, []), 'registered_owner_material_on': ('merge_guard_material_on', 46, []), 'registered_owner_owner_on': ('merge_guard_default', 46, ['cpp_registered_workspace_manifest_contract', 'cpp_registered_workspace_win_owner'])}
OWNER_OLD_INVENTORY_SHA256 = 'e2001d50526988459a3e0f84be05642bdcc1d11bfaf745046bc1ebb2e30fdbb9'
QT_SHA = "41688269fac0565db956c66d9eecae777d16197e0c02cd81b88640c1f5d73d3f"
SHA40 = re.compile(r"[0-9a-f]{40}\Z")
SHA64 = re.compile(r"[0-9a-f]{64}\Z")

def need(condition, why):
    if not condition: raise RuntimeError(why)

def sha(path):
    with Path(path).open("rb") as file: return hashlib.file_digest(file,"sha256").hexdigest()

def json_read(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))

def json_new(path, value):
    with Path(path).open("x", encoding="utf-8") as file:
        json.dump(value,file,sort_keys=True,indent=2,ensure_ascii=False);file.write("\n")

def git(repo,*args):
    env=dict(os.environ,GIT_NO_LAZY_FETCH="1",GIT_OPTIONAL_LOCKS="0",GIT_NO_REPLACE_OBJECTS="1")
    return subprocess.check_output(["git","-C",str(repo),*args],env=env)

def g(repo,*args):
    return git(repo,*args).decode("utf-8").strip()

def parents(repo,commit):
    need(g(repo,"cat-file","-t",commit)=="commit","missing raw commit")
    header=git(repo,"cat-file","commit",commit).split(b"\n\n",1)[0]
    return [x[7:].decode("ascii") for x in header.splitlines() if x.startswith(b"parent ")]

def normalized_tree_sha(repo, ref, mode):
    # Exactly the full synthetic payload EXCEPT its admitted marker-only paths.
    # No self-reference of the lock/workflow; marker bits are checked separately.
    exclude={x.encode("utf-8") for x in ALLOWED[mode]}
    rows=git(repo,"ls-tree","-r","-z","--full-tree",ref).split(b"\0")
    result=b"".join(row+b"\0" for row in rows if row and row.split(b"\t",1)[1] not in exclude)
    return hashlib.sha256(result).hexdigest()

def verify_guard_product(repo,cfg):
    # This one-use successor is the verified original B marker plus exactly the
    # four-file resource guard. Do not widen another feature's parent or tree.
    need(cfg.get("previous_b")==GUARD_PREVIOUS_B and
         cfg["actual_base"]==GUARD_ACTUAL_BASE and
         sorted(cfg["allowed_event_bases"])==sorted(GUARD_EVENT_BASES),
         "guard previous actual B identity differs")
    need(cfg["product_parent_sha"]==GUARD_PREVIOUS_B["head"] and
         cfg["product_parent_tree"]==GUARD_PREVIOUS_B["head_tree"] and
         cfg["product_tree"]==GUARD_PRODUCT_TREE,"guard exact previous parent/product tree differs")
    need(parents(repo,cfg["product_sha"])==[GUARD_PREVIOUS_B["head"]] and
         g(repo,"rev-parse",cfg["product_sha"]+"^{tree}")==GUARD_PRODUCT_TREE and
         g(repo,"rev-parse",GUARD_PREVIOUS_B["head"]+"^{tree}")==GUARD_PREVIOUS_B["head_tree"],
         "guard raw product/actual B parent differs")
    changed=set(git(repo,"diff","--no-renames","--name-only","-z",
                    GUARD_PREVIOUS_B["head"],cfg["product_sha"],"--").decode("utf-8").split("\0"))-{""}
    need(changed==set(GUARD_PRODUCT_PATHS),"guard product changed outside exact four paths")
    for path,oid in GUARD_PRODUCT_PATHS.items():
        need(git(repo,"ls-tree","-z",cfg["product_sha"],"--",path)==
             ("100644 blob "+oid+"\t"+path+"\0").encode("utf-8"),"guard product blob differs: "+path)

def verify_registered_owner_product(repo,cfg):
    need(cfg.get("previous_guard")==OWNER_PREVIOUS_GUARD and
         cfg["actual_base"]==GUARD_ACTUAL_BASE and
         sorted(cfg["allowed_event_bases"])==sorted(GUARD_EVENT_BASES),
         "registered owner previous actual guard identity differs")
    need(cfg["product_parent_sha"]==OWNER_PREVIOUS_GUARD["head"] and
         cfg["product_parent_tree"]==OWNER_PREVIOUS_GUARD["head_tree"] and
         cfg["product_tree"]==OWNER_PRODUCT_TREE,
         "registered owner exact previous parent/product tree differs")
    need(parents(repo,cfg["product_sha"])==[OWNER_PREVIOUS_GUARD["head"]] and
         g(repo,"rev-parse",cfg["product_sha"]+"^{tree}")==OWNER_PRODUCT_TREE and
         g(repo,"rev-parse",OWNER_PREVIOUS_GUARD["head"]+"^{tree}")==OWNER_PREVIOUS_GUARD["head_tree"],
         "registered owner raw product/actual guard parent differs")
    changed=set(git(repo,"diff","--no-renames","--name-only","-z",
                    OWNER_PREVIOUS_GUARD["head"],cfg["product_sha"],"--").decode("utf-8").split("\0"))-{""}
    need(changed==set(OWNER_PRODUCT_PATHS),"registered owner exact fourteen product paths differ")
    for path,oid in OWNER_PRODUCT_PATHS.items():
        need(git(repo,"ls-tree","-z",cfg["product_sha"],"--",path)==
             ("100644 blob "+oid+"\t"+path+"\0").encode("utf-8"),"registered owner product blob differs: "+path)

def expected_names(mode,inventory=None):
    values=json_read(HERE/"ctest-expected.json") if inventory is None else inventory
    expected=values[mode]
    if mode in OWNER_CTEST:
        old={k:v for k,v in values.items() if k not in OWNER_CTEST}
        need(hashlib.sha256(json.dumps(old,sort_keys=True,separators=(",",":")).encode()).hexdigest()==OWNER_OLD_INVENTORY_SHA256,
             "prior actual guard and historical inventories differ")
        need(set(values)==set(old)|set(OWNER_CTEST),"missing independent registered owner inventories")
        prior,count,added=OWNER_CTEST[mode]
        before=expected_names(prior,old)
        need(not (set(before)&set(added)) and len(expected)==len(set(expected))==count and
             set(expected)==set(before)|set(added),"registered owner must retain every prior test and exact new names")
        return expected
    if mode in GUARD_CTEST:
        baseline_values={k:v for k,v in values.items() if k not in GUARD_CTEST}
        need(hashlib.sha256(json.dumps(baseline_values,sort_keys=True,separators=(",",":")).encode()).hexdigest()==GUARD_OLD_INVENTORY_SHA256,
             "original B CTest name inventories differ")
        need(set(values)==set(baseline_values)|set(GUARD_CTEST),"missing independent guard inventory")
        baseline,count=GUARD_CTEST[mode]
        old=values[baseline]
        need(len(old)==len(set(old))==count-1 and
             "cpp_project_store_merge_cycle_guard" not in old and
             len(expected)==len(set(expected))==count and
             set(expected)==set(old)|{"cpp_project_store_merge_cycle_guard"},
             "guard must retain every original B test and add exactly the resource guard")
    else:
        need(len(expected)==len(set(expected)) and len(expected)==(43 if mode in ("group1_default","final_default") else 45),
             "invalid bound CTest count")
    return expected

def verify_same_default(mode,module,head,merge,env):
    allowed=(mode in ("final","merge_guard","registered_owner") and module in ("xlsx","material")) or (
             mode=="registered_owner" and module=="owner")
    need(allowed and env.get("POST_R2_DEFAULT_VERIFIED")=="true" and
         env.get("POST_R2_DEFAULT_MERGE")==merge and env.get("POST_R2_DEFAULT_HEAD")==head,
         "same-sha ordinary default job not verified")
    if mode=="merge_guard":
        need(env.get("POST_R2_DEFAULT_MODE")=="merge_guard","same exact guard default 44 mode not verified")
    if mode=="registered_owner":
        need(env.get("POST_R2_DEFAULT_MODE")=="registered_owner","same exact registered owner default 44 mode not verified")

def suite_mode(feature,module=None):
    if module is None:
        return {"group1":"group1_default","final":"final_default","merge_guard":"merge_guard_default","registered_owner":"registered_owner_default"}[feature]
    need((feature in ("final","merge_guard","registered_owner") and module in ("xlsx","material")) or
         (feature=="registered_owner" and module=="owner"),"invalid independent opt-in mode")
    return feature+"_"+module+"_on"

def plain_directory(path):
    path=Path(os.path.abspath(path))
    need(path.is_absolute() and not path.anchor.startswith("\\\\"),"not a local directory")
    for parent in (path,*path.parents):
        info=os.lstat(parent)
        need(stat.S_ISDIR(info.st_mode) and not (getattr(info,"st_file_attributes",0)&0x400),
             "directory absent/reparse: "+str(parent))
    return path

def fixed_ntfs(path):
    root=plain_directory(path)
    kernel=ctypes.windll.kernel32
    from ctypes import wintypes as W
    kernel.GetDriveTypeW.argtypes=[W.LPCWSTR];kernel.GetDriveTypeW.restype=W.UINT
    kernel.GetVolumeInformationW.argtypes=[W.LPCWSTR,W.LPWSTR,W.DWORD,ctypes.POINTER(W.DWORD),
           ctypes.POINTER(W.DWORD),ctypes.POINTER(W.DWORD),W.LPWSTR,W.DWORD]
    kernel.GetVolumeInformationW.restype=W.BOOL
    need(kernel.GetDriveTypeW(str(root.anchor))==3,"runner scratch not fixed local volume")
    fs=ctypes.create_unicode_buffer(32)
    need(kernel.GetVolumeInformationW(str(root.anchor),None,0,None,None,None,fs,len(fs))!=0 and fs.value.upper()=="NTFS",
         "runner scratch not NTFS")
    need(shutil.disk_usage(root).free>=3*1024**3,"less than 3 GiB free scratch")
    class Memory(ctypes.Structure):
        _fields_=[("length",W.DWORD),("load",W.DWORD)]+[(n,ctypes.c_uint64) for n in
            ("total_phys","available_phys","total_page","available_page","total_virtual","available_virtual","available_extended")]
    memory=Memory();memory.length=ctypes.sizeof(memory)
    kernel.GlobalMemoryStatusEx.argtypes=[ctypes.POINTER(Memory)];kernel.GlobalMemoryStatusEx.restype=W.BOOL
    need(kernel.GlobalMemoryStatusEx(ctypes.byref(memory)) and memory.available_phys>=2*1024**3,
         "less than 2 GiB free physical memory")
    return root

def inspect(kind, module=None):
    need(__debug__ and sys.version_info[:2]==(3,11),"normal selected Python 3.11 required")
    need(os.name=="nt" and os.environ.get("RUNNER_OS")=="Windows" and os.environ.get("RUNNER_ARCH")=="X64"
         and sys.maxsize>2**32 and os.environ.get("GITHUB_ACTIONS")=="true","hosted Windows x64 required")
    need(os.environ.get("GITHUB_EVENT_NAME")=="pull_request" and os.environ.get("GITHUB_RUN_ATTEMPT")=="1",
         "only exact first PR synchronize attempt")
    event=json_read(os.environ["GITHUB_EVENT_PATH"]); pr=event["pull_request"]
    repo_name=os.environ["GITHUB_REPOSITORY"]
    need(event["action"]=="synchronize" and pr["number"]==146 and pr["draft"] is True and
         pr["head"]["repo"]["full_name"]==repo_name and pr["base"]["repo"]["full_name"]==repo_name,
         "PR scope not admitted")
    cfg=json_read(HERE/"gate-lock.json")
    mode=cfg.get("mode")
    need(cfg.get("schema")==1 and mode in TITLE and cfg.get("bound") is True,"unbound marker lock")
    for key in ("actual_base","product_sha","product_parent_sha","product_parent_tree","product_tree",
                "desktop_cpp_tree","src_tree","workbox_tree","requirements_blob"):
        need(isinstance(cfg.get(key),str) and SHA40.fullmatch(cfg[key]),"unbound/invalid "+key)
    need(isinstance(cfg.get("merged_payload_sha256"),str) and SHA64.fullmatch(cfg["merged_payload_sha256"]),
         "missing normalized entire merge payload pin")
    allowed_event=cfg.get("allowed_event_bases")
    need(isinstance(allowed_event,list) and 1<=len(allowed_event)==len(set(allowed_event))<=2 and
         cfg["actual_base"] in allowed_event and all(isinstance(x,str) and SHA40.fullmatch(x) for x in allowed_event),
         "invalid exact event metadata allowance")
    need((cfg["desktop_cpp_tree"],cfg["src_tree"])==NATIVE[mode],"native tree different from reviewed mode")
    repo=plain_directory(os.environ["GITHUB_WORKSPACE"])
    head=pr["head"]["sha"];event_base=pr["base"]["sha"]; merge=g(repo,"rev-parse","HEAD")
    need(all(isinstance(v,str) and SHA40.fullmatch(v) for v in (head,event_base,merge)) and
         merge==os.environ["GITHUB_SHA"],"not actual synthetic checkout")
    need(event_base in allowed_event,"unexpected PR base metadata")
    need(g(repo,"show","-s","--format=%s",head)==TITLE[mode],"one-use exact subject mismatch")
    need(parents(repo,merge)==[cfg["actual_base"],head],"raw actual merge parents differ")
    need(parents(repo,head)==[cfg["product_sha"]],"marker not single exact product child")
    need(parents(repo,cfg["product_sha"])==[cfg["product_parent_sha"]],"product immediate parent differs")
    need(g(repo,"rev-parse",cfg["product_sha"]+"^{tree}")==cfg["product_tree"] and
         g(repo,"rev-parse",cfg["product_parent_sha"]+"^{tree}")==cfg["product_parent_tree"],
         "real product/parent tree mismatch")
    if mode=="merge_guard":verify_guard_product(repo,cfg)
    if mode=="registered_owner":
        need(sys.getwindowsversion().build==26100,"expected hosted Windows Server 2025 family")
        verify_registered_owner_product(repo,cfg)
    changed=set(git(repo,"diff","--no-renames","--name-only","-z",cfg["product_sha"],head,"--").decode("utf-8").split("\0"))-{""}
    need(changed==ALLOWED[mode],"marker changed outside exact test-only path set")
    for path in ALLOWED[mode]:
        item=git(repo,"ls-tree","-z",head,"--",path)
        need(item.startswith(b"100644 blob ") and item.endswith(b"\t"+path.encode("utf-8")+b"\0"),
             "marker helper is missing, nonregular or executable: "+path)
    for ref in (cfg["product_sha"],head,merge):
        need(g(repo,"rev-parse",ref+":desktop-cpp")==cfg["desktop_cpp_tree"] and
             g(repo,"rev-parse",ref+":desktop-cpp/src")==cfg["src_tree"],"full native tree differs")
    for name,expected in (("workbox",cfg["workbox_tree"]),("requirements-lock.txt",cfg["requirements_blob"])):
        need(g(repo,"rev-parse",merge+":"+name)==expected,"actual merged Python pin differs: "+name)
    need(normalized_tree_sha(repo,merge,mode)==cfg["merged_payload_sha256"],
         "actual full synthetic payload differs outside exact marker paths")
    for name in (WORKFLOW,REL.rstrip("/")):
        need(g(repo,"rev-parse",head+":"+name)==g(repo,"rev-parse",merge+":"+name),"actual merged test gate differs")
    need(not git(repo,"status","--porcelain","--untracked-files=all","--",
               "desktop-cpp","workbox","requirements-lock.txt",WORKFLOW,REL),"source or test gate is dirty")
    if kind=="optin":
        verify_same_default(mode,module,head,merge,os.environ)
    else:need(kind=="default" and module is None,"invalid mode")
    rt=fixed_ntfs(os.environ["RUNNER_TEMP"])
    root=rt/("workbox-post-r2-default" if kind=="default" else "workbox-post-r2-optin-"+module)
    return {"mode":mode,"kind":kind,"module":module,"head":head,"merge":merge,"merge_tree":g(repo,"rev-parse","HEAD^{tree}"),
            "product":cfg["product_sha"],"product_tree":cfg["product_tree"],"actual_base":cfg["actual_base"],"event_base":event_base,
            "desktop_cpp_tree":cfg["desktop_cpp_tree"],"src_tree":cfg["src_tree"],"workbox_tree":cfg["workbox_tree"],
            "requirements_blob":cfg["requirements_blob"],"merged_payload_sha256":cfg["merged_payload_sha256"],
            "marker_test_tree":g(repo,"rev-parse",head+":"+REL.rstrip("/")),"marker_workflow_blob":g(repo,"rev-parse",head+":"+WORKFLOW),
            "run_id":os.environ["GITHUB_RUN_ID"],"run_attempt":1,"lock_sha256":sha(HERE/"gate-lock.json"),
            "repo":str(repo),"root":str(root),"evidence":str(root/"evidence")}

def output(**values):
    with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as file:
        for k,v in values.items():file.write(f"{k}={v}\n")

def admit(kind,module=None):
    state=inspect(kind,module)
    root=Path(state["root"]);root.mkdir(exist_ok=False)
    evidence=Path(state["evidence"]);evidence.mkdir(exist_ok=False)
    json_new(evidence/"admission.json",state)
    output(admitted="true",mode=state["mode"],head=state["head"],merge=state["merge"])
    print("Exact marker admitted",state["mode"],kind,module,state["merge"])

def admitted(kind,module=None):
    state=inspect(kind,module)
    need(json_read(Path(state["evidence"])/"admission.json")==state,"admission receipt or runtime context changed")
    return state

def cache_values(build):
    path=Path(build)/"CMakeCache.txt"
    need(path.is_file(),"actual CMake cache absent")
    vals={}
    for line in path.read_text("utf-8",errors="strict").splitlines():
        if ":" in line and "=" in line and not line.startswith(("#","//")):
            lhs,val=line.split("=",1);key=lhs.split(":",1)[0]
            vals[key]=val
    return vals

def same_path(a,b):
    return os.path.normcase(str(Path(a).resolve(strict=True)))==os.path.normcase(str(Path(b).resolve(strict=True)))

def validate_cache(build,repo,qt,python,mode):
    vals=cache_values(build)
    need(same_path(vals["CMAKE_HOME_DIRECTORY"],repo/"desktop-cpp") and vals["CMAKE_GENERATOR"]=="Visual Studio 18 2026" and
         vals.get("CMAKE_GENERATOR_PLATFORM","").lower()=="x64" and vals.get("BUILD_TESTING")=="ON" and
         vals.get("WORKBOX_CPP_BUILD_GUI")=="ON","actual configured native build differs")
    for x in ("STARTUP_PERF_FIXTURE","ZIP_METADATA_CHECKER","LIBARCHIVE_PROBE","WEBENGINE_PROBE"):
        need(vals.get("WORKBOX_CPP_"+x,"OFF")=="OFF","unexpected extra trial "+x)
    for option in ("WORKBOX_CPP_FLUENT_STYLE","WORKBOX_CPP_FLUENT_DATAGRID","WORKBOX_CPP_FLUENT_QA"):
        need(vals.get(option,"OFF")=="OFF","unexpected active Fluent switch "+option)
    for x in ("PROFILE_INCLUDE","SPDLOG_INCLUDE"):
        need(not vals.get("WORKBOX_CPP_"+x),"unexpected extra include "+x)
    for option,enabled in (("XLSX_EXPORT_TRIAL",mode in ("final_xlsx_on","merge_guard_xlsx_on","registered_owner_xlsx_on")),("MATERIAL_CHECK_TRIAL",mode in ("final_material_on","merge_guard_material_on","registered_owner_material_on"))):
        need(vals.get("WORKBOX_CPP_"+option,"OFF")==("ON" if enabled else "OFF"),"wrong actual trial switch "+option)
    owner_on=mode=="registered_owner_owner_on"
    need(vals.get("WORKBOX_CPP_REGISTERED_WORKSPACE_WIN_QA","OFF")==("ON" if owner_on else "OFF"),
         "wrong registered owner QA switch")
    qa=vals.get("WORKBOX_CPP_REGISTERED_WIN_QA_ROOT","")
    if owner_on:
        qa_path=Path(qa)
        need(qa_path.is_absolute() and qa_path.parent.resolve(strict=True)==Path(os.environ["RUNNER_TEMP"]).resolve(strict=True)
             and re.fullmatch(r"wb-native-owner-qa-[0-9a-f]{32}",qa_path.name) and not qa_path.exists(),
             "registered owner fresh root differs")
    else:
        need(not qa,"unexpected registered owner root in default/B trial")
    need(same_path(vals.get("Python3_EXECUTABLE") or vals["_Python3_EXECUTABLE"],python),"unexpected CTest Python")
    for module in ("Qt6","Qt6Core","Qt6Gui","Qt6Widgets","Qt6Test","Qt6Network"):
        need(same_path(vals[module+"_DIR"],qt/"lib"/"cmake"/module),"actual Qt package fallback "+module)
    return vals

def qt_proof(qt,archive):
    qt=plain_directory(qt);need(sha(archive)==QT_SHA,"Qt official archive digest differs")
    files=[qt/"bin"/("Qt6"+module+".dll") for module in ("Core","Gui","Widgets","Test","Network")]
    files.append(qt/"plugins"/"platforms"/"qoffscreen.dll")
    qmake=qt/"bin"/"qmake.exe"
    need(qmake.is_file(),"verified SDK qmake absent")
    result=subprocess.check_output([str(qmake),"-query","QT_VERSION"],text=True).strip()
    need(result=="6.8.3","SDK actual Qt version mismatch")
    return {"archive_sha256":sha(archive),"version":result,"files":{str(p.relative_to(qt)):sha(p) for p in files}}

def exe_hashes(build,mode):
    paths=sorted((Path(build)/"Release").glob("*.exe"))
    names={p.name.lower() for p in paths}
    required={"workboxcppprototype.exe","project_window_test.exe","delivery_history_test.exe",
              "delivery_history_window_test.exe","word_material_tail_test.exe","board_cross_lane_selection_test.exe"}
    if mode in GUARD_CTEST or mode in OWNER_CTEST:required.add("project_store_merge_cycle_test.exe")
    if mode=="registered_owner_owner_on":
        required|={"registered_workspace_manifest_test.exe","registered_workspace_win_window_test.exe"}
    if mode in ("final_xlsx_on","merge_guard_xlsx_on","registered_owner_xlsx_on"):required|={"project_table_export_test.exe","project_table_export_window_test.exe"}
    if mode in ("final_material_on","merge_guard_material_on","registered_owner_material_on"):required|={"material_check_window_test.exe","empty_delivery_review_window_test.exe"}
    need(required<=names,"native target executables missing: "+str(sorted(required-names)))
    return {p.name:sha(p) for p in paths}

def verify_inventory(raw,expected):
    info=json.loads(raw)
    need(info.get("kind")=="ctestInfo" and isinstance(info.get("tests"),list),"actual CTest JSON inventory required")
    tests=info["tests"];names=[x.get("name") for x in tests]
    need(len(names)==len(expected) and set(names)==set(expected),
         f"CTest name/count mismatch missing={sorted(set(expected)-set(names))} extra={sorted(set(names)-set(expected))}")
    need(all(isinstance(x.get("command"),list) and x["command"] and Path(x["command"][0]).is_file() for x in tests),
         "missing command/executable in actual built CTest inventory")

def verify_junit(path,expected):
    root=ET.parse(path).getroot();cases=root.findall(".//testcase");names=[c.get("name") for c in cases]
    need(len(names)==len(expected) and set(names)==set(expected),"JUnit missing/unexpected actual cases")
    for case in cases:
        need(all(case.find(tag) is None for tag in ("failure","error","skipped")) and
             case.get("status","run") in ("run","passed"),"failed/skipped/notrun "+str(case.get("name")))
    for node in root.iter("testsuite"):
        need(all(int(node.get(key,"0"))==0 for key in ("failures","errors","skipped","disabled")),"nonzero JUnit failed/skipped")

def suite(state,build,qt,qt_archive,python,mode,env=None):
    repo=Path(state["repo"]);build=plain_directory(build);qt=plain_directory(qt);evidence=Path(state["evidence"])
    need(mode==suite_mode(state["mode"],state["module"]),"CTest suite does not match admitted feature/module")
    expected=expected_names(mode)
    vals=validate_cache(build,repo,qt,python,mode)
    cmake=Path(vals["CMAKE_COMMAND"]).resolve(strict=True);ctest=cmake.with_name("ctest.exe")
    need(ctest.is_file(),"actual configured CMake sibling ctest is absent")
    prior=exe_hashes(build,mode);qp=qt_proof(qt,qt_archive)
    inv=evidence/"inventory.json";xml=evidence/"ctest.xml";log=build/"Testing"/"Temporary"/"LastTest.log"
    need(not any(p.exists() for p in (inv,xml,log)),"stale prior CTest evidence")
    command=[str(ctest),"--test-dir",str(build),"-C","Release"]
    raw=subprocess.check_output(command+["--show-only=json-v1"],env=env)
    with inv.open("xb") as f:f.write(raw)
    verify_inventory(raw,expected)
    shutil.copyfile(build/"CMakeCache.txt",evidence/"CMakeCache.txt")
    print("Actual native CTest inventory:",mode,len(expected))
    result=subprocess.run(command+["--verbose","--no-tests=error","--output-junit",str(xml)],env=env)
    if log.is_file():shutil.copyfile(log,evidence/"LastTest.log")
    need(result.returncode==0 and xml.is_file() and log.is_file(),"actual full CTest failed or missing evidence")
    verify_junit(xml,expected)
    need(exe_hashes(build,mode)==prior and qt_proof(qt,qt_archive)==qp,"native executable or SDK bytes changed")
    need(admitted(state["kind"],state["module"])==state,"exact source/receipt changed during tests")
    json_new(evidence/"manifest.json",dict(state=state,ctest_mode=mode,actual_count=len(expected),verified=True,
          inventory_sha256=sha(inv),junit_sha256=sha(xml),last_test_sha256=sha(log),
          cmake_cache_sha256=sha(build/"CMakeCache.txt"),cmake=str(cmake),cmake_sha256=sha(cmake),ctest_sha256=sha(ctest),
          test_executable_sha256=prior,qt=qp,python=str(python),python_sha256=sha(python),
          runner_image=os.environ.get("ImageVersion"),runner_os=os.environ.get("ImageOS")))
    print("Verified actual hostile-safe receipt",mode,len(expected))

def default_run():
    state=admitted("default")
    rt=Path(os.environ["RUNNER_TEMP"])
    mode=suite_mode(state["mode"])
    suite(state,Path(state["repo"])/".local"/"cpp-ci",Path(os.environ["WORKBOX_QT_ROOT"]),
          rt/"workbox-qtbase.7z",Path(sys.executable),mode)
    output(verified="true",head=state["head"],merge=state["merge"])

def main():
    p=argparse.ArgumentParser()
    p.add_argument("action",choices=("admit-default","default","admit-optin"))
    p.add_argument("--module",choices=("xlsx","material","owner"))
    a=p.parse_args()
    if a.action=="admit-default":admit("default")
    elif a.action=="default":default_run()
    else:admit("optin",a.module)
if __name__=="__main__":main()
