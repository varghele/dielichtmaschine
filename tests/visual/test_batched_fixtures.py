"""Lamps drawn together look like lamps drawn one by one.

Both ways draw the same made-up lamps, one kind per test, so that every
branch of batched_fixtures.py is compared with the renderer it replaces.
Demo rigs and large rigs: scripts/compare_lamp_drawing.py.
"""
import ctypes
import gc
import logging
import zipfile

import glm
import moderngl
import numpy as np
import pytest
import trimesh
from PIL import Image

from tests.unit.test_gdtf_loader import SPOT_DESCRIPTION
from utils.fixture_capabilities import (
    BeamShape, CellArray, CellSegment, Chassis, ColorMixing, ColorMixingMode,
    ColorWheel, ColorWheelEntry, FixtureCapabilities, GoboWheel,
    GoboWheelEntry, HeadDescriptor, LaserVector, Movement, MovementType,
    MultiHead, ParticlePlume, Prism)
from visualizer.renderer.batched_fixtures import (
    BatchedFixtureManager, lamp_matrices, solver_to_gdtf_axes)
from visualizer.renderer.camera import OrbitCamera
from visualizer.renderer.composable_fixtures import FixtureRenderer
from visualizer import lamp_drawing
from visualizer.renderer import batched_fixtures, fixtures

SIZE = (320, 200)
M = ColorMixingMode


def caps(chassis=Chassis.MOVING_YOKE, **more):
    return FixtureCapabilities(chassis=chassis, qlc_type="x",
                               mode_name="Standard", **more)


def yoke(at=0):
    return Movement(MovementType.YOKE, 540, 270, at, at + 1, at + 2, at + 3)


def mix(mode, *names, at=4):
    return ColorMixing(mode, {n: at + i for i, n in enumerate(names)})


WHEEL = ColorWheel(8, [ColorWheelEntry(0, 60, "red", "#FF2010"),
                       ColorWheelEntry(61, 120, "bad", "blue"),
                       ColorWheelEntry(121, 200, "no colour given")])
GOBOS = GoboWheel(9, [GoboWheelEntry(i * 30, i * 30 + 29, name)
                      for i, name in enumerate(
                          ("open", "dot", "star", "line", "triangle", "cross",
                           "leaves"))])
RGB = ("red", "green", "blue")


def cells(n, dimmer=True, color=True):
    return [CellSegment(*((5 * i, 5 * i + 1, 5 * i + 2, 5 * i + 3)
                          if color else (None,) * 4),
                        dimmer_channel=5 * i + 4 if dimmer else None)
            for i in range(n)]


