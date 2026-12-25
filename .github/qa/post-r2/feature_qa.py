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
    "functional": "test: verify #146 three-function continuation native contracts",
    "functional_retry": "test: retry #146 functional native contracts after PJ04 fixture close",
    "functional_manifest_retry": "test: retry #146 functional native contracts with canonical FluentQt manifest",
    "functional_delivery_diagnostic": "test: diagnose #146 native delivery fallback failure only",
    "round_storage_guard": "test: verify #146 intake round storage class guard",
}
NATIVE = {
    "group1": ("9e66591491f8ec8f7f76d14e63e9a32355b5e398", "854056521fa4cf3f7ec6c104e0ae83397ac942d5"),
    "final": ("0ca657073229ab49bc16d153a030226c1f293cb9", "7a97e66960f7496f8e0217bd1ad7f17b8e3be610"),
    "merge_guard": ("df305f189968f696bb2d13691a9114eaf44961cb", "d818b923d78759449205bd7b6d532a75687badd3"),
    "functional": ("725aa1c711c53d8c868521fc6bb5c0a8538e19cb", "5fa8bce1fc6486804d2408e03f72dc41a43159b9"),
    "functional_retry": ("06904f657f32564a238273fe168a0af0972279b3", "5fa8bce1fc6486804d2408e03f72dc41a43159b9"),
    "functional_manifest_retry": ("06904f657f32564a238273fe168a0af0972279b3", "5fa8bce1fc6486804d2408e03f72dc41a43159b9"),
    "functional_delivery_diagnostic": ("224fc5e6a329d76b8c59e65a20b9b245ffa5cace", "5fa8bce1fc6486804d2408e03f72dc41a43159b9"),
    "round_storage_guard": ("c68c8b5bf3123eed1863a9cb2129a57ea0ba2b10", "3a9b40e5526f08ff4a6fd05a148323d3ab47b55c"),
}
ALLOWED = {
    "group1": {WORKFLOW, REL+"feature_qa.py", REL+"ctest-expected.json", REL+"gate-lock.json"},
    "final": {WORKFLOW, REL+"gate-lock.json", REL+"feature_qa.py", REL+"optin_qa.py", REL+"xlsx-dependencies.json",
              REL+"verify-xlsx-dependencies.py", REL+"official-source-files.tsv", REL+"xlsx-reader-wheel-lock.txt"},
    "merge_guard": {WORKFLOW, REL+"gate-lock.json", REL+"feature_qa.py", REL+"optin_qa.py", REL+"ctest-expected.json"},
    "functional": {WORKFLOW, REL+"gate-lock.json", REL+"feature_qa.py", REL+"ctest-expected.json", REL+"functional_ui_compat.py"},
    "functional_retry": {WORKFLOW, REL+"gate-lock.json", REL+"feature_qa.py", REL+"functional_ui_compat.py"},
    "functional_manifest_retry": {WORKFLOW, REL+"gate-lock.json", REL+"feature_qa.py"},
    "functional_delivery_diagnostic": {WORKFLOW, REL+"gate-lock.json", REL+"feature_qa.py", REL+"functional_ui_compat.py"},
    "round_storage_guard": {WORKFLOW, REL+"gate-lock.json", REL+"feature_qa.py", REL+"ctest-expected.json", REL+"functional_ui_compat.py"},
}
GUARD_PREVIOUS_B = {'head': '428b9fd5aeca818e9321db6a5e4ff4622a77b933', 'head_tree': '62b26a24db6dd50971b7b852a146dfa61a7b89e3', 'signed_merge': '4977bb437c1eb0ff4fbca5a8407373a3894aea44', 'signed_merge_tree': '625df955528d087108d40785caac977dee7c2532'}
GUARD_PRODUCT_TREE = "755607ad15f277cc20c73b6f96fb47d6e9ecdab4"
GUARD_PRODUCT_PATHS = {'desktop-cpp/CMakeLists.txt': '6312083fbb0c148a5aa3299ee00d69b09dc00a4e', 'desktop-cpp/src/project_store.cpp': '276290f1db15944ada6c31c0e3d628ae508201e0', 'desktop-cpp/tests/project_store_merge_cycle_test.cpp': '29619f139faac07be30bb355abecb27a701eb1be', 'desktop-cpp/tests/run_project_store_merge_cycle.py': 'a006ddbd81153121db48160f2c19b4aca0f68c50'}
GUARD_ACTUAL_BASE = "5c4e2897bcbcc919e767a0b2a877a17052826f89"
GUARD_EVENT_BASES = ["5c4e2897bcbcc919e767a0b2a877a17052826f89", "c298e53d6a46f22f8ebfb28ca781f11bd7bd19e8"]
GUARD_CTEST = {"merge_guard_default": ("final_default", 44), "merge_guard_xlsx_on": ("final_xlsx_on", 46), "merge_guard_material_on": ("final_material_on", 46)}
GUARD_OLD_INVENTORY_SHA256 = "c4412c61541a194565ccc6793e973c69ee78bc5a7c08c5ddbb3e908e918ee666"
# Exact reviewed local chain, including the forward-only restoration of the failed A.
FUNCTIONAL_A_HEAD = '50d12b89eaa034342b1000b017453dd275bbbf11'
FUNCTIONAL_A_PRODUCT = '159c3a62be8d51c482fab0cdb88b53ef6d4ed042'
FUNCTIONAL_A_TREE = 'dc63af9b4f73112a15a97ace700054a53b4de897'
FUNCTIONAL_B101 = 'b101025592fe2f93d25b56576441d56a9a59fdf2'
FUNCTIONAL_TREES = ['c7c44907f01adaa726c1c66d8780946729e56d8a', 'f3584e008ec4e3831f1496b040b7253ac79f927d', '60f5c6bacb75803323f9915cf974113277c0465b', 'd8f55df68556d79691de88148a97fa9c7afb0fa1']
FUNCTIONAL_PATHS = [{'.github/qa/post-r2/ctest-expected.json': '8b70a09e09d12ddd897f9237aecac1a730ee45e2', '.github/qa/post-r2/feature_qa.py': '02a48b81c624f79f1ef8ac4fa37a28fa2bc3a9fe', '.github/qa/post-r2/gate-lock.json': '44385d84df8496a21e6fc28ce0d1fc4529cf9179', '.github/qa/post-r2/optin_qa.py': '6a582f3e9ee087a3eb71bb8d5b19ebf38b639fa0', '.github/workflows/cpp-prototype.yml': 'c75aff8668f006ec2d056cb3ac6a388a95dc892f', 'desktop-cpp/CMakeLists.txt': '6312083fbb0c148a5aa3299ee00d69b09dc00a4e', 'desktop-cpp/src/main.cpp': '5765d4c41b0e534db36e22fcb79d8e6d79f7c2fd', 'desktop-cpp/src/project_store.cpp': '276290f1db15944ada6c31c0e3d628ae508201e0', 'desktop-cpp/src/project_store.hpp': 'fa4860d0052795e4d6bf741aae320804429f5386', 'desktop-cpp/src/prototype_window.cpp': '38f0c2cd0060c8de808f7a7e3d30e535f1939b52', 'desktop-cpp/src/prototype_window.hpp': 'ee42c2ad09352e079c15052404e8254bee71e965', 'desktop-cpp/src/registered_workspace_manifest.cpp': None, 'desktop-cpp/src/registered_workspace_manifest.hpp': None, 'desktop-cpp/src/registered_workspace_win.cpp': None, 'desktop-cpp/src/registered_workspace_win.hpp': None, 'desktop-cpp/src/registered_workspace_win_config.hpp.in': None, 'desktop-cpp/tests/registered_workspace_manifest_test.cpp': None, 'desktop-cpp/tests/registered_workspace_win_window_test.cpp': None, 'desktop-cpp/tests/run_registered_workspace_win_entry.py': None}, {'desktop-cpp/CMakeLists.txt': 'f4c4e1009cc1bde112f3093784421a66f06c5af1', 'desktop-cpp/src/anonymous_word_drop_widget.cpp': 'ebb51a99d7a82df15158d1ef3efe6ef81222ac3e', 'desktop-cpp/src/project_store.cpp': '6f87a044189ba032ba8110a8e4e6e4cd33c8e977', 'desktop-cpp/src/project_store.hpp': '1569034889bd429c85446a817aa74b69e27c0f15', 'desktop-cpp/src/word_material_name.hpp': '6170147337669ca7fe39e1ca869c0dde87ab710b', 'desktop-cpp/tests/anonymous_word_board_test.cpp': '42c8ce77c3cc1c844a0d9bd4c1477874a7fc821f', 'desktop-cpp/tests/run_anonymous_word_board.py': '4be347d3c94d93820982e0e211d4705688ed49b4', 'desktop-cpp/tests/run_word_annotation.py': '2d4a8df5d60db7607f40286e06824f4dff1e1852', 'desktop-cpp/tests/word_annotation_test.cpp': '456670a7c394c9e6a3b62ff232e065a360605f37'}, {'desktop-cpp/CMakeLists.txt': '48647ed41ba7baab80ef6c93afe6d398d00647b2', 'desktop-cpp/src/anonymous_word_board.cpp': '6b576a83133fe963a798e0bec9eb8ff588195ced', 'desktop-cpp/src/anonymous_word_board.hpp': 'b7ec59413f08667d34a368f31cb677a982c2f1c3', 'desktop-cpp/src/anonymous_word_drop_widget.cpp': 'a23a457c388a83aa7ce397dd1af954cab91a7ea9', 'desktop-cpp/src/anonymous_word_drop_widget.hpp': '31c0370b5eff7d1bb71e9819e596c9273277eadc', 'desktop-cpp/src/durable_ordinary_intake.cpp': '98ec8d76a4e55382bbdefdd0ce3aa6f1178eb411', 'desktop-cpp/src/durable_ordinary_intake.hpp': '4c1f0ce8ea2fe92090a64c559a1b4eda95d3a9f2', 'desktop-cpp/src/project_store.cpp': '2b571f939ca2f2abc923d5ad9b73d3293254c6ae', 'desktop-cpp/src/project_store.hpp': '574502eecc6204718a27bf4b1e7b235fcf7dc86c', 'desktop-cpp/tests/anonymous_word_board_test.cpp': '6684dca8efc17632711a82bb9204427917d2d08a', 'desktop-cpp/tests/durable_ordinary_intake_test.cpp': 'faf6649cdc00b9e7bc51e660d7d322a047ef0ce3', 'desktop-cpp/tests/durable_word_two_slots_test.cpp': '69e0bd9f1ede31f4b3d2d8abd2e821c2992633c8', 'desktop-cpp/tests/run_anonymous_word_board.py': '797a56e8b5366f5bda07637aadaa006140a62313', 'desktop-cpp/tests/run_durable_ordinary_intake.py': '5b9a5a44c9e4874a5add27e049213e1846c37a17'}, {'desktop-cpp/CMakeLists.txt': 'c460622f08d994bb3139ff355399868d570f8606', 'desktop-cpp/src/project_store.cpp': '7d654e0e7cfa1bfc8855146c8426b21d44ce0509', 'desktop-cpp/src/project_store.hpp': '8c692956a8b53dd33ee7e0c8f43ddecc47741ec4', 'desktop-cpp/src/prototype_window.cpp': '77722a719b8c6c52de66c955a3f017d14f49139f', 'desktop-cpp/tests/fluent_workspace_product_test.cpp': 'cf5fdf1b7751af7e76074bbda2cf9d7c4ad77c6e', 'desktop-cpp/tests/pj04_due_filter_store_test.cpp': 'cbe13b8e8722eed41d2b8b994a9e8ac57c94b95f', 'desktop-cpp/tests/pj04_due_filter_window_test.cpp': 'bc3c36830f99cb3e7de39b3d1e2b3ff3ca5c75e3', 'desktop-cpp/tests/run_pj04_due_filter.py': 'c4c0f9a06564980e8d9347a41e98e776c8209944'}]
FUNCTIONAL_OLD_INVENTORY = 'e2001d50526988459a3e0f84be05642bdcc1d11bfaf745046bc1ebb2e30fdbb9'
FUNCTIONAL_NEW = set(['cpp_board_multiple_words_restart', 'cpp_board_open_word_annotation_restart', 'cpp_durable_two_word_slot_contract', 'cpp_native_durable_multiple_words', 'cpp_open_word_annotation_projection', 'cpp_project_due_filter_contract'])
FUNCTIONAL_CTEST = {
    "functional_default": ("merge_guard_default", 50, set()),
    "functional_xlsx_on": ("merge_guard_xlsx_on", 52, set()),
    "functional_material_on": ("merge_guard_material_on", 52, set()),
    "functional_fluent_on": ("merge_guard_default", 51, {"cpp_fluent_workspace_product"}),
    "functional_datagrid_on": ("merge_guard_default", 52, {"cpp_fluent_workspace_product","cpp_fluent_datagrid_product"}),
}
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

