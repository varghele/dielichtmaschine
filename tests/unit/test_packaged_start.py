"""The packaged app starts without help from the system (v1.5.6).

The trial build of 1.5.6 crashed on every Linux computer without PortAudio,
although the library was in the package.
"""

import ctypes.util
import os
import runpy
import subprocess
import sys

import pytest
import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
HOOK = os.path.join(ROOT, "scripts", "pyinstaller", "rth_bundled_libs.py")


@pytest.fixture
def lookup(tmp_path, monkeypatch):
    monkeypatch.setattr(ctypes.util, "find_library",
                        lambda name: f"system-{name}")
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
    (tmp_path / "libportaudio.so.2").touch()
    runpy.run_path(HOOK)
    return ctypes.util.find_library


def test_a_library_in_the_package_is_found(lookup, tmp_path):
    assert lookup("portaudio") == str(tmp_path / "libportaudio.so.2")


def test_other_libraries_come_from_the_system(lookup):
    assert lookup("GL") == "system-GL"


def test_the_build_uses_the_hook():
    with open(os.path.join(ROOT, "lichtmaschine.spec"), encoding="utf-8") as f:
        assert "scripts/pyinstaller/rth_bundled_libs.py" in f.read()


def test_the_release_starts_the_app_before_it_is_packaged():
    with open(os.path.join(ROOT, ".github", "workflows", "release.yml"),
              encoding="utf-8") as f:
        steps = yaml.safe_load(f)["jobs"]["build"]["steps"]
    names = [step.get("name", "") for step in steps]
    start = names.index("Start the built app")
    assert "--smoke-test" in steps[start]["run"]
    assert names.index("Build with PyInstaller") < start
    assert start < min(i for i, n in enumerate(names) if n.startswith("Package"))


def _start(tmp_path, *before):
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen",
               XDG_CONFIG_HOME=str(tmp_path), XDG_DATA_HOME=str(tmp_path),
               XDG_CACHE_HOME=str(tmp_path), PYTHONPATH=ROOT)
    code = "; ".join([*before, "import runpy, sys",
                      "sys.argv = ['main.py', '--smoke-test']",
                      "runpy.run_path('main.py', run_name='__main__')"])
    return subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env,
                          capture_output=True, text=True, timeout=100)


def test_smoke_test_opens_the_window_and_leaves(tmp_path):
    result = _start(tmp_path)
    assert result.returncode == 0, result.stderr[-2000:]


def test_a_failed_start_is_reported(tmp_path):
    result = _start(
        tmp_path, "import gui",
        "gui.MainWindow = lambda: (_ for _ in ()).throw(RuntimeError('no'))")
    assert result.returncode == 1, result.stderr[-2000:]
