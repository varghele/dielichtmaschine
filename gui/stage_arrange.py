"""What is done with the selected lamps and elements of the plan without
dragging them: the arrow keys, typed places, align, spread, and copies at a
distance. Spreading is for lamps only.

Each of the functions is one undo step. ``put`` of gui/stage_move.py has the
rules for a lamp that gets another place: over a truss it hangs, away from
its truss it comes off. The arrow keys are the exception (``nudge``).
"""

from itertools import combinations
from math import hypot

from PyQt6.QtCore import QCoreApplication, QPointF
from PyQt6.QtGui import QTransform

from gui.stage_items import FixtureItem, StageElementItem
from gui.stage_move import (
    CATCH_M, Move, docking_at, dockings_at, dockings_for, hang_on, into,
    movers, numbered, on_truss, out_of, place_on, put, take_all)
from gui import truss_drawing
from gui.stage_undo import name_of
from config.models import Fixture
from utils.fixture_copies import add_copy, settle
from utils.fixture_library import get_definition
from utils.fixture_numbers import number_copies
from utils.matrix_grid import size_m
from utils.orientation import BAR_TYPES, plan_axes
from utils.stage_element_catalog import is_tower, is_truss
from utils.stage_layers import add_element_copy, layer_of_copy
from utils.truss_shape import shape_of

#: A lamp or bar without a known size, in metres.
LAMP_M, BAR_M = 0.3, 1.0


def in_order(view, lamps) -> list:
    """Items of lamps in the order of the project; the plan has none."""
    order = {id(lamp): n for n, lamp in enumerate(view.config.fixtures)}
    return sorted(lamps, key=lambda item: order.get(id(item.fixture), 0))


def _step(view, what, lamps, **more):
    return view.rig_undo.step(what, list(map(view.model_of, lamps)), **more)


def has_line(element) -> bool:
    """Whether an element is a truss lamps can be spread along: every one
    but a tower."""
    return is_truss(element.kind) and not is_tower(element.kind)


def _dot(a, b) -> float:
    return a.x() * b.x() + a.y() * b.y()


# -- keys and numbers --------------------------------------------------------

def nudge(view, x_m, y_m) -> None:
    """The arrow keys: move all that is selected by one distance, given in
    metres of the stage.

    Nothing hangs or comes off by it, so a lamp can pass a truss. A lamp
    that hangs goes the same distance along its truss, to the side that is
    nearer to the arrow, and stops at the end: around the joint of a corner,
    around a ring to its side in the direction of the arrow. On a tower it
    goes as the arrow says, up to the edge. Several on one truss keep their
    distances: they stop together."""
    move = Move(view, view.scene.selectedItems())
    way = QPointF(x_m, -y_m) * view.pixels_per_meter
    ways = dict.fromkeys(move.starts, way)
    hung = {}
    for lamp in move.lamps:
        truss = _truss_of(view, lamp)
        if truss is not None:
            hung.setdefault(truss, []).append(lamp)
    for truss, lamps in hung.items():
        pushed = shape_of(truss.element).pushed(
            [on_truss(truss, lamp.pos()) for lamp in lamps],
            *into(truss, way))
        ways.update((lamp, out_of(truss, *along))
                    for lamp, along in zip(lamps, pushed))
    things = [view.model_of(item) for item in move.starts
              if item.isSelected()]
    with view.rig_undo.step("move", things, run=(
            "keys", *sorted(map(id, things)))):
        for item, start in move.starts.items():
            item.setPos(start + ways[item])
        view.save_positions_to_config()
    if ways and all(way.isNull() for way in ways.values()):
        _say_along(view)


def _say_along(view) -> None:
    view.notice.emit(QCoreApplication.translate(
        "StageView", "Fixtures on a truss move along it, up to its end."))


def _truss_of(view, lamp):
    """The item of the truss a lamp hangs on, or None."""
    return next((item for item in view.stage_element_items if lamp.docked_to
                 and item.element.element_id == lamp.docked_to), None)


