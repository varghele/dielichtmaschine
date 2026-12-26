"""Places for what is new on the stage, so that it does not lie in one pile.

New lamps stand in a row at the front edge of the stage, a copy made on the
Fixtures tab beside its original, a new stage element beside the last one.
Only what is new gets a place here: nothing that is in the project already is
ever moved. Everything is in metres of the stage (centre 0/0, the front is
negative y).
"""

from math import ceil, cos, floor, hypot, radians, sin

from config.models import primary_group
from utils.fixture_numbers import turned
from utils.orientation import BAR_TYPES, plan_symbol_angle
from utils.stage_element_catalog import is_tower, is_truss
from utils.truss_shape import shape_of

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


def stacks_of(places) -> list:
    """The lamps in one place, by their number in ``places``, each stack from
    the top down: [[3, 0], [1], [2]] for places (x, y, z). One place is
    closer than APART_M both ways to the top lamp, and of equal heights the
    later lamp is above: the rule of the plan (StageView.find_stacks)."""
    stacks = []
    for n in sorted(range(len(places)), reverse=True,
                    key=lambda n: (places[n][2], n)):
        x, y, _z = places[n]
        for stack in stacks:
            top = places[stack[0]]
            if abs(top[0] - x) < APART_M - _EPS \
                    and abs(top[1] - y) < APART_M - _EPS:
                stack.append(n)
                break
        else:
            stacks.append([n])
    return stacks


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


# -- copies ------------------------------------------------------------------

#: Copies go this far aside, or as many times as it takes, when the grid of
#: the project is no use for that.
STEP_M = 0.5
#: So far the symbols of two lamps may overlap: half a metre is far enough.
TOUCH_M = 0.1


def place_copies(config, pairs) -> None:
    """Give new copies, [(copy, original)], places beside their originals:
    one step of the grid to the right, or else to the left, behind or in
    front, or as many steps as it takes. All go the same way if they can, so
    a row stays a row. The copy of a lamp that hangs goes along the truss, on
    a tower down or up. When there is no room on it, it comes off and stands
    beside. None lies on another lamp."""
    trusses = {element.element_id: element
               for element in config.stage_elements or []
               if element.element_id and is_truss(element.kind)}
    new = {id(copy) for copy, _original in pairs}
    taken = [lamp for lamp in config.fixtures if id(lamp) not in new]
    loose, hung = [], {}
    for copy, original in pairs:
        copy.x, copy.y = original.x, original.y
        if copy.docked_to in trusses:
            hung.setdefault(copy.docked_to, []).append(copy)
        else:
            copy.docked_to = ""
            loose.append(copy)
    for key, copies in hung.items():
        truss = trusses[key]
        spread = _up_and_down if is_tower(truss.kind) else _along
        off = spread(config, truss, copies, taken)
        for copy in off:
            copy.docked_to = ""
            if copy.layer == truss.layer:
                copy.layer = ""
        loose += off
        taken += _without(copies, off)
    place_new_lamps(config, _aside(config, loose, taken))


def _without(lamps, others) -> list:
    """Two lamps can be equal, so they are told apart by what they are."""
    gone = set(map(id, others))
    return [lamp for lamp in lamps if id(lamp) not in gone]


def _ways(config, reach: float) -> list:
    """[(distances, whether the lamps may overlap)] to look for room at, up
    to ``reach`` metres."""
    grid = config.grid_size
    step = grid if 0.1 <= grid <= 2 else STEP_M
    return [([n * way for n in range(1, int(reach / way + _EPS) + 1)], tight)
            for way, tight in ((step, False), (min(step, STEP_M / 2), True))]


