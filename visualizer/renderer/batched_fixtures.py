"""Draws equal lamps together. Off by default (visualizer/lamp_drawing.py).

The picture is the one of ``composable_fixtures.py``; the way there is
another one:

- Lamps of one TYPE (same model, mode and capabilities) are one
  :class:`_Batch`. Their DMX values are read with one NumPy index, and
  colours, angles and matrices are calculated for all of them at once.
- Each part of a type (body, head, lens, beam, floor spot ...) is ONE draw
  call with an instance per lamp, or per cell of a pixel bar.
- Nothing is calculated when neither the DMX nor the rig changed: the camera
  is a uniform, so a turning camera costs only the draw calls.

Nothing is written twice that could drift apart: the meshes come from the
existing chassis and beam classes, built once per type on a
:class:`_Recorder` that notes the vertices instead of sending them to the
card, and the fragment shaders are the existing ones with their per-lamp
uniforms turned into inputs. Colour wheels and gobos are tabulated by asking
the existing components for all 256 values.

The order matters as in ``FixtureManager.render``: all light first (additive,
no depth), then all bodies.

Lamps this file cannot draw (no capabilities, an unknown chassis or emitter)
keep their own renderer, the one of ``FixtureManager``. A type that raises
while it is built, calculated or drawn gets it too, with a line in the log.
The first time something is drawn the card is asked for errors, because a
refused draw call does not raise.

Only what every OpenGL 3.3 driver has: values per instance are vertex
attributes (9 of at least 16), no uniform blocks with their size limits.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

import moderngl
import numpy as np

from utils.fixture_capabilities import ColorMixingMode
from utils.geometry import GeometryBuilder
from visualizer.renderer import chassis as ch
from visualizer.renderer import emitters as em
from visualizer.renderer.beams import ConeBeam
from visualizer.renderer.composable_fixtures import FixtureRenderer
from visualizer.renderer.floor_projection import DEFAULT_BEAM_LENGTH_M
from visualizer.renderer.gl_state import set_depth_mask
from visualizer.renderer import shaders

logger = logging.getLogger(__name__)

DARK = 0.01                     # below this the renderers draw no light
BLANK = 512                     # column of the DMX table that is always 0


# -- shaders ---------------------------------------------------------------------

def _per_lamp(source: str, *names: str) -> str:
    """The fragment shader with these uniforms as inputs of each lamp."""
    for name in names:
        for kind in ("vec3", "float", "int"):
            source = source.replace(f"uniform {kind} {name};",
                                    f"flat in {kind} {name};")
        if f"uniform {name}" in source or f" {name};" not in source:
            raise ValueError(f"no uniform {name} in the shader")
    return source


_PLACE = """
#version 330
uniform mat4 view_projection;
in vec4 row0; in vec4 row1; in vec4 row2;       // stage from lamp, 3 x 4
layout(location = 0) in vec3 in_position;       // some drivers want 0 per vertex
vec4 place() {
    mat4 model = transpose(mat4(row0, row1, row2, vec4(0.0, 0.0, 0.0, 1.0)));
    return (view_projection * model) * vec4(in_position, 1.0);
}
const vec4 NOWHERE = vec4(0.0, 0.0, 2.0, 1.0);  // behind the far plane
"""

_BODY_VERTEX = _PLACE + """
in vec3 in_normal; in vec3 in_color; in vec4 light;
out vec3 v_normal; flat out vec3 base_color;
flat out vec3 emissive_color; flat out float emissive_strength;
void main() {
    gl_Position = place();
    v_normal = vec3(dot(row0.xyz, in_normal), dot(row1.xyz, in_normal),
                    dot(row2.xyz, in_normal));
    base_color = in_color;
    emissive_color = light.rgb; emissive_strength = light.a;
}
"""

_MESH_VERTEX = _PLACE + """
in vec3 in_normal; in vec2 in_uv;
out vec3 v_normal; out vec2 v_uv;
void main() {
    gl_Position = place();
    v_normal = vec3(dot(row0.xyz, in_normal), dot(row1.xyz, in_normal),
                    dot(row2.xyz, in_normal));
    v_uv = in_uv;
}
"""

_BEAM_VERTEX = _PLACE + """
in float in_alpha; in vec4 light;
out float v_alpha; flat out vec3 beam_color; flat out float beam_intensity;
void main() {
    gl_Position = light.a > 0.0 ? place() : NOWHERE;
    v_alpha = in_alpha;
    beam_color = light.rgb; beam_intensity = light.a;
}
"""

_GOBO_VERTEX = _PLACE + """
in float in_alpha; in vec4 light; in vec3 gobo;
out float v_alpha; out vec3 v_position;
flat out vec3 beam_color; flat out float beam_intensity;
flat out int gobo_pattern; flat out float gobo_rotation;
flat out float focus_sharpness;
void main() {
    gl_Position = light.a > 0.0 ? place() : NOWHERE;
    v_alpha = in_alpha; v_position = in_position;
    beam_color = light.rgb; beam_intensity = light.a;
    gobo_pattern = int(gobo.x + 0.5); gobo_rotation = gobo.y;
    focus_sharpness = gobo.z;
}
"""

_FLOOR_VERTEX = _PLACE + """
in vec2 in_uv; in vec4 light; in vec3 gobo; in float falloff;
out vec2 v_uv;
flat out vec3 projection_color; flat out float projection_intensity;
flat out float distance_falloff;
flat out int gobo_pattern; flat out float gobo_rotation;
flat out float focus_sharpness;
void main() {
    gl_Position = light.a > 0.0 ? place() : NOWHERE;
    v_uv = in_uv;
    projection_color = light.rgb; projection_intensity = light.a;
    distance_falloff = falloff;
    gobo_pattern = int(gobo.x + 0.5); gobo_rotation = gobo.y;
    focus_sharpness = gobo.z;
}
"""

_GOBO = ("gobo_pattern", "gobo_rotation", "focus_sharpness")
_PROGRAMS = {
    "body": (_BODY_VERTEX, _per_lamp(
        shaders.FIXTURE_FRAGMENT_SHADER,
        "base_color", "emissive_color", "emissive_strength")),
    # GDTF bodies: one colour and texture per mesh, never lit themselves.
    "mesh": (_MESH_VERTEX, shaders.GDTF_MESH_FRAGMENT_SHADER),
    "beam": (_BEAM_VERTEX, _per_lamp(
        shaders.BEAM_FRAGMENT_SHADER, "beam_color", "beam_intensity")),
    "gobo": (_GOBO_VERTEX, _per_lamp(
        shaders.GOBO_BEAM_FRAGMENT_SHADER,
        "beam_color", "beam_intensity", *_GOBO)),
    "floor": (_FLOOR_VERTEX, _per_lamp(
        shaders.GOBO_FLOOR_PROJECTION_FRAGMENT_SHADER,
        "projection_color", "projection_intensity", "distance_falloff",
        *_GOBO)),
}
# "in vec3 v_position" has no counterpart in the vertex shaders above and is
# not read in the body shaders; a strict linker would complain.
for _name in ("body", "mesh"):
    _vertex, _fragment = _PROGRAMS[_name]
    _PROGRAMS[_name] = (_vertex, _fragment.replace("in vec3 v_position;", ""))

_MESH_LAYOUT = {"body": ("3f 3f 3f", "in_position", "in_normal", "in_color"),
                "mesh": ("3f 3f 2f", "in_position", "in_normal", "in_uv"),
                "beam": ("3f 1f", "in_position", "in_alpha"),
                "gobo": ("3f 1f", "in_position", "in_alpha"),
                "floor": ("3f 2f", "in_position", "in_uv")}


# -- matrices: arrays of shape (..., 3, 4), the last row is always 0 0 0 1 --------

def _turn(m: np.ndarray, a: int, b: int, cos, sin) -> np.ndarray:
    """``m`` times a rotation that takes column a towards column b."""
    out = m.copy()
    cos, sin = np.asarray(cos)[..., None], np.asarray(sin)[..., None]
    out[..., a] = cos * m[..., a] + sin * m[..., b]
    out[..., b] = cos * m[..., b] - sin * m[..., a]
    return out


def _rot_x(m, deg):
    r = np.radians(deg)
    return _turn(m, 1, 2, np.cos(r), np.sin(r))


def _rot_y(m, deg):
    r = np.radians(deg)
    return _turn(m, 2, 0, np.cos(r), np.sin(r))


def _rot_z(m, deg):
    r = np.radians(deg)
    return _turn(m, 0, 1, np.cos(r), np.sin(r))


def _shift(m, x=0.0, y=0.0, z=0.0):
    out = m.copy()
    out[..., 3] += m[..., 0] * x + m[..., 1] * y + m[..., 2] * z
    return out


def _times(m, fixed: np.ndarray):
    """``m`` times one 4 x 4 matrix."""
    out = m[..., :3] @ fixed[:3]
    out[..., 3] += m[..., 3]
    return out


def lamp_matrices(poses: List[Dict[str, Any]]) -> np.ndarray:
    """FixtureRenderer.get_model_matrix for many lamps."""
    n = len(poses)
    m = np.zeros((n, 3, 4))
    m[:, [0, 1, 2], [0, 1, 2]] = 1.0
    turn = np.empty((n, 3))
    for i, pose in enumerate(poses):
        p = pose.get("position", {"x": 0.0, "y": 0.0, "z": 0.0})
        m[i, :, 3] = p["x"], p["z"], p["y"]
        o = pose.get("orientation", {})
        turn[i] = o.get("yaw", 0.0), o.get("pitch", 0.0), o.get("roll", 0.0)
    return _rot_z(_rot_x(_rot_y(m, turn[:, 0]), turn[:, 1]), turn[:, 2])


def solver_to_gdtf_axes(pan, tilt, flipped, pan_half, tilt_half):
    """gdtf_draw_plan.solver_to_gdtf_axes and clamp_to_physical, for arrays."""
    p, t = np.radians(pan), np.radians(tilt)
    dx, dy, dz = np.cos(t) * np.cos(p), np.cos(t) * np.sin(p), np.sin(t)
    sign = 1.0 if flipped else -1.0
    tilt_g = np.degrees(np.arccos(np.clip(sign * dz, -1.0, 1.0)))
    pan_g = np.where(np.abs(np.abs(dz) - 1.0) > 1e-9,
                     np.degrees(np.arctan2(-dx, -sign * dy)), 0.0)
    return (np.clip(-pan_g, -pan_half, pan_half),
            np.clip(-tilt_g, -tilt_half, tilt_half))


# -- the meshes of a lamp type -----------------------------------------------------

class _Anything:
    """Stands in for a program or one of its uniforms."""
    value = None

    def __getitem__(self, _name):
        return self

    def write(self, _data):
        pass

    def release(self):
        pass


class _Noted:
    """A buffer or a vertex array that was only noted."""

    def __init__(self, data=None, content=None, index=None):
        self.data, self.content, self.index = data, content, index

    def array(self, number: int, width: int) -> np.ndarray:
        """Attribute ``number`` of a vertex array, (vertices, width)."""
        return np.frombuffer(self.content[number][0].data,
                             "f4").reshape(-1, width)

    def release(self):
        pass


class _Recorder:
    """Takes the place of the GL context while a type's parts are built."""

    def __init__(self, ctx):
        self._ctx = ctx

    def program(self, **_shaders):
        return _Anything()

    def buffer(self, data):
        return _Noted(data=bytes(data))

    def vertex_array(self, _program, content, index_buffer=None, **_):
        return _Noted(content=content, index=index_buffer)

    def texture(self, *args, **kwargs):
        return self._ctx.texture(*args, **kwargs)