def set_place(view, items, axis: str, metres: float) -> None:
    """A number typed for X or Y of all these lamps and elements. The other
    axis stays, unless a truss catches the lamp. A lamp whose truss is among
    them goes along with that.

    A single lamp that hangs on a turned truss, a corner or a ring goes to
    the nearest point of the truss with that number, if there is one.
    Several would all go to the same point, so the rule of a drag is for
    them. Says so when a truss holds all of them where they are."""
    lamps = movers(view, items)
    x_px, y_px = view.meters_to_pixels(metres, metres)
    places = {lamp: QPointF(x_px, lamp.y()) if axis == "x"
              else QPointF(lamp.x(), y_px) for lamp in lamps}
    wanted = dict(places)
    if len(lamps) == 1 and isinstance(lamps[0], FixtureItem):
        point = _on_its_truss(view, lamps[0], axis, places[lamps[0]])
        if point is not None:
            places[lamps[0]] = point
    before = {lamp: lamp.pos() for lamp in lamps}
    with _step(view, "move", lamps,
               run=("place", axis, *sorted(
                   id(view.model_of(item)) for item in lamps))):
        put(view, places)

    def way(a, b):
        return (a - b).manhattanLength() / view.pixels_per_meter

    if all(isinstance(lamp, FixtureItem) and lamp.docked_to
           and way(lamp.pos(), before[lamp]) < 0.001 for lamp in lamps) \
            and any(way(wanted[lamp], before[lamp]) > 0.005
                    for lamp in lamps):
        _say_along(view)


def _on_its_truss(view, lamp, axis, place):
    """The point of the truss a lamp hangs on that has the X or Y of
    ``place``, of several the nearest one. A little beyond the side of a
    ring it is that side, as far as the ring catches lamps. None when there
    is none, and on a tower, where the lamp can go to ``place`` itself."""
    truss = _truss_of(view, lamp)
    if truss is None or is_tower(truss.element.kind):
        return None
    way = place - truss.pos()
    across, wanted = ((1.0, 0.0), way.x()) if axis == "x" else (
        (0.0, 1.0), way.y())
    ppm, shape = truss.ppm, shape_of(truss.element)
    points = [place_on(truss, *point) for point in shape.crossings(
        *into(truss, QPointF(*across) * ppm), wanted / ppm,
        shape.profile / 2 + CATCH_M)]
    return min(points, default=None, key=lambda point: hypot(
        point.x() - lamp.x(), point.y() - lamp.y()))


# -- align and spread --------------------------------------------------------

def _aligned(view, items, clicked, axis: str) -> dict:
    """All on the X or the Y of the lamp or element that was clicked, or of
    the truss that takes the clicked lamp along."""
    lamps = movers(view, items)
    if clicked not in lamps:
        clicked = _truss_of(view, clicked)
    return {lamp: QPointF(clicked.x(), lamp.y()) if axis == "x"
            else QPointF(lamp.x(), clicked.y()) for lamp in lamps}


def _apart(places) -> int:
    """How many different places these are, to 2 cm."""
    return len({(round(place.x()), round(place.y())) for place in places})


def _keeps_apart(view, lamps, places) -> bool:
    """Whether as many different places are left when the lamps get these,
    also after trusses have caught them."""
    ends = {lamp: places.get(lamp, lamp.pos()) if isinstance(
        lamp, StageElementItem) else lamp.pos() for lamp in lamps}
    elements = [item for item in places if isinstance(item, StageElementItem)]
    ends.update((lamp, docking.place) for lamp, docking
                in dockings_for(view, {
                    lamp: place for lamp, place in places.items()
                    if lamp not in elements}, elements).items())
    return _apart(ends.values()) >= _apart(lamp.pos() for lamp in lamps)


def align(view, items, clicked, axis: str) -> None:
    places = _aligned(view, items, clicked, axis)
    with _step(view, "align", places):
        put(view, places)


