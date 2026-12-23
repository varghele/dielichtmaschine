"""The shutter is opened at the value the fixture definition gives (v1.5.6).

Found by playing the demo shows in the real QLC+: the export left every
shutter at 0, which is closed on a MAC Aura or a MagicBlade, and the native
output sent 255 everywhere, which is the fastest strobe on others.
"""

import xml.etree.ElementTree as ET

import pytest

from config.models import (
    ColourBlock, Configuration, DimmerBlock, Fixture, FixtureGroup,
    FixtureMode, LightBlock, LightLane, ShowPart, Song, TimelineData,
    Universe)
from utils.artnet.arbiter import render_visible_floor
from utils.artnet.dmx_manager import DMXManager
from utils.create_workspace import create_qlc_workspace
from utils.fixture_utils import load_fixture_definitions_from_qlc
from utils.shutter import open_value, shutter_values_to_export

NS = "{http://www.qlcplus.org/Workspace}"
# manufacturer, model, mode, shutter channel, dimmer channel
AURA = ("Martin", "MAC Aura", "Standard", 0, 1)
BLADE = ("Ayrton", "MagicBlade R", "St (20ch)", 11, 12)
SPOT = ("Varytec", "Hero Spot 60", "14 Channel", 6, 5)


def _channel(*capabilities):
    return {"capabilities": [
        dict(min=low, max=high, name=name, preset=preset)
        for low, high, name, preset in capabilities]}


@pytest.mark.parametrize("capabilities, value", [
    ([(0, 9, "x", "ShutterOpen"), (10, 250, "x", "StrobeSlowToFast"),
      (251, 255, "x", "ShutterOpen")], 255),
    ([(0, 10, "Open (no strobe)", "ShutterOpen"),
      (11, 255, "x", "StrobeSlowToFast")], 0),
    ([(0, 19, "x", "ShutterClose"), (20, 24, "x", "ShutterOpen"),
      (25, 255, "x", "StrobeSlowToFast")], 22),
    ([(0, 8, "Open", None), (9, 255, "Strobe (Slow to Fast)", None)], 0),
    ([(0, 63, "Closed", None), (64, 127, "Shutter open", None),
      (128, 255, "Open pulse, slow to fast", None)], 95),
    ([(0, 255, "Flash duration", None)], 255),
    ([], 255),
])
def test_open_value(capabilities, value):
    assert open_value(_channel(*capabilities)) == value


def _config(kind):
    maker, model, mode, *_ = kind
    fixture = Fixture(
        universe=1, address=1, manufacturer=maker, model=model, name="Lamp",
        group="Lamps", current_mode=mode,
        available_modes=[FixtureMode(name=mode, channels=20)], type="MH")
    lane = LightLane("Lamps", ["Lamps"], light_blocks=[LightBlock(
        0, 4, "bars.static", dimmer_blocks=[DimmerBlock(0, 4)],
        colour_blocks=[ColourBlock(0, 4, red=255)])])
    song = Song("Song", parts=[ShowPart("A", "#fff", "4/4", 120, 2, "instant")],
                timeline_data=TimelineData(lanes=[lane]))
    return Configuration(
        fixtures=[fixture],
        groups={"Lamps": FixtureGroup(name="Lamps", fixtures=[fixture])},
        universes={1: Universe(id=1, name="U1", output={})},
        songs={"Song": song})


def _values(text):
    numbers = [int(n) for n in text.split(",")] if text else []
    return dict(zip(numbers[::2], numbers[1::2]))


