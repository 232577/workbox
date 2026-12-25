"""One-use actual Windows functional Fluent compatibility only.

No previous visual/performance result is counted for this new product tree.
Reuse the existing exact upstream 391-source verifier and strict post-R2 native
CTest machinery, without invoking any old A/B/perf/screenshot runner.
"""
from __future__ import annotations
import argparse,csv,hashlib,importlib.util,os,stat,sys,shutil
from pathlib import Path
import feature_qa as gate
import optin_qa as native

def upstream_reader(repo):
    path=repo/"desktop-cpp"/"tests"/"fluent_product_hosted_gate.py"
    # The whole raw desktop-cpp source/test subtree has already passed the
    # exact gate, including this existing locked dependency verifier.
    raw=gate.git(repo,"show","HEAD:desktop-cpp/tests/fluent_product_hosted_gate.py")
    gate.need(path.read_bytes().replace(b"\r\n",b"\n")==raw.replace(b"\r\n",b"\n"),
              "existing upstream verifier identity differs")
    spec=importlib.util.spec_from_file_location("workbox_existing_fluent_source_verifier",path)
    gate.need(spec is not None and spec.loader is not None,"existing source verifier unavailable")
    mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod)
    gate.need(mod.UPSTREAM=="227764dba3dcd33db393c7640a0d8642d89b1e38" and
              mod.SOURCE_MANIFEST_SHA=="839d315670ee85e3a3a202e566993c16c2bb53d03cb61bd5c12713cda732e19e",
              "reviewed upstream source contract changed")
    return mod

def manifest_snapshot(repo,upstream):
    # Hash the reviewed Git object rather than a platform checkout projection.
    rel=upstream.SOURCE_MANIFEST
    raw=gate.git(repo,"show","HEAD:"+rel)
    raw_sha=hashlib.sha256(raw).hexdigest()
    gate.need(raw_sha==upstream.SOURCE_MANIFEST_SHA and b"\r" not in raw and
              raw.count(b"\n")==392 and raw.endswith(b"\n"),"locked raw Git manifest SHA differs")
    path=repo/rel
    info=os.lstat(path)
    gate.need(stat.S_ISREG(info.st_mode) and not (getattr(info,"st_file_attributes",0)&0x400),
              "locked manifest checkout is not an ordinary regular file")
    checkout=path.read_bytes()
    gate.need(checkout==raw or checkout==raw.replace(b"\n",b"\r\n"),
              "locked manifest checkout differs beyond exact whole-file EOL projection")
    gate.need(not gate.git(repo,"status","--porcelain","--",rel),"locked manifest checkout is dirty")
    checkout_eol="LF" if checkout==raw else "CRLF"
    eol=gate.g(repo,"ls-files","--eol","--",rel)
    gate.need(eol.split()[:2]==["i/lf","w/"+checkout_eol.lower()],"Git manifest EOL attribution differs")
    return raw,{"raw_git_blob":gate.g(repo,"rev-parse","HEAD:"+rel),"raw_sha256":raw_sha,
                "raw_bytes":len(raw),"checkout_sha256":hashlib.sha256(checkout).hexdigest(),
                "checkout_bytes":len(checkout),"checkout_eol":checkout_eol,"git_eol":eol}

def stage_manifest(repo,root,evidence,upstream):
    raw,receipt=manifest_snapshot(repo,upstream)
    manifest=root/"locked-FluentQtSource.tsv"
    gate.need(not os.path.lexists(manifest),"canonical manifest path already exists")
    with manifest.open("xb") as f:f.write(raw)
    gate.need(manifest.read_bytes()==raw and gate.sha(manifest)==upstream.SOURCE_MANIFEST_SHA,
              "canonical manifest write differs")
    gate.json_new(evidence/"upstream-manifest-admission.json",receipt)
    print("Actual locked upstream raw/checkout manifest:",receipt,flush=True)
    return manifest,receipt

def verify_manifest(repo,manifest,upstream,prior):
    raw,receipt=manifest_snapshot(repo,upstream)
    gate.need(receipt==prior,"locked manifest checkout changed during QA")
    info=os.lstat(manifest)
    gate.need(stat.S_ISREG(info.st_mode) and not (getattr(info,"st_file_attributes",0)&0x400) and
              manifest.read_bytes()==raw and gate.sha(manifest)==upstream.SOURCE_MANIFEST_SHA,
              "canonical manifest bytes changed")

