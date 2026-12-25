"""Places for what is new on the stage, so that it does not lie in one pile.

New lamps stand in a row at the front edge of the stage, a new stage element
stands beside the last one. Only what is new gets a place here: nothing that
is in the project already is ever moved. Everything is in metres of the stage
(centre 0/0, the front is negative y).
"""

from math import ceil, cos, floor, radians, sin

from config.models import primary_group
from utils.orientation import BAR_TYPES, plan_symbol_angle

#: The distance of the first row to the front edge, and of all of them to
#: the sides and the back.
EDGE_M = 0.5
#: Half of the symbol of a lamp and of a bar on the plan.
LAMP_M, BAR_M = 0.3, 0.6
#: The distance between two rows of lamps, and between the lamps of a row.
ROW_M = 1.0
#: Two lamps closer than this cannot be told apart.
APART_M = 0.2
#: The gap between two stage elements.
GAP_M = 0.5

_EPS = 1e-6


def _half_size(config, lamp) -> tuple:
    """Half the width and depth of the symbol of a lamp."""
    if lamp.type not in BAR_TYPES:
        return LAMP_M, LAMP_M
    _, yaw, pitch, roll = lamp.get_effective_orientation(
        primary_group(config, lamp))
    angle = radians(plan_symbol_angle(yaw, pitch, roll, bar=True))
    across, along = abs(cos(angle)), abs(sin(angle))
    return (BAR_M * across + LAMP_M * along,
            BAR_M * along + LAMP_M * across)


def place_new_lamps(config, lamps) -> None:
    """Give new lamps places in a free row at the front edge, in their
    order, centred and evenly spaced, with a further row behind it when one
    is full. When there is no row left for all of them together, they fill
    the free places between the lamps that are there. The new ones may be in
    ``config.fixtures`` already or not."""
    lamps = list(lamps)
    if not lamps:
        return
    new = set(map(id, lamps))
    taken = [(lamp.x, lamp.y, *_half_size(config, lamp))
             for lamp in config.fixtures if id(lamp) not in new]
    sizes = [_half_size(config, lamp) for lamp in lamps]
    half = max(w for w, _ in sizes), max(d for _, d in sizes)
    places = _rows(float(config.stage_width), float(config.stage_height),
                   half, taken, len(lamps))
    for lamp, (x, y) in zip(lamps, places):
        lamp.x, lamp.y = x, y


def _rows(width, depth, half, taken, count) -> list:
    half_w, half_d = half
    # First with room between them, then side by side; when the stage is
    # too small for that they may overlap, but none lies on another. At each
    # distance the set stays together if it can.
    for x_step, y_step, overlap in (
            (ceil(4 * half_w + 0.6 - _EPS) / 2,
             ceil(4 * half_d + 0.6 - _EPS) / 2, False),
            (2 * half_w + 0.05, 2 * half_d + 0.05, False),
            (0.5, 0.5, True), (0.25, 0.25, True)):
        columns, rows = _grid(width, depth, x_step, y_step)
        box = (0.0, 0.0) if overlap else half
        blocked = [
            (x, y, max(APART_M, 0.0 if overlap else w + box[0]),
             max(APART_M, 0.0 if overlap else d + box[1]))
            for x, y, w, d in taken]
        for fill in (_fill, _fill_gaps):
            places = fill(columns, rows, x_step, blocked, count)
            if places is not None:
                return places
    # More lamps than places: the free ones, then the stage again from the
    # front.
    everywhere = [(x, y) for y in rows for x in _columns(columns, x_step)]
    everywhere.sort(key=lambda place: any(
        abs(place[0] - x) < gap_x - _EPS and abs(place[1] - y) < gap_y - _EPS
        for x, y, gap_x, gap_y in blocked))
    return [everywhere[n % len(everywhere)] for n in range(count)]


def _columns(count, step) -> list:
    """The x of a centred row."""
    return [round((n - (count - 1) / 2) * step, 4) for n in range(count)]


def _grid(width, depth, x_step, y_step) -> tuple:
    """How many lamps fit in a row, and the y of every row from the front."""
    columns = floor(max(0.0, width - 2 * EDGE_M) / x_step + _EPS) + 1
    front = min(0.0, EDGE_M - depth / 2)
    rows = floor(max(0.0, depth - 2 * EDGE_M) / y_step + _EPS) + 1
    return columns, [round(front + n * y_step, 4) for n in range(rows)]


