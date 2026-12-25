"""Fail-closed one-use actual ordinary WorkBoxCppPrototype Windows A/B gate.

The adjacent admission record is intentionally UNBOUND until the real later
parent, candidate/merge workload tree, ordinary CTest inventory and marker are
reviewed. This never runs on the current branch, a rerun, or an unrelated PR.
"""
from __future__ import annotations
import csv,ctypes,hashlib,json,math,os,re,shutil,statistics,struct,subprocess,sys,time
from pathlib import Path,PurePosixPath
from xml.etree import ElementTree

ROOT=Path(__file__).resolve().parents[2]
SCRIPT='desktop-cpp/tests/fluent_product_hosted_gate.py'
ADMISSION='desktop-cpp/tests/fluent_product_admission.json'
PROBE='desktop-cpp/tests/fluent_product_compact_probe.cpp'
WORKFLOW='.github/workflows/cpp-prototype.yml'
PREFIXES=('desktop-cpp','workbox','tests','requirements-lock.txt','pytest.ini')
EXCLUDED={SCRIPT,ADMISSION}
UPSTREAM='227764dba3dcd33db393c7640a0d8642d89b1e38'
UPSTREAM_URL='https://github.com/calvinhxx/Fluent-Qt.git'
SOURCE_MANIFEST='desktop-cpp/cmake/FluentQtSource.tsv'
SOURCE_MANIFEST_SHA='839d315670ee85e3a3a202e566993c16c2bb53d03cb61bd5c12713cda732e19e'
FONT='third_party/fonts/noto-sans-sc/NotoSansSC-Regular.otf'
FONT_SHA='faa6c9df652116dde789d351359f3d7e5d2285a2b2a1f04a2d7244df706d5ea9'
QT_SHA='41688269fac0565db956c66d9eecae777d16197e0c02cd81b88640c1f5d73d3f'
NOTICES=('LICENSE','THIRD_PARTY_NOTICES.md','TRADEMARKS.md',
         'third_party/fonts/inter/LICENSE.txt','third_party/fonts/inter/README.md',
         'third_party/fonts/noto-sans-sc/LICENSE.txt','third_party/fonts/noto-sans-sc/README.md',
         'third_party/icons/fluentui-system-icons/LICENSE.txt','third_party/icons/fluentui-system-icons/NOTICE.txt',
         'third_party/icons/fluentui-system-icons/README.md')
MARKERS={f'test: verify #146 actual ordinary FluentQt product ({p})':('product',p) for p in ('windows','offscreen')}
MARKERS.update({f'test: verify #146 actual ordinary Fluent DataGrid slice ({p})':('datagrid',p) for p in ('windows','offscreen')})
REQUIRED_BASE_TESTS={'cpp_project_window_contract','cpp_first_project_list_paint','cpp_anonymous_qt_word_drop',
                     'cpp_anonymous_same_board_word_drop','cpp_board_word_picker_restart'}
NEW_TESTS={'plain':set(),'fluent':{'cpp_fluent_workspace_product'},
           'datagrid':{'cpp_fluent_workspace_product','cpp_fluent_datagrid_product'}}
MODES={'product':('plain','fluent'),'datagrid':('fluent','datagrid')}
SHOTS={'board-1200.png':('board-wide',1200,780),'board-910.png':('board-mid',910,650),
       'board-660.png':('board-compact',660,480),'board-details.png':('board-selected-details',1200,780),
       'list.png':('list-after-batch-state-change',1010,620)}
SCALES=(700,5000,20000)
GIT_SHA=re.compile(r'^[0-9a-f]{40}$')
HEX256=re.compile(r'^[0-9a-f]{64}$')
TEST_NAME=re.compile(r'^[A-Za-z0-9_.-]+$')
PNG_MAGIC=b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR'

def require(ok,message):
    if not ok: raise RuntimeError(message)
def digest(data):return hashlib.sha256(data).hexdigest()
def sha(path):return digest(path.read_bytes())
def receipt(path,data):
    with path.open('x',encoding='utf-8',newline='\n') as f:json.dump(data,f,indent=2,ensure_ascii=False);f.write('\n')
def command(args,cwd,env=None,timeout=120):
    return subprocess.check_output([str(x) for x in args],cwd=cwd,env=env,timeout=timeout,stderr=subprocess.STDOUT)
def git(root,*args):return command(['git','-C',root,*args],root)
def oid(root,ref):return git(root,'rev-parse',ref).decode().strip()
def parents(root,ref):
    raw=git(root,'cat-file','commit',ref).decode('utf-8').split('\n\n',1)[0]
    return [line[7:] for line in raw.splitlines() if line.startswith('parent ')]
def safe_rel(name):
    p=PurePosixPath(name)
    require(name==p.as_posix() and not p.is_absolute() and p.parts and
            not any(part in ('..','.git','.') for part in p.parts) and
            not any(c in name for c in (':','\\','\r','\n','\t','\x00')),'Unsafe Git path')
    require(all(part==part.rstrip(' .') and not re.fullmatch(r'(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])',part.split('.')[0],re.I)
                for part in p.parts),'Unsafe Windows Git path')
    return p
