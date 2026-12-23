"""The matrix looks (effects/looks.py) and how they get into DMX, pixel by
pixel (utils/artnet/look_writer.py), docs/matrix-plan.md stage 3."""

import time

import numpy as np
import pytest

from config.models import (Configuration, Fixture, FixtureGroup, FixtureMode,
                           Universe)
from effects.looks import LOOK_REGISTRY, Places, look_colours
from gui.tabs.live_tab import COLOUR_SWATCHES, LiveState
from utils.artnet.dmx_manager import DMXManager
from utils.artnet.live_layer import LiveBuskLayer
from utils.artnet.look_writer import LookPlan
from utils.matrix_grid import Cell, Grid

RED, CYAN = (255, 40, 80), (78, 203, 212)


def grid(*rows):
    """A grid with so many cells in each row, from the top."""
    most = max(rows)
    cells = []
    for row, count in enumerate(rows):
        for n in range(count):
            u = n / (count - 1) if count > 1 else 0.5
            cells.append(Cell(0, len(cells), (), row, round(u * (most - 1)),
                              u, 1 - row / (len(rows) - 1)
                              if len(rows) > 1 else 0.5))
    return Grid(len(rows), most, tuple(cells), ())


def light(look, places, beat, second=None):
    return look_colours(look, places, beat, RED, second)[0]


# -- the looks ---------------------------------------------------------------

@pytest.mark.parametrize("shape", [(1,), (8,), (12, 8, 8), (5,) * 5, (1,) * 6])
@pytest.mark.parametrize("look", sorted(LOOK_REGISTRY))
def test_every_look_on_every_shape(look, shape):
    places = Places.of(grid(*shape))
    for second in (None, CYAN):
        pictures = []
        for beat in np.arange(0, 24, 0.25):
            brightness, colour = look_colours(look, places, beat, RED, second)
            assert brightness.shape == (sum(shape),)
            assert colour.shape == (sum(shape), 3)
            assert np.all((brightness >= 0) & (brightness <= 1))
            assert np.all((colour >= 0) & (colour <= 255.001))
            pictures.append(np.round(brightness[:, None] * colour))
        assert any(np.any(p != pictures[0]) for p in pictures), "stands still"
        assert max(p.max() for p in pictures) > 150, "never bright"
        again = look_colours(look, places, 3.25, RED, second)
        assert np.array_equal(np.round(again[0][:, None] * again[1]),
                              pictures[13])


def test_roll_runs_from_left_to_right_and_changes_the_colour():
    places = Places.of(grid(8, 8))
    brightest = [places.u[light("roll", places, beat).argmax()]
                 for beat in (0.8, 2.0, 3.2)]
    assert brightest == sorted(brightest) and brightest[0] < brightest[2]
    assert look_colours("roll", places, 2, RED, CYAN)[1][0] == \
        pytest.approx(RED)
    assert look_colours("roll", places, 6, RED, CYAN)[1][0] == \
        pytest.approx(CYAN)


def test_ripple_is_alike_on_all_sides():
    places = Places.of(grid(*[7] * 7))
    picture = light("ripple", places, 1.3).reshape(7, 7)
    assert np.allclose(picture, picture[::-1])
    assert np.allclose(picture, picture[:, ::-1])
    assert np.allclose(picture, picture.T)


def test_wave_reaches_the_lower_rows_later():
    places = Places.of(grid(9, 9, 9))
    picture = light("wave", places, 1.0).reshape(3, 9)
    assert not np.allclose(picture[0], picture[2])
    later = light("wave", places, 1.0 + 0.35 * 4).reshape(3, 9)
    assert np.allclose(later[2], picture[0])


def test_rain_falls():
    places = Places.of(grid(*[1] * 10))
    rows = []
    for beat in np.arange(0, 40, 0.05):
        level = light("rain", places, beat)
        if level.max() > 0.9:
            rows.append(int(level.argmax()))
    steps = np.diff(rows)
    # Down one by one; up only when the next drop starts at the top.
    assert set(steps[steps > 0]) == {1}
    assert (steps < 0).any()


def test_checker_alternates_also_on_an_uneven_row():
    places = Places.of(grid(12, 8))
    now, next_beat = (light("checker", places, b) for b in (0.5, 1.5))
    for row in (0, 1):
        assert np.all(np.diff(now[places.row == row]) != 0)
    assert np.allclose(now + next_beat, 1)


def test_neighbouring_columns_of_the_rain_are_not_alike():
    places = Places.of(grid(*[40] * 6))
    frames = np.array([light("rain", places, b).reshape(6, 40)
                       for b in np.arange(0, 20, 0.5)])
    left, right = frames[:, :, :-1].ravel(), frames[:, :, 1:].ravel()
    assert abs(np.corrcoef(left, right)[0, 1]) < 0.15