def _fill(columns, rows, step, taken, count):
    """The places of ``count`` lamps, None when there are not enough. A row
    that is used in part takes a set that fits beside what is there."""
    places, reach = [], (columns - 1) / 2 * step
    for y in rows:
        near = [(x, gap) for x, other_y, gap, gap_y in taken
                if abs(other_y - y) < gap_y - _EPS]
        n = min(columns, count - len(places))
        spread = [(i - (n - 1) / 2) * step for i in range(n)]
        # The middle first, then more and more to the right and left.
        aside = floor((reach - spread[-1]) / (step / 2) + _EPS)
        for shift in sorted(range(-aside, aside + 1),
                            key=lambda s: (abs(s), -s)):
            row = [x + shift * step / 2 for x in spread]
            if not any(abs(x - other) < gap - _EPS
                       for x in row for other, gap in near):
                places += [(round(x, 4), y) for x in row]
                break
        if len(places) == count:
            return places
    return None


def _fill_gaps(columns, rows, step, taken, count):
    """The places of ``count`` lamps in what is free of each row, None when
    there are not enough. A row need not be free as a whole."""
    places = []
    for y in rows:
        near = [(x, gap) for x, other_y, gap, gap_y in taken
                if abs(other_y - y) < gap_y - _EPS]
        # On the usual places or between them, where more are free.
        free = max(([x for x in _columns(n, step)
                     if not any(abs(x - other) < gap - _EPS
                                for other, gap in near)]
                    for n in (columns, columns - 1)), key=len)
        n = min(len(free), count - len(places))
        if n:
            # Close together, then near the middle.
            row = min((free[i:i + n] for i in range(len(free) - n + 1)),
                      key=lambda xs: (round(xs[-1] - xs[0], 4),
                                      abs(xs[0] + xs[-1])))
            places += [(x, y) for x in row]
        if len(places) == count:
            return places
    return None


def is_new_place(config, lamp) -> bool:
    """Whether a lamp still stands where the program put it: in the rows of
    ``place_new_lamps`` or, in older projects, in the middle; on the floor
    and on no truss."""
    if lamp.docked_to or (lamp.z and not lamp.z_uses_group_default):
        return False
    if (lamp.x, lamp.y) == (0.0, 0.0):
        return True
    row = (lamp.y - min(0.0, EDGE_M - config.stage_height / 2)) / ROW_M
    column = lamp.x / (ROW_M / 4)       # a bar among bars: 0.75 m
    return row > -_EPS and all(
        abs(n - round(n)) < 1e-3 for n in (row, column))


def beside_last(config, width: float, depth: float) -> tuple:
    """The place of a new stage element: beside the last one, on the stage
    if there is room, and not on another one. The first is in the middle."""
    boxes = []
    for element in config.stage_elements or []:
        angle = radians(element.rotation)
        across, along = abs(cos(angle)), abs(sin(angle))
        boxes.append((
            element.x, element.y,
            (element.width * across + element.depth * along) / 2,
            (element.width * along + element.depth * across) / 2))
    if not boxes:
        return 0.0, 0.0
    half_w, half_d = width / 2, depth / 2
    grid = config.grid_size if config.grid_size > 0 else 0.5

    def free(x, y):
        return not any(abs(x - bx) < half_w + bw - _EPS
                       and abs(y - by) < half_d + bd - _EPS
                       for bx, by, bw, bd in boxes)

    def inside(x, y):
        return (abs(x) + half_w <= config.stage_width / 2 + _EPS
                and abs(y) + half_d <= config.stage_height / 2 + _EPS)

    def step(metres):
        return ceil((metres + GAP_M) / grid - _EPS) * grid

    for x, y, w, d in reversed(boxes):
        right, back = step(w + half_w), step(d + half_d)
        for place in ((x + right, y), (x - right, y),
                      (x, y + back), (x, y - back)):
            if inside(*place) and free(*place):
                return tuple(round(value, 4) for value in place)
    x, y, w, _ = boxes[-1]
    x += step(w + half_w)
    while not free(x, y):
        x += grid
    return round(x, 4), y