def align_entries(view, items, clicked, entry) -> None:
    """The entries of a menu to align lamps and elements. ``entry(text,
    act)`` adds one."""
    items = movers(view, items)
    if len(items) < 2:
        return
    for text, axis in (
            (QCoreApplication.translate("StageView", "Align in a row"), "y"),
            (QCoreApplication.translate("StageView", "Align in a column"),
             "x")):
        # Not when some would end up on each other: a row is no column.
        entry(text, lambda axis=axis: align(
            view, items, clicked, axis)).setEnabled(_keeps_apart(
                view, items, _aligned(view, items, clicked, axis)))


def _spread(view, lamps) -> dict:
    """Even distances between the two lamps that are farthest apart, which
    stay. What a lamp stands beside the line between them stays too. Nothing
    when all are in one place. Lamps that hang on one corner or ring are
    spread along it (``_spread_on``)."""
    truss = _truss_of(view, lamps[0])
    if truss is not None and truss.element.kind != "truss-straight" \
            and has_line(truss.element) \
            and len({lamp.docked_to for lamp in lamps}) == 1:
        return _spread_on(truss, lamps)
    places = {lamp: (lamp.x(), lamp.y()) for lamp in lamps}
    first, last = max(combinations(lamps, 2), key=lambda pair: hypot(
        places[pair[0]][0] - places[pair[1]][0],
        places[pair[0]][1] - places[pair[1]][1]))
    line = last.pos() - first.pos()
    length = hypot(line.x(), line.y())
    if not length:
        return {}
    line /= length
    along = {lamp: _dot(line, lamp.pos() - first.pos()) for lamp in lamps}
    lamps = sorted(lamps, key=along.get)
    step = length / (len(lamps) - 1)
    return {lamp: lamp.pos() + line * (n * step - along[lamp])
            for n, lamp in enumerate(lamps)}


def _spread_on(truss, lamps) -> dict:
    """Even distances along a corner or a ring between the first and the
    last lamp, which stay. A ring starts after its widest gap."""
    shape = shape_of(truss.element)
    along = {lamp: shape.along(*on_truss(truss, lamp.pos()))
             for lamp in lamps}
    lamps = sorted(lamps, key=along.get)
    first, length = along[lamps[0]], along[lamps[-1]] - along[lamps[0]]
    if shape.closed:
        gaps = [(along[lamp] - along[before]) % shape.length
                or (0.0 if n else shape.length) for n, (before, lamp)
                in enumerate(zip([lamps[-1], *lamps], lamps))]
        # To 1 mm, so that an even ring stays as it is.
        widest = max(range(len(gaps)), key=lambda n: (round(gaps[n], 3), -n))
        lamps = lamps[widest:] + lamps[:widest]
        first, length = along[lamps[0]], shape.length - gaps[widest]
    if length < 0.02:       # all in one place
        return {}
    step = length / (len(lamps) - 1)
    return {lamp: place_on(truss, *shape.at(first + n * step))
            for n, lamp in enumerate(lamps)}


def spread_evenly(view, lamps) -> None:
    with _step(view, "spread", lamps):
        put(view, _spread(view, lamps))


def trusses_for(view, lamps) -> list:
    """The trusses to spread lamps along: only the one that is
    meant when that is clear, because they hang on it or are all over it,
    else every one that catches lamps."""
    trusses = [item for item in view.stage_element_items
               if has_line(item.element) and item.element.element_id]
    catching = [item for item in trusses
                if item.isVisible() and not item.ghosted]
    held = {lamp.docked_to for lamp in lamps}
    for item in trusses:
        if held == {item.element.element_id} or (
                item in catching
                and held == {"", item.element.element_id}):
            return [item]
    if held == {""}:
        near = {docking.truss for docking in dockings_at(
            view, {lamp: lamp.pos() for lamp in lamps}, alone=True).values()}
        if len(near) == 1 and near <= set(catching):
            return list(near)
    return catching


