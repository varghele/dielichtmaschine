"""How large a lamp is from above (utils/fixture_size.py), and which lamps
stand in one place (utils/free_places.stacks_of), for the printed plot.

Stage 11 of docs/stage-setup-plan.md, findings 40 and 42.
"""

import itertools
import os
import random
import xml.etree.ElementTree as ET
from types import SimpleNamespace

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from config.models import Configuration
from gui.StageView import StageView
from tests.unit.test_plot_truth import lamp
from utils.fixture_library import body_m, get_definition
from utils.fixture_size import BAR_BODY_M, body_of, footprint
from utils.free_places import stacks_of
from utils.orientation import MOUNTING_PRESET_ANGLES, plan_axes
from utils.tcp.protocol import _parse_qxf_for_visualizer

LED_BAR = ("Varghele", "LED BAR")               # 5 x 100 cm, 10 pixels
SUNSTRIP = ("Showtec", "Sunstrip Active")       # 100 x 13 x 8 cm, 10 lamps


@pytest.mark.parametrize("model, mounting, roll, size, cells", [
    (SUNSTRIP, "hanging", 0, (1.0, 0.13), (10, 1)),
    (SUNSTRIP, "wall_back", 0, (1.0, 0.08), (10, 1)),
    (SUNSTRIP, "wall_back", 90, (0.13, 0.08), (1, 1)),
    (LED_BAR, "standing", 0, (0.05, 1.0), (1, 10)),
    (LED_BAR, "wall_back", 0, (0.05, 0.05), (1, 1))])
def test_from_above(model, mounting, roll, size, cells):
    fixture = lamp("B", 0, 0, kind="PIXELBAR")
    fixture.manufacturer, fixture.model = model
    yaw, pitch, preset_roll = MOUNTING_PRESET_ANGLES[mounting]
    seen = footprint(fixture, yaw, pitch, preset_roll + roll)
    assert (seen.across, seen.deep) == pytest.approx(size)
    assert seen.cells == cells


@pytest.mark.parametrize("model", (LED_BAR, SUNSTRIP))
@pytest.mark.parametrize("mounting, pitch, roll", [
    ("wall_back", 20, 30), ("wall_back", -30, 30), ("wall_back", 30, 45),
    ("hanging", 45, 45), ("wall_left", 15, 70), ("wall_back", 0, 30),
    ("wall_back", 20, 0), ("standing", 0, 25)])
def test_a_bar_that_leans_and_is_tilted(model, mounting, pitch, roll):
    """The drawn rectangle lies on the body as it is seen from above, also
    when that is long in local Y: it was a block five times as large."""
    fixture = lamp("B", 0, 0, kind="PIXELBAR")
    fixture.manufacturer, fixture.model = model
    yaw, preset_pitch, preset_roll = MOUNTING_PRESET_ANGLES[mounting]
    angles = yaw, preset_pitch + pitch, preset_roll + roll
    seen = footprint(fixture, *angles)
    size = np.array(body_m(get_definition(*model)))
    corners = np.array(list(itertools.product((-0.5, 0.5), repeat=3))) * size
    points = (corners @ plan_axes(*angles))[:, :2]
    turn = np.radians(seen.angle)
    along = points @ (np.cos(turn), np.sin(turn))
    across = points @ (-np.sin(turn), np.cos(turn))
    assert np.ptp(along) == pytest.approx(seen.across)
    assert np.ptp(across) == pytest.approx(seen.deep)
    # No rectangle around the body is much smaller, whatever its direction.
    least = min(np.ptp(points @ (np.cos(a), np.sin(a)))
                * np.ptp(points @ (-np.sin(a), np.cos(a)))
                for a in np.radians(np.arange(0, 90, 0.5)))
    assert seen.across * seen.deep < 1.15 * least


def test_a_moving_head_is_as_high_as_its_base_is_long():
    """Its height runs along the axis of its base, as in the 3D view."""
    fixture = lamp("M", 0, 0, kind="MH")
    fixture.manufacturer, fixture.model = "Varytec", "Hero Spot 60"
    seen = footprint(fixture, 0.0, 90.0, 0.0)
    assert sorted((seen.across, seen.deep)) == pytest.approx([0.144, 0.214])


def test_the_source_is_that_of_the_3d_view():
    for model in (LED_BAR, SUNSTRIP, ("Martin", "MAC Aura")):
        seen = _parse_qxf_for_visualizer(*model, "")["physical"]
        assert (seen["width"], seen["height"], seen["depth"]) == \
            body_m(get_definition(*model))


def test_a_file_that_does_not_say():
    assert body_of(None, "BAR") == BAR_BODY_M
    assert body_m(None) is None
    unknown = lamp("X", 0, 0, kind="BAR")
    seen = footprint(unknown, 0.0, 90.0, 0.0)
    assert (seen.across, seen.deep) == pytest.approx((1.0, 0.1))


@pytest.mark.parametrize("size, body", [
    ({"Width": "0", "Height": "0", "Depth": "0"}, BAR_BODY_M),
    ({"Width": "0", "Height": "1000", "Depth": "50"}, (1.0, 0.1, 0.05)),
    ({"Width": "a", "Height": "1", "Depth": "1"}, BAR_BODY_M),
    ({"Width": "900", "Height": "80", "Depth": "0"}, (0.9, 0.08, 0.1))])
def test_a_size_of_nothing(size, body):
    root = ET.Element("FixtureDefinition")
    ET.SubElement(ET.SubElement(root, "Physical"), "Dimensions", size)
    assert body_of(SimpleNamespace(root=root), "BAR") == body


def test_the_rule_is_that_of_the_plan(qapp):
    """20 cm both ways from the top one."""
    assert stacks_of([(0, 0, 1), (0.19, 0.19, 2), (0.2, 0, 3),
                      (0.19, 0.1, 2)]) == [[2, 3, 1], [0]]
    rng = random.Random(4)
    fixtures = [lamp(f"L{n}", rng.randrange(20) * 0.07,
                     rng.randrange(20) * 0.07, rng.randrange(4) + 1.0)
                for n in range(60)]
    view = StageView()
    view.set_config(Configuration(fixtures=fixtures))
    view.find_stacks()
    heads = {fixtures[stack[0]].name: len(stack) for stack in stacks_of(
        [(f.x, f.y, f.z) for f in fixtures])}
    plan = {name: item.here for name, item in view.fixtures.items()
            if not item.covered}
    view.deleteLater()
    assert plan == heads
