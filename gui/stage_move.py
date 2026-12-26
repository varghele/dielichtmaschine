"""Moving things on the plan of the Stage tab, and which truss catches a lamp.

``Move`` takes a set of lamps, marks and elements by one common distance.
``docking_at`` says what would become of a lamp at a place. The plan shows
its answer while the lamp is on its way and the release writes the same one
(``Move.show`` and ``Move.drop``), so both cannot differ.

``put`` gives lamps places without the mouse, by the same rules.
"""

from math import cos, radians, sin
from typing import NamedTuple

from PyQt6.QtCore import QCoreApplication, QPointF

from config.models import Fixture, primary_group
from gui.stage_items import FixtureItem, StageElementItem
from gui.fixture_numbering import double_note
from gui.stage_undo import name_of
from utils.fixture_numbers import all_numbered, free_numbers, order_on
from utils.stage_element_catalog import height_on, is_tower, is_truss
from utils.truss_shape import shape_of

#: How far beside its metal a truss still catches a lamp.
CATCH_M = 0.3


class Docking(NamedTuple):
    """What becomes of a lamp that is let go."""
    place: QPointF          # where it goes, in the scene
    truss: object = None    # the item of the truss that catches it
    hangs_on: object = None     # the element it hangs on afterwards
    changes: dict = {}      # what is written into its item: name, value


def into(truss_item, way: QPointF) -> tuple:
    """A way in the scene as (x, y) in metres of a truss before it is turned:
    the frame of utils/truss_shape.py."""
    angle = radians(-truss_item.element.rotation)
    x, y = way.x() / truss_item.ppm, way.y() / truss_item.ppm
    return x * cos(angle) - y * sin(angle), x * sin(angle) + y * cos(angle)


def out_of(truss_item, x: float, y: float) -> QPointF:
    """``into`` backwards."""
    angle = radians(truss_item.element.rotation)
    return QPointF(x * cos(angle) - y * sin(angle),
                   x * sin(angle) + y * cos(angle)) * truss_item.ppm


def on_truss(truss_item, place) -> tuple:
    """A place of the scene in metres of a truss, from its middle."""
    # The item turns in paint(), its own transform does not know of it.
    return into(truss_item, place - truss_item.pos())


def place_on(truss_item, x: float, y: float) -> QPointF:
    """``on_truss`` backwards."""
    return truss_item.pos() + out_of(truss_item, x, y)


def nearest_metal(truss_item, place) -> QPointF:
    """Where a lamp hangs that is let go at ``place``: the nearest place of
    the line, the arms or the ring, on a tower of its square."""
    return place_on(truss_item, *shape_of(truss_item.element).nearest(
        *on_truss(truss_item, place)))


def trusses_at(view, place, alone=True) -> list:
    """The items of the trusses that have a place on their metal, or beside
    it by no more than CATCH_M. ``alone`` is False for one of several lamps:
    pulled back to the end of a truss, or to the edge of a tower, they would
    lie on each other there, so beyond it they are not at it."""
    found = []
    for item in view.stage_element_items:
        element = item.element
        if is_truss(element.kind) and element.element_id \
                and shape_of(element).reaches(
                    *on_truss(item, place), CATCH_M,
                    CATCH_M if alone else 0.01):
            found.append(item)
    return found


def hang_on(truss, place, z_m) -> Docking:
    """A lamp that hangs on ``truss`` at ``place`` takes its layer and its
    height. On a tower it keeps its own, ``z_m``, between the floor and the
    top."""
    element = truss.element
    return Docking(place, truss, element, {
        "docked_to": element.element_id, "layer": element.layer,
        "z_height": height_on(element, z_m),
        "z_uses_group_default": False})


def _height_of(view, lamp) -> float:
    """Of an item, or of a new copy that has none yet."""
    if isinstance(lamp, Fixture):
        return lamp.get_effective_z(primary_group(view.config, lamp))
    return lamp.z_height