def spread_along(view, truss, lamps) -> None:
    """Hang lamps on a truss, evenly over its length: half a gap at both
    ends, so that the distances go on over the joint to the next truss.
    They keep their order from left to right, on a truss that runs to the
    back from the back to the front. When all of them hang on it already,
    their order along it counts, on a corner over both arms.

    A ring has no end: one lamp is at its back, the others follow
    clockwise, all with the same gap. Those that hang on it keep their
    order around it.

    Lamps that hang there already and are not among them stay. When the row
    would lie on one of them, all of it goes aside by up to half a gap, to
    where most room is left without sticking out at the end."""
    lamps = in_order(view, lamps)
    others = [lamp for lamp in view.lamps_on(truss.element)
              if lamp not in lamps]
    shape = shape_of(truss.element)
    length, gap = shape.length, shape.length / len(lamps)
    # Below, places are counted along the truss from where the row starts.
    if shape.closed:
        start = shape.along(*into(truss, QPointF(0, -1e6)))
        forwards, line = True, QPointF(1, 0)
    else:
        line = place_on(truss, *shape.at(length)) \
            - place_on(truss, *shape.at(0))
        line /= hypot(line.x(), line.y())
        forwards = _to_the_right(line)
        if not forwards:
            line = -line
        start = 0.0 if forwards else length

    def along(place):
        """Along the metal for a place in the row, and the other way
        round."""
        return start + place if forwards else start - place

    def in_row(lamp):
        way = shape.along(*on_truss(truss, lamp.pos()))
        return (way - start) % length if shape.closed else along(way)

    def size(lamp, place):
        """What it takes up there: the truss may run another way."""
        return _length_along(lamp, out_of(
            truss, *shape.direction(along(place))) / truss.ppm)

    across = QPointF(-line.y(), line.x())
    if not _to_the_right(across):
        across = -across
    ranks = [{lamp: _dot(way, lamp.pos()) for lamp in lamps}
             for way in (line, across)]
    # In the direction they are spread over now, which is not that of the
    # truss when a row from the front goes to a truss at the side.
    rank = max(ranks, key=lambda r: round(max(r.values()) - min(r.values())))
    lamps.sort(key=lambda lamp: round(rank[lamp], 3))
    if shape.closed:
        # Half a gap earlier, so that the first one stays the first.
        hang = {lamp: (in_row(lamp) + gap / 2) % length for lamp in lamps
                if lamp.docked_to == truss.element.element_id}
        lamps.sort(key=lambda lamp: hang.get(lamp, length))
    elif all(lamp.docked_to == truss.element.element_id for lamp in lamps):
        lamps.sort(key=lambda lamp: round(in_row(lamp), 3))
    row = [(n + (0 if shape.closed else 0.5)) * gap
           for n in range(len(lamps))]
    sizes = [size(lamp, at) for at, lamp in zip(row, lamps)]
    there = [(at, size(lamp, at)) for lamp, at in
             ((lamp, in_row(lamp)) for lamp in others)]

    def apart(a, b):
        way = abs(a - b)
        return min(way % length, -way % length) if shape.closed else way

    def room(aside):
        """The smallest gap to the others, in metres."""
        return min((apart(at + aside, place) - (own + other) / 2
                    for at, own in zip(row, sizes)
                    for place, other in there), default=0.0)

    aside = 0.0
    if room(0.0) < -1e-6:
        steps = [n / 100 * gap for n in range(-50, 51)]
        steps = [step for step in steps if not step or shape.closed or all(
            own / 2 <= at + step <= length - own / 2
            for at, own in zip(row, sizes))]
        # Of equal ones the nearest, to the right before to the left.
        aside = max(steps, key=lambda step: (
            round(room(step), 4), -abs(step), step))
    left = room(aside)
    with _step(view, "spread", lamps):
        twice = take_all(view, numbered(view, {lamp: hang_on(
            truss, place_on(truss, *shape.at(along(at + aside))),
            lamp.z_height) for at, lamp in zip(row, lamps)}))
        view.apply_layer_visibility()
    needs = sum(sizes) + sum(other for _, other in there)
    text = ""
    if needs > length + 0.005:
        text = QCoreApplication.translate(
            "StageView", "Not enough room on {0}: {1} fixtures need "
            "{2:.1f} m, it has {3:g} m.").format(
                name_of(truss.element), len(row) + len(there), needs,
                round(length, 2))
    elif left < -1e-6:
        text = QCoreApplication.translate(
            "StageView", "Some fixtures on {0} overlap: others hang there "
            "already.").format(name_of(truss.element))
    view.say(text, twice)