def verify_functional_product(repo,cfg):
    need(cfg["actual_base"]==GUARD_ACTUAL_BASE and sorted(cfg["allowed_event_bases"])==sorted(GUARD_EVENT_BASES),
         "functional exact original main/event metadata mismatch")
    chain=cfg.get("functional_chain")
    need(isinstance(chain,list) and len(chain)==4 and
         all(isinstance(x,str) and SHA40.fullmatch(x) for x in chain) and len(set(chain))==4,
         "unbound functional commit chain")
    need(cfg["product_sha"]==chain[-1] and cfg["product_parent_sha"]==chain[-2] and
         cfg["product_tree"]==FUNCTIONAL_TREES[-1] and cfg["product_parent_tree"]==FUNCTIONAL_TREES[-2],
         "functional final product differs from admitted chain")
    need(parents(repo,FUNCTIONAL_A_HEAD)==[FUNCTIONAL_A_PRODUCT] and
         parents(repo,FUNCTIONAL_A_PRODUCT)==[FUNCTIONAL_B101] and
         g(repo,"rev-parse",FUNCTIONAL_A_HEAD+"^{tree}")==FUNCTIONAL_A_TREE and
         g(repo,"rev-parse",FUNCTIONAL_B101+"^{tree}")==FUNCTIONAL_TREES[0],
         "actual failed A history or last green stable ancestor differs")
    parent=FUNCTIONAL_A_HEAD
    for commit,tree,paths in zip(chain,FUNCTIONAL_TREES,FUNCTIONAL_PATHS):
        need(parents(repo,commit)==[parent] and g(repo,"rev-parse",commit+"^{tree}")==tree,
             "functional restoration or stage direct parent/tree differs")
        changed=set(git(repo,"diff","--no-renames","--name-only","-z",parent,commit,"--").decode("utf-8").split("\0"))-{""}
        need(changed==set(paths),"functional stage path set differs")
        for path,oid in paths.items():
            item=git(repo,"ls-tree","-z",commit,"--",path)
            want=b"" if oid is None else ("100644 blob "+oid+"\t"+path+"\0").encode("utf-8")
            need(item==want,"functional stage raw blob differs: "+path)
        parent=commit

