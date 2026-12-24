"""Actual #146 post-R2 opt-in MSVC Windows QA. Only exact admitted final or merge-guard marker."""
from __future__ import annotations
import argparse
import csv
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
from uuid import uuid4
import feature_qa as gate

HERE=Path(__file__).resolve().parent
COMMON=["-G","Visual Studio 18 2026","-A","x64","-DCMAKE_CONFIGURATION_TYPES=Release",
        "-DCMAKE_MSVC_RUNTIME_LIBRARY=MultiThreadedDLL","-DCMAKE_TRY_COMPILE_CONFIGURATION=Release"]
def run(args,env=None):
    print("Actual native command:",subprocess.list2cmdline([str(x) for x in args]),flush=True)
    subprocess.run([str(x) for x in args],env=env,check=True)
def tool(name):
    found=shutil.which(name);gate.need(found,"missing actual native tool "+name)
    return Path(found).resolve(strict=True)
def mkdir(path):path.mkdir(exist_ok=False);return path
def download(curl,url,dest,digest,size=None):
    gate.need(not dest.exists() and url.startswith("https://"),"stale/nonofficial download")
    run([curl,"--fail","--show-error","--silent","--location","--proto","=https","--tlsv1.2",
         "--retry","3","--output",dest,url])
    gate.need(dest.is_file() and (size is None or dest.stat().st_size==size) and gate.sha(dest)==digest,
              "official archive/hash/size differs: "+dest.name)
def verify_source_inventory(source):
    with (HERE/"official-source-files.tsv").open("r",encoding="utf-8",newline="") as file:
        rows=list(csv.DictReader(file,delimiter="\t"))
    gate.need(len(rows)==2658 and len({x["archive_relative_path"] for x in rows})==2658,"wrong official full file manifest")
    expected={}
    for row in rows:
        path=source/row["archive_relative_path"];attrs=os.lstat(path)
        gate.need(stat.S_ISREG(attrs.st_mode) and not (getattr(attrs,"st_file_attributes",0)&0x400) and
                  attrs.st_size==int(row["bytes"]) and gate.sha(path)==row["sha256"],"extracted source differs "+str(path))
        expected[row["archive_relative_path"]]=True
    actual={p.relative_to(source).as_posix() for p in source.rglob("*") if p.is_file()}
    gate.need(actual==set(expected),"extracted source inventory differs")
    return len(actual)
def path_pin(cache,key,want):
    gate.need(key in cache and gate.same_path(cache[key],want),"resolved native dependency fallback: "+key)
def compiler(build,language):
    files=list((build/"CMakeFiles").glob("*/CMake"+language+"Compiler.cmake"))
    gate.need(len(files)==1,"actual compiler identification absent/ambiguous")
    m=re.search(r'^set\(CMAKE_'+language+r'_COMPILER "([^"]+)"\)',files[0].read_text("utf-8"),re.M)
    gate.need(m is not None,"cannot find configured compiler")
    p=Path(m.group(1)).resolve(strict=True)
    gate.need(p.name.lower()=="cl.exe" and p.parent.name.lower()=="x64","not actual MSVC x64 compiler")
    return p
def verify_static_lib(lib,dumpbin,evidence):
    proofs={}
    for kind in ("headers","directives"):
        raw=subprocess.check_output([str(dumpbin),"/"+kind,str(lib)])
        target=evidence/(lib.stem+"-"+kind+".txt")
        with target.open("xb") as file:file.write(raw)
        proofs[kind]=gate.sha(target)
        if kind=="headers":
            gate.need(re.search(rb"\b8664\b\s+machine",raw,re.I) is not None and
                      re.search(rb"\b14c\b\s+machine",raw,re.I) is None,"static library not proven x64")
        else:
            gate.need(re.search(rb'/DEFAULTLIB:"?MSVCRT"?(?![A-Za-z0-9_])',raw,re.I) is not None and
                      re.search(rb'/DEFAULTLIB:"?LIBCMT',raw,re.I) is None,"static library not proven release DLL CRT")
    return dict(library=lib.name,sha256=gate.sha(lib),dumpbin=proofs)