@pytest.mark.parametrize("kind", [AURA, BLADE], ids=lambda k: k[1])
def test_every_exported_look_opens_a_shutter_that_is_closed_at_0(
        qapp, tmp_path, kind):
    """The steps of the show, and every button scene that has the dimmer up."""
    shutter, dimmer = kind[3:]
    path = str(tmp_path / "show.qxw")
    create_qlc_workspace(_config(kind), {
        "generate_vc": True, "scene_presets": True, "group_controls": True,
        "master_presets": True}, path)
    looks = []
    for function in ET.parse(path).getroot().iter(NS + "Function"):
        for step in function.iter(NS + "Step"):
            if function.get("Type") == "Sequence":
                looks.append((function.get("Name"),
                              _values(step.text.split(":")[1])))
        if function.get("Type") == "Scene":
            looks += [(function.get("Name"), _values(v.text))
                      for v in function.iter(NS + "FixtureVal")]
    lit = [(name, v) for name, v in looks if v.get(dimmer)]
    assert len(lit) > 20
    assert [name for name, v in lit if v.get(shutter) != 255] == []
    blackouts = [v for name, v in looks if name.endswith("Blackout")]
    assert blackouts and all(shutter not in v for v in blackouts)


@pytest.mark.parametrize("kind", [AURA, BLADE], ids=lambda k: k[1])
def test_a_fade_keeps_the_shutter_open(qapp, tmp_path, kind):
    """Also in the first step: fading in from 0 there would sweep the
    shutter through its strobe speeds."""
    config = _config(kind)
    block = config.songs["Song"].timeline_data.lanes[0].light_blocks[0]
    for part in (*block.dimmer_blocks, *block.colour_blocks):
        part.ramp_in = part.ramp_out = 1.0
    path = str(tmp_path / "show.qxw")
    create_qlc_workspace(config, {"generate_vc": False}, path)
    steps = [step for function in ET.parse(path).getroot().iter(NS + "Function")
             if function.get("Type") == "Sequence"
             for step in function.iter(NS + "Step")]
    assert len(steps) > 3
    assert {_values(s.text.split(":")[1]).get(kind[3]) for s in steps} == {255}
    assert int(steps[0].get("FadeIn")) == 0


def test_a_shutter_that_is_open_at_0_is_left_out_of_the_export(qapp):
    definition = load_fixture_definitions_from_qlc({SPOT[:2]})
    assert shutter_values_to_export(
        definition["Varytec_Hero Spot 60"], SPOT[2]) == {}


def test_native_output_does_not_strobe_a_lamp_that_is_open_at_0(qapp):
    """Playback, the safe idle state and the idle look."""
    kind = ("Cameo", "HydraBeam 4000 RGBW", None, None, None)
    from utils.fixture_library import get_definition
    import glob
    import os
    root = os.path.dirname(os.path.dirname(os.path.dirname(__file__)))
    source, = glob.glob(os.path.join(root, "custom_fixtures",
                                     "Cameo-HydraBeam-4000*.qxf"))
    tree = ET.parse(source).getroot()
    fx = "{http://www.qlcplus.org/FixtureDefinition}"
    maker = tree.find(fx + "Manufacturer").text
    model = tree.find(fx + "Model").text
    assert get_definition(maker, model) is not None
    definitions = load_fixture_definitions_from_qlc({(maker, model)})
    definition = definitions[f"{maker}_{model}"]
    mode, strobe = next(
        (m["name"], c["number"]) for m in definition["modes"]
        for c in m["channels"] if c["name"] == "Strobe")
    config = _config((maker, model, mode, *kind[3:]))
    manager = DMXManager(config, definitions)
    fixture_map = manager.fixture_maps["Lamp"]
    assert fixture_map.shutter_open == {strobe: 0}
    block = config.songs["Song"].timeline_data.lanes[0].light_blocks[0]
    manager.dmx_state[1][strobe] = 77
    manager._apply_dimmer_block(fixture_map, block.dimmer_blocks[0], 1.0, 0, 1)
    assert manager.dmx_state[1][strobe] == 0
    manager.dmx_state[1][strobe] = 77
    manager._set_safe_idle_state()
    assert manager.dmx_state[1][strobe] == 0
    values, claimed = render_visible_floor(manager.fixture_maps)[1]
    assert (values[strobe], claimed[strobe]) == (0, 1)