# Retry only the already exercised real functional marker. No weakening
# of the 50-test default receipt or the four independent opt-in suites.
RETRY_FAILED_MARKER = '9e715b23a3d2720f1693656e96c5569364c62b89'
RETRY_FAILED_TREE = '3767d91729e86edfe3511b29bbe48768edef7a5f'
RETRY_FAILED_LOCK_SHA = '1b1440c8ab515be44eae85228e3ea04eaaf7c5995e71d7039c4e4dba7d12560c'
RETRY_FIX_TREE = '8a21648bd5bfed97aa0ca325a364f3b36c87be05'
RETRY_FIX_PATH = 'desktop-cpp/tests/run_pj04_due_filter.py'
RETRY_FIX_BLOB = 'fdcba5776859e25701f6b6440802b1ce9e2f904e'
def verify_functional_retry_product(repo,cfg):
    need(cfg.get("previous_functional_marker")==RETRY_FAILED_MARKER and
         cfg.get("previous_functional_lock_sha256")==RETRY_FAILED_LOCK_SHA and
         cfg["product_parent_sha"]==RETRY_FAILED_MARKER and cfg["product_parent_tree"]==RETRY_FAILED_TREE and
         cfg["product_tree"]==RETRY_FIX_TREE,"not the exact reviewed PJ04 fixture close successor")
    prior_raw=git(repo,"show",RETRY_FAILED_MARKER+":"+REL+"gate-lock.json")
    need(hashlib.sha256(prior_raw).hexdigest()==RETRY_FAILED_LOCK_SHA,"prior actual functional marker lock differs")
    prior=json.loads(prior_raw)
    need(prior.get("bound") is True and prior.get("mode")=="functional" and
         prior["functional_chain"]==cfg.get("functional_chain") and
         prior["actual_base"]==cfg["actual_base"] and prior["allowed_event_bases"]==cfg["allowed_event_bases"],
         "retry does not inherit exact prior reviewed functional chain/main")
    verify_functional_product(repo,prior)
    need(parents(repo,RETRY_FAILED_MARKER)==[prior["product_sha"]] and
         g(repo,"rev-parse",RETRY_FAILED_MARKER+"^{tree}")==RETRY_FAILED_TREE,
         "earlier actual failed marker history differs")
    need(parents(repo,cfg["product_sha"])==[RETRY_FAILED_MARKER] and
         g(repo,"rev-parse",cfg["product_sha"]+"^{tree}")==RETRY_FIX_TREE,
         "fixture cleanup fix is not the exact direct successor")
    changed=set(git(repo,"diff","--no-renames","--name-only","-z",RETRY_FAILED_MARKER,cfg["product_sha"],"--").decode("utf-8").split("\0"))-{""}
    need(changed=={RETRY_FIX_PATH},"fixture cleanup fix changed another path")
    need(git(repo,"ls-tree","-z",cfg["product_sha"],"--",RETRY_FIX_PATH)==
         ("100644 blob "+RETRY_FIX_BLOB+"\t"+RETRY_FIX_PATH+"\0").encode("utf-8"),
         "reviewed actual fixture cleanup bytes differ")
    need(g(repo,"rev-parse",RETRY_FAILED_MARKER+":desktop-cpp/src")==cfg["src_tree"]==
         g(repo,"rev-parse",cfg["product_sha"]+":desktop-cpp/src"),
         "fixture retry must not change product source")