def docking_at(view, lamp, place, pass_trusses=False, but=(),
               alone=True) -> Docking:
    """Which truss catches the item ``lamp`` when it is let go at
    ``place``, and what that changes.

    The one whose metal is nearest does. When it is over the metal of
    several, the tower it hangs on, then a truss before the tower it lies
    on, then the one with the nearest line, then the one it hangs on, then
    the one drawn on top. A hidden or locked truss catches nothing, so while
    a layer is active only its own trusses do; a lamp that hangs on
    such a truss and stays over it keeps hanging. ``pass_trusses`` (Alt)
    lets the lamp pass all of them, and also takes it off. ``but``: these
    trusses do not count. ``alone``: see ``trusses_at``.

    A lamp that is caught takes the layer and the height of the truss (see
    ``hang_on``) and goes to the nearest place of its metal. A lamp that
    comes off gives back the layer of its truss, if it still has that one;
    place and height stay."""
    held_by = lamp.docked_to
    trusses = [] if pass_trusses else [
        item for item in trusses_at(view, place, alone) if item not in but]
    catching = [item for item in reversed(trusses)
                if item.isVisible() and not item.ghosted]
    if catching:

        def rank(item):
            shape, at = shape_of(item.element), on_truss(item, place)
            held = item.element.element_id == held_by
            tower = is_tower(item.element.kind)
            return (round(shape.beside(*at), 2),
                    0 if tower and held else 2 if tower else 1,
                    round(shape.off(*at), 2), not held)
        truss = min(catching, key=rank)
        return hang_on(truss, nearest_metal(truss, place),
                       _height_of(view, lamp))
    if not held_by:
        return Docking(place)
    for item in trusses:
        if item.element.element_id == held_by:
            return Docking(place, hangs_on=item.element)
    changes = {"docked_to": ""}
    truss = view.get_stage_element(held_by)
    if truss is not None and lamp.layer == truss.layer:
        changes["layer"] = ""
    return Docking(place, changes=changes)


def dockings_at(view, places: dict, pass_trusses=False, but=(),
                alone=None) -> dict:
    """``docking_at`` for lamps that go to ``places`` ({item: place})
    together: {item: docking}.

    A row does not end half on a truss and half on a tower it lies on: when
    the truss catches one of them, it also catches those that are at hand
    for it, but nearer to a tower. A lamp that hangs on that tower stays
    there."""
    if alone is None:
        alone = len(places) == 1
    dockings = {lamp: docking_at(view, lamp, place, pass_trusses, but, alone)
                for lamp, place in places.items()}
    caught = {docking.truss for docking in dockings.values()
              if docking.truss is not None}
    towers = {item for item in caught if is_tower(item.element.kind)}
    if not towers or towers == caught:
        return dockings
    for lamp, docking in dockings.items():
        if docking.truss in towers \
                and docking.truss.element.element_id != lamp.docked_to:
            other = docking_at(view, lamp, places[lamp], False, {
                item for item in view.stage_element_items
                if item not in caught or item in towers}, alone)
            if other.truss is not None:
                dockings[lamp] = other
    return dockings


def numbered(view, dockings: dict) -> dict:
    """``dockings``, and with them the number of each lamp that is hung to
    lamps with numbers, or is the first there: the next free one, a row from
    left to right. A lamp that has a number keeps it."""
    hung = {}
    for lamp, docking in dockings.items():
        truss = docking.changes.get("docked_to")
        if truss and truss != lamp.docked_to and lamp.number is None:
            hung.setdefault(truss, []).append(lamp)
    for truss, lamps in hung.items():
        new = set(lamps)
        there = [lamp.number for lamp in view.fixtures.values()
                 if lamp not in new and (
                     dockings[lamp].changes.get("docked_to", lamp.docked_to)
                     if lamp in dockings else lamp.docked_to) == truss]
        if not all_numbered(there):
            continue

        def order(lamp):
            docking = dockings[lamp]
            return order_on(docking.hangs_on, *view.pixels_to_meters(
                docking.place.x(), docking.place.y()),
                docking.changes["z_height"])
        lamps.sort(key=order)
        for lamp, number in zip(lamps, free_numbers(there)):
            dockings[lamp] = dockings[lamp]._replace(
                changes={**dockings[lamp].changes, "number": number})
    return dockings


def take_all(view, dockings: dict) -> str:
    """The items of lamps become what their dockings say. Returns what to
    tell the user, "" for nothing: two equal numbers on one truss."""
    hung = [lamp for lamp, docking in dockings.items()
            if docking.changes.get("docked_to", "")
            not in ("", lamp.docked_to) and lamp.number is not None]
    for lamp, docking in dockings.items():
        take(lamp, docking)
    view.save_positions_to_config()
    return double_note(view.config, [lamp.fixture for lamp in hung])


def take(lamp, docking) -> None:
    """The item of a lamp becomes what ``docking`` says."""
    lamp.setPos(docking.place)
    for name, value in docking.changes.items():
        setattr(lamp, name, value)
    lamp.update()       # its text, also when it did not move


def movers(view, items) -> list:
    """Of these items those that move by themselves: lamps and elements. A
    lamp on a truss that is among them goes along with it, and must not be
    moved a second time."""
    held = {item.element.element_id for item in items
            if isinstance(item, StageElementItem)} - {""}
    return [item for item in items if isinstance(item, StageElementItem)
            or isinstance(item, FixtureItem) and item.docked_to not in held]