KINDS = {
    "spot": caps(movement=yoke(), color_wheel=WHEEL, dimmer_channel=10,
                 gobo_wheel=GOBOS, focus_channel=11, zoom_channel=12,
                 beam=BeamShape(8, 40), prism=Prism(13, 3)),
    "prism of five, colours mixed": caps(
        movement=yoke(), color_mixing=mix(M.CMY, "cyan", "magenta", "yellow"),
        color_wheel=WHEEL, dimmer_channel=10, prism=Prism(13, 5)),
    "every colour": caps(movement=yoke(), dimmer_channel=10, color_mixing=mix(
        M.RGBWAUV, *RGB, "white", "amber", "uv")),
    "hsl": caps(Chassis.PAR, dimmer_channel=10, color_mixing=mix(
        M.HSL, "hue", "saturation", "lightness")),
    "hsv, no dimmer": caps(Chassis.PAR, beam=BeamShape(20, 20),
                           color_mixing=mix(M.HSV, "hue", "saturation",
                                            "value")),
    "head that cannot move": caps(color_mixing=mix(M.RGB, *RGB),
                                  dimmer_channel=10),
    "head without colour": caps(movement=yoke(), dimmer_channel=10),
    "scanner": caps(Chassis.SCANNER, movement=yoke(), dimmer_channel=10,
                    color_wheel=WHEEL, gobo_wheel=GOBOS),
    "effect": caps(Chassis.EFFECT, color_mixing=mix(M.RGB, *RGB),
                   dimmer_channel=10),
    "bar": caps(Chassis.BAR, body_dims_m=(1.0, 0.1, 0.1),
                emitter=CellArray(6, 1, cells(6))),
    "matrix with a master": caps(
        Chassis.PANEL, body_dims_m=(0.5, 0.5, 0.1), dimmer_channel=60,
        emitter=CellArray(3, 3, cells(9, dimmer=False))),
    "sunstrip": caps(Chassis.BAR, body_dims_m=(1.0, 0.1, 0.1),
                     emitter=CellArray(10, 1, cells(10, color=False))),
    "bar, half of it without colour": caps(
        Chassis.BAR, body_dims_m=(1.0, 0.1, 0.1),
        color_mixing=mix(M.RGB, *RGB, at=50),
        emitter=CellArray(4, 1, cells(2) + cells(2, color=False))),
    "wash bar": caps(Chassis.BAR, color_mixing=mix(M.RGB, *RGB)),
    "cells on a yoke": caps(movement=yoke(20), dimmer_channel=30,
                            color_mixing=mix(M.RGB, *RGB, at=31),
                            emitter=CellArray(2, 2, cells(4))),
    "many heads": caps(
        Chassis.BAR, body_dims_m=(1.2, 0.2, 0.2), dimmer_channel=30,
        emitter=MultiHead([HeadDescriptor(
            (x, 0.0, 0.1), yoke(8 * i),
            mix(M.RGBW, *RGB, "white", at=8 * i + 4) if i else None,
            dimmer_channel=9 if i == 2 else None)
            for i, x in enumerate((-0.5, 0.0, 0.5))])),
    "haze": caps(Chassis.PARTICLE, emitter=ParticlePlume(3)),
    "laser": caps(Chassis.LASER, emitter=LaserVector()),
}


def real(make, model, mode):
    from utils.fixture_capabilities import detect_capabilities
    from utils.fixture_library import get_definition
    return detect_capabilities(get_definition(make, model).root, mode)


#: pixels in columns or in several rows: the first one is at the top
REAL = {
    "upright bar": (("Varghele", "LED BAR", "40 Channels Mode"), (1, 10)),
    "panel of 5x5": (("Stairville", "LED Matrix Blinder 5x5", "26-Channel"),
                     (5, 5)),
    "sunstrip of ten": (("Showtec", "Sunstrip Active", "10 Channels Mode"),
                        (10, 1)),
}


def rig(capabilities, count=9):
    poses = [(0, 90, 0), (0, -90, 0), (35, 60, 20)]
    return [{"name": f"lamp {i}", "manufacturer": "none", "model": "none",
             "mode": "Standard", "capabilities": capabilities,
             "universe": 1 + i % 2, "address": 1 + 62 * i,
             "lumens": 5000.0 + 1000 * i,
             "position": {"x": i % 3 * 1.5 - 1.5, "y": i // 3 * 1.5 - 1.5,
                          "z": 0.8 + i % 4},
             "orientation": dict(zip(("yaw", "pitch", "roll"),
                                     poses[i % 3]))}
            for i in range(count)]


@pytest.fixture(scope="module")
def ctx():
    for backend in ({}, {"backend": "egl"}):        # egl: without a screen
        try:
            context = moderngl.create_standalone_context(require=330,
                                                         **backend)
            break
        except Exception as error:
            reason = error
    else:
        pytest.skip(f"no OpenGL here: {reason}")
    yield context
    context.release()


@pytest.fixture
def draw(ctx):
    target = ctx.framebuffer([ctx.texture(SIZE, 4)],
                             ctx.depth_renderbuffer(SIZE))
    ctx.error       # Mesa leaves one behind (CLAUDE.md, GL tests)
    camera = OrbitCamera()
    camera.set_aspect(SIZE[0] / SIZE[1])
    camera.set_stage_size(5, 5)
    camera.distance *= 0.7
    view = camera.get_view_projection_matrix()

    def picture(lamps):
        target.use()
        ctx.enable(moderngl.DEPTH_TEST)
        target.clear(0.05, 0.05, 0.08, 1.0)
        lamps.render(view)
        assert ctx.error == "GL_NO_ERROR"
        return np.frombuffer(target.read(components=3), "u1").astype(int)
    yield picture
    target.release()