# Retry the same exact actual post-PJ04 branch after the isolated P/DG
# manifest provenance failures. The failed run remains in history, the five
# native test inventories and ordinary product/Python trees are unchanged.
MANIFEST_RETRY_FAILED_MARKER = 'f075585f610de83d09596d91e8128bc9bb183843'
MANIFEST_RETRY_FAILED_TREE = '9c305643b16e6192355771264b7b847611311cf4'
MANIFEST_RETRY_FAILED_LOCK_SHA = 'd180dacb59964d36ab236fedef77d45506e046ceda0dda07774b62548643391f'
MANIFEST_RETRY_FIX = '9774938d6c3e7f0a1a0a5f8e49dfb40b31ed7366'
MANIFEST_RETRY_FIX_TREE = '75239f5fb2653b85af6a2467c9e3fd354220b431'
MANIFEST_RETRY_FIX_PATH = REL+"functional_ui_compat.py"
MANIFEST_RETRY_FIX_BLOB = '171f8a9af24fc43e91f8c16f566b2bbc2d89c614'
def verify_functional_manifest_retry_product(repo,cfg):
    need(cfg.get("previous_functional_retry_marker")==MANIFEST_RETRY_FAILED_MARKER and
         cfg.get("previous_functional_retry_lock_sha256")==MANIFEST_RETRY_FAILED_LOCK_SHA and
         cfg["product_parent_sha"]==MANIFEST_RETRY_FAILED_MARKER and
         cfg["product_parent_tree"]==MANIFEST_RETRY_FAILED_TREE and
         cfg["product_sha"]==MANIFEST_RETRY_FIX and cfg["product_tree"]==MANIFEST_RETRY_FIX_TREE,
         "not the exact reviewed FluentQt manifest provenance successor")
    prior_raw=git(repo,"show",MANIFEST_RETRY_FAILED_MARKER+":"+REL+"gate-lock.json")
    need(hashlib.sha256(prior_raw).hexdigest()==MANIFEST_RETRY_FAILED_LOCK_SHA,
         "prior actual PJ04 repair marker lock differs")
    prior=json.loads(prior_raw)
    need(prior.get("bound") is True and prior.get("mode")=="functional_retry" and
         prior["functional_chain"]==cfg.get("functional_chain") and
         all(prior[key]==cfg[key] for key in ("actual_base","allowed_event_bases","desktop_cpp_tree",
             "src_tree","workbox_tree","requirements_blob")),
         "manifest retry does not inherit the exact prior functional/PJ04/main source contract")
    verify_functional_retry_product(repo,prior)
    need(parents(repo,MANIFEST_RETRY_FAILED_MARKER)==[prior["product_sha"]] and
         g(repo,"rev-parse",MANIFEST_RETRY_FAILED_MARKER+"^{tree}")==MANIFEST_RETRY_FAILED_TREE,
         "actual earlier manifest failure marker history differs")
    need(parents(repo,MANIFEST_RETRY_FIX)==[MANIFEST_RETRY_FAILED_MARKER] and
         g(repo,"rev-parse",MANIFEST_RETRY_FIX+"^{tree}")==MANIFEST_RETRY_FIX_TREE,
         "manifest provenance fix is not the exact direct successor")
    changed=set(git(repo,"diff","--no-renames","--name-only","-z",
                    MANIFEST_RETRY_FAILED_MARKER,MANIFEST_RETRY_FIX,"--").decode("utf-8").split("\0"))-{""}
    need(changed=={MANIFEST_RETRY_FIX_PATH},"manifest provenance fix changed another path")
    need(git(repo,"ls-tree","-z",MANIFEST_RETRY_FIX,"--",MANIFEST_RETRY_FIX_PATH)==
         ("100644 blob "+MANIFEST_RETRY_FIX_BLOB+"\t"+MANIFEST_RETRY_FIX_PATH+"\0").encode("utf-8"),
         "reviewed canonical manifest admission gate bytes differ")
    for name,expected in (("desktop-cpp",cfg["desktop_cpp_tree"]),("desktop-cpp/src",cfg["src_tree"])):
        need(g(repo,"rev-parse",MANIFEST_RETRY_FAILED_MARKER+":"+name)==expected==
             g(repo,"rev-parse",MANIFEST_RETRY_FIX+":"+name),"manifest retry changed native product/test source")