def _to_the_right(way: QPointF) -> bool:
    """To the right on the plan, or straight down."""
    return way.x() > 1e-6 or (way.x() > -1e-6 and way.y() > 0)


def _length_along(lamp, line) -> float:
    """What a lamp takes up along a line, in metres: the same in every
    direction, only a bar takes up less across, and little when it is
    upright."""
    definition = get_definition(lamp.manufacturer, lamp.model)
    width = size_m(definition)[0] if definition is not None else 0.0
    if not width:
        width = BAR_M if lamp.fixture_type in BAR_TYPES else LAMP_M
    if lamp.fixture_type not in BAR_TYPES:
        return width
    x, y, _ = plan_axes(lamp.rotation_angle, lamp.pitch, lamp.roll)[0]
    return max(width * abs(x * line.x() + y * line.y()), min(width, 0.1))


# -- copies ------------------------------------------------------------------

def duplicate(view, items, count: int, x_m: float, y_m: float,
              with_lamps=True) -> list:
    """Copies of lamps and elements, each set ``x_m`` and ``y_m`` from the
    one before. Returns the new lamps and elements, without the lamps on a
    copied truss.

    The copy of a lamp that hangs does so too where it is over a truss, and
    the status bar says how many are not; the copy of one on the floor stays
    there. A copy is on the layer of its original. While a layer is active it
    may go on that one (``layer_of_copy``).

    A truss is copied with new lamps at the same places on it, or without
    any (``with_lamps``). Its copy has a layer of its own when it has one.
    While a layer is active, that one becomes the active one, as with every
    new truss, and all copies stay free until something else is selected."""
    items = movers(view, items)
    originals = [
        *(item.element for item in items
          if isinstance(item, StageElementItem)),
        *(item.fixture for item in in_order(view, [
            item for item in items if isinstance(item, FixtureItem)]))]
    carried = {id(element): [
        lamp.fixture for lamp in in_order(view, view.lamps_on(element))]
        if with_lamps else [] for element in originals
        if not isinstance(element, Fixture)}
    layers, active = len(view.config.stage_layers), view.active_layer
    off = 0     # copies of hung lamps that do not hang
    copies, lamps = [], []      # lamps: (copy, original), all of them
    with view.rig_undo.step("duplicate") as step:
        for n in range(1, count + 1):
            for original in originals:
                if id(original) in carried:
                    copy = add_element_copy(view.config, original, active)
                    for lamp in carried[id(original)]:
                        hung = add_copy(view.config, lamp)
                        hung.x += n * x_m
                        hung.y += n * y_m
                        hung.docked_to = copy.element_id
                        hung.layer = copy.layer
                        lamps.append((hung, lamp))
                else:
                    copy = add_copy(view.config, original)
                    lamps.append((copy, original))
                copy.x += n * x_m
                copy.y += n * y_m
                copies.append(copy)
                if id(original) in carried:
                    continue
                if copy.docked_to:
                    _hang_copy(view, copy)
                layer_of_copy(view.config, active, copy, original)
                off += bool(original.docked_to and not copy.docked_to)
        # One on the copy of its truss has a number only if its original has
        # one: it was not hung there by the user.
        loose = set(map(id, copies))
        number_copies(view.config, [
            (copy, original) for copy, original in lamps
            if id(copy) in loose or original.number is not None])
        settle(view.config)
        new_layers = view.config.stage_layers[layers:]
        if active and new_layers:
            view.active_layer = new_layers[-1].name
            step.active_layer = active, view.active_layer
        step.about, step.named = copies, originals
    if carried:
        view.free_for_now(copies, [hung for hung, _original in lamps])
    view.update_from_config()
    if new_layers:
        view.layers_changed.emit()
    (view.patch_changed if lamps else view.fixtures_changed).emit()
    view.select_models(copies)
    if off:
        view.notice.emit(came_off(off))
    return copies


