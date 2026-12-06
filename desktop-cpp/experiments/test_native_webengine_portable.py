"""Test a movable Windows fixture bundle without resolving Qt from the developer SDK."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from test_native_webengine_loopback import serve


APP_NAMES = ("native_webengine_board_trial.exe", "native_webengine_loopback.exe")
RESOURCES = (
    "icudtl.dat", "qtwebengine_resources.pak", "qtwebengine_devtools_resources.pak",
    "qtwebengine_resources_100p.pak", "qtwebengine_resources_200p.pak", "v8_context_snapshot.bin",
)
HERE = Path(__file__).resolve().parent


def run(arguments, directory, environment, timeout=90):
    result = subprocess.run(arguments, cwd=directory, env=environment, capture_output=True, timeout=timeout)
    if result.returncode != 0:
        raise RuntimeError(result.stderr.decode(errors="replace") + result.stdout.decode(errors="replace"))
    return result.stdout.decode(errors="replace").strip()


def deploy(sdk, compiled, output):
    with tempfile.TemporaryDirectory(prefix="wb-portable-stage-", dir=output) as stage:
        bundle = Path(stage)
        for name in APP_NAMES:
            shutil.copy2(compiled / name, bundle / name)
        env = {**os.environ, "PATH": str(sdk / "bin") + os.pathsep + os.environ.get("PATH", "")}
        run([sdk / "bin/windeployqt.exe", "--release", "--no-compiler-runtime", "--no-translations",
             "--no-plugins", "--no-patchqt", *(bundle / name for name in APP_NAMES)], bundle, env)

        # Use explicit relative paths rather than Qt's embedded SDK locations.
        (bundle / "qt.conf").write_text("[Paths]\nPrefix=.\nPlugins=plugins\n"
                                        "LibraryExecutables=.\nData=.\nTranslations=translations\n",
                                        encoding="ascii")
        resources = [f"resources/{name}" for name in RESOURCES]
        locales = [f"translations/qtwebengine_locales/{lang}.pak" for lang in ("en-US", "zh-CN")]
        plugins = [f"plugins/platforms/{name}.dll" for name in ("qoffscreen", "qwindows")]
        checked = ["bin/QtWebEngineProcess.exe", "bin/Qt6Core.dll", "bin/Qt6WebEngineCore.dll",
                   *resources, *locales, *plugins]
        for relative in [*resources, *locales, *plugins]:
            target = bundle / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(sdk / relative, target)
        for relative in checked:
            target = bundle / (relative.removeprefix("bin/"))
            if not target.is_file() or digest(sdk / relative) != digest(target):
                raise AssertionError(f"Bundled file missing or different: {relative}")

        new_folder = output / "relocated bundle"
        shutil.move(bundle, new_folder)
    return new_folder


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").digest()


def smoke(sdk, compiled, output):
    output.mkdir(parents=True, exist_ok=False)
    bundle = deploy(sdk, compiled, output)
    env = {key: val for key, val in os.environ.items() if not key.upper().startswith(("QT", "QML"))}
    root = Path(os.environ["SystemRoot"])
    env.update(PATH=os.pathsep.join(map(str, (root / "System32", root))),
               WORKBOX_QA_PORTABLE="1",
               QT_QPA_PLATFORM="offscreen",
               QTWEBENGINE_CHROMIUM_FLAGS="--disable-gpu --lang=zh-CN")
    print(run([sys.executable, HERE / "test_native_webengine_session.py", bundle / APP_NAMES[1]], output, env))
    print(run([sys.executable, HERE / "test_native_webengine_board_trial.py", bundle / APP_NAMES[0]], output, env))

    # Fail the same runnable bundle when its own helper is absent. No fallback to SDK is allowed.
    helper = bundle / "QtWebEngineProcess.exe"
    held = bundle / "QtWebEngineProcess.not-in-use"
    with tempfile.TemporaryDirectory(prefix="wb-bundle-negative-") as temp, \
            serve(lambda *_: (404, "application/json", {})) as (port, requests):
        config = Path(temp) / "profile.json"
        config.write_text('{"version":1,"locators":{"materialList":"work-items-v2"}}', encoding="utf-8")
        helper.rename(held)
        try:
            failed = subprocess.run([bundle / APP_NAMES[1], config, str(port)], cwd=output, env=env,
                                    capture_output=True, timeout=18)
            assert failed.returncode == 10 and not failed.stdout and not requests, "bundle accepted the missing helper"
            assert b"QtWebEngineProcess" in failed.stderr, failed.stderr.decode(errors="replace")
        finally:
            held.rename(helper)
    manifest = {path.relative_to(bundle).as_posix(): digest(path).hex()
                for path in sorted(bundle.rglob("*")) if path.is_file()}
    (output / "fixture-bundle-sha256.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"Relocated bundle passed with system-only PATH, {len(manifest)} files; missing helper rejected")


if __name__ == "__main__":
    if os.name != "nt" or len(sys.argv) != 4:
        raise SystemExit("Usage on Windows: python test_native_webengine_portable.py <Qt SDK> <build> <new output>")
    smoke(*(Path(argument).resolve() for argument in sys.argv[1:]))