# Diagnostic only: the actual b84fe material-ON fallback failed after the old
# 25-second window, and the separate Python timer case failed. Do not treat
# a repeat success as a repair or move any product/A2 code in this gate.
DELIVERY_DIAGNOSTIC_PREVIOUS = {
    "head": "b84fe65ebdad145e6191aa7555a8d047e1f87693",
    "head_tree": "4bb47e7bcf31885e4081fa5d78e5fcaaa02550f6",
    "signed_merge": "849fc57159b8ba6a1651eef028a55741b5329220",
    "signed_merge_tree": "c87f1d1c587c73e8f10d50f5ee68d3169ffc5447",
    "gate_lock_sha256": "5045e54865b98c2bf1110e3f295a0c458d9e82f525bc2960d22f66539608216a",
    "native_run": "51700935745",
    "native_job": "159826952849",
    "native_artifact": "17816476310",
    "native_artifact_sha256": "64150f86a2e60644b02dd28b2334e39c943c11f7ba18e4ec52d0760cc4a17881",
    "native_raw_log_sha256": "4cf5a7097216734c1f927e9b174b0f6d7d829a97419e8d4c0ed4cfbf63c523b5",
    "native_failed_case": "cpp_delivery_board_fallback",
    "native_returncode": 17,
    "native_actual_passed": 51,
    "native_actual_total": 52,
    "ordinary_run": "51700935744",
    "ordinary_failed_job": "159821902626",
    "ordinary_failed_case": "tests/team_delivery/test_live_site_gateway.py::test_desktop_timer_updates_own_tasks_without_manual_refresh",
    "ordinary_artifact_sha256": "c316e92c740e51908453546e5d1003c90a9e1ec6bb7930a48eca780bc4fc59b2",
    "native_artifact_bytes": 28103,
    "ordinary_artifact": "17815281900",
    "ordinary_artifact_bytes": 28244,
    "ordinary_raw_log_sha256": "78f9d6fca20d45edf3437c9fd2b8a61dc4120e5f530bdb6a1bff4d985ae64ffd",
    "ordinary_actual_passed": 1157,
    "ordinary_actual_total": 1158
}
DELIVERY_DIAGNOSTIC_PRODUCT_TREE = '6c25fae91ad26751b4d54305e568780988c5c6d1'
DELIVERY_DIAGNOSTIC_PRODUCT_PATHS = {
    "desktop-cpp/experiments/delivery_transaction_bridge_test.cpp": (
        "b24606d62ae16bac8f2673493dc7d2e25bc42214", "16d75d1f9d76a48905bdafd55bc0743271f5eb6d"),
    "desktop-cpp/experiments/delivery_transaction_reference.py": (
        "99b146517bc78dbc72011b00c8648ac5987830c9", "6ab4fcf7544e97c77d07ff38e9f9404fd7bad078"),
}
def verify_functional_delivery_diagnostic_product(repo,cfg):
    before=DELIVERY_DIAGNOSTIC_PREVIOUS
    product=cfg["product_sha"]
    need(cfg.get("diagnostic_only") is True and cfg.get("previous_actual_failure")==before and
         cfg["product_parent_sha"]==before["head"] and cfg["product_parent_tree"]==before["head_tree"] and
         cfg["product_tree"]==DELIVERY_DIAGNOSTIC_PRODUCT_TREE,
         "not the exact reviewed diagnostic-only successor of the actual native/ordinary failures")
    prior_raw=git(repo,"show",before["head"]+":"+REL+"gate-lock.json")
    need(hashlib.sha256(prior_raw).hexdigest()==before["gate_lock_sha256"],
         "prior actual b84fe functional manifest marker lock differs")
    prior=json.loads(prior_raw)
    need(prior.get("bound") is True and prior.get("mode")=="functional_manifest_retry" and
         prior["functional_chain"]==cfg.get("functional_chain") and
         all(prior[key]==cfg[key] for key in ("actual_base","allowed_event_bases","src_tree","workbox_tree","requirements_blob")),
         "diagnostic must inherit exact prior functional/PJ04/manifest and Python source")
    verify_functional_manifest_retry_product(repo,prior)
    need(parents(repo,before["head"])==[prior["product_sha"]] and
         g(repo,"rev-parse",before["head"]+"^{tree}")==before["head_tree"],
         "actual earlier b84fe marker history differs")
    need(parents(repo,product)==[before["head"]] and
         g(repo,"rev-parse",product+"^{tree}")==DELIVERY_DIAGNOSTIC_PRODUCT_TREE,
         "delivery diagnostic not exact direct test-only successor")
    changed=set(git(repo,"diff","--no-renames","--name-only","-z",before["head"],product,"--").decode("utf-8").split("\0"))-{""}
    need(changed==set(DELIVERY_DIAGNOSTIC_PRODUCT_PATHS),"delivery diagnostic changed any other path")
    for path,(old_blob,new_blob) in DELIVERY_DIAGNOSTIC_PRODUCT_PATHS.items():
        for ref,oid in ((before["head"],old_blob),(product,new_blob)):
            need(git(repo,"ls-tree","-z",ref,"--",path)==
                 ("100644 blob "+oid+"\t"+path+"\0").encode("utf-8"),
                 "reviewed original/diagnostic test bytes differ: "+path)
    need(g(repo,"rev-parse",before["head"]+":desktop-cpp")==prior["desktop_cpp_tree"] and
         g(repo,"rev-parse",product+":desktop-cpp")==cfg["desktop_cpp_tree"],
         "diagnostic must change only the two exact native test blobs")
    for name in ("desktop-cpp/src","desktop-cpp/CMakeLists.txt","workbox","requirements-lock.txt"):
        need(g(repo,"rev-parse",before["head"]+":"+name)==g(repo,"rev-parse",product+":"+name),
             "delivery diagnostic changed product/Python path: "+name)