@pytest.fixture
def both(ctx):
    pair = fixtures.FixtureManager(ctx), BatchedFixtureManager(ctx)
    yield pair
    for lamps in pair:
        lamps.release()


def dmx_states(new_rig):
    rng = np.random.default_rng(3)
    if new_rig:
        yield {}
        yield {1: b"\xff" * 512}        # the other universe never came
    for _ in range(6):
        yield {u: rng.integers(0, 256, 512, np.uint8).tobytes()
               for u in (1, 2)}
    yield {1: b"\xc0" * 90, 2: bytes(512)}      # a short one, a dark one


def same_picture(draw, both, payload):
    # After a change today's lamps are dark until the next DMX; drawn
    # together they keep their values. So compare from the next DMX on.
    new_rig = not both[1].fixtures
    for lamps in both:
        lamps.update_fixtures(payload)
    assert not both[1]._own, "drawn by the renderer it should replace"
    seen = 0
    for values in dmx_states(new_rig):
        for lamps in both:
            for universe, data in values.items():
                lamps.update_dmx(universe, data)
        old, new = (draw(lamps) for lamps in both)
        gap = np.abs(old - new).reshape(-1, 3).max(axis=1)
        # Rounding moves an edge by a pixel here and there.
        assert (gap > 2).sum() <= 12, f"{(gap > 2).sum()} pixels differ"
        seen = max(seen, np.ptp(old))
    assert seen > 100, "nothing to see"


@pytest.mark.parametrize("name", KINDS)
def test_same_picture(name, draw, both):
    same_picture(draw, both, rig(KINDS[name]))


@pytest.mark.parametrize("name", REAL)
def test_same_picture_of_real_pixel_lamps(name, draw, both):
    kind, (width, height) = REAL[name]
    capabilities = real(*kind)
    assert (capabilities.emitter.width,
            capabilities.emitter.height) == (width, height)
    payload = rig(capabilities)
    same_picture(draw, both, payload)
    # One pixel after the other: each at its own place.
    seen = set()
    for cell in capabilities.emitter.cells:
        dmx = bytearray(512)
        for lamp in payload:
            for at in (cell.red_channel, cell.dimmer_channel,
                       capabilities.dimmer_channel):
                if at is not None and lamp["address"] + at <= 512:
                    dmx[lamp["address"] - 1 + at] = 255
        pictures = []
        for lamps in both:
            lamps.update_dmx(1, bytes(dmx))
            pictures.append(draw(lamps))
        assert (np.abs(pictures[0] - pictures[1]) > 2).sum() <= 36
        seen.add(pictures[1].tobytes())
    assert len(seen) == width * height


def test_same_picture_with_all_kinds_at_once(draw, both):
    payload = [lamp for number, kind in enumerate(KINDS.values())
               for lamp in (dict(entry, name=f"{number} {entry['name']}")
                            for entry in rig(kind, 2))]
    same_picture(draw, both, payload)


def moving_spot(folder):
    """The test spot with a mesh on the yoke and on the head, which hangs
    off centre, and a picture on the base."""
    text = SPOT_DESCRIPTION
    for old, new in (
            ("</Models>", """<Model Name="Arm" Length="0.5" Width="0.1"
              Height="0.3" PrimitiveType="Cube"/><Model Name="Lamp"
              Length="0.2" Width="0.3" Height="0.4" PrimitiveType="Cube"/>
              </Models>"""),
            ('<Axis Name="Yoke">', '<Axis Name="Yoke" Model="Arm" Position='
             '"{1,0,0,0}{0,1,0,0}{0,0,1,-0.3}{0,0,0,1}">'),
            ('<Axis Name="Head">', '<Axis Name="Head" Model="Lamp" Position='
             '"{1,0,0,0}{0,1,0,0}{0,0,1,-0.2}{0,0,0,1}">')):
        assert old in text
        text = text.replace(old, new)
    base = trimesh.creation.box(extents=(0.3, 0.25, 0.4))
    noise = np.random.default_rng(1).integers(0, 256, (8, 8, 3), np.uint8)
    base.visual = trimesh.visual.TextureVisuals(
        uv=base.vertices[:, :2] * 3, material=trimesh.visual.material.
        PBRMaterial(baseColorTexture=Image.fromarray(noise)))
    path = str(folder / "moving.gdtf")
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("description.xml", text)
        archive.writestr("models/gltf/base.glb",
                         trimesh.Scene(base).export(file_type="glb"))
    return path