def came_off(count: int) -> str:
    """What the app says about copies of hung lamps that do not hang."""
    return QCoreApplication.translate(
        "StageView", "Copies that hang on no truss: {0}").format(count)


def _hang_copy(view, lamp) -> None:
    """Beyond the end of the truss a copy is not pulled back to it: it would
    lie on the one before."""
    docking = docking_at(
        view, lamp, QPointF(*view.meters_to_pixels(lamp.x, lamp.y)),
        alone=False)
    if docking.truss is not None:
        lamp.x, lamp.y = view.pixels_to_meters(
            docking.place.x(), docking.place.y())
    for name, value in docking.changes.items():
        setattr(lamp, "z" if name == "z_height" else name, value)


def distance_for(view, items) -> tuple:
    """So far to the right, in metres, copies stand clear of the lamps and
    elements. When they would leave the stage there: as another row behind
    them, or in front of them. When there is no room anywhere, to the
    right."""
    lamps = [item for item in items if isinstance(item, FixtureItem)]
    if any(lamp.fixture_type in BAR_TYPES for lamp in lamps):
        room = 1.5
    elif lamps or any(is_truss(item.element.kind) for item in items):
        room = 1.0
    else:
        room = 0.5
    boxes = [_box(view, item) for item in items]
    left, front = (min(box[n] for box in boxes) for n in (0, 1))
    right, back = (max(box[n] for box in boxes) for n in (2, 3))
    x, y = round(right - left + room, 2), round(back - front + room, 2)
    half_width, half_depth = view.stage_width_m / 2, view.stage_depth_m / 2
    if right + x > half_width:
        if back + y <= half_depth:
            return 0.0, y
        if front - y >= -half_depth:
            return 0.0, -y
    return x, 0.0


def _box(view, item) -> tuple:
    """Left, front, right and back of an element as it is turned, in metres
    of the stage. A lamp is a point."""
    x, y = view.pixels_to_meters(item.x(), item.y())
    if isinstance(item, FixtureItem):
        return x, y, x, y
    box = QTransform().rotate(item.element.rotation).map(
        truss_drawing.outline(item.element, 1.0)).boundingRect()
    return x + box.left(), y - box.bottom(), x + box.right(), y - box.top()


# -- the menu ----------------------------------------------------------------

def add_entries(menu, view, lamps, clicked) -> dict:
    """The entries for the selected lamps in the menu of the plan. Returns
    {action: what it does}. ``clicked`` is the lamp under the mouse."""
    lamps, does = in_order(view, lamps), {}

    def entry(text, act, menu=menu):
        action = menu.addAction(text)
        does[action] = act
        return action

    align_entries(view, [*lamps, *view.selected_elements()], clicked, entry)
    if len(lamps) > 1:
        if len(lamps) > 2:
            entry(QCoreApplication.translate("StageView", "Spread evenly"),
                  lambda: spread_evenly(view, lamps)).setEnabled(
                      _apart(lamp.pos() for lamp in lamps) > 1
                      and _keeps_apart(view, lamps, _spread(view, lamps)))
        trusses = trusses_for(view, lamps)
        if len(trusses) == 1:
            entry(QCoreApplication.translate(
                "StageView", "Spread along {0}").format(_label(trusses[0])),
                lambda: spread_along(view, trusses[0], lamps))
        elif trusses:
            choice = menu.addMenu(QCoreApplication.translate(
                "StageView", "Spread along truss"))
            for truss in trusses:
                entry(_label(truss), lambda truss=truss: spread_along(
                    view, truss, lamps), choice)
        entry(QCoreApplication.translate("StageView", "Number fixtures"),
              lambda: view.number_fixtures(
                  [lamp.fixture for lamp in lamps]))
    if does:
        menu.addSeparator()
    return does


def _label(truss) -> str:
    return name_of(truss.element).replace("&", "&&")


def reachable(lamps) -> list:
    """Those that are neither hidden nor locked."""
    return [lamp for lamp in lamps if isinstance(lamp, FixtureItem)
            and lamp.isVisible() and not lamp.ghosted]
