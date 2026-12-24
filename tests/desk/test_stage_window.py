"""The Stage tab of the real window, worked with the mouse of a virtual
screen: what the offscreen tests cannot see, such as a crash inside Qt."""

import json
import os
import sys

import pytest

from config.models import Configuration, Fixture, FixtureMode
from tests.desk import sandbox

_reason = sandbox.missing("xvfb-run")
pytestmark = [pytest.mark.desk,
              pytest.mark.skipif(_reason is not None, reason=str(_reason))]


def _lamp(name, x, y):
    return Fixture(universe=1, address=1, manufacturer="M", model="X",
                   name=name, groups=["PARs"], current_mode="Std",
                   available_modes=[FixtureMode(name="Std", channels=4)],
                   type="PAR", x=x, y=y)


@pytest.fixture(scope="module")
def result(tmp_path_factory):
    folder = tmp_path_factory.mktemp("stage")
    project = folder / "project.lms"
    Configuration(fixtures=[
        _lamp(f"PAR {n + 1}", n - 3.5, -2.0) for n in range(8)
    ]).save(str(project))
    done = sandbox.run(
        ["xvfb-run", "-a", "-s", "-screen 0 1600x1000x24 +extension GLX",
         sys.executable, os.path.join(os.path.dirname(__file__),
                                      "stage_driver.py"), project, folder],
        folder / "home", timeout=90, QT_QPA_PLATFORM="xcb",
        LIBGL_ALWAYS_SOFTWARE="1", LD_LIBRARY_PATH=sandbox.TOOL_LIBRARIES)
    path = folder / "stage.json"
    assert path.exists(), "the app died:\n" + done.stdout[-4000:]
    with open(path) as f:
        return json.load(f)


def test_nothing_went_wrong(result):
    assert result["errors"] == []


def test_a_changed_truss_can_be_deleted(result):
    """Rotated or shortened first, deleting it crashed the app."""
    assert result["deleted rotated"] and result["deleted shortened"]