def verify_vendor(vendor,manifest):
    with manifest.open(encoding="utf-8",newline="") as f:rows=list(csv.DictReader(f,delimiter="\t"))
    expected={r["path"]:r["sha256"] for r in rows}
    gate.need(len(rows)==len(expected)==391,"wrong exact upstream file set")
    actual={}
    for p in vendor.rglob("*"):
        info=os.lstat(p)
        gate.need(not (getattr(info,"st_file_attributes",0)&0x400),"upstream input reparse point")
        if p.is_dir():continue
        gate.need(stat.S_ISREG(info.st_mode),"upstream input special/nonregular")
        actual[p.relative_to(vendor).as_posix()]=gate.sha(p)
    gate.need(actual==expected,"actual upstream input bytes/files changed")
    return expected

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--module",choices=("fluent","datagrid"),required=True)
    a=ap.parse_args();state=gate.admitted("optin",a.module)
    gate.need(state["mode"] in ("functional","functional_retry","functional_manifest_retry","functional_delivery_diagnostic",gate.ROUND_GATE),"wrong feature marker for functional compatibility")
    root=Path(state["root"]);evidence=Path(state["evidence"]);repo=Path(state["repo"])
    lock=gate.json_read(Path(__file__).resolve().parent/"xlsx-dependencies.json")
    qt,archive=native.fetch_qt(state,lock,native.tool("curl.exe"))
    python=Path(sys.executable).resolve(strict=True)
    env=native.runtime_env(root,qt,python)
    env["PYTHONDONTWRITEBYTECODE"]="1"
    upstream=upstream_reader(repo)
    source,manifest_receipt=stage_manifest(repo,root,evidence,upstream)
    # Existing reviewed exact-public-commit extraction, no new provider or
    # unverified fallback. This invokes only acquisition, NOT its visual/perf main.
    vendor=upstream.stage_upstream(root,source,env)
    verify_manifest(repo,source,upstream,manifest_receipt)
    prior=verify_vendor(vendor,source)
    grid=a.module=="datagrid";build=root/"build";cmake=native.tool("cmake.exe")
    native.run([cmake,"-S",repo/"desktop-cpp","-B",build,*native.COMMON,
         "-DWORKBOX_CPP_BUILD_GUI=ON","-DBUILD_TESTING=ON",
         "-DWORKBOX_CPP_STARTUP_PERF_FIXTURE=OFF","-DWORKBOX_CPP_ZIP_METADATA_CHECKER=OFF",
         "-DWORKBOX_CPP_LIBARCHIVE_PROBE=OFF","-DWORKBOX_CPP_WEBENGINE_PROBE=OFF",
         "-DWORKBOX_CPP_PROFILE_INCLUDE=","-DWORKBOX_CPP_SPDLOG_INCLUDE=",
         "-DWORKBOX_CPP_XLSX_EXPORT_TRIAL=OFF","-DWORKBOX_CPP_MATERIAL_CHECK_TRIAL=OFF",
         "-DWORKBOX_CPP_FLUENT_STYLE=ON","-DWORKBOX_CPP_FLUENT_DATAGRID="+("ON" if grid else "OFF"),
         "-DFETCHCONTENT_FULLY_DISCONNECTED=ON",f"-DWORKBOX_CPP_FLUENT_SOURCE_DIR={vendor}",
         f"-DCMAKE_PREFIX_PATH={qt}",f"-DQt6_DIR={qt/'lib'/'cmake'/'Qt6'}",
         f"-DPython3_EXECUTABLE={python}"],env=env)
    mode=gate.suite_mode(state["mode"],a.module)
    vals=gate.validate_cache(build,repo,qt,python,mode)
    gate.need(gate.same_path(vals["WORKBOX_CPP_FLUENT_SOURCE_DIR"],vendor) and vals.get("FETCHCONTENT_FULLY_DISCONNECTED")=="ON",
              "actual approved Fluent source resolution/disconnect differs")
    cc=native.compiler(build,"CXX")
    native.run([cmake,"--build",build,"--config","Release","--parallel","1","--verbose"],env=env)
    gate.json_new(evidence/"compiler.json",{"actual_msvc_x64":str(cc),"sha256":gate.sha(cc),"cmake":str(cmake),"cmake_sha256":gate.sha(cmake)})
    # All original packaged license/notice bits and complete vendor input source
    # are verified, including after native compilation (no product source writes).
    verify_manifest(repo,source,upstream,manifest_receipt)
    gate.need(verify_vendor(vendor,source)==prior,"upstream source drift")
    licenses={}
    for name in upstream.NOTICES:
        product=build/"Release"/"third-party-notices"/"FluentQt"/name
        gate.need(product.is_file() and gate.sha(product)==prior[name],"actual ordinary notice changed "+name)
        dest=evidence/"licenses"/name;dest.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(product,dest)
        licenses[name]=gate.sha(dest)
    gate.json_new(evidence/"upstream-functional-source.json",{
        "upstream":upstream.UPSTREAM,"source_manifest_sha256":gate.sha(source),"source_files":len(prior),
        "source_raw_bytes":sum(p.stat().st_size for p in vendor.rglob("*") if p.is_file()),
        "actual_ordinary_notices":licenses,"fluent_style":True,"datagrid":grid,
        "xlsx":False,"material":False,"performance_or_cosmetic_remeasurement":False,
        "actual_windows_qpa":"offscreen","ordinary_exe_sha256":gate.sha(build/"Release"/"WorkBoxCppPrototype.exe")})
    gate.suite(state,build,qt,archive,python,mode,env)
    verify_manifest(repo,source,upstream,manifest_receipt)
    gate.need(verify_vendor(vendor,source)==prior,"upstream input drift during CTest")
    gate.output(verified="true",head=state["head"],merge=state["merge"])

if __name__=="__main__":main()