def test_same_picture_with_gdtf_bodies(draw, both, tmp_path, monkeypatch):
    from utils.gdtf_loader import parse_gdtf_file
    found = parse_gdtf_file(moving_spot(tmp_path))
    monkeypatch.setattr(FixtureRenderer, "_resolve_gdtf_source", staticmethod(
        lambda _data, _caps: (found.path, found.gdtf, "Standard")))
    same_picture(draw, both, rig(KINDS["spot"]))
    batch = both[1]._batches[0]
    assert len(batch.gdtf) == 2 and len(batch.bodies) == 3, "yoke and head"
    assert batch.bodies[0].mesh.texture is not None
    same_picture(draw, both, rig(KINDS["head that cannot move"]))


def test_changes_of_the_rig(draw, both):
    """Move, repatch, remove and add: as if built from scratch."""
    payload = rig(KINDS["spot"], 4) + [
        dict(lamp, name="bar " + lamp["name"]) for lamp in
        rig(KINDS["bar"], 3)]
    same_picture(draw, both, payload)
    kept = both[1]._batches[1]
    payload[0] = dict(payload[0], position={"x": 1.0, "y": 2.0, "z": 3.0})
    payload[1] = dict(payload[1], address=200, universe=2)
    same_picture(draw, both, payload)
    assert both[1]._batches[1] is kept, "the bars did not change"
    same_picture(draw, both, payload[2:])
    same_picture(draw, both, payload)
    for lamps in both:
        lamps.update_fixtures([])
    assert (draw(both[0]) == draw(both[1])).all()


def test_nothing_is_calculated_without_a_change(draw, both, monkeypatch):
    lamps = both[1]
    lamps.update_fixtures(rig(KINDS["spot"]))
    lamps.update_dmx(1, b"\x80" * 512)
    first = draw(lamps)
    monkeypatch.setattr("visualizer.renderer.batched_fixtures._Batch.update",
                        lambda *_: pytest.fail("calculated again"))
    lamps.update_dmx(1, b"\x80" * 512)
    assert (draw(lamps) == first).all()


# -- which way ------------------------------------------------------------------

def test_off_by_default_and_who_decides(monkeypatch):
    from utils.app_settings import app_settings
    monkeypatch.delenv("LAMP_DRAWING", raising=False)

    def way():
        return type(lamp_drawing.create_fixture_manager(None))
    app_settings().remove(lamp_drawing.SETTING)
    try:
        assert way() is fixtures.FixtureManager
        app_settings().setValue(lamp_drawing.SETTING, True)
        assert way() is BatchedFixtureManager
        monkeypatch.setenv("LAMP_DRAWING", "single")
        assert way() is fixtures.FixtureManager
        app_settings().remove(lamp_drawing.SETTING)
        monkeypatch.setenv("LAMP_DRAWING", "Batched")
        assert way() is BatchedFixtureManager
        monkeypatch.setattr(fixtures, "USE_COMPOSABLE_RENDERER", False)
        assert way() is fixtures.FixtureManager
    finally:
        app_settings().remove(lamp_drawing.SETTING)


def test_an_unknown_value_is_reported(monkeypatch, caplog):
    monkeypatch.setenv("LAMP_DRAWING", "instanced")
    assert type(lamp_drawing.create_fixture_manager(None)) \
        is fixtures.FixtureManager
    assert "LAMP_DRAWING=instanced is not known" in caplog.text
    assert "batched, single" in caplog.text


# -- today's drawing when it does not work ----------------------------------------