def git_tree(root,ref,prefixes=PREFIXES):
    result={}; folded=set()
    for rec in filter(None,git(root,'ls-tree','-r','-z',ref,'--',*prefixes).split(b'\0')):
        meta,name=rec.split(b'\t',1); mode,kind,blob=meta.decode().split();name=name.decode('utf-8')
        safe_rel(name);require(kind=='blob' and mode in ('100644','100755') and GIT_SHA.fullmatch(blob),'Unsupported tracked file')
        require(name not in result and name.casefold() not in folded,'Duplicate/colliding path')
        result[name]=(mode,blob);folded.add(name.casefold())
    return result
def inventory_digest(items):
    # Roots and both excluded gate paths are fixed in code. Bind the raw full
    # workload, including every old/new test, not a cherry-picked source list.
    return digest(''.join(f'{mode}\t{name}\t{blob}\n' for name,(mode,blob) in sorted(items.items()) if name not in EXCLUDED).encode())
def extract(root,items,dest,hashes=None):
    with subprocess.Popen(['git','-C',str(root),'cat-file','--batch'],stdin=subprocess.PIPE,stdout=subprocess.PIPE) as proc:
        for name,(_,expect) in sorted(items.items()):
            safe_rel(name);proc.stdin.write(expect.encode()+b'\n');proc.stdin.flush()
            actual,kind,size=proc.stdout.readline().decode().split()
            require(actual==expect and kind=='blob','Git object metadata mismatch')
            data=proc.stdout.read(int(size))
            require(len(data)==int(size) and proc.stdout.read(1)==b'\n','Truncated Git object')
            require(hashlib.sha1(b'blob '+str(len(data)).encode()+b'\0'+data).hexdigest()==expect,'Git object digest mismatch')
            if hashes is not None:require(digest(data)==hashes[name],name+' raw SHA-256 mismatch')
            path=dest/safe_rel(name);path.parent.mkdir(parents=True,exist_ok=True)
            with path.open('xb') as f:f.write(data)
        proc.stdin.close();require(proc.wait()==0,'Git raw extraction failed')
def validate_binding(data,title):
    require(data.get('state')=='BOUND_REVIEWED','UNBOUND ordinary product gate cannot execute')
    require(title in MARKERS and data.get('marker')==title,'Wrong one-use product marker')
    stage,backend=MARKERS[title]
    require((data.get('stage'),data.get('platform'))==(stage,backend),'Marker stage or platform differs')
    for key in ('expected_parent','expected_actual_base'):
        require(isinstance(data.get(key),str) and GIT_SHA.fullmatch(data[key]),'Missing exact reviewed '+key)
    for key in ('reviewed_workload_sha256','expected_runner_sha256','expected_workflow_sha256'):
        require(isinstance(data.get(key),str) and HEX256.fullmatch(data[key]),'Missing exact reviewed '+key)
    bases=data.get('allowed_event_base');require(isinstance(bases,list) and bases and len(bases)==len(set(bases)) and all(GIT_SHA.fullmatch(x) for x in bases) and data['expected_actual_base'] in bases,'Unreviewed event base list')
    paths=data.get('expected_changed_paths');require(isinstance(paths,list) and len(paths)==len(set(paths)) and ADMISSION in paths,'Missing exact changed paths')
    for name in paths:safe_rel(name)
    baseline=data.get('baseline_ctest_names')
    require(isinstance(baseline,list) and len(baseline)==len(set(baseline)) and all(TEST_NAME.fullmatch(x) for x in baseline) and REQUIRED_BASE_TESTS<=set(baseline),'Exact ordinary baseline inventory missing')
    require(not set(baseline)&NEW_TESTS['datagrid'],'Baseline cannot already count opt-in tests as ordinary')
    return stage,backend,set(baseline)

