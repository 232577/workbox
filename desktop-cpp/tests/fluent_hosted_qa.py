"""One admitted official QA run, real Qt widgets, no changes to the product checkout."""
from __future__ import annotations
import csv, hashlib, json, os, re, shutil, struct, subprocess, sys
from pathlib import Path, PurePosixPath

HERE=Path(__file__).resolve().parent
SHA='227764dba3dcd33db393c7640a0d8642d89b1e38'
URL='https://github.com/calvinhxx/Fluent-Qt.git'
MARKERS={f'test: verify #146 FluentQt picker-layout diagnostic ({p})':p for p in ('windows','offscreen')}
FILE_LOCKS={
'fluent-adapter.patch':'6d635036667c73553270ec6840b91d848af4646236948000578ac24f3a5ba952',
'fluent-upstream-files.tsv':'50b44ce90257a1d6dcffdb5bf19442229af12c4344e67cbc095c8bd23bc56b9d',
}
BASE='5c4e2897bcbcc919e767a0b2a877a17052826f89'
EXPECTED_PARENT='d998182d2a5700a5064730d9c7d59e33c8774472'  # replaced only after parent run terminal; fail closed until reviewed
GIT_SHA=re.compile(r'^[0-9a-f]{40}$')
BASENAME='workbox-fluent-source-qa'
SHOTS={'board-1200.png':'board-wide','board-910.png':'board-mid','board-660.png':'board-compact',
       'board-details.png':'board-selected-details','list.png':'list-after-batch-state-change'}
UPSTREAM_COUNT=388

def check(ok,what):
    if not ok: raise RuntimeError(what)
def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()
def call(args,cwd,env=None,timeout=120):
    return subprocess.check_output([str(x) for x in args],cwd=cwd,env=env,timeout=timeout,stderr=subprocess.STDOUT)
def git(root,*args):
    return call(['git','-C',root,*args],root)
def ident(root,ref):
    return git(root,'rev-parse',ref).decode().strip()
def rawparents(root,ref):
    return [line[7:] for line in git(root,'cat-file','commit',ref).decode('utf-8').split('\n\n')[0].splitlines() if line.startswith('parent ')]
def allow_rel(s):
    p=PurePosixPath(s)
    check(s==p.as_posix() and not p.is_absolute() and '..' not in p.parts and '.git' not in p.parts and ':' not in s and '\\' not in s,s)
    return p
def tree(root,ref,prefixes=()):
    items={}
    for record in filter(None,git(root,'ls-tree','-r','-z',ref,'--',*prefixes).split(b'\0')):
        m,n=record.split(b'\t');mode,kind,oid=m.decode().split()
        n=n.decode('utf-8');allow_rel(n)
        check(n not in items and mode in {'100644','100755'} and kind=='blob','Unsupported or duplicate tracked source type')
        items[n]=oid
    return items
def extract(root,items,dest,expected_sha=None):
    # No checkout, smudge filters, hooks, archive extract, or executing upstream scripts.
    with subprocess.Popen(['git','-C',str(root),'cat-file','--batch'],stdin=subprocess.PIPE,stdout=subprocess.PIPE) as proc:
        for name,oid in sorted(items.items()):
            proc.stdin.write(oid.encode()+b'\n');proc.stdin.flush()
            actual,kind,sz=proc.stdout.readline().decode().split()
            check(actual==oid and kind=='blob','Git object identity differs')
            b=proc.stdout.read(int(sz));check(len(b)==int(sz) and proc.stdout.read(1)==b'\n','Truncated Git object')
            check(hashlib.sha1(b'blob '+str(len(b)).encode()+b'\0'+b).hexdigest()==oid,'Git blob digest differs')
            if expected_sha is not None:check(hashlib.sha256(b).hexdigest()==expected_sha[name],name+' SHA-256 mismatch')
            p=dest/allow_rel(name);p.parent.mkdir(parents=True,exist_ok=True)
            with p.open('xb') as f:f.write(b)
        proc.stdin.close();check(proc.wait()==0,'Git cat-file failed')