def fetch_qt(state,lock,curl):
    root=Path(state["root"]);archive=root/"qtbase.7z";qt=root/"qt-6.8.3"
    gate.need(lock["qt"]["version"]=="6.8.3" and lock["qt"]["sha256"]==gate.QT_SHA,"wrong Qt lock")
    download(curl,lock["qt"]["url"],archive,gate.QT_SHA)
    gate.need(not qt.exists(),"stale Qt root")
    run([tool("7z.exe"),"x",archive,"-o"+str(qt),"-y"])
    os.environ["PATH"]=str(qt/"bin")+os.pathsep+os.environ["PATH"]
    os.environ["QT_PLUGIN_PATH"]=str(qt/"plugins")
    gate.qt_proof(qt,archive)
    return qt,archive
def xlsx_sdk(state,lock,cmake,curl):
    root=Path(state["root"]);evidence=Path(state["evidence"]);repo=Path(state["repo"])
    archives=mkdir(root/"archives");source=root/"source"
    for name in ("zlib","libxlsxwriter"):
        s=lock[name]
        download(curl,s["url"],archives/s["archive"],s["sha256"],s["bytes"])
    # No vendor source is executed until archive hashes, path inventories, exact licences
    # and every decoded source file have been checked.
    run([sys.executable,"-B",HERE/"verify-xlsx-dependencies.py",HERE/"xlsx-dependencies.json",
         archives,repo/"desktop-cpp"/"third_party","--extract",source])
    count=verify_source_inventory(source)
    gate.need(count==2658,"complete official source extraction differs")

    # Upstream source CMake may generate zconf.h and rename its included zconf.h.
    zsrc=source/"zlib-1.3.1";zb=root/"zlib-build";zsdk=mkdir(root/"zlib-sdk")
    run([cmake,"-S",zsrc,"-B",zb,*COMMON,"-DBUILD_SHARED_LIBS=OFF","-DZLIB_BUILD_EXAMPLES=OFF"])
    run([cmake,"--build",zb,"--config","Release","--target","zlibstatic","--parallel","1"])
    zinclude=mkdir(zsdk/"include");zlib=mkdir(zsdk/"lib")/"zlibstatic.lib"
    shutil.copyfile(zsrc/"zlib.h",zinclude/"zlib.h");shutil.copyfile(zb/"zconf.h",zinclude/"zconf.h")
    shutil.copyfile(zb/"Release"/"zlibstatic.lib",zlib)
    zcc=compiler(zb,"C")
    os.environ.pop("ZLIB_ROOT",None)
    xsrc=source/"libxlsxwriter-1.2.3";xb=root/"xlsx-build";xsdk=root/"xlsx-sdk"
    run([cmake,"-S",xsrc,"-B",xb,*COMMON,
        "-DBUILD_SHARED_LIBS=OFF","-DUSE_STATIC_MSVC_RUNTIME=OFF","-DUSE_SYSTEM_MINIZIP=OFF",
        "-DUSE_OPENSSL_MD5=OFF","-DUSE_STANDARD_TMPFILE=OFF","-DUSE_NO_MD5=OFF","-DUSE_DTOA_LIBRARY=OFF",
        "-DBUILD_TESTS=OFF","-DBUILD_EXAMPLES=OFF","-DBUILD_FUZZERS=OFF","-DIOAPI_NO_64=OFF",
        f"-DZLIB_ROOT={zsdk}",f"-DZLIB_INCLUDE_DIR={zinclude}",f"-DZLIB_LIBRARY={zlib}",
        f"-DZLIB_LIBRARY_RELEASE={zlib}","-DZLIB_USE_STATIC_LIBS=ON",f"-DCMAKE_INSTALL_PREFIX={xsdk}",
        "-DCMAKE_INSTALL_LIBDIR=lib"])
    xcache=gate.cache_values(xb);path_pin(xcache,"ZLIB_INCLUDE_DIR",zinclude)
    path_pin(xcache,"ZLIB_LIBRARY_RELEASE",zlib)
    if xcache.get("ZLIB_LIBRARY"):path_pin(xcache,"ZLIB_LIBRARY",zlib)
    run([cmake,"--build",xb,"--config","Release","--target","xlsxwriter","--parallel","1"])
    run([cmake,"--install",xb,"--config","Release","--prefix",xsdk])
    xinclude=xsdk/"include";xlib=xsdk/"lib"/"xlsxwriter.lib"
    xcc=compiler(xb,"C");gate.need(xcc.parent==zcc.parent,"zlib and xlsxwriter used different MSVC toolsets")
    dumpbin=xcc.with_name("dumpbin.exe").resolve(strict=True)
    libraries=[verify_static_lib(x,dumpbin,evidence) for x in (zlib,xlib)]
    shutil.copyfile(zb/"CMakeCache.txt",evidence/"zlib-CMakeCache.txt")
    shutil.copyfile(xb/"CMakeCache.txt",evidence/"xlsx-CMakeCache.txt")
    for name in ("zlib","libxlsxwriter"):
        s=lock[name];path=archives/s["archive"]
        gate.need(gate.sha(path)==s["sha256"],"official archive changed during compilation")
        shutil.copyfile(repo/"desktop-cpp"/"third_party"/s["product_license"],evidence/s["product_license"])
    gate.json_new(evidence/"dependency-build.json",{
        "complete_verified_source_files":count,"official_archive_sha256":{n:lock[n]["sha256"] for n in ("zlib","libxlsxwriter")},
        "licenses_sha256":{n:lock[n]["license_sha256"] for n in ("zlib","libxlsxwriter")},
        "zlib_headers_sha256":{p.name:gate.sha(p) for p in zinclude.iterdir() if p.is_file()},
        "xlsx_headers_sha256":{p.relative_to(xinclude).as_posix():gate.sha(p) for p in xinclude.rglob("*.h")},
        "msvc_c":str(xcc),"msvc_c_sha256":gate.sha(xcc),"dumpbin_sha256":gate.sha(dumpbin),"libraries":libraries})
    return zinclude,zlib,xinclude,xlib,xcc