def falls_back(draw, both, payload, caplog, reason, own):
    """Same picture as ever from the first one on, and one line why."""
    caplog.set_level(logging.WARNING)
    caplog.clear()
    data = np.random.default_rng(5).integers(
        0, 256, 512, np.uint8).tobytes()
    pictures = []
    for lamps in both:
        lamps.update_fixtures(payload)
        lamps.update_dmx(1, data)
        lamps.update_dmx(2, data)
        pictures.append(draw(lamps))
    assert np.ptp(pictures[0]) > 50
    for again in range(2):
        gap = np.abs(pictures[0] - pictures[1]).reshape(-1, 3).max(axis=1)
        assert (gap > 2).sum() <= 12
        pictures[1] = draw(both[1])
    assert len(both[1]._own) == own
    assert len(both[1].fixtures) == len(payload)
    assert caplog.text.count("cannot be drawn together") == 1
    assert reason in caplog.text
    # Moving a lamp does not try again, and does not fill the log.
    moved = [dict(payload[0], position={"x": 0.0, "y": 0.0, "z": 2.0}),
             *payload[1:]]
    both[1].update_fixtures(moved)
    draw(both[1])
    assert caplog.text.count("cannot be drawn together") == 1


def broken(*_args, **_kwargs):
    raise RuntimeError("made to fail")


def two_kinds():
    return rig(KINDS["spot"], 4) + [
        dict(lamp, name="bar " + lamp["name"], model="bar")
        for lamp in rig(KINDS["bar"], 3)]


def test_unknown_body_keeps_todays_drawing(draw, both, caplog, monkeypatch):
    """A chassis class that came later than batched_fixtures.py."""
    from visualizer.renderer import chassis, composable_fixtures

    class NewBody(chassis.PixelBarChassisGeometry):
        pass

    def make(ctx, kind, dims, emitter=None, gdtf_source=None):
        if kind is Chassis.BAR:
            return NewBody(ctx, dims, emitter)
        return chassis.make_chassis_geometry(ctx, kind, dims, emitter=emitter)
    monkeypatch.setattr(composable_fixtures, "make_chassis_geometry", make)
    falls_back(draw, both, two_kinds(), caplog, "NewBody", 3)


@pytest.mark.parametrize("where", ["_plan_light", "update"])
def test_an_error_in_one_type(where, draw, both, caplog, monkeypatch):
    real_one = getattr(batched_fixtures._Batch, where)
    monkeypatch.setattr(
        batched_fixtures._Batch, where, lambda self, *args:
        broken() if self.c_cells is not None else real_one(self, *args))
    falls_back(draw, both, two_kinds(), caplog, "made to fail", 3)


def test_an_error_while_drawing(draw, both, caplog):
    payload = two_kinds()
    both[1].update_fixtures(payload)

    class Vao:
        render = staticmethod(broken)
        release = staticmethod(lambda: None)
    batch = both[1]._batches[1]
    for draw_call in batch.beams:
        draw_call.vao.release()
        draw_call.vao = Vao
    falls_back(draw, both, payload, caplog, "made to fail", 3)


def test_a_card_without_the_shaders(draw, both, caplog, monkeypatch):
    monkeypatch.setitem(batched_fixtures._PROGRAMS, "body",
                        ("#version 330\nnonsense", "#version 330\n"))
    falls_back(draw, both, rig(KINDS["spot"]), caplog, "GLSL Compiler", 9)


def test_an_error_of_the_card_that_does_not_raise(draw, both, ctx, caplog,
                                                  monkeypatch):
    real_draw = BatchedFixtureManager._draw

    def draw_wrongly(self, part):
        real_draw(self, part)
        if part == "beams" and self._batches[0].beams[0].lit:
            ctx.enable_direct(0xFFFF)       # GL_INVALID_ENUM
    monkeypatch.setattr(BatchedFixtureManager, "_draw", draw_wrongly)
    both[1].update_fixtures(rig(KINDS["spot"]))
    draw(both[1])
    assert both[1]._batches, "dark: the beams were not drawn yet"
    both[1].update_dmx(1, b"\xff" * 512)
    seen = np.ptp(draw_ignoring_errors(ctx, draw, both[1]))
    assert seen > 100
    assert not both[1]._batches and len(both[1]._own) == 9
    assert "GL_INVALID_ENUM" in caplog.text


def draw_ignoring_errors(ctx, draw, lamps):
    class Quiet:
        @staticmethod
        def render(view):
            lamps.render(view)
            while ctx.error != "GL_NO_ERROR":
                pass
    return draw(Quiet)


def test_lamps_without_a_definition(draw, both, caplog):
    payload = two_kinds()
    for lamp in payload[4:]:
        lamp.update(capabilities=None, mode="", model="Such",
                    fixture_type="PAR")
    falls_back(draw, both, payload, caplog, "no fixture definition", 3)


