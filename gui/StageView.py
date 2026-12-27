
import itertools

from PyQt6 import QtWidgets, QtGui, QtCore
from PyQt6.QtCore import pyqtProperty, QCoreApplication
from PyQt6.QtGui import QColor
from gui import stage_arrange
from gui.group_palette import NO_GROUP_COLOR
from gui.hidden_layers import strike_hidden, tick_layer
from gui.stage_items import FixtureItem, SpotItem, StageElementItem
from gui.fixture_numbering import double_note, number_lamps
from gui.stage_move import (
    Move, docking_at, numbered, on_truss, place_on, take_all)
from gui.stage_undo import MarkName, RigUndo, name_of
from gui.plan_labels import PlanLabels
from gui.theme_style import hold_theme
from gui.theme_tokens import PAINTED
from config.models import Spot, primary_group, primary_group_name
from utils.free_places import APART_M, beside_last
from utils.orientation import turn_orientation
from utils.stage_element_catalog import (
    CATALOG, goes_with, height_set, is_tower, is_truss, make_element)
from utils.stage_layers import locks, names_its_layer, put_on
from utils.truss_shape import shape_of


# Fallback colours used only when QSS hasn't supplied a value yet (e.g.
# the very first paint before the theme is applied). The active theme
# overrides these via `qproperty-stageOutlineColor` and friends in the
# theme stylesheets — see ``resources/themes/{dark,light}.qss``.
_FALLBACK_OUTLINE = QColor(PAINTED["stage_fallback_outline"])
_FALLBACK_FILL = QColor(PAINTED["stage_fallback_fill"])
_FALLBACK_GRID = QColor(PAINTED["stage_fallback_grid"])
_FALLBACK_LABEL = QColor(PAINTED["stage_fallback_label"])
_FALLBACK_FIXTURE_TEXT = QColor(PAINTED["stage_fallback_fixture_text"])


# Drag-and-drop contract between the Stage tab's element palette and the
# 2D plan: the payload is the catalog kind, UTF-8 encoded. Kept here
# because the drop target owns the format; the palette imports it.
ELEMENT_MIME_TYPE = "application/x-lichtmaschine-element"


def element_mime_data(kind: str) -> QtCore.QMimeData:
    """The QMimeData a palette tile drags: one catalog kind."""
    mime = QtCore.QMimeData()
    mime.setData(ELEMENT_MIME_TYPE, QtCore.QByteArray(kind.encode("utf-8")))
    return mime


def element_kind_from_mime(mime) -> str:
    """The catalog kind carried by a drag, or '' when it carries none."""
    if mime is None or not mime.hasFormat(ELEMENT_MIME_TYPE):
        return ""
    return bytes(mime.data(ELEMENT_MIME_TYPE)).decode("utf-8", "replace")


def _write_changed(target, **values):
    """Set only the attributes whose value differs. The dirty marker
    compares pickles, which tell apart 0.0 from -0.0 and two equal
    strings from one shared one, so writing back an unmoved fixture
    would mark the project as changed."""
    for name, value in values.items():
        if getattr(target, name) != value:
            setattr(target, name, value)