def admitted(root):
    env=os.environ
    require(os.name=='nt' and env.get('RUNNER_OS')=='Windows' and env.get('RUNNER_ARCH')=='X64' and struct.calcsize('P')==8,'Expected actual hosted Windows x64')
    require(env.get('GITHUB_EVENT_NAME')=='pull_request' and env.get('GITHUB_RUN_ATTEMPT')=='1','Not one-use pull_request synchronize attempt')
    head=env.get('PRODUCT_UI_EVENT_HEAD','');event_base=env.get('PRODUCT_UI_EVENT_BASE','');repo=env.get('GITHUB_REPOSITORY')
    require(GIT_SHA.fullmatch(head) and GIT_SHA.fullmatch(event_base) and repo,'Invalid PR environment')
    event=json.loads(Path(env['GITHUB_EVENT_PATH']).read_text(encoding='utf-8'));pr=event['pull_request']
    require(event.get('action')=='synchronize' and pr.get('number')==146 and pr.get('draft') is True and
            pr['head']['repo']['full_name']==repo==pr['base']['repo']['full_name'] and
            pr['head']['sha']==head and pr['base']['sha']==event_base,'Not same-repo draft PR#146 synchronize')
    title=git(root,'show','-s','--format=%s',head).decode().strip()
    data=json.loads(git(root,'show','HEAD:'+ADMISSION));stage,backend,baseline=validate_binding(data,title)
    require(event_base in data['allowed_event_base'],'Unexpected PR event base metadata')
    merge=oid(root,'HEAD')
    require(merge==env.get('GITHUB_SHA') and parents(root,merge)==[data['expected_actual_base'],head] and
            parents(root,head)==[data['expected_parent']],'Incorrect immutable direct parent or actual GitHub merge')
    changes=set(git(root,'diff','--name-only',data['expected_parent'],head,'--').decode().splitlines())
    require(changes==set(data['expected_changed_paths']),'Unreviewed changed paths')
    require(digest(git(root,'show','HEAD:'+SCRIPT))==data['expected_runner_sha256'] and
            digest(git(root,'show','HEAD:'+WORKFLOW))==data['expected_workflow_sha256'],'Runner/workflow identity differs')
    require(Path(__file__).read_bytes().replace(b'\r\n',b'\n')==git(root,'show','HEAD:'+SCRIPT).replace(b'\r\n',b'\n'),'Executed script differs from raw reviewed Git source')
    require(digest(git(root,'show','HEAD:'+SOURCE_MANIFEST))==SOURCE_MANIFEST_SHA,'Locked 391-source manifest identity differs')
    items=git_tree(root,'HEAD')
    require(not any(n.startswith('desktop-cpp/third_party/FluentQt/') for n in items),'Do not silently use separately tracked vendor inputs')
    require(inventory_digest(items)==data['reviewed_workload_sha256'],'Full reviewed merge workload inventory mismatch')
    return data,stage,backend,baseline,head,merge,items

def logged(args,cwd,env,log,timeout):
    with log.open('xb') as f:
        with subprocess.Popen([str(x) for x in args],cwd=cwd,env=env,stdout=f,stderr=subprocess.STDOUT) as p:
            try:p.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                print('PROCESS_TIMEOUT '+log.name+' limit='+str(timeout),flush=True)
                # On the isolated hosted runner stop only this process tree,
                # not a broad process name. Preserve the raw partial log.
                if p.poll() is None:
                    subprocess.run(['taskkill','/PID',str(p.pid),'/T','/F'],stdout=f,stderr=subprocess.STDOUT,timeout=15,check=False)
                if p.poll() is None:p.kill()
                p.wait();raise
    print('PROCESS_EXIT '+log.name+' code='+str(p.returncode),flush=True)
    if p.returncode:
        # Surface only final bounded test diagnostics. Raw complete output is
        # retained in the admitted anonymous artifact.
        print('\n'.join(log.read_text(encoding='utf-8',errors='replace').splitlines()[-20:]),flush=True)
    require(p.returncode==0,log.name+' unsuccessful')

def stage_upstream(work,manifest,env):
    require(sha(manifest)==SOURCE_MANIFEST_SHA,'Raw product manifest differs')
    with manifest.open(encoding='utf-8',newline='') as f:rows=list(csv.DictReader(f,delimiter='\t'))
    require(len(rows)==391 and len({row['path'] for row in rows})==391,'Unexpected exact manifest file count')
    expected={r['path']:r['upstream_git_blob'] for r in rows};hashes={r['path']:r['sha256'] for r in rows}
    for name in expected:
        safe_rel(name);require(GIT_SHA.fullmatch(expected[name]) and HEX256.fullmatch(hashes[name]),'Invalid source lock entry')
    require(hashes[FONT]==FONT_SHA and set(NOTICES)<=set(expected),'Pinned font/notice inventory differs')
    upstream=work/'upstream';upstream.mkdir()
    clean=dict(env);clean.update(GIT_TERMINAL_PROMPT='0',GCM_INTERACTIVE='Never',GIT_NO_REPLACE_OBJECTS='1')
    for k in ('GH_TOKEN','GITHUB_TOKEN','GIT_ASKPASS','SSH_ASKPASS','ACTIONS_RUNTIME_TOKEN'):clean.pop(k,None)
    command(['git','init','-q'],upstream,clean)
    command(['git','-c','credential.helper=','-c','core.autocrlf=false','fetch','--depth','1','--no-tags','--no-recurse-submodules',UPSTREAM_URL,UPSTREAM],upstream,clean,120)
    require(oid(upstream,'FETCH_HEAD')==UPSTREAM,'Pinned public Git commit differs')
    actual=git_tree(upstream,'FETCH_HEAD',tuple(expected))
    require({n:b for n,(_,b) in actual.items()}==expected,'Original upstream blob inventory differs')
    vendor=work/'locked-FluentQt';vendor.mkdir()
    extract(upstream,actual,vendor,hashes)
    require(sha(vendor/FONT)==FONT_SHA,'Original Noto font raw SHA differs')
    require(sum(p.stat().st_size for p in vendor.rglob('*') if p.is_file())==17017130,'Original locked source raw bytes differ')
    return vendor

