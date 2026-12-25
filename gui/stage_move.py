"""Moving things on the plan of the Stage tab, and which truss catches a lamp.

``Move`` takes a set of lamps, marks and elements by one common distance.
``docking_at`` says what would become of a lamp at a place. The plan shows
its answer while the lamp is on its way and the release writes the same one
(``Move.show`` and ``Move.drop``), so both cannot differ.

``put`` gives lamps places without the mouse, by the same rules.
"""

from math import cos, hypot, radians, sin
from typing import NamedTuple

from PyQt6.QtCore import QCoreApplication, QPointF

from gui.stage_items import FixtureItem, StageElementItem
from gui.stage_undo import name_of
from utils.stage_element_catalog import is_truss

#: How far beside its outline a truss still catches a lamp.
CATCH_M = 0.3


class Docking(NamedTuple):
    """What becomes of a lamp that is let go."""
    place: QPointF          # where it goes, in the scene
    truss: object = None    # the item of the truss that catches it
    hangs_on: object = None     # the element it hangs on afterwards
    changes: dict = {}      # what is written into its item: name, value


def on_truss(truss_item, place) -> QPointF:
    """A place of the scene along (x) and across (y) a truss."""
    local = truss_item.mapFromScene(place)
    # The item turns in paint(), mapFromScene does not know of it.
    angle = radians(-truss_item.element.rotation)
    return QPointF(local.x() * cos(angle) - local.y() * sin(angle),
                   local.x() * sin(angle) + local.y() * cos(angle))


def direction_of(truss_item) -> QPointF:
    """Along a truss, from its middle to one end, one pixel long."""
    angle = radians(truss_item.element.rotation)
    return QPointF(cos(angle), sin(angle))


def half_length(truss_item) -> float:
    return truss_item.element.width * truss_item.ppm / 2


def _on_line(truss_item, place) -> QPointF:
    """The nearest place on the line of a straight truss."""
    half = half_length(truss_item)
    along = max(-half, min(half, on_truss(truss_item, place).x()))
    return truss_item.mapToScene(direction_of(truss_item) * along)


def _distance(truss_item, place) -> float:
    """Metres to the line of a straight truss, else to its middle."""
    if truss_item.element.kind == "truss-straight":
        way = place - _on_line(truss_item, place)
    else:
        way = place - truss_item.pos()
    return round(hypot(way.x(), way.y()) / truss_item.ppm, 2)


def trusses_at(view, place, alone=True) -> list:
    """The items of the trusses that have a place under them, or beside
    them by no more than CATCH_M. ``alone`` is False for one of several
    lamps: pulled back to the end of a straight truss they would lie on
    each other there, so beyond its end they are not at it."""
    found = []
    for item in view.stage_element_items:
        element = item.element
        if is_truss(element.kind) and element.element_id:
            local = on_truss(item, place)
            pad = CATCH_M * item.ppm
            end = pad if alone or element.kind != "truss-straight" \
                else 0.01 * item.ppm
            if abs(local.x()) <= element.width * item.ppm / 2 + end \
                    and abs(local.y()) <= element.depth * item.ppm / 2 + pad:
                found.append(item)
    return found


def hang_on(truss, place) -> Docking:
    """A lamp that hangs on ``truss`` at ``place`` takes its layer and its
    height."""
    element = truss.element
    return Docking(place, truss, element, {
        "docked_to": element.element_id, "layer": element.layer,
        "z_height": element.z_height, "z_uses_group_default": False})


def docking_at(view, lamp, place, pass_trusses=False, but=(),
               alone=True) -> Docking:
    """Which truss catches the item ``lamp`` when it is let go at
    ``place``, and what that changes.

    The nearest one does; of equally near ones that on which it hangs, then
    the one drawn on top. A hidden or locked truss catches nothing, so
    while a layer is active only its own trusses do; a lamp that hangs on
    such a truss and stays over it keeps hanging. ``pass_trusses`` (Alt)
    lets the lamp pass all of them, and also takes it off. ``but``: these
    trusses do not count. ``alone``: see ``trusses_at``.

    A lamp that is caught takes the layer and the height of the truss and
    goes to the line of a straight one. A lamp that comes off gives back
    the layer of its truss, if it still has that one; place and height
    stay."""
    held_by = lamp.docked_to
    trusses = [] if pass_trusses else [
        item for item in trusses_at(view, place, alone) if item not in but]
    catching = [item for item in reversed(trusses)
                if item.isVisible() and not item.ghosted]
    if catching:
        truss = min(catching, key=lambda item: (
            _distance(item, place), item.element.element_id != held_by))
        return hang_on(truss, _on_line(truss, place)
                       if truss.element.kind == "truss-straight" else place)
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


def take(lamp, docking) -> None:
    """The item of a lamp becomes what ``docking`` says."""
    lamp.setPos(docking.place)
    for name, value in docking.changes.items():
        setattr(lamp, name, value)
    lamp.update()       # its text, also when it did not move


def dockings_for(view, places: dict) -> dict:
    """{lamp: docking} for lamps that get new places ({item: place in the
    scene}). They hang or come off as after a drag to there, all of them as
    soon as one of them moves: a row does not end up half on a truss and
    half on the floor below it. A lamp that neither moves nor changes its
    truss is left out."""
    moving = {lamp for lamp, place in places.items()
              if (place - lamp.pos()).manhattanLength() > 1e-6}
    if not moving:
        return {}
    dockings = {lamp: docking_at(view, lamp, place, alone=len(places) == 1)
                for lamp, place in places.items()}
    return {lamp: docking for lamp, docking in dockings.items()
            if lamp in moving or docking.changes.get(
                "docked_to", lamp.docked_to) != lamp.docked_to}


def put(view, places: dict) -> None:
    """Give lamps new places, see ``dockings_for``. Says what hangs
    anew."""
    dockings = dockings_for(view, places)
    text = note({lamp: docking for lamp, docking in dockings.items()
                 if docking.changes.get("docked_to", "")
                 not in ("", lamp.docked_to)})
    for lamp, docking in dockings.items():
        take(lamp, docking)
    if dockings:
        view.save_positions_to_config()
        view.apply_layer_visibility()
    if text:
        view.notice.emit(text)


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
                 if item.isVisible() and not getattr(item, "ghosted", False)]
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
        will hang on the line of their truss, and light that truss up."""
        if (way, pass_trusses) == (self.way, self.pass_trusses):
            return
        self.way, self.pass_trusses = way, pass_trusses
        self.moved = self.moved or not way.isNull()
        if not self.moved:
            return
        for lamp in self.lamps:
            self.dockings[lamp] = docking_at(
                self.view, lamp, self.starts[lamp] + way, pass_trusses,
                self.trusses, alone=len(self.lamps) == 1)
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
        for lamp, docking in self.dockings.items():
            take(lamp, docking)
        self.view.save_positions_to_config()
        if self.dockings:
            self.view.apply_layer_visibility()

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