# -- into DMX ------------------------------------------------------------------

CHANNELS = {
    "dimmer": ("IntensityMasterDimmer", "Intensity"),
    "red": ("IntensityRed", "Intensity"),
    "green": ("IntensityGreen", "Intensity"),
    "blue": ("IntensityBlue", "Intensity"),
    "white": ("IntensityWhite", "Colour"),
    "cyan": ("IntensityCyan", "Colour"),
    "magenta": ("IntensityMagenta", "Colour"),
    "yellow": ("IntensityYellow", "Colour"),
    "wheel": ("ColorWheel", "Colour"),
}


def rig(*lamps):
    """(plan, config, maps, grid) of one group; a lamp is the names of its
    channels, and its pixels are the repeats of a colour (or dimmers)."""
    fixtures, definitions, cells, address = [], {}, [], 1
    for number, names in enumerate(lamps):
        model = f"Lamp {number}"
        fixtures.append(Fixture(
            universe=1, address=address, manufacturer="T", model=model,
            name=model, group="G", current_mode="M", type="PAR",
            available_modes=[FixtureMode(name="M", channels=len(names))],
            x=float(number)))
        channels = [{"name": f"{n} {name}", "preset": CHANNELS[name][0],
                     "group": CHANNELS[name][1], "capabilities": []}
                    for n, name in enumerate(names)]
        definitions[f"T_{model}"] = {
            "manufacturer": "T", "model": model, "channels": channels,
            "modes": [{"name": "M", "channels": [
                {"number": n, "name": c["name"]}
                for n, c in enumerate(channels)]}]}
        address += len(names)
        counts = {name: [n for n, other in enumerate(names) if other == name]
                  for name in names}
        light_only = {k: v for k, v in counts.items()
                      if k != "dimmer" or set(names) == {"dimmer"}}
        pixels = max(map(len, light_only.values()))
        for n in range(pixels):
            cells.append((number, n, tuple(
                v[n] for v in light_only.values() if len(v) == pixels)
                if pixels > 1 else ()))
    config = Configuration(
        fixtures=fixtures, universes={1: Universe(1, "U", {})},
        groups={"G": FixtureGroup("G", fixtures)})
    total = len(cells)
    picture = Grid(1, total, tuple(
        Cell(f, n, ch, 0, i, i / max(1, total - 1), 0.5)
        for i, (f, n, ch) in enumerate(cells)), (0,) * len(lamps))
    maps = DMXManager.build_fixture_maps(config, definitions)
    assert len(maps) == len(lamps)
    return LookPlan(picture, fixtures, maps), config, maps, picture


def frame(plan, look="checker", beat=0.0, first=RED, second=None, **options):
    values, masks = {}, {}
    plan.write(values, masks, look, beat, first, second, **options)
    return values[1], masks[1]


def test_each_pixel_of_a_bar_on_its_own():
    plan, *_ = rig(["dimmer"] + ["red", "green", "blue"] * 4)
    values, masks = frame(plan, level=0.5)
    assert values[0] == 128                 # the group's level, once
    pixels = [tuple(values[1 + 3 * n:4 + 3 * n]) for n in range(4)]
    assert pixels == [RED, (0, 0, 0), RED, (0, 0, 0)]
    assert sum(masks) == 13
    values, _ = frame(plan, second=CYAN)
    assert [tuple(values[1 + 3 * n:4 + 3 * n]) for n in range(2)] == [
        RED, CYAN]


def test_without_a_dimmer_the_level_is_in_the_colour():
    plan, *_ = rig(["red", "green", "blue"])
    values, _ = frame(plan, level=0.5)
    assert tuple(values[:3]) == (128, 20, 40)


def test_a_lamp_with_a_wheel_gets_the_brightness_on_the_dimmer():
    plan, *_ = rig(["dimmer", "wheel"], ["dimmer", "wheel"])
    values, _ = frame(plan, first=(255, 0, 0))
    assert (values[0], values[2]) == (255, 0)
    assert values[1] == values[3] == 37     # red
    # Between two colours the wheel only ever stands on one of them.
    slots = {frame(plan, "wave", beat, (255, 0, 0), (0, 0, 255))[0][1]
             for beat in np.arange(0, 8, 0.1)}
    assert slots == {37, 188}


def test_cmy_keeps_its_colour_while_the_dimmer_moves():
    plan, *_ = rig(["dimmer", "cyan", "magenta", "yellow"],
                   ["dimmer", "cyan", "magenta", "yellow"])
    values, _ = frame(plan)
    assert (values[0], values[4]) == (255, 0)
    assert tuple(values[1:4]) == tuple(values[5:8]) == (0, 215, 175)