def junit_pass(path,expected):
    root=ElementTree.parse(path).getroot()
    require(root.tag=='testsuite','Unexpected CTest JUnit root')
    suites=[root]
    require(int(root.attrib['tests'])==len(expected) and all(int(root.attrib.get(k,'-1'))==0 for k in ('failures','disabled','skipped')),'JUnit missing/failed/disabled tests')
    cases=[case for suite in suites for case in suite.findall('testcase')]
    names=[c.attrib.get('name') for c in cases]
    require(len(names)==len(set(names)) and set(names)==set(expected),'CTest did not pass exact expected inventory once each')
    for case in cases:
        seconds=float(case.attrib.get('time','nan'))
        require(case.attrib.get('status')=='run' and math.isfinite(seconds) and seconds>=0.0 and
                not any(child.tag in ('failure','error','skipped') for child in case),'Unexpected nonpassing CTest case: '+str(case.attrib.get('name')))
    return {'count':len(names),'tests':sorted(names),'failed':0,'skipped':0,'junit_sha256':sha(path)}

def test_inventory(build,src,env,expected,out):
    raw=command(['ctest','--test-dir',build,'-C','Release','--show-only=json-v1'],src,env,60)
    inv=json.loads(raw.decode('utf-8'));names=[t['name'] for t in inv['tests']]
    require(len(names)==len(set(names)) and set(names)==set(expected),'Configured CTest inventory differs from reviewed complete ordinary set')
    require(all(not any(p['name']=='DISABLED' and p['value'] for p in t.get('properties',[])) for t in inv['tests']),'Configured obsolete/disabled test')
    receipt(out/'ctest-inventory.json',{'tests':sorted(names),'expected_count':len(expected)})

def verify_cache(build,qt,mode,grid_option):
    entries={}
    for line in (build/'CMakeCache.txt').read_text(encoding='utf-8',errors='strict').splitlines():
        if line and not line.startswith(('#','//')) and '=' in line:
            k,v=line.split('=',1);entries[k.split(':',1)[0]]=v
    for key in ('Qt6_DIR','Qt6Core_DIR','Qt6Gui_DIR','Qt6Widgets_DIR','Qt6Test_DIR'):
        require(Path(entries[key]).resolve()==(qt/'lib/cmake'/key.removesuffix('_DIR')).resolve(),'Unverified Qt package cache: '+key)
    require(entries.get('CMAKE_GENERATOR_PLATFORM')=='x64' and entries.get('CMAKE_GENERATOR','').startswith('Visual Studio'),'Expected actual MSVC x64')
    require(entries.get('WORKBOX_CPP_FLUENT_STYLE')==('OFF' if mode=='plain' else 'ON'),'Incorrect product mode')
    if grid_option:require(entries.get('WORKBOX_CPP_FLUENT_DATAGRID')==('ON' if mode=='datagrid' else 'OFF'),'Incorrect secondary product mode')
    require(entries.get('WORKBOX_CPP_STARTUP_PERF_FIXTURE')=='OFF' and entries.get('WORKBOX_CPP_WEBENGINE_PROBE')=='OFF' and entries.get('BUILD_TESTING')=='ON','Unexpected unrelated fixture or build options')
    comp=list((build/'CMakeFiles').glob('*/CMakeCXXCompiler.cmake'))
    require(len(comp)==1,'Expected one actual compiler configuration')
    compiler=comp[0].read_text(encoding='utf-8',errors='strict')
    require('set(CMAKE_CXX_COMPILER_ID "MSVC")' in compiler and 'x64' in compiler.lower(),'Expected actual MSVC x64 compiler metadata')
    return {'Qt':{k:entries[k] for k in ('Qt6_DIR','Qt6Core_DIR','Qt6Gui_DIR','Qt6Widgets_DIR','Qt6Test_DIR')},
            'generator':entries['CMAKE_GENERATOR'],'platform':entries['CMAKE_GENERATOR_PLATFORM'],
            'compiler_sha256':sha(comp[0]),'fluent_style':entries['WORKBOX_CPP_FLUENT_STYLE'],
            'datagrid':entries.get('WORKBOX_CPP_FLUENT_DATAGRID','absent')}

