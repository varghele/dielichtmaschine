"""A text on a wall of sunstrips, played from the timeline and drawn in the
3D view: from the audience it reads from left to right
(docs/matrix-plan.md, stage 6). ``TEXT_3D_PICTURES=<folder>`` keeps the
pictures to look at."""

import os

import glm
import moderngl
import numpy as np
import pytest
from PIL import Image

from config.models import (ColourBlock, Configuration, DimmerBlock, Fixture,
                           FixtureGroup, FixtureMode, LightBlock, LightLane,
                           ShowPart, Song, TimelineData, Universe)
from effects.pixel_font import text_pixels
from utils.fixture_library import get_definition
from utils.orientation import MOUNTING_PRESET_ANGLES
from utils.render.offline_renderer import OfflineRenderer

MAKE, MODEL, MODE = "Showtec", "Sunstrip Active", "10 Channels Mode"
WORDS = "LÖ5"           # none of it reads the same from behind


def _wall():
    """Seven rows of three strips with ten lamps each."""
    yaw, pitch, roll = MOUNTING_PRESET_ANGLES["wall_back"]
    fixtures = [Fixture(
        universe=1, address=1 + 10 * n, manufacturer=MAKE, model=MODEL,
        name=f"F{n}", groups=["G"], current_mode=MODE, type="SUNSTRIP",
        available_modes=[FixtureMode(name=MODE, channels=10)],
        x=1.1 * (n % 3 - 1), y=0.0, z=0.6 + 0.42 * (n // 3),
        mounting="wall_back", yaw=yaw, pitch=pitch, roll=roll,
        orientation_uses_group_default=False, z_uses_group_default=False)
        for n in range(21)]
    config = Configuration(
        fixtures=fixtures, groups={"G": FixtureGroup("G", list(fixtures))},
        universes={1: Universe(id=1, name="U", output={})})
    config.stage_width = config.stage_height = 4
    return config


def _picture(config, tmp_path):
    song = Song("S", parts=[ShowPart("P", "#F0562E", "4/4", 120.0, 1,
                                     "instant")],
                timeline_data=TimelineData(lanes=[LightLane(
                    "L", ["G"], light_blocks=[LightBlock(
                        0, 2, "", dimmer_blocks=[DimmerBlock(0, 2)],
                        colour_blocks=[ColourBlock(
                            0, 2, red=255, look="text",
                            look_text=WORDS)])])]))
    renderer = OfflineRenderer(
        config, song, {f"{MAKE}_{MODEL}": get_definition(
            MAKE, MODEL).to_legacy_dict()}, "Front", width=1280, height=720,
        show_gizmos=False)
    path, = renderer.capture_stills([0.5], str(tmp_path))
    return np.asarray(Image.open(path)).astype(int), renderer._setup_camera()


def test_text_reads_from_left_to_right(tmp_path):
    try:
        moderngl.create_standalone_context().release()
    except Exception as error:
        pytest.skip(f"no GL context: {error}")
    config = _wall()
    image, view = _picture(config, tmp_path)
    folder = os.environ.get("TEXT_3D_PICTURES")
    if folder:
        os.makedirs(folder, exist_ok=True)
        Image.fromarray(image.astype(np.uint8)).save(
            os.path.join(folder, "text_in_3d.png"))

    seen = np.zeros((7, 30), dtype=bool)
    columns = []
    for row in range(7):
        for col in range(30):
            # Lamps sit on 90 % of a strip of 1 m, stage left to right.
            strip, lamp = divmod(col, 10)
            x = 1.1 * (strip - 1) + 0.09 * (lamp - 4.5)
            at = view * glm.vec4(x, 0.6 + 0.42 * (6 - row), 0.0, 1.0)
            px = round((at.x / at.w + 1) / 2 * image.shape[1])
            py = round((1 - at.y / at.w) / 2 * image.shape[0])
            columns.append(px)
            seen[row, col] = image[py - 1:py + 3, px - 1:px + 2].max(
                axis=(0, 1)).min() > 230
    for start in range(0, len(columns), 30):    # left on the screen is left
        assert columns[start:start + 30] == sorted(columns[start:start + 30])
    words = text_pixels(WORDS)
    left = (30 - words.shape[1]) // 2
    expected = np.zeros((7, 30), dtype=bool)
    expected[:, left:left + words.shape[1]] = words
    assert np.array_equal(seen, expected), "\n".join(
        "".join("#" if lit else "." for lit in line) for line in seen)


@pytest.mark.parametrize("kind, size", [
    (("Varghele", "LED BAR", "40 Channels Mode"), (1, 10)),
    (("Stairville", "LED Matrix Blinder 5x5", "26-Channel"), (5, 5))])
def test_the_3d_view_places_pixels_as_the_grid_does(kind, size):
    """Each pixel is drawn, row by row from the top (utils/matrix_grid.py)."""
    from utils.fixture_capabilities import detect_capabilities
    from visualizer.renderer.chassis import make_chassis_geometry
    from visualizer.renderer.emitters import CellArrayRunner
    try:
        context = moderngl.create_standalone_context()
    except Exception as error:
        pytest.skip(f"no GL context: {error}")
    make, model, mode = kind
    caps = detect_capabilities(get_definition(make, model).root, mode)
    offsets = CellArrayRunner(caps.emitter, caps.body_dims_m).cell_offsets
    assert (len({round(o.x, 4) for o in offsets}),
            len({round(o.y, 4) for o in offsets})) == size
    assert [(-round(o.y, 4), round(o.x, 4)) for o in offsets] == sorted(
        (-round(o.y, 4), round(o.x, 4)) for o in offsets)
    chassis = make_chassis_geometry(
        context, caps.chassis, caps.body_dims_m, caps.emitter)
    drawn = getattr(chassis, "_slab_vaos", None) or chassis._lamp_vaos
    assert len(drawn) == size[0] * size[1]
    chassis.release()
    context.release()