class StageView(QtWidgets.QGraphicsView):
    # Signal emitted when fixture positions/rotations/heights change
    fixtures_changed = QtCore.pyqtSignal()
    # A stage layer was renamed, removed or changed its height here
    layers_changed = QtCore.pyqtSignal()
    # Something to tell the user in the status bar
    notice = QtCore.pyqtSignal(str)
    # Fixtures were added here: the patch and the groups are others now
    patch_changed = QtCore.pyqtSignal()
    # What the lamps that are dragged will hang on; "" when that is over
    drag_note = QtCore.pyqtSignal(str)
    # Which of several things in one place is selected; "" when that is over
    stack_note = QtCore.pyqtSignal(str)
    # "Lock elements" was switched on or off
    elements_locked_changed = QtCore.pyqtSignal(bool)

    # Signal emitted when user requests to set orientation for selected fixtures
    set_orientation_requested = QtCore.pyqtSignal(list)  # List of FixtureItem

    # Emitted with the freshly placed StageElement after a palette click
    # or a palette drop (the tab refreshes its layer UI on it: placing a
    # truss creates a stage layer).
    stage_element_added = QtCore.pyqtSignal(object)

    # Emitted whenever the set of stage marks (spots) changes - added,
    # removed or renamed - so the Marks list in the tab can refresh.
    spots_changed = QtCore.pyqtSignal()
    # Old name, new name: for those who hold a mark by name (the shell).
    spot_renamed = QtCore.pyqtSignal(str, str)

    # Click-to-place (v1.5a focus geometry, repurposed 2026-08-09):
    # while the mode is on, a left click emits the clicked STAGE
    # coordinate (x, y in centred metres) plus whether Shift was held.
    # The tab drops a MARK there; it writes no show data.
    aim_clicked = QtCore.pyqtSignal(float, float, bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        # Theme-driven colours — populated by Qt's stylesheet engine
        # via ``qproperty-stageOutlineColor`` (etc.) rules in the
        # active QSS theme. Initialised here to neutral defaults so a
        # paint that races the first stylesheet apply still works.
        self._stage_outline_color = QColor(_FALLBACK_OUTLINE)
        self._stage_fill_color = QColor(_FALLBACK_FILL)
        self._stage_grid_color = QColor(_FALLBACK_GRID)
        self._stage_label_color = QColor(_FALLBACK_LABEL)
        self._fixture_text_color = QColor(_FALLBACK_FIXTURE_TEXT)

        self.config = None  # Store configuration
        self.share_rig_undo(RigUndo(parent=self))
        self.scene = QtWidgets.QGraphicsScene(self)
        self.setScene(self.scene)
        self.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)

        # Enable drag and drop
        self.setAcceptDrops(True)

        # Globally track if snapping is enabled
        self.snap_enabled = True  # Enabled by default

        # Rectangle selection state
        self._rubber_band = None
        self._rubber_band_origin = None
        self._is_rubber_band_selecting = False

        # Stage properties (in meters)
        self.stage_width_m = 10.0  # Default 10m
        self.stage_depth_m = 6.0  # Default 6m
        self.pixels_per_meter = 50  # Scale factor
        self.padding = 40  # Padding in pixels for dimension labels

        # Grid properties
        self.grid_visible = True
        self.grid_size_m = 0.5  # Default 0.5m grid

        # Zoom + pan state. Zoom is tracked as the cumulative scale
        # factor applied on top of the fit-to-stage baseline (1.0 ==
        # exactly fitted; 2.0 == 2x zoomed in). Pan happens when the
        # user holds Space and left-drags.
        self._zoom = 1.0
        self._min_zoom = 0.2
        self._max_zoom = 12.0
        self._space_held = False
        self._panning = False
        self._pan_anchor = None  # last mouse position during a pan drag
        # The user zoomed or panned since the last fit, and what is in the
        # middle of the view since then. Before that a new size of the view
        # fits again.
        self._moved, self._middle = False, QtCore.QPointF()
        # What the last fit took in, and the size of the view then.
        self._fitted = QtCore.QRectF(), QtCore.QSize()

        # Scrollbars stay off — large stages would otherwise show bars
        # even when fitted, and AsNeeded was unreliable under some
        # platforms (range stayed at [0,0] after scale). Panning works
        # via direct QGraphicsView.translate() on the transform, so
        # scrollbar state doesn't matter.
        self.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setViewportUpdateMode(
            QtWidgets.QGraphicsView.ViewportUpdateMode.FullViewportUpdate
        )
        # AnchorUnderMouse keeps the point under the cursor stationary
        # while zooming — the natural feel for a CAD-style view.
        self.setTransformationAnchor(
            QtWidgets.QGraphicsView.ViewportAnchor.AnchorUnderMouse
        )
        self.setResizeAnchor(
            QtWidgets.QGraphicsView.ViewportAnchor.AnchorViewCenter
        )
        # StrongFocus so the view receives keyPressEvent for Space; the
        # widget grabs focus on first click. Without this, Space+drag
        # only works after the user has tabbed to the view.
        self.setFocusPolicy(QtCore.Qt.FocusPolicy.StrongFocus)

        # Active-layer editing mode: when set to a layer name, only that
        # layer's fixtures are interactive; everything else ghosts to a
        # faint, locked reference. None = normal editing. UI state, not
        # persisted to the config.
        self.active_layer = None
        # The lamps and elements that left it by what the user did last.
        # They stay free until something else is selected.
        self._still_free = []
        self._stacked = []      # the lamps that share their place
        # "Lock elements": the mouse passes trusses, risers and so on. UI
        # state like the active layer. The new ones stay free until
        # something else is selected.
        self.elements_locked = False
        self._new_elements = []
        self._said = None       # what each_element collects
        self.scene.selectionChanged.connect(self._on_selection_changed)

        # Click-to-aim mode (see aim_clicked). UI state, not persisted.
        self.aim_mode = False

        # What the mouse drags (gui/stage_move.py), None without a drag.
        self._drag = None
        self.labels = PlanLabels(self)

        # The left button is down: the item it is meant for, everything a
        # click there reaches (_Click), and the click before it.
        self._meant = self._click = self._last_click = None
        # Where the wheel was turned over a lamp that is not selected, and
        # which lamp that was.
        self._wheel = None

        # List to store fixture items
        self.fixtures = {}
        self.spots = {}  # name: SpotItem
        self.spot_counter = 1  # Counter for generating unique spot names
        self.stage_element_items = []  # StageElementItem per config.stage_elements entry

        # Initial update
        self.updateStage()

    # ── Theme-driven colour properties ────────────────────────────────
    # Each ``pyqtProperty(QColor, ...)`` is settable from QSS via
    # ``qproperty-<name>`` so the theme files own these values. The
    # setter triggers a viewport repaint and a fixture repaint so the
    # plot updates immediately when the theme is swapped at runtime.

    def _get_stage_outline_color(self):
        return self._stage_outline_color

    def _set_stage_outline_color(self, color):
        self._stage_outline_color = QColor(color)
        self._on_theme_color_changed()

    stageOutlineColor = pyqtProperty(QColor, _get_stage_outline_color, _set_stage_outline_color)

    def _get_stage_fill_color(self):
        return self._stage_fill_color

    def _set_stage_fill_color(self, color):
        self._stage_fill_color = QColor(color)
        self._on_theme_color_changed()

    stageFillColor = pyqtProperty(QColor, _get_stage_fill_color, _set_stage_fill_color)

    def _get_stage_grid_color(self):
        return self._stage_grid_color

    def _set_stage_grid_color(self, color):
        self._stage_grid_color = QColor(color)
        self._on_theme_color_changed()

    stageGridColor = pyqtProperty(QColor, _get_stage_grid_color, _set_stage_grid_color)

    def _get_stage_label_color(self):
        return self._stage_label_color

    def _set_stage_label_color(self, color):
        self._stage_label_color = QColor(color)
        self._on_theme_color_changed()

    stageLabelColor = pyqtProperty(QColor, _get_stage_label_color, _set_stage_label_color)

    def _get_fixture_text_color(self):
        return self._fixture_text_color

    def _set_fixture_text_color(self, color):
        self._fixture_text_color = QColor(color)
        self._on_theme_color_changed()

    fixtureTextColor = pyqtProperty(QColor, _get_fixture_text_color, _set_fixture_text_color)

    def _on_theme_color_changed(self):
        """Repaint the chrome and every item when QSS pushes a new
        colour. Called from each colour-property setter."""
        self.viewport().update()
        for item in self.scene.items():
            item.update()

    def share_rig_undo(self, rig_undo) -> None:
        """The undo list the actions on the plan go to."""
        self.rig_undo = rig_undo
        rig_undo.may_delete_marks = self._may_delete_marks
        rig_undo.stepping.connect(self._outlines_will_change)

    def set_config(self, config):
        """Update the configuration and refresh the view"""
        self.rig_undo.follow(config)
        if config is not self.config:
            # A different project: the active-layer editing mode belongs
            # to the previous config's layer set.
            self.active_layer = None
            self._still_free, self._last_click = [], None
            self.set_elements_locked(False)
        self.config = config
        self.update_from_config()

    def meters_to_pixels(self, x_m, y_m):
        """Convert center-based meter coordinates to pixel coordinates

        Args:
            x_m: X position in meters (0 = center, negative = left, positive = right)
            y_m: Y position in meters (0 = center, negative = front, positive = back)

        Returns:
            Tuple of (x_px, y_px) pixel coordinates

        The audience/front (negative Y) renders at the BOTTOM of the
        plan: screen Y grows downward, so negative y_m must map to a
        LARGER y_px. The X mapping is unchanged.
        """
        # Center of stage in pixels
        center_x_px = self.padding + (self.stage_width_m / 2) * self.pixels_per_meter
        center_y_px = self.padding + (self.stage_depth_m / 2) * self.pixels_per_meter

        x_px = center_x_px + x_m * self.pixels_per_meter
        y_px = center_y_px - y_m * self.pixels_per_meter

        return x_px, y_px

    def pixels_to_meters(self, x_px, y_px):
        """Convert pixel coordinates to center-based meter coordinates

        Args:
            x_px: X position in pixels
            y_px: Y position in pixels

        Returns:
            Tuple of (x_m, y_m) meter coordinates (0,0 = center)
        """
        # Center of stage in pixels
        center_x_px = self.padding + (self.stage_width_m / 2) * self.pixels_per_meter
        center_y_px = self.padding + (self.stage_depth_m / 2) * self.pixels_per_meter

        # Inverse of meters_to_pixels: the Y axis is flipped so that a
        # LOW screen y (bottom = audience/front) maps to a negative y_m.
        x_m = (x_px - center_x_px) / self.pixels_per_meter
        y_m = -(y_px - center_y_px) / self.pixels_per_meter

        return x_m, y_m

    def update_from_config(self):
        """Update all fixtures from current configuration"""
        if not self.config:
            return
        self.forget_drag()      # its items go

        # Clear and update fixtures
        for fixture in self.fixtures.values():
            self.scene.removeItem(fixture)
        self.fixtures.clear()

        # Clear and update spots
        for spot in self.spots.values():
            self.scene.removeItem(spot)
        self.spots.clear()

        # Clear and update static stage elements
        for item in self.stage_element_items:
            self.scene.removeItem(item)
        self.stage_element_items = []

        # Reset spot counter
        self.spot_counter = 1

        # Stage elements draw under fixtures (zValue -1 in the item)
        for element in getattr(self.config, 'stage_elements', []) or []:
            item = StageElementItem(element, self.pixels_per_meter)
            x_px, y_px = self.meters_to_pixels(element.x, element.y)
            item.setPos(x_px, y_px)
            self.scene.addItem(item)
            self.stage_element_items.append(item)

        # Update fixtures
        if hasattr(self.config, 'fixtures'):
            for fixture in self.config.fixtures:
                group_color = NO_GROUP_COLOR
                group = None
                if hasattr(self.config, 'groups'):
                    group = primary_group(self.config, fixture)
                    if group:
                        group_color = group.color

                fixture_item = FixtureItem(
                    fixture_name=fixture.name,
                    fixture_type=fixture.type,
                    channel_color=group_color
                )

                # Set position directly from fixture properties (center-based coordinates)
                x_px, y_px = self.meters_to_pixels(fixture.x, fixture.y)
                fixture_item.setPos(x_px, y_px)

                # Get effective values (respecting group defaults if flags are set)
                mounting, yaw, pitch, roll = fixture.get_effective_orientation(group)
                effective_z = fixture.get_effective_z(group)

                # Set z-height and yaw rotation using effective values
                fixture_item.z_height = effective_z
                fixture_item.rotation_angle = yaw  # Use yaw for 2D rotation

                # Set orientation fields using effective values
                fixture_item.mounting = mounting
                fixture_item.pitch = pitch
                fixture_item.roll = roll
                fixture_item.orientation_uses_group_default = fixture.orientation_uses_group_default
                fixture_item.z_uses_group_default = fixture.z_uses_group_default

                # Store additional properties
                fixture_item.universe = fixture.universe
                fixture_item.address = fixture.address
                fixture_item.manufacturer = fixture.manufacturer
                fixture_item.model = fixture.model
                fixture_item.group = primary_group_name(fixture)  # for display
                # Full membership (primary first): group selection on
                # the plan must reach secondary members too.
                fixture_item.groups = list(fixture.groups)
                fixture_item.current_mode = fixture.current_mode
                fixture_item.available_modes = fixture.available_modes
                fixture_item.layer = fixture.layer
                fixture_item.docked_to = getattr(fixture, 'docked_to', "")
                fixture_item.number = fixture.number

                fixture_item.fixture = fixture

                self.scene.addItem(fixture_item)
                key = fixture.name
                while key in self.fixtures:     # two may share a name
                    key += "\0"
                self.fixtures[key] = fixture_item

        self._show_layers()

        # Update spots
        if hasattr(self.config, 'spots'):
            for spot_name, spot_data in self.config.spots.items():
                spot_item = SpotItem(name=spot_name)
                x_px, y_px = self.meters_to_pixels(spot_data.x, spot_data.y)
                spot_item.setPos(x_px, y_px)
                # Load z_height from config (default to 0.0 for backwards compatibility)
                spot_item.z_height = getattr(spot_data, 'z', 0.0)

                self.scene.addItem(spot_item)
                self.spots[spot_name] = spot_item

                # Update spot counter
                try:
                    spot_number = int(spot_name.replace('Spot', ''))
                    self.spot_counter = max(self.spot_counter, spot_number + 1)
                except ValueError:
                    pass

    def _place_of(self, item, thing) -> dict:
        """Where an item stands, in metres. One that was not moved has the
        place of its model to the last digit, not what is left of it after
        the way through the pixels."""
        pos = item.pos()
        if (pos.x(), pos.y()) == self.meters_to_pixels(thing.x, thing.y):
            return {}
        x_m, y_m = self.pixels_to_meters(pos.x(), pos.y())
        return {"x": x_m, "y": y_m}

    def save_positions_to_config(self):
        """Save current fixture positions and spot positions back to configuration"""
        # Save fixture positions
        for fixture_item in self.fixtures.values():
            config_fixture = fixture_item.fixture
            if config_fixture:
                _write_changed(
                    config_fixture,
                    **self._place_of(fixture_item, config_fixture),
                    z=fixture_item.z_height,
                    yaw=fixture_item.rotation_angle,  # Use yaw for 2D rotation
                    mounting=fixture_item.mounting,
                    pitch=fixture_item.pitch,
                    roll=fixture_item.roll,
                    orientation_uses_group_default=fixture_item.orientation_uses_group_default,
                    z_uses_group_default=fixture_item.z_uses_group_default,
                    layer=fixture_item.layer,
                    docked_to=getattr(fixture_item, 'docked_to', ""),
                    number=fixture_item.number)

        # Save spot positions
        for spot_name, spot_item in self.spots.items():
            if spot_name in self.config.spots:
                spot = self.config.spots[spot_name]
                _write_changed(spot, **self._place_of(spot_item, spot),
                               z=spot_item.z_height)

        # Save stage element positions (items hold their model directly;
        # rotation/label/layer are written by the item's own actions)
        for item in self.stage_element_items:
            _write_changed(item.element, **self._place_of(item, item.element))

        # Emit signal to notify listeners (e.g., for TCP visualizer updates)
        self.fixtures_changed.emit()

    def set_active_layer(self, name):
        """Enter/leave active-layer editing mode (None leaves).

        While a layer is active, its fixtures stay fully interactive and
        those of other layers ghost: faint, unselectable, undraggable;
        visible enough to place the active layer's fixtures relative to
        them, locked so they can't be moved by accident. Fixtures on no
        layer are locked too, unless the active layer has a truss they can
        be hung on: then they are half visible and free.
        """
        if name and (not self.config or self.config.get_stage_layer(name) is None):
            name = None
        if self._drag is not None:
            self.end_drag()     # what it holds may be locked now
        self.active_layer = name
        self._still_free = []
        self._show_layers()

    def set_elements_locked(self, locked: bool) -> None:
        """"Lock elements": trusses, risers and all other elements stay
        where they are, and a click or a frame goes through them to what is
        below. Trusses still catch lamps, and nothing is dimmed."""
        if locked == self.elements_locked:
            return
        if self._drag is not None:
            self.end_drag()
        self.elements_locked, self._new_elements = locked, []
        self._show_layers()
        self.elements_locked_changed.emit(locked)

    def free_for_now(self, elements, lamps=()) -> None:
        """New things stay free until something else is selected, whatever
        is locked."""
        self._new_elements = list(elements)
        self._still_free = [*elements, *lamps] if self.active_layer else []

    def apply_layer_visibility(self):
        """Show the layers after the user changed something on the plan.
        What was free until now and lost the active layer by that stays
        free, until something else is selected."""
        if self.active_layer:
            known = set(map(id, self._still_free))
            self._still_free += [
                thing for item in (*self.fixtures.values(),
                                   *self.stage_element_items)
                if not item.ghosted
                and (thing := self.model_of(item)).layer != self.active_layer
                # A loose one was on no layer before.
                and (thing.layer or not getattr(item, "loose", False))
                and id(thing) not in known]
        self._show_layers()

    def _on_selection_changed(self) -> None:
        self.stack_note.emit("")
        for name in ("_still_free", "_new_elements"):
            free = set(map(id, getattr(self, name)))
            if free and any(id(thing) not in free
                            for thing in self.selected_models()):
                setattr(self, name, [])
                self._show_layers()

    def _show_layers(self):
        """Show/hide fixture items according to their stage layer's
        visible flag, and apply active-layer ghosting. Invisible
        QGraphicsItems are excluded from itemAt / rubber-band hits, so
        hidden layers can't be selected or dragged by accident."""
        if not self.config:
            return
        active = self.active_layer
        if active and self.config.get_stage_layer(active) is None:
            # Layer was deleted underneath us.
            active = self.active_layer = None
        if not active:
            self._still_free = []
        free = set(map(id, self._still_free))
        locked = {name: locks(self.config, active, name) for name in
                  {fixture.layer for fixture in self.config.fixtures}}
        for fixture_item in self.fixtures.values():
            fixture = fixture_item.fixture
            if fixture is not None:
                fixture_item.setVisible(self.config.is_fixture_visible(fixture))
                bound = id(fixture) not in free
                fixture_item.set_dimmed(
                    bound and locked.get(fixture.layer, False),
                    bound and bool(active) and not fixture.layer)

        # Stage elements follow the same layer rules as fixtures:
        # hidden layer -> hidden, active-layer mode -> non-members ghost.
        for item in self.stage_element_items:
            layer = (self.config.get_stage_layer(item.element.layer)
                     if item.element.layer else None)
            visible = layer.visible if layer is not None else True
            item.setVisible(visible)
            item.set_ghosted(
                active is not None and item.element.layer != active
                and id(item.element) not in free
            )
            item.set_locked(self.elements_locked and not any(
                item.element is new for new in self._new_elements))

    # ── Several things in one place ───────────────────────────────────

    def find_stacks(self) -> None:
        """Tell the lamps that stand in one place, closer than can be told
        apart: the top one shows how many there are, and only one shows its
        text, the selected one or else the top one. Asked for each picture,
        so it looks at neighbours only."""
        for item in self._stacked:
            item.here, item.covered, item.left_out = 1, False, False
        self._stacked = []
        size = APART_M * self.pixels_per_meter
        cells, wide = {}, 1 << 20       # one number is a faster key
        for item in self.fixtures.values():
            if item.isVisible():
                place = item.pos()
                x, y = place.x(), place.y()
                key = x // size * wide + y // size
                if key in cells:
                    cells[key].append((x, y, item))
                else:
                    cells[key] = [(x, y, item)]
        near = {}
        for key, lamps in cells.items():
            # Below, and the three on the right: each pair of cells once.
            beside = [cells[other] for other in (
                key + 1, key + wide - 1, key + wide, key + wide + 1)
                if other in cells]
            if beside or len(lamps) > 1:
                for lamp in itertools.chain(lamps, *beside):
                    near[id(lamp[2])] = lamp
        if not near:
            return
        # From the top to the bottom; of equal ones the later is above.
        order = {id(item): n for n, item in enumerate(self.fixtures.values())}
        stacks = []
        # A small plan must not make the number too small to be read.
        count_scale = max(1.0, 1 / (self.transform().m11() or 1.0))
        for x, y, item in sorted(near.values(), reverse=True, key=lambda lamp: (
                lamp[2].zValue(), order[id(lamp[2])])):
            for stack in stacks:
                if abs(stack[0] - x) < size and abs(stack[1] - y) < size:
                    stack[2].append(item)
                    break
            else:
                stacks.append((x, y, [item]))
        for _x, _y, lamps in stacks:
            # As many as a click reaches.
            top = lamps[0]
            top.here = sum(lamp.ghosted == top.ghosted for lamp in lamps)
            if top.here > 1:
                top.count_scale = count_scale
            if len(lamps) == 1:
                continue
            self._stacked += lamps
            named = next((lamp for lamp in lamps if lamp.isSelected()),
                         top)
            for lamp in lamps:
                lamp.covered = lamp is not named
                lamp.left_out = (
                    lamp is not top and lamp is not named
                    and (lamp.ghosted or lamp.loose)
                    and (lamp.ghosted, lamp.loose) == (top.ghosted, top.loose))

    def _reached_at(self, point) -> list:
        """The items under a point of the view that are not locked, from
        the top to the bottom."""
        return [item for item in self.items(point) if not item.out_of_reach]

    def thing_at(self, point, selected_first=True):
        """What the mouse means at a point of the view: the topmost item
        that is not locked, or None. When that is a lamp or mark and one of
        those below it is selected, it means the selected one: it was
        reached by a second click, and is dragged, turned or raised now."""
        things = self._reached_at(point)
        top = next(iter(things), None)
        if selected_first and isinstance(top, self.STACKED):
            return next((item for item in things if item.isSelected()
                         and isinstance(item, self.STACKED)), top)
        return top

    #: What a second click can reach below another one.
    STACKED = (FixtureItem, SpotItem)

    def is_meant(self, item) -> bool:
        """Whether a press of the left button is for this item, of all that
        lie there."""
        return self._meant is None or self._meant is item

    def _is_near(self, place, point) -> bool:
        """Whether a point of the view is still at a place of the scene."""
        return ((self.mapFromScene(place) - point).manhattanLength()
                < QtWidgets.QApplication.startDragDistance())

    def _for_the_wheel(self, point):
        """What the wheel is for at a point of the view. A lamp that is not
        selected may get below another one by it: as long as the mouse stays
        there it is still for that lamp."""
        item, held = self.thing_at(point), self._wheel
        self._wheel = None
        if not isinstance(item, FixtureItem) or item.isSelected():
            return item
        if held is not None and self._is_near(held[0], point):
            item = next((lamp for lamp in self._reached_at(point)
                         if self.model_of(lamp) is held[1]), item)
        else:
            held = None
        self._wheel = (held[0] if held else self.mapToScene(point),
                       self.model_of(item))
        return item

    def _pressed(self, event) -> None:
        """The left button goes down on the plan."""
        point = event.position().toPoint()
        self._meant = meant = self.thing_at(point, not (
            event.modifiers() & QtCore.Qt.KeyboardModifier.ControlModifier))
        self._click = None
        if isinstance(meant, self.STACKED) and event.modifiers() \
                == QtCore.Qt.KeyboardModifier.NoModifier:
            stack = [item for item in self._reached_at(point)
                     if isinstance(item, self.STACKED)]
            again = False
            if self._last_click is not None:
                place, thing = self._last_click
                again = (thing is self.model_of(meant)
                         and self.scene.selectedItems() == [meant]
                         and self._is_near(place, point))
            self._click = (self.mapToScene(point), stack, meant, again)
        self._last_click = None

    def _clicked(self) -> None:
        """The button is up again and nothing was dragged. The first click
        selects the topmost lamp or mark there, each further one in the same
        place the next one below, and after the last the topmost again."""
        place, stack, meant, again = self._click
        chosen = stack[(stack.index(meant) + 1) % len(stack)] if again \
            else stack[0]
        if self.scene.selectedItems() != [chosen]:
            self.select_models([self.model_of(chosen)])
        self._last_click = place, self.model_of(chosen)
        if len(stack) > 1:
            self.stack_note.emit(self._place_in(stack, chosen))

    def place_note(self) -> str:
        """What ``stack_note`` said of the last click, as it is now: a height
        or layer may have changed since. "" when it is over."""
        if self._last_click is None:
            return ""
        place, thing = self._last_click
        stack = [item for item in self._reached_at(self.mapFromScene(place))
                 if isinstance(item, self.STACKED)]
        item = next((item for item in stack
                     if self.model_of(item) is thing and item.isSelected()),
                    None)
        return self._place_in(stack, item) if item and len(stack) > 1 else ""

    @staticmethod
    def _place_in(stack, item) -> str:
        return QCoreApplication.translate(
            "StageView", "{0} · {1:g} m · {2} of {3} here").format(
                getattr(item, "fixture_name", None) or item.name,
                round(item.z_height, 2), stack.index(item) + 1, len(stack))

    def viewportEvent(self, event):
        """The tooltip of a place names all that lies there, in full: on
        the plan there is seldom room for it."""
        if event.type() == QtCore.QEvent.Type.ToolTip:
            stack = [item for item in self._reached_at(event.pos())
                     if isinstance(item, self.STACKED)]
            if len(stack) > 1:
                QtWidgets.QToolTip.showText(event.globalPos(), "\n".join(
                    [self._place_in(stack, item) for item in stack]), self)
                return True
            if stack and isinstance(stack[0], FixtureItem):
                QtWidgets.QToolTip.showText(
                    event.globalPos(), self._about(stack[0]), self)
                return True
        return super().viewportEvent(event)

    @staticmethod
    def _about(item) -> str:
        """All that the plan has no room for at a lamp."""
        lamp = item.fixture
        facts = [f"{lamp.universe}.{lamp.address:03d}",
                 f"{round(item.z_height, 2):g} m", item.layer]
        if item.number is not None:
            facts.insert(0, QCoreApplication.translate(
                "StageView", "Number {0}").format(item.number))
        return item.fixture_name + "\n" + " · ".join(filter(None, facts))

    def add_stage_element(self, kind):
        """A click on a tile: place the element beside the last one and
        select it, ready for the arrow keys; returns the model."""
        spec = CATALOG[kind]
        element = self.add_stage_element_at(
            kind, *beside_last(self.config, spec.width, spec.depth))
        self.select_models([element])
        self.setFocus()
        return element

    def add_stage_element_at(self, kind, x_m=0.0, y_m=0.0):
        """Place a catalog element at (x_m, y_m); returns the model.

        Placing a truss makes a layer of the same unique name "Truss N"
        for it, which docked fixtures join. While a layer is active, the
        new one becomes the active one, or the truss would be locked.

        Any other element joins the layer currently being edited (if
        any), so a placed element is never born ghosted.
        """
        element = make_element(kind, x=float(x_m), y=float(y_m))
        before = self.active_layer
        with self.rig_undo.step("add", [element]) as step:
            self._place_element(element)
            if step is not None and self.active_layer != before:
                step.active_layer = before, self.active_layer
        return element

    def _place_element(self, element):
        from config.models import StageLayer
        kind = element.kind
        if not hasattr(self.config, 'stage_elements') or self.config.stage_elements is None:
            self.config.stage_elements = []

        if is_truss(kind):
            n = 1
            taken = {layer.name for layer in self.config.stage_layers} | {
                other.label for other in self.config.stage_elements}
            while f"Truss {n}" in taken:
                n += 1
            layer = StageLayer(name=f"Truss {n}", z_height=element.z_height)
            self.config.stage_layers.append(layer)
            element.layer = layer.name
            element.label = layer.name
        elif self.active_layer:
            element.layer = self.active_layer

        self.config.stage_elements.append(element)
        self._new_elements = [element]
        item = StageElementItem(element, self.pixels_per_meter)
        x_px, y_px = self.meters_to_pixels(element.x, element.y)
        item.setPos(x_px, y_px)
        self.scene.addItem(item)
        self.stage_element_items.append(item)
        if self.active_layer:
            self.set_active_layer(element.layer)
        else:
            self._show_layers()
        self.stage_element_added.emit(element)
        self.fixtures_changed.emit()

    # ── Palette drag-and-drop ─────────────────────────────────────────

    def _dropped_element_kind(self, event) -> str:
        """The catalog kind of a palette drag, '' when it is some other
        drag (fixture drags, file drops) - those fall through to the
        QGraphicsView default so nothing existing breaks."""
        kind = element_kind_from_mime(event.mimeData())
        return kind if kind in CATALOG else ""

    def dragEnterEvent(self, event):
        if self.config is not None and self._dropped_element_kind(event):
            event.acceptProposedAction()
            return
        super().dragEnterEvent(event)

    def dragMoveEvent(self, event):
        if self.config is not None and self._dropped_element_kind(event):
            event.acceptProposedAction()
            return
        super().dragMoveEvent(event)

    def dropEvent(self, event):
        """Drop a palette tile: create the element under the cursor."""
        kind = self._dropped_element_kind(event) if self.config is not None else ""
        if not kind:
            super().dropEvent(event)
            return
        scene_pos = self.mapToScene(event.position().toPoint())
        scene_pos = self.snap_to_grid_position(scene_pos)
        x_m, y_m = self.pixels_to_meters(scene_pos.x(), scene_pos.y())
        self.select_models([self.add_stage_element_at(kind, x_m, y_m)])
        self.setFocus()
        event.acceptProposedAction()

    def delete_elements(self, items, marks=()):
        """The user deletes elements, and marks (names) with them: one step.
        Asks first when lamps hang on a truss, or songs aim at a mark."""
        trusses = [item.element for item in items
                   if self.lamps_on(item.element)]
        if trusses and not self._may_delete_trusses(trusses) \
                or not self._may_delete_marks(marks):
            return
        with self.rig_undo.step("delete", [
                *(item.element for item in items),
                *(self.config.spots[name] for name in marks
                  if self.config and name in self.config.spots)]):
            for item in items:
                self.remove_stage_element(item)
            for name in marks:
                self.remove_spot(name)

    def _may_delete_trusses(self, trusses) -> bool:
        """Asks about trusses that lamps hang on."""
        hung = sum(len(self.lamps_on(truss)) for truss in trusses)
        if len(trusses) == 1:
            title = QCoreApplication.translate("StageView", "Delete Truss?")
            text = QCoreApplication.translate(
                "StageView",
                "{0} carries {1} fixture(s).\n"
                "\nDelete the truss anyway? They stay where they "
                "are, but hang on nothing.").format(
                    trusses[0].label or "Truss", hung)
        else:
            title = QCoreApplication.translate("StageView", "Delete Trusses?")
            text = QCoreApplication.translate(
                "StageView",
                "{0} carry {1} fixture(s).\n"
                "\nDelete the trusses anyway? The fixtures stay where they "
                "are, but hang on nothing.").format(
                    ", ".join(map(name_of, trusses)), hung)
        yes = QtWidgets.QMessageBox.StandardButton.Yes
        return QtWidgets.QMessageBox.question(
            self, title, text, yes | QtWidgets.QMessageBox.StandardButton.No,
            QtWidgets.QMessageBox.StandardButton.No) == yes

    def remove_stage_element(self, item):
        """Remove an element item and its model from the config.

        Removing a truss undocks its fixtures (they keep their layer,
        position and Z). Its own layer, the one of its name, goes with it
        unless something else is on it."""
        with self.rig_undo.step("delete", [item.element]):
            self._take_element_away(item)

    def _take_element_away(self, item):
        element = item.element
        if element.element_id:
            for fixture in getattr(self.config, 'fixtures', []) or []:
                if fixture.docked_to == element.element_id:
                    fixture.docked_to = ""
            for fixture_item in self.fixtures.values():
                if getattr(fixture_item, 'docked_to', "") == element.element_id:
                    fixture_item.docked_to = ""
        if item in self.stage_element_items:
            self.stage_element_items.remove(item)
        try:
            self.config.stage_elements.remove(element)
        except (AttributeError, ValueError):
            pass
        self.scene.removeItem(item)
        layer = self.config.get_stage_layer(element.layer)
        if (layer is not None and names_its_layer(element)
                and not any(thing.layer == layer.name for thing in
                            [*self.config.fixtures,
                             *self.config.stage_elements])):
            self.config.stage_layers.remove(layer)
        else:
            layer = None
        self.apply_layer_visibility()
        if layer is not None:
            # Last: it may have been the active one.
            self.layers_changed.emit()
        self.fixtures_changed.emit()

    # ── Names and layers of elements ──────────────────────────────────

    def rename_stage_element(self, item, label):
        """Set an element's label, and with a truss the name of its layer.
        Refused with a message when another layer has that name."""
        element, label = item.element, label.strip()
        if label == element.label:
            return
        if label and names_its_layer(element) \
                and self.config.get_stage_layer(element.layer) is not None:
            if self.config.get_stage_layer(label) is not None:
                QtWidgets.QMessageBox.warning(
                    self, QCoreApplication.translate(
                        "StageView", "Layer Exists"),
                    QCoreApplication.translate(
                        "StageView",
                        "A layer named '{0}' already exists. The truss and "
                        "its layer keep their name.").format(label))
                return
            renames_layer = True
        else:
            renames_layer = False
        with self.rig_undo.step("rename", [element]):
            if renames_layer:
                self.rename_layer(element.layer, label)
                self.layers_changed.emit()
            item.set_geometry(label=label)
            self.save_positions_to_config()
        item.update()

    def rename_layer(self, old_name, new_name):
        """Rename a stage layer with everything that refers to it, and
        the truss it was made for."""
        self.config.get_stage_layer(old_name).name = new_name
        for item in self.stage_element_items:
            if names_its_layer(item.element) \
                    and item.element.label == old_name:
                item.set_geometry(label=new_name)
        for thing in [*self.config.fixtures, *self.fixtures.values(),
                      *self.config.stage_elements]:
            if thing.layer == old_name:
                thing.layer = new_name
        for fixture_item in self.fixtures.values():
            fixture_item.update()       # the name is in its text
        if self.active_layer == old_name:
            self.active_layer = new_name

    def set_element_layer(self, item, layer_name):
        """Put an element on a layer ("" = none); the lamps that hang on
        a truss go along. The heights stay."""
        with self.rig_undo.step("layer", [item.element]):
            item.element.layer = layer_name
            for fixture_item in self.lamps_on(item.element):
                fixture_item.layer = layer_name
                fixture_item.update()
            self.save_positions_to_config()

    # ── Several elements at once ──────────────────────────────────────

    def selected_elements(self) -> list:
        """The items of the selected elements, in the order of the
        project."""
        return [item for item in self.stage_element_items
                if item.isSelected()]

    def each_element(self, what, items, act, run=None) -> None:
        """``act(item)`` for each of these elements: one undo step and one
        message. ``run``: a held arrow of a field is one step."""
        elements = [item.element for item in items]
        self._said = said = []
        try:
            with self.rig_undo.step(what, elements, run=run and (
                    "element", run, *sorted(map(id, elements)))):
                for item in items:
                    act(item)
                    item.update()
        finally:
            self._said = None
        self.apply_layer_visibility()
        self.say(*said)

    def turn_elements(self, items, degrees) -> None:
        """Turn each of them about its own centre."""
        self.each_element("turn", items, lambda item:
                          self.turn_stage_element(item, degrees))

    def turn_elements_to(self, items, degrees, run=None) -> None:
        """Each of them gets this angle, the shorter way round."""
        self.each_element("turn", items, lambda item: self.turn_stage_element(
            item, (degrees - item.element.rotation + 180) % 360 - 180), run)

    def resize_elements(self, items, size_of, run=None) -> None:
        """``size_of(element)``: its new width and depth, and of a tower the
        height (gui/dialogs/element_size_dialog.py)."""
        self.each_element("resize", items, lambda item:
                          self.resize_stage_element(
                              item, *size_of(item.element)), run)

    def raise_trusses(self, items, z_m, run=None) -> None:
        self.each_element("height", items, lambda item:
                          self.set_truss_height(item.element, z_m), run)

    def set_layer_of_elements(self, items, layer_name) -> None:
        self.each_element("layer", items, lambda item:
                          self.set_element_layer(item, layer_name))

    # ── Truss docking ─────────────────────────────────────────────────

    def get_stage_element(self, element_id):
        return next(
            (e for e in (getattr(self.config, 'stage_elements', []) or [])
             if e.element_id == element_id), None)

    def lamps_on(self, element):
        """The lamps that hang on a truss."""
        return [item for item in self.fixtures.values()
                if element.element_id
                and item.docked_to == element.element_id]

    def handle_fixture_drop(self, fixture_item, pass_trusses=False):
        """Dock or undock a lamp where it is (gui/stage_move.py has the
        rules)."""
        twice = take_all(self, numbered(self, {fixture_item: docking_at(
            self, fixture_item, fixture_item.pos(), pass_trusses)}))
        self.apply_layer_visibility()
        self.say(twice)

    # ── Numbers ───────────────────────────────────────────────────────

    def number_fixtures(self, lamps) -> None:
        """The user has fixtures numbered, see gui/fixture_numbering.py."""
        said = number_lamps(self, self.config, self.rig_undo, lamps)
        for item in self.fixtures.values():
            item.number = item.fixture.number
        self.save_positions_to_config()
        self.viewport().update()
        self.say(said)

    def set_number(self, item, number) -> None:
        """The user gives a fixture a number, None for none."""
        with self.rig_undo.step("set number", [item.fixture],
                                run=("number", id(item.fixture))):
            item.number = number
            self.save_positions_to_config()
        self.viewport().update()
        self.say(double_note(self.config, [item.fixture]))

    # ── Moving ────────────────────────────────────────────────────────

    def drag_to(self, item, place, pass_trusses=False):
        """The mouse holds ``item`` at ``place``. The item goes there, or
        to the grid point next to it, and all that is selected with it goes
        by the same distance."""
        if self._drag is None:
            self._click = None
            self._drag = Move(self, [item, *self.scene.selectedItems()])
        self._drag.show(self.snap_to_grid_position(place)
                        - self._drag.starts[item], pass_trusses)

    def drop(self, pass_trusses=False) -> bool:
        """The mouse lets go. Returns whether anything was dragged."""
        drag, self._drag = self._drag, None
        if drag is None:
            return False
        drag.show(drag.way, pass_trusses)
        drag.drop()
        return drag.moved

    def forget_drag(self) -> None:
        """The item in the hand is gone from the plan."""
        drag, self._drag = self._drag, None
        if drag is not None:
            drag.give_up()

    def turn_stage_element(self, item, degrees):
        """Turn an element clockwise about its centre. The lamps that hang
        on it keep their places on it and turn along."""
        if not round(degrees, 6):
            return      # nor do the lamps leave the default of their group
        with self.rig_undo.step("turn", [item.element]):
            self._turn_with_lamps(item, degrees)
            self.save_positions_to_config()

    def _turn_with_lamps(self, item, degrees):
        element = item.element
        # Rounded: a typed 30 is no 30.000000000000004 in the file.
        item.set_geometry(
            rotation=round(element.rotation + degrees, 6) % 360)
        turn, centre = QtGui.QTransform().rotate(degrees), item.pos()
        for lamp in self.lamps_on(element):
            lamp.setPos(centre + turn.map(lamp.pos() - centre))
            lamp.mounting, lamp.rotation_angle, lamp.pitch, lamp.roll = \
                turn_orientation(lamp.mounting, lamp.rotation_angle,
                                 lamp.pitch, lamp.roll, degrees)
            lamp.orientation_uses_group_default = False
            lamp.update()

    def resize_stage_element(self, item, width_m, depth_m, height_m=None):
        """Resize an element, and give a tower another height. Lamps that
        would hang beyond an end of the shorter truss move to that end, and
        the app says how many. On a ring they go along with it. All others
        stay where they are (TrussShape.place_after)."""
        with self.rig_undo.step("resize", [item.element]):
            said = [self._resize_with_lamps(item, width_m, depth_m)]
            self.save_positions_to_config()
            if height_m is not None and height_m != item.element.z_height:
                said.append(self._raise_truss(item.element, height_m))
        self.say(*said)

    def say(self, *texts) -> None:
        texts = list(filter(None, texts))
        if self._said is not None:      # told together, see each_element
            self._said += texts
        elif texts:
            self.notice.emit(" · ".join(texts))

    def _resize_with_lamps(self, item, width_m, depth_m) -> str:
        """Returns what to tell the user, "" for nothing."""
        element = item.element
        if (width_m, depth_m) == (element.width, element.depth):
            return ""       # nor does a lamp beside the metal move
        if not is_truss(element.kind):
            item.set_size(width_m, depth_m)
            return ""
        before = shape_of(element)
        places = {lamp: on_truss(item, lamp.pos())
                  for lamp in self.lamps_on(element)}
        item.set_size(width_m, depth_m)
        after = shape_of(element)
        if element.kind == "truss-corner":      # its joint stays
            item.setPos(place_on(item, (after.width - before.width) / 2,
                                 (after.depth - before.depth) / 2))
        moved = 0
        for lamp, place in places.items():
            there, gave_way = before.place_after(*place, after)
            goal = place_on(item, *there)
            if (goal - lamp.pos()).manhattanLength() > 0.01:
                lamp.setPos(goal)
                moved += gave_way
        if not moved:
            return ""
        return (QCoreApplication.translate(
            "StageView", "{0} fixture(s) moved to the end of the truss.")
            if element.kind in ("truss-straight", "truss-corner")
            else QCoreApplication.translate(
                "StageView", "{0} fixture(s) moved onto the truss.")
        ).format(moved)

    def set_truss_height(self, element, z_m):
        """Change a truss's hang height; the lamps that hang on it go
        along. On a tower they stay, those above a lower top come down to
        it, and the app says how many. Its layer keeps showing the height as
        long as it was the same and no other truss is on it."""
        with self.rig_undo.step("height", [element]):
            said = self._raise_truss(element, z_m)
        self.say(said)

    def _raise_truss(self, element, z_m) -> str:
        """Returns what to tell the user, "" for nothing."""
        layer = self.config.get_stage_layer(element.layer)
        if (layer is not None and layer.z_height == element.z_height
                and not any(other is not element and is_truss(other.kind)
                            and other.layer == layer.name
                            for other in self.config.stage_elements)):
            layer.z_height = z_m
            self.layers_changed.emit()
        going = goes_with(element, z_m)
        element.z_height = z_m
        lamps = [lamp for lamp in self.lamps_on(element)
                 if going(lamp.z_height)]
        for fixture_item in lamps:
            fixture_item.z_height = z_m
            fixture_item.z_uses_group_default = False
            fixture_item.update()
        self.save_positions_to_config()
        return self.came_down(element, len(lamps))

    @staticmethod
    def came_down(element, count: int) -> str:
        """What to say when ``count`` lamps moved with the height of an
        element: only on a tower that is no matter of course."""
        if not count or not is_tower(element.kind):
            return ""
        return QCoreApplication.translate(
            "StageView", "{0} fixture(s) on {1} moved down to its top.").format(
                count, name_of(element))

    def height_for(self, lamp, z_m: float) -> float:
        """The height a lamp gets when the user sets ``z_m``: on a tower no
        more than its top, and the app says so."""
        height = height_set(self.config, lamp, lamp.z_height, z_m)
        if height < z_m - 1e-6:
            truss = self.get_stage_element(lamp.docked_to)
            self.notice.emit(QCoreApplication.translate(
                "StageView", "{0} is {1:g} m high.").format(
                    name_of(truss), truss.z_height))
        return height

    def assign_selected_to_layer(self, layer_name):
        """Assign the selected fixtures to a stage layer ('' clears).
        Elements that are selected with them go there first: so a truss
        keeps its lamps.

        A layer is a Z-plane: assignment snaps the fixture's Z to the
        layer's height (as an explicit per-fixture value). Clearing the
        assignment leaves Z untouched. A docked fixture that gets another
        layer than its truss no longer hangs on that truss; one that gets
        the layer of its truss keeps hanging, at the height of the truss
        (on a tower at its own).
        """
        selected = self.get_selected_fixtures()
        elements = self.selected_elements()
        with self.rig_undo.step("layer", [
                *(i.fixture for i in selected),
                *(i.element for i in elements)]):
            for item in elements:
                self.set_element_layer(item, layer_name)
            self._assign_to_layer(selected, layer_name)

    def _assign_to_layer(self, fixture_items, layer_name):
        for fixture_item in fixture_items:
            for name, value in put_on(self.config, fixture_item,
                                      fixture_item.z_height,
                                      layer_name).items():
                setattr(fixture_item, name, value)
            fixture_item.update()
        self.save_positions_to_config()
        self.apply_layer_visibility()

    def set_snap_to_grid(self, enabled):
        """Whether what is dragged or placed from now on goes to the
        grid. Nothing moves by switching it."""
        self.snap_enabled = enabled

    def snap_to_grid_position(self, pos):
        """Convert a position to the nearest grid point if snapping is enabled"""
        if not self.snap_enabled:
            return pos

        # Convert position to center-based meters
        x_m, y_m = self.pixels_to_meters(pos.x(), pos.y())

        # Snap to nearest grid point
        x_m = round(x_m / self.grid_size_m) * self.grid_size_m
        y_m = round(y_m / self.grid_size_m) * self.grid_size_m

        # Convert back to pixels
        x_px, y_px = self.meters_to_pixels(x_m, y_m)
        return QtCore.QPointF(x_px, y_px)

    def add_spot(self, x_m=0.0, y_m=0.0, z_m=0.0):
        """Add a new spot to the stage

        Args:
            x_m: X position in meters (0 = center)
            y_m: Y position in meters (0 = center)
            z_m: Z height in meters (default 0.0)
        """
        spot_name = f"Spot{self.spot_counter}"
        spot = SpotItem(name=spot_name)
        spot.z_height = z_m

        # Convert center-based meters to pixels
        x_px, y_px = self.meters_to_pixels(x_m, y_m)
        spot.setPos(x_px, y_px)

        self.scene.addItem(spot)
        self.spots[spot_name] = spot
        self.spot_counter += 1

        # Add to configuration with center-based coordinates
        if self.config:
            mark = Spot(name=spot_name, x=x_m, y=y_m, z=z_m)
            with self.rig_undo.step("add", [mark]):
                self.config.spots[spot_name] = mark
        self.spots_changed.emit()
        return spot

    def _may_delete_marks(self, names) -> bool:
        """Asks when a song aims at one of the marks."""
        aiming = sum(map(self.config.blocks_aiming_at_spot, names)) \
            if self.config else 0
        if aiming:
            yes = QtWidgets.QMessageBox.StandardButton.Yes
            if QtWidgets.QMessageBox.question(
                    self, QCoreApplication.translate(
                        "StageView", "Delete Mark?"),
                    QCoreApplication.translate(
                        "StageView",
                        "{0} movement block(s) in the songs aim at {1}.\n"
                        "\nDelete anyway? They then use the position stored "
                        "in the block instead.").format(
                            aiming, ", ".join(names)),
                    yes | QtWidgets.QMessageBox.StandardButton.No,
                    QtWidgets.QMessageBox.StandardButton.No) != yes:
                return False
        return True

    def delete_spots(self, names) -> None:
        """The user deletes marks."""
        self.delete_elements((), names)

    def remove_spot(self, name: str) -> bool:
        """Remove a single mark by name (scene, model and config)."""
        spot = self.spots.pop(name, None)
        if spot is None:
            return False
        # First from the project: a mark in the hand ends its step when it
        # leaves the plan.
        if self.config and name in getattr(self.config, "spots", {}):
            del self.config.spots[name]
        self.scene.removeItem(spot)
        self.spots_changed.emit()
        return True

    def rename_spot(self, old_name: str, new_name: str) -> bool:
        """Rename a mark. Returns False on empty/duplicate/unknown name."""
        new_name = (new_name or "").strip()
        if not new_name or old_name not in self.spots:
            return False
        if new_name == old_name:
            return True
        if new_name in self.spots:
            return False  # would collide with another mark
        known = self.config and old_name in getattr(self.config, "spots", {})
        with self.rig_undo.step(
                "rename", [self.config.spots[old_name]] if known else ()
                ) as step:
            if known and step is not None:
                step.parts.append(MarkName(
                    self.config, old_name, new_name, self.spot_renamed.emit,
                    self.rig_undo.keep_aims_outside))
            self._rename_mark(old_name, new_name)
        return True

    def _rename_mark(self, old_name, new_name):
        spot = self.spots.pop(old_name)
        spot.prepareGeometryChange()  # boundingRect depends on the label
        spot.name = new_name
        self.spots[new_name] = spot
        spot.update()
        if self.config and old_name in getattr(self.config, "spots", {}):
            self.config.rename_spot(old_name, new_name)
        self.spot_renamed.emit(old_name, new_name)
        self.spots_changed.emit()

    def set_mark_heights(self, names, z_m, run=None) -> None:
        """The user gives marks a height: one step, and what aims at them
        follows. ``run``: a held arrow of a field is one step."""
        items = [self.spots[name] for name in names if name in self.spots]
        marks = [self.model_of(item) for item in items]
        with self.rig_undo.step("height", marks, run=run and (
                "mark", run, *sorted(map(id, marks)))):
            for item in items:
                item.z_height = z_m
                item.update()
            self.save_positions_to_config()

    def selected_marks(self) -> list:
        return [item for item in self.scene.selectedItems()
                if isinstance(item, SpotItem)]

    def updateStage(self, width_m=None, depth_m=None):
        """Update stage dimensions"""
        if width_m is not None:
            self.stage_width_m = width_m
        if depth_m is not None:
            self.stage_depth_m = depth_m

        # Convert to pixels
        width_px = self.stage_width_m * self.pixels_per_meter
        depth_px = self.stage_depth_m * self.pixels_per_meter

        # Calculate total size including padding
        total_width = width_px + (2 * self.padding)
        total_depth = depth_px + (2 * self.padding)

        # Update scene rect with padding
        self.scene.setSceneRect(0, 0, total_width, total_depth)
        # Qt lets nobody look beyond this. With room all around the middle
        # can be anywhere, also beside the stage.
        self.setSceneRect(self.scene.sceneRect().adjusted(
            -self.ROOM, -self.ROOM, self.ROOM, self.ROOM))

        # Re-fit so a dimension change always lands on a clean baseline.
        self.fit_to_stage()

    #: How far beyond the stage the view can be moved, in scene pixels.
    ROOM = 1e5

    def everything(self) -> QtCore.QRectF:
        """The stage with its numbers, and what stands beside it, with room
        for the labels there. What a hidden layer hides does not count."""
        stage, room = self.scene.sceneRect(), self.padding
        all_of_it = QtCore.QRectF(stage)
        for item in (*self.fixtures.values(), *self.spots.values(),
                     *self.stage_element_items):
            if item.isVisible():
                box = item.shape().boundingRect().translated(item.pos())
                if not stage.contains(box):
                    all_of_it |= box.adjusted(-room, -room / 2, room, room)
        return all_of_it

    def fit_to_stage(self):
        """Reset zoom + pan so that the stage and everything placed beside
        it fits in the viewport.

        Public so the Stage tab's ``Fit View`` button and ``F`` shortcut
        can call it directly. Also used by ``updateStage`` whenever the
        scene rect changes.
        """
        everything = self.everything()
        self._fitted = everything, self.contentsRect().size()
        self._moved = False
        self.resetTransform()
        self._zoom = 1.0
        self.fitInView(everything,
                       QtCore.Qt.AspectRatioMode.KeepAspectRatio)
        # On whole pixels as Qt centres a scene in a larger view: another
        # pixel would blur the thin lines in another way.
        size, now = self._fitted[1], self.viewportTransform()
        shown = self.transform().mapRect(everything).center()
        self._scroll_by(now.dx() - int(size.width() // 2 - shown.x()),
                        now.dy() - int(size.height() // 2 - shown.y()))
        self.viewport().update()

    def _scroll_by(self, right: float, down: float) -> None:
        for bar, way in ((self.horizontalScrollBar(), right),
                         (self.verticalScrollBar(), down)):
            bar.setValue(bar.value() + round(way))

    def _user_moved(self) -> None:
        """The user chose what the view shows: it stays that way."""
        self._moved = True
        self._middle = self.mapToScene(self.viewport().rect().center())

    def updateGrid(self, visible=None, size_m=None):
        """Update grid properties"""
        if visible is not None:
            self.grid_visible = visible
        if size_m is not None:
            self.grid_size_m = size_m
        self.viewport().update()

    def paintEvent(self, event):
        self.find_stacks()
        self.labels.follow()
        with hold_theme():
            super().paintEvent(event)

    def drawForeground(self, painter, rect):
        """The texts, over everything else."""
        self.labels.draw(painter)

    def label_colors(self) -> tuple:
        """Of the names, of what is less important, and of the ground they
        stand on."""
        ground = QColor(self.stageFillColor)
        ground.setAlpha(170)
        return self.fixtureTextColor, self.stageLabelColor, ground

    def drawBackground(self, painter, rect):
        """Draw stage and grid with dimension labels.

        Colours come from QSS via the ``stageOutlineColor`` /
        ``stageFillColor`` / ``stageGridColor`` qproperties — see the
        ``StageView { ... }`` block in each theme stylesheet. Centre
        axes (red/blue) below stay hardcoded; they're "data" colours,
        not theme chrome.
        """
        super().drawBackground(painter, rect)

        width_px = self.stage_width_m * self.pixels_per_meter
        depth_px = self.stage_depth_m * self.pixels_per_meter
        stage = QtCore.QRectF(self.padding, self.padding, width_px, depth_px)
        center_x_px, center_y_px = stage.center().x(), stage.center().y()

        # Draw stage outline with padding
        painter.setPen(QtGui.QPen(self._stage_outline_color, 2))
        painter.setBrush(QtGui.QBrush(self._stage_fill_color))
        painter.drawRect(stage)

        # Draw grid if enabled
        if self.grid_visible:
            # Theme-aware secondary tone
            pen = QtGui.QPen(self._stage_grid_color, 1)
            # As thin at every zoom, like the lines of the trusses.
            pen.setCosmetic(True)
            painter.setPen(pen)
            for x in self._grid_lines(center_x_px, width_px):
                painter.drawLine(QtCore.QLineF(
                    x, stage.top(), x, stage.bottom()))
            for y in self._grid_lines(center_y_px, depth_px):
                painter.drawLine(QtCore.QLineF(
                    stage.left(), y, stage.right(), y))

            # Centre axes. Hues still match the 3D visualizer's X=red /
            # Y=blue so the two views stay cross-readable, but per the
            # North Star stage plan (card 5a) they are quiet 1px dashed
            # marks instead of the old loud 2px lines.
            x_axis = QtGui.QColor(PAINTED["plan_axis_red"])
            x_axis.setAlpha(90)
            pen = QtGui.QPen(x_axis, 1, QtCore.Qt.PenStyle.DashLine)
            pen.setCosmetic(True)
            painter.setPen(pen)
            painter.drawLine(QtCore.QLineF(
                stage.left(), center_y_px, stage.right(), center_y_px))

            y_axis = QtGui.QColor(PAINTED["plan_axis_blue"])
            y_axis.setAlpha(90)
            pen = QtGui.QPen(y_axis, 1, QtCore.Qt.PenStyle.DashLine)
            pen.setCosmetic(True)
            painter.setPen(pen)
            painter.drawLine(QtCore.QLineF(
                center_x_px, stage.top(), center_x_px, stage.bottom()))

        # AUDIENCE marker at the front edge, drawn along the BOTTOM band
        # of the plan (negative Y = front now maps to the bottom).
        font, *word = self._audience()
        painter.setFont(font)
        painter.setPen(QtGui.QPen(self._stage_label_color, 1))
        painter.drawText(*word)

        # Draw dimension labels
        self._draw_dimension_labels(painter, width_px, depth_px, center_x_px, center_y_px)

    def _audience(self) -> tuple:
        """The word at the front edge: its font, room, place and text."""
        from gui.typography import mono_font
        return (mono_font(8, tracking_em=0.2), QtCore.QRectF(
            self.padding,
            self.padding + self.stage_depth_m * self.pixels_per_meter + 4,
            self.stage_width_m * self.pixels_per_meter, self.padding - 4),
            QtCore.Qt.AlignmentFlag.AlignHCenter
            | QtCore.Qt.AlignmentFlag.AlignBottom,
            QCoreApplication.translate("StageView", "A U D I E N C E"))

    def audience_rect(self) -> QtCore.QRect:
        """Where that word is in the view while everything is fitted into
        it. Also right while the view gets another size, before it is
        fitted anew."""
        font, *word = self._audience()
        rect = QtGui.QFontMetricsF(font, self.viewport()).boundingRect(*word)
        room, (scene, size) = self.contentsRect(), self._fitted
        if size != room.size():
            scene = self.everything()
        # fitInView leaves 2 pixels on each side.
        scale = max(0.0, min((room.width() - 4) / scene.width(),
                             (room.height() - 4) / scene.height()))
        middle = QtCore.QRectF(room).center()
        return QtCore.QRectF(
            middle + (rect.topLeft() - scene.center()) * scale,
            rect.size() * scale).toAlignedRect()

    def _grid_lines(self, centre_px, length_px):
        """Where the grid lines cross an edge of the stage: from its
        centre outwards, as snap_to_grid_position counts."""
        step = self.grid_size_m * self.pixels_per_meter
        if step <= 0:
            return []
        reach = int(length_px / 2 / step + 1e-6)
        return [centre_px + n * step for n in range(-reach, reach + 1)]

    def _draw_dimension_labels(self, painter, width_px, depth_px, center_x_px, center_y_px):
        """Draw dimension labels at the edges of the stage"""
        # Mono readout font per the design system (was hardcoded Arial).
        from gui.typography import mono_font
        painter.setFont(mono_font(7))
        painter.setPen(QtGui.QPen(self._stage_label_color, 1))

        # Calculate label interval (use 1m intervals, or 0.5m for small stages)
        label_interval_m = 1.0
        if self.stage_width_m <= 4 or self.stage_depth_m <= 4:
            label_interval_m = 0.5

        label_interval_px = int(label_interval_m * self.pixels_per_meter)

        # Draw X-axis labels (TOP edge) - from center outward. The plan
        # was flipped so the audience sits at the bottom; the X meter
        # numbers move up into the top padding band (where AUDIENCE used
        # to sit) and the AUDIENCE marker owns the bottom band.
        half_width_m = self.stage_width_m / 2
        x_label_y = self.padding - 20  # inside the top padding band

        # Draw labels from center to the right
        x_m = 0.0
        while x_m <= half_width_m + 0.01:  # Small epsilon for floating point
            x_px = center_x_px + x_m * self.pixels_per_meter
            if x_px <= self.padding + width_px + 1:
                label = f"{x_m:.1f}" if x_m != int(x_m) else f"{int(x_m)}"
                # Draw at top
                painter.drawText(
                    int(x_px) - 15,
                    x_label_y,
                    30, 15,
                    QtCore.Qt.AlignmentFlag.AlignCenter,
                    label
                )
            x_m += label_interval_m

        # Draw labels from center to the left (negative values)
        x_m = -label_interval_m
        while x_m >= -half_width_m - 0.01:
            x_px = center_x_px + x_m * self.pixels_per_meter
            if x_px >= self.padding - 1:
                label = f"{x_m:.1f}" if x_m != int(x_m) else f"{int(x_m)}"
                # Draw at top
                painter.drawText(
                    int(x_px) - 15,
                    x_label_y,
                    30, 15,
                    QtCore.Qt.AlignmentFlag.AlignCenter,
                    label
                )
            x_m -= label_interval_m

        # Draw Y-axis labels (left edge) - from center outward
        half_depth_m = self.stage_depth_m / 2

        # Draw labels from center to the top (positive Y = back). The Y
        # axis is flipped, so positive Y now maps toward the top edge.
        y_m = 0.0
        while y_m <= half_depth_m + 0.01:
            y_px = center_y_px - y_m * self.pixels_per_meter
            if y_px >= self.padding - 1:
                label = f"{y_m:.1f}" if y_m != int(y_m) else f"{int(y_m)}"
                # Draw at left
                painter.drawText(
                    2,
                    int(y_px) - 8,
                    self.padding - 4, 16,
                    QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter,
                    label
                )
            y_m += label_interval_m

        # Draw labels from center to the bottom (negative Y = front /
        # audience). The Y axis is flipped, so negative Y maps downward.
        y_m = -label_interval_m
        while y_m >= -half_depth_m - 0.01:
            y_px = center_y_px - y_m * self.pixels_per_meter
            if y_px <= self.padding + depth_px + 1:
                label = f"{y_m:.1f}" if y_m != int(y_m) else f"{int(y_m)}"
                # Draw at left
                painter.drawText(
                    2,
                    int(y_px) - 8,
                    self.padding - 4, 16,
                    QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter,
                    label
                )
            y_m -= label_interval_m

    def resizeEvent(self, event):
        """The window or a splitter gave the view another size. What the
        user has zoomed or moved to stays, with the same middle."""
        super().resizeEvent(event)
        if self._moved:
            self.centerOn(self._middle)
        else:
            self.fit_to_stage()

    def changeEvent(self, event):
        """Repaint when the active QSS theme changes.

        ``ThemeManager.apply`` re-polishes every widget after swapping
        the stylesheet, which fires ``QEvent.StyleChange`` here. The
        ``qproperty-*`` setters already nudge the viewport when QSS
        pushes new colours, but theme switches that don't actually
        change a colour (e.g. flipping back to the same theme) still
        benefit from a defensive repaint — and it costs nothing.
        """
        super().changeEvent(event)
        if event.type() == QtCore.QEvent.Type.StyleChange:
            self._on_theme_color_changed()

    def set_aim_mode(self, enabled: bool) -> None:
        """Toggle click-to-aim: left clicks report stage coordinates via
        aim_clicked instead of selecting/rubber-banding. Space+pan and
        the wheel zoom keep working so the user can line up the click."""
        self.aim_mode = bool(enabled)
        if self.aim_mode:
            self.viewport().setCursor(QtCore.Qt.CursorShape.CrossCursor)
        else:
            self.viewport().unsetCursor()

    def mousePressEvent(self, event):
        """Handle mouse press for rubber band selection and context menu."""
        # Space + left-drag pans the view. Intercepted before any of the
        # rubber-band / item-selection / context-menu branches so the
        # pan gesture wins cleanly even when the press lands on a
        # fixture (otherwise Space+drag on a hanging MH would start a
        # fixture-drag instead of a pan).
        if (event.button() == QtCore.Qt.MouseButton.LeftButton
                and self._space_held):
            self._panning = True
            self._pan_anchor = event.pos()
            self.viewport().setCursor(QtCore.Qt.CursorShape.ClosedHandCursor)
            event.accept()
            return

        # Click-to-aim: consume the left click and report the stage
        # coordinate (after the pan branch, so Space+drag still pans in
        # aim mode; before item selection, so the click aims even when
        # it lands on a fixture symbol).
        if (event.button() == QtCore.Qt.MouseButton.LeftButton
                and self.aim_mode):
            # Honour Snap to grid, like dragging a fixture or a mark
            # does - a mark placed off-grid next to snapped rig geometry
            # is just wrong (2026-08-09).
            scene_pos = self.snap_to_grid_position(
                self.mapToScene(event.pos()))
            x_m, y_m = self.pixels_to_meters(scene_pos.x(), scene_pos.y())
            keep_z = bool(event.modifiers()
                          & QtCore.Qt.KeyboardModifier.ShiftModifier)
            self.aim_clicked.emit(x_m, y_m, keep_z)
            event.accept()
            return

        if event.button() == QtCore.Qt.MouseButton.LeftButton:
            # Empty space is also where only locked items are.
            self._pressed(event)
            item_at_pos = self._meant
            if item_at_pos is None:
                # Start rubber band selection on empty space
                self._rubber_band_origin = event.pos()
                if self._rubber_band is None:
                    self._rubber_band = QtWidgets.QRubberBand(
                        QtWidgets.QRubberBand.Shape.Rectangle, self
                    )
                self._rubber_band.setGeometry(QtCore.QRect(self._rubber_band_origin, QtCore.QSize()))
                self._rubber_band.show()
                self._is_rubber_band_selecting = True

                # Clear selection if not holding Ctrl
                if not (event.modifiers() & QtCore.Qt.KeyboardModifier.ControlModifier):
                    self.scene.clearSelection()
            else:
                # Clicking on an item - let default behavior handle it
                # But handle Ctrl+click for toggle selection
                if event.modifiers() & QtCore.Qt.KeyboardModifier.ControlModifier:
                    if isinstance(item_at_pos, (*self.STACKED,
                                                StageElementItem)):
                        item_at_pos.setSelected(not item_at_pos.isSelected())
                        event.accept()
                        return

        elif event.button() == QtCore.Qt.MouseButton.RightButton:
            # The menu comes with contextMenuEvent; the selection stays.
            event.accept()
            return

        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event):
        """The second of two quick clicks is a click like the first."""
        if event.button() == QtCore.Qt.MouseButton.LeftButton \
                and not self._space_held and not self.aim_mode:
            self._pressed(event)
        super().mouseDoubleClickEvent(event)

    def mouseMoveEvent(self, event):
        """Handle mouse move for rubber band selection or panning."""
        if self._wheel is not None and not self._is_near(
                self._wheel[0], event.pos()):
            self._wheel = None
        if self._panning:
            # Translate the view's transform directly. ``delta`` is in
            # widget pixels; QGraphicsView.translate expects scene
            # units, so divide by the current scale (m11 == m22 since
            # we only do uniform zoom).
            #
            # AnchorUnderMouse (set in __init__ for cursor-anchored
            # zooming) also fires on translate() and tries to keep the
            # point under the cursor fixed in the viewport — the exact
            # opposite of what a pan should do. Without swapping to
            # NoAnchor for the translate, the resulting pan speed
            # scales with zoom level (slower when zoomed out, way too
            # fast when zoomed in) because the anchor compensation
            # adds back a scale-dependent offset on top of our shift.
            delta = event.pos() - self._pan_anchor
            self._pan_anchor = event.pos()
            scale = self.transform().m11()
            if scale != 0:
                prev_anchor = self.transformationAnchor()
                self.setTransformationAnchor(
                    QtWidgets.QGraphicsView.ViewportAnchor.NoAnchor
                )
                self.translate(delta.x() / scale, delta.y() / scale)
                self.setTransformationAnchor(prev_anchor)
                self._user_moved()
            event.accept()
            return
        if self._is_rubber_band_selecting and self._rubber_band is not None:
            self._rubber_band.setGeometry(
                QtCore.QRect(self._rubber_band_origin, event.pos()).normalized()
            )
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        """Handle mouse release to complete rubber band selection or pan."""
        if self._panning and event.button() == QtCore.Qt.MouseButton.LeftButton:
            self._panning = False
            self._pan_anchor = None
            # Back to OpenHand if Space is still held, else default cursor.
            if self._space_held:
                self.viewport().setCursor(QtCore.Qt.CursorShape.OpenHandCursor)
            else:
                self.viewport().unsetCursor()
            event.accept()
            return
        if event.button() == QtCore.Qt.MouseButton.LeftButton and self._is_rubber_band_selecting:
            if self._rubber_band is not None:
                # Get the selection rectangle in scene coordinates
                rubber_rect = self._rubber_band.geometry()
                scene_rect = self.mapToScene(rubber_rect).boundingRect()

                # Select all items within the rectangle
                items_in_rect = self.scene.items(scene_rect)
                for item in items_in_rect:
                    if isinstance(item, (FixtureItem, SpotItem)):
                        item.setSelected(True)
                # An element is large, and lamps stand on it: only when the
                # frame goes all around it.
                for item in self.scene.items(
                        scene_rect,
                        QtCore.Qt.ItemSelectionMode.ContainsItemShape):
                    if isinstance(item, StageElementItem):
                        item.setSelected(True)      # not a locked one

                self._rubber_band.hide()
                if max(rubber_rect.width(), rubber_rect.height()) \
                        < QtWidgets.QApplication.startDragDistance():
                    self._say_locked(event.position().toPoint())
            self._is_rubber_band_selecting = False
            self._rubber_band_origin = None
        elif event.button() == QtCore.Qt.MouseButton.LeftButton:
            super().mouseReleaseEvent(event)
            if self._click is not None:
                self._clicked()
            self._meant = self._click = None
        else:
            super().mouseReleaseEvent(event)

    def contextMenuEvent(self, event):
        """The menu of what is under the pointer, whatever was selected
        before. One of several selected items keeps the selection, any
        other is selected first. A locked item has no menu of its own:
        what lies below it counts, or the empty stage. The menu key asks
        for the selection."""
        self.end_drag()     # the menu takes the mouse away
        if event.reason() == event.Reason.Keyboard:
            item = next(iter((*self.get_selected_fixtures(),
                              *self.selected_elements())), None)
        else:
            item = self.thing_at(event.pos())
        if item is not None and not item.isSelected():
            self.scene.clearSelection()
            item.setSelected(True)
        if isinstance(item, StageElementItem):
            item.open_menu(self, event.globalPos())
        elif not isinstance(item, SpotItem):
            self._show_context_menu(
                event.globalPos(),
                self.get_selected_fixtures() if item is not None else [],
                item)
        event.accept()

    def _say_locked(self, point) -> None:
        """A click on an element that did nothing: say why."""
        if self.elements_locked and any(
                isinstance(item, StageElementItem) and not item.ghosted
                for item in self.items(point)):
            self.say(QCoreApplication.translate(
                "StageView", "The elements are locked (LOCK ELEMENTS)."))

    def add_lock_entry(self, menu, does: dict) -> None:
        """"Lock elements", ticked while they are."""
        action = menu.addAction(QCoreApplication.translate(
            "StageView", "Lock elements"))
        action.setCheckable(True)
        action.setChecked(self.elements_locked)
        does[action] = lambda locked=not self.elements_locked: \
            self.set_elements_locked(locked)

    def _show_context_menu(self, global_pos, selected_fixtures, clicked=None):
        """The menu for the given fixtures, of which ``clicked`` is under
        the mouse, or without any that of the empty stage."""
        menu = QtWidgets.QMenu(self)

        # Set Orientation action
        orientation_action = None
        if selected_fixtures:
            orientation_action = menu.addAction(QCoreApplication.translate(
                "StageView", "Set Orientation..."))

        # Assign to Layer submenu — only offered once layers exist.
        layer_actions = {}
        clear_layer_action = None
        if selected_fixtures and self.config and self.config.stage_layers:
            layer_menu = menu.addMenu(QCoreApplication.translate(
                "StageView", "Assign to Layer"))
            # assign_selected_to_layer takes the elements along.
            present = {item.layer for item in selected_fixtures} | {
                item.element.layer for item in self.selected_elements()}
            for layer in self.config.layers_by_height():
                action = layer_menu.addAction(f"{layer.name} ({layer.z_height:g} m)")
                strike_hidden(action, layer)
                tick_layer(action, present == {layer.name})
                layer_actions[action] = layer.name
            layer_menu.addSeparator()
            clear_layer_action = layer_menu.addAction(QCoreApplication.translate(
                "StageView", "None"))
            tick_layer(clear_layer_action, present == {""})

        menu.addSeparator()

        arranging, duplicate_action = {}, None
        if selected_fixtures:
            arranging = stage_arrange.add_entries(
                menu, self, selected_fixtures, clicked)
            duplicate_action = menu.addAction(QCoreApplication.translate(
                "StageView", "Duplicate..."))
            self.show_key(duplicate_action, self.DUPLICATE)
            menu.addSeparator()

        number_action = None
        if not selected_fixtures and self.config and self.config.fixtures:
            number_action = menu.addAction(QCoreApplication.translate(
                "StageView", "Number all fixtures"))
            menu.addSeparator()
        if not selected_fixtures and self.stage_element_items:
            self.add_lock_entry(menu, arranging)
            menu.addSeparator()

        # Select All action
        select_all_action = menu.addAction(QCoreApplication.translate(
            "StageView", "Select All Fixtures"))
        self.show_key(select_all_action,
                      QtGui.QKeySequence.StandardKey.SelectAll)

        # Deselect All action
        deselect_action = menu.addAction(QCoreApplication.translate(
            "StageView", "Deselect All"))
        select_all_action.setEnabled(bool(self.fixtures))
        deselect_action.setEnabled(bool(self.scene.selectedItems()))

        # Execute menu
        action = menu.exec(global_pos)

        if action is None:
            return
        if action == orientation_action:
            # Emit signal to open orientation dialog
            self.set_orientation_requested.emit(selected_fixtures)
        elif action in layer_actions:
            self.assign_selected_to_layer(layer_actions[action])
        elif clear_layer_action is not None and action == clear_layer_action:
            self.assign_selected_to_layer("")
        elif action in arranging:
            arranging[action]()
        elif action == duplicate_action:
            self.duplicate_selected()
        elif action == number_action:
            self.number_fixtures(self.config.fixtures)
        elif action == select_all_action:
            self.select_all_fixtures()
        elif action == deselect_action:
            self.scene.clearSelection()

    @staticmethod
    def show_key(action, key) -> None:
        """The menu names the key; keyPressEvent answers it."""
        action.setShortcutContext(QtCore.Qt.ShortcutContext.WidgetShortcut)
        action.setShortcut(QtGui.QKeySequence(key))
        action.setShortcutVisibleInContextMenu(True)

    def select_all_fixtures(self) -> None:
        """All that can be reached: not hidden, not locked. While a layer
        is active only what is on it, not the lamps that could be hung
        there."""
        self.select_models([item.fixture for item in
                            stage_arrange.reachable(self.fixtures.values())
                            if not item.loose])

    def duplicate_selected(self) -> None:
        """Asks how many copies of the selected fixtures and elements, how
        far apart, and with the fixtures on a truss or without them."""
        from gui.dialogs.duplicate_dialog import DuplicateDialog
        items = stage_arrange.movers(self, [
            *self.get_selected_fixtures(), *self.selected_elements()])
        if not items:
            return
        dialog = DuplicateDialog(
            items, *stage_arrange.distance_for(self, items), self,
            hung=sum(len(self.lamps_on(item.element)) for item in items
                     if isinstance(item, StageElementItem)))
        try:
            if dialog.exec() == QtWidgets.QDialog.DialogCode.Accepted:
                stage_arrange.duplicate(self, items, *dialog.values(),
                                        dialog.with_lamps())
        finally:
            dialog.deleteLater()

    def spread_on(self, truss_item) -> None:
        """The lamps that hang on a truss, evenly over its length."""
        stage_arrange.spread_along(
            self, truss_item, self.to_spread_on(truss_item))

    def to_spread_on(self, truss_item) -> list:
        return stage_arrange.reachable(self.lamps_on(truss_item.element))

    def wheelEvent(self, event):
        """Handle wheel for: Shift+wheel ⇒ the height of the selected
        fixtures, or of the one under the mouse; plain wheel ⇒ zoom around
        the cursor, but nothing over a fixture.
        """
        raised = self.get_selected_fixtures()
        shift = event.modifiers() & QtCore.Qt.KeyboardModifier.ShiftModifier
        if len(raised) <= 1:
            item = self._for_the_wheel(event.position().toPoint())
            raised = [item] if isinstance(item, FixtureItem) else []
            if raised and not shift:
                event.accept()
                return
        if shift and raised and event.angleDelta().y():
            z_step = 0.1 if event.angleDelta().y() > 0 else -0.1
            with self.height_step(raised):
                for fixture_item in raised:
                    fixture_item.z_height = self.height_for(
                        fixture_item, max(0.0, fixture_item.z_height + z_step))
                    # Mark that user has set a custom Z value
                    fixture_item.z_uses_group_default = False
                    fixture_item.update()

                # Save changes
                self.save_positions_to_config()
            event.accept()
            return

        # Zoom around cursor: what is under the pointer stays there.
        delta = event.angleDelta().y()
        if delta == 0:
            return
        factor = 1.15 if delta > 0 else (1.0 / 1.15)
        new_zoom = self._zoom * factor
        new_zoom = max(self._min_zoom, min(self._max_zoom, new_zoom))
        # Compute the actual factor we'll apply after clamping so
        # repeated wheel events at the limit don't drift the transform
        # away from the recorded zoom level.
        applied = new_zoom / self._zoom
        if applied != 1.0:
            point = event.position().toPoint()
            place = self.mapToScene(point)
            anchor = self.transformationAnchor()
            self.setTransformationAnchor(
                QtWidgets.QGraphicsView.ViewportAnchor.NoAnchor)
            self.scale(applied, applied)
            self.setTransformationAnchor(anchor)
            off = self.mapFromScene(place) - point
            self._scroll_by(off.x(), off.y())
            self._zoom = new_zoom
            self._user_moved()
        event.accept()

    # ── Undo ──────────────────────────────────────────────────────────

    def height_step(self, items):
        """The step of a wheel that sets the height of items: one for the
        whole run of the wheel."""
        things = [self.model_of(item) for item in items]
        return self.rig_undo.step(
            "height", things, run=("wheel", *map(id, things)))

    def model_of(self, item):
        """What an item on the plan shows: a lamp, mark or element."""
        if isinstance(item, FixtureItem):
            return item.fixture
        if isinstance(item, SpotItem):
            return self.config.spots.get(item.name) if self.config else None
        return getattr(item, "element", None)

    def _outlines_will_change(self) -> None:
        """An undo writes to the elements their items read the outline
        from (docs/qt-gotchas.md #10)."""
        for item in self.stage_element_items:
            item.prepareGeometryChange()

    def selected_models(self) -> list:
        return [self.model_of(item) for item in self.scene.selectedItems()]

    def select_models(self, things) -> bool:
        """Select what shows these lamps, marks and elements, as far as it
        can be selected. Nothing changes when none of it can."""
        wanted = set(map(id, things))
        items = [item for item in (*self.fixtures.values(),
                                   *self.spots.values(),
                                   *self.stage_element_items)
                 if id(self.model_of(item)) in wanted and item.isVisible()
                 and not item.out_of_reach]
        if not items:
            return False
        self.scene.blockSignals(True)       # once, not for each of 480
        self.scene.clearSelection()
        for item in items:
            item.setSelected(True)
        self.scene.blockSignals(False)
        self.scene.selectionChanged.emit()
        self.viewport().update()
        return True

    def mouse_is_dragging(self) -> bool:
        """A rubber band or the plan itself."""
        return self._is_rubber_band_selecting or self._panning

    def end_drag(self) -> None:
        """Let go of what the mouse holds, where it is now: the release
        will not come here any more."""
        self._click = None
        held = self.scene.mouseGrabberItem()
        if held is not None:
            if self._drag is not None:      # as it is shown
                self.drop(self._drag.pass_trusses)
            held.ungrabMouse()      # ends its step
        if self._is_rubber_band_selecting:
            self._rubber_band.hide()
            self._rubber_band_origin = None
            self._is_rubber_band_selecting = False
        if self._panning:
            self._panning = False
            self._pan_anchor = None
            self.viewport().unsetCursor()

    def _cancel_drag(self) -> None:
        """Esc: everything back to where it was, and no step."""
        drag, self._drag = self._drag, None
        drag.cancel()
        held = self.scene.mouseGrabberItem()
        if held is not None:
            held.ungrabMouse()

    def event(self, event):
        """A dialog opens in front of the window (Ctrl+S)."""
        if event.type() == QtCore.QEvent.Type.WindowBlocked:
            self.end_drag()
        return super().event(event)

    # ── Zoom / pan input ──────────────────────────────────────────────

    #: The key for Duplicate.
    DUPLICATE = "Ctrl+D"
    #: To the right and to the back, for the arrow keys.
    ARROWS = {QtCore.Qt.Key.Key_Left: (-1, 0), QtCore.Qt.Key.Key_Right: (1, 0),
              QtCore.Qt.Key.Key_Up: (0, 1), QtCore.Qt.Key.Key_Down: (0, -1)}
    #: Metres for an arrow key with Shift.
    FINE_STEP_M = 0.01

    def _arrange_key(self, event) -> bool:
        """The keys for the selected things. Only while the plan has the
        focus, so no field or list loses them. Not while the mouse holds
        something."""
        modifiers = event.modifiers() & ~QtCore.Qt.KeyboardModifier.KeypadModifier
        shift = modifiers == QtCore.Qt.KeyboardModifier.ShiftModifier
        arrow = self.ARROWS.get(event.key())
        if arrow and (shift or not modifiers):
            if self.scene.selectedItems() and not self.rig_undo.busy():
                step = self.FINE_STEP_M if shift else self.grid_size_m
                stage_arrange.nudge(self, arrow[0] * step, arrow[1] * step)
            return True
        if event.matches(QtGui.QKeySequence.StandardKey.SelectAll):
            if not self.rig_undo.busy():
                self.select_all_fixtures()
            return True
        if event.keyCombination() == QtGui.QKeySequence(self.DUPLICATE)[0]:
            if not self.rig_undo.busy():
                self.duplicate_selected()
            return True
        return False

    def keyPressEvent(self, event):
        """Track Space-held state to enable click-drag panning.

        Auto-repeat events are ignored so holding Space doesn't spam
        cursor changes. Other keys (including the global ``F`` shortcut
        for fit-view, which is owned by StageTab) fall through to the
        default handler.
        """
        # Delete removes the marks and elements selected on the plan.
        # Marks used to be deletable only from the MARKS list, and only
        # while that list held keyboard focus - so selecting a mark on the
        # plan (where you placed it, and where you are looking) and
        # pressing Delete did nothing at all (reported 2026-08-09).
        # Fixtures are deliberately NOT deleted here: that is done on the
        # Fixtures tab.
        if event.key() in (QtCore.Qt.Key.Key_Delete,
                           QtCore.Qt.Key.Key_Backspace):
            names = [name for name, item in self.spots.items()
                     if item.isSelected()]
            elements = self.selected_elements()
            if names or elements:
                if not self.rig_undo.busy():    # not one in the hand
                    self.delete_elements(elements, names)
                event.accept()
                return

        if self._arrange_key(event):
            event.accept()
            return

        if self._drag is not None:
            if event.key() == QtCore.Qt.Key.Key_Escape:
                self._cancel_drag()
                event.accept()
                return
            if event.key() == QtCore.Qt.Key.Key_Alt:
                self._drag.show(self._drag.way, True)
                event.accept()
                return

        if event.key() == QtCore.Qt.Key.Key_Space and not event.isAutoRepeat():
            self._space_held = True
            # OpenHand = "you can grab"; ClosedHand only shows during the
            # actual drag (set in mousePressEvent).
            if not self._panning:
                self.viewport().setCursor(QtCore.Qt.CursorShape.OpenHandCursor)
            event.accept()
            return
        # Page Up, Ctrl+arrow and others would scroll in Qt, with ROOM around
        # the stage far beyond everything. Panning is Space and drag.
        bars = self.horizontalScrollBar(), self.verticalScrollBar()
        before = [bar.value() for bar in bars]
        super().keyPressEvent(event)
        for bar, value in zip(bars, before):
            bar.setValue(value)

    def keyReleaseEvent(self, event):
        if self._drag is not None and event.key() == QtCore.Qt.Key.Key_Alt:
            self._drag.show(self._drag.way, False)
            event.accept()
            return
        if event.key() == QtCore.Qt.Key.Key_Space and not event.isAutoRepeat():
            self._space_held = False
            if not self._panning:
                self.viewport().unsetCursor()
            event.accept()
            return
        super().keyReleaseEvent(event)

    def focusOutEvent(self, event):
        """Drop Space-held state when focus leaves the view — otherwise
        Alt-Tabbing away while holding Space leaves us in panning-armed
        mode with no key release ever arriving."""
        if self._space_held:
            self._space_held = False
            if not self._panning:
                self.viewport().unsetCursor()
        super().focusOutEvent(event)

    def get_selected_fixtures(self):
        """Get list of currently selected FixtureItem objects."""
        return [
            item for item in self.scene.selectedItems()
            if isinstance(item, FixtureItem)
        ]

    def select_group_fixtures(self, group_name):
        """Select every selectable fixture of a group (clears first).

        Ghosted (off-active-layer) and hidden items are skipped: they
        carry no ItemIsSelectable flag, so selecting them would be a
        no-op that silently reports the wrong selection count.
        """
        self.scene.clearSelection()
        selected = []
        for fixture_item in self.fixtures.values():
            groups = getattr(fixture_item, 'groups', None)
            if groups is None:
                groups = [getattr(fixture_item, 'group', "")]
            if group_name not in groups:
                continue
            if not fixture_item.isVisible() or fixture_item.ghosted:
                continue
            fixture_item.setSelected(True)
            selected.append(fixture_item)
        return selected

