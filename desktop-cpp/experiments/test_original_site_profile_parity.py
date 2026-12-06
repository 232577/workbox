"""Compare the standalone native probe with the exact reviewed Python candidate."""
import json
from pathlib import Path
import random
import subprocess
import sys
import tempfile
import types


REFERENCE = "2189eb658d4b26305f3784d14852154e2eef48aa"
REFERENCE_PATH = "workbox/team_delivery/operation_profile.py"


def load_reference(repo):
    source = subprocess.check_output(["git", "-C", repo, "show", f"{REFERENCE}:{REFERENCE_PATH}"])
    oracle = types.ModuleType("profile_reference")
    sys.modules[oracle.__name__] = oracle
    exec(compile(source, f"{REFERENCE}:{REFERENCE_PATH}", "exec"), vars(oracle))
    return oracle


def samples():
    base = b'{"version":1}'
    yield from [
        base, b"\xef\xbb\xbf" + base, b"", base + b" " * (8192 - len(base)),
        base + b" " * (8193 - len(base)), b"\xef\xbb\xbf" * 2 + base,
        base + b"\0", base + b"\0x", b"\0" + base, base + b"#",
        base[:-1] + b",}", b"// comment\n" + base, b"[]", b"null", b"{}",
        b'{"version":true}', b'{"version":1.0}', b'{"version":1e0}',
        b'{"version":2}', b'{"version":"1"}', b'{"version":1,"version":1}',
        br'{"version":1,"\u0076ersion":1}', b'{"version":1,"url":"example.invalid"}',
        b'{"version":1,"locators":{"unknown":"custom"}}',
        b'{"version":1,"locators":{"materialList":"matPager"}}',
        b'{"version":1,"locators":{"materialList":"custom","materialPager":"custom"}}',
        b'{"version":1,"locators":{"materialList":"alpha","materialList":"beta"}}',
        br'{"version":1,"locators":{"materialList":"alpha","material\u004cist":"beta"}}',
        br'{"version":1,"locators":{"materialList":"\u0041abc"}}',
        br'{"version":1,"locators":{"materialList":"X\u0000"}}',
        b'{"version":1,"locators":{"materialList":"\xff"}}',
        b'{"version":1,"locators":{"materialList":"A\\n"}}',
        b'{"version":1,"allowed_actions":["complete-material","complete-material"]}',
        b'{"version":1,"allowed_actions":["open"]}', b'{"version":1,"allowed_actions":[]}',
        b'{"version":1,"locators":[]}', b'{"version":1,"allowed_actions":{}}',
        b'{"version":1,"allowed_actions":[true]}', b'{"version":1,"allowed_actions":[[]]}',
        b'{"version":1,"locators":{"materialList":' + b'[' * 300 + b'1' + b']' * 300 + b'}}',
    ]
    for value in ("A", "9a", "_a", "X" * 64, "X" * 65, "X#Y", "X Y", "中文", True, None):
        yield json.dumps({"version": 1, "locators": {"materialList": value}}).encode()
    yield json.dumps({
        "version": 1,
        "locators": {
            name: f"Control_{index}" for index, name in enumerate((
                "materialList", "materialPager", "personalOnly", "completedToggle",
                "refreshButton", "refreshStatus",
            ))
        },
        "allowed_actions": ["start-material", "reveal"],
    }).encode()
    mutations = random.Random(20903008)
    good = b'{"version":1,"locators":{"materialList":"WorkList"},"allowed_actions":["reveal"]}'
    for _ in range(100):
        index = mutations.randrange(len(good))
        yield good[:index] + bytes([mutations.randrange(256)]) + good[index + 1:]


def check_windows_share_denial(exe, fixture):
    if sys.platform != "win32":
        return
    from ctypes import WinDLL, get_last_error
    from ctypes import wintypes

    kernel = WinDLL("kernel32", use_last_error=True)
    open_file = kernel.CreateFileW
    open_file.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                          wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
    open_file.restype = wintypes.HANDLE
    close_file = kernel.CloseHandle
    close_file.argtypes = (wintypes.HANDLE,)
    close_file.restype = wintypes.BOOL
    handle = open_file(str(fixture), 0x80000000, 0, None, 3, 0x80, None)
    if handle in (None, wintypes.HANDLE(-1).value):
        raise OSError(get_last_error(), "unable to lock the anonymous fixture")
    try:
        locked = subprocess.run([exe, str(fixture)], capture_output=True, timeout=5)
        assert locked.returncode == 3 and not locked.stdout, locked
    finally:
        if not close_file(handle):
            raise OSError(get_last_error(), "unable to release the anonymous fixture")
    reopened = subprocess.run([exe, str(fixture)], capture_output=True, timeout=5)
    assert reopened.returncode == 0 and json.loads(reopened.stdout)["allowed_actions"] == ["reveal"], reopened
    print("Windows file locked exclusively: refused while locked; correct profile accepted after release")


def main(exe, repo):
    oracle = load_reference(repo)
    accepted = rejected = 0
    with tempfile.TemporaryDirectory(prefix="workbox-profile-fixture-") as temp:
        fixture = Path(temp) / "\u539f\u7ad9\u64cd\u4f5c\u914d\u7f6e.json"
        defaults = oracle.default_profile()
        missing = subprocess.run([exe, str(fixture)], capture_output=True, timeout=5)
        assert missing.returncode == 0 and json.loads(missing.stdout) == {
            "locators": dict(defaults.locators), "allowed_actions": sorted(defaults.allowed_actions),
        }, missing
        unreadable = subprocess.run([exe, temp], capture_output=True, timeout=5)
        assert unreadable.returncode == 3 and not unreadable.stdout, unreadable
        empty_path = subprocess.run([exe, ""], capture_output=True, timeout=5)
        assert empty_path.returncode == 3 and not empty_path.stdout, empty_path
        initial, updated = Path(temp) / "initial.json", Path(temp) / "updated.json"
        initial.write_text('{"version":1,"allowed_actions":["reveal"]}', encoding="utf-8")
        updated.write_text('{"version":1,"allowed_actions":["reveal","reveal"]}', encoding="utf-8")
        subprocess.run([exe, str(initial), str(updated)], capture_output=True, timeout=5, check=True)
        check_windows_share_denial(exe, initial)
        for data in samples():
            try:
                parsed = oracle.parse_profile(data)
                expected = {"locators": dict(parsed.locators), "allowed_actions": sorted(parsed.allowed_actions)}
            except oracle.SiteOperationProfileError:
                expected = None
            fixture.write_bytes(data)
            actual = subprocess.run([exe, str(fixture)], capture_output=True, timeout=5)
            if expected is None:
                assert actual.returncode == 2 and not actual.stdout, (data, actual)
                rejected += 1
            else:
                assert actual.returncode == 0 and json.loads(actual.stdout) == expected, (data, expected, actual)
                accepted += 1
    print(f"exact Python parity: {accepted} accepted and {rejected} rejected inputs")
    print("native loader: missing defaults; folder rejected; valid snapshot retained while invalid next session denies operations")


if __name__ == "__main__":
    main(*sys.argv[1:])