def reader_python(root,evidence):
    # Reader only for native C++ XLSX output; both universal wheels fixed by official release hashes.
    venv=root/"reader-venv";wheelhouse=mkdir(root/"reader-wheels")
    run([sys.executable,"-B","-m","venv",venv])
    python=venv/"Scripts"/"python.exe";lock=HERE/"xlsx-reader-wheel-lock.txt"
    wheels={"openpyxl-3.1.5-py2.py3-none-any.whl":"5282c12b107bffeef825f4617dc029afaf41d0ea60823bbb665ef3079dc79de2",
            "et_xmlfile-2.0.0-py3-none-any.whl":"7a91720bc756843502c3b7504c77b8fe44217c85c537d85037f0f536151b2caa"}
    run([python,"-B","-m","pip","--isolated","--disable-pip-version-check","download","--index-url","https://pypi.org/simple",
         "--no-cache-dir","--no-deps","--only-binary=:all:","--require-hashes","--dest",wheelhouse,"-r",lock])
    gate.need({p.name:gate.sha(p) for p in wheelhouse.iterdir() if p.is_file()}==wheels,"wrong actual reader wheels")
    run([python,"-B","-m","pip","--isolated","--disable-pip-version-check","install","--no-index","--find-links",wheelhouse,
         "--no-deps","--only-binary=:all:","--require-hashes","-r",lock])
    # Run real package metadata check; this does not generate any workbook.
    run([python,"-B","-c",
         'import openpyxl, importlib.metadata as m; assert m.version("openpyxl")=="3.1.5" and m.version("et-xmlfile")=="2.0.0"'])
    gate.json_new(evidence/"reader-wheels.json",{"wheels":wheels,"python":str(python),"python_sha256":gate.sha(python),"reader_only":True})
    return python