def _put(config, copies, ways, place_of, taken) -> list:
    """Move copies to the first free place: all of them by the same way, or
    else each by its own. ``place_of(copy, shift)`` is a place on the plan,
    with its height where that counts, or None. ``taken`` are the lamps not
    to lie on. Returns the copies that found no place."""
    half_sizes, there = {}, {}      # there: by squares of 2 BAR_M

    def half_size(lamp):
        if id(lamp) not in half_sizes:
            half_sizes[id(lamp)] = (*_half_size(config, lamp), LAMP_M)
        return half_sizes[id(lamp)]

    def square(place):
        return floor(place[0] / (2 * BAR_M)), floor(place[1] / (2 * BAR_M))

    def lay(lamp, place):
        there.setdefault(square(place), []).append((place, half_size(lamp)))

    def free(copy, place, tight):
        half, (column, row) = half_size(copy), square(place)
        for other, other_half in (
                known for n in range(9) for known in
                there.get((column + n % 3 - 1, row + n // 3 - 1), ())):
            if _too_near([abs(a - b) for a, b in zip(place, other)],
                         half, other_half, tight):
                return False
        return True

    left = list(copies)
    if not left:
        return left
    dimensions = len(place_of(left[0], 0.0))
    for lamp in taken:
        lay(lamp, _place(config, lamp)[:dimensions])
    for alone in (False, True):
        for shifts, tight in ways:
            for some in [[copy] for copy in left] if alone else [left]:
                for shift in shifts:
                    places = [place_of(copy, shift) for copy in some]
                    if None in places or not all(
                            free(copy, place, tight)
                            for copy, place in zip(some, places)) \
                            or not _apart(places):
                        continue
                    left = _without(left, some)
                    for copy, place in zip(some, places):
                        lay(copy, place)
                        copy.x, copy.y = place[:2]
                        if len(place) == 3:
                            copy.z = place[2]
                            copy.z_uses_group_default = False
                    break
            if not left:
                return left
    return left


def _too_near(away, half, other_half, tight) -> bool:
    """Whether two lamps so far apart in each direction, with these halves
    of their symbols, are too near to each other. ``tight``: they may
    overlap, but still have to be told apart."""
    if tight:
        return hypot(*away) < APART_M - _EPS
    if max(*half, *other_half) <= LAMP_M:       # no bars
        return hypot(*away) < 2 * LAMP_M - TOUCH_M - 1e-3   # they are rounded
    return all(way < a + b - TOUCH_M - _EPS
               for way, a, b in zip(away, half, other_half))


def _place(config, lamp) -> tuple:
    return lamp.x, lamp.y, lamp.get_effective_z(primary_group(config, lamp))


def _apart(places) -> bool:
    """Whether none of the places is on another one."""
    return not any(hypot(*(a - b for a, b in zip(one, other)))
                   < APART_M - _EPS
                   for n, one in enumerate(places) for other in places[:n])


def _aside(config, copies, taken) -> list:
    """On the floor, or in the air. A lamp beside the stage may have its copy
    there too."""
    width, depth = config.stage_width, config.stage_height
    was = {id(copy): (copy.x, copy.y) for copy in copies}

    def place_of(copy, shift):
        way, (across, back) = shift or (0.0, (0, 0))
        x, y = was[id(copy)]
        place = round(x + way * across, 4), round(y + way * back, 4)
        if any(abs(now) > max(size / 2, abs(old)) + _EPS for now, old, size
               in zip(place, (x, y), (width, depth))):
            return None
        return place

    sides = (1, 0), (-1, 0), (0, 1), (0, -1)
    return _put(config, copies, [
        ([(way, side) for way in ways for side in sides], tight)
        for ways, tight in _ways(config, max(width, depth))],
        place_of, taken)


def _along(config, truss, copies, taken) -> list:
    """Along the metal of a truss, first to the right as seen on the plan."""
    shape = shape_of(truss)
    was = {id(copy): shape.along(*turned(
        copy.x - truss.x, truss.y - copy.y, -truss.rotation))
        for copy in copies}
    right, down = turned(*shape.direction(was[id(copies[0])]), truss.rotation)
    side = 1 if right > 1e-6 or right > -1e-6 and down > 0 else -1

    def place_of(copy, shift):
        way = was[id(copy)] + shift
        if not shape.closed and not -_EPS <= way <= shape.length + _EPS:
            return None
        right, down = turned(*shape.at(way), truss.rotation)
        return round(truss.x + right, 4), round(truss.y - down, 4)

    return _put(config, copies, [
        ([way * to for way in ways for to in (side, -side)], tight)
        for ways, tight in _ways(config, shape.length)], place_of, taken)


def _up_and_down(config, truss, copies, taken) -> list:
    """On a tower, first below."""
    was = {id(copy): _place(config, copy) for copy in copies}

    def place_of(copy, shift):
        x, y, z = was[id(copy)]
        if not -_EPS <= z + shift <= truss.z_height + _EPS:
            return None
        return x, y, round(z + shift, 4)

    return _put(config, copies, [
        ([way * to for way in ways for to in (-1, 1)], tight)
        for ways, tight in _ways(config, truss.z_height)], place_of,
        [lamp for lamp in taken if lamp.docked_to == truss.element_id])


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