def admitted(root,head,event_base):
    check(GIT_SHA.fullmatch(head),'Unexpected PR metadata')
    title=git(root,'show','-s','--format=%s',head).decode('utf-8').strip()
    if title not in MARKERS: return None
    check(os.environ.get('RUNNER_OS')=='Windows' and os.environ.get('RUNNER_ARCH')=='X64' and struct.calcsize('P')==8,'Require official hosted Windows x64')
    check(GIT_SHA.fullmatch(EXPECTED_PARENT) and rawparents(root,head)==[EXPECTED_PARENT],'Not direct reviewed post-R1 successor')
    merge=ident(root,'HEAD')
    check(rawparents(root,merge)==[BASE,head] and merge==os.environ.get('GITHUB_SHA'),'Actual hosted merge parents differ')
    check(event_base in {BASE,'c298e53d6a46f22f8ebfb28ca781f11bd7bd19e8'},'Unrecognized base event metadata')
    expected={'desktop-cpp/tests/fluent_hosted_qa.py','desktop-cpp/tests/fluent-adapter.patch',
              '.github/workflows/cpp-prototype.yml'}
    changed=set(git(root,'diff','--name-only',EXPECTED_PARENT,head,'--').decode().splitlines())
    check(changed==expected,'Unreviewed changed path(s)')
    check(ident(root,EXPECTED_PARENT+':desktop-cpp/tests/fluent-adapter.patch')=='bc51a2d63a1edaf5cfdda102da494a3ea9b9fd27' and
          ident(root,EXPECTED_PARENT+':desktop-cpp/tests/fluent_hosted_qa.py')=='57ef1bf6deffa65ffd2a6638b3dfbe98d3cff1be' and
          ident(root,'HEAD:desktop-cpp/tests/fluent-upstream-files.tsv')=='756ce862cdcb2405ffda32c197764321dd4a3e89',
          'Previous failure candidate or immutable 388-file manifest differs')
    for p in ('desktop-cpp/src','desktop-cpp/CMakeLists.txt','desktop-cpp/tests/project_window_test.cpp','desktop-cpp/tests/create_fixture.py'):
        check(ident(root,'HEAD:'+p)==ident(root,EXPECTED_PARENT+':'+p),'Ordinary workload changed: '+p)
    pins={'desktop-cpp/src':'38b2c441866571a24a3bedf2ce904246bc3fb9bc',
          'desktop-cpp/CMakeLists.txt':'d1f081e890a49285990960b7d677dd50938d842c',
          'desktop-cpp/src/project_store.cpp':'fd10f64b9611448fa96e859f8375fcc6adb37d5e',
          'desktop-cpp/tests/anonymous_word_board_test.cpp':'0278f97c2b38ac3c78e8045e16d9afe37bd4398d',
          'desktop-cpp/tests/run_anonymous_word_board.py':'64313bb496fea6e84bb365f40cbd755cd24d2819',
          'desktop-cpp/src/prototype_window.cpp':'60829227306585769d7f9f2bdc21344204bc0c3f',
          'desktop-cpp/tests/startup_comparison.py':'e77484100a9725e829bb64df88c21b76938a1722',
        'desktop-cpp/tests/create_fixture.py':'f331aca61a7fa20a4343d518368eabb73017203f',
          'desktop-cpp/tests/project_window_test.cpp':'5922f59882a370259c131810d1372ebc4d435f05',
          'workbox':'c2e118fd37184bd00069e9ab416f694a453e2515','requirements-lock.txt':'d7e86456b55e591117d69e9e3cc6e7d9de8ae1d5'}
    for p,val in pins.items():check(ident(root,'HEAD:'+p)==val,'Unexpected frozen input: '+p)
    for name,val in FILE_LOCKS.items():
        # Do not trust worktree line-ending conversion: extraction later uses raw commit blobs.
        check(hashlib.sha256(git(root,'show','HEAD:desktop-cpp/tests/'+name)).hexdigest()==val,'Hosted candidate input differs: '+name)
    return MARKERS[title],head,merge

