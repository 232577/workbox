"""One admitted official QA run, real Qt widgets, no changes to the product checkout."""
from __future__ import annotations
import csv, hashlib, json, os, re, shutil, struct, subprocess, sys, sqlite3
from pathlib import Path, PurePosixPath

HERE=Path(__file__).resolve().parent
SHA='227764dba3dcd33db393c7640a0d8642d89b1e38'
URL='https://github.com/calvinhxx/Fluent-Qt.git'
MARKERS={f'test: verify #146 FluentQt CTest-result verifier ({p})':p for p in ('windows','offscreen')}
FILE_LOCKS={
'fluent-adapter.patch':'2d3631ec478d0e7a7ed63960d551003c4dc137eb450b68167dd969d5b355a556',
'fluent-upstream-files.tsv':'50b44ce90257a1d6dcffdb5bf19442229af12c4344e67cbc095c8bd23bc56b9d',
}
BASE='5c4e2897bcbcc919e767a0b2a877a17052826f89'
EXPECTED_PARENT='846b1b91d9aa7a7484e028a0dc571b23f7967f01'  # replaced only after parent run terminal; fail closed until reviewed
GIT_SHA=re.compile(r'^[0-9a-f]{40}$')
BASENAME='workbox-fluent-source-qa'
SHOTS={'board-1200.png':'board-wide','board-910.png':'board-mid','board-660.png':'board-compact',
       'board-details.png':'board-selected-details','list.png':'list-after-batch-state-change'}