def build_mode(mode,src,work,out,qt,vendor,baseline,env,grid_option):
    build=work/('build-'+mode);proof=out/mode;proof.mkdir()
    vendor_arg=(work/'no-vendor-must-not-exist') if mode=='plain' else vendor
    require(mode!='plain' or not vendor_arg.exists(),'Plain mode unexpectedly has source kit')
    args=['cmake','-S',src/'desktop-cpp','-B',build,'-A','x64',
          '-DCMAKE_TRY_COMPILE_CONFIGURATION=Release','-DCMAKE_PREFIX_PATH='+str(qt),
          '-DBUILD_TESTING=ON','-DWORKBOX_CPP_BUILD_GUI=ON','-DWORKBOX_CPP_STARTUP_PERF_FIXTURE=OFF',
          '-DWORKBOX_CPP_WEBENGINE_PROBE=OFF','-DWORKBOX_CPP_LIBARCHIVE_PROBE=OFF','-DWORKBOX_CPP_ZIP_METADATA_CHECKER=OFF',
          '-DFETCHCONTENT_FULLY_DISCONNECTED=ON','-DWORKBOX_CPP_FLUENT_STYLE='+('OFF' if mode=='plain' else 'ON'),
          '-DWORKBOX_CPP_FLUENT_SOURCE_DIR='+str(vendor_arg)]
    if grid_option:args.append('-DWORKBOX_CPP_FLUENT_DATAGRID='+('ON' if mode=='datagrid' else 'OFF'))
    require(mode!='datagrid' or grid_option,'Expected actual separate DataGrid product option')
    logged(args,src,env,proof/'configure.log',150)
    receipt(proof/'build-settings.json',verify_cache(build,qt,mode,grid_option))
    expected=baseline|NEW_TESTS[mode]
    test_inventory(build,src,env,expected,proof)
    # Build the normal default target ALL, not just a visual or instrumentation
    # executable. The compact evidence helper is EXCLUDE_FROM_ALL, built second.
    logged(['cmake','--build',build,'--config','Release','--parallel','1'],src,env,proof/'ordinary-build.log',900)
    normal=build/'Release/WorkBoxCppPrototype.exe'
    window=build/'Release/project_window_test.exe'
    require(normal.is_file() and window.is_file(),'Actual ordinary or original-window target absent')
    normal_sha=sha(normal);window_sha=sha(window)
    junit=proof/'all-ordinary-tests.xml'
    logged(['ctest','--test-dir',build,'-C','Release','--verbose','--no-tests=error','--output-junit',junit],src,env,proof/'all-ordinary-tests.log',720)
    result=junit_pass(junit,expected);receipt(proof/'all-ordinary-tests-receipt.json',result)
    require(sha(normal)==normal_sha and sha(window)==window_sha,'Actual ordinary binary changed during tests')
    logged(['cmake','--build',build,'--config','Release','--parallel','1','--target','workbox_product_compact_probe'],src,env,proof/'compact-probe-build.log',120)
    compact=build/'Release/workbox_product_compact_probe.exe';require(compact.is_file(),'Actual ordinary-library compact probe missing')
    require(sha(normal)==normal_sha and sha(window)==window_sha,'Ordinary binaries changed while adding isolated probe')
    licenses={}
    for name in NOTICES:
        actual=build/'Release/third-party-notices/FluentQt'/name
        if mode=='plain':require(not actual.exists(),'Plain mode unexpectedly packages FluentQt notices')
        else:
            require(actual.is_file() and sha(actual)==sha(vendor/name),'Ordinary output notice differs: '+name)
            to=proof/'licenses'/name;to.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(actual,to);licenses[name]=sha(to)
    return {'mode':mode,'normal':normal,'window':window,'compact':compact,'normal_sha256':normal_sha,
            'window_sha256':window_sha,'compact_sha256':sha(compact),'normal_bytes':normal.stat().st_size,'licenses':licenses,'ctest':result,'proof':proof}

def visual_env(env,backend):
    result={k:v for k,v in env.items() if not k.startswith(('WORKBOX_CPP_','WORKBOX_PRODUCT_','QT_'))}
    result.update(QT_QPA_PLATFORM=backend,PYTHONUTF8='1')
    return result
def valid_png(path):
    data=path.read_bytes()
    require(data[:16]==PNG_MAGIC and len(data)>=24,'Invalid raw native PNG')
    return struct.unpack('>II',data[16:24])
def window_capture(record,src,fixture,reference,backend,env):
    out=record['proof']/'native-windows';out.mkdir()
    input_file=out/'run-fixture.db';shutil.copyfile(fixture,input_file);before=sha(fixture)
    e=visual_env(env,backend)
    e.update(WORKBOX_CPP_BOARD_SCREENSHOT_PREFIX=str(out/'board'),WORKBOX_CPP_TEST_SCREENSHOT=str(out/'list.png'),WORKBOX_CPP_UI_BASELINE_OUT=str(out))
    if record['mode']=='plain':e['WORKBOX_CPP_TEST_FONT']=str(reference)
    logged([record['window'],input_file],src,e,out/'original-window-tests.log',180)
    require(sha(input_file)==before==sha(fixture)==sha(out/'input-fixture.db'),'Unexpected anonymous source mutation')
    shots={}
    for name,(state,w,h) in SHOTS.items():
        png=out/name;side=out/(name+'.json');meta=json.loads(side.read_text(encoding='utf-8'))
        require(meta['scope']=='anonymous-test-QWidget-grab' and meta['state']==state and meta['platform']==backend and meta['qt']=='6.8.3' and
                meta['fixture_sha256']==before and meta['font_family']=='Noto Sans SC','Unexpected actual window metadata: '+name)
        require((meta['logical_width'],meta['logical_height'])==(w,h) and valid_png(png)==(meta['image_width'],meta['image_height']),'Unexpected window or raw image size: '+name)
        require(all(meta[k]>0 for k in ('logical_dpi_x','logical_dpi_y','pixmap_device_pixel_ratio')) and
                any(v['visible'] and v['first_selectable_visible'] for v in meta['viewports']),'Empty or incomplete native capture')
        shots[name]={'metadata':meta,'png_sha256':sha(png),'sidecar_sha256':sha(side)}
    return shots