# Next independent narrow product guard; prior actual delivery diagnostic and
# ordinary RED are evidence, not a fix, and remain in the previous immutable marker.
ROUND_PREVIOUS = {'head': '41c6ac411b35cf8890f5b36990a815444b69bb85', 'head_tree': 'ead8d447865e00bb450f91728eebd03593dd34ae', 'signed_merge': '0d57e9d74fc3793c7e3e589bb803b8efb3f94cae', 'signed_merge_tree': '6381309ea5b7401544deb0144302fabfcc449457', 'gate_lock_sha256': '71eadb4e41e2ae57dd7805328bf9151424380b10e655eea784b1f27c9ee0a57d', 'material_diagnostic': {'run': '51706702988', 'job': '159845845226', 'actual_passed': 52, 'actual_total': 52, 'prior_failed_case': 'cpp_delivery_board_fallback', 'result': 'not_reproduced_not_fixed', 'diagnostic_artifact': {'id': 17817538913, 'size': 32312, 'digest': 'sha256:76f02fb6119b8f5de4a3d98f4475aa7c600f08e6ebb19565a7e207e6f374bc37'}, 'raw_log_sha256': 'd475973f1bbd20e84aa0273e496a8f9984c5ad84653c99d94e2703a2f2a94aac'}, 'ordinary_red': {'run': '51706703022', 'job': '159840723826', 'actual_jobs_passed': 5, 'actual_jobs_total': 6, 'failed_case': 'tests/team_delivery/test_live_site_gateway.py::test_desktop_timer_updates_own_tasks_without_manual_refresh', 'actual_failed_shard_passed': 1157, 'actual_failed_shard_total': 1158, 'artifact': {'id': 17817427613, 'size': 28463, 'digest': 'sha256:992f50eb5fbf7192ad8abd391bcab816292130c436ecc18cac334dcf3ab46365'}, 'raw_log_sha256': 'a9872903c307b7398ee560890876764647e7f9246908f20a366712ed26821723', 'result': 'actual_failure_not_fixed'}, 'product_package_sha256': 'd93eea5d47a4ebc3b7f4f5a6b40bec5b16b54da20b38cc034272b9d40b2257f6', 'independent_review_zip_sha256': '160c07e8ffda2150b45bdea46542a2e26532bdc7da1fcf5250b82bcabe419db9'}
ROUND_PRODUCT_TREE = '6560d5c3630c358fc08d60523b3bb912c417ccff'
ROUND_PRODUCT_PATHS = {'desktop-cpp/CMakeLists.txt': ('c460622f08d994bb3139ff355399868d570f8606', '979e5f56f6a2efb4ec8922e3bfaa632855d289a5'), 'desktop-cpp/src/project_store.cpp': ('7d654e0e7cfa1bfc8855146c8426b21d44ce0509', '8d388a4109335ae1453e8832517d0b69ea862eaa'), 'desktop-cpp/tests/project_intake_round_storage_class_test.cpp': (None, '7aef2c48dfef923d92ba2997c8aec90f051b6ffd'), 'desktop-cpp/tests/run_project_intake_round_storage_class.py': (None, 'ea1b9298711d8ed8b18d2dbe9aef35e2916c5b7f')}
ROUND_GATE = "round_storage_guard"
ROUND_TEST = "cpp_project_intake_round_storage_class"
ROUND_CTEST = {'round_storage_guard_default': ('functional_default', 51), 'round_storage_guard_xlsx_on': ('functional_xlsx_on', 53), 'round_storage_guard_material_on': ('functional_material_on', 53), 'round_storage_guard_fluent_on': ('functional_fluent_on', 52), 'round_storage_guard_datagrid_on': ('functional_datagrid_on', 53)}
ROUND_OLD_INVENTORY_SHA256 = '700d43083db48a6792996f728842c362477c7d6fb52efa21fdfe66b1b8bd238e'
ROUND_BIND_RECEIPT = "prior_review_disposition_sha256"
ROUND_ORDINARY_CI_BLOB = "3d8c47635553d0ede7485ad3d8f0a394a672259d"

def verify_round_storage_guard_product(repo,cfg):
    before=ROUND_PREVIOUS
    product=cfg.get("product_sha")
    need(cfg.get("bound") is True and isinstance(product,str) and SHA40.fullmatch(product) and
         isinstance(cfg.get(ROUND_BIND_RECEIPT),str) and SHA64.fullmatch(cfg[ROUND_BIND_RECEIPT]),
         "unbound round guard or absent independently reviewed prior failure disposition receipt")
    need(cfg.get("previous_round_parent")==before and cfg["product_parent_sha"]==before["head"] and
         cfg["product_parent_tree"]==before["head_tree"] and cfg["product_tree"]==ROUND_PRODUCT_TREE and
         (cfg["desktop_cpp_tree"],cfg["src_tree"])==NATIVE[ROUND_GATE] and
         cfg["actual_base"]==GUARD_ACTUAL_BASE and cfg["allowed_event_bases"]==GUARD_EVENT_BASES and
         cfg.get("claims_prior_failures_fixed") is False,
         "not exact reviewed round-storage product successor or prior evidence changed")
    prior_raw=git(repo,"show",before["head"]+":"+REL+"gate-lock.json")
    need(hashlib.sha256(prior_raw).hexdigest()==before["gate_lock_sha256"],
         "previous actual diagnostic marker lock differs")
    prior=json.loads(prior_raw)
    need(prior.get("bound") is True and prior.get("mode")=="functional_delivery_diagnostic" and
         prior.get("diagnostic_only") is True and prior["functional_chain"]==cfg["functional_chain"] and
         all(prior[key]==cfg[key] for key in ("actual_base","allowed_event_bases","workbox_tree","requirements_blob")),
         "old functional/PJ04/Fluent/delivery evidence and official Python must remain exact")
    verify_functional_delivery_diagnostic_product(repo,prior)
    need(parents(repo,before["head"])==[prior["product_sha"]] and
         g(repo,"rev-parse",before["head"]+"^{tree}")==before["head_tree"] and
         (g(repo,"rev-parse",before["head"]+":desktop-cpp"),g(repo,"rev-parse",before["head"]+":desktop-cpp/src"))==
         (prior["desktop_cpp_tree"],prior["src_tree"]),
         "actual previous diagnostic history/native tree differs")
    need(parents(repo,product)==[before["head"]] and g(repo,"rev-parse",product+"^{tree}")==ROUND_PRODUCT_TREE and
         (g(repo,"rev-parse",product+":desktop-cpp"),g(repo,"rev-parse",product+":desktop-cpp/src"))==NATIVE[ROUND_GATE],
         "round guard product not exact direct four-path successor")
    changed=set(git(repo,"diff","--no-renames","--name-only","-z",before["head"],product,"--").decode("utf-8").split("\0"))-{""}
    need(changed==set(ROUND_PRODUCT_PATHS),"round guard changed outside reviewed four paths")
    for path,(old_blob,new_blob) in ROUND_PRODUCT_PATHS.items():
        for ref,oid in ((before["head"],old_blob),(product,new_blob)):
            want=b"" if oid is None else ("100644 blob "+oid+"\t"+path+"\0").encode("utf-8")
            need(git(repo,"ls-tree","-z",ref,"--",path)==want,"round guard previous/new raw blob differs: "+path)

