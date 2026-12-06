"""Anonymous persistent-cookie recovery using separate Windows native processes."""
from contextlib import ExitStack
from http.cookies import SimpleCookie
import json
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
from threading import local

from test_native_webengine_loopback import MATERIAL, ORIGINAL, TASKS, serve


def run(probe):
    media = "application/json"
    credential = secrets.token_urlsafe()
    request = local()
    mode = "seed"
    control = "work-items-v2"

    def observe(_path, headers):
        cookies = SimpleCookie(headers.get("Cookie", ""))
        request.valid = "workbox_fixture" in cookies and cookies["workbox_fixture"].value == credential

    def respond(method, path):
        if method != "GET":
            return 405, media, {}
        if path == "/material-fixture":
            page = (f'<meta charset="utf-8"><header id="who">Alias · {MATERIAL}</header>'
                    f'<section id="{control}">Tasks</section>').encode()
            headers = (("Set-Cookie", f"workbox_fixture={credential}; Path=/; Max-Age=600; HttpOnly; SameSite=Strict"),)
            return (200, "text/html; charset=utf-8", page, *headers) if mode == "seed" else (
                200, "text/html; charset=utf-8", page)
        if path == "/api/me":
            identity = ORIGINAL if request.valid and mode != "revoked" else None
            return 200, media, {"user": identity}
        if path == "/api/state":
            return (200, media, {"projects": TASKS}) if request.valid and mode != "revoked" else (403, media, {})
        return 404, media, {}

    with ExitStack() as stack:
        paths = [Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="wb-native-session-"))) for _ in range(2)]
        config = paths[0] / "profile.json"
        def write_locator(value):
            config.write_text(json.dumps({"version": 1, "locators": {"materialList": value}}), encoding="utf-8")

        write_locator(control)
        port, calls = stack.enter_context(serve(respond, observe))
        another_port, other_calls = stack.enter_context(serve(respond, observe))

        def attempt(case, profile, authenticated, used_port=port, observed=calls, *, listed=True):
            args = [probe, str(config), str(used_port)]
            if profile is not None:
                args.append(str(profile))
            before = len(observed)
            result = subprocess.run(args, capture_output=True, timeout=18)
            actual = observed[before:]
            paths = ["/material-fixture", "/api/me"] + (["/api/state", "/api/me"] if authenticated else [])
            assert actual == [("GET", path) for path in paths], (case, actual)
            assert result.returncode == (0 if authenticated else 5), (case, result.returncode)
            if authenticated:
                reply = json.loads(result.stdout)
                assert reply["account"] == "fixture-a" and reply["tasks"] == ["201"], case
                assert reply["listed"] is listed, case
            else:
                assert not result.stdout, case
            print(case)

        attempt("seeded session", paths[0], True)
        mode = "restart"
        attempt("same profile recovers after process exit", paths[0], True)
        control = "work-items-v3"
        attempt("old locator misses renamed control without losing the verified account", paths[0], True, listed=False)
        write_locator(control)
        attempt("changed locator finds renamed control without needing a new cookie", paths[0], True)
        before = len(calls)
        config.write_text('{"version":99}', encoding="utf-8")
        invalid = subprocess.run([probe, str(config), str(port), str(paths[0])],
                                 capture_output=True, timeout=18)
        assert invalid.returncode == 3 and not invalid.stdout and len(calls) == before, "invalid locator opened a session"
        write_locator(control)
        print("bad locator stops before opening the test site")
        attempt("valid locator restores access after invalid config", paths[0], True)
        attempt("new profile cannot use previous session", paths[1], False)
        attempt("off-the-record profile cannot use previous session", None, False)
        attempt("different test port cannot use previous session", paths[0], False, another_port, other_calls)
        mode = "revoked"
        attempt("revoked session returns no tasks", paths[0], False)

        before = len(calls)
        result = subprocess.run([probe, str(config), str(port), str(paths[0].parent)],
                                capture_output=True, timeout=18)
        assert result.returncode == 2 and not result.stdout, "unsafe profile root must be rejected"
        assert len(calls) == before, "unsafe profile root must not open the fixture"
    print("11 tests passed; no production profile, foreign request, or state write")


if __name__ == "__main__":
    run(sys.argv[1])
