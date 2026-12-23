"""Trial E: lamps drawn together look like lamps drawn one by one.

Both ways draw the same made-up lamps, one kind per test, so that every
branch of batched_fixtures.py is compared with the renderer it replaces.
Demo rigs and large rigs: scripts/compare_lamp_drawing.py.
"""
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
from visualizer.renderer import fixtures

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
def both(ctx, monkeypatch):
    monkeypatch.delenv("LAMP_DRAWING", raising=False)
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


def test_off_by_default(monkeypatch):
    monkeypatch.delenv("LAMP_DRAWING", raising=False)
    assert type(fixtures.FixtureManager(None)) is fixtures.FixtureManager
    monkeypatch.setenv("LAMP_DRAWING", "batched")
    assert type(fixtures.FixtureManager(None)) is BatchedFixtureManager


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