@dataclass
class _Mesh:
    program: str
    vbo: Any
    ibo: Any = None
    color: Tuple[float, float, float] = (1.0, 1.0, 1.0)      # "mesh" only
    texture: Any = None


class _Type:
    """What lamps of the same model and mode share."""

    def __init__(self, ctx, data, capabilities, gdtf_source):
        self.ctx = ctx
        self.gdtf_source = gdtf_source      # kept: its id is in the key
        self.recorder = _Recorder(ctx)
        self.meshes: List[_Mesh] = []
        self.shared: List[Any] = []         # GDTF meshes with their pictures
        try:
            self.proto = FixtureRenderer(self.recorder, data, capabilities)
        finally:
            self._take_shared_meshes()
        geom = self.proto.chassis_geom
        if not (type(geom) in (
                ch.StaticChassisGeometry, ch.MovingYokeChassisGeometry,
                ch.PixelBarChassisGeometry, ch.SunstripChassisGeometry,
                ch.PARChassisGeometry) or self._is_gdtf(geom)) \
                or type(self.proto.emitter_runner) not in (
                    em.PointEmitterRunner, em.CellArrayRunner,
                    em.MultiHeadRunner, em.ParticlePlumeRunner,
                    em.LaserVectorRunner):
            self.release()
            raise NotImplementedError(
                f"{type(geom).__name__} with "
                f"{type(self.proto.emitter_runner).__name__}")

    def _take_shared_meshes(self) -> None:
        """gdtf_mesh_chassis keeps meshes by the id of the context, here of
        the recorder: take them out, so that nobody finds them later."""
        from visualizer.renderer import gdtf_mesh_chassis as gdtf
        mine = id(self.recorder)
        for key in [k for k in gdtf._shared_meshes if k[0] == mine]:
            self.shared.append(gdtf._shared_meshes.pop(key))
        gdtf._shared_programs.pop(mine, None)

    @staticmethod
    def _is_gdtf(geom) -> bool:
        return type(geom).__name__ == "GdtfMeshChassisGeometry"

    def mesh(self, program: str, *columns, **more) -> _Mesh:
        data = np.hstack([np.asarray(c, "f4") for c in columns])
        mesh = _Mesh(program, self.ctx.buffer(data.tobytes()), **more)
        self.meshes.append(mesh)
        return mesh

    def body(self, *parts) -> _Mesh:
        """One mesh of (noted vertex array, colour) pairs, in this order."""
        rows = []
        for vao, color in parts:
            position = vao.array(0, 3)
            rows.append(np.hstack([
                position, vao.array(1, 3),
                np.tile(np.asarray(color, "f4"), (len(position), 1))]))
        return self.mesh("body", np.concatenate(rows))

    def release(self) -> None:
        for mesh in self.meshes:
            mesh.vbo.release()
            if mesh.ibo is not None:
                mesh.ibo.release()
        self.meshes.clear()
        for shared in self.shared:
            shared.release()
        self.shared.clear()


