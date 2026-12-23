"""How an effect runs over a surface (docs/matrix-plan.md, stages 2 and 5).

Every effect knows "3 of 8". Along a line that is the fixture's number in
the lane; here it is a place on the grid: the column, the row, the
diagonal, or the ring around the centre. The effects themselves do not
change. The grid comes from utils/matrix_grid.lane_grid; native output and
the QLC+ export both run their dimmer effects through ``run_dimmer`` and
count the heads of a movement with ``head_place``.
"""
from __future__ import annotations

from dataclasses import replace
from typing import Optional, Sequence, Tuple

from effects.dimmer_effects import DIMMER_REGISTRY
from effects.movement_effects import MOVEMENT_REGISTRY
from effects.types import DimmerContext, DimmerResult

LINE = "line"           # along the lane, as before v1.6b
SPREADS = (LINE, "column", "row", "diagonal", "centre")

#: The effects that travel. The others light everything alike, so a
#: direction would change nothing.
TRAVELLING = frozenset((
    "ping_pong", "chase", "wave", "waterfall", "fill", "random_stroke",
    "sparkle", "pulse"))


#: The movement shapes that can run after one another.
MOVING = frozenset(MOVEMENT_REGISTRY) - {"static"}


def is_spread(block) -> bool:
    """Whether the direction of a dimmer or movement block shows."""
    if getattr(block, "spread", LINE) not in SPREADS[1:]:
        return False
    return block.effect_type in TRAVELLING or (
        block.effect_type in MOVING and staggers(
            block.effect_type, getattr(block, "phase_offset_enabled", False)))


def staggers(shape: str, phase_offset_enabled: bool) -> bool:
    """Whether the heads do not all do the same: with a phase offset, and
    in a fan always."""
    return phase_offset_enabled or shape == "fan"


def head_place(block, grid, index: int, count: int) -> Tuple[int, int]:
    """(number, how many) of a head for the shape of a movement block. The
    phase offset is from one number to the next, so along the line it is
    from head to head and by column from column to column.

    A fan spreads the heads between its two ends and its middle stands
    still. When the direction leaves one place for all (one truss by row,
    two columns mirrored), that would be the middle, so all take the first
    end and move in step, as in the other shapes.

    ``grid`` is utils/matrix_grid.head_grid (None: along the line)."""
    if grid is None or not is_spread(block):
        return index, count
    number, places = grid.places(index, block.spread, block.spread_mirror,
                                 block.spread_blocks)[0]
    if places == 1 and block.effect_type == "fan":
        return 0, 2
    return number, places


def place(spread: str, mirror: bool, blocks: int, row: int, col: int,
          rows: int, cols: int) -> Tuple[int, int]:
    """(number, how many) of a cell for the effect.

    ``mirror`` makes both halves alike: top and bottom by rows, else left
    and right. ``blocks`` neighbours count as one."""
    if mirror and spread == "row":
        row, rows = min(row, rows - 1 - row), (rows + 1) // 2
    elif mirror and spread != "centre":     # which is alike on all sides
        col, cols = min(col, cols - 1 - col), (cols + 1) // 2
    if spread == "column":
        number, count = col, cols
    elif spread == "row":
        number, count = row, rows
    elif spread == "diagonal":
        number, count = row + col, rows + cols - 1
    else:
        # Rings; in half steps, as an even count has no middle cell.
        number = max(abs(2 * col - cols + 1), abs(2 * row - rows + 1)) // 2
        count = (max(cols, rows) - 1) // 2 + 1
    blocks = max(1, blocks)
    return number // blocks, -(-count // blocks)


def run_dimmer(block, ctx: DimmerContext, grid=None,
               segments: Optional[Sequence[Tuple[int, ...]]] = None
               ) -> DimmerResult:
    """The effect of ``block`` for one fixture; an unknown one is static.

    ``grid`` is the lane's (None: along the line), ``segments`` the DMX
    channel offsets of each segment of a segmented fixture."""
    effect = DIMMER_REGISTRY.get(block.effect_type, DIMMER_REGISTRY["static"])
    if grid is None or not is_spread(block):
        return effect(ctx)
    places = grid.places(ctx.fixture_index, block.spread, block.spread_mirror,
                         block.spread_blocks,
                         tuple(segments or ()) if ctx.is_segmented else None)
    levels = {p: _level(effect, block, ctx, grid.seed, p) for p in set(places)}
    if ctx.is_segmented:
        return DimmerResult(segment_intensities=[levels[p] for p in places])
    return DimmerResult(intensity_multiplier=levels[places[0]])


def _level(effect, block, ctx: DimmerContext, seed: str,
           where: Tuple[int, int]) -> float:
    number, count = where
    if block.effect_type == "fill":
        # Fills from the middle of its segments: here the places are the
        # segments, and by rings the middle is the first one. One more on
        # each side, or the outermost would light only for an instant.
        if block.spread == "centre":
            number, count = count - 1 + number, 2 * count - 1
        result = effect(replace(ctx, is_segmented=True,
                                num_segments=count + 2))
        return result.segment_intensities[number + 1]
    result = effect(replace(
        ctx, fixture_index=number, total_fixtures=count, num_segments=1,
        is_segmented=False, phase_offset_per_fixture=True,
        fixture_name=f"{seed} {number}"))
    if result.segment_intensities:
        return result.segment_intensities[0]
    return result.intensity_multiplier
