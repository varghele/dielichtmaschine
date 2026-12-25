"""The grid of a group: its cells, each with a row, a column and a place.

docs/matrix-plan.md. A cell is what can be lit on its own: a fixture, or
each pixel of a bar, strip or panel. ``fixture_cells`` finds the pixels in
the fixture definition, ``build_grid`` places the cells of a whole group in
one picture, seen from the audience: row 0 at the top (highest, or furthest
upstage), column 0 on the left.

Qt-free. ``build_grid`` is not for every frame; ``lane_grid``, ``head_grid``
and ``group_grid`` keep what they built and are.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from time import monotonic
from typing import Dict, List, Optional, Sequence, Tuple

from config.models import (Configuration, FixtureGroup, MatrixGrid,
                           primary_group)
from effects.spread import is_spread, place
from utils.fixture_library import FixtureDefinition, get_definition
from utils.effects_utils import get_channels_by_property
from utils.orientation import fixture_rotation_matrix

#: Fixtures closer than this (metres, height or depth) share a row.
ROW_GAP = 0.4
#: Width of one pixel where the definition gives no size.
_PIXEL_M = 0.1
#: GDTF pixels closer than this are in one row or column.
_GDTF_TOLERANCE_M = 0.005

_COLOURS = ("IntensityRed", "IntensityGreen", "IntensityBlue",
            "IntensityWhite", "IntensityAmber", "IntensityUV",
            "IntensityLime", "IntensityCyan", "IntensityMagenta",
            "IntensityYellow")
_DIMMERS = ("IntensityMasterDimmer", "IntensityDimmer", "Intensity")
_AIM = ("PositionPan", "PositionTilt")


@dataclass(frozen=True)
class CellLayout:
    """The cells of one fixture in its own frame."""
    cols: int
    rows: int
    #: (column, row from the top) of each cell, in the fixture's order.
    places: Tuple[Tuple[int, int], ...]
    #: DMX channel offsets (coarse) of each cell; empty for a fixture that is one
    #: cell, which all its channels belong to.
    channels: Tuple[Tuple[int, ...], ...]
    #: Size of one cell in metres, across and up.
    pitch: Tuple[float, float] = (0.0, 0.0)


ONE_CELL = CellLayout(1, 1, ((0, 0),), ((),))


@dataclass(frozen=True)
class Cell:
    fixture: int                # index into group.fixtures
    cell: int                   # index into the fixture's cells
    channels: Tuple[int, ...]
    row: int
    col: int
    u: float                    # 0 left to 1 right
    v: float                    # 0 bottom to 1 top


@dataclass(frozen=True)
class Grid:
    rows: int
    cols: int
    cells: Tuple[Cell, ...]
    #: The row of each fixture, before pixels split it; as in
    #: ``MatrixGrid.rows``.
    fixture_rows: Tuple[int, ...]


# -- the cells of a fixture --------------------------------------------------

def _offsets(definition: FixtureDefinition, mode_name: str,
             properties: Sequence[str]) -> Dict[str, List[int]]:
    found = get_channels_by_property(definition.to_legacy_dict(), mode_name,
                                     list(properties))
    return {name: list(dict.fromkeys(entry["channel"] for entry in entries))
            for name, entries in found.items()}


def _cell_channels(definition: FixtureDefinition,
                   mode_name: str) -> List[Tuple[int, ...]]:
    """What can be lit on its own: the heads of the mode, else channels of
    one colour that repeat, else several dimmers of a colourless mode."""
    colours = _offsets(definition, mode_name, _COLOURS)
    dimmers = _offsets(definition, mode_name, _DIMMERS)
    light = {o for table in (colours, dimmers) for os in table.values()
             for o in os}
    mode = definition.mode(mode_name)
    heads = [tuple(o for o in head if o in light)
             for head in (mode.heads if mode else ())]
    heads = [head for head in heads if head]
    if len(heads) > 1:
        return heads
    count = max(map(len, colours.values()), default=0)
    if count > 1:
        return [tuple(os[i] for os in colours.values() if i < len(os))
                for i in range(count)]
    if count == 0:
        singles = list(dict.fromkeys(
            o for name in _DIMMERS for o in dimmers.get(name, ())))
        if len(singles) > 1:
            return [(o,) for o in sorted(singles)]
    return []


def _clusters(values: Sequence[float], gap: float) -> List[int]:
    """For each value its cluster, numbered from the smallest up."""
    order = sorted(range(len(values)), key=lambda i: values[i])
    numbers = [0] * len(values)
    for before, now in zip(order, order[1:]):
        step = values[now] - values[before] > gap
        numbers[now] = numbers[before] + step
    return numbers


def _gdtf_places(definition: FixtureDefinition, mode_name: str,
                 cells) -> Optional[Tuple[int, int, tuple]]:
    """(columns, rows, places) from where the geometries of the cells are;
    None when they are not a full grid."""
    data = definition.gdtf
    if data is None:
        return None
    by_channel = data.channel_geometry.get(mode_name, {})
    names = [next((by_channel[o] for o in cell if o in by_channel), None)
             for cell in cells]
    if None in names or len(set(names)) != len(names):
        return None
    where: Dict[str, Tuple[float, float, float]] = {}

    def walk(node, parent):
        matrix = [[sum(parent[r][k] * node.position[k][c] for k in range(4))
                   for c in range(4)] for r in range(4)]
        where.setdefault(node.name, tuple(matrix[r][3] for r in range(3)))
        for child in node.children:
            walk(child, matrix)

    identity = [[float(r == c) for c in range(4)] for r in range(4)]
    root = data.mode_root_geometry.get(mode_name)
    for tree in data.geometry_trees:
        if not root or tree.name == root:
            walk(tree, identity)
    if any(name not in where for name in names):
        return None
    xs, ys, zs = zip(*(where[name] for name in names))
    # GDTF: X across, Y depth, Z up; a panel lies in X/Y or stands in X/Z.
    ups = ys if max(ys) - min(ys) >= max(zs) - min(zs) else zs
    columns = _clusters(xs, _GDTF_TOLERANCE_M)
    rows = _clusters([-up for up in ups], _GDTF_TOLERANCE_M)
    places = tuple(zip(columns, rows))
    size = (max(columns) + 1, max(rows) + 1)
    if len(set(places)) != len(places) or size[0] * size[1] != len(places):
        return None
    return (*size, places)


def fixture_cells(definition: Optional[FixtureDefinition],
                  mode_name: str) -> CellLayout:
    """The cells of a fixture in ``mode_name``; one when the definition is
    unknown or nothing in it can be lit on its own."""
    if definition is None or definition.mode(mode_name) is None:
        return ONE_CELL
    cells = _cell_channels(definition, mode_name)
    if not cells:
        return ONE_CELL
    # <Layout> often counts LEDs, not what DMX reaches: only a layout with
    # as many places as there are cells describes them.
    across, up = definition.layout
    matches = across * up == len(cells)
    placed = _gdtf_places(definition, mode_name, cells)
    if definition.legacy_type == "MH" and placed is None and not matches:
        return ONE_CELL         # beam and aura share one lens
    if placed is None:
        cols, rows = (across, up) if matches else (len(cells), 1)
        placed = (cols, rows, tuple(
            (i % cols, i // cols) for i in range(len(cells))))
        if matches and definition.from_bottom:
            placed = (cols, rows, placed[2][::-1])
    cols, rows, places = placed
    width, height = _size_m(definition)
    return CellLayout(cols, rows, places, tuple(cells),
                      (width / cols if width else _PIXEL_M,
                       height / rows if height else _PIXEL_M))


def _size_m(definition: FixtureDefinition) -> Tuple[float, float]:
    if definition.root is not None:
        for element in definition.root.iter():
            if element.tag.rsplit("}", 1)[-1] == "Dimensions":
                try:
                    return (float(element.get("Width") or 0) / 1000,
                            float(element.get("Height") or 0) / 1000)
                except ValueError:
                    break
    return 0.0, 0.0


# -- the grid of a group -------------------------------------------------------

def rows_axis(config, group: FixtureGroup,
              matrix: Optional[MatrixGrid] = None) -> str:
    """"height" or "depth": what the rows follow. Automatic takes the one
    the fixtures spread over more, so three trusses at 7.0, 7.5 and 7.0 m
    are three rows by depth, not two by height."""
    matrix = matrix or group.matrix or MatrixGrid()
    if matrix.rows_from in ("height", "depth"):
        return matrix.rows_from
    if not group.fixtures:
        return "height"
    heights = _along(config, group, "height")
    depths = _along(config, group, "depth")
    return ("depth" if max(depths) - min(depths)
            > max(heights) - min(heights) else "height")


def _along(config, group: FixtureGroup, axis: str) -> List[float]:
    if axis == "depth":
        return [f.y for f in group.fixtures]
    return [f.get_effective_z(primary_group(config, f))
            for f in group.fixtures]


def fixture_rows(config, group: FixtureGroup,
                 matrix: Optional[MatrixGrid] = None) -> List[int]:
    """The row of each fixture of ``group``, 0 at the top."""
    matrix = matrix or group.matrix or MatrixGrid()
    values = _along(config, group, rows_axis(config, group, matrix))
    known = [(value, matrix.rows[f.name])
             for value, f in zip(values, group.fixtures)
             if f.name in matrix.rows]
    if not known:
        return _clusters([-value for value in values], ROW_GAP)
    # A fixture that came later joins the row of the nearest one.
    rows = [matrix.rows[f.name] if f.name in matrix.rows
            else min(known, key=lambda k: abs(k[0] - value))[1]
            for value, f in zip(values, group.fixtures)]
    top = min(rows)
    return [row - top for row in rows]


def _turned_cells(layout: CellLayout, rotation, axis: str):
    """The cells as they hang, seen from the audience: for each (metres
    right of the fixture's middle, row from the top), and the row count."""
    right, up = rotation[:, 0], rotation[:, 1]      # scene: x, height, depth
    picture = 1 if axis == "height" else 2
    way = max((1, 2), key=lambda i: abs(right[i]))
    # On its side: what the definition calls up runs across the stage.
    turned = abs(up[0]) > max(abs(up[1]), abs(up[2])) + 1e-6

    def sign(value):
        return -1 if value < -0.5 else 1

    along = sign(right[way] if turned else right[0])
    other = sign(up[0] if turned else up[picture])
    pitch_x, pitch_y = layout.pitch
    rows = layout.cols if turned else layout.rows
    placed = []
    for col, row in layout.places:
        a = along * (col - (layout.cols - 1) / 2)
        b = other * ((layout.rows - 1) / 2 - row)
        across, height = (b * pitch_y, a) if turned else (a * pitch_x, b)
        placed.append((across, round((rows - 1) / 2 - height)))
    return placed, rows


def _columns(places: List[float], count: int) -> List[int]:
    """Columns for one row: near where each cell is (0 to 1), in order and
    each its own, so an uneven row leaves gaps instead of doubling up."""
    columns: List[int] = []
    for i, place in enumerate(places):
        column = round(place * (count - 1))
        if columns:
            column = max(column, columns[-1] + 1)
        columns.append(min(column, count - (len(places) - i)))
    return columns


def build_grid(config, group: FixtureGroup,
               matrix: Optional[MatrixGrid] = None,
               definition_of=get_definition) -> Grid:
    """The grid of ``group``; ``matrix`` instead of the group's own to try
    one out. Cells come in the order of the fixtures and their pixels."""
    if not group.fixtures:
        return Grid(0, 0, (), ())
    matrix = matrix or group.matrix or MatrixGrid()
    axis = rows_axis(config, group, matrix)
    of_fixture = fixture_rows(config, group, matrix)

    raw = []                    # [fixture, cell, channels, x, row in band]
    heights: Dict[int, int] = {}
    spans = []
    for index, fixture in enumerate(group.fixtures):
        layout = fixture_cells(
            definition_of(fixture.manufacturer, fixture.model),
            fixture.current_mode)
        _, yaw, pitch, roll = fixture.get_effective_orientation(
            primary_group(config, fixture))
        placed, rows = _turned_cells(
            layout, fixture_rotation_matrix(yaw, pitch, roll), axis)
        spans.append(rows)
        band = of_fixture[index]
        heights[band] = max(heights.get(band, 1), rows)
        for cell, (across, row) in enumerate(placed):
            raw.append((index, cell, layout.channels[cell],
                        fixture.x + across, row))

    first, total = {}, 0
    for band in range(max(of_fixture) + 1):
        first[band] = total
        total += heights.get(band, 1)

    rows_of = []
    for index, _cell, _channels, _x, row in raw:
        band = of_fixture[index]
        # A fixture with fewer rows than its neighbours sits in the middle.
        rows_of.append(first[band] + (heights[band] - spans[index]) // 2 + row)

    left = min(entry[3] for entry in raw)
    width = max(entry[3] for entry in raw) - left
    us = [(entry[3] - left) / width if width > 1e-6 else 0.5 for entry in raw]
    members: Dict[int, List[int]] = {}
    for i in sorted(range(len(raw)), key=lambda i: (round(us[i], 6), i)):
        members.setdefault(rows_of[i], []).append(i)
    count = max(map(len, members.values()))
    column_of = {}
    for row in members.values():
        column_of.update(zip(row, _columns([us[i] for i in row], count)))

    return Grid(total, count, tuple(
        Cell(index, cell, channels, rows_of[i], column_of[i], us[i],
             1 - rows_of[i] / (total - 1) if total > 1 else 0.5)
        for i, (index, cell, channels, _x, _row) in enumerate(raw)),
        tuple(of_fixture))


def _build_head_grid(config, group: FixtureGroup,
                     matrix: Optional[MatrixGrid]) -> Grid:
    """The grid of the heads that move, each one cell whatever pixels it
    has; ``Cell.fixture`` counts all fixtures of ``group``. A row without
    such a head is left out, so the phase takes no double step there."""
    def moves(f):
        definition = get_definition(f.manufacturer, f.model)
        return definition is not None and any(
            _offsets(definition, f.current_mode, _AIM).values())

    heads = [i for i, f in enumerate(group.fixtures) if moves(f)] \
        or list(range(len(group.fixtures)))
    grid = build_grid(
        config, FixtureGroup("", [group.fixtures[i] for i in heads]), matrix,
        definition_of=lambda _make, _model: None)
    rows = {row: n for n, row in enumerate(sorted(
        {cell.row for cell in grid.cells}))}
    return replace(grid, rows=len(rows), cells=tuple(
        replace(cell, fixture=heads[cell.fixture], row=rows[cell.row])
        for cell in grid.cells))


# -- the grid of a lane --------------------------------------------------------

class LaneGrid:
    """The grid under the fixtures of one lane, for the effects: which
    place each segment of a fixture has (effects/spread.py)."""

    def __init__(self, grid: Grid, seed: str):
        self.grid = grid
        self.seed = seed        # of the random effects
        self._places: Dict[tuple, tuple] = {}
        self._cells: Dict[int, List[Cell]] = {}
        for cell in grid.cells:
            self._cells.setdefault(cell.fixture, []).append(cell)

    def count(self, spread: str, mirror: bool, blocks: int) -> int:
        """How many places the effect runs over."""
        return place(spread, mirror, blocks, 0, 0,
                     self.grid.rows, self.grid.cols)[1]

    def places(self, fixture: int, spread: str, mirror: bool, blocks: int,
               segments: Optional[tuple] = None) -> tuple:
        """The place of each segment (its DMX channel offsets), or the one
        of the whole fixture, its middle, without ``segments``."""
        key = (fixture, spread, mirror, blocks, segments)
        found = self._places.get(key)
        if found is None:
            cells = self._cells.get(fixture)
            if cells is None:       # does not move (head_grid)
                return ((0, 1),)
            middle = cells[len(cells) // 2]
            found = tuple(
                place(spread, mirror, blocks, cell.row, cell.col,
                      self.grid.rows, self.grid.cols)
                for cell in ([middle] if segments is None else (
                    next((c for c in cells if set(c.channels) & set(s)),
                         middle) for s in segments)))
            self._places[key] = found
        return found


def segment_channels(colours: Sequence[Sequence[int]],
                     count: int) -> tuple:
    """The channel offsets of each of ``count`` segments, from the list of
    each colour (or the one of the dimmers)."""
    return tuple(tuple(offsets[i] for offsets in colours if i < len(offsets))
                 for i in range(count))


#: key -> [grid, when it was last asked for]
_lane_grids: Dict[tuple, list] = {}
#: From so many on, those nobody asked for in a while go. Not a limit: a
#: show with more lanes keeps them all, or it would build them every frame.
_LANE_GRIDS_KEPT = 64
_LANE_GRID_IDLE_S = 10.0


def clear_lane_grids() -> None:
    """The fixture definitions changed (invalidate_fixture_caches)."""
    _lane_grids.clear()


def _lane_matrix(config, fixtures) -> Optional[MatrixGrid]:
    """The rows set by hand that apply to a lane: those of the smallest
    matrix group all its fixtures are in."""
    if config is None or not fixtures:
        return None
    # A copy: the output asks while the window adds and removes groups.
    found = [group for name, group in tuple(config.groups.items())
             if group.matrix is not None
             and all(name in f.groups for f in fixtures)]
    return min(found, key=lambda g: len(g.fixtures)).matrix if found else None


def _kept_grid(config, fixtures: Sequence, matrix,
               build=build_grid) -> LaneGrid:
    """The grid of ``fixtures``, kept by everything it is made from: a
    fixture that moves on the stage gets a new one."""
    key = [build, matrix and (matrix.rows_from, tuple(matrix.rows.items()))]
    for f in fixtures:
        group = config and primary_group(config, f)
        key.append((f.name, f.manufacturer, f.model, f.current_mode, f.x, f.y,
                    f.get_effective_z(group),
                    f.get_effective_orientation(group)))
    key = tuple(key)
    now = monotonic()
    kept = _lane_grids.get(key)
    if kept is None:
        grid = LaneGrid(
            build(config or Configuration(),
                  FixtureGroup("", list(fixtures)), matrix),
            fixtures[0].name)
        if len(_lane_grids) >= _LANE_GRIDS_KEPT:
            for old, (_grid, used) in list(_lane_grids.items()):
                if now - used > _LANE_GRID_IDLE_S:
                    _lane_grids.pop(old, None)
        kept = _lane_grids[key] = [grid, now]
    kept[1] = now
    return kept[0]


def lane_grid(config, fixtures: Sequence, blocks) -> Optional[LaneGrid]:
    """The grid for the dimmer ``blocks`` of a lane; None when none of them
    runs over one. ``fixtures`` in the order the effects count them. For
    every frame."""
    if not fixtures or not any(is_spread(block) for block in blocks):
        return None
    return _kept_grid(config, fixtures, _lane_matrix(config, fixtures))


def head_grid(config, fixtures: Sequence, blocks) -> Optional[LaneGrid]:
    """``lane_grid`` for the movement ``blocks`` of a lane: only the heads
    that move count, each as one place (effects/spread.head_place)."""
    if not fixtures or not any(is_spread(block) for block in blocks):
        return None
    return _kept_grid(config, fixtures, _lane_matrix(config, fixtures),
                      _build_head_grid)


def lane_surface(config, fixtures: Sequence) -> Grid:
    """The grid for the looks of a lane (effects/looks.py), its rows as in
    ``lane_grid``. The same object until something in it changes."""
    if not fixtures:
        return Grid(0, 0, (), ())
    return _kept_grid(config, fixtures, _lane_matrix(config, fixtures)).grid


def group_grid(config, group: FixtureGroup) -> Grid:
    """``build_grid`` for every frame: the same object until something in
    it changes."""
    if not group.fixtures:
        return build_grid(config, group)
    return _kept_grid(config, group.fixtures, group.matrix).grid