# -- changes of the rig -------------------------------------------------------------

def test_another_project_starts_dark(draw, both):
    """The light of the last project does not shine on the new lamps."""
    lamps = both[1]
    lamps.update_fixtures(rig(KINDS["spot"]))
    lamps.update_dmx(1, b"\xff" * 512)
    bright = draw(lamps)
    moved = rig(KINDS["spot"])
    moved[0]["position"]["x"] += 0.5
    lamps.update_fixtures(moved)
    assert lamps._received.any(), "a moved lamp keeps its light"
    draw(lamps)
    # One lamp is in both projects: same name, model and address.
    lamps.update_fixtures([dict(lamp, name="other " + lamp["name"])
                           if number else lamp
                           for number, lamp in enumerate(rig(KINDS["spot"]))])
    assert not lamps._received.any()
    assert draw(lamps).sum() < 0.8 * bright.sum()


def test_no_graphics_memory_is_lost(ctx, draw, tmp_path, monkeypatch):
    """Move, repatch, remove, change the project, close, open: the card
    holds as many objects as before."""
    from utils.gdtf_loader import parse_gdtf_file
    from visualizer.renderer.gl_state import _load_gl_lib
    found = parse_gdtf_file(moving_spot(tmp_path))
    monkeypatch.setattr(FixtureRenderer, "_resolve_gdtf_source", staticmethod(
        lambda data, _caps: (found.path, found.gdtf, "Standard")
        if data["model"] == "gdtf" else None))
    gl = _load_gl_lib()

    def held():
        gc.collect()
        count = {}
        for what in ("Buffer", "VertexArray", "Texture", "Program"):
            ask = getattr(gl, f"glIs{what}")
            ask.restype, ask.argtypes = ctypes.c_ubyte, [ctypes.c_uint]
            count[what] = sum(ask(name) for name in range(1, 5000))
        return count

    def session():
        lamps = BatchedFixtureManager(ctx)
        payload = two_kinds() + [
            dict(lamp, name="g " + lamp["name"], model="gdtf")
            for lamp in rig(KINDS["spot"], 3)]
        counts = []
        for turn in range(6):
            for lamp in payload:
                lamp["position"]["x"] += 0.1
            payload[turn]["address"] += 1
            lamps.update_fixtures([dict(lamp) for lamp in payload])
            lamps.update_dmx(1, bytes([turn + 200]) * 512)
            draw(lamps)
            counts.append(held())
            lamps.update_fixtures(payload[turn:])       # fewer lamps
            lamps.update_fixtures([dict(lamp, name="other " + lamp["name"])
                                   for lamp in rig(KINDS["matrix with a "
                                                         "master"])])
            draw(lamps)
        assert counts[0] == counts[-1], "grows with each change"
        assert not lamps._own
        lamps.release()
        lamps.release()             # twice does no harm

    session()       # whatever the first picture of all creates and keeps
    before = held()
    for _ in range(3):
        session()
    assert held() == before


def test_matrices_and_gdtf_angles_match_the_originals():
    from visualizer.renderer import gdtf_draw_plan as plan
    payload = rig(KINDS["spot"])
    for data, mine in zip(payload, lamp_matrices(payload)):
        lamp = FixtureRenderer.__new__(FixtureRenderer)
        lamp.position = data["position"]
        o = data["orientation"]
        lamp.yaw, lamp.pitch, lamp.roll = o["yaw"], o["pitch"], o["roll"]
        theirs = np.array(glm.transpose(lamp.get_model_matrix()).to_list())
        assert np.allclose(mine, theirs[:3], atol=1e-5)
    pan, tilt = (a.ravel() for a in np.meshgrid(
        np.linspace(-270, 270, 25), np.linspace(-135, 135, 25)))
    for flipped in (True, False):
        mine = np.stack(solver_to_gdtf_axes(pan, tilt, flipped, 200, 100))
        theirs = np.array([plan.clamp_to_physical(
            *plan.solver_to_gdtf_axes(p, t, flipped), 200, 100)
            for p, t in zip(pan, tilt)]).T
        assert np.allclose(mine, theirs, atol=1e-9)
