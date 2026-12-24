"""The real window on a screen nobody sees: OpenGL, mouse clicks, playback
and ArtNet together, which the offscreen tests have to stub.

The pictures it takes stay in the pytest folder (``result/*.png``); set
``DESK_PICTURES=<folder>`` to have them copied somewhere to look at.
"""

import json
import os
import shutil
import sys

import numpy as np
import pytest
from PIL import Image

from config.models import Configuration
from tests.desk import sandbox

_reason = sandbox.missing("xvfb-run")
pytestmark = [pytest.mark.desk,
              pytest.mark.skipif(_reason is not None, reason=str(_reason))]


@pytest.fixture(scope="module")
def result(tmp_path_factory, worker_id):
    """What the window did. Under ``-n`` the workers share one run: six
    windows with 3D at the same time slow each other down until they miss
    their times."""
    if worker_id == "master":
        return _run_window(tmp_path_factory.mktemp("window"))
    import fcntl
    shared = tmp_path_factory.getbasetemp().parent
    with open(shared / "window.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        path = shared / "window.json"
        if not path.exists():
            path.write_text(json.dumps(
                _run_window(tmp_path_factory.mktemp("window"))))
        return json.loads(path.read_text())


def _run_window(folder):
    config = Configuration.load(os.path.join(
        sandbox.REPO_ROOT, "demos", "shows", "club_band.lms"))
    for universe in config.universes.values():
        universe.output = {"plugin": "ArtNet", "parameters": {
            "ip": "127.0.0.2", "universe": "0", "subnet": "0"}}
    project = folder / "project.lms"
    config.save(str(project))
    shutil.copytree(os.path.join(sandbox.REPO_ROOT, "demos", "shows",
                                 "audiofiles"), folder / "audiofiles")
    pictures = folder / "result"
    pictures.mkdir()
    done = sandbox.run(
        ["xvfb-run", "-a", "-s", "-screen 0 1600x1000x24 +extension GLX",
         sys.executable, os.path.join(os.path.dirname(__file__),
                                      "window_driver.py"), project, pictures],
        folder / "home", timeout=90, QT_QPA_PLATFORM="xcb",
        LIBGL_ALWAYS_SOFTWARE="1", LD_LIBRARY_PATH=sandbox.TOOL_LIBRARIES)
    if os.environ.get("DESK_PICTURES"):
        shutil.copytree(pictures, os.environ["DESK_PICTURES"],
                        dirs_exist_ok=True)
    path = pictures / "result.json"
    assert path.exists(), done.stdout[-4000:]
    with open(path) as f:
        return {**json.load(f), "pictures": str(pictures)}


def test_it_ran_without_an_error(result):
    assert result["errors"] == []
    assert result["platform"] == "xcb"
    assert result["loaded"] and result["closed"]


def test_play_and_stop_with_the_mouse(result):
    assert result["playing"] and result["stopped"]
    assert result["position"] == pytest.approx(result["song time"], abs=0.7)


def test_the_3d_view_draws_and_follows_the_song(result):
    assert result["gl"]
    assert result["3d quiet"] > 0, "the 3D view is black"
    assert result["3d loud"] > 1.5 * result["3d quiet"]


def test_dmx_arrives_only_while_output_is_on(result):
    assert result["frames before output"] == 0
    assert result["frames"] > 30 * 10
    assert result["different frames"] > 20
    assert result["last frame is dark"]
    assert result["silent after output off"]


def test_a_look_moves_in_the_3d_view_and_on_the_wire(result):
    assert max(result["3d look"]) > min(result["3d look"]) + 200
    assert result["different look frames"] > 20


def test_the_faster_3d_view_shows_the_same(result):
    assert result["lamps drawn by"] == [
        "FixtureManager", "BatchedFixtureManager", "FixtureManager"]
    before, faster, back = (np.asarray(Image.open(os.path.join(
        result["pictures"], f"3d-{name}.png")).convert("RGB")).astype(int)
        for name in ("before", "faster", "back"))
    assert (before[..., 0] > before[..., 2] + 25).sum() > 200, "no light"
    for other in (faster, back):
        gap = np.abs(before - other).max(axis=2)
        assert (gap > 8).sum() <= 20, f"{(gap > 8).sum()} pixels differ"


def test_a_midi_board_works_the_live_tab_and_lights_up(result):
    """Over the real MIDI of the system, from a key to its light."""
    if "midi connected" not in result:
        pytest.skip("no virtual MIDI ports on this computer")
    assert result["midi connected"]
    assert result["midi dbo on"] and result["midi dbo off"]
    assert result["midi dark"], "the board stays lit after closing"
