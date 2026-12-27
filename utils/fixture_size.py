"""How large a lamp is seen from above, in metres.

The body is the box of the 3D view (``fixture_library.body_m``), turned by the
same matrix and looked at from above. So a bar on a truss is as long as its
file says, a slanted one shorter, and an upright one only as large as its
foot.
"""

from functools import lru_cache
from math import atan2, cos, degrees, hypot, radians, sin
from typing import NamedTuple, Tuple

from utils.fixture_library import body_m, get_definition
from utils.orientation import BAR_TYPES, plan_axes, plan_symbol_angle

#: Width, height and depth when the file does not say, or says 0.
BAR_BODY_M = (1.0, 0.1, 0.1)
LAMP_BODY_M = (0.3, 0.3, 0.2)


class Footprint(NamedTuple):
    """A lamp from above. ``angle`` is that of its symbol (clockwise, see
    ``plan_symbol_angle``; a slanted bar lies along its body), ``across`` and
    ``deep`` are its sizes along the turned symbol and across it, ``cells`` how
    many pixels are seen beside each other in both directions."""
    angle: float
    across: float
    deep: float
    cells: Tuple[int, int]


def body_of(definition, kind: str) -> tuple:
    """Width, height and depth, with something sensible for what is not in
    the file."""
    usual = BAR_BODY_M if kind in BAR_TYPES else LAMP_BODY_M
    try:
        width, height, depth = body_m(definition) or (0.0, 0.0, 0.0)
    except ValueError:
        width = height = depth = 0.0
    if width <= 0 or height <= 0:
        # One of the two alone does not say which way the body is long.
        width, height = usual[:2]
    return width, height, depth if depth > 0 else usual[2]


@lru_cache(maxsize=4096)
def _seen(body, layout, kind, yaw, pitch, roll) -> Footprint:
    bar = kind in BAR_TYPES
    angle = plan_symbol_angle(yaw, pitch, roll, bar=bar)
    axes = plan_axes(yaw, pitch, roll)
    # Of a moving head the height runs along the axis of its base.
    width, height, depth = body
    sizes = (width, depth, height) if kind == "MH" else body
    if bar:
        # The body may be long along local Y. Leaned and tilted at once its
        # long side is then neither along the symbol nor across it.
        x, y = max(((axis[0] * size, axis[1] * size)
                    for axis, size in zip(axes, sizes)),
                   key=lambda side: round(hypot(*side), 6))
        aside = degrees(atan2(y, x)) - angle
        angle += (aside + 45.0) % 90.0 - 45.0
    turn = radians(angle)
    ways = (cos(turn), sin(turn)), (-sin(turn), cos(turn))
    shares = [[abs(axis[0] * x + axis[1] * y) for axis in axes]
              for x, y in ways]
    across, deep = (sum(share * size for share, size in zip(row, sizes))
                    for row in shares)
    cells = tuple(max([1] + [count for count, share in zip(layout, row)
                             if share > 0.5]) for row in shares)
    return Footprint(angle, float(across), float(deep), cells)


def footprint(lamp, yaw: float, pitch: float, roll: float) -> Footprint:
    """A lamp with these angles from above."""
    definition = get_definition(lamp.manufacturer, lamp.model)
    return _seen(body_of(definition, lamp.type),
                 definition.layout if definition is not None else (1, 1),
                 lamp.type, yaw, pitch, roll)
