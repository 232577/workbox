"""Personal delivery uses anonymous local projects and an explicitly signed-in original site."""
from PySide6.QtWidgets import QApplication

from workbox.team_delivery.contracts import Account, Snapshot, Stage, Task
from workbox.team_delivery.desktop import DesktopWindow


def test_original_site_only_enables_local_intake_without_an_office_or_shared_directory():
    app = QApplication.instance() or QApplication([])
    page = DesktopWindow()
    actor = Account('local-session', '材料甲', 'material', 's1', 'material-a')
    snapshot = Snapshot(actor, (Task('55', '匿名系统', actor.id, Stage.READY, 'r1'),))
    try:
        page.configure_live(None)
        page.set_snapshot(snapshot)
        page.set_personal_mode(True)
        assert page._choose.isEnabled() and not page.intake_block
        assert '待交付' in page._hint.text() and '确认交付' in page._hint.text()
        assert page._directory_row.isHidden() and page._confirm_accounts.isHidden()
        page.set_unlinked_tasks(snapshot.tasks)
        page._tasks.selectRow(0)
        picked = []
        page.personal_binding_requested.connect(picked.append)
        assert not page._bind_task.isHidden()
        page._bind_task.click()
        assert picked == [snapshot.tasks[0]]
        page.show_read_failure('原站暂时无法读取')
        assert not page._choose.isEnabled()
        page.set_personal_mode(False)
        page.set_snapshot(snapshot)
        assert not page._choose.isEnabled()
        assert not page._directory_row.isHidden()
    finally:
        page.close()
        app.processEvents()


def test_copy_start_queue_checks_exact_project_and_skips_changed_account():
    from threading import Event
    from types import SimpleNamespace

    from workbox.desktop.personal_site_workspace import PersonalSiteWorkspace

    actor = Account('site-1', '材料甲', 'material', 's1', 'a')
    other = Account('site-2', '材料乙', 'material', 's2', 'b')
    intended = Task('55', '同名项目', actor.id, Stage.READY, 'r1')
    unrelated = Task('56', '同名项目', other.id, Stage.READY, 'r1')
    stale, permits = Event(), []
    state = {'status': '开发中', 'match': 7}
    scope = SimpleNamespace(
        _start_queue={9: (other, unrelated), 7: (actor, intended)}, _start_in_flight=None,
        _superseded=stale, _message=lambda *_: None,
        projects=SimpleNamespace(binding_for_task=lambda *_: state['match']),
        desktop=SimpleNamespace(service=SimpleNamespace(get_project=lambda _: state)),
        site=SimpleNamespace(start_personal_task=lambda a,t,check: permits.append((a,t,check)) or True),
    )
    assert PersonalSiteWorkspace._wake_copied_start(scope, Snapshot(actor, (intended,)))
    assert not scope._start_queue and scope._start_in_flight == (actor, intended)
    assert [(a,t) for a,t,_ in permits] == [(actor,intended)]
    check = permits[0][2]
    assert check()
    state['match'] = 9
    assert not check()
    state['match'] = 7
    state['status'] = '待开发'
    assert not check()
    state['status'] = '待交付'
    assert not check()
    state['status'] = '开发中'
    stale.set()
    assert not check()


def test_personal_workspace_connects_through_the_normal_team_entry(tmp_path, monkeypatch):
    from workbox.desktop.desktop_controller import FloatingController
    from workbox.desktop.desktop_service import DesktopService
    from workbox.team_delivery.application import IntakeController

    app = QApplication.instance() or QApplication([])
    controller = FloatingController(DesktopService(tmp_path / 'data' / 'workbox.db'), tray_enabled=False)
    monkeypatch.setattr(IntakeController, 'start', lambda self: None)
    try:
        assert controller.start()
        controller.panel.nav_team.click()
        assert controller.personal_site is not None
        assert controller.personal_site.site is controller.panel.team_controller
    finally:
        controller.shutdown()
        app.processEvents()


def test_personal_intake_success_expires_without_clearing_a_later_review_request():
    app = QApplication.instance() or QApplication([])
    page = DesktopWindow()
    try:
        page.configure_live(None)
        page.set_personal_mode(True)
        page.show_personal_result('文件已收好', '#55', temporary=True)
        assert page._personal_notice_timer.isActive()
        page._personal_notice_timer.timeout.emit()
        assert '文件已收好' not in page._result.text()
        page.show_personal_result('文件已收好', '#55', temporary=True)
        page.show_personal_result('原站待核对', '#55')
        assert not page._personal_notice_timer.isActive()
        assert '原站待核对' in page._result.text()
    finally:
        page.close()
        app.processEvents()