def compare_windows(a,b,stage):
    board_equal={}
    for name in SHOTS:
        x,y=a[name]['metadata'],b[name]['metadata']
        for k in ('state','platform','qt','logical_width','logical_height','image_width','image_height','logical_dpi_x','logical_dpi_y','pixmap_device_pixel_ratio','fixture_sha256','font_family'):
            require(x[k]==y[k],name+' same-input capture mismatch: '+k)
        require(len(x['viewports'])==len(y['viewports']),'View count differs')
        for i,j in zip(x['viewports'],y['viewports']):
            for k in ('accessible_name','visible','rows','selected_titles','scroll','first_selectable_visible'):
                require(i[k]==j[k],name+' row/selection/scroll anchor mismatch: '+k)
            if stage=='datagrid' and name.startswith('board'):
                require(i['viewport_width']==j['viewport_width'] and i['viewport_height']==j['viewport_height'],'DataGrid must not change original board viewports')
        if name.startswith('board'):board_equal[name]=a[name]['png_sha256']==b[name]['png_sha256']
    return board_equal

def compact_capture(record,src,fixture,reference,backend,env):
    out=record['proof']/'compact-list';out.mkdir()
    input_file=out/'run-fixture.db';shutil.copyfile(fixture,input_file);before=sha(fixture)
    e=visual_env(env,backend);e['WORKBOX_PRODUCT_VISUAL_REFERENCE_FONT']=str(reference)
    logged([record['compact'],input_file,out],src,e,out/'compact.log',80)
    require(sha(input_file)==before==sha(fixture),'Compact fixture changed')
    meta=json.loads((out/'compact-width.json').read_text(encoding='utf-8'))
    require(meta['requested_width']==660 and meta['requested_height']==480 and meta['platform']==backend and
            meta['qt']=='6.8.3' and meta['font_sha256']==FONT_SHA and meta['font_family']=='Noto Sans SC' and meta['han_glyph_coverage'] is True,'Actual compact/Chinese scope differs')
    require(meta['last_header']=='建项批次总数' and meta['last_cell']==701 and meta['last_rect_right']<meta['viewport_width'] and meta['native_scroll_range']>0,'Last original column inaccessible')
    require(meta['table_class']==('fluent::collections::DataGrid' if record['mode']=='datagrid' else 'QTableView'),'Incorrect actual project collection type')
    images={}
    for name in ('compact-first.png','compact-last.png'):
        size=valid_png(out/name);require(size==(round(meta['actual_width']*meta['device_pixel_ratio']),round(meta['actual_height']*meta['device_pixel_ratio'])),'Unexpected actual compact image size')
        images[name]=sha(out/name)
    return {'metadata':meta,'sha256':sha(out/'compact-width.json'),'images':images}
def compare_compact(a,b,stage):
    x,y=a['metadata'],b['metadata']
    # Minimum hints can differ with actual widget style, but do not permit a
    # larger minimum or window when enabling either optional source slice.
    require(y['minimum_size_width']<=x['minimum_size_width'] and y['actual_width']<=x['actual_width'] and y['actual_height']==x['actual_height'],'Optional product increased original compact minimum or window')
    for k in ('selected_title','first_visual_row','first_visual_offset','last_header','last_cell','font_family','font_sha256','qt','platform','logical_dpi_x','logical_dpi_y','device_pixel_ratio'):
        require(x[k]==y[k],'Actual compact identity/anchor mismatch: '+k)
    if stage=='datagrid':
        require(x['minimum_size_width']==y['minimum_size_width'] and x['minimum_hint_width']==y['minimum_hint_width'] and
                x['actual_width']==y['actual_width'] and x['table_width']==y['table_width'],'Secondary DataGrid altered original compact minimum or table extent')

def startup_record(path,expected):
    parts=path.read_text(encoding='ascii').split()
    require(len(parts)==4 and all(re.fullmatch(r'[0-9]+',p) for p in parts),'Incomplete ordinary startup result')
    qt,setup,paint,rows=map(int,parts)
    require(rows==expected and min(qt,setup,paint)>0,'Ordinary startup did not reach all requested anonymous rows')
    return qt,setup,paint
def peak_working_set_sampler():
    from ctypes import wintypes
    size=ctypes.c_size_t
    class Counters(ctypes.Structure):
        _fields_=[('cb',wintypes.DWORD),('page_faults',wintypes.DWORD),
                  ('peak_working_set',size),('working_set',size),('quota_peak_paged',size),('quota_paged',size),
                  ('quota_peak_nonpaged',size),('quota_nonpaged',size),('pagefile',size),('peak_pagefile',size),('private_usage',size)]
    get=ctypes.WinDLL('psapi',use_last_error=True).GetProcessMemoryInfo
    get.argtypes=[wintypes.HANDLE,ctypes.POINTER(Counters),wintypes.DWORD];get.restype=wintypes.BOOL
    def sample(handle):
        c=Counters();c.cb=ctypes.sizeof(c)
        if get(wintypes.HANDLE(int(handle)),ctypes.byref(c),c.cb):
            return int(c.peak_working_set),int(c.private_usage)
        return 0,0
    return sample

