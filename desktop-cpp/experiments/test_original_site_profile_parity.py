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


def main(exe, repo):
    oracle = load_reference(repo)
    accepted = rejected = 0
    with tempfile.TemporaryDirectory(prefix="workbox-profile-fixture-") as temp:
        fixture = Path(temp) / "profile.json"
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


if __name__ == "__main__":
    main(*sys.argv[1:])
