"""Feed native config output to the existing Qt browser fixture, on loopback only."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest


pytestmark = pytest.mark.skipif(
    not all(os.environ.get(name) for name in ("WORKBOX_PROFILE_PROBE", "WORKBOX_PROFILE_REFERENCE")),
    reason="requires the compiled native probe and pinned Python fixture checkout",
)

REFERENCE = "2189eb658d4b26305f3784d14852154e2eef48aa"
FIXTURE = "tests/team_delivery/test_qt_site.py"
INPUTS = (FIXTURE, "workbox/team_delivery/qt_site.py",
          "workbox/team_delivery/qt_site_script.py", "workbox/team_delivery/operation_profile.py")
LOCATORS = {
    "materialList": "work-items-v2", "materialPager": "work-pages-v2",
    "personalOnly": "only-this-person-v2", "completedToggle": "show-done-v2",
    "refreshButton": "reload-work-v2", "refreshStatus": "reload-result-v2",
}
OLD_IDS = ["matList", "matPager", "matMine", "matCompletedToggle", "refreshApp", "refreshStatus"]


@pytest.fixture(scope="module")
def reference():
    repo = Path(os.environ["WORKBOX_PROFILE_REFERENCE"]).resolve(strict=True)
    subprocess.run(["git", "-C", str(repo), "diff", "--quiet", REFERENCE, "--", *INPUTS], check=True)
    sys.path.insert(0, str(repo))
    try:
        spec = importlib.util.spec_from_file_location("workbox_profile_reference_fixture", repo / FIXTURE)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        yield module
    finally:
        sys.path.remove(str(repo))


@pytest.fixture(params=["default", "matching", "ambiguous"])
def site(request, tmp_path, reference):
    mode = request.param
    native_input = {"version": 1, "allowed_actions": ["reveal", "refresh-personal-worklist"]}
    if mode != "default":
        native_input["locators"] = LOCATORS
    input_file = tmp_path / "probe_input.json"
    input_file.write_text(json.dumps(native_input), encoding="utf-8")
    probe = Path(os.environ["WORKBOX_PROFILE_PROBE"]).resolve(strict=True)
    result = subprocess.run([str(probe), str(input_file)], check=True, capture_output=True, timeout=6)
    request.param = {"version": 1, **json.loads(result.stdout)}
    # Reuse only the pinned localhost fixture and normal browser gateway.
    yield from ((mode, fixture) for fixture in reference.site.__wrapped__(request, tmp_path))


def rename(reference, session, mode, duplicate):
    return reference.page_script(session.page, """(() => {
        const ids = %s;
        for (const [oldId, nextId] of ids) {
            const control = document.getElementById(oldId);
            if (control) control.id = nextId;
        }
        if (%s) {
            const original = document.getElementById(%s);
            if (!original) return false;
            original.after(original.cloneNode(true));
        }
        return true;
    })()""" % (json.dumps(list(zip(OLD_IDS, LOCATORS.values()))),
               json.dumps(mode == "ambiguous"), json.dumps(duplicate)))


def test_renamed_refresh_uses_the_actual_control(site, reference):
    mode, fixture = site
    session, gateway, worker = reference.open_site(fixture)
    fixture[4][1]["matStatus"] = "\u5df2\u5b8c\u6210"
    reference.install_completion_view(session.page)
    assert rename(reference, session, mode, LOCATORS["refreshButton"])
    snapshot = reference.execute(worker, gateway.snapshot)
    assert {task.id for task in snapshot.tasks} == {"201", "202"}
    completed = next(task for task in snapshot.tasks if task.id == "202")
    assert reference.execute(worker, gateway.refresh_personal_worklist, snapshot.account, completed) == (
        mode == "matching")
    assert reference.page_script(session.page, "window.fixtureCompletionView.refreshes") == (
        1 if mode == "matching" else 0)
    assert reference.page_script(session.page, "document.getElementById('only-this-person-v2').checked")
    assert reference.writes(fixture[5]) == []


def test_renamed_pager_reveals_exact_task(site, reference):
    mode, fixture = site
    session, gateway, worker = reference.open_site(fixture)
    assert reference.page_script(session.page, r"""(() => {
        const list = document.getElementById('matList');
        const mine = document.createElement('input');
        mine.id = 'matMine';
        mine.type = 'checkbox';
        mine.checked = true;
        list.before(mine);
        const pager = document.createElement('div');
        pager.id = 'matPager';
        list.after(pager);
        window.fixturePageClicks = 0;
        const render = page => {
            list.innerHTML = '<table><tr><td><input type="checkbox" class="mat-check" value="' +
                (page === 1 ? '202' : '201') + '" data-status="\u5f85\u5236\u4f5c"></td>' +
                '<td><span class="project-name">\u540c\u540d\u533f\u540d\u4ef6</span></td>' +
                '<td></td><td></td><td>\u5f85\u5236\u4f5c</td><td></td><td>Alias</td></tr></table>';
            pager.innerHTML = '\u7b2c ' + page + '/2 \u9875 <button data-action="page" data-kind="mat">' +
                (page === 1 ? '\u4e0b\u4e00\u9875' : '\u4e0a\u4e00\u9875') + '</button>';
            pager.querySelector('button').onclick = () => { window.fixturePageClicks++; render(2); };
        };
        render(1);
        return true;
    })()""")
    assert rename(reference, session, mode, LOCATORS["materialPager"])
    snapshot = reference.execute(worker, gateway.poll_snapshot)
    assert {task.id for task in snapshot.tasks} == {"201", "202"}
    wanted = next(task for task in snapshot.tasks if task.id == "201")
    if mode == "matching":
        reference.execute(worker, gateway.reveal_task, snapshot.account, wanted)
    else:
        with pytest.raises(reference.GatewayError):
            reference.execute(worker, gateway.reveal_task, snapshot.account, wanted)
    assert reference.page_script(session.page, "window.fixturePageClicks") == (1 if mode == "matching" else 0)
    assert reference.page_script(session.page, "document.querySelector('input.mat-check').value") == (
        "201" if mode == "matching" else "202")
    assert reference.page_script(session.page, "document.getElementById('only-this-person-v2').checked")
    assert reference.writes(fixture[5]) == []