def source_stage(root,work,upstream,remote):
    src=work/'source';src.mkdir()
    items=tree(root,'HEAD',('desktop-cpp','workbox'))
    extract(root,items,src)
    tab=src/'desktop-cpp/tests/fluent-upstream-files.tsv'
    with tab.open(encoding='utf-8',newline='') as f: rows=list(csv.DictReader(f,delimiter='\t'))
    check(len(rows)==UPSTREAM_COUNT and len({r['path'] for r in rows})==UPSTREAM_COUNT,'Incomplete approved upstream manifest')
    expected={r['path']:r['upstream_git_blob'] for r in rows}
    hashes={r['path']:r['sha256'] for r in rows}
    manifest_blobs=tree(upstream,remote,tuple(expected))
    check(manifest_blobs==expected,'Upstream source inventory or Git IDs differ')
    check(ident(upstream,remote)==SHA,'Unpinned source commit')
    vendor=src/'desktop-cpp/third_party/FluentQt';vendor.mkdir(parents=True)
    extract(upstream,expected,vendor,hashes)
    # Build candidate only in this throwaway source copy; ordinary project and R0 stay byte-identical.
    adapter=src/'desktop-cpp/tests/fluent-adapter.patch'
    git(src,'apply','--check',adapter)
    git(src,'apply',adapter)
    return src,vendor

