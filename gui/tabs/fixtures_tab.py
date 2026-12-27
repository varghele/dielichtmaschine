# gui/tabs/fixtures_tab.py
"""Setup > Fixtures, rebuilt to the reference screen
docs/design/screens/02-setup-fixtures.html.

Anatomy (left to right, top to bottom):

- a slim 38px action strip: DMX-conflict warning chip left (hidden when
  clean), accent "+ ADD FIXTURE" CTA right. No tab title - the shell
  subnav already names the screen.
- a 280px GROUPS panel: one row per group with a 3px left border in the
  group color, caps group name, "N FIX" mono count, a secondary role
  line, plus a dashed hint box at the bottom. Clicking a row selects
  that group's fixtures in the table.
- the display-styled patch table: # / FIXTURE / TYPE / MODE / UNI /
  ADDRESS / GROUP. Plain read-only items, group-tinted rows (low-alpha
  background brushes - allowed because the theme has no
  QTableView::item rule, see docs/qt-gotchas.md #1), red UNI/ADDRESS
  cells on DMX conflicts. GROUP shows the fixture's FULL membership
  (" · "-joined, primary first, elided with the full list in the
  tooltip) in the PRIMARY group's color; single-group rows tint in the
  primary group's colour, multi-group rows get diagonal candy stripes
  cycling through every membership's tint (primary band first).
  Membership add/remove/make-primary happens in the table's
  right-click Assign menu.
- a 380px inspector: display-caps fixture name + mono provenance,
  CAPABILITIES chip row, CHANNEL MAP mono list (both derived from the
  fixture-definition cache), the editors (name / universe / address /
  mode / primary group / role), position readout, and a Duplicate /
  Remove footer.
- a mono status strip: "N FIXTURES · M GROUPS" and per-universe usage
  ("U1 92/512 · U2 58/512").

A double-click on # edits the number of a fixture and one on LAYER opens
the layers. All other editing happens in the inspector; the table is a
display of config.fixtures (row index == config index, no sorting). Inspector
editors write straight into the config, then refresh the affected table
row(s), the DMX lint, the groups panel and the status strip.

With several rows selected the inspector is for all of them: universe, mode,
primary group and role change for each, "-" means that they differ, and name
and address are off. Another mode or universe brings free addresses along
(utils/repatch.py).
"""

import logging
import math
import time

from PyQt6 import QtWidgets, QtCore, QtGui
from PyQt6.QtWidgets import (
    QComboBox, QDialog, QFormLayout, QLineEdit,
)
from PyQt6.QtGui import QFont
from PyQt6.QtCore import QT_TRANSLATE_NOOP, QCoreApplication, Qt
from config.models import (
    Configuration, Fixture, FixtureMode, FixtureGroup, primary_group,
    primary_group_name,
)
from gui.dialog_buttons import dialog_buttons
from gui.fixture_numbering import double_note, number_lamps
from gui.group_palette import GROUP_PALETTE, saved_group_color
from gui.hidden_layers import strike_hidden
from gui.StageView import StageView
from gui.stage_arrange import came_off
from gui.stage_undo import MERGE_PAUSE_S, RigUndo
from gui.theme_tokens import THEMES
from gui.theme_style import active_tokens
from gui.ui_metrics import (
    ACTION_STRIP_HEIGHT, STATUS_STRIP_HEIGHT, TOOLBAR_BTN_WIDTH,
)
from gui.widgets.group_row_delegate import GroupRowDelegate
from gui.widgets.number_field import NumberField
from gui.widgets.place_field import PlaceField
from gui.widgets.wheel_needs_focus import wheel_needs_focus
from utils.fixture_copies import add_copy, refresh_groups, settle
from utils.fixture_numbers import doubles, number_copies
from utils.free_places import place_copies, place_new_lamps
from utils.fixture_utils import get_cached_fixture_definitions
from utils.artnet.arbiter import universe_list
from utils.repatch import channels_needed, free_addresses
from utils.stage_layers import layer_of_copy, put_on, write
from utils.dmx_conflicts import (
    AddressConflict,
    DMX_MAX_ADDRESS,
    fixture_channel_count,
    lint_dmx_addresses,
)
from .base_tab import BaseTab
from utils import user_warnings

logger = logging.getLogger(__name__)

# Table columns, reference order.
(COL_NUM, COL_FIXTURE, COL_TYPE, COL_MODE, COL_UNI, COL_ADDRESS, COL_GROUP,
 COL_LAYER) = range(8)
# Marked with QT_TRANSLATE_NOOP, translated where the header is set.
TABLE_HEADERS = ("#",
                 QT_TRANSLATE_NOOP("FixturesTab", "FIXTURE"),
                 QT_TRANSLATE_NOOP("FixturesTab", "TYPE"),
                 QT_TRANSLATE_NOOP("FixturesTab", "MODE"),
                 QT_TRANSLATE_NOOP("FixturesTab", "UNI"),
                 QT_TRANSLATE_NOOP("FixturesTab", "ADDRESS"),
                 QT_TRANSLATE_NOOP("FixturesTab", "GROUP"),
                 QT_TRANSLATE_NOOP("FixturesTab", "LAYER"))
# The width of a column with enough room, and in a small window; the fixture
# has the rest, and at least FIXTURE_WIDTH while the others can give way.
COLUMN_WIDTHS = {COL_NUM: (44, 40), COL_TYPE: (130, 84), COL_MODE: (80, 62),
                 COL_UNI: (56, 46), COL_ADDRESS: (100, 84),
                 COL_GROUP: (150, 90), COL_LAYER: (130, 90)}
FIXTURE_WIDTH = 200

# Row tint: the group color at the reference's rgba(...,0.17).
GROUP_TINT_ALPHA = 43

# Candy stripes for multi-group rows: the row background cycles through
# EVERY membership's tint colour (primary group first) as repeating
# diagonal bands - the same visual family as the Live tab's diagonal
# split swatches, here as an N-colour pattern. STRIPE_WIDTH is the
# horizontal run of one band; STRIPE_ANGLE_DEG the slant off VERTICAL
# (a little off, deliberately not 45). The tile height is derived so
# the skew across the tile is exactly one horizontal period, making the
# texture wrap seamlessly in both directions (the rounding nudges the
# true angle a fraction of a degree).
STRIPE_WIDTH = 11
STRIPE_ANGLE_DEG = 18.0

# Colour tuple -> QPixmap; one tile per membership colour combination.
_STRIPE_TILE_CACHE = {}

# Warning treatment for Universe / Address cells of conflicting fixtures.
# A fixed red (a shared token, the same in every theme) so it reads as
# "error" on both themes and can't collide with the group tints.
CONFLICT_BG = THEMES["dark"]["conflict"]
CONFLICT_FG = THEMES["dark"]["on_function"]

# Readable words for the legacy fixture-type strings.
TYPE_LABELS = {
    "PAR": "PAR",
    "MH": "MOVING HEAD",
    "WASH": "WASH",
    "BAR": "LED BAR",
    "PIXELBAR": "PIXEL BAR",
    "SUNSTRIP": "SUNSTRIP",
}

LIGHTING_ROLES = ("", "wash", "key", "texture", "accent")


class DefinitionCacheWorker(QtCore.QThread):
    """Parses one fixture definition into the cache off the UI thread
    (the add-fixture loading dialog waits on it).

    Waiters connect QThread's own ``finished``, which fires on every
    exit path of run(). The worker used to redeclare ``finished`` and
    emit it as run()'s last line, which shadowed the real signal: an
    exception while loading the definition skipped it and the loading
    dialog's wait loop hung forever.
    """

    def __init__(self, manufacturer, model, parent=None):
        super().__init__(parent)
        self.manufacturer = manufacturer
        self.model = model
        self.error = None

    def run(self):
        try:
            get_cached_fixture_definitions({(self.manufacturer, self.model)})
        except Exception as e:
            self.error = e


# ---------------------------------------------------------------------------
# Pure helpers (unit-tested in tests/unit/test_fixture_capabilities_chips.py)
# ---------------------------------------------------------------------------

def type_label(raw_type: str) -> str:
    """A readable type word for a legacy fixture-type string."""
    token = (raw_type or "").strip().upper()
    if not token:
        return "PAR"
    return TYPE_LABELS.get(token, token)


def format_address_range(address: int, channels: int) -> str:
    """Zero-padded inclusive DMX range, e.g. (1, 8) -> '001-008'."""
    end = address + max(int(channels), 1) - 1
    return f"{address:03d}-{end:03d}"


def group_role_line(group) -> str:
    """The secondary line of a groups-panel row.

    "Role: accent · MH x2" - lighting role when set, then a summary of
    member types. Empty string when there is nothing to say.
    """
    parts = []
    role = (getattr(group, "lighting_role", "") or "").strip()
    if role:
        parts.append(QCoreApplication.translate("FixturesTab", "Role: {0}").format(role))
    counts = {}
    for fixture in getattr(group, "fixtures", None) or []:
        token = (getattr(fixture, "type", "") or "PAR").strip().upper() or "PAR"
        counts[token] = counts.get(token, 0) + 1
    if counts:
        parts.append(" · ".join(f"{t} x{n}" for t, n in counts.items()))
    if getattr(group, "matrix", None) is not None:
        parts.append(QCoreApplication.translate("FixturesTab", "Matrix"))
    return " · ".join(parts)


def _channel_blob(channel: dict) -> str:
    """Lower-cased name+preset haystack for capability matching."""
    return f"{channel.get('name') or ''} {channel.get('preset') or ''}".lower()


def mode_channel_dicts(definition: dict, mode_name: str,
                       channel_count=None):
    """The ordered channel dicts of a mode from a legacy definition dict
    (the get_cached_fixture_definitions shape).

    Resolution: exact mode-name match, then a channel-count match (mode
    names drift between config and definition), else None. Channel refs
    that don't resolve to a global <Channel> keep their name with no
    preset/capabilities.
    """
    if not definition:
        return None
    modes = definition.get("modes") or []
    mode = next((m for m in modes if m.get("name") == mode_name), None)
    if mode is None and channel_count is not None:
        mode = next(
            (m for m in modes if len(m.get("channels") or []) == channel_count),
            None)
    if mode is None:
        return None
    by_name = {ch.get("name"): ch for ch in definition.get("channels") or []}
    out = []
    refs = sorted(mode.get("channels") or [],
                  key=lambda r: r.get("number", 0))
    for ref in refs:
        name = ref.get("name") or ""
        channel = by_name.get(name)
        if channel is None:
            channel = {"name": name, "preset": None, "capabilities": []}
        out.append(channel)
    return out


def derive_capability_chips(channels) -> list:
    """Capability chip texts for a mode's channel dicts.

    Rules (all case-insensitive over channel name + preset):
    - PAN/TILT when both a pan and a tilt channel exist
    - RGBW / RGB when red+green+blue (+white) components exist,
      else CMY when cyan+magenta+yellow exist
    - DIMMER on any 'dimmer' channel
    - GOBO on a gobo wheel channel (not a rotation channel); "xN" when
      N wheel capabilities carry 'gobo' in their name (slot count on
      the cheap)
    - PRISM / ZOOM / FOCUS on the matching term
    - STROBE on 'strobe' or 'shutter'
    """
    blobs = [(_channel_blob(ch), ch) for ch in channels or []]

    def present(term):
        return any(term in blob for blob, _ in blobs)

    chips = []
    if present("pan") and present("tilt"):
        chips.append("PAN/TILT")
    if present("red") and present("green") and present("blue"):
        chips.append("RGBW" if present("white") else "RGB")
    elif present("cyan") and present("magenta") and present("yellow"):
        chips.append("CMY")
    if present("dimmer"):
        chips.append("DIMMER")

    gobo_wheel = False
    slots = 0
    for blob, channel in blobs:
        if "gobo" in blob and "rot" not in blob:
            gobo_wheel = True
            for cap in channel.get("capabilities") or []:
                cap_name = (cap.get("name") or "").lower()
                if "gobo" in cap_name:
                    slots += 1
    if gobo_wheel:
        chips.append(f"GOBO x{slots}" if slots else "GOBO")

    if present("prism"):
        chips.append("PRISM")
    if present("strobe") or present("shutter"):
        chips.append("STROBE")
    if present("zoom"):
        chips.append("ZOOM")
    if present("focus"):
        chips.append("FOCUS")
    return chips


def channel_map_rows(channels) -> list:
    """(label, qualifier) rows for the CHANNEL MAP list.

    Label is 'NN CHANNELNAME'; qualifier is 'fine' when the channel
    name/preset says so, else empty.
    """
    rows = []
    for i, channel in enumerate(channels or [], start=1):
        name = (channel.get("name") or f"CH {i}").upper()
        qualifier = "fine" if "fine" in _channel_blob(channel) else ""
        rows.append((f"{i:02d} {name}", qualifier))
    return rows


def group_column_text(fixture) -> str:
    """The GROUP cell text: the fixture's FULL membership joined with
    " · " (same language as the timeline lane subtitle), primary group
    first (list order). The view elides it to the column width; the
    full list lives in the tooltip (group_column_tooltip)."""
    return " · ".join(g.upper() for g in fixture.groups if g)


def group_column_tooltip(fixture) -> str:
    """The un-elided membership list for the GROUP cell tooltip.

    Verbatim group names; the first is flagged as primary once the
    fixture is in more than one group."""
    names = [g for g in fixture.groups if g]
    if not names:
        return ""
    if len(names) == 1:
        return names[0]
    primary = QCoreApplication.translate(
        "FixturesTab", "{0} (primary)").format(names[0])
    return " · ".join([primary] + names[1:])