def dockings_for(view, places: dict, but=()) -> dict:
    """{lamp: docking} for lamps that get new places ({item: place in the
    scene}), without the trusses ``but``. They hang or come off as after a
    drag to there, all of them as soon as one of them moves: a row does not
    end up half on a truss and half on the floor below it. A lamp that
    neither moves nor changes its truss is left out."""
    moving = {lamp for lamp, place in places.items()
              if (place - lamp.pos()).manhattanLength() > 1e-6}
    if not moving:
        return {}
    dockings = dockings_at(view, places, but=but)
    return {lamp: docking for lamp, docking in dockings.items()
            if lamp in moving or docking.changes.get(
                "docked_to", lamp.docked_to) != lamp.docked_to}


def put(view, places: dict) -> None:
    """Give lamps and elements (``movers``) new places. Lamps: see
    ``dockings_for``. A truss takes its lamps along, and as in a drag it
    does not catch those that move with it. Says what hangs anew."""
    elements = [item for item in places if isinstance(item, StageElementItem)]
    for item in elements:
        way = places[item] - item.pos()
        for thing in (item, *view.lamps_on(item.element)):
            thing.setPos(thing.pos() + way)
    dockings = numbered(view, dockings_for(view, {
        lamp: place for lamp, place in places.items()
        if lamp not in elements}, elements))
    text = note({lamp: docking for lamp, docking in dockings.items()
                 if docking.changes.get("docked_to", "")
                 not in ("", lamp.docked_to)})
    if dockings:
        twice = take_all(view, dockings)
        view.apply_layer_visibility()
        view.say(text, twice)
    elif elements:
        view.save_positions_to_config()


def note(dockings: dict) -> str:
    """What of {lamp: docking} hangs where, for the status bar."""
    hung = {}
    for lamp, docking in dockings.items():
        if docking.hangs_on is not None:
            where = (docking.hangs_on.element_id, name_of(docking.hangs_on),
                     docking.changes.get("z_height", lamp.z_height))
            hung[where] = hung.get(where, 0) + 1
    if len(dockings) == 1:
        text = QCoreApplication.translate(
            "StageView", "Hangs on {1} at {2:g} m")
    else:
        text = QCoreApplication.translate(
            "StageView", "{0} hang on {1} at {2:g} m")
    return " · ".join(text.format(count, name, height)
                      for (_, name, height), count in hung.items())


class Move:
    """Items of the plan on their way, all by the same distance.

    Locked and hidden ones do not come along. A truss takes the lamps that
    hang on it along, each once, also when they are selected too; they stay
    on it, whatever they pass. Every other lamp is looked at for docking,
    but not for a truss that moves with it: they keep their places to each
    other."""

    def __init__(self, view, items):
        items = [item for item in dict.fromkeys(items)
                 if item.isVisible() and not item.out_of_reach]
        self.view = view
        self.trusses = [item for item in items
                        if isinstance(item, StageElementItem)]
        carried = [lamp for item in self.trusses
                   for lamp in view.lamps_on(item.element)]
        #: Every item with its place before.
        self.starts = {item: item.pos() for item in (*items, *carried)}
        carried = set(carried)
        self.lamps = [item for item in items
                      if isinstance(item, FixtureItem) and item not in carried]
        self.way, self.pass_trusses = QPointF(), False
        #: Whether they have left their places, even if they are back.
        self.moved = False
        self.dockings = {}

    def show(self, way: QPointF, pass_trusses=False) -> None:
        """Put them ``way`` (in the scene) from where they were, lamps that
        will hang on the metal of their truss, and light that truss up."""
        if (way, pass_trusses) == (self.way, self.pass_trusses):
            return
        self.way, self.pass_trusses = way, pass_trusses
        self.moved = self.moved or not way.isNull()
        if not self.moved:
            return
        self.dockings = numbered(self.view, dockings_at(
            self.view, {lamp: self.starts[lamp] + way for lamp in self.lamps},
            pass_trusses, self.trusses))
        for item, start in self.starts.items():
            docking = self.dockings.get(item)
            item.setPos(docking.place if docking else start + way)
            if docking:
                item.set_preview(docking.changes)
        self._light(docking.truss for docking in self.dockings.values())
        self.view.drag_note.emit(note(self.dockings))
        self.view.save_positions_to_config()

    def drop(self) -> None:
        """They stay where they are shown."""
        self._forget()
        if not self.moved:
            return
        twice = take_all(self.view, self.dockings)
        if self.dockings:
            self.view.apply_layer_visibility()
        self.view.say(twice)

    def cancel(self) -> None:
        """All of them back to where they were."""
        self._forget()
        if self.moved:
            for item, start in self.starts.items():
                item.setPos(start)
            self.view.save_positions_to_config()

    def give_up(self) -> None:
        """The plan was built anew under the mouse: only take away what is
        shown during a drag."""
        self._forget()

    def _forget(self) -> None:
        for lamp in self.lamps:
            lamp.set_preview({})
        self._light(())
        self.view.drag_note.emit("")

    def _light(self, trusses) -> None:
        trusses = set(trusses)
        for item in self.view.stage_element_items:
            item.set_catching(item in trusses)
