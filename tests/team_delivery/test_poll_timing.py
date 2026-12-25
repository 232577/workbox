"""A slightly early timer event must not lose an entire refresh period."""
from queue import Queue
from types import SimpleNamespace

from workbox.team_delivery import application


def test_refresh_timer_retries_after_the_remaining_gap(monkeypatch):
    scheduled = []
    now = 114.9995
    monkeypatch.setattr(application, 'monotonic', lambda: now)
    monkeypatch.setattr(application, 'QTimer', SimpleNamespace(
        singleShot=lambda delay, owner, callback: scheduled.append((delay, owner, callback))))
    refresh = object()
    restarts = []
    controller = SimpleNamespace(
        _thread=SimpleNamespace(is_alive=lambda: True),
        _timer=SimpleNamespace(start=lambda: restarts.append(True)),
        _worker=SimpleNamespace(refresh=refresh),
        _commands=Queue(),
        _login_check_until=0.0,
        _busy=False,
        _polling=False,
        _last_refresh_started=100.0,
    )
    controller._poll = lambda: application.IntakeController._poll(controller)
    controller._poll()
    assert controller._commands.empty()
    (delay, owner, retry), = scheduled
    assert delay == 1 and owner is controller
    now = 115.005
    retry()
    assert controller._commands.get_nowait() == (refresh, (True,))
    assert controller._commands.empty()
    assert restarts == [True]