@pytest.mark.parametrize("lamp", [["dimmer"] * 4, ["white"] * 4])
def test_lamps_without_colour_show_light_and_dark(lamp):
    plan, *_ = rig(lamp)
    for second in (None, CYAN):
        values, _ = frame(plan, second=second, level=0.5)
        assert list(values[:4]) == [128, 0, 128, 0]


def test_white_is_for_pure_white_only():
    plan, *_ = rig(["red", "green", "blue", "white"])
    assert frame(plan, first=(255, 255, 255))[0][3] == 255
    assert frame(plan)[0][3] == 0


def test_flash_and_a_dimmer_pattern_below():
    plan, *_ = rig(["dimmer"], ["dimmer"], ["dimmer"])
    assert list(frame(plan, full=True)[0][:3]) == [255] * 3
    values, masks = {1: bytearray(512)}, {1: bytearray(512)}
    values[1][:3] = bytes((200, 200, 100))
    plan.write(values, masks, "checker", 0, RED, keep_dimmer=True)
    assert list(values[1][:3]) == [200, 0, 100]


# -- on the Live tab -------------------------------------------------------------

@pytest.fixture
def live(qapp, monkeypatch):
    _, config, maps, picture = rig(["dimmer", "red", "green", "blue"],
                                   ["dimmer", "red", "green", "blue"])
    monkeypatch.setattr("utils.artnet.live_layer.group_grid",
                        lambda *_: picture)
    state = LiveState()
    state.update_from_config(["G"])
    state.set_selection(["G"])
    layer = LiveBuskLayer(state, lambda: config, COLOUR_SWATCHES)
    layer.set_fixture_maps(maps)
    return state, layer


def colours(layer, now):
    values, _ = layer.render(now)[1]
    return tuple(values[1:4]), tuple(values[5:8])


def test_a_look_takes_the_colours_of_the_swatch(live):
    state, layer = live
    state.stage_look("checker")
    assert colours(layer, 0) == ((255,) * 3, (0,) * 3)
    state.stage_colour("red")
    assert colours(layer, 0) == (RED, (0,) * 3)
    state.stage_colour("red_cyan")
    assert colours(layer, 0) == (RED, CYAN)
    state.stage_colour_fx("rainbow")
    a, b = colours(layer, 0)
    assert a != b and max(a) == 255
    state.release_all()
    assert layer.render(0) == {}


def test_a_look_runs_in_the_tempo_and_pauses(live):
    state, layer = live
    state.stage_look("checker")
    state.set_bpm(60)
    first = colours(layer, 100.0)
    assert colours(layer, 100.9) == first
    assert colours(layer, 101.1) != first
    # Twice the tempo from here on; no jump at the change (1.1 beats).
    state.set_bpm(120)
    assert colours(layer, 101.5) != first       # 1.9
    assert colours(layer, 101.6) == first       # 2.1
    state.toggle_pause(0)
    assert colours(layer, 102.2) == first
    state.toggle_pause(0)
    assert colours(layer, 102.6) == first       # 2.1 was kept, plus 0.8
    assert colours(layer, 102.8) != first


def test_the_level_flash_and_blackout(live):
    state, layer = live
    state.stage_look("checker")
    state.set_submaster("G", 50)
    assert layer.render(0)[1][0][0] == 128
    state.set_flash("G", True)
    assert colours(layer, 0) == ((255,) * 3, (255,) * 3)
    state.set_flash("G", False)
    state.set_blackout(True)
    assert layer.render(0)[1][0][0] == 0


def test_the_festival_rig_stays_fast(qapp):
    """All 60 lamps with every pixel. Measured 0.3 ms; the bound is for a
    busy computer."""
    from utils.fixture_utils import load_fixture_definitions_from_qlc
    config = Configuration.load("demos/rigs/festival_mainstage.lms")
    config.groups = {"All": FixtureGroup("All", list(config.fixtures))}
    maps = DMXManager.build_fixture_maps(
        config, load_fixture_definitions_from_qlc(
            {(f.manufacturer, f.model) for f in config.fixtures}))
    state = LiveState()
    state.update_from_config(["All"])
    state.set_selection(["All"])
    layer = LiveBuskLayer(state, lambda: config, COLOUR_SWATCHES)
    layer.set_fixture_maps(maps)
    for look in LOOK_REGISTRY:
        state.looks = {"All": look}
        layer.render(0)
        times = []
        for n in range(20):
            start = time.perf_counter()
            layer.render(n / 44)
            times.append(time.perf_counter() - start)
        assert sorted(times)[10] < 0.005, look


def test_the_grid_is_kept_until_a_lamp_moves():
    from utils.matrix_grid import group_grid
    _, config, _, _ = rig(["dimmer"], ["dimmer"])
    group = config.groups["G"]
    grid = group_grid(config, group)
    assert group_grid(config, group) is grid
    config.fixtures[0].x = -5.0
    assert group_grid(config, group) is not grid
