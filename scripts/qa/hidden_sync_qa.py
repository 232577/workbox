"""One exact-source Windows QA run; never merge, publish, retry, or install WorkBox."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from time import monotonic
import xml.etree.ElementTree as ET


BASE = '5c4e2897bcbcc919e767a0b2a877a17052826f89'
BASE_TREE = '3cfea8bc7f7432367b7213fe8e69824a10225d7d'
BRANCH = 'qa/python-hidden-sync-20261225-5c4e289'
LOCK_SHA = 'cf34e294b3d03728fc0473b969d8eda4f91d4c2d06cc7d4260d0de9ad185ad85'
ORIGINAL_TEST = 'tests/team_delivery/test_live_site_gateway.py'
PRODUCT = 'workbox/team_delivery/application.py'
NEW_TEST = 'tests/team_delivery/test_periodic_deadline.py'
DIAGNOSTIC_PATCH = 'scripts/qa/hidden-sync-diagnostic.patch.txt'
SCHEDULER_PATCH = 'scripts/qa/hidden-sync-scheduler.patch.txt'
PUBLIC_FILES = {
    '.github/workflows/python-hidden-sync-qa.yml',
    'scripts/qa/hidden_sync_qa.py', DIAGNOSTIC_PATCH, SCHEDULER_PATCH,
}
PATCHES = {
    'diagnostic': {
        'file': DIAGNOSTIC_PATCH,
        'sha256': 'cbc0593f732144778de24c7771034342132722c758fab6a3fb1f1333ff52b986',
        'tree': 'c43b45b6197b10ac0cb59fa8d7480e6a40dc3158',
        'changed': [f'M\t{ORIGINAL_TEST}'],
        'files': {ORIGINAL_TEST: '95ea54d844f16561f0b2b6eb1f4147330acefe31deb4397a8c0f6451bf5570a4',
                  PRODUCT: '1669842e71f9f1a50aba44489f13f0608773fc75049b760d837b2204c8d08ec1'},
    },
    'candidate': {
        'file': SCHEDULER_PATCH,
        'sha256': '961e6072ad6ab0b19a7b3c5cad38687e00ab687ee3cb8878e2d243a1da540a93',
        'tree': '473f34727d337641b906bd1fd79033a9f16b223a',
        'changed': [f'M\t{PRODUCT}', f'A\t{NEW_TEST}'],
        'files': {ORIGINAL_TEST: '434ae34f95dc06455c5c320fc8b3b9e3536031a4de4f73cfee868462b203100c',
                  PRODUCT: 'ad6ad35315773e51fc33be2165932e4c41d99c8537297630839f2af6c6ff44bb',
                  NEW_TEST: '7543a6c6dd14748b7e90a3d5177962387b8c139984c53d0d1d8c91f45a92e587'},
    },
}
BROWSER_CASE = ORIGINAL_TEST + '::test_desktop_timer_updates_own_tasks_without_manual_refresh'
COMPAT = [
    'tests/test_team_delivery_workspace.py::' + name for name in (
        'test_shipping_team_entry_starts_offline_without_a_second_browser_engine',
        'test_confirmed_office_and_original_receipts_remove_only_the_completed_row',
        'test_returned_same_name_task_is_selectable_only_for_its_owner',
        'test_personal_manual_opens_one_team_page_without_transferring_before_login',
        'test_team_installer_does_not_apply_a_personal_edition_update',
        'test_same_snapshot_keeps_the_existing_team_task_rows',
        'test_team_page_distinguishes_waiting_for_sync_from_a_verified_empty_list',
        'test_team_tab_return_requests_one_refresh_and_timer_polls_every_15_seconds',
    )
] + [
    'tests/team_delivery/test_account_pair.py',
    'tests/team_delivery/test_personal_site_application.py',
    'tests/team_delivery/test_personal_project_sync.py',
]
PHASES = [
    ('01-original-diagnostic', 'diagnostic', 1, [BROWSER_CASE], True),
    ('02-candidate-original-browser', 'candidate', 1, [BROWSER_CASE], False),
    ('03-candidate-boundary', 'candidate', 8, [NEW_TEST], False),
    ('04-candidate-existing-compat', 'candidate', 39, COMPAT, False),
]


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def git(root, *args):
    return subprocess.check_output(['git', '-C', str(root), *args], encoding='utf-8').strip()


def verify_branch(root, env):
    require(env.get('GITHUB_REPOSITORY') == '232577/workbox' and env.get('GITHUB_EVENT_NAME') == 'push'
            and env.get('GITHUB_REF') == 'refs/heads/' + BRANCH, 'Unexpected QA destination/event')
    head = git(root, 'rev-parse', 'HEAD')
    require(head == env.get('GITHUB_SHA') and re.fullmatch('[0-9a-f]{40}', head), 'QA HEAD mismatch')
    require(git(root, 'rev-list', '--parents', '-n1', 'HEAD').split() == [head, BASE],
            'Expected exactly one QA commit on the pinned parent')
    require(git(root, 'rev-parse', BASE + '^{tree}') == BASE_TREE, 'Pinned base tree mismatch')
    require(not git(root, 'status', '--porcelain'), 'QA checkout is not clean')
    expected = sorted('A\t' + name for name in PUBLIC_FILES)
    require(sorted(git(root, 'diff', '--name-status', BASE, head).splitlines()) == expected,
            'Unexpected QA branch files')
    require(digest(root / 'requirements-lock.txt') == LOCK_SHA, 'Requirements lock changed')
    for config in PATCHES.values():
        require(digest(root / config['file']) == config['sha256'], 'Patch SHA-256 changed')
    return dict(qa_commit=head, qa_tree=git(root, 'rev-parse', 'HEAD^{tree}'),
                base_commit=BASE, base_tree=BASE_TREE, branch=BRANCH, lock_sha256=LOCK_SHA,
                qa_files={name: digest(root / name) for name in sorted(PUBLIC_FILES)})


def prepare_variant(root, folder, variant):
    config = PATCHES[variant]
    require(not folder.exists(), 'Variant directory already exists')
    git(root, 'worktree', 'add', '--detach', str(folder), BASE)
    require(git(folder, 'rev-parse', 'HEAD') == BASE and git(folder, 'status', '--porcelain') == '',
            'Fresh variant base mismatch')
    patch = root / config['file']
    git(folder, 'apply', '--index', '--check', str(patch))
    git(folder, 'apply', '--index', str(patch))
    require(sorted(git(folder, 'diff', '--cached', '--name-status', BASE).splitlines()) == sorted(config['changed']),
            'Unexpected changes in variant')
    tree = git(folder, 'write-tree')
    require(tree == config['tree'], 'Exact variant index tree mismatch')
    require(not git(folder, 'diff', '--name-only'), 'Variant has unstaged changes')
    for name, expected in config['files'].items():
        require(digest(folder / name) == expected, 'Variant source hash mismatch: ' + name)
    require(digest(folder / 'requirements-lock.txt') == LOCK_SHA, 'Variant dependency lock mismatch')
    return dict(base=BASE, tree=tree, changes=config['changed'], source_sha256=config['files'], patch_sha256=config['sha256'])


def junit_counts(path):
    if not path.is_file():
        return None
    try:
        root = ET.parse(path).getroot()
        cases = list(root.iter('testcase'))
        return dict(tests=len(cases), failures=sum(case.find('failure') is not None for case in cases),
                    errors=sum(case.find('error') is not None for case in cases),
                    skipped=sum(case.find('skipped') is not None for case in cases))
    except (OSError, ET.ParseError):
        return None


def run_phase(variant_dir, temp, proof, phase):
    name, variant, expected, nodes, diagnostic = phase
    log, report = proof / (name + '.log'), proof / (name + '.xml')
    fixture = temp / (name + '-fixtures')
    require(not log.exists() and not report.exists() and not fixture.exists(), 'Phase already started; no retry')
    # Keep the official native test runner and exactly the same browser test;
    # only the original diagnostic arm uses -s to retain its extra trace.
    command = [sys.executable, '-m', 'scripts.run_tests', '-q']
    if diagnostic:
        command.append('-s')
    command += [*nodes, f'--basetemp={fixture}', f'--junitxml={report}']
    started = monotonic()
    env = dict(os.environ)
    env.pop('PYTHONPATH', None)
    with log.open('xb') as output:
        result = subprocess.run(command, cwd=variant_dir, env=env, stdout=output, stderr=subprocess.STDOUT)
    print(f'::group::{name} (exit {result.returncode})', flush=True)
    print(log.read_text(encoding='utf-8', errors='replace'), flush=True)
    print('::endgroup::', flush=True)
    counts = junit_counts(report)
    passed = (result.returncode == 0 and counts == dict(tests=expected, failures=0, errors=0, skipped=0))
    return dict(phase=name, variant=variant, expected=expected, nodes=nodes, exit_code=result.returncode,
                result='passed' if passed else 'failed-or-incomplete', junit=counts,
                elapsed_seconds=round(monotonic() - started, 3),
                log_sha256=digest(log), junit_sha256=digest(report) if report.is_file() else None)


def write_receipt(path, data):
    draft = path.with_suffix('.tmp')
    draft.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    draft.replace(path)


def main():
    root = Path(__file__).resolve().parents[2]
    require(os.name == 'nt' and sys.version_info[:3] == (3, 11, 9), 'Requires the pinned native Windows Python runtime')
    proof = root / '.local' / 'hidden-sync-qa-proof'
    proof.mkdir(parents=True, exist_ok=False)
    receipt_path = proof / 'receipt.json'
    receipt = {'validation': 'source-only Windows anonymous QA, never an installer or release',
               'run_id': os.environ.get('GITHUB_RUN_ID'), 'run_attempt': os.environ.get('GITHUB_RUN_ATTEMPT'),
               'python': sys.version, 'variants': {}, 'phases': [], 'complete': False}
    write_receipt(receipt_path, receipt)
    try:
        receipt['source'] = verify_branch(root, os.environ)
        subprocess.run([sys.executable, 'scripts/repo_guard.py', '--all'], cwd=root, check=True)
        run = os.environ['GITHUB_RUN_ID']; attempt = os.environ['GITHUB_RUN_ATTEMPT']
        require(re.fullmatch('[0-9]+', run) and re.fullmatch('[0-9]+', attempt), 'Invalid run identity')
        temp = Path(os.environ['RUNNER_TEMP']).resolve() / f'wb-sync-qa-{run}-{attempt}'
        temp.mkdir(exist_ok=False)
        paths = {variant: temp / variant for variant in PATCHES}
        for variant, path in paths.items():
            receipt['variants'][variant] = prepare_variant(root, path, variant)
        write_receipt(receipt_path, receipt)
        # Preserve original diagnostic failure independently. No second attempt,
        # no early conclusion or skip of independent candidate phases on a red.
        for phase in PHASES:
            name, variant, *_ = phase
            try:
                result = run_phase(paths[variant], temp, proof, phase)
            except Exception as error:
                result = dict(phase=name, variant=variant, result='failed-or-incomplete',
                              error_type=type(error).__name__, message=str(error))
            receipt['phases'].append(result)
            write_receipt(receipt_path, receipt)
        # Verify after tests too: diagnostic may never enter candidate code and
        # candidate browser test must still be byte-for-byte the original.
        for variant, folder in paths.items():
            config = PATCHES[variant]
            require(git(folder, 'write-tree') == config['tree'] and not git(folder, 'diff', '--name-only'),
                    'Variant source changed during QA')
            for name, expected in config['files'].items():
                require(digest(folder / name) == expected, 'Variant source changed during QA: ' + name)
        receipt['complete'] = len(receipt['phases']) == len(PHASES)
        receipt['original_diagnostic_passed'] = receipt['phases'][0]['result'] == 'passed'
        receipt['candidate_original_browser_passed'] = receipt['phases'][1]['result'] == 'passed'
        receipt['candidate_targeted_passed'] = all(p['result'] == 'passed' for p in receipt['phases'][2:])
        receipt['all_phases_passed'] = receipt['complete'] and all(p['result'] == 'passed' for p in receipt['phases'])
    except Exception as error:
        receipt['infrastructure_error'] = dict(type=type(error).__name__, message=str(error))
        receipt['all_phases_passed'] = False
        print('QA infrastructure error: ' + str(error), file=sys.stderr)
    finally:
        write_receipt(receipt_path, receipt)
    # Red original diagnostic remains a red workflow even if the candidate
    # passes; phase-specific results permit review without hiding it.
    return 0 if receipt.get('all_phases_passed') else 1


if __name__ == '__main__':
    raise SystemExit(main())