# -- the lamps of one type -----------------------------------------------------------

class _Values:
    """Numbers per instance, on the card. ``write`` sends them."""

    def __init__(self, ctx, count: int, layout: str, names: Tuple[str, ...]):
        self.layout, self.names = layout, names
        width = sum(int(part[0]) for part in layout.split())
        self.array = np.zeros((count, width), "f4")
        self.buffer = ctx.buffer(reserve=max(4, self.array.nbytes),
                                 dynamic=True)
        self.write()

    def set(self, values) -> None:
        self.array[:] = np.asarray(values).reshape(self.array.shape)
        self.write()

    def write(self) -> None:
        self.buffer.orphan()
        self.buffer.write(self.array)


@dataclass
class _Draw:
    """One draw call: a mesh, once per instance."""
    mesh: _Mesh
    vao: Any
    count: int
    light: Optional[_Values] = None     # skipped when all of it is dark
    lit: bool = True
    checked: bool = False               # drawn once without an error


class _Batch:
    """All lamps of one type: their DMX values in, draw calls out."""

    def __init__(self, manager: "BatchedFixtureManager", kind: _Type,
                 lamps: List[Dict[str, Any]], rows: np.ndarray):
        self.manager, self.kind, self.proto = manager, kind, kind.proto
        self.ctx = manager.ctx
        self.rows = rows                            # of the DMX table
        self.used_rows = np.unique(rows)
        self.first = np.array([d.get("address", 1) for d in lamps]) - 1
        self.models = lamp_matrices(lamps)
        self.height = np.array(
            [float(d.get("position", {}).get("z", 3.0)) for d in lamps])
        self.scale = np.ones(len(lamps))            # set by the manager
        self.split = np.zeros(len(lamps), bool)     # prism in the beam
        self.n = len(lamps)
        self.beams: List[_Draw] = []
        self.bodies: List[_Draw] = []
        self.values: List[_Values] = []
        self._columns: List[np.ndarray] = []        # DMX cells that are read
        self._known: Dict[Optional[int], int] = {}
        self.dirty = True
        self.content: tuple = ()                    # set by the manager
        self.members: list = []                     # set by the manager
        try:
            self._plan_state()
            self._plan_body()
            self._plan_light()
        except Exception:
            self.release()
            raise
        self._cells = np.stack(self._columns, axis=1) if self._columns \
            else np.zeros((self.n, 0), int)

    # - setting up -

    def _channel(self, channel: Optional[int]) -> int:
        """The column of ``self.dmx`` with this channel of every lamp."""
        if channel not in self._known:
            if channel is None:
                at = np.full(self.n, BLANK)
            else:
                at = self.first + channel
                at = np.where((at >= 0) & (at < BLANK), at, BLANK)
            self._known[channel] = len(self._columns)
            self._columns.append(self.rows * (BLANK + 1) + at)
        return self._known[channel]

    def _values(self, count, layout, *names) -> _Values:
        values = _Values(self.ctx, count, layout, names)
        self.values.append(values)
        return values

    def _matrices(self, matrices) -> _Values:
        """Where the instances stand, (..., 3, 4)."""
        matrices = np.asarray(matrices).reshape(-1, 12)
        values = self._values(len(matrices), "4f 4f 4f",
                              "row0", "row1", "row2")
        values.set(matrices)
        return values

    def _draw(self, mesh: _Mesh, *values: _Values) -> _Draw:
        program = self.manager.program(mesh.program)
        content = [(mesh.vbo, *_MESH_LAYOUT[mesh.program])]
        content += [(v.buffer, v.layout + "/i", *v.names) for v in values]
        vao = self.ctx.vertex_array(program, content, index_buffer=mesh.ibo)
        light = next((v for v in values if "light" in v.names), None)
        draw = _Draw(mesh, vao, len(values[0].array), light)
        (self.beams if mesh.program in ("beam", "gobo", "floor")
         else self.bodies).append(draw)
        return draw

    def _plan_state(self) -> None:
        """Which channels say what, and tables for the wheels."""
        p, c = self.proto, self._channel
        self.c_dimmer = c(p.dimmer.channel) if p.dimmer else None
        self.c_move = None
        if p.movement is not None:
            m = p.movement.movement
            self.c_move = [c(m.pan_channel), c(m.pan_fine_channel),
                           c(m.tilt_channel), c(m.tilt_fine_channel)]
            self.travel = m.pan_max_deg, m.tilt_max_deg
        self.c_mix = self.c_wheel = None
        if p.color is not None:
            if p.color.mixing is not None:
                names = {ColorMixingMode.CMY: ("cyan", "magenta", "yellow"),
                         ColorMixingMode.HSL:
                             ("hue", "saturation", "lightness"),
                         ColorMixingMode.HSV: ("hue", "saturation", "value"),
                         ColorMixingMode.HSI: ("hue", "saturation", "value"),
                         }.get(p.color.mixing.mode, (
                             "red", "green", "blue", "white", "amber", "uv"))
                self.c_mix = [c(p.color.mixing.channels.get(name))
                              for name in names]
            if p.color.wheel is not None:
                self.c_wheel = c(p.color.wheel.channel)
                table = [p.color._sample_wheel(
                    _only(p.color.wheel.channel, v), 1) for v in range(256)]
                self.wheel_known = np.array([t is not None for t in table])
                self.wheel_rgb = np.array([t or (0.0, 0.0, 0.0)
                                           for t in table], float)
        self.c_gobo = None
        if p.gobo is not None:
            self.c_gobo = c(p.gobo.wheel.channel)
            table = []
            for value in range(256):
                p.gobo._gobo_value = value
                table.append(p.gobo.pattern_id)
            self.gobo_ids = np.array(table)
        self.c_focus = c(p.focus.channel) if p.focus else None
        self.c_zoom = c(p.zoom.channel) if p.zoom else None
        self.c_prism = c(p.prism.prism.channel) if p.prism else None
        runner = p.emitter_runner
        self.c_cells = self.c_heads = self.c_density = None
        if type(runner) is em.CellArrayRunner:
            cells = runner.emitter.cells
            self.cell_offsets = np.array([list(o) for o in
                                          runner.cell_offsets])[:len(cells)]
            self.c_cells = np.array([[c(x.red_channel), c(x.green_channel),
                                      c(x.blue_channel), c(x.white_channel)]
                                     for x in cells]).reshape(-1, 4)
            self.cell_colored = np.array(
                [not (x.red_channel is x.green_channel is x.blue_channel
                      is None) for x in cells])
            self.cell_dimmed = np.array([x.dimmer_channel is not None
                                         for x in cells])
            self.c_cell_dim = np.array([c(x.dimmer_channel) for x in cells])
        elif type(runner) is em.MultiHeadRunner:
            self.c_heads = []
            for head in runner.emitter.heads:
                mix = head.color_mixing and [
                    c(head.color_mixing.channels.get(name))
                    for name in ("red", "green", "blue", "white")]
                dim = None if head.dimmer_channel is None \
                    else c(head.dimmer_channel)
                m = head.movement
                move = m and ([c(m.pan_channel), c(m.pan_fine_channel),
                               c(m.tilt_channel), c(m.tilt_fine_channel)],
                              (m.pan_max_deg, m.tilt_max_deg))
                self.c_heads.append((head.offset_m, mix, dim, move))
        elif type(runner) is em.ParticlePlumeRunner:
            self.c_density = c(runner.emitter.density_channel)

    def _plan_light(self) -> None:
        proto, kind, runner = self.proto, self.kind, self.proto.emitter_runner
        if self.c_cells is not None:
            self.emitters = len(self.cell_offsets)
        else:
            self.emitters = len(self.c_heads) if self.c_heads is not None \
                else 1
        # Cells and lamps without a yoke stay where they are.
        self.light_moves = self.c_heads is not None or (
            type(runner) is em.PointEmitterRunner and self.c_move is not None)
        self.facets = max(1, proto.prism.facets) if proto.prism else 1
        gobo = isinstance(proto.beam, ConeBeam)
        self.beam_facets = self.facets if gobo else 1
        if self.emitters:
            vao = proto.beam.vao
            if not hasattr(kind, "beam_mesh"):
                kind.beam_mesh = kind.mesh("gobo" if gobo else "beam",
                                           vao.array(0, 3), vao.array(1, 1))
            count = self.n * self.emitters * self.beam_facets
            self.beam_at = self._matrices(np.zeros((count, 3, 4)))
            self.beam_light = self._values(count, "4f", "light")
            self.beam_gobo = self._values(count, "3f", "gobo") if gobo \
                else None
            self._draw(kind.beam_mesh, self.beam_at, self.beam_light,
                       *([self.beam_gobo] if gobo else []))
            if not self.light_moves:
                self.beam_at.set(self._spread(self._emitters_at(None, None)))
        self.floor = (proto.floor_projection is not None
                      and proto.color is not None
                      and proto.dimmer is not None)
        if self.floor:
            if not hasattr(kind, "floor_mesh"):
                verts, uvs = GeometryBuilder.create_floor_projection_disk(
                    segments=32)
                kind.floor_mesh = kind.mesh(
                    "floor", np.reshape(verts, (-1, 3)),
                    np.reshape(uvs, (-1, 2)))
            count = self.n * self.facets
            self.floor_at = self._matrices(np.zeros((count, 3, 4)))
            self.floor_light = self._values(count, "4f", "light")
            self.floor_gobo = self._values(count, "3f 1f", "gobo", "falloff")
            self._draw(kind.floor_mesh, self.floor_at, self.floor_light,
                       self.floor_gobo)

    def _plan_body(self) -> None:
        kind, geom = self.kind, self.proto.chassis_geom
        shape = type(geom)
        self.lens = self.cell_lamps = self.gdtf = self.yoke_at = None
        at = self._matrices(self.models)
        dark = self._values(self.n, "4f", "light")
        new = not hasattr(kind, "body_meshes")
        if new:
            kind.body_meshes = meshes = []
        else:
            meshes = kind.body_meshes
        if kind._is_gdtf(geom):
            self._plan_gdtf(geom, at, new)
        elif shape is ch.MovingYokeChassisGeometry:
            if new:
                body = ch.get_body_color(ch.Chassis.MOVING_YOKE)
                base = [(geom._base_vao, body)]
                if geom.show_axes:
                    base += [(geom._axis_x_vao, ch.AXIS_X_COLOR),
                             (geom._axis_y_vao, ch.AXIS_Y_COLOR),
                             (geom._axis_z_vao, ch.AXIS_Z_COLOR)]
                meshes += [kind.body(*base),
                           kind.body((geom._yoke_vao, ch.YOKE_COLOR)),
                           kind.body((geom._head_vao, body)),
                           kind.body((geom._lens_vao, ch.LENS_OFF_COLOR))]
            self.yoke_at = self._matrices(self.models)
            self.head_at = self._matrices(self.models)
            self.lens = self._values(self.n, "4f", "light")
            self._draw(meshes[0], at, dark)
            self._draw(meshes[1], self.yoke_at, dark)
            self._draw(meshes[2], self.head_at, dark)
            self._draw(meshes[3], self.head_at, self.lens)
        elif shape is ch.PARChassisGeometry:
            if new:
                meshes += [kind.body((geom._body_vao, geom.BODY_COLOR)),
                           kind.body((geom._lens_vao, geom.LENS_BASE_COLOR))]
            self.lens = self._values(self.n, "4f", "light")
            self._draw(meshes[0], at, dark)
            self._draw(meshes[1], at, self.lens)
        elif shape is ch.StaticChassisGeometry:
            if new:
                meshes.append(kind.body(
                    (geom.vao, ch.get_body_color(geom.chassis))))
            self.lens = self._values(self.n, "4f", "light")
            self._draw(meshes[0], at, self.lens)
        else:       # bars: a body and one slab or bulb per cell
            pixels = shape is ch.PixelBarChassisGeometry
            parts = geom._slab_vaos if pixels else geom._lamp_vaos
            corner = parts[0].array(0, 3)
            if new:
                meshes += [kind.body((geom._body_vao, geom.BODY_COLOR)),
                           kind.body((parts[0], geom.SLAB_BASE_COLOR if pixels
                                      else geom.LAMP_BASE_COLOR))]
            offsets = [part.array(0, 3)[0] - corner[0] for part in parts]
            self._draw(meshes[0], at, dark)
            places = np.stack([_shift(self.models, *map(float, offset))
                               for offset in offsets], axis=1)
            self.cell_lamps = self._values(self.n * len(parts), "4f", "light")
            self.bulbs = None if pixels else np.array(geom.LAMP_EMISSIVE)
            self._draw(meshes[1], self._matrices(places), self.cell_lamps)

    def _plan_gdtf(self, geom, at, new) -> None:
        kind = self.kind
        self.gdtf = []          # (chain up to the last axis, rest, values)
        for number, entry in enumerate(geom.entries):
            if new:
                shared = entry.shared
                kind.body_meshes.append(kind.mesh(
                    "mesh",
                    np.frombuffer(shared.vbo.data, "f4").reshape(-1, 8),
                    ibo=self.ctx.buffer(shared.ibo.data),
                    color=tuple(shared.base_color), texture=shared.texture))
            moving, rest = _split_chain(entry.item.chain)
            values = self._matrices(_times(self.models, rest))
            if moving:
                self.gdtf.append((moving, rest, values))
            self._draw(kind.body_meshes[number], values)
        item = geom._beam_item
        self.gdtf_beam = _split_chain(item.chain) if item else ([], np.eye(4))

    # - each new DMX value -

    def update(self, table: np.ndarray, received: np.ndarray) -> None:
        """Calculate all lamps again and send what the card needs."""
        self.dirty = False
        self.dmx = dmx = table.reshape(-1)[self._cells]
        self.waiting = None if received[self.used_rows].all() \
            else ~received[self.rows]           # lamps without any DMX yet
        rgb = self._color()
        dimmer = None if self.c_dimmer is None \
            else dmx[:, self.c_dimmer] / 255.0
        pan = tilt = np.zeros(self.n)
        if self.c_move is not None:
            pan, tilt = self._angles(self.c_move, self.travel)
        if self.gdtf is not None:
            geom = self.proto.chassis_geom
            self.gdtf_angles = solver_to_gdtf_axes(
                pan, tilt, geom._flipped, geom._pan_half, geom._tilt_half)
            self._chains: Dict[tuple, np.ndarray] = {}
        self._update_body(rgb, dimmer, pan, tilt)
        self._update_light(rgb, dimmer, pan, tilt)

    def _start(self, values: np.ndarray, before) -> np.ndarray:
        """What the components hold before their first DMX."""
        if self.waiting is not None:
            values[self.waiting] = before
        return values

    def _angles(self, channels, travel):
        high, low, high_t, low_t = (self.dmx[:, c].astype(float)
                                    for c in channels)
        pan = ((high * 256 + low) / 65535.0 - 0.5) * travel[0]
        tilt = ((high_t * 256 + low_t) / 65535.0 - 0.5) * travel[1]
        return self._start(pan, 0.0), self._start(tilt, 0.0)

    def _color(self) -> Optional[np.ndarray]:
        """ColorComponent.update_dmx."""
        if self.c_mix is None and self.c_wheel is None:
            return None
        if self.c_mix is not None:
            rgb = self._mixed(self.dmx[:, self.c_mix] / 255.0)
        if self.c_wheel is not None:
            value = self.dmx[:, self.c_wheel]
            wheel = self.wheel_rgb[value]
            known = self.wheel_known[value]
            if self.c_mix is None:
                rgb = np.where(known[:, None], wheel, 1.0)
            else:
                use = known & ~rgb.any(axis=1)
                rgb = np.where(use[:, None], wheel, rgb)
        return self._start(rgb, 0.0)

    def _mixed(self, part: np.ndarray) -> np.ndarray:
        mode = self.proto.color.mixing.mode
        if mode is ColorMixingMode.CMY:
            return np.maximum(0.0, 1.0 - part)
        if mode in (ColorMixingMode.HSL, ColorMixingMode.HSV,
                    ColorMixingMode.HSI):
            from visualizer.renderer.components import _hsl_to_rgb
            half = 1.0 if mode is ColorMixingMode.HSL else 0.5
            return np.array([_hsl_to_rgb(h, s, v * half)
                             for h, s, v in part.tolist()])
        r, g, b, w, a, uv = part.T
        return np.minimum(1.0, np.stack(
            [r + w + a + uv * 0.5, g + w + a * 0.75, b + w + uv], axis=1))

    def _light(self, rgb, strength) -> np.ndarray:
        out = np.empty(rgb.shape[:-1] + (4,))
        out[..., :3], out[..., 3] = rgb, strength
        return out

    def _update_body(self, rgb, dimmer, pan, tilt) -> None:
        if self.lens is not None and rgb is not None:
            glow = rgb if dimmer is None else rgb * dimmer[:, None]
            self.lens.set(self._light(glow, self.scale))
        if self.yoke_at is not None:
            geom = self.proto.chassis_geom
            yoke = _rot_z(self.models, pan)
            self.head = _rot_y(
                _shift(yoke, z=geom.base_thickness + geom.yoke_height / 2),
                -tilt)
            self.yoke_at.set(yoke)
            self.head_at.set(self.head)
        if self.gdtf:
            for moving, rest, values in self.gdtf:
                values.set(_times(self._chain(moving), rest))

    def _chain(self, moving) -> np.ndarray:
        """The lamps' matrices after the axes of a GDTF chain."""
        m, key = self.models, ()
        pan, tilt = self.gdtf_angles
        for step in moving:
            key += (id(step),)
            if key not in self._chains:
                turned = _times(m, step.matrix)
                self._chains[key] = \
                    _rot_z(turned, -pan) if step.axis_attribute == "Pan" else \
                    _rot_x(turned, -tilt) if step.axis_attribute == "Tilt" \
                    else turned
            m = self._chains[key]
        return m

    def _emitters_at(self, pan, tilt) -> np.ndarray:
        """Where light comes out, along +Z: (lamps, emitters, 3, 4)."""
        geom = self.proto.chassis_geom
        if self.c_cells is not None:
            return np.stack([_shift(self.models, *offset)
                             for offset in self.cell_offsets], axis=1)
        if self.c_heads is not None:
            places = []
            for offset, _mix, _dim, move in self.c_heads:
                at = _shift(self.models, *offset)
                if move:
                    pan, tilt = self._angles(*move)
                    at = _rot_y(_rot_z(at, pan), -tilt)
                places.append(_quarter_y(at))
            return np.stack(places, axis=1)
        if type(self.proto.emitter_runner) is not em.PointEmitterRunner:
            return self.models[:, None]
        if self.gdtf is not None:
            moving, rest = self.gdtf_beam
            if pan is None:     # no movement: the axes at the solver's zero
                self.gdtf_angles = solver_to_gdtf_axes(
                    np.zeros(self.n), np.zeros(self.n), geom._flipped,
                    geom._pan_half, geom._tilt_half)
                self._chains = {}
            at = _times(self._chain(moving), rest)
            return _rot_x(at, 180.0)[:, None] if geom._beam_item \
                else at[:, None]
        if self.yoke_at is not None:
            if pan is None:
                pan = tilt = np.zeros(self.n)
                self._update_body(None, None, pan, tilt)
            return _quarter_y(_shift(
                self.head, x=geom.head_size_x / 2 + geom.lens_depth))[:, None]
        return self.models[:, None]

    def _spread(self, at: np.ndarray) -> np.ndarray:
        """One more axis for the facets of a prism."""
        at = at[:, :, None]
        if self.beam_facets == 1:
            return at
        n = self.beam_facets
        split = np.concatenate([
            _rot_y(_rot_z(at, 360.0 / n * i), ConeBeam.PRISM_TILT_DEG)
            for i in range(n)], axis=2)
        first = np.where(self.split[:, None, None, None], split[:, :, 0],
                         at[:, :, 0])
        split[:, :, 0] = first
        return split

    def _modifiers(self) -> np.ndarray:
        """Gobo, its rotation and the focus of each lamp."""
        out = np.zeros((self.n, 3))
        if self.c_gobo is not None:
            out[:, 0] = self.gobo_ids[self.dmx[:, self.c_gobo]]
        out[:, 2] = 1.0
        if self.c_focus is not None:
            focus = self.proto.focus
            value = self._start(self.dmx[:, self.c_focus].astype(float), 127)
            distance = focus.MIN_FOCUS_M + value / 255.0 * (
                focus.MAX_FOCUS_M - focus.MIN_FOCUS_M)
            miss = np.maximum(0.5, self.height) - distance
            out[:, 2] = np.clip(np.exp(-miss * miss * focus.BLUR_RATE), 0, 1)
        return out

    def _update_light(self, rgb, dimmer, pan, tilt) -> None:
        n, dmx = self.n, self.dmx
        master = np.ones(n) if dimmer is None else dimmer
        color = np.ones((n, 3)) if rgb is None else rgb
        if self.c_cells is not None:
            colors, dims = self._cell_light(color, master)
        elif self.c_heads is not None:
            colors, dims = self._head_light(master)
        elif self.c_density is not None:
            colors = np.full((n, 1, 3), 0.7)
            dims = self._start(dmx[:, [self.c_density]] / 255.0, 0.0)
        elif type(self.proto.emitter_runner) is em.LaserVectorRunner:
            colors = np.tile([1.0, 0.0, 0.0], (n, 1, 1))
            dims = np.ones((n, 1))
        else:
            colors, dims = color[:, None], master[:, None]

        self.split = np.zeros(n, bool)
        if self.c_prism is not None and self.facets > 1:
            self.split = dmx[:, self.c_prism] > 64
        gobo = self._modifiers() if self.floor or (
            self.emitters and self.beam_gobo is not None) else None

        if self.emitters:
            power = np.where(dims < DARK, 0.0, dims * self.scale[:, None])
            power = self._facet_power(power, self.beam_facets)
            light = self._light(np.broadcast_to(
                colors[:, :, None], power.shape + (3,)), power)
            self.beam_light.set(light)
            self.beams[0].lit = bool(power.any())
            if self.beams[0].lit:
                if self.beam_gobo is not None:
                    self.beam_gobo.set(np.broadcast_to(
                        gobo[:, None, None], power.shape + (3,)))
                if self.light_moves or self.beam_facets > 1:
                    self.beam_at.set(self._spread(self._emitters_at(
                        *((pan, tilt) if self.c_move is not None
                          else (None, None)))))
        if self.floor:
            self._update_floor(rgb, dimmer, gobo)

    def _facet_power(self, power: np.ndarray, facets: int) -> np.ndarray:
        """(lamps, x) to (lamps, x, facets): one beam, or all when split."""
        out = np.zeros(power.shape + (facets,))
        out[..., 0] = power
        if facets > 1 and self.split.any():
            out[self.split] = power[self.split][..., None] \
                * ConeBeam.PRISM_INTENSITY_PER_FACET
        return out

    def _cell_light(self, color, master):
        """Colour and dimmer of every cell, for the slabs and the beams."""
        dmx = self.dmx
        part = dmx[:, self.c_cells] / 255.0         # lamps, cells, rgbw
        cells = np.minimum(1.0, part[..., :3] + part[..., 3:])
        colored = np.broadcast_to(self.cell_colored, cells.shape[:2])
        if self.waiting is not None:
            colored = colored & ~self.waiting[:, None]
        if not colored.all():
            cells = np.where(colored[..., None], cells, color[:, None])
        dims = np.where(self.cell_dimmed, dmx[:, self.c_cell_dim] / 255.0,
                        1.0)
        dims = self._start(dims, 1.0) * master[:, None]
        if self.cell_lamps is not None:
            glow = cells * dims[..., None]
            strength = glow.max(axis=2)
            if self.bulbs is not None:
                on = strength > DARK
                glow = self.bulbs * np.where(on, strength, 0.0)[..., None]
                strength = np.where(on, 1.5, 0.0)
            light = self._light(glow, strength)
            slots = self.cell_lamps.array.shape[0] // self.n
            if light.shape[1] != slots:
                fitted = np.zeros((self.n, slots, 4))
                k = min(slots, light.shape[1])
                fitted[:, :k] = light[:, :k]
                light = fitted
            self.cell_lamps.set(light)
        return cells, dims

    def _head_light(self, master):
        colors, dims = [], []
        for _offset, mix, dim, _move in self.c_heads:
            if mix:
                part = self.dmx[:, mix] / 255.0
                color = np.minimum(1.0, part[:, :3] + part[:, 3:])
            else:
                color = np.ones((self.n, 3))
            colors.append(self._start(color, 1.0))
            own = np.ones(self.n) if dim is None else self.dmx[:, dim] / 255.0
            dims.append(self._start(own, 1.0) * master)
        return np.stack(colors, axis=1), np.stack(dims, axis=1)

    def _update_floor(self, rgb, dimmer, gobo) -> None:
        """FloorProjectionComponent.render and what it is given."""
        proto, n, facets = self.proto, self.n, self.facets
        draw = self.beams[-1]
        geom = proto.chassis_geom
        lens = self.head[..., 3] \
            + self.head[..., 0] * (geom.head_size_x / 2 + geom.lens_depth)
        rays = np.repeat(self.head[:, None, :, 0], facets, axis=1)
        if facets > 1 and self.split.any():
            split = np.stack([
                _rot_y(_rot_x(self.head, 360.0 / facets * i), 10.0)[..., 0]
                for i in range(facets)], axis=1)
            rays[self.split] = split[self.split]
        rays /= np.linalg.norm(rays, axis=2, keepdims=True)
        down = rays[..., 1]
        with np.errstate(divide="ignore", invalid="ignore"):
            reach = -lens[:, None, 1] / down
        hits = (down < 0) & (reach > 0) & (reach <= DEFAULT_BEAM_LENGTH_M)
        power = np.where(dimmer < DARK, 0.0, dimmer * self.scale)
        power = self._facet_power(power, facets)
        power = np.where(hits, power, 0.0)
        draw.lit = bool(power.any())
        if not draw.lit:
            return
        reach = np.where(hits, reach, 1.0)
        if self.c_zoom is not None:
            beam = proto.zoom.beam
            value = self._start(self.dmx[:, self.c_zoom].astype(float), 127)
            angle = beam.min_deg + value / 255.0 * (
                beam.max_deg - beam.min_deg) if beam.is_zoom \
                else np.full(n, beam.max_deg)
        else:
            angle = np.full(n, proto.capabilities.beam.max_deg or 25.0)
        minor = reach * np.tan(np.radians(angle / 2.0))[:, None]
        major = np.minimum(minor / np.maximum(np.abs(down), 0.1), minor * 5.0)
        side = np.hypot(rays[..., 0], rays[..., 2])
        slanted = side > 0.01
        side = np.where(slanted, side, 1.0)
        sin = np.where(slanted, rays[..., 0] / side, 0.0)
        cos = np.where(slanted, rays[..., 2] / side, 1.0)
        at = np.zeros((n, facets, 3, 4))
        at[..., 0, 0], at[..., 0, 2] = cos * major, sin * minor
        at[..., 1, 1] = 1.0
        at[..., 2, 0], at[..., 2, 2] = -sin * major, cos * minor
        at[..., 0, 3] = lens[:, None, 0] + rays[..., 0] * reach
        at[..., 1, 3] = 0.03
        at[..., 2, 3] = lens[:, None, 2] + rays[..., 2] * reach
        self.floor_at.set(at)
        self.floor_light.set(self._light(
            np.broadcast_to(rgb[:, None], power.shape + (3,)), power))
        self.floor_gobo.set(np.concatenate([
            np.broadcast_to(gobo[:, None], power.shape + (3,)),
            np.maximum(1.0 - reach / DEFAULT_BEAM_LENGTH_M * 0.3,
                       0.5)[..., None]], axis=2))

    def release(self) -> None:
        for draw in self.beams + self.bodies:
            draw.vao.release()
        for values in self.values:
            values.buffer.release()