def round_compat_mode(mode):
    return ROUND_CTEST[mode][0] if mode in ROUND_CTEST else mode

def expected_names(mode,inventory=None):
    values=json_read(HERE/"ctest-expected.json") if inventory is None else inventory
    if mode in ROUND_CTEST:
        older={k:v for k,v in values.items() if k not in ROUND_CTEST}
        need(hashlib.sha256(json.dumps(older,sort_keys=True,separators=(",",":")).encode()).hexdigest()==ROUND_OLD_INVENTORY_SHA256,
             "original sixteen CTest name inventories changed")
        need(set(values)==set(older)|set(ROUND_CTEST),"missing independent round suite inventories")
        for current,(base,count) in ROUND_CTEST.items():
            before=expected_names(base,older)
            expected=values[current]
            need(len(before)==len(set(before))==count-1 and ROUND_TEST not in before and
                 expected==sorted(before+[ROUND_TEST]) and len(expected)==len(set(expected))==count,
                 "round guard must add the one reviewed test to every original native inventory")
        return values[mode]
    values={k:v for k,v in values.items() if k not in ROUND_CTEST}
    expected=values[mode]
    if mode in FUNCTIONAL_CTEST:
        prior={k:v for k,v in values.items() if k not in FUNCTIONAL_CTEST}
        need(hashlib.sha256(json.dumps(prior,sort_keys=True,separators=(",",":")).encode()).hexdigest()==FUNCTIONAL_OLD_INVENTORY,
             "exact old guard and B CTest inventories changed")
        need(set(values)==set(prior)|set(FUNCTIONAL_CTEST),"missing independent functional inventories")
        baseline,count,extra=FUNCTIONAL_CTEST[mode]
        before=prior[baseline]
        need(len(before)==len(set(before))==count-len(FUNCTIONAL_NEW)-len(extra) and
             not (set(before)&(FUNCTIONAL_NEW|extra)) and len(expected)==len(set(expected))==count and
             set(expected)==set(before)|FUNCTIONAL_NEW|extra,
             "functional must retain all actual guard names and add exactly the six reviewed tests")
        return expected
    # Existing modes retain their original exact checks without new inventory entries.
    values={k:v for k,v in values.items() if k not in FUNCTIONAL_CTEST}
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
    allowed=module in ("xlsx","material") if mode in ("final","merge_guard") else mode in ("functional","functional_retry","functional_manifest_retry","functional_delivery_diagnostic",ROUND_GATE) and module in ("xlsx","material","fluent","datagrid")
    need(allowed and env.get("POST_R2_DEFAULT_VERIFIED")=="true" and
         env.get("POST_R2_DEFAULT_MERGE")==merge and env.get("POST_R2_DEFAULT_HEAD")==head,
         "same-sha ordinary default job not verified")
    if mode in ("merge_guard","functional","functional_retry","functional_manifest_retry","functional_delivery_diagnostic",ROUND_GATE):
        need(env.get("POST_R2_DEFAULT_MODE")==mode,"same exact default mode not verified")