def receipt_file(out,name,data):
    (out/name).write_text(json.dumps(data,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
def logged(args,root,env,log,seconds):
    try:
        with log.open('xb') as handle:
            p=subprocess.run([str(x) for x in args],cwd=root,env=env,stdout=handle,stderr=subprocess.STDOUT,timeout=seconds)
    finally:
        if log.name in {'plain-picker-interaction.log','upstream-interaction.log'} and log.exists():
            # Only fixed anonymous probe lines, no arbitrary build logs or paths.
            print('BEGIN '+log.name,flush=True)
            lines=log.read_text(encoding='utf-8',errors='replace').splitlines()
            for line in [v for v in lines if v.startswith(('PICKER_DIAG ','PICKER_ASSERT ','UPSTREAM_ASSERT '))][:80]:
                print(line[:600],flush=True)
            print('END '+log.name,flush=True)
    check(p.returncode==0,str(log.name)+' failed with exit '+str(p.returncode))

def capture(exe,source,fixture,out,platform,candidate,base_env):
    out.mkdir()
    db=out/'run-fixture.db';shutil.copyfile(fixture,db);before=sha(db)
    env=base_env.copy()
    for key in list(env):
        if key.startswith('WORKBOX_CPP_') or key.startswith('QT_'):
            env.pop(key)
    env.update(QT_QPA_PLATFORM=platform,PYTHONUTF8='1',
               WORKBOX_CPP_BOARD_SCREENSHOT_PREFIX=str(out/'board'),WORKBOX_CPP_TEST_SCREENSHOT=str(out/'list.png'))
    env['WORKBOX_CPP_FLUENT_AB_OUT' if candidate else 'WORKBOX_CPP_UI_BASELINE_OUT']=str(out)
    logged([exe,db],source,env,out/'window-tests.log',130)
    check(sha(db)==before==sha(fixture)==sha(out/'input-fixture.db'),'Unexpected fixture mutation')
    shots={}
    for fn,state in SHOTS.items():
        png=out/fn;side=out/(fn+'.json');data=png.read_bytes();meta=json.loads(side.read_text(encoding='utf-8'))
        check(meta['scope']==('anonymous-test-FluentQt-QWidget-grab' if candidate else 'anonymous-test-QWidget-grab')
              and meta['state']==state and meta['platform']==platform and meta['qt']=='6.8.3' and meta['fixture_sha256']==before,fn+' invalid capture identity')
        check(data[:16]==b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR' and struct.unpack('>II',data[16:24])==(meta['image_width'],meta['image_height']),fn+' invalid PNG')
        check(all(meta[k]>0 for k in ('logical_dpi_x','logical_dpi_y','pixmap_device_pixel_ratio','logical_width','logical_height')),'Invalid render metrics')
        check(any(v['visible'] and v['first_selectable_visible'] for v in meta['viewports']),fn+' lacks visible data')
        shots[fn]={'metadata':meta,'png_sha256':sha(png),'sidecar_sha256':sha(side)}
    return shots

def semantic_compare(a,b):
    for name in SHOTS:
        x,y=a[name]['metadata'],b[name]['metadata']
        for k in ('platform','logical_width','logical_height','logical_dpi_x','logical_dpi_y','pixmap_device_pixel_ratio','fixture_sha256'):
            check(x[k]==y[k],name+' differs: '+k)
        def rows(z):
            return [(v['accessible_name'],v['visible'],v['rows'],sorted(v['selected_titles']),
                     ((v['first_selectable_visible']['fixture_title'], v['first_selectable_visible']['visual_row'])
                      if v['first_selectable_visible'] else None))
                    for v in z['viewports']]
        check(rows(x)==rows(y),name+' row/selection/scroll anchor drift')

def main():
    root=HERE.parents[1];head=os.environ['FLUENT_EVENT_HEAD'];event_base=os.environ['FLUENT_EVENT_BASE']
    gate=admitted(root,head,event_base)
    if gate is None:return
    platform,head,merge=gate
    check(sys.argv[1:] in ([], ['--admit-only']), 'Unexpected candidate runner argument')
    if sys.argv[1:] == ['--admit-only']:
        with open(os.environ['GITHUB_OUTPUT'],'a',encoding='utf-8') as o:o.write('admitted=true\n')
        print('Exact source job admitted; no Qt SDK, upstream source or build accessed yet.')
        return
    temp=Path(os.environ['RUNNER_TEMP']).resolve();qt=Path(os.environ['WORKBOX_QT_ROOT']).resolve()
    check(qt==temp/'workbox-qt-6.8.3' and sha(temp/'workbox-qtbase.7z')=='41688269fac0565db956c66d9eecae777d16197e0c02cd81b88640c1f5d73d3f','Unverified Qt SDK')
    work=temp/BASENAME;work.mkdir()
    out=work/'evidence';out.mkdir()
    receipt_file(out,'admission.json',{'scope':'GitHub hosted Windows test; no personal desktop','platform':platform,'head':head,'merge':merge,'source_tree':ident(root,'HEAD:desktop-cpp/src'),'upstream':SHA,'complete':False})
    with open(os.environ['GITHUB_OUTPUT'],'a',encoding='utf-8') as o:o.write('admitted=true\n')
    upstream=work/'upstream';upstream.mkdir()
    env=os.environ.copy();env.update(GIT_TERMINAL_PROMPT='0',GCM_INTERACTIVE='Never',GIT_NO_REPLACE_OBJECTS='1')
    for key in ('GITHUB_TOKEN','GH_TOKEN','GIT_ASKPASS','SSH_ASKPASS'):env.pop(key,None)
    call(['git','init','-q'],upstream,env)
    # Fetch ONE pinned public commit through Git; no submodules, no worktree checkout,
    # no credential persistence, no separate package/platform/library downloads.
    call(['git','-c','credential.helper=','-c','core.autocrlf=false','fetch','--depth','1','--no-tags','--no-recurse-submodules',URL,SHA],upstream,env,120)
    src,vendor=source_stage(root,work,upstream,'FETCH_HEAD')
    # Keep exact upstream notices and every original blob identity in output.
    shutil.copyfile(src/'desktop-cpp/tests/fluent-upstream-files.tsv',out/'upstream-files.tsv')
    for p in ('LICENSE','THIRD_PARTY_NOTICES.md','TRADEMARKS.md','third_party/fonts/inter/LICENSE.txt',
              'third_party/fonts/inter/README.md','third_party/icons/fluentui-system-icons/LICENSE.txt',
              'third_party/icons/fluentui-system-icons/NOTICE.txt','third_party/icons/fluentui-system-icons/README.md'):
        dst=out/'licenses'/p;dst.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(vendor/p,dst)
    # Explicitly isolated new build. No WebEngine, Gallery, Spatial, examples or package fetching.
    build=work/'build'
    b_env=os.environ.copy()
    b_env['PATH']=str(qt/'bin')+os.pathsep+b_env['PATH']
    # This separate job has its own runner; rebuild only the known original
    # QWidget regression executable from unmodified source, rather than
    # sharing its earlier ordinary-job binary or rerunning all ordinary tests.
    original_source=work/'original-source';original_source.mkdir()
    extract(root,tree(root,'HEAD',('desktop-cpp','workbox')),original_source)
    # Same dedicated probe in the original and candidate, but never patch
    # original product code, original regression driver or the Git checkout.
    for name in ('src/fluent_picker_visibility_probe.hpp','tests/fluent_plain_picker_control.cpp'):
        to=original_source/'desktop-cpp'/name
        check(not to.exists(),'Would overwrite original source: '+name)
        shutil.copyfile(src/'desktop-cpp'/name,to)
    with (original_source/'desktop-cpp/CMakeLists.txt').open('a',encoding='utf-8') as cm:
        cm.write('\nadd_executable(workbox_plain_picker_control tests/fluent_plain_picker_control.cpp)\n'
                 'target_link_libraries(workbox_plain_picker_control PRIVATE workbox_prototype_window Qt6::Test)\n'
                 'target_include_directories(workbox_plain_picker_control PRIVATE src)\n'
                 'target_compile_features(workbox_plain_picker_control PRIVATE cxx_std_20)\n'
                 'target_compile_options(workbox_plain_picker_control PRIVATE /utf-8)\n')
    original_build=work/'original-build'
    logged(['cmake','-S',original_source/'desktop-cpp','-B',original_build,'-A','x64',
            '-DCMAKE_TRY_COMPILE_CONFIGURATION=Release','-DCMAKE_PREFIX_PATH='+str(qt),
            '-DWORKBOX_CPP_WEBENGINE_PROBE=OFF','-DBUILD_TESTING=ON',
            '-DFETCHCONTENT_FULLY_DISCONNECTED=ON'],original_source,b_env,out/'original-configure.log',120)
    def verify_qt_cache(folder):
        cache=(folder/'CMakeCache.txt').read_text(encoding='utf-8')
        for name in ('Qt6_DIR','Qt6Widgets_DIR','Qt6Test_DIR'):
            val=re.search(r'^'+name+r':PATH=(.+)$',cache,re.M)
            check(val and Path(val[1].strip()).resolve().is_relative_to(qt),'Unexpected Qt installation: '+name)
    verify_qt_cache(original_build)
    logged(['cmake','--build',original_build,'--config','Release','--target','project_window_test','workbox_plain_picker_control','--parallel','1'],
           original_source,b_env,out/'original-build.log',240)
    orig=original_build/'Release/project_window_test.exe'
    check(orig.is_file(),'Original Windows window test did not build')
    original_sha=sha(orig)
    plain_probe=original_build/'Release/workbox_plain_picker_control.exe'
    check(plain_probe.is_file(),'Original picker comparison test did not build')
    plain_probe_sha=sha(plain_probe)
    logged(['cmake','-S',src/'desktop-cpp','-B',build,'-A','x64',
            '-DCMAKE_TRY_COMPILE_CONFIGURATION=Release','-DCMAKE_PREFIX_PATH='+str(qt),
            '-DWORKBOX_CPP_FLUENT_QA=ON','-DWORKBOX_CPP_WEBENGINE_PROBE=OFF','-DBUILD_TESTING=ON',
            '-DFETCHCONTENT_FULLY_DISCONNECTED=ON','-DFLUENT_QT_BUILD_GALLERY=OFF','-DFLUENT_QT_BUILD_SPATIAL=OFF',
            '-DFLUENT_QT_BUILD_EXAMPLES=OFF','-DFLUENT_QT_BUILD_TESTS=OFF'],src,b_env,out/'configure.log',120)
    verify_qt_cache(build)
    logged(['cmake','--build',build,'--config','Release','--target','workbox_fluent_window_qa','--parallel','1'],src,b_env,out/'build.log',540)
    exe=build/'Release/workbox_fluent_window_qa.exe';check(exe.is_file(),'Actual compiled candidate missing')
    captured_sha=sha(exe)
    fixture=out/'frozen-source.db'
    logged([sys.executable,'-B',src/'desktop-cpp/tests/create_fixture.py',fixture,'--extra-projects','695'],src,b_env,out/'fixture.log',45)
    test_env={k:v for k,v in b_env.items() if not k.startswith(('WORKBOX_CPP_', 'QT_'))}
    test_env['QT_QPA_PLATFORM']=platform
    fixture_before=sha(fixture)
    probe_inputs=work/'probe-inputs';probe_inputs.mkdir()
    failures=[]
    # Execute both probes even if one fails (but never continue over mutated input).
    for label,command,source_dir in (
        ('plain-picker-interaction',[plain_probe],original_source),
        ('upstream-interaction',[exe,'--fluent-upstream-contract'],src)):
        case=probe_inputs/(label+'.db');shutil.copyfile(fixture,case)
        check(sha(case)==fixture_before,'Different input prior to picker probe')
        try:
            logged(command+[case],source_dir,test_env,out/(label+'.log'),45)
        except (RuntimeError,subprocess.TimeoutExpired) as exc:
            failures.append(label)
            print('PICKER_PROBE_FAILED '+label,flush=True)
        check(sha(case)==fixture_before==sha(fixture),'Picker probe modified anonymous fixture')
    check(not failures,'Picker interaction probe failed: '+','.join(failures))
    # Fresh snapshots from same bytes, same hosted runner and requested backend. No fallback.
    ordinary=capture(orig,original_source,fixture,out/'ordinary',platform,False,b_env)
    candidate=capture(exe,src,fixture,out/'fluent',platform,True,b_env)
    semantic_compare(ordinary,candidate)
    logged(['ctest','--test-dir',build,'-C','Release','-R','^cpp_fluent_window_qa$','--output-on-failure'],src,test_env,out/'full-window-contract.log',300)
    check('100% tests passed, 0 tests failed out of 1' in (out/'full-window-contract.log').read_text(encoding='utf-8',errors='replace'),'Expected candidate group did not run exactly once')
    check(sha(exe)==captured_sha and sha(orig)==original_sha and sha(plain_probe)==plain_probe_sha,'Executable changed during QA')
    receipt_file(out,'manifest.json',{'complete':True,'scope':'hosted anonymous QWidget render; not personal desktop',
        'platform':platform,'head':head,'merge':merge,'upstream':SHA,'upstream_file_count':UPSTREAM_COUNT,
        'prototype_source_tree':ident(root,'HEAD:desktop-cpp/src'),'adapter_sha256':FILE_LOCKS['fluent-adapter.patch'],
        'ordinary_exe_sha256':original_sha,'original_plain_picker_exe_sha256':plain_probe_sha,'original_same_job_rebuild':True,'fluent_exe_sha256':captured_sha,'fixture_sha256':sha(fixture),
        'ordinary':ordinary,'fluent':candidate,'same_fixture':True,'same_capture_platform_dpi_state':True,
        'native_windows_window':platform=='windows','ordinary_product_unchanged':True,
        'full_candidate_window_contract':'PASS','upstream_interaction':'PASS','original_picker_interaction':'PASS','picker_compatibility':'PASS: anonymous Qt dialog attach/open/reject/cancel; full IN03 intake covered separately by ordinary regression, no actual Word submission in this candidate probe','runner_image':os.environ.get('ImageVersion'),
        'run_id':os.environ['GITHUB_RUN_ID'],'run_attempt':os.environ['GITHUB_RUN_ATTEMPT']})
    print('COMPLETE: 388 verified upstream sources, original/candidate same-fixture QWidget snapshots with semantic state, candidate window contract PASS, platform='+platform)
if __name__=='__main__':
    main()