def _only(channel: int, value: int) -> bytes:
    """A universe with this one value."""
    data = bytearray(channel + 1)
    data[channel] = value
    return bytes(data)


def _quarter_y(m: np.ndarray) -> np.ndarray:
    """A beam built along +Z, turned to leave along +X."""
    out = m.copy()
    out[..., 0], out[..., 2] = -m[..., 2], m[..., 0]
    return out


def _split_chain(chain):
    """(the steps up to the last axis, everything after it as one matrix)."""
    last = max((i + 1 for i, step in enumerate(chain)
                if step.axis_attribute in ("Pan", "Tilt")), default=0)
    rest = np.eye(4)
    for step in chain[last:]:
        rest = rest @ step.matrix
    return chain[:last], rest


def _patch(data: Dict[str, Any]) -> tuple:
    return tuple(data.get(k) for k in ("model", "universe", "address"))


# -- the manager -----------------------------------------------------------------------

@dataclass
class BatchedLamp:
    """What is left of a lamp: its place in a batch."""
    name: str
    universe: int
    address: int
    brightness_scale: float = 1.0

    def release(self) -> None:
        pass


class BatchedFixtureManager:
    """Used like FixtureManager; draws lamps of the same type in one go."""

    def __init__(self, ctx):
        self.ctx = ctx
        self.fixtures: Dict[str, Any] = {}      # by name, as there
        self._built_from: Dict[str, Dict[str, Any]] = {}
        self._programs: Dict[str, Any] = {}
        self._types: Dict[tuple, _Type] = {}
        self._batches: List[_Batch] = []
        self._own: List[Any] = []           # lamps with their own renderer
        self._last: Dict[int, bytes] = {}   # universe -> its DMX
        self._row: Dict[int, int] = {}
        self._table = np.zeros((0, BLANK + 1), np.uint8)
        self._received = np.zeros(0, bool)
        self._changed: set = set()          # rows since the last picture
        self._drawn = 0
        self._failed: set = set()           # types that are not drawn here

    def program(self, name: str):
        if name not in self._programs:
            vertex, fragment = _PROGRAMS[name]
            self._programs[name] = self.ctx.program(
                vertex_shader=vertex, fragment_shader=fragment)
        return self._programs[name]

    @property
    def draw_calls(self) -> int:
        """Of the last picture, without lamps with their own renderer."""
        return self._drawn

    # - the rig -

    def update_fixtures(self, fixtures_data: List[Dict[str, Any]]):
        counts: Dict[str, int] = {}
        lamps: Dict[str, Dict[str, Any]] = {}
        for data in fixtures_data:
            name = data.get("name", "")
            if name:
                counts[name] = counts.get(name, 0) + 1
                lamps[name + "\0" * (counts[name] - 1)] = data
        built = {key: {k: v for k, v in data.items()
                       if k not in ("capabilities", "artnet_universe")}
                 for key, data in lamps.items()}
        if built == self._built_from and list(built) == list(self._built_from):
            return
        # Another project: its lamps stay dark until its own DMX comes. The
        # two may well share a few ("PAR 1" on address 1).
        same = sum(key in built and _patch(data) == _patch(built[key])
                   for key, data in self._built_from.items())
        if self._built_from and same * 2 < max(len(self._built_from),
                                               len(built)):
            self._last.clear()
        self._gl_errors()                   # not ours

        # A batch in which nothing changed is kept: moving one lamp builds
        # only the lamps of its type again.
        old_batches = {batch.content: batch for batch in self._batches}
        old_rows, self._batches = self._row, []
        before, self.fixtures, self._own = self.fixtures, {}, []
        brightest = max((d.get("lumens", 10000.0) for d in fixtures_data),
                        default=0.0)
        groups: Dict[tuple, list] = {}
        sources: Dict[tuple, Any] = {}
        texts: Dict[int, str] = {}
        for key, data in lamps.items():
            scale = (data.get("lumens", 10000.0) / brightest) ** 0.5 \
                if brightest > 0 else 1.0
            type_key = self._type_key(data, sources, texts)
            kind = self._type(type_key, data, sources)
            lamp: Any
            if kind is not None:
                lamp = BatchedLamp(data.get("name", ""),
                                   data.get("universe", 1),
                                   data.get("address", 1), scale)
                groups.setdefault(type_key, []).append((key, data, lamp))
            else:
                lamp = before.get(key)
                if lamp is None or isinstance(lamp, BatchedLamp) \
                        or self._built_from.get(key) != built[key]:
                    lamp = self._own_renderer(data, scale)
                    if lamp is None:
                        continue
                lamp.brightness_scale = scale
                self._own.append(lamp)
            self.fixtures[key] = lamp
        for lamp in before.values():
            if not isinstance(lamp, BatchedLamp) and not any(
                    lamp is kept for kept in self._own):
                lamp.release()
        self._built_from = built

        self._row = {u: i for i, u in enumerate(sorted(
            {data.get("universe", 1) for data in lamps.values()}))}
        self._table = np.zeros((max(1, len(self._row)), BLANK + 1), np.uint8)
        self._received = np.zeros(len(self._table), bool)
        self._changed = set()
        for universe, data in self._last.items():
            self._store(universe, data)
        for type_key, members in groups.items():
            content = (type_key, repr([
                (lamp.universe, lamp.address, data.get("position"),
                 data.get("orientation")) for _, data, lamp in members]))
            batch = old_batches.pop(content, None) \
                if old_rows == self._row else None
            if batch is None:
                try:
                    batch = _Batch(
                        self, self._types[type_key],
                        [data for _, data, _ in members],
                        np.array([self._row[lamp.universe]
                                  for _, _, lamp in members]))
                except Exception as error:
                    self._give_up(type_key, members, error)
                    continue
                batch.content = content
            batch.members = members
            batch.scale = np.array([lamp.brightness_scale
                                    for _, _, lamp in members])
            batch.dirty = True
            self._batches.append(batch)
        for batch in old_batches.values():
            batch.release()
        for key in [k for k in self._types if k not in groups]:
            self._types.pop(key).release()
        self._look_for_errors()
        logger.info("BatchedFixtureManager: %d fixtures in %d batches, %d on "
                    "their own", len(self.fixtures), len(self._batches),
                    len(self._own))

    def _type_key(self, data, sources, texts) -> tuple:
        capabilities = data.get("capabilities")
        model = (data.get("manufacturer"), data.get("model"), data.get("mode"))
        if model not in sources:
            sources[model] = [None, capabilities]
            if capabilities is None:
                from visualizer.renderer.fixtures import (
                    _detect_capabilities_from_payload)
                sources[model][1] = _detect_capabilities_from_payload(data)
            if sources[model][1] is not None:
                sources[model][0] = FixtureRenderer._resolve_gdtf_source(
                    data, sources[model][1])
        if capabilities is None:
            capabilities = sources[model][1]
        if id(capabilities) not in texts:
            texts[id(capabilities)] = repr(capabilities)
        source = sources[model][0]
        return (model, texts[id(capabilities)],
                source and (source[0], id(source[1])))

    def _type(self, key, data, sources) -> Optional[_Type]:
        """None: these lamps keep their own renderer."""
        if key in self._failed:
            return None
        if key not in self._types:
            source, detected = sources[key[0]]
            capabilities = data.get("capabilities") or detected
            try:
                if capabilities is None:
                    raise NotImplementedError("no fixture definition")
                self._types[key] = _Type(self.ctx, data, capabilities, source)
            except Exception as error:
                self._refuse(key, error)
                return None
        return self._types[key]

    # - when it does not work: today's drawing -

    def _refuse(self, key: tuple, error) -> None:
        """Never try this type again, and say why, once."""
        self._failed.add(key)
        logger.warning(
            "3D view: %s %s (%s) cannot be drawn together, its lamps are "
            "drawn one by one: %s", *key[0], error,
            exc_info=isinstance(error, Exception)
            and not isinstance(error, NotImplementedError))

    def _own_renderer(self, data, scale):
        """The renderer FixtureManager would use, with the last DMX."""
        from visualizer.renderer.fixtures import FixtureManager
        try:
            lamp = FixtureManager._create_fixture(self, data)
        except Exception:
            logger.exception("3D view: no renderer for %s", data.get("name"))
            return None
        lamp.brightness_scale = scale
        if lamp.universe in self._last:
            lamp.update_dmx(self._last[lamp.universe])
        return lamp

    def _give_up(self, key: tuple, members: list, error) -> None:
        """The lamps of this type get their own renderers."""
        self._refuse(key, error)
        if key in self._types:
            self._types.pop(key).release()
        for name, data, old in members:
            lamp = self._own_renderer(data, old.brightness_scale)
            if lamp is None:
                self.fixtures.pop(name, None)
            else:
                self.fixtures[name] = lamp
                self._own.append(lamp)

    def _give_up_batch(self, batch: _Batch, error) -> None:
        self._batches.remove(batch)
        batch.release()
        self._give_up(batch.content[0], batch.members, error)

    def _gl_errors(self) -> List[str]:
        """What the card complained about since the last question."""
        found: List[str] = []
        while len(found) < 8:       # a lost context never stops
            error = self.ctx.error
            if error == "GL_NO_ERROR":
                break
            found.append(error)
        return found

    def _look_for_errors(self) -> bool:
        errors = self._gl_errors()
        if errors and self._batches:
            for batch in list(self._batches):
                self._give_up_batch(batch, ", ".join(errors))
            return True
        return False

    # - DMX -

    def update_dmx(self, universe: int, dmx_data: bytes):
        """Only stored here; calculated with the next picture."""
        data = bytes(dmx_data)
        if self._last.get(universe) == data:
            return
        self._last[universe] = data
        self._store(universe, data)
        for lamp in self._own:
            if lamp.universe == universe:
                lamp.update_dmx(data)

    def _store(self, universe: int, data: bytes) -> None:
        row = self._row.get(universe)
        if row is None:
            return
        values = np.frombuffer(data, np.uint8)[:BLANK]
        self._table[row, :len(values)] = values
        self._table[row, len(values):] = 0
        self._received[row] = True
        self._changed.add(row)

    # - the picture -

    def prepare(self) -> None:
        """Calculate the lamps whose DMX changed since the last picture."""
        changed, self._changed = self._changed, set()
        for batch in list(self._batches):
            if batch.dirty or not changed.isdisjoint(
                    batch.used_rows.tolist()):
                try:
                    batch.update(self._table, self._received)
                except Exception as error:
                    self._give_up_batch(batch, error)

    def _draw(self, part: str) -> None:
        """All ``beams`` or all ``bodies``."""
        for batch in list(self._batches):
            try:
                for draw in getattr(batch, part):
                    if draw.lit:
                        if draw.mesh.program == "mesh":
                            self._mesh_uniforms(draw.mesh)
                        draw.vao.render(moderngl.TRIANGLES,
                                        instances=draw.count)
                        self._drawn += 1
            except Exception as error:
                self._give_up_batch(batch, error)

    def render(self, mvp):
        self.prepare()
        new = [draw for batch in self._batches
               for draw in batch.beams + batch.bodies
               if draw.lit and not draw.checked]
        if new:
            self._gl_errors()               # not ours
        view = np.array(mvp.to_list(), "f4").tobytes()
        for program in self._programs.values():
            program["view_projection"].write(view)
        self._drawn = 0
        ctx = self.ctx

        ctx.enable(moderngl.BLEND)
        ctx.blend_func = (moderngl.SRC_ALPHA, moderngl.ONE)
        set_depth_mask(False)           # never ctx.depth_mask, gl-gotchas #1
        try:
            self._draw("beams")
        finally:
            set_depth_mask(True)
            ctx.disable(moderngl.BLEND)
        self._draw_own(mvp, light=True)
        self._draw("bodies")
        self._draw_own(mvp, light=False)
        for draw in new:
            draw.checked = True
        if new and self._look_for_errors():
            self._draw_own(mvp, light=True)
            self._draw_own(mvp, light=False)

    def _draw_own(self, mvp, light: bool) -> None:
        for lamp in self._own:
            if hasattr(lamp, "render_lighting"):
                (lamp.render_lighting if light else lamp.render_chassis)(mvp)
            elif not light:
                lamp.render(mvp)

    def _mesh_uniforms(self, mesh: _Mesh) -> None:
        program = self._programs["mesh"]
        program["base_color"].value = mesh.color
        program["emissive_strength"].value = 0.0
        program["use_texture"].value = mesh.texture is not None
        if mesh.texture is not None:
            mesh.texture.use(location=0)
            program["tex"].value = 0

    def release(self):
        for batch in self._batches:
            batch.release()
        self._batches = []
        for lamp in self._own:
            lamp.release()
        self._own = []
        for kind in self._types.values():
            kind.release()
        self._types.clear()
        for program in self._programs.values():
            program.release()
        self._programs.clear()
        self.fixtures.clear()
        self._built_from.clear()