def suite_mode(feature,module=None):
    # Same exact existing six-new 50/52/52/51/52 inventories; mode and
    # actual bound receipt remain functional_retry and cannot use prior output.
    if feature in ("functional_retry","functional_manifest_retry","functional_delivery_diagnostic"):feature="functional"
    if feature==ROUND_GATE:
        if module is None:return ROUND_GATE+"_default"
        need(module in ("xlsx","material","fluent","datagrid"),"invalid round guard mode")
        return ROUND_GATE+"_"+module+"_on"
    if module is None:
        return {"group1":"group1_default","final":"final_default","merge_guard":"merge_guard_default","functional":"functional_default"}[feature]
    allowed=module in ("xlsx","material") if feature in ("final","merge_guard") else feature=="functional" and module in ("xlsx","material","fluent","datagrid")
    need(allowed,"invalid independent opt-in mode")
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
    if mode=="functional":verify_functional_product(repo,cfg)
    if mode=="functional_retry":verify_functional_retry_product(repo,cfg)
    if mode=="functional_manifest_retry":verify_functional_manifest_retry_product(repo,cfg)
    if mode=="functional_delivery_diagnostic":verify_functional_delivery_diagnostic_product(repo,cfg)
    if mode==ROUND_GATE:
        verify_round_storage_guard_product(repo,cfg)
        for ref in (cfg["actual_base"],cfg["product_parent_sha"],cfg["product_sha"],head,merge):
            need(g(repo,"rev-parse",ref+":.github/workflows/ci.yml")==ROUND_ORDINARY_CI_BLOB,"original ordinary six-job CI changed")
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
    state={"mode":mode,"kind":kind,"module":module,"head":head,"merge":merge,"merge_tree":g(repo,"rev-parse","HEAD^{tree}"),
            "product":cfg["product_sha"],"product_tree":cfg["product_tree"],"actual_base":cfg["actual_base"],"event_base":event_base,
            "desktop_cpp_tree":cfg["desktop_cpp_tree"],"src_tree":cfg["src_tree"],"workbox_tree":cfg["workbox_tree"],
            "requirements_blob":cfg["requirements_blob"],"merged_payload_sha256":cfg["merged_payload_sha256"],
            "marker_test_tree":g(repo,"rev-parse",head+":"+REL.rstrip("/")),"marker_workflow_blob":g(repo,"rev-parse",head+":"+WORKFLOW),
            "run_id":os.environ["GITHUB_RUN_ID"],"run_attempt":1,"lock_sha256":sha(HERE/"gate-lock.json"),
            "repo":str(repo),"root":str(root),"evidence":str(root/"evidence")}
    if mode=="functional_delivery_diagnostic":
        state.update(diagnostic_only=True,previous_actual_failure=DELIVERY_DIAGNOSTIC_PREVIOUS,
                     diagnostic_scope="A repeat success alone does not prove a fix of either prior failure.")
    if mode==ROUND_GATE:
        state.update(previous_round_parent=ROUND_PREVIOUS,claims_prior_failures_fixed=False,
                     prior_review_disposition_sha256=cfg[ROUND_BIND_RECEIPT],
                     candidate_scope="Only the reviewed intake round guard; prior diagnostic non-reproduction and ordinary RED remain evidence.")
    return state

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
    mode=round_compat_mode(mode)
    vals=cache_values(build)
    need(same_path(vals["CMAKE_HOME_DIRECTORY"],repo/"desktop-cpp") and vals["CMAKE_GENERATOR"]=="Visual Studio 18 2026" and
         vals.get("CMAKE_GENERATOR_PLATFORM","").lower()=="x64" and vals.get("BUILD_TESTING")=="ON" and
         vals.get("WORKBOX_CPP_BUILD_GUI")=="ON","actual configured native build differs")
    for x in ("STARTUP_PERF_FIXTURE","ZIP_METADATA_CHECKER","LIBARCHIVE_PROBE","WEBENGINE_PROBE"):
        need(vals.get("WORKBOX_CPP_"+x,"OFF")=="OFF","unexpected extra trial "+x)
    fluent_mode=mode in ("functional_fluent_on","functional_datagrid_on")
    grid_mode=mode=="functional_datagrid_on"
    for option,enabled in (("WORKBOX_CPP_FLUENT_STYLE",fluent_mode),("WORKBOX_CPP_FLUENT_DATAGRID",grid_mode),("WORKBOX_CPP_FLUENT_QA",False)):
        need(vals.get(option,"OFF")==("ON" if enabled else "OFF"),"wrong actual Fluent switch "+option)
    for x in ("PROFILE_INCLUDE","SPDLOG_INCLUDE"):
        need(not vals.get("WORKBOX_CPP_"+x),"unexpected extra include "+x)
    for option,enabled in (("XLSX_EXPORT_TRIAL",mode in ("final_xlsx_on","merge_guard_xlsx_on","functional_xlsx_on")),("MATERIAL_CHECK_TRIAL",mode in ("final_material_on","merge_guard_material_on","functional_material_on"))):
        need(vals.get("WORKBOX_CPP_"+option,"OFF")==("ON" if enabled else "OFF"),"wrong actual trial switch "+option)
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
    is_round=mode in ROUND_CTEST
    mode=round_compat_mode(mode)
    required={"workboxcppprototype.exe","project_window_test.exe","delivery_history_test.exe",
              "delivery_history_window_test.exe","word_material_tail_test.exe","board_cross_lane_selection_test.exe"}
    if mode in GUARD_CTEST or mode in FUNCTIONAL_CTEST:required.add("project_store_merge_cycle_test.exe")
    if mode in FUNCTIONAL_CTEST:
        required|={"word_annotation_test.exe","durable_word_two_slots_test.exe","durable_ordinary_intake_test.exe",
                   "anonymous_word_board_test.exe","pj04_due_filter_store_test.exe","pj04_due_filter_window_test.exe"}
    if mode in ("final_xlsx_on","merge_guard_xlsx_on","functional_xlsx_on"):required|={"project_table_export_test.exe","project_table_export_window_test.exe"}
    if mode in ("final_material_on","merge_guard_material_on","functional_material_on"):required|={"material_check_window_test.exe","empty_delivery_review_window_test.exe"}
    if mode in ("functional_fluent_on","functional_datagrid_on"):required.add("fluent_workspace_product_test.exe")
    if mode=="functional_datagrid_on":required.add("fluent_datagrid_product_test.exe")
    if is_round:required.add("project_intake_round_storage_class_test.exe")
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
    need(all(not any(p.get("name")=="DISABLED" and p.get("value") for p in x.get("properties",[])) for x in tests),
         "disabled configured CTest")

def verify_round_test_command(raw,repo,build,python):
    tests=json.loads(raw)["tests"]
    entries=[item for item in tests if item.get("name")==ROUND_TEST]
    need(len(entries)==1,"missing exact round fixture test")
    argv=entries[0].get("command")
    need(isinstance(argv,list) and len(argv)==4 and argv[1]=="-B" and
         same_path(argv[0],python) and same_path(argv[2],Path(repo)/"desktop-cpp/tests/run_project_intake_round_storage_class.py") and
         same_path(argv[3],Path(build)/"Release/project_intake_round_storage_class_test.exe"),
         "new actual round CTest does not invoke the reviewed fixture runner and native binary")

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
    if mode in ROUND_CTEST:verify_round_test_command(raw,repo,build,python)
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
    p.add_argument("--module",choices=("xlsx","material","fluent","datagrid"))
    a=p.parse_args()
    if a.action=="admit-default":admit("default")
    elif a.action=="default":default_run()
    else:admit("optin",a.module)
if __name__=="__main__":main()