def readiness_sample(record,fixture,rows,directory,env,backend,sampler):
    directory.mkdir();proof=directory/'result.txt';source=directory/'anonymous.db';shutil.copyfile(fixture,source);before=sha(fixture)
    pref=directory/'preferences';pref.mkdir()
    e=visual_env(env,backend);e['APPDATA']=str(pref);e['LOCALAPPDATA']=str(pref);e['QT_QPA_PLATFORM']=backend
    reached=None;peak=private=0
    with (directory/'process.log').open('xb') as log:
        start=time.perf_counter_ns()
        with subprocess.Popen([str(record['normal']),str(source),'--startup-probe',str(proof)],cwd=directory,env=e,stdout=log,stderr=subprocess.STDOUT) as p:
            try:
                while True:
                    now=time.perf_counter_ns()
                    pws,priv=sampler(p._handle);peak=max(peak,pws);private=max(private,priv)
                    if reached is None and proof.is_file():reached=now
                    if p.poll() is not None:break
                    if now-start>15_000_000_000:raise TimeoutError('Real ordinary startup readiness exceeded 15s')
                    time.sleep(0.003)
                require(p.wait(timeout=5)==0,'Actual ordinary startup failed')
            finally:
                if p.poll() is None:p.kill();p.wait()
    if reached is None and proof.is_file():reached=time.perf_counter_ns()
    require(reached is not None and peak>0 and private>0,'Incomplete actual ordinary process readiness/resource sample')
    qt,setup,paint=startup_record(proof,rows)
    require(sha(source)==before==sha(fixture),'Anonymous ordinary readiness source changed')
    return {'mode':record['mode'],'rows':rows,'fixture_sha256':before,'process_to_result_ms':(reached-start)/1e6,
            'qt_ms':qt/1e6,'arguments_snapshot_and_window_ms':setup/1e6,'show_to_first_table_paint_ms':paint/1e6,
            'observed_peak_working_set_bytes':peak,'observed_max_private_usage_bytes':private,'result_sha256':sha(proof)}
def paired_readiness(records,fixtures,work,out,env,backend):
    sampler=peak_working_set_sampler();samples=[]
    evidence=out/'ordinary-startup-scale';evidence.mkdir();cases=work/'ordinary-startup-scale';cases.mkdir()
    for rows in SCALES:
        # One warm-up then 3 actual alternating fresh processes per mode and
        # scale. Preserve all samples. No cache flush or R2 instrumentation.
        for warm in (True,False):
            count=1 if warm else 3
            for index in range(count):
                order=records if index%2==0 else tuple(reversed(records))
                for record in order:
                    key=f'{rows}-{int(warm)}-{index}-{record["mode"]}'
                    directory=cases/key
                    result=readiness_sample(record,fixtures[rows],rows,directory,env,backend,sampler)
                    result.update(warmup=warm,pair=index)
                    samples.append(result)
                    shutil.copyfile(directory/'result.txt',evidence/(key+'-result.txt'))
                    shutil.copyfile(directory/'process.log',evidence/(key+'-process.log'))
    keys=('process_to_result_ms','qt_ms','arguments_snapshot_and_window_ms','show_to_first_table_paint_ms','observed_peak_working_set_bytes','observed_max_private_usage_bytes')
    median={}
    for rows in SCALES:
        median[str(rows)]={}
        for rec in records:
            subset=[s for s in samples if not s['warmup'] and s['rows']==rows and s['mode']==rec['mode']]
            require(len(subset)==3,'Wrong actual paired sample count')
            median[str(rows)][rec['mode']]={k:statistics.median(s[k] for s in subset) for k in keys}
    data={'scope':'Windows actual ordinary first populated project-table readiness; not default board installation/R2. No cache flush. Plain runtime uses its actual native font, styled runtime embeds Noto; actual shipping-mode cost, not a font-equal primary startup comparison. Secondary pair same embedded source font. Sampled Windows PeakWorkingSetSize and PrivateUsage. Diagnostic only; independent manual budgets still required.',
          'platform':backend,'samples':samples,'median':median}
    receipt(evidence/'receipt.json',data);return data