UPSTREAM_COUNT=388
# Additional test-only raw CJK asset and upstream OFL/provenance; the original
# 388-file library manifest remains exactly unchanged.
CJK_FILES={
    'third_party/fonts/noto-sans-sc/NotoSansSC-Regular.otf':('fc0fda9394367c16c1af7555a2ae4d5e2e6a6f02','faa6c9df652116dde789d351359f3d7e5d2285a2b2a1f04a2d7244df706d5ea9'),
    'third_party/fonts/noto-sans-sc/LICENSE.txt':('d952d62c065f3f35fb83a173496e90b21525aef3','6a73f9541c2de74158c0e7cf6b0a58ef774f5a780bf191f2d7ec9cc53efe2bf2'),
    'third_party/fonts/noto-sans-sc/README.md':('055af7c01791f18b2d69947a07e0fd94beea83e3','f53d04da025db9e72367b93299465c5ad0c874213ea8d5773f0608c87c5cc6d6'),
}
CJK_FONT=next(iter(CJK_FILES))
def stage_cjk(upstream,ref,dest):
    expected={name:pair[0] for name,pair in CJK_FILES.items()}
    check(tree(upstream,ref,tuple(expected))==expected,'Pinned CJK asset/provenance blob differs')
    dest.mkdir()
    extract(upstream,expected,dest,{name:pair[1] for name,pair in CJK_FILES.items()})
    return dest/CJK_FONT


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
    expected={'desktop-cpp/tests/fluent_hosted_qa.py','.github/workflows/cpp-prototype.yml'}
    changed=set(git(root,'diff','--name-only',EXPECTED_PARENT,head,'--').decode().splitlines())
    check(changed==expected,'Unreviewed changed path(s)')
    check(ident(root,EXPECTED_PARENT+':desktop-cpp/tests/fluent-adapter.patch')=='d9096a76b4f87d5edddcd45bdf2aca0f4b91b7de' and
          ident(root,EXPECTED_PARENT+':desktop-cpp/tests/fluent_hosted_qa.py')=='32f9b6eaa3d4e630b05f9d84af077075ecccf41d' and
          ident(root,'HEAD:desktop-cpp/tests/fluent-adapter.patch')=='d9096a76b4f87d5edddcd45bdf2aca0f4b91b7de' and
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
    except subprocess.TimeoutExpired:
        print('PROCESS_TIMEOUT '+log.name+' limit_seconds='+str(seconds),flush=True)
        raise
    finally:
        if log.name in {'plain-picker-interaction.log','upstream-interaction.log','ordinary-scroll-contract.log','fluent-scroll-contract.log','full-window-contract.log','window-tests.log'} and log.exists():
            # Only fixed anonymous probe lines, no arbitrary build logs or paths.
            print('BEGIN '+log.name,flush=True)
            lines=log.read_text(encoding='utf-8',errors='replace').splitlines()
            urgent=[v for v in lines if v.startswith('SCROLL_DIAG ') or
                    (v.startswith('FONT_ASSERT ') and ' FAIL ' in v) or v.startswith('The upper row must not move;')]
            routine=[v for v in lines if v.startswith(('PICKER_DIAG ','PICKER_ASSERT ','UPSTREAM_ASSERT ','FONT_DIAG ','FONT_ASSERT ','FONT_STEP ')) and v not in urgent]
            for line in (urgent+routine)[:100]:
                print(line[:900],flush=True)
            print('END '+log.name,flush=True)
    print('PROCESS_EXIT '+log.name+' code='+str(p.returncode),flush=True)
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
              and meta['state']==state and meta['platform']==platform and meta['qt']=='6.8.3' and meta['fixture_sha256']==before and meta['font_family']=='Noto Sans SC',fn+' invalid capture identity')
        check(data[:16]==b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR' and struct.unpack('>II',data[16:24])==(meta['image_width'],meta['image_height']),fn+' invalid PNG')
        check(all(meta[k]>0 for k in ('logical_dpi_x','logical_dpi_y','pixmap_device_pixel_ratio','logical_width','logical_height')),'Invalid render metrics')
        check(any(v['visible'] and v['first_selectable_visible'] for v in meta['viewports']),fn+' lacks visible data')
        shots[fn]={'metadata':meta,'png_sha256':sha(png),'sidecar_sha256':sha(side)}
    return shots

def semantic_compare(a,b):
    for name in SHOTS:
        x,y=a[name]['metadata'],b[name]['metadata']
        for k in ('platform','logical_width','logical_height','logical_dpi_x','logical_dpi_y','pixmap_device_pixel_ratio','fixture_sha256','font_family'):
            check(x[k]==y[k],name+' differs: '+k)
        def rows(z):
            return [(v['accessible_name'],v['visible'],v['rows'],sorted(v['selected_titles']),
                     ((v['first_selectable_visible']['fixture_title'], v['first_selectable_visible']['visual_row'])
                      if v['first_selectable_visible'] else None))
                    for v in z['viewports']]
        check(rows(x)==rows(y),name+' row/selection/scroll anchor drift')


def verify_exact_ctest_success(log, expected_build):
    # The subprocess exit is checked by logged() before this parser runs.
    # Admit only precisely one named Start, precisely one numbered 1/1 PASS,
    # one strict zero-failed (explicit or CTest 4 implicit) summary, and real
    # total test time. No other output, missing footer, or unmatched test.
    raw=log.read_bytes()
    check(raw.endswith(b'\n'),'Truncated CTest log')
    lines=[line.strip() for line in raw.decode('utf-8',errors='strict').splitlines() if line.strip()]
    check(len(lines)==5,'Unexpected CTest result line count')
    normalize=lambda p:str(p).replace('\\','/').rstrip('/').casefold()
    project=re.fullmatch(r'Test project (.+)',lines[0])
    check(project and normalize(project[1])==normalize(expected_build),'Different CTest build directory')
    started=re.fullmatch(r'Start\s+([1-9][0-9]*):\s+cpp_fluent_window_qa',lines[1])
    passed=re.fullmatch(r'1/1\s+Test\s+#\s*([1-9][0-9]*):\s+cpp_fluent_window_qa\s+\.{3,}\s+Passed\s+([0-9]+(?:\.[0-9]+)?) sec',lines[2])
    check(started and passed and started[1]==passed[1],'Required named 1/1 CTest did not explicitly pass')
    check(lines[3] in {'100% tests passed, 0 tests failed out of 1','100% tests passed out of 1'},'Expected strict one-test zero-failed summary')
    total=re.fullmatch(r'Total Test time \(real\)\s*=\s*([0-9]+(?:\.[0-9]+)?) sec',lines[4])
    check(total and 0<float(passed[2])<=float(total[1])<float('inf'),'Missing or invalid CTest wall time')
    return {'name':'cpp_fluent_window_qa','test_id':int(started[1]),'started':1,'passed':1,'failed':0,'total_tests':1,
            'test_seconds':float(passed[2]),'total_seconds':float(total[1]),'summary':lines[3]}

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
    font_path=stage_cjk(upstream,'FETCH_HEAD',work/'font-provenance')
    receipt_file(out,'test-cjk-font.json',{'repository':'calvinhxx/Fluent-Qt','revision':SHA,
        'official_source_revision':'f8d157532fbfaeda587e826d4cd5b21a49186f7c',
        'official_source_path':'Sans/SubsetOTF/SC/NotoSansSC-Regular.otf','font_sha256':sha(font_path),
        'family':'Noto Sans SC','scope':'process-local identical QA font; no system install',
        'supplemental_assets':{k:{'git_blob':v[0],'sha256':v[1]} for k,v in CJK_FILES.items()}})
    for name in CJK_FILES:
        if name.endswith('.otf'):continue
        destination=out/'licenses'/name;destination.parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(work/'font-provenance'/name,destination)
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
    b_env['WORKBOX_QA_PINNED_CJK_FONT']=str(font_path)
    # This separate job has its own runner; rebuild only the known original
    # QWidget regression executable from unmodified source, rather than
    # sharing its earlier ordinary-job binary or rerunning all ordinary tests.
    original_source=work/'original-source';original_source.mkdir()
    extract(root,tree(root,'HEAD',('desktop-cpp','workbox')),original_source)
    # Same dedicated probe in the original and candidate, but never patch
    # original product code, original regression driver or the Git checkout.
    for name in ('src/fluent_picker_visibility_probe.hpp','tests/fluent_plain_picker_control.cpp',
                 'src/qa_chinese_font.hpp','src/qa_scroll_diagnostics.hpp','tests/qa_driver_edits.py'):
        to=original_source/'desktop-cpp'/name
        check(not to.exists(),'Would overwrite original source: '+name)
        shutil.copyfile(src/'desktop-cpp'/name,to)
    original_tests=original_source/'desktop-cpp/tests'
    logged([sys.executable,'-B',original_tests/'qa_driver_edits.py',original_tests/'project_window_test.cpp',
            original_tests/'qa_original_driver.cpp'],original_source,b_env,out/'original-driver.log',30)
    original_cmake=original_source/'desktop-cpp/CMakeLists.txt'
    ctext=original_cmake.read_text(encoding='utf-8')
    anchor='add_executable(project_window_test tests/project_window_test.cpp)'
    check(ctext.count(anchor)==1,'Original isolated CMake driver anchor changed')
    original_cmake.write_text(ctext.replace(anchor,'add_executable(project_window_test tests/qa_original_driver.cpp)'),encoding='utf-8')
    with original_cmake.open('a',encoding='utf-8') as cm:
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
    # Reproduce the exact existing scrolled-lane fixture recipe once, then
    # run the unchanged original pixel/identity assertions against two copies.
    scroll_fixture=work/'scrolled-lanes.db'
    logged([sys.executable,'-B',original_source/'desktop-cpp/tests/create_fixture.py',scroll_fixture,'--extra-projects','80'],
           original_source,b_env,out/'scroll-fixture.log',45)
    with sqlite3.connect(scroll_fixture) as db:
        db.executemany('UPDATE projects SET name=? WHERE id=?',[
            ('项目设备控制联动监测与设备状态复核运行记录台账'*2+str(pid),pid) for pid in range(12,89,8)])
        db.commit()
        db.execute('PRAGMA wal_checkpoint(TRUNCATE)')
    db.close()
    scroll_sha=sha(scroll_fixture);scroll_failures=[]
    for label,binary,source_dir in (('ordinary-scroll-contract',orig,original_source),('fluent-scroll-contract',exe,src)):
        case=work/(label+'.db');shutil.copyfile(scroll_fixture,case)
        check(sha(case)==scroll_sha,'Different scrolled diagnostic input')
        try:logged([binary,'--scrolled-lane-contract',case],source_dir,test_env,out/(label+'.log'),45)
        except (RuntimeError,subprocess.TimeoutExpired):scroll_failures.append(label)
        check(sha(case)==scroll_sha==sha(scroll_fixture),'Scrolled fixture was modified')
    receipt_file(out,'scrolled-ab.json',{'same_fixture_sha256':scroll_sha,'failures':scroll_failures,'pixel_assertions_unchanged':True})

    logged(['ctest','--test-dir',build,'-C','Release','-R','^cpp_fluent_window_qa$','--output-on-failure'],src,test_env,out/'full-window-contract.log',300)
    ctest_receipt=verify_exact_ctest_success(out/'full-window-contract.log',build)
    receipt_file(out,'full-window-contract-receipt.json',ctest_receipt)
    check(not scroll_failures,'Dedicated unchanged scrolled-lane A/B failed: '+','.join(scroll_failures))
    check(sha(exe)==captured_sha and sha(orig)==original_sha and sha(plain_probe)==plain_probe_sha,'Executable changed during QA')
    receipt_file(out,'manifest.json',{'complete':True,'scope':'hosted anonymous QWidget render; not personal desktop',
        'platform':platform,'head':head,'merge':merge,'upstream':SHA,'upstream_file_count':UPSTREAM_COUNT,
        'prototype_source_tree':ident(root,'HEAD:desktop-cpp/src'),'adapter_sha256':FILE_LOCKS['fluent-adapter.patch'],
        'ordinary_exe_sha256':original_sha,'original_plain_picker_exe_sha256':plain_probe_sha,'original_same_job_rebuild':True,'fluent_exe_sha256':captured_sha,'fixture_sha256':sha(fixture),
        'ordinary':ordinary,'fluent':candidate,'same_fixture':True,'same_pinned_cjk_font_sha256':sha(font_path),'scroll_ab_sha256':scroll_sha,'scroll_ab':'PASS','same_capture_platform_dpi_state':True,
        'native_windows_window':platform=='windows','ordinary_product_unchanged':True,
        'full_candidate_window_contract':'PASS','full_window_ctest_receipt':ctest_receipt,'upstream_interaction':'PASS','original_picker_interaction':'PASS','picker_compatibility':'PASS: anonymous Qt dialog attach/open/reject/cancel; full IN03 intake covered separately by ordinary regression, no actual Word submission in this candidate probe','runner_image':os.environ.get('ImageVersion'),
        'run_id':os.environ['GITHUB_RUN_ID'],'run_attempt':os.environ['GITHUB_RUN_ATTEMPT']})
    print('COMPLETE: 388 verified upstream sources, original/candidate same-fixture QWidget snapshots with semantic state, candidate window contract PASS, platform='+platform)
if __name__=='__main__':
    main()