def group_tint_color(group_color: QtGui.QColor,
                     base_color: QtGui.QColor) -> QtGui.QColor:
    """The group color at GROUP_TINT_ALPHA pre-blended over the table
    base, as an OPAQUE color.

    Opaque on purpose: QTableView paints PE_PanelItemViewRow (the
    selection fill) *before* the item delegate runs, so a translucent
    item brush lets the accent selection color bleed through on
    selected rows even though GroupRowDelegate strips State_Selected.
    An opaque brush covers it, exactly like the pre-rebuild tints did.
    """
    alpha = GROUP_TINT_ALPHA / 255.0
    return QtGui.QColor(
        round(group_color.red() * alpha + base_color.red() * (1 - alpha)),
        round(group_color.green() * alpha + base_color.green() * (1 - alpha)),
        round(group_color.blue() * alpha + base_color.blue() * (1 - alpha)),
    )


def group_stripe_pixmap(color_names) -> QtGui.QPixmap:
    """A seamless candy-stripe texture tile for a multi-group row.

    ``color_names`` is an ordered iterable of OPAQUE '#rrggbb' strings,
    each a group colour already pre-blended over the table base via
    :func:`group_tint_color` (primary group first) - so every band has
    exactly the contrast the solid single-group tint has, and text
    stays as readable. Bands repeat left to right in membership order,
    STRIPE_WIDTH px wide, boundaries slanted STRIPE_ANGLE_DEG off
    vertical with a band's bottom edge to the RIGHT of its top edge.

    Pixels are computed per scanline (no antialiasing), so the tile is
    fully deterministic; the cache returns the SAME QPixmap object for
    the same colour tuple, keeping goldens stable and letting every row
    of a membership combination share one texture.
    """
    key = tuple(color_names)
    cached = _STRIPE_TILE_CACHE.get(key)
    if cached is not None:
        return cached
    colors = [QtGui.QColor(name).rgb() for name in key]
    period = STRIPE_WIDTH * len(colors)
    height = max(1, round(period / math.tan(math.radians(STRIPE_ANGLE_DEG))))
    image = QtGui.QImage(period, height, QtGui.QImage.Format.Format_RGB32)
    for y in range(height):
        # Bands shift right by exactly one period across the tile
        # height, so scanline ``height`` would equal scanline 0 and
        # vertical tiling is seamless.
        shift = (y * period) // height
        for x in range(period):
            image.setPixel(
                x, y, colors[((x - shift) % period) // STRIPE_WIDTH])
    pixmap = QtGui.QPixmap.fromImage(image)
    _STRIPE_TILE_CACHE[key] = pixmap
    return pixmap


# The wrapping chip layout moved to gui/widgets/flow_layout.py when the
# morph patchbay needed it too; the alias keeps this tab's call sites.
from gui.widgets.flow_layout import FlowLayout as _FlowLayout  # noqa: E402


class _GroupRow(QtWidgets.QWidget):
    """One clickable row of the GROUPS panel."""

    clicked = QtCore.pyqtSignal(str)
    context_requested = QtCore.pyqtSignal(str, QtCore.QPoint)

    def __init__(self, group_name: str, parent=None):
        super().__init__(parent)
        self._group_name = group_name
        self.setObjectName("GroupRow")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self._group_name)
        super().mousePressEvent(event)

    def contextMenuEvent(self, event):
        # Handle (and accept) the right-click here so it does not also bubble
        # up to the groups panel's own "Add group" context menu.
        self.context_requested.emit(self._group_name, event.globalPos())
        event.accept()


class _NumberDelegate(GroupRowDelegate):
    """The cells of the # column, with the field a number is typed in."""

    def __init__(self, tab):
        super().__init__(tab.table)
        self._tab = tab

    def createEditor(self, parent, option, index):
        field = NumberField(parent)
        field.setButtonSymbols(field.ButtonSymbols.NoButtons)
        return field

    def setEditorData(self, editor, index):
        editor.show_number(self._tab.config.fixtures[index.row()].number)
        editor.selectAll()

    def setModelData(self, editor, model, index):
        editor.interpretText()
        self._tab.set_number(index.row(), editor.number())


class FixturesTab(BaseTab):
    """Fixture inventory and group management tab.

    Handles fixture CRUD, QLC+/GDTF fixture browsing, group management,
    and the group-tinted patch table. The table is read-only display;
    the inspector is the single write path into the config.
    """

    def __init__(self, config: Configuration, parent=None):
        # Color management state (before super().__init__ builds the UI).
        self.group_colors = {}
        self.color_index = 0
        self.predefined_colors = [QtGui.QColor(c) for c in GROUP_PALETTE]
        self.existing_groups = set()
        # Groups-panel selection (independent of the table selection).
        self._selected_group = None
        # The one fixture the inspector is for, None with several.
        self._inspected = None
        # What _repatch did last, for a step that goes on from there.
        self._repatched = None
        # (manufacturer, model) -> legacy definition dict or None.
        self._definition_memo = {}
        self._tokens = None

        # Track fixture state to avoid unnecessary rebuilds
        self._last_fixture_fingerprint = None
        # Lazy loading flag - update when tab becomes visible
        self._pending_update = False
        # Reentrancy and rebuild guards
        self._is_activating = False
        self._is_rebuilding = False

        # The layer that is edited on the Stage tab, or None (the shell sets
        # it), and whether the user gave a column another width.
        self.active_layer = lambda: None
        self._columns_by_hand = False

        super().__init__(config, parent)
        # The shell gives it the list it shares with the Stage tab.
        self.share_rig_undo(RigUndo(parent=self))

        self._notify_timer = QtCore.QTimer(self)
        self._notify_timer.setSingleShot(True)
        self._notify_timer.setInterval(400)
        self._notify_timer.timeout.connect(self._notify_main_window)

    @property
    def config(self) -> Configuration:
        return self._config

    @config.setter
    def config(self, config: Configuration):
        """Another project: nothing remembered about the previous one's
        groups may reach it."""
        if config is not getattr(self, "_config", None):
            self.group_colors = {}
            self.color_index = 0
            self._selected_group = None
        self._config = config

    # ------------------------------------------------------------------
    # Undo (gui/stage_undo.py)
    # ------------------------------------------------------------------
    def share_rig_undo(self, rig_undo) -> None:
        """The undo list this tab shares with the Stage tab."""
        self.rig_undo = rig_undo
        self._selected_before = []
        rig_undo.stepping.connect(self._remember_selection)
        rig_undo.stepping.connect(self._drop_typing)

    def _drop_typing(self) -> None:
        """Before an undo: what is typed and not finished is no name of
        whatever the inspector shows next."""
        self.insp_name.setModified(False)
        self.insp_address.blockSignals(True)
        self.insp_address.interpretText()
        self.insp_address.blockSignals(False)

    def _step(self, what: str, about, run=None):
        """Everything in ``with self._step(...)`` is one undo step."""
        self.rig_undo.follow(self.config)
        return self.rig_undo.step(what, about, run)

    def _remember_selection(self) -> None:
        """Before an undo: afterwards the rows are other fixtures."""
        self._selected_before = [
            self.config.fixtures[row] for row in self._selected_fixture_rows()]

    def follow_undo(self, step) -> None:
        """Show the table, the groups and the inspector after an undo or
        redo, with the fixtures it was about selected. When none of them is
        in the project, the selection stays."""
        if step.change.touches_patch():
            self._notify_timer.stop()       # the shell tells everybody now
            self.update_from_config(force=True)
        else:
            self._refresh_from_stage()
        for group in step.about:
            if isinstance(group, FixtureGroup) \
                    and self.config.groups.get(group.name) is group:
                self._selected_group = group.name
                self._refresh_groups_panel()
        self._select_fixtures(step.about) \
            or self._select_fixtures(self._selected_before)
        # Also the field with the cursor: it may show another fixture.
        self._refresh_inspector(force=True)

    def _select_fixtures(self, fixtures) -> bool:
        """Select their rows. Nothing changes when none has one."""
        wanted = set(map(id, fixtures))
        rows = [row for row, fixture in enumerate(self.config.fixtures)
                if id(fixture) in wanted and row < self.table.rowCount()]
        if not rows:
            return False
        self._select_rows(rows)
        self.table.scrollToItem(self.table.item(rows[0], COL_FIXTURE))
        return True

    def _select_rows(self, rows) -> None:
        model = self.table.model()
        selection = QtCore.QItemSelection()
        last_col = self.table.columnCount() - 1
        for row in rows:
            selection.select(model.index(row, 0), model.index(row, last_col))
        self.table.selectionModel().select(
            selection,
            QtCore.QItemSelectionModel.SelectionFlag.ClearAndSelect)

    # ------------------------------------------------------------------
    # Tab lifecycle
    # ------------------------------------------------------------------
    def showEvent(self, event):
        """Handle tab becoming visible - trigger pending update if needed."""
        super().showEvent(event)
        if self._pending_update:
            self._pending_update = False
            # Use QTimer to defer update slightly, avoiding Qt stack issues
            from PyQt6.QtCore import QTimer
            QTimer.singleShot(50, self._deferred_update)

    def _deferred_update(self):
        """Deferred update callback - only run if tab is still visible."""
        if self.isVisible() and not self._is_rebuilding:
            self.update_from_config(force=True)

    def schedule_update(self):
        """Schedule an update for when the tab becomes visible."""
        self._pending_update = True
        # If already visible, update now
        if self.isVisible():
            self._pending_update = False
            self.update_from_config(force=True)

    def on_tab_activated(self):
        """Called when tab becomes visible. Only reload if pending update."""
        if self._is_activating:
            return
        try:
            self._is_activating = True
            if self._pending_update:
                self._pending_update = False
                self.update_from_config(force=True)
            else:
                self.update_from_config()
                # The Stage tab may have moved them, or hidden a layer.
                self._refresh_from_stage()
                self._refresh_inspector()
        finally:
            self._is_activating = False

    # ------------------------------------------------------------------
    # UI construction
    # ------------------------------------------------------------------
    def setup_ui(self):
        """Build the reference screen: action strip, groups panel,
        display table, inspector, status strip."""
        from gui.typography import MicroLabel, StatusLabel, display_font
        from gui.widgets.chip import Chip

        self._tokens = active_tokens()

        main_layout = QtWidgets.QVBoxLayout(self)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        # -- Action strip (38px): conflict chip left, accent CTA right --
        strip = QtWidgets.QWidget()
        strip.setFixedHeight(ACTION_STRIP_HEIGHT)
        strip_row = QtWidgets.QHBoxLayout(strip)
        strip_row.setContentsMargins(16, 0, 16, 0)
        strip_row.setSpacing(12)

        self.conflict_label = Chip("", variant="warning")
        self.conflict_label.hide()
        strip_row.addWidget(self.conflict_label)
        strip_row.addStretch()

        # Accent primary CTA (reference: "+ IMPORT .QXF" in the subnav
        # row); opens the fixture browser dialog. The display family is
        # pinned by the theme's QPushButton[role="cta-accent"] rule.
        self.add_btn = QtWidgets.QPushButton(QCoreApplication.translate("FixturesTab", "+ ADD FIXTURE"))
        self.add_btn.setProperty("role", "cta-accent")
        self.add_btn.setFont(display_font(11, QFont.Weight.Bold,
                                          tracking_em=0.08))
        self.add_btn.setToolTip(QCoreApplication.translate("FixturesTab", "Add Fixture"))
        self.add_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        # Pin the width from the button's own font metrics (plus the
        # theme's 28px padding + border and some slack) so the
        # glyph-clipping sweep can diff renders at stable geometry:
        # auto-width buttons re-layout when the harness blanks their
        # text, which breaks the with/without-text diff.
        metrics = QtGui.QFontMetrics(self.add_btn.font())
        self.add_btn.setFixedWidth(
            metrics.horizontalAdvance(self.add_btn.text()) + 44)
        strip_row.addWidget(self.add_btn)

        main_layout.addWidget(strip)

        # -- Body: groups panel | table column | inspector ---------------
        body = QtWidgets.QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        body.addWidget(self._build_groups_panel())
        body.addLayout(self._build_table_column(), 1)
        body.addWidget(self._build_inspector())
        main_layout.addLayout(body, 1)

        # -- Status strip: counts + per-universe usage --------------------
        status = QtWidgets.QWidget()
        status.setFixedHeight(STATUS_STRIP_HEIGHT)
        status_row = QtWidgets.QHBoxLayout(status)
        status_row.setContentsMargins(16, 0, 16, 0)
        status_row.setSpacing(24)
        self.summary_label = MicroLabel("", point_size=8, tracking_em=0.1)
        status_row.addWidget(self.summary_label)
        self.universe_usage_label = StatusLabel()
        status_row.addWidget(self.universe_usage_label)
        status_row.addStretch()
        main_layout.addWidget(status)

        # Load initial data
        self.update_from_config()

    def _build_groups_panel(self) -> QtWidgets.QWidget:
        """The 280px GROUPS panel (reference left column)."""
        from gui.typography import MicroLabel

        panel = QtWidgets.QWidget()
        panel.setObjectName("GroupsPanel")
        panel.setProperty("role", "inspector")
        panel.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        panel.setFixedWidth(280)
        # Right-click empty space in the panel to add a group.
        panel.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        panel.customContextMenuRequested.connect(
            lambda pos: self._show_groups_panel_menu(panel, pos))
        layout = QtWidgets.QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        header = QtWidgets.QWidget()
        header_row = QtWidgets.QHBoxLayout(header)
        header_row.setContentsMargins(16, 8, 8, 8)
        header_row.setSpacing(8)
        header_row.addWidget(MicroLabel(QCoreApplication.translate("FixturesTab", "Groups"), point_size=8,
                                        tracking_em=0.12))
        header_row.addStretch()
        self.group_add_btn = QtWidgets.QPushButton("+")
        self.group_add_btn.setFixedWidth(TOOLBAR_BTN_WIDTH)
        self.group_add_btn.setToolTip(QCoreApplication.translate("FixturesTab", "Add Group"))
        header_row.addWidget(self.group_add_btn)
        layout.addWidget(header)

        self._groups_container = QtWidgets.QWidget()
        self._groups_layout = QtWidgets.QVBoxLayout(self._groups_container)
        self._groups_layout.setContentsMargins(0, 0, 0, 0)
        self._groups_layout.setSpacing(0)
        self._groups_layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        # Scrolls: with many groups the list would set the smallest height
        # of the window.
        self.groups_scroller = QtWidgets.QScrollArea()
        self.groups_scroller.setWidgetResizable(True)
        self.groups_scroller.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        self.groups_scroller.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.groups_scroller.setStyleSheet(
            "QScrollArea, QScrollArea > QWidget > QWidget "
            "{ background: transparent; }")
        self.groups_scroller.setWidget(self._groups_container)
        layout.addWidget(self.groups_scroller, 1)

        # Dashed hint box (reference bottom of the groups column).
        # Widget-local styling: the dashed-border label has no theme
        # role yet (see NEEDED-QSS in the report); colors come from the
        # active theme's tokens.
        self.groups_hint = QtWidgets.QLabel(
            QCoreApplication.translate("FixturesTab", "Groups are what the "
            "timeline, Autogenerate and the Live tab address. Keep them "
            "role-based."))
        self.groups_hint.setObjectName("GroupsHint")
        self.groups_hint.setWordWrap(True)
        hint_font = self.groups_hint.font()
        hint_font.setPointSize(8)
        self.groups_hint.setFont(hint_font)
        self._style_groups_hint()
        hint_wrap = QtWidgets.QVBoxLayout()
        hint_wrap.setContentsMargins(16, 16, 16, 16)
        hint_wrap.addWidget(self.groups_hint)
        layout.addLayout(hint_wrap)
        return panel

    def _style_groups_hint(self):
        # Theme-owned: QLabel[role="hint-box"] in the QSS template.
        self.groups_hint.setProperty("role", "hint-box")

    def _build_table_column(self) -> QtWidgets.QVBoxLayout:
        """The group-tinted patch table."""
        from gui.widgets.row_outline_table import RowOutlineTableWidget

        column = QtWidgets.QVBoxLayout()
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)

        # RowOutlineTableWidget paints a continuous selection outline
        # around the row; GroupRowDelegate (below) strips the opaque
        # selection fill so the group tint stays visible.
        self.table = RowOutlineTableWidget()
        self._setup_table()
        column.addWidget(self.table, 1)
        return column

    def _setup_table(self):
        """Initialize table structure and properties."""
        from gui.typography import mono_font
        from gui.widgets.modern_table import apply_modern_table_style

        self.table.setColumnCount(len(TABLE_HEADERS))
        self.table.setHorizontalHeaderLabels(
            [QCoreApplication.translate("FixturesTab", h)
             for h in TABLE_HEADERS])
        self.table.horizontalHeader().setFont(mono_font(8, tracking_em=0.1))
        self.table.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Expanding,
            QtWidgets.QSizePolicy.Policy.Expanding,
        )

        # Modern table behaviour (no grid, no vertical header, row
        # selection); then widen to multi-row selection so a groups-panel
        # click can select every fixture of the group.
        apply_modern_table_style(self.table)
        self.table.setSelectionMode(
            QtWidgets.QAbstractItemView.SelectionMode.ExtendedSelection)
        # Uniform row background (reference look): every row carries an
        # explicit opaque background brush from _apply_row_visuals, so
        # alternating colors would never show anyway.
        self.table.setAlternatingRowColors(False)

        # Single-line cells: without this, a long GROUP membership list
        # word-wraps into the fixed row height instead of right-eliding
        # (QTableView wraps by default and only elides what still
        # overflows a line). Every column is single-line content, so
        # ElideRight + tooltip is the contract.
        self.table.setWordWrap(False)

        # All editing happens in the inspector, but the number, which a
        # double-click opens (_on_cell_double_clicked).
        self.table.setEditTriggers(
            QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)

        # Keep row index == config.fixtures index (patch-list order).
        self.table.setSortingEnabled(False)

        self._group_row_delegate = GroupRowDelegate(self.table)
        self.table.setItemDelegate(self._group_row_delegate)
        self._number_delegate = _NumberDelegate(self)
        self.table.setItemDelegateForColumn(COL_NUM, self._number_delegate)

        # Right-click a row for Duplicate / Remove (connected in
        # connect_signals). The row outline is the only selection chrome;
        # GroupRowDelegate strips the dotted focus rect.
        self.table.setContextMenuPolicy(
            Qt.ContextMenuPolicy.CustomContextMenu)

        header = self.table.horizontalHeader()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(
            QtWidgets.QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(
            COL_FIXTURE, QtWidgets.QHeaderView.ResizeMode.Stretch)
        self._fit_columns()
        header.sectionResized.connect(self._on_column_resized)
        self.table.viewport().installEventFilter(self)
        self.table.installEventFilter(self)

    def eventFilter(self, watched, event):
        if event.type() == QtCore.QEvent.Type.Resize:
            self._fit_columns()
        elif event.type() == QtCore.QEvent.Type.KeyPress \
                and watched is self.table and self._table_key(event):
            return True
        return super().eventFilter(watched, event)

    DUPLICATE = StageView.DUPLICATE

    def _table_key(self, event) -> bool:
        """Delete and Ctrl+D, while the table has the focus and nothing is
        typed in a cell of it."""
        if event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            act = self._remove_fixture
        elif event.keyCombination() == QtGui.QKeySequence(self.DUPLICATE)[0]:
            act = self._duplicate_fixture
        else:
            return False
        if not self.table.is_editing() and not self.rig_undo.busy() \
                and not event.isAutoRepeat():
            act()
        return True

    def _fit_columns(self):
        """Give the columns their widths for the room there is, unless the
        user chose one."""
        if self._columns_by_hand:
            return
        wide, small = (sum(widths) for widths in zip(*COLUMN_WIDTHS.values()))
        room = self.table.viewport().width() - FIXTURE_WIDTH - small
        share = min(1.0, max(0.0, room / (wide - small)))
        self._columns_by_hand = None    # not the user
        for column, (most, least) in COLUMN_WIDTHS.items():
            self.table.setColumnWidth(
                column, int(least + (most - least) * share))
        self._columns_by_hand = False

    def _on_column_resized(self, column, _old, _new):
        if self._columns_by_hand is False and column != COL_FIXTURE:
            self._columns_by_hand = True

    def _build_inspector(self) -> QtWidgets.QWidget:
        """The right-hand inspector (reference detail column).

        Sections in reference order: header (display-caps name + mono
        provenance), CAPABILITIES chips, CHANNEL MAP list, the editors,
        position readout, Duplicate / Remove footer. Editors write
        directly into the config.
        """
        from gui.typography import DisplayLabel, MicroLabel, mono_font

        panel = QtWidgets.QWidget()
        panel.setObjectName("FixtureInspector")
        panel.setProperty("role", "inspector")
        panel.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        panel.setFixedWidth(380)
        outer = QtWidgets.QVBoxLayout(panel)
        outer.setContentsMargins(16, 14, 16, 14)
        outer.setSpacing(8)
        # Scrolls when the window is low. Otherwise a fixture with many
        # capabilities pushed the status bar off a 720p screen.
        self.inspector_area = QtWidgets.QScrollArea()
        self.inspector_area.setWidgetResizable(True)
        self.inspector_area.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body = QtWidgets.QWidget()
        self.inspector_area.setWidget(body)
        outer.addWidget(self.inspector_area, 1)
        layout = QtWidgets.QVBoxLayout(body)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        # Header: "MHX-50 MOVING HEAD · L" / "mhx-50.qxf · QLC+ LIBRARY".
        self.inspector_title = DisplayLabel(QCoreApplication.translate("FixturesTab", "No fixture"), point_size=13,
                                            weight=QFont.Weight.Bold)
        self.inspector_title.setWordWrap(True)
        layout.addWidget(self.inspector_title)

        self.inspector_source = MicroLabel("", point_size=8,
                                           tracking_em=0.1)
        self.inspector_source.setWordWrap(True)
        layout.addWidget(self.inspector_source)

        layout.addSpacing(6)

        # CAPABILITIES chip row (from the fixture definition cache).
        layout.addWidget(MicroLabel(QCoreApplication.translate("FixturesTab", "Capabilities"), point_size=8,
                                    tracking_em=0.12))
        self._caps_container = QtWidgets.QWidget()
        self._caps_flow = _FlowLayout(self._caps_container)
        layout.addWidget(self._caps_container)
        self.caps_placeholder = MicroLabel(QCoreApplication.translate("FixturesTab", "No definition found"),
                                           point_size=8, tracking_em=0.1)
        self.caps_placeholder.hide()
        layout.addWidget(self.caps_placeholder)

        layout.addSpacing(6)

        # CHANNEL MAP · MODE <N> CH (scrollable for big fixtures).
        self.channel_map_header = MicroLabel(QCoreApplication.translate("FixturesTab", "Channel map"), point_size=8,
                                             tracking_em=0.12)
        layout.addWidget(self.channel_map_header)
        self.channel_map_area = QtWidgets.QScrollArea()
        self.channel_map_area.setWidgetResizable(True)
        self.channel_map_area.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        map_inner = QtWidgets.QWidget()
        self._map_layout = QtWidgets.QVBoxLayout(map_inner)
        self._map_layout.setContentsMargins(0, 0, 0, 0)
        self._map_layout.setSpacing(2)
        self._map_layout.addStretch(1)
        self.channel_map_area.setWidget(map_inner)
        # The map area is the one vertically compressible section: it
        # absorbs shortfall (scrolls) so the editors below keep their
        # natural heights on short windows.
        self.channel_map_area.setMinimumHeight(28)
        # What it would like to have must not make the inspector scroll.
        self.channel_map_area.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Expanding,
            QtWidgets.QSizePolicy.Policy.Ignored)
        layout.addWidget(self.channel_map_area, 1)

        layout.addSpacing(4)

        # Editors: the single write path into the config.
        layout.addWidget(MicroLabel(QCoreApplication.translate("FixturesTab", "Name"), point_size=8, tracking_em=0.1))
        self.insp_name = QtWidgets.QLineEdit()
        self.insp_name.editingFinished.connect(self._take_name)
        layout.addWidget(self.insp_name)

        patch_row = QtWidgets.QHBoxLayout()
        patch_row.setSpacing(8)
        uni_col = QtWidgets.QVBoxLayout()
        uni_col.setSpacing(4)
        uni_col.addWidget(MicroLabel(QCoreApplication.translate("FixturesTab", "Universe"), point_size=8,
                                     tracking_em=0.1))
        self.insp_universe = PlaceField(lowest=1, highest=16, step=1)
        self.insp_universe.setDecimals(0)
        self.insp_universe.valueChanged.connect(self._on_inspector_universe)
        uni_col.addWidget(self.insp_universe)
        patch_row.addLayout(uni_col)
        addr_col = QtWidgets.QVBoxLayout()
        addr_col.setSpacing(4)
        addr_col.addWidget(MicroLabel(QCoreApplication.translate("FixturesTab", "Address"), point_size=8,
                                      tracking_em=0.1))
        self.insp_address = QtWidgets.QSpinBox()
        self.insp_address.setRange(1, 512)
        # Not digit by digit: 400 would go through 4 and 40.
        self.insp_address.setKeyboardTracking(False)
        self.insp_address.editingFinished.connect(self._address_finished)
        self.insp_address.valueChanged.connect(self._on_inspector_address)
        addr_col.addWidget(self.insp_address)
        patch_row.addLayout(addr_col)
        layout.addLayout(patch_row)

        layout.addWidget(MicroLabel(QCoreApplication.translate("FixturesTab", "Mode"), point_size=8, tracking_em=0.1))
        self.insp_mode = QtWidgets.QComboBox()
        self.insp_mode.setPlaceholderText("-")
        self.insp_mode.currentIndexChanged.connect(self._on_inspector_mode)
        layout.addWidget(self.insp_mode)

        group_role_row = QtWidgets.QHBoxLayout()
        group_role_row.setSpacing(8)
        group_col = QtWidgets.QVBoxLayout()
        group_col.setSpacing(4)
        # Edits the PRIMARY group slot only (labelled so): secondary
        # memberships are untouched; membership add/remove lives in the
        # table's right-click menu.
        group_col.addWidget(MicroLabel(QCoreApplication.translate("FixturesTab", "Primary group"), point_size=8,
                                       tracking_em=0.1))
        self.insp_group = QtWidgets.QComboBox()
        self.insp_group.setPlaceholderText("-")
        self.insp_group.currentTextChanged.connect(self._on_inspector_group)
        group_col.addWidget(self.insp_group)
        group_role_row.addLayout(group_col, 1)
        role_col = QtWidgets.QVBoxLayout()
        role_col.setSpacing(4)
        role_col.addWidget(MicroLabel(QCoreApplication.translate("FixturesTab", "Role"), point_size=8,
                                      tracking_em=0.1))
        self.insp_role = QtWidgets.QComboBox()
        self.insp_role.setPlaceholderText("-")
        self.insp_role.addItems(list(LIGHTING_ROLES))
        self.insp_role.currentTextChanged.connect(self._on_inspector_role)
        role_col.addWidget(self.insp_role)
        group_role_row.addLayout(role_col, 1)
        layout.addLayout(group_role_row)

        layout.addSpacing(4)
        layout.addWidget(MicroLabel(QCoreApplication.translate("FixturesTab", "Position"), point_size=8,
                                    tracking_em=0.1))
        self.insp_position = QtWidgets.QLabel("")
        self.insp_position.setFont(mono_font(9))
        layout.addWidget(self.insp_position)

        # Footer action row: Duplicate / Remove (previously the title
        # row's icon buttons).
        footer = QtWidgets.QHBoxLayout()
        footer.setSpacing(8)
        self.duplicate_btn = QtWidgets.QPushButton(QCoreApplication.translate("FixturesTab", "Duplicate"))
        self.duplicate_btn.setToolTip(QCoreApplication.translate("FixturesTab", "Duplicate the selected fixtures (Ctrl+D)"))
        footer.addWidget(self.duplicate_btn, 1)
        self.remove_btn = QtWidgets.QPushButton(QCoreApplication.translate("FixturesTab", "Delete"))
        self.remove_btn.setProperty("role", "destructive-outline")
        self.remove_btn.setToolTip(QCoreApplication.translate("FixturesTab", "Delete the selected fixtures (Del)"))
        footer.addWidget(self.remove_btn, 1)
        outer.addLayout(footer)

        self._inspector_editors = (self.insp_name, self.insp_universe,
                                   self.insp_address, self.insp_mode,
                                   self.insp_group, self.insp_role)
        # Editors must not collapse when the panel runs out of height
        # (the channel-map scroll area is the compressible section).
        for editor in self._inspector_editors:
            editor.setMinimumHeight(26)
        # For all selected fixtures, so not by the way.
        wheel_needs_focus(*self._inspector_editors[1:])
        return panel

    def connect_signals(self):
        """Connect widget signals to handlers."""
        self.add_btn.clicked.connect(self._add_fixture)
        self.remove_btn.clicked.connect(self._remove_fixture)
        self.duplicate_btn.clicked.connect(self._duplicate_fixture)
        self.group_add_btn.clicked.connect(self._add_group)
        self.table.itemSelectionChanged.connect(self._on_selection_changed)
        self.table.customContextMenuRequested.connect(
            self._show_table_context_menu)
        self.table.cellDoubleClicked.connect(self._on_cell_double_clicked)

    # ------------------------------------------------------------------
    # Config sync
    # ------------------------------------------------------------------
    def _get_fixture_fingerprint(self) -> str:
        """Fingerprint of fixtures and groups for change detection."""
        parts = []
        for f in self.config.fixtures:
            parts.append(f"{f.name}:{f.universe}:{f.address}:"
                         f"{f.manufacturer}:{f.model}:{f.current_mode}:"
                         f"{','.join(f.groups)}")
        parts.append("groups:" + ",".join(
            f"{name}:{group.color}:{group.lighting_role}"
            for name, group in sorted(self.config.groups.items())))
        return "|".join(parts)

    def _sync_fingerprint(self):
        self._last_fixture_fingerprint = self._get_fixture_fingerprint()

    def _notify_main_window_soon(self):
        """For edits that can come one after the other: the output and the
        previews follow when they stop (or the tab is left), so an address
        on its way with the arrows does not light whatever is patched
        there."""
        self._notify_timer.start()

    def on_tab_deactivated(self):
        super().on_tab_deactivated()
        self._take_name_and_address()
        if self._notify_timer.isActive():
            self._notify_main_window()

    def _notify_main_window(self):
        self._notify_timer.stop()
        main_window = self.window()
        if main_window and hasattr(main_window, 'on_groups_changed'):
            main_window.on_groups_changed()

    def changeEvent(self, event):
        """A theme switch (app.setStyleSheet) lands here as a
        StyleChange: the table's row tints and column inks are item
        brushes built from the token cache, so re-tint them."""
        if (event.type() == QtCore.QEvent.Type.StyleChange
                and getattr(self, "table", None) is not None):
            tokens = active_tokens()
            if tokens is not self._tokens:
                self._tokens = tokens
                self._refresh_all_row_visuals()
                self._update_conflict_indicators()
        super().changeEvent(event)

    def update_from_config(self, force: bool = False):
        """Refresh the tab from the configuration.

        Args:
            force: If True, rebuild even if no changes detected
        """
        if self._is_rebuilding:
            return
        current_fingerprint = self._get_fixture_fingerprint()
        if not force and current_fingerprint == self._last_fixture_fingerprint:
            self._update_status_strip()     # the universes may have changed
            return  # No changes, skip expensive rebuild
        self._is_rebuilding = True
        try:
            self._update_from_config_inner(current_fingerprint)
        finally:
            self._is_rebuilding = False

    def _update_from_config_inner(self, current_fingerprint):
        """Inner implementation of update_from_config."""
        self._last_fixture_fingerprint = current_fingerprint
        self._tokens = active_tokens()
        self._style_groups_hint()
        self.existing_groups = set(self.config.groups.keys())

        self.table.blockSignals(True)
        self.table.setRowCount(0)
        self.table.setRowCount(len(self.config.fixtures))
        for row, fixture in enumerate(self.config.fixtures):
            self._populate_row(row, fixture)
        self.table.blockSignals(False)

        self._update_conflict_indicators()      # with the look of each row

        if self._selected_group not in self.config.groups:
            self._selected_group = None
        self._refresh_groups_panel()

        # Keep a row selected so the inspector always shows something.
        if self.table.rowCount() and not self.table.selectedItems():
            self.table.selectRow(0)
        self._refresh_inspector()
        self._update_status_strip()

    def complete_config(self):
        """Fill in what a project just opened leaves to this tab: group
        members and their order, universes and group colours. Visiting
        the tab would do it too, and the project then looked edited."""
        self._update_groups()
        self.config.ensure_universes_for_fixtures()
        for name in self.config.groups:
            self._ensure_group_color(name)

    def take_typed(self) -> None:
        """What is typed without Enter counts now: a number in its cell,
        which stays open, a name, an address, a universe."""
        self._take_name_and_address()
        self.insp_universe.interpretText()
        field = self.table.findChild(NumberField)
        if field is not None:
            self._number_delegate.commitData.emit(field)

    def save_to_config(self, item=None):
        """Sync derived config state (groups, universes).

        The inspector already wrote fixture fields directly; this keeps
        the group table and the auto-created universes in step and is
        what MainWindow calls before saving/exporting.
        """
        if self._is_rebuilding:
            return
        self._update_groups()
        self.config.ensure_universes_for_fixtures()
        self._sync_fingerprint()
        self._update_conflict_indicators()
        self._update_status_strip()

    # ------------------------------------------------------------------
    # Table population + visuals
    # ------------------------------------------------------------------
    def _populate_row(self, row: int, fixture: Fixture):
        """Create the read-only display items of one table row."""
        from gui.typography import mono_font

        mono = mono_font(8)
        channels = fixture_channel_count(fixture)

        def make(col, text, font=None):
            item = QtWidgets.QTableWidgetItem(text)
            item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            if font is not None:
                item.setFont(font)
            self.table.setItem(row, col, item)
            return item

        name_font = self.table.font()
        name_font.setWeight(QFont.Weight.Medium)
        group_font = self.table.font()
        group_font.setWeight(QFont.Weight.DemiBold)

        # _refresh_numbers fills it, _NumberDelegate edits it.
        number = make(COL_NUM, "", mono)
        number.setFlags(number.flags() | Qt.ItemFlag.ItemIsEditable)
        make(COL_FIXTURE, fixture.name, name_font)
        make(COL_TYPE, type_label(fixture.type))
        make(COL_MODE, f"{channels} CH", mono)
        make(COL_UNI, f"U{fixture.universe}", mono)
        make(COL_ADDRESS, format_address_range(fixture.address, channels),
             mono)
        # Full membership, primary first; the view elides to the column
        # width, the tooltip carries the whole list.
        group_item = make(COL_GROUP, group_column_text(fixture), group_font)
        group_item.setToolTip(group_column_tooltip(fixture))
        make(COL_LAYER, "", self.table.font())
        self._show_layer(row, fixture)

    def _show_layer(self, row: int, fixture: Fixture):
        """The LAYER cell. A hidden layer is struck out, as in every list."""
        item = self.table.item(row, COL_LAYER)
        if item is None:
            return
        hidden = not self.config.is_fixture_visible(fixture)
        if item.text() != fixture.layer:
            item.setText(fixture.layer)
        if item.font().strikeOut() != hidden:
            font = item.font()
            font.setStrikeOut(hidden)
            item.setFont(font)
        tip = fixture.layer and (
            f"{fixture.layer}\n" + QCoreApplication.translate(
                "FixturesTab", "Hidden, its DMX goes on.")
            if hidden else fixture.layer)
        if item.toolTip() != tip:
            item.setToolTip(tip)

    def _refresh_numbers(self):
        """The # column: the number of each fixture. One that is on its
        truss twice is marked like an address that is used twice."""
        twice = doubles(self.config)
        colors = [QtGui.QBrush(QtGui.QColor(color)) for color in (
            (self._tokens or active_tokens())["text"], CONFLICT_FG)]
        self.table.blockSignals(True)
        for row, fixture in enumerate(
                self.config.fixtures[:self.table.rowCount()]):
            item = self.table.item(row, COL_NUM)
            if item is None:
                continue
            text = str(fixture.number or "")
            if item.text() != text:
                item.setText(text)
            double = fixture.number in twice.get(fixture.docked_to, ())
            if double:
                item.setBackground(QtGui.QBrush(QtGui.QColor(CONFLICT_BG)))
            elif item.background().color() == QtGui.QColor(CONFLICT_BG):
                item.setBackground(
                    self.table.item(row, COL_FIXTURE).background())
            if item.foreground() != colors[double]:
                item.setForeground(colors[double])
            tip = double_note(self.config, [fixture]) if double else ""
            if item.toolTip() != tip:
                item.setToolTip(tip)
        self.table.blockSignals(False)

    def _refresh_from_stage(self):
        """What the Stage tab changed: layers and numbers, not the patch."""
        self._refresh_layer_column()
        self._refresh_numbers()

    def _refresh_layer_column(self):
        """The LAYER cells again, without building the table anew."""
        for row, fixture in enumerate(
                self.config.fixtures[:self.table.rowCount()]):
            self._show_layer(row, fixture)
            self._color_layer(row, fixture)

    def _layer_color(self, fixture: Fixture) -> str:
        tokens = self._tokens or active_tokens()
        return tokens["text_secondary" if self.config.is_fixture_visible(
            fixture) else "text_disabled"]

    def _color_layer(self, row: int, fixture: Fixture):
        color = QtGui.QColor(self._layer_color(fixture))
        item = self.table.item(row, COL_LAYER)
        if item is not None and item.foreground().color() != color:
            item.setForeground(QtGui.QBrush(color))

    def _refresh_all_row_visuals(self):
        for row in range(min(self.table.rowCount(),
                             len(self.config.fixtures))):
            self._apply_row_visuals(row)

    def _apply_row_visuals(self, row: int):
        """Group tint + per-column foregrounds for one row (reference:
        rgba(group, 0.17) row background, dim mono #, bright fixture
        name, secondary data cells, group name in the group color).

        Single-group rows get the solid primary-group tint; multi-group
        rows get diagonal candy stripes cycling through EVERY
        membership's tint (primary band first, group_stripe_pixmap)."""
        if row >= len(self.config.fixtures):
            return
        fixture = self.config.fixtures[row]
        tokens = self._tokens or active_tokens()

        base = QtGui.QColor(tokens["panel"])
        member_colors = [QtGui.QColor(self._ensure_group_color(name))
                         for name in fixture.groups if name]
        group_color = member_colors[0] if member_colors else None
        if len(member_colors) > 1:
            # Candy stripes: every band is one membership's colour
            # pre-blended exactly like the solid tint, so contrast (and
            # the opaque-covers-selection story) is unchanged.
            background = QtGui.QBrush(group_stripe_pixmap(
                tuple(group_tint_color(c, base).name()
                      for c in member_colors)))
        elif group_color is not None:
            background = QtGui.QBrush(group_tint_color(group_color, base))
        else:
            # Opaque panel color, not a default brush: see
            # group_tint_color for why translucency/no-brush lets the
            # selection fill bleed through.
            background = QtGui.QBrush(base)

        foreground_by_col = {
            COL_NUM: tokens["text"],
            COL_FIXTURE: tokens["text"],
            COL_TYPE: tokens["text_secondary"],
            COL_MODE: tokens["text_secondary"],
            COL_UNI: tokens["text_secondary"],
            COL_ADDRESS: tokens["text_secondary"],
            COL_GROUP: (group_color.name() if group_color is not None
                        else tokens["text_disabled"]),
            COL_LAYER: self._layer_color(fixture),
        }
        for col in range(self.table.columnCount()):
            table_item = self.table.item(row, col)
            if table_item is None:
                continue
            table_item.setBackground(background)
            table_item.setForeground(
                QtGui.QBrush(QtGui.QColor(foreground_by_col[col])))
            if col in (COL_UNI, COL_ADDRESS):
                table_item.setToolTip("")

    def _ensure_group_color(self, group_name: str) -> str:
        """The group's data color as '#rrggbb', assigning one if new.

        Saved config colors win (unless it is the grey default); new
        groups take the next unused palette color. The chosen color is
        written back to the config group so every tab agrees.
        """
        group = self.config.groups.get(group_name)
        saved = saved_group_color(group)
        if saved:
            # Also over a remembered one: an import may bring its own.
            color = QtGui.QColor(saved)
            self.group_colors[group_name] = color
        else:
            color = self.group_colors.get(group_name)
            if color is None:
                used = {c.name() for c in self.group_colors.values()}
                for _ in range(len(self.predefined_colors)):
                    candidate = self.predefined_colors[
                        self.color_index % len(self.predefined_colors)]
                    self.color_index += 1
                    if candidate.name() not in used:
                        color = candidate
                        break
                else:
                    color = self.predefined_colors[
                        self.color_index % len(self.predefined_colors)]
                    self.color_index += 1
            self.group_colors[group_name] = color
        if group is not None:
            group.color = color.name()
        return color.name()

    # ------------------------------------------------------------------
    # DMX conflict indicators
    # ------------------------------------------------------------------
    def _describe_dmx_finding(self, row, finding, fixtures) -> str:
        if isinstance(finding, AddressConflict):
            other_idx = finding.index_b if finding.index_a == row else finding.index_a
            other = fixtures[other_idx]
            return (
                QCoreApplication.translate("FixturesTab", "Overlaps '{0}' on universe {1}, channels {2}-{3}").format(other.name, finding.universe, finding.overlap_start, finding.overlap_end)
            )
        return (
            QCoreApplication.translate("FixturesTab", "Runs past the end of universe {0} (ends at channel {1}, max {2})").format(finding.universe, finding.end_address, DMX_MAX_ADDRESS)
        )

    def _update_conflict_indicators(self):
        """Flag DMX overlaps/overflow on the UNI + ADDRESS cells.

        Conflicting cells get the fixed red background + white text and
        a tooltip naming the clash; clean rows get their group visuals
        restored. The warning chip in the action strip carries the
        issue count.
        """
        fixtures = self.config.fixtures
        lint = lint_dmx_addresses(fixtures)
        findings_by_fixture = lint.by_fixture()

        conflict_bg = QtGui.QBrush(QtGui.QColor(CONFLICT_BG))
        conflict_fg = QtGui.QBrush(QtGui.QColor(CONFLICT_FG))
        for row in range(min(self.table.rowCount(), len(fixtures))):
            findings = findings_by_fixture.get(row)
            # Restores group tint/foregrounds and clears tooltips.
            self._apply_row_visuals(row)
            if findings:
                tooltip = "\n".join(
                    self._describe_dmx_finding(row, f, fixtures)
                    for f in findings)
                for col in (COL_UNI, COL_ADDRESS):
                    table_item = self.table.item(row, col)
                    if table_item is not None:
                        table_item.setBackground(conflict_bg)
                        table_item.setForeground(conflict_fg)
                        table_item.setToolTip(tooltip)

        issue_count = len(lint.conflicts) + len(lint.overflows)
        if issue_count:
            # No warning glyph: the chip's warning variant carries the
            # signal, and the character is missing from Barlow.
            if issue_count == 1:
                text = QCoreApplication.translate(
                    "FixturesTab", "1 DMX addressing issue")
            else:
                text = QCoreApplication.translate(
                    "FixturesTab", "{0} DMX addressing issues").format(
                        issue_count)
            self.conflict_label.setText(text)
            self.conflict_label.show()
        else:
            self.conflict_label.hide()
        self._refresh_numbers()

    # ------------------------------------------------------------------
    # Groups panel
    # ------------------------------------------------------------------
    def _refresh_groups_panel(self):
        """Rebuild the group rows from config.groups."""
        while self._groups_layout.count():
            entry = self._groups_layout.takeAt(0)
            widget = entry.widget()
            if widget is not None:
                widget.deleteLater()
        for name, group in self.config.groups.items():
            self._groups_layout.addWidget(self._make_group_row(name, group))

    def _make_group_row(self, name: str, group: FixtureGroup) -> QtWidgets.QWidget:
        from gui.typography import MicroLabel
        from gui.fonts import FONT_UI

        tokens = self._tokens or active_tokens()
        color = self._ensure_group_color(name)
        selected = (name == self._selected_group)

        row = _GroupRow(name)
        # Only the DATA color is widget-local; hairline + selected
        # background come from the theme's #GroupRow rules.
        row.setStyleSheet(
            f"#GroupRow {{ border-left: 3px solid {color}; }}")
        row.setProperty("selected", "true" if selected else "false")

        layout = QtWidgets.QVBoxLayout(row)
        layout.setContentsMargins(13, 10, 16, 10)
        layout.setSpacing(3)

        top = QtWidgets.QHBoxLayout()
        top.setSpacing(8)
        name_label = QtWidgets.QLabel(name.upper())
        name_font = QFont(FONT_UI, 10)
        name_font.setWeight(QFont.Weight.DemiBold)
        name_label.setFont(name_font)
        top.addWidget(name_label)
        top.addStretch()
        count = len(getattr(group, "fixtures", None) or [])
        top.addWidget(MicroLabel(QCoreApplication.translate("FixturesTab", "{0} FIX").format(count), point_size=8,
                                 tracking_em=0.08))
        layout.addLayout(top)

        role_text = group_role_line(group)
        if role_text:
            role_label = QtWidgets.QLabel(role_text)
            role_label.setProperty("role", "card-readout")
            role_font = QFont(FONT_UI, 8)
            role_label.setFont(role_font)
            layout.addWidget(role_label)

        row.clicked.connect(self._on_group_row_clicked)
        row.context_requested.connect(self._show_group_context_menu)
        return row

    def _on_group_row_clicked(self, name: str):
        """Highlight the group row and select its fixtures in the table."""
        self._selected_group = name
        self._refresh_groups_panel()

        # Membership check spans the whole groups list, so clicking a
        # group row selects secondary members too.
        self._select_rows([
            row for row, fixture in enumerate(self.config.fixtures)
            if name in fixture.groups and row < self.table.rowCount()])

    def _add_group(self):
        """The groups panel '+' flow: name + lighting role dialog."""
        dialog = QDialog(self)
        dialog.setWindowTitle(QCoreApplication.translate("FixturesTab", "Add New Group"))
        layout = QFormLayout()
        new_group_input = QLineEdit()
        layout.addRow(QCoreApplication.translate("FixturesTab", "Group Name:"), new_group_input)

        role_combo = QComboBox()
        role_combo.addItems(list(LIGHTING_ROLES))
        layout.addRow(QCoreApplication.translate("FixturesTab", "Lighting Role:"), role_combo)

        button_box = dialog_buttons(dialog)
        layout.addWidget(button_box)
        dialog.setLayout(layout)

        if dialog.exec() == QDialog.DialogCode.Accepted:
            name = new_group_input.text().strip()
            if name:
                self._create_group(name, role_combo.currentText())

    def _create_group(self, name: str, role: str = ""):
        """Create (or re-role) a group; empty groups persist until used."""
        known = self.config.groups.get(name)
        with self._step("edit" if known else "add", [known]) as step:
            self._put_group(name, role)
            step.about = [self.config.groups[name]]
        self._show_new_group(name)

    def _put_group(self, name: str, role: str = ""):
        if name not in self.config.groups:
            # Newly created groups order spatially by default (v1.5
            # topology decision); imported/derived groups stay manual.
            self.config.groups[name] = FixtureGroup(
                name, [], lighting_role=role, order_mode="spatial")
            self._ensure_group_color(name)
        elif role:
            self.config.groups[name].lighting_role = role

    def _show_new_group(self, name: str):
        self._selected_group = name
        self._refresh_groups_panel()
        self._refresh_inspector()
        self._update_status_strip()
        self._sync_fingerprint()
        self._notify_main_window()

    def _update_groups(self):
        """Rebuild the groups' members from the fixtures."""
        refresh_groups(self.config)
        self.existing_groups = set(self.config.groups.keys())

    # ------------------------------------------------------------------
    # Inspector
    # ------------------------------------------------------------------
    def _selected_fixture_row(self) -> int:
        """The config.fixtures index of the first selected row, or -1."""
        model = self.table.selectionModel()
        rows = model.selectedRows() if model else []
        if rows:
            row = min(index.row() for index in rows)
        else:
            items = self.table.selectedItems()
            if not items:
                return -1
            row = min(item.row() for item in items)
        if 0 <= row < len(self.config.fixtures):
            return row
        return -1

    def _selected_fixture_rows(self) -> list:
        """Every selected row's config.fixtures index, ascending."""
        model = self.table.selectionModel()
        rows = ({index.row() for index in model.selectedRows()}
                if model else {item.row() for item in self.table.selectedItems()})
        return sorted(r for r in rows if 0 <= r < len(self.config.fixtures))

    def _selected_fixtures(self) -> list:
        return [self.config.fixtures[row]
                for row in self._selected_fixture_rows()]

    def _refresh_inspector(self, force: bool = False):
        """Load the selected fixtures into the inspector.

        Signals stay blocked during population; widgets the user is
        typing into (focus) are skipped so a refresh never fights the
        caret or a half-typed value, unless ``force`` is set.
        """
        lamps = self._selected_fixtures()
        lamp = lamps[0] if len(lamps) == 1 else None    # the only one
        self._inspected = lamp
        for editor in self._inspector_editors:
            editor.setEnabled(bool(lamps))
        for editor in (self.insp_name, self.insp_address):
            editor.setEnabled(lamp is not None)
        self.duplicate_btn.setEnabled(bool(lamps))
        self.remove_btn.setEnabled(bool(lamps))

        if not lamps:
            self.inspector_title.setText(QCoreApplication.translate("FixturesTab", "No fixture"))
            self.inspector_source.setText("")
            self.insp_position.setText("")
            for editor in self._inspector_editors:
                editor.blockSignals(True)
            self.insp_name.setText("")
            self.insp_mode.clear()
            self.insp_group.clear()
            self.insp_role.setCurrentIndex(0)
            for editor in self._inspector_editors:
                editor.blockSignals(False)
            self._refresh_capabilities_and_map(None)
            return

        self._show_heading(lamps)
        for editor, show in (
                (self.insp_name, self._show_name),
                (self.insp_universe, self._show_universe),
                (self.insp_address, self._show_address),
                (self.insp_mode, self._show_modes),
                (self.insp_group, self._show_primary_groups),
                (self.insp_role, self._show_role)):
            if force or not editor.hasFocus():
                editor.blockSignals(True)
                show(lamps)
                editor.blockSignals(False)
        self._show_position(lamps)
        alike = len({(f.manufacturer, f.model, f.current_mode)
                     for f in lamps}) == 1
        self._refresh_capabilities_and_map(lamps[0] if alike else None)

    # Each of these shows what the selected fixtures (at least one) have.
    def _show_heading(self, lamps):
        lamp = lamps[0]
        self.inspector_title.setText(
            lamp.name or lamp.model if len(lamps) == 1
            else QCoreApplication.translate(
                "FixturesTab", "{0} fixtures").format(len(lamps)))
        models = {(f.manufacturer, f.model, f.definition_source)
                  for f in lamps}
        if len(models) == 1:
            source = "GDTF" if lamp.definition_source == "gdtf" else "QXF"
            self.inspector_source.setText(
                f"{lamp.manufacturer} · {lamp.model} · {source}")
        else:
            self.inspector_source.setText(QCoreApplication.translate(
                "FixturesTab", "{0} models").format(len(models)))

    def _show_name(self, lamps):
        self.insp_name.setText(lamps[0].name if len(lamps) == 1 else "-")

    def _show_universe(self, lamps):
        universes = [lamp.universe for lamp in lamps]
        field = self.insp_universe
        field.drop_typing()
        # An old project may have fixtures in universe 0. Nobody gets there
        # any more: it moves the others to other ArtNet numbers.
        field.set_lowest(min(1, *universes))
        field.setMaximum(max(16, *universes, *(self.config.universes or ())))
        field.show_places(universes)

    def _show_address(self, lamps):
        # Below the lowest one stands "-".
        one = len(lamps) == 1
        self.insp_address.setMinimum(1 if one else 0)
        self.insp_address.setSpecialValueText("" if one else "-")
        self.insp_address.setValue(lamps[0].address if one else 0)

    def _show_modes(self, lamps):
        """The modes of each model that is selected. The data of an entry is
        (manufacturer, model, name of the mode)."""
        models = {(lamp.manufacturer, lamp.model): lamp for lamp in
                  reversed(lamps)}
        self.insp_mode.clear()
        for (maker, model), lamp in reversed(models.items()):
            for mode in lamp.available_modes:
                text = f"{mode.name} ({mode.channels}ch)"
                if len(models) > 1:
                    text += f" · {model}"
                self.insp_mode.addItem(text, (maker, model, mode.name))
        now = {lamp.current_mode for lamp in lamps}
        if len(models) > 1 or len(now) > 1:
            self.insp_mode.setCurrentIndex(-1)
        elif self.insp_mode.count():
            self.insp_mode.setCurrentIndex(next(
                (i for i, mode in enumerate(lamps[0].available_modes)
                 if mode.name in now), 0))
        else:
            self.insp_mode.addItem(lamps[0].current_mode)

    def _show_primary_groups(self, lamps):
        self.insp_group.clear()
        self.insp_group.addItem("")
        for group in sorted(self.config.groups.keys()):
            self.insp_group.addItem(group)
        names = {primary_group_name(lamp) for lamp in lamps}
        self.insp_group.setCurrentIndex(
            self.insp_group.findText(names.pop()) if len(names) == 1 else -1)

    def _show_role(self, lamps):
        """The role is that of the primary group."""
        roles = {(getattr(group, "lighting_role", "") if group else "") or ""
                 for group in (primary_group(self.config, lamp)
                               for lamp in lamps)}
        self.insp_role.setCurrentIndex(
            max(0, self.insp_role.findText(roles.pop()))
            if len(roles) == 1 else -1)
        self.insp_role.setEnabled(any(lamp.groups for lamp in lamps))

    def _show_position(self, lamps):
        places = [{f"{value:.2f}" for value in values} for values in zip(*(
            (lamp.x, lamp.y, lamp.get_effective_z(
                primary_group(self.config, lamp))) for lamp in lamps))]
        self.insp_position.setText("X {0}   Y {1}   Z {2} m".format(*(
            place.pop() if len(place) == 1 else "-" for place in places)))

    # -- capabilities + channel map ------------------------------------
    def _resolve_definition(self, fixture):
        """The legacy definition dict for (manufacturer, model), or None
        (synthetic test fixtures, unknown models). Memoised per tab."""
        key = (fixture.manufacturer, fixture.model)
        if key in self._definition_memo:
            return self._definition_memo[key]
        definitions = get_cached_fixture_definitions({key})
        result = None
        for cache_key in (f"{key[0]}_{key[1]}",
                          f"{key[0]}_{key[1].replace(' ', '_')}"):
            if definitions.get(cache_key):
                result = definitions[cache_key]
                break
        self._definition_memo[key] = result
        return result

    def _clear_layout_widgets(self, layout, keep_stretch: bool = False):
        index = layout.count() - 1
        while index >= 0:
            entry = layout.itemAt(index)
            if keep_stretch and entry.widget() is None:
                index -= 1
                continue
            entry = layout.takeAt(index)
            widget = entry.widget()
            if widget is not None:
                widget.deleteLater()
            index -= 1

    def _refresh_capabilities_and_map(self, fixture):
        """Rebuild the CAPABILITIES chips + CHANNEL MAP list from the
        fixture definition cache for the fixture's current mode."""
        from gui.typography import MicroLabel
        from gui.widgets.chip import Chip

        self._clear_layout_widgets(self._caps_flow)
        self._clear_layout_widgets(self._map_layout, keep_stretch=True)

        if fixture is None:
            self.channel_map_header.setText(QCoreApplication.translate("FixturesTab", "Channel map"))
            self.caps_placeholder.hide()
            return

        channels_count = fixture_channel_count(fixture)
        self.channel_map_header.setText(
            QCoreApplication.translate("FixturesTab", "Channel map · mode {0} CH").format(channels_count))

        definition = self._resolve_definition(fixture)
        mode_channels = mode_channel_dicts(definition, fixture.current_mode,
                                           channels_count)
        if not mode_channels:
            self.caps_placeholder.show()
            return
        self.caps_placeholder.hide()

        for chip_text in derive_capability_chips(mode_channels):
            self._caps_flow.addWidget(Chip(chip_text, variant="neutral"))

        insert_at = self._map_layout.count() - 1  # before the stretch
        for label_text, qualifier in channel_map_rows(mode_channels):
            row_widget = QtWidgets.QWidget()
            row_layout = QtWidgets.QHBoxLayout(row_widget)
            row_layout.setContentsMargins(0, 0, 0, 0)
            row_layout.setSpacing(8)
            row_layout.addWidget(MicroLabel(label_text, point_size=8,
                                            tracking_em=0.0))
            row_layout.addStretch()
            if qualifier:
                row_layout.addWidget(MicroLabel(qualifier, point_size=8,
                                                tracking_em=0.0))
            self._map_layout.insertWidget(insert_at, row_widget)
            insert_at += 1

    # -- inspector edit handlers (direct config writes) ------------------
    # The name and the address count when they are finished: with Enter, on
    # leaving the field, with another selection, by a save.
    def _on_selection_changed(self):
        self._take_name_and_address()
        # Also the field with the cursor: it is for other fixtures now.
        self._refresh_inspector(force=True)

    def _take_name_and_address(self) -> None:
        self._take_name()
        self.insp_address.interpretText()

    def _take_name(self) -> None:
        field = self.insp_name
        if field.isModified():
            # Written anew it has no typing left for Ctrl+Z to take back.
            field.setText(field.text())
            self._on_inspector_name(field.text())

    def _address_finished(self) -> None:
        line = self.insp_address.lineEdit()
        if line.isUndoAvailable():
            selected = line.hasSelectedText()
            line.setText(line.text())
            if selected:
                line.selectAll()

    def _inspected_row(self) -> int:
        """The row of the fixture the inspector is for, or -1. Not that of
        the selection, which may be another one already."""
        if self._is_rebuilding:
            return -1
        return next((row for row, fixture in enumerate(self.config.fixtures)
                     if fixture is self._inspected), -1)

    def _on_inspector_name(self, text: str):
        row = self._inspected_row()
        if row < 0 or self.config.fixtures[row].name == text:
            return
        fixture = self.config.fixtures[row]
        with self._step("rename", [fixture]):
            old, fixture.name = fixture.name, text
            # The groups remember their order and rows by name.
            for group in self.config.groups.values():
                group.fixture_renamed(old, text)
        item = self.table.item(row, COL_FIXTURE)
        if item is not None:
            item.setText(text)
        self.inspector_title.setText(text or fixture.model)
        self._sync_fingerprint()
        self._notify_main_window_soon()

    def _on_inspector_universe(self, value: float):
        """Another universe for all selected fixtures. The arrows go past
        those that have no room."""
        value = int(value)
        lamps = [lamp for lamp in self._selected_fixtures()
                 if lamp.universe != value]
        if not lamps or self._is_rebuilding:
            return
        field, way = self.insp_universe, self.insp_universe.stepping
        universes = [value] if not way else range(
            value, int(field.maximum()) + 1) if way > 0 else range(
                value, int(field.minimum()) - 1, -1)
        self._repatch("universe", lamps, [
            lambda lamp, universe=universe: (
                universe, lamp.current_mode, fixture_channel_count(lamp))
            for universe in universes])

    def _repatch(self, what: str, lamps: list, changes: list, left: int = 0):
        """Another mode or universe for these fixtures, one undo step.
        ``change(lamp)`` is its (universe, mode, number of channels), the
        first of ``changes`` with room counts. All get free addresses, or
        nothing changes. Then everything shows it, and the status bar says
        what else happened. ``left`` were selected too, but do not have the
        mode."""
        def patch():
            return {id(lamp): (lamp.universe, lamp.address,
                               lamp.current_mode) for lamp in lamps}

        def write_patch(values):
            for lamp in lamps:
                (lamp.universe, lamp.address,
                 lamp.current_mode) = values[id(lamp)]

        before = now = patch()
        made = set()        # universes that this walk made
        if self._repatched is not None:
            # On the way through the universes or modes with an arrow each
            # one is looked at from where the fixtures came from. Otherwise
            # those that are passed would leave their mark on the addresses.
            last, when, was, became, new = self._repatched
            if last == what and became == now \
                    and time.monotonic() - when <= MERGE_PAUSE_S:
                before, made = was, new
        full = []       # (universe, channels) without room
        with self._step(what, lamps, run=(what, *now)):
            write_patch(before)
            for change in changes:
                wanted = {id(lamp): change(lamp) for lamp in lamps}
                asked = [(lamp, wanted[id(lamp)][0], wanted[id(lamp)][2])
                         for lamp in lamps]
                found = free_addresses(self.config.fixtures, asked)
                if found.addresses is not None:
                    break
                full.append((found.full, channels_needed(asked, found.full)))
            if found.addresses is None:
                write_patch(now)
            else:
                write_patch({key: (universe, found.addresses[key], mode)
                             for key, (universe, mode, _n) in wanted.items()})
                made = self._universes_on_the_way(made)
        if found.addresses is None:
            self._refresh_inspector(force=True)
            universe, channels = full[0]
            self._say(QCoreApplication.translate(
                "FixturesTab", "Nothing was changed: no room for {0} "
                "channels in universe {1}.").format(channels, universe))
            return
        self._repatched = what, time.monotonic(), before, patch(), made
        self._show_patch()
        self._refresh_inspector(force=True)
        self._notify_main_window()
        moved = sum(before[id(lamp)][1] != lamp.address for lamp in lamps)
        self._say(*filter(None, (
            full and QCoreApplication.translate(
                "FixturesTab", "Left out, no room: {0}.").format(
                    universe_list(universe for universe, _n in full)),
            moved and QCoreApplication.translate(
                "FixturesTab", "New address for {0} fixture(s).").format(
                    moved),
            self._left_alone(left))))

    def _universes_on_the_way(self, made: set) -> set:
        """Make the universes the fixtures need now, and take those away
        that this walk made (``made``) and left again: an empty one can take
        the ArtNet number of another. Returns those it made that are left."""
        config = self.config
        passed = made - {lamp.universe for lamp in config.fixtures}
        if passed:
            # A new table: the output reads the old one meanwhile.
            config.universes = {uid: universe for uid, universe
                                in config.universes.items()
                                if uid not in passed}
        there = set(config.universes)
        config.ensure_universes_for_fixtures()
        return made - passed | set(config.universes) - there

    @staticmethod
    def _left_alone(count: int) -> str:
        return count and QCoreApplication.translate(
            "FixturesTab", "{0} fixture(s) do not have this mode and stay "
            "as they are.").format(count) or ""

    def _say(self, *texts) -> None:
        """In the status bar of the window. Without a text what stands there
        goes: it was about something before."""
        window = self.window()
        if hasattr(window, "statusBar"):
            window.statusBar().showMessage(
                " · ".join(filter(None, texts)), 8000)

    def _show_patch(self):
        """The MODE, UNI and ADDRESS cells again, and what goes with them."""
        for row, fixture in enumerate(
                self.config.fixtures[:self.table.rowCount()]):
            channels = fixture_channel_count(fixture)
            for column, text in (
                    (COL_MODE, f"{channels} CH"),
                    (COL_UNI, f"U{fixture.universe}"),
                    (COL_ADDRESS, format_address_range(
                        fixture.address, channels))):
                item = self.table.item(row, column)
                if item is not None and item.text() != text:
                    item.setText(text)
        self._update_conflict_indicators()
        self._update_status_strip()
        self._sync_fingerprint()

    def _on_inspector_address(self, value: int):
        row = self._inspected_row()
        if row < 0 or self.config.fixtures[row].address == value:
            return
        fixture = self.config.fixtures[row]
        with self._step("address", [fixture], run=("address", id(fixture))):
            fixture.address = value
        item = self.table.item(row, COL_ADDRESS)
        if item is not None:
            item.setText(format_address_range(
                value, fixture_channel_count(fixture)))
        self._update_conflict_indicators()
        self._sync_fingerprint()
        self._notify_main_window_soon()

    def _on_inspector_mode(self, index: int):
        """Another mode for the selected fixtures of its model."""
        chosen = self.insp_mode.itemData(index)
        if chosen is None or self._is_rebuilding:
            return
        maker, model, name = chosen
        lamps = self._selected_fixtures()
        channels = {}
        for lamp in lamps:
            if (lamp.manufacturer, lamp.model) == (maker, model):
                mode = next((mode for mode in lamp.available_modes
                             if mode.name == name), None)
                if mode is not None:
                    channels[id(lamp)] = mode.channels
        left = len(lamps) - len(channels)
        lamps = [lamp for lamp in lamps if id(lamp) in channels
                 and lamp.current_mode != name]
        if lamps:
            self._repatch("mode", lamps, [lambda lamp: (
                lamp.universe, name, channels[id(lamp)])], left)
        else:
            self._refresh_inspector(force=True)
            self._say(self._left_alone(left))

    def _on_inspector_group(self, text: str):
        """The inspector's "Primary group" combo: edits groups[0] ONLY, of
        every selected fixture.

        Secondary memberships survive (only groups[0] is replaced).
        Picking a group
        the fixture is already a secondary member of promotes it to
        primary (the old primary membership is what the edit replaces);
        picking "" drops the primary membership and promotes the next
        group, matching the old clear behavior for single-group
        fixtures. Membership add/remove lives in the table context menu.
        """
        lamps = [lamp for lamp in self._selected_fixtures()
                 if primary_group_name(lamp) != text]
        if not lamps or self._is_rebuilding:
            return
        with self._step("primary", lamps):
            for lamp in lamps:
                rest = [g for g in lamp.groups[1:] if g != text]
                lamp.groups = ([text] + rest) if text else rest
            self._update_groups()
        self._after_group_assignment("")
        # The other editors follow the (possibly new) group.
        self._refresh_inspector(force=True)

    def _on_inspector_role(self, text: str):
        """The role of the primary group of each selected fixture."""
        if self._is_rebuilding:
            return
        lamps = self._selected_fixtures()
        groups = {id(group): group for group in (
            primary_group(self.config, lamp) for lamp in lamps)
            if group is not None}
        groups = [group for group in groups.values()
                  if group.lighting_role != text]
        if groups:
            with self._step("role", groups):
                for group in groups:
                    group.lighting_role = text
            self._refresh_groups_panel()
            self._sync_fingerprint()
            self._notify_main_window()
        # Also when no group changed: the box shows what was chosen, but a
        # fixture in no group did not get it.
        self._refresh_inspector(force=True)
        without = sum(not lamp.groups for lamp in lamps)
        self._say(without and QCoreApplication.translate(
            "FixturesTab", "{0} fixture(s) are in no group and have no "
            "role.").format(without))

    # ------------------------------------------------------------------
    # Status strip
    # ------------------------------------------------------------------
    def _update_status_strip(self):
        """Counts + per-universe usage (reference bottom strip)."""
        from gui.tabs.configuration_tab import channels_used

        n_fixtures = len(self.config.fixtures)
        n_groups = len(self.config.groups)
        if n_fixtures == 1:
            fixture_text = QCoreApplication.translate("FixturesTab", "1 fixture")
        else:
            fixture_text = QCoreApplication.translate(
                "FixturesTab", "{0} fixtures").format(n_fixtures)
        if n_groups == 1:
            group_text = QCoreApplication.translate("FixturesTab", "1 group")
        else:
            group_text = QCoreApplication.translate(
                "FixturesTab", "{0} groups").format(n_groups)
        self.summary_label.setText(f"{fixture_text} · {group_text}")

        universe_ids = sorted(
            {f.universe for f in self.config.fixtures}
            | set((self.config.universes or {}).keys()))
        usage = " · ".join(
            f"U{uid} {channels_used(self.config, uid)}/512"
            for uid in universe_ids)
        dark = sorted(self.config.dark_universes())
        if dark:
            # In front: with many universes the end is cut off.
            usage = QCoreApplication.translate(
                "FixturesTab", "NO OUTPUT: {0} (deleted in Setup)").format(
                    ", ".join(f"U{uid}" for uid in dark)) + " · " + usage
        self.universe_usage_label.setText(usage)
        self.universe_usage_label.setToolTip(usage)

    # ------------------------------------------------------------------
    # Fixture CRUD
    # ------------------------------------------------------------------
    def _scan_fixture_files(self) -> list:
        """Every .qxf reachable in the bundled + platform QLC+ fixture
        directories, as dicts the browser dialog consumes. The bundled
        custom_fixtures/ come first and are tagged 'bundled'."""
        from utils.fixture_library import all_fixture_files
        return all_fixture_files()

    # ------------------------------------------------------------------
    # Table context menu (Duplicate / Remove)
    # ------------------------------------------------------------------
    def _build_table_context_menu(self, has_row: bool = True) -> QtWidgets.QMenu:
        """The patch-table right-click menu.

        "Add fixture..." is always offered (so a right-click on empty space
        adds one); Duplicate / Remove / Assign to group are added when a row
        is under the cursor. Split out from :meth:`_show_table_context_menu`
        so the wiring is testable without popping the (blocking) menu.
        """
        menu = QtWidgets.QMenu(self.table)
        add_action = menu.addAction(QCoreApplication.translate("FixturesTab", "Add fixture..."))
        add_action.triggered.connect(self._add_fixture)

        # Addressing actions are table-wide, so they ride along whether
        # or not a row is under the cursor. Untangle only lights up
        # when the lint actually flags something.
        menu.addSeparator()
        untangle_action = menu.addAction(QCoreApplication.translate("FixturesTab", "Untangle addresses"))
        untangle_action.setToolTip(
            QCoreApplication.translate("FixturesTab", "Move only the conflicting fixtures to the nearest free "
            "addresses; everything else stays put."))
        untangle_action.setEnabled(
            not lint_dmx_addresses(self.config.fixtures).is_clean)
        untangle_action.triggered.connect(self._untangle_addresses)
        compact_action = menu.addAction(QCoreApplication.translate("FixturesTab", "Compact addresses"))
        compact_action.setToolTip(
            QCoreApplication.translate("FixturesTab", "Repack each universe to consecutive addresses with no "
            "gaps, keeping the current order."))
        compact_action.setEnabled(bool(self.config.fixtures))
        compact_action.triggered.connect(self._compact_addresses)

        menu.addSeparator()
        number_action = menu.addAction(QCoreApplication.translate(
            "FixturesTab", "Number all fixtures"))
        number_action.setEnabled(bool(self.config.fixtures))
        number_action.triggered.connect(
            lambda: self._number(self.config.fixtures))

        if not has_row:
            return menu
        if len(self._selected_fixture_rows()) > 1:
            menu.addAction(QCoreApplication.translate(
                "FixturesTab", "Number {0} fixtures").format(
                    len(self._selected_fixture_rows()))).triggered.connect(
                        lambda: self._number([
                            self.config.fixtures[row] for row in
                            self._selected_fixture_rows()]))
        menu.addSeparator()

        count = len(self._selected_fixture_rows())
        duplicate_action = menu.addAction(
            QCoreApplication.translate("FixturesTab", "Duplicate")
            if count <= 1 else QCoreApplication.translate(
                "FixturesTab", "Duplicate {0} fixtures").format(count))
        duplicate_action.triggered.connect(self._duplicate_fixture)
        StageView.show_key(duplicate_action, self.DUPLICATE)
        remove_action = menu.addAction(
            QCoreApplication.translate("FixturesTab", "Delete")
            if count <= 1 else QCoreApplication.translate(
                "FixturesTab", "Delete {0} fixtures").format(count))
        remove_action.triggered.connect(self._remove_fixture)
        StageView.show_key(remove_action,
                           QtGui.QKeySequence.StandardKey.Delete)

        # Assign to group: MEMBERSHIP editing over every selected row.
        # Entries are checkable and reflect the selection's membership
        # (checked = every selected fixture has the group). Clicking an
        # unchecked group ADDS the membership to the fixtures missing it
        # (append - existing memberships are never touched); clicking a
        # checked one REMOVES that membership from the whole selection.
        rows = self._selected_fixture_rows()
        selected = [self.config.fixtures[r] for r in rows]
        assign_menu = menu.addMenu(QCoreApplication.translate("FixturesTab", "Assign to group"))
        if len(rows) > 1:
            assign_menu.setTitle(QCoreApplication.translate("FixturesTab", "Assign {0} to group").format(len(rows)))
        for name in self.config.groups:
            act = assign_menu.addAction(name)
            act.setCheckable(True)
            act.setChecked(bool(selected)
                           and all(name in f.groups for f in selected))
            act.triggered.connect(
                lambda _checked, g=name: self._assign_selected_to_group(g))
        if self.config.groups:
            assign_menu.addSeparator()
        new_group_action = assign_menu.addAction(QCoreApplication.translate("FixturesTab", "New group..."))
        new_group_action.triggered.connect(self._assign_selected_to_new_group)
        # Ungroup clears the selection's whole membership list.
        assign_menu.addSeparator()
        clear_action = assign_menu.addAction(QCoreApplication.translate("FixturesTab", "Ungroup"))
        clear_action.triggered.connect(
            lambda: self._assign_selected_to_group(""))

        if self.config.stage_layers:
            layer_menu = menu.addMenu(QCoreApplication.translate(
                "FixturesTab", "Assign to layer") if len(rows) == 1
                else QCoreApplication.translate(
                    "FixturesTab", "Assign {0} to layer").format(len(rows)))
            self._add_layer_entries(layer_menu)

        # Make primary: reorder a single fixture's membership so the
        # picked group becomes groups[0] ("first group wins" for data
        # color, orientation defaults, role and export intensity). Only
        # meaningful for one multi-group fixture.
        if len(selected) == 1 and len(selected[0].groups) > 1:
            assign_menu.addSeparator()
            primary_menu = assign_menu.addMenu(QCoreApplication.translate("FixturesTab", "Make primary"))
            for name in selected[0].groups:
                act = primary_menu.addAction(name)
                act.setCheckable(True)
                act.setChecked(name == selected[0].groups[0])
                act.triggered.connect(
                    lambda _checked, g=name: self._make_selected_primary(g))
        return menu

    # -- the layer ------------------------------------------------------
    def _add_layer_entries(self, menu):
        """An entry per layer, the lowest first, and one for none; the one
        that all selected fixtures are on is checked."""
        on = {self.config.fixtures[row].layer
              for row in self._selected_fixture_rows()}
        for layer in [*self.config.layers_by_height(), None]:
            if layer is None:
                menu.addSeparator()
                name, text = "", QCoreApplication.translate(
                    "FixturesTab", "None")
            else:
                name = layer.name
                text = f"{name} ({layer.z_height:g} m)"
            action = menu.addAction(text.replace("&", "&&"))
            if layer is not None:
                strike_hidden(action, layer)
            action.setCheckable(True)
            action.setChecked(on == {name})
            action.triggered.connect(
                lambda _checked, name=name: self._assign_selected_to_layer(
                    name))

    def _on_cell_double_clicked(self, row: int, column: int):
        """The number is typed in its cell; the layers to choose from open
        at theirs."""
        if column == COL_NUM:
            self.table.editItem(self.table.item(row, column))
            return
        if column != COL_LAYER or not self.config.stage_layers:
            return
        menu = QtWidgets.QMenu(self.table)
        self._add_layer_entries(menu)
        cell = self.table.visualItemRect(self.table.item(row, column))
        menu.exec(self.table.viewport().mapToGlobal(cell.bottomLeft()))
        menu.deleteLater()

    def _assign_selected_to_layer(self, name: str):
        """The same as on the Stage tab: to the height of the layer, and
        off a truss of another one. One undo step."""
        fixtures = [self.config.fixtures[row]
                    for row in self._selected_fixture_rows()]
        if not fixtures:
            return
        before = self._layer_state(fixtures)
        with self._step("layer", fixtures):
            for fixture in fixtures:
                write(fixture, put_on(
                    self.config, fixture, fixture.get_effective_z(
                        primary_group(self.config, fixture)), name))
        if self._layer_state(fixtures) == before:
            return
        self._refresh_layer_column()
        self._refresh_inspector()
        self._notify_main_window()

    # -- the number -----------------------------------------------------
    def set_number(self, row: int, number) -> None:
        """The user gives a fixture a number, None for none."""
        fixture = self.config.fixtures[row]
        if fixture.number == number:
            return
        with self._step("set number", [fixture]):
            fixture.number = number
        self._after_numbers(double_note(self.config, [fixture]))

    def _number(self, fixtures) -> None:
        """Number fixtures, see gui/fixture_numbering.py."""
        self.rig_undo.follow(self.config)
        self._after_numbers(number_lamps(
            self, self.config, self.rig_undo, fixtures))

    def _after_numbers(self, said: str) -> None:
        self._refresh_numbers()
        self._notify_main_window()      # the plan shows them too
        if said:
            self._say(said)

    @staticmethod
    def _layer_state(fixtures) -> list:
        return [(f.layer, f.docked_to, f.z, f.z_uses_group_default)
                for f in fixtures]

    def _join_active_layer(self, fixture: Fixture):
        """A new fixture stands on the layer that is edited, at its height:
        anywhere else it would be locked or look as if it were."""
        write(fixture, put_on(self.config, fixture, fixture.z,
                              self.active_layer()))

    def _untangle_addresses(self):
        """Resolve DMX overlaps by moving only the offenders (pure
        logic in utils/dmx_conflicts.untangle_addresses)."""
        from utils.dmx_conflicts import untangle_addresses
        self._apply_address_moves(
            "untangle", *untangle_addresses(self.config.fixtures))

    def _compact_addresses(self):
        """Repack each universe to consecutive gap-free addresses."""
        from utils.dmx_conflicts import compact_addresses
        self._apply_address_moves(
            "compact", *compact_addresses(self.config.fixtures))

    def _apply_address_moves(self, what: str, moves: dict,
                             unresolved: list):
        """Write bulk address changes into the config, one undo step
        ``what``, and refresh the table + lint; fixtures that could not be
        placed are named."""
        with self._step(what, [self.config.fixtures[i] for i in moves]):
            for index, address in moves.items():
                self.config.fixtures[index].address = address
        if moves:
            self.update_from_config(force=True)
            self._notify_main_window()
        if unresolved:
            names = ", ".join(
                self.config.fixtures[i].name for i in unresolved
                if 0 <= i < len(self.config.fixtures))
            QtWidgets.QMessageBox.warning(
                self, QCoreApplication.translate("FixturesTab", "Addresses"),
                QCoreApplication.translate("FixturesTab", "No free address range fits these fixtures in their universe; they were left unchanged:\n{0}").format(names))

    def _assign_selected_to_group(self, group_name: str):
        """Toggle ``group_name`` membership on every selected fixture.

        Membership editing, not replacement: when at least one selected
        fixture lacks the group, it is APPENDED to those fixtures'
        `groups` (their existing memberships stay untouched - a fixture
        already in another group keeps it and gains this one as a
        secondary). When every selected fixture already has the group,
        the click removes that membership instead (the menu entry shows
        checked in that state). "" is Ungroup: clears the whole
        membership list. Always mutate `fixture.groups` in place.
        """
        rows = self._selected_fixture_rows()
        if not rows:
            return
        fixtures = [self.config.fixtures[r] for r in rows]
        with self._step("groups", fixtures):
            self._toggle_group(fixtures, group_name)
            self._update_groups()
        self._after_group_assignment(group_name)

    @staticmethod
    def _toggle_group(fixtures: list, group_name: str):
        if not group_name:
            for fixture in fixtures:
                fixture.groups = []
        elif all(group_name in f.groups for f in fixtures):
            for fixture in fixtures:
                fixture.groups[:] = [g for g in fixture.groups
                                     if g != group_name]
        else:
            for fixture in fixtures:
                if group_name not in fixture.groups:
                    fixture.groups.append(group_name)

    def _make_selected_primary(self, group_name: str):
        """Move ``group_name`` to groups[0] of the selected fixture
        (first group wins: data color, orientation defaults, role and
        export intensity follow the primary group)."""
        row = self._selected_fixture_row()
        if row < 0:
            return
        fixture = self.config.fixtures[row]
        if group_name not in fixture.groups:
            return
        with self._step("primary", [fixture]):
            fixture.groups[:] = [group_name] + [
                g for g in fixture.groups if g != group_name]
            self._update_groups()
        self._after_group_assignment(group_name)

    def _assign_selected_to_new_group(self):
        """Prompt for a new group name, create it, and assign the selection."""
        rows = self._selected_fixture_rows()
        if not rows:
            return
        name, ok = QtWidgets.QInputDialog.getText(
            self, QCoreApplication.translate("FixturesTab", "New Group"), QCoreApplication.translate("FixturesTab", "Group name:"))
        name = name.strip() if ok else ""
        if not name:
            return
        fixtures = [self.config.fixtures[row] for row in rows]
        with self._step("groups", fixtures):
            self._put_group(name)
            self._toggle_group(fixtures, name)
            self._update_groups()
        self._after_group_assignment(name)

    def _after_group_assignment(self, group_name: str):
        """Shared refresh after fixtures change group (mirrors the inspector
        group-change path but for a multi-row assignment)."""
        # Sync the GROUP column text from the model: the assignment changed
        # several fixtures' membership, and _refresh_all_row_visuals only
        # recolors cells - it does not rewrite their text (that is why the
        # group name looked stale after a multi-select assign). Text is the
        # FULL membership list, not just the primary group.
        for row in range(min(self.table.rowCount(),
                             len(self.config.fixtures))):
            item = self.table.item(row, COL_GROUP)
            if item is not None:
                fixture = self.config.fixtures[row]
                item.setText(group_column_text(fixture))
                item.setToolTip(group_column_tooltip(fixture))
        self._update_groups()
        self._refresh_all_row_visuals()
        self._update_conflict_indicators()
        if group_name and group_name in self.config.groups:
            self._selected_group = group_name
        elif self._selected_group not in self.config.groups:
            self._selected_group = None
        self._refresh_groups_panel()
        self._refresh_inspector()
        self._update_status_strip()
        self._sync_fingerprint()
        self._notify_main_window()

    def _duplicate_group(self, name: str):
        """Duplicate a group's settings (lighting role) into a new, empty
        group. Membership is deliberately not copied; the copy is ready
        to receive its own fixtures (add them via the table's Assign
        menu - fixtures can belong to several groups)."""
        source = self.config.groups.get(name)
        if source is None:
            return
        new_name = self._unique_group_name(f"{name} copy")
        with self._step("duplicate", []) as step:
            self._put_group(new_name, source.lighting_role)
            step.named = [source]
            step.about = [self.config.groups[new_name]]
        self._show_new_group(new_name)

    def _delete_group(self, name: str):
        """Delete a group: remove that MEMBERSHIP from every fixture that
        lists it (the fixtures themselves survive, keeping their other
        memberships; the next listed group becomes primary where this
        was groups[0]), then drop the group itself."""
        group = self.config.groups.get(name)
        with self._step("delete", [group] if group else []):
            for fixture in self.config.fixtures:
                if name in fixture.groups:
                    fixture.groups[:] = [
                        g for g in fixture.groups if g != name]
            self.config.groups.pop(name, None)
            self._update_groups()
        self.group_colors.pop(name, None)
        if self._selected_group == name:
            self._selected_group = None
        self._after_group_assignment("")

    def _unique_group_name(self, base: str) -> str:
        if base not in self.config.groups:
            return base
        i = 2
        while f"{base} {i}" in self.config.groups:
            i += 1
        return f"{base} {i}"

    def _show_group_context_menu(self, name: str, global_pos):
        menu = QtWidgets.QMenu(self)
        add_action = menu.addAction(QCoreApplication.translate("FixturesTab", "Add group..."))
        add_action.triggered.connect(self._add_group)
        duplicate_action = menu.addAction(QCoreApplication.translate("FixturesTab", "Duplicate group"))
        duplicate_action.triggered.connect(
            lambda: self._duplicate_group(name))
        delete_action = menu.addAction(QCoreApplication.translate("FixturesTab", "Delete group"))
        delete_action.triggered.connect(
            lambda: self._delete_group(name))
        menu.addSeparator()
        # Deterministic topology (v1.5): the group's fixture order is
        # what Group:N targets and chases run along.
        group = self.config.groups.get(name)
        spatial_action = menu.addAction(QCoreApplication.translate("FixturesTab", "Order spatially (stage X, Y)"))
        spatial_action.setCheckable(True)
        spatial_action.setChecked(
            getattr(group, "order_mode", "manual") == "spatial")
        spatial_action.triggered.connect(
            lambda checked: self._set_group_order_mode(name, checked))
        matrix_action = menu.addAction(QCoreApplication.translate("FixturesTab", "Matrix grid..."))
        matrix_action.setEnabled(bool(group and group.fixtures))
        matrix_action.triggered.connect(lambda: self._edit_matrix(name))
        menu.exec(global_pos)

    def _edit_matrix(self, name: str):
        """Make the group a surface, or correct its rows."""
        from gui.dialogs.matrix_grid_dialog import MatrixGridDialog
        group = self.config.groups.get(name)
        if group is None or not group.fixtures:
            return
        dialog = MatrixGridDialog(self.config, group, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            matrix = dialog.result_matrix()
            if matrix == group.matrix:
                return
            with self._step("matrix", [group]):
                group.matrix = matrix
            self._refresh_groups_panel()
            self._sync_fingerprint()
            self._notify_main_window()

    def _set_group_order_mode(self, name: str, spatial: bool):
        """Toggle a group between spatial and manual (current-order) mode."""
        group = self.config.groups.get(name)
        if group is None:
            return
        with self._step("order", [group]):
            if spatial:
                group.sort_spatially()
            else:
                # Manual mode pins whatever order is current.
                group.set_manual_order([f.name for f in group.fixtures])
        self._sync_fingerprint()
        self._notify_main_window()

    def _show_groups_panel_menu(self, panel, pos):
        """Right-click on empty groups-panel space: offer Add group."""
        menu = QtWidgets.QMenu(self)
        add_action = menu.addAction(QCoreApplication.translate("FixturesTab", "Add group..."))
        add_action.triggered.connect(self._add_group)
        menu.exec(panel.mapToGlobal(pos))

    def _show_table_context_menu(self, pos: QtCore.QPoint):
        """Right-click on the patch table.

        On a row: select it (if not already) and offer Add / Duplicate /
        Remove / Assign. On empty space: offer just Add fixture.
        """
        index = self.table.indexAt(pos)
        has_row = index.isValid()
        if has_row:
            row = index.row()
            selection_model = self.table.selectionModel()
            selected_rows = ({i.row() for i in selection_model.selectedRows()}
                             if selection_model is not None else set())
            if row not in selected_rows:
                self.table.selectRow(row)
        menu = self._build_table_context_menu(has_row=has_row)
        menu.exec(self.table.viewport().mapToGlobal(pos))

    def _add_fixture(self):
        """Open the fixture browser and add the picked fixture(s)."""
        from gui.dialogs.fixture_browser_dialog import FixtureBrowserDialog
        from gui.dialogs.gdtf_share_pane import GDTFSharePane
        try:
            fixture_files = self._scan_fixture_files()
            if not fixture_files:
                raise Exception("No fixture files found in QLC+ directories")

            dialog = FixtureBrowserDialog(
                fixture_files, parent=self,
                rescan=self._scan_fixture_files,
                share_pane=GDTFSharePane())
            if dialog.exec() == QDialog.DialogCode.Accepted:
                selected = dialog.selection()
                if selected:
                    self._add_fixtures_from_qxf(*selected)
                    self.table.setFocus()       # for Del and Ctrl+D

        except Exception as e:
            user_warnings.warn(f"Adding the fixture failed: {e}", category="fixture-library")
            logger.exception("Adding the fixture failed")

    def _find_next_available_address(self, channel_count: int) -> tuple:
        """Find the next available DMX address that can fit the given channel count.

        Returns:
            tuple: (universe, address) for the next available slot
        """
        # Build a map of used addresses per universe
        used_addresses = {}  # universe -> list of (start, end) tuples

        for fixture in self.config.fixtures:
            universe = fixture.universe
            if universe not in used_addresses:
                used_addresses[universe] = []

            start = fixture.address
            end = fixture.address + fixture_channel_count(fixture) - 1
            used_addresses[universe].append((start, end))

        # Try to find space in existing universes first
        dark = self.config.dark_universes()
        for universe in range(1, 17):
            if universe in dark:
                continue        # it would have no output
            if universe not in used_addresses:
                # Empty universe, use address 1
                return (universe, 1)

            # Sort ranges by start address
            ranges = sorted(used_addresses[universe], key=lambda x: x[0])

            # Check if there's space at the beginning
            if ranges[0][0] > channel_count:
                return (universe, 1)

            # Check for gaps between fixtures
            for i in range(len(ranges) - 1):
                gap_start = ranges[i][1] + 1
                gap_end = ranges[i + 1][0] - 1
                if gap_end - gap_start + 1 >= channel_count:
                    return (universe, gap_start)

            # Check if there's space after the last fixture
            last_end = ranges[-1][1]
            if last_end + channel_count <= 512:
                return (universe, last_end + 1)

        # Fallback to universe 1, address 1 if all universes are somehow full
        return (1, 1)

    def _unique_fixture_name(self, base_name: str) -> str:
        """base_name, or 'base_name (2)', 'base_name (3)', ... if taken."""
        existing = {f.name for f in self.config.fixtures}
        if base_name not in existing:
            return base_name
        n = 2
        while f"{base_name} ({n})" in existing:
            n += 1
        return f"{base_name} ({n})"

    def _add_fixtures_from_qxf(self, fixture_path: str, quantity: int = 1,
                               mode_name: str = None):
        """Parse a .qxf and add ``quantity`` fixtures to the config, in the
        mode of that name, else in the first one.

        Each copy is patched at the next free (universe, address) slot -
        the free-slot search re-runs after every append, so multi-adds
        come out at consecutive non-overlapping addresses. On the stage
        they stand in a free row at the front edge. One undo step.
        """
        from utils.fixture_library import parse_fixture_file
        defn = parse_fixture_file(fixture_path)

        manufacturer = defn.manufacturer
        model = defn.model
        fixture_type = defn.legacy_type

        mode_data = [
            {'name': mode.name, 'channels': len(mode.channels)}
            for mode in defn.modes
        ]
        chosen = next((mode for mode in mode_data
                       if mode['name'] == mode_name), mode_data[0])

        added = []
        with self._step("add", added) as step:
            for _ in range(quantity):
                universe, address = self._find_next_available_address(
                    chosen['channels'])
                added.append(Fixture(
                    universe=universe,
                    address=address,
                    manufacturer=manufacturer,
                    model=model,
                    name=self._unique_fixture_name(model),
                    group="",
                    current_mode=chosen['name'],
                    available_modes=[
                        FixtureMode(name=mode['name'],
                                    channels=mode['channels'])
                        for mode in mode_data
                    ],
                    type=fixture_type,
                    definition_source=defn.source,
                    gdtf_fixture_type_id=defn.gdtf_fixture_type_id,
                ))
                self.config.fixtures.append(added[-1])
            place_new_lamps(self.config, added)
            if self.active_layer():
                for fixture in added:
                    self._join_active_layer(fixture)
            # The next free address may be in a new universe.
            self.config.ensure_universes_for_fixtures()
            step.about = added

        # Check if this fixture model is already cached
        from utils.fixture_utils import _fixture_definitions_cache
        fixture_key = f"{manufacturer}_{model}"
        alt_key = f"{manufacturer}_{model.replace(' ', '_')}"
        needs_caching = fixture_key not in _fixture_definitions_cache and alt_key not in _fixture_definitions_cache

        if needs_caching:
            # Show loading dialog with animated progress bar
            # Run the slow operation in a thread so animation keeps moving
            loading_dialog = QtWidgets.QDialog(self)
            loading_dialog.setWindowTitle(QCoreApplication.translate("FixturesTab", "Loading Fixture"))
            loading_dialog.setWindowModality(QtCore.Qt.WindowModality.WindowModal)
            loading_dialog.setFixedSize(320, 100)
            loading_dialog.setWindowFlags(
                loading_dialog.windowFlags() & ~QtCore.Qt.WindowType.WindowCloseButtonHint
            )

            layout = QtWidgets.QVBoxLayout(loading_dialog)
            layout.setContentsMargins(20, 15, 20, 15)

            label = QtWidgets.QLabel(QCoreApplication.translate("FixturesTab", "Loading {0} {1}...").format(manufacturer, model))
            label.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
            layout.addWidget(label)

            # Indeterminate progress bar (animated)
            progress_bar = QtWidgets.QProgressBar()
            progress_bar.setMinimum(0)
            progress_bar.setMaximum(0)  # This makes it indeterminate/animated
            progress_bar.setTextVisible(False)
            layout.addWidget(progress_bar)

            loading_dialog.show()
            QtWidgets.QApplication.processEvents()

            # Run caching in a background thread
            worker = DefinitionCacheWorker(manufacturer, model)
            worker.finished.connect(loading_dialog.accept)
            # A loading dialog is a progress indicator, not a question, so
            # never QDialog.exec() - the test suite's modal guard bans it
            # (docs/qt-gotchas.md #7) and a modal loop adds nothing here.
            # A plain QEventLoop waits for the worker while the shown
            # dialog keeps animating; the WindowModal flag still blocks
            # input to the tab underneath.
            wait_loop = QtCore.QEventLoop()
            worker.finished.connect(wait_loop.quit)
            worker.start()
            wait_loop.exec()
            worker.wait()  # Ensure thread is fully done
            if worker.error is not None:
                user_warnings.warn(
                    f"Loading the definition of {manufacturer} {model} "
                    f"failed: {worker.error}", category="fixture-library")
        else:
            # Already cached, no need for loading dialog
            get_cached_fixture_definitions({(manufacturer, model)})

        # A fresh parse may now resolve models that missed earlier.
        self._definition_memo.pop((manufacturer, model), None)

        # Refresh table
        self.update_from_config()
        self._select_fixtures(added)

        # Notify main window of changes
        self._notify_main_window()

        logger.info(f"Added {quantity}x fixture: {manufacturer} {model}")

    def _remove_fixture(self):
        """Delete the selected fixtures. Asks once."""
        lamps = self._selected_fixtures()
        if not lamps:
            return
        if len(lamps) == 1:
            title = QCoreApplication.translate(
                "FixturesTab", "Delete Fixture?")
            text = QCoreApplication.translate(
                "FixturesTab", "Delete {0} from the project?\n\n"
                "Undo brings it back.").format(
                    lamps[0].name or lamps[0].model)
        else:
            title = QCoreApplication.translate(
                "FixturesTab", "Delete Fixtures?")
            text = QCoreApplication.translate(
                "FixturesTab", "Delete {0} fixtures from the project?\n\n"
                "Undo brings them back.").format(len(lamps))
        yes = QtWidgets.QMessageBox.StandardButton.Yes
        if QtWidgets.QMessageBox.question(
                self, title, text,
                yes | QtWidgets.QMessageBox.StandardButton.No,
                QtWidgets.QMessageBox.StandardButton.No) == yes:
            self.delete_fixtures(lamps)
            self.table.setFocus()

    def delete_fixtures(self, lamps: list):
        """Delete fixtures without a question, one undo step. The row that
        takes the place of the first one is selected then."""
        gone = set(map(id, lamps))
        row = next(n for n, lamp in enumerate(self.config.fixtures)
                   if id(lamp) in gone)
        with self._step("delete", lamps):
            self.config.fixtures[:] = [
                lamp for lamp in self.config.fixtures if id(lamp) not in gone]
            self._update_groups()
            self.config.ensure_universes_for_fixtures()
        self.update_from_config(force=True)
        if self.config.fixtures:
            self._select_fixtures([self.config.fixtures[
                min(row, len(self.config.fixtures) - 1)]])
        self._notify_main_window()

    def _duplicate_fixture(self):
        """Copy the selected fixtures, to free addresses and beside their
        originals. The copies are selected then."""
        originals = self._selected_fixtures()
        if not originals:
            return
        with self._step("duplicate", []) as step:
            pairs = [(add_copy(self.config, original), original)
                     for original in originals]
            place_copies(self.config, pairs)
            for copy, original in pairs:
                layer_of_copy(self.config, self.active_layer(), copy,
                              original)
            number_copies(self.config, pairs)
            settle(self.config)
            step.about = [copy for copy, _original in pairs]
            step.named = originals
        self.update_from_config(force=True)
        self._select_fixtures(step.about)
        self.table.setFocus()       # the button had it: for Del and Ctrl+D
        self._notify_main_window()
        off = sum(bool(original.docked_to and not copy.docked_to)
                  for copy, original in pairs)
        self._say(came_off(off) if off else "")
        logger.info(f"Duplicated {len(pairs)} fixture(s)")