def main():
    data,stage,backend,baseline,head,merge,items=admitted(ROOT)
    args=sys.argv[1:];require(args in (['--admit-only'],['--run']),'Unexpected ordinary QA arguments')
    if args==['--admit-only']:
        with open(os.environ['GITHUB_OUTPUT'],'a',encoding='utf-8') as f:f.write('admitted=true\n')
        print('Exact review-bound real ordinary product gate admitted before SDK/vendor retrieval.',flush=True);return
    with open(os.environ['GITHUB_OUTPUT'],'a',encoding='utf-8') as f:f.write('admitted=true\n')
    temp=Path(os.environ['RUNNER_TEMP']).resolve();qt=Path(os.environ['WORKBOX_QT_ROOT']).resolve()
    require(qt==temp/'workbox-qt-6.8.3' and sha(temp/'workbox-qtbase.7z')==QT_SHA,'Unverified exact Qt SDK')
    work=temp/'workbox-fluent-ordinary-product-qa';work.mkdir();out=work/'evidence';out.mkdir()
    receipt(out/'admission.json',{'complete':False,'head':head,'merge':merge,'stage':stage,'requested_capture_backend':backend,'workload_sha256':inventory_digest(items),'upstream_commit':UPSTREAM,'source_manifest_sha256':SOURCE_MANIFEST_SHA})
    src=work/'source';src.mkdir()
    extract(ROOT,{n:v for n,v in items.items() if n not in EXCLUDED},src)
    # Only append a test-only target to the disposable source copy. The reviewed
    # ordinary CMake body and actual product code are unchanged and byte-pinned.
    cmake=src/'desktop-cpp/CMakeLists.txt';body=cmake.read_bytes()
    require(b'workbox_product_compact_probe' not in body,'Unexpected compact target already in reviewed CMake')
    grid_option=b'option(WORKBOX_CPP_FLUENT_DATAGRID ' in body
    extra=b'\n# Admitted independent test-only ordinary library compact probe.\nadd_executable(workbox_product_compact_probe EXCLUDE_FROM_ALL tests/fluent_product_compact_probe.cpp)\ntarget_link_libraries(workbox_product_compact_probe PRIVATE workbox_prototype_window Qt6::Test)\ntarget_compile_features(workbox_product_compact_probe PRIVATE cxx_std_20)\nif(MSVC)\n    target_compile_options(workbox_product_compact_probe PRIVATE /utf-8)\nendif()\n'
    require((src/PROBE).is_file(),'Exact ordinary compact proof source absent')
    with cmake.open('ab') as f:f.write(extra)
    require(cmake.read_bytes().startswith(body),'Original ordinary CMake prefix differs')
    receipt(out/'probe-cmake-admission.json',{'reviewed_original_cmake_sha256':digest(body),'test_only_append_sha256':digest(extra),'normal_target_source_unchanged':True})
    env=visual_env(os.environ,backend);env.pop('QT_QPA_PLATFORM',None);env['PATH']=str(qt/'bin')+os.pathsep+env['PATH']
    vendor=stage_upstream(work,src/SOURCE_MANIFEST,env)
    shutil.copyfile(src/SOURCE_MANIFEST,out/'FluentQtSource.tsv')
    fixtures={}
    fixture_dir=work/'fixtures';fixture_dir.mkdir()
    for rows in SCALES:
        path=fixture_dir/f'fixture-{rows}.db'
        logged([sys.executable,'-B',src/'desktop-cpp/tests/create_fixture.py',path,'--extra-projects',str(rows-5)],src,env,out/f'fixture-{rows}.log',90)
        fixtures[rows]=path
    fixture_digests={str(n):sha(p) for n,p in fixtures.items()}
    records=[];windows={};compact={}
    for mode in MODES[stage]:
        record=build_mode(mode,src,work,out,qt,vendor,baseline,env,grid_option);records.append(record)
        windows[mode]=window_capture(record,src,fixtures[700],vendor/FONT,backend,env)
        compact[mode]=compact_capture(record,src,fixtures[700],vendor/FONT,backend,env)
    first,second=MODES[stage]
    board_equal=compare_windows(windows[first],windows[second],stage)
    compare_compact(compact[first],compact[second],stage)
    performance=paired_readiness(tuple(records),fixtures,work,out,env,backend)
    require(fixture_digests=={str(n):sha(p) for n,p in fixtures.items()},'Frozen original anonymous fixture changed')
    for r in records:
        for item in ('normal','window','compact'):require(sha(r[item])==r[item+'_sha256'],'Actual built binary changed: '+item)
    complete={'complete':True,'stage':stage,'requested_capture_backend':backend,'native_windows_window':backend=='windows',
              'scope':'Actual ordinary Windows MSVC x64 targets and complete ordinary CTest inventories; same-host anonymous QWidget renders, not personal desktop. No production release approval or R2 performance claim.',
              'head':head,'merge':merge,'workload_sha256':inventory_digest(items),'upstream':UPSTREAM,'source_files':391,'source_manifest_sha256':SOURCE_MANIFEST_SHA,
              'same_cjk_reference_sha256':FONT_SHA,'fixture_sha256':fixture_digests,
              'builds':{r['mode']:{k:v for k,v in r.items() if k not in ('normal','window','compact','proof')} for r in records},
              'original_windows':windows,'same_input_and_anchors':True,'board_byte_equal':board_equal,'compact':compact,
              'performance_median':performance['median'],'formal_performance_accepted':False,
              'visual_review_required':True,'runner_image':os.environ.get('ImageVersion'),'run_id':os.environ['GITHUB_RUN_ID'],'run_attempt':1}
    receipt(out/'manifest.json',complete)
    print('COMPLETE ACTUAL ORDINARY '+stage+' full Windows regressions; source-locked same-input snapshots/compact/glyphs and paired first-table resource samples. Manual visual/performance assessment required. backend='+backend,flush=True)

if __name__=='__main__':main()