def runtime_env(root,qt,python):
    profile=mkdir(root/"fixture-profile")
    paths={k:mkdir(profile/k.lower()) for k in ("TEMP","APPDATA","LOCALAPPDATA","HOME")}
    env=dict(os.environ,**{k:str(v) for k,v in paths.items()})
    env["TMP"]=str(paths["TEMP"]);env["QT_QPA_PLATFORM"]="offscreen";env["QT_PLUGIN_PATH"]=str(qt/"plugins")
    env["PATH"]=str(python.parent)+os.pathsep+str(qt/"bin")+os.pathsep+env["PATH"]
    env.pop("QT_SCALE_FACTOR",None)
    return env
def main():
    p=argparse.ArgumentParser();p.add_argument("--module",choices=("xlsx","material","owner"),required=True);args=p.parse_args()
    state=gate.admitted("optin",args.module);root=Path(state["root"]);evidence=Path(state["evidence"]);repo=Path(state["repo"])
    lock=gate.json_read(HERE/"xlsx-dependencies.json");cmake=tool("cmake.exe");curl=tool("curl.exe")
    qt,archive=fetch_qt(state,lock,curl)
    python=Path(sys.executable).resolve(strict=True)
    extra=[];dep_compiler=None
    if args.module=="xlsx":
        zinclude,zlib,xinclude,xlib,dep_compiler=xlsx_sdk(state,lock,cmake,curl)
        python=reader_python(root,evidence)
        extra=["-DWORKBOX_CPP_XLSX_EXPORT_TRIAL=ON","-DWORKBOX_CPP_MATERIAL_CHECK_TRIAL=OFF",
               f"-DWORKBOX_CPP_XLSXWRITER_INCLUDE={xinclude}",f"-DWORKBOX_CPP_XLSXWRITER_LIBRARY={xlib}",
               f"-DZLIB_INCLUDE_DIR={zinclude}",f"-DZLIB_LIBRARY={zlib}",f"-DZLIB_LIBRARY_RELEASE={zlib}",
               f"-DZLIB_ROOT={zinclude.parent}","-DZLIB_USE_STATIC_LIBS=ON"]
    elif args.module=="material":
        extra=["-DWORKBOX_CPP_XLSX_EXPORT_TRIAL=OFF","-DWORKBOX_CPP_MATERIAL_CHECK_TRIAL=ON"]
    else:
        gate.need(args.module=="owner" and state["mode"]=="registered_owner","unadmitted dedicated owner option")
        qa_root=Path(os.environ["RUNNER_TEMP"]).resolve(strict=True)/("wb-native-owner-qa-"+uuid4().hex)
        gate.need(not qa_root.exists(),"stale owner fixture root")
        extra=["-DWORKBOX_CPP_XLSX_EXPORT_TRIAL=OFF","-DWORKBOX_CPP_MATERIAL_CHECK_TRIAL=OFF",
               "-DWORKBOX_CPP_REGISTERED_WORKSPACE_WIN_QA=ON",f"-DWORKBOX_CPP_REGISTERED_WIN_QA_ROOT={qa_root.as_posix()}"]
        gate.json_new(evidence/"owner-root-plan.json",{"fresh_expected_root":str(qa_root),"before_provision_absent":True,
                      "same_ordinary_executable":True,"test_provisions_explicit_DACL_only_in_new_root":True,
                      "no_production_identity_or_writer":True})
    if args.module!="owner" and state["mode"]=="registered_owner":
        extra.extend(["-DWORKBOX_CPP_REGISTERED_WORKSPACE_WIN_QA=OFF","-DWORKBOX_CPP_REGISTERED_WIN_QA_ROOT="])
    # This ON matrix isolates file/export features, not Fluent integration.
    # These names are from the actual independently prepared product P/DG and
    # upstream test-only CMake patches. Bind a new actual source/inventory if
    # the UI comes first. Never silently enable a new unknown Fluent option.
    known_fluent={"WORKBOX_CPP_FLUENT_STYLE","WORKBOX_CPP_FLUENT_DATAGRID","WORKBOX_CPP_FLUENT_QA"}
    cmake_text=(repo/"desktop-cpp"/"CMakeLists.txt").read_text("utf-8")
    declared=set(re.findall(r"(?im)^\s*option\s*\(\s*(WORKBOX_CPP_FLUENT_[A-Z0-9_]+)\b",cmake_text))
    gate.need(declared<=known_fluent,"unknown Fluent option requires separate reviewed ABI/UI combination")
    disabled_fluent=sorted(declared)
    extra.extend("-D"+flag+"=OFF" for flag in disabled_fluent)
    gate.json_new(evidence/"fluent-option-isolation.json",{
        "declared_explicitly_disabled":disabled_fluent,
        "known_flags_absent_from_current_exact_source":sorted(known_fluent-declared),
        "not_combination_evidence":True})
    build=root/"build"
    run([cmake,"-S",repo/"desktop-cpp","-B",build,*COMMON,"-DWORKBOX_CPP_BUILD_GUI=ON","-DBUILD_TESTING=ON",
         "-DWORKBOX_CPP_STARTUP_PERF_FIXTURE=OFF","-DWORKBOX_CPP_ZIP_METADATA_CHECKER=OFF",
         "-DWORKBOX_CPP_LIBARCHIVE_PROBE=OFF","-DWORKBOX_CPP_WEBENGINE_PROBE=OFF",
         "-DWORKBOX_CPP_PROFILE_INCLUDE=","-DWORKBOX_CPP_SPDLOG_INCLUDE=",
         f"-DCMAKE_PREFIX_PATH={qt}",f"-DQt6_DIR={qt/'lib'/'cmake'/'Qt6'}",f"-DPython3_EXECUTABLE={python}",*extra])
    mode=gate.suite_mode(state["mode"],args.module)
    vals=gate.validate_cache(build,repo,qt,python,mode)
    gate.need(vals["CMAKE_GENERATOR"]=="Visual Studio 18 2026","actual CMake generator fallback")
    for flag in known_fluent:
        gate.need(vals.get(flag,"OFF")=="OFF","unexpected active Fluent combination "+flag)
    if args.module=="owner":
        gate.need(Path(vals["WORKBOX_CPP_REGISTERED_WIN_QA_ROOT"]).resolve(strict=False)==qa_root and not qa_root.exists(),
                  "configured owner root differs before actual provisioning")
    cc=compiler(build,"CXX")
    if args.module=="xlsx":
        path_pin(vals,"ZLIB_INCLUDE_DIR",zinclude);path_pin(vals,"ZLIB_LIBRARY_RELEASE",zlib)
        if vals.get("ZLIB_LIBRARY"):path_pin(vals,"ZLIB_LIBRARY",zlib)
        path_pin(vals,"WORKBOX_CPP_XLSXWRITER_INCLUDE",xinclude);path_pin(vals,"WORKBOX_CPP_XLSXWRITER_LIBRARY",xlib)
        gate.need(cc.parent==dep_compiler.parent,"native WorkBox and static dependencies used different MSVC toolsets")
    run([cmake,"--build",build,"--config","Release","--parallel","1","--verbose"])
    gate.json_new(evidence/"compiler.json",{"actual_msvc_x64":str(cc),"sha256":gate.sha(cc),"cmake":str(cmake),"cmake_sha256":gate.sha(cmake)})
    gate.suite(state,build,qt,archive,python,mode,runtime_env(root,qt,python))
    gate.output(verified="true",head=state["head"],merge=state["merge"])
if __name__=="__main__":main()
