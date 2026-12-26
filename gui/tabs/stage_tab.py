# gui/tabs/stage_tab.py
"""Setup > Stage, rebuilt to the reference screen
docs/design/screens/04-setup-stage.html.

Anatomy (top to bottom, left to right):

- a slim 38px action strip. Right-aligned: the "ACTIVE LAYER" micro
  caption, a bordered segmented chip group (ALL + one chip per stage
  layer + "+ LAYER" + "DEFINE..."), the "OTHERS: 25% · LOCKED" hint,
  a disabled "MORPH..." button and "EXPORT RIDER PDF".
- a 260px LIBRARY panel on the left, top to bottom: an expanded
  "STAGE SETTINGS" section (itself split into STAGE / MARKS / LAYERS
  collapsibles - STAGE combines dimensions, grid and view, and it is
  what you set first), then "RIG · FIXTURES" group rows (3px left
  border in the group color, caps name, "4x · FLOWN" mono count +
  dominant layer; clicking selects that group's fixtures on the plan),
  then a 2-column tile grid of stage elements, then one of trusses plus
  a dashed hint box. Every section collapses via the same header
  affordance and remembers its state in QSettings. PLOT STAGE / LAUNCH
  VISUALIZER / the TCP status readout are pinned to the panel's foot,
  outside the collapsibles.
- the plan (StageView) in the middle, with non-interactive overlay
  chrome parented to the view: a top-left caption, a top-right accent
  badge naming the active layer, a bottom-left legend and a bottom-
  right title block.
- a 448px right column: a 30px "3D PREVIEW" header with POP-OUT and a
  collapse chevron, the embedded 3D visualizer, a SELECTION card
  (name + group color, X/Y/Z stat tiles, accent LAYER combo, an
  accent-bordered hint, the orientation editor) and a LAYERS section.

Every control that used to live in the left rail kept its attribute
name; the tab's public contract (update_from_config / save_to_config,
layer chips, active-layer editing, element palette, truss docking, 3D
preview + pop-out, TCP notify + visualizer broadcast) is unchanged.
"""

import logging
import datetime
import math
import subprocess
import sys
import os

from PyQt6 import QtWidgets
from PyQt6.QtCore import (Qt, QTimer, QEvent, QCoreApplication,
                          pyqtSignal)

from utils.app_settings import app_settings
from utils.stage_element_catalog import goes_with, is_tower, is_truss
from config.models import (
    Configuration, Spot, StageLayer, primary_group, primary_group_name)
from .base_tab import BaseTab
from gui.dialog_buttons import dialog_buttons
from gui.hidden_layers import hidden_layer_names, hidden_layers_note
from gui.theme_style import active_tokens, bind_style, unbind_style
from gui.ui_metrics import (
    ACTION_STRIP_HEIGHT, PANE_HEADER_HEIGHT, TOOLBAR_BTN_WIDTH,
)
from gui import stage_arrange
from gui.StageView import StageView
from gui.stage_items import FixtureItem
from gui.dialogs.orientation_dialog import OrientationDialog, OrientationPanel
from gui.widgets.decimal_spin_box import DecimalSpinBox
from gui.widgets.embedded_visualizer import EmbeddedVisualizer
from gui.widgets.metre_spin_box import MetreSpinBox
from gui.widgets.place_field import PlaceField

logger = logging.getLogger(__name__)

# Reference column widths.
LIBRARY_WIDTH = 260
RIGHT_COLUMN_WIDTH = 448
# The least height of the 3D preview, with its own row of buttons.
PREVIEW_MIN_HEIGHT = 220

#: clicking within this radius (metres) of an existing mark selects it
#: instead of stacking a near-duplicate on top of it
MARK_SNAP_M = 0.5

# The stage-element kinds the reference screen shows first, in its
# order. Every other catalog kind follows so the palette keeps its full
# reach (the catalog carries 14 stage elements, the reference draws 8).
REFERENCE_ELEMENT_ORDER = (
    "drum-riser", "wedge", "amp", "mic-stand",
    "keys", "distro", "riser", "foh",
)


def _chevron_icon(expanded: bool, color: str, size: int = 12):
    """The collapsible-section marker.

    resources/icons ships chevron-left / chevron-right only, and Barlow
    has no chevron glyph, so the "expanded" marker is the right chevron
    rotated a quarter turn (pointing down). No new asset, no glyph.
    """
    from PyQt6.QtGui import QIcon, QTransform
    from gui.icons import line_icon

    icon = line_icon("chevron-right", color, size)
    if not expanded:
        return icon
    pixmap = icon.pixmap(size * 3, size * 3)
    if pixmap.isNull():
        return icon
    return QIcon(pixmap.transformed(QTransform().rotate(90)))


class _CollapsibleSection(QtWidgets.QWidget):
    """Header toggle + content container.

    The affordance the old STAGE SETTINGS section introduced (a checkable
    QToolButton whose text is a mono caps caption, hiding/showing a
    container below it), factored out so every library section speaks the
    same visual language. ``settings_key`` persists the expanded state
    under ``stage/section/<key>`` via ``utils.app_settings``.
    """

    def __init__(self, title: str, color: str, *, expanded: bool = True,
                 settings_key: str = "", margins=(16, 8, 16, 12),
                 spacing: int = 6, indent: int = 0, parent=None):
        super().__init__(parent)
        from gui.fonts import FONT_MONO

        self._color = color
        self._settings_key = settings_key
        self._indent = max(0, indent)
        if settings_key:
            stored = app_settings().value(
                f"stage/section/{settings_key}", expanded, type=bool)
            expanded = bool(stored)

        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self.toggle = QtWidgets.QToolButton()
        self.toggle.setText(title.upper())
        self.toggle.setCheckable(True)
        self.toggle.setToolButtonStyle(
            Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.toggle.setProperty("role", "topbar-icon")
        # A nested subsection indents its header (and content, via the
        # caller's left margin) so the hierarchy under STAGE SETTINGS reads
        # at a glance instead of sitting flush with its parent.
        left_pad = 16 + max(0, indent)
        self.toggle.setStyleSheet(
            "QToolButton {"
            f" font-family: \"{FONT_MONO}\"; font-size: 10px;"
            f" padding: 8px 16px 8px {left_pad}px; text-align: left; }}")
        self.toggle.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Expanding,
            QtWidgets.QSizePolicy.Policy.Fixed)
        # A QToolButton reports its label advance as its minimum width;
        # a long caption would widen the 260px library panel.
        self.toggle.setMinimumWidth(1)
        self.toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        outer.addWidget(self.toggle)

        self.container = QtWidgets.QWidget()
        self.content = QtWidgets.QVBoxLayout(self.container)
        self.content.setContentsMargins(*margins)
        self.content.setSpacing(spacing)
        outer.addWidget(self.container)

        self.toggle.setChecked(expanded)
        self.container.setVisible(expanded)
        self._sync_marker(expanded)
        self.toggle.toggled.connect(self._on_toggled)

    # -- content forwarding (keeps call sites terse) -------------------
    def addWidget(self, widget, *args):
        self.content.addWidget(widget, *args)

    def addLayout(self, layout, *args):
        self.content.addLayout(layout, *args)

    def addSpacing(self, px: int):
        self.content.addSpacing(px)

    def set_expanded(self, expanded: bool) -> None:
        self.toggle.setChecked(bool(expanded))

    def is_expanded(self) -> bool:
        return self.toggle.isChecked()

    def set_marker_color(self, color: str) -> None:
        """Re-ink the chevron (theme switch)."""
        self._color = color
        self._sync_marker(self.is_expanded())

    def _sync_marker(self, expanded: bool) -> None:
        self.toggle.setIcon(_chevron_icon(expanded, self._color))
        self.toggle.setToolTip(
            QCoreApplication.translate(
                "StageTab", "Collapse {0}").format(
                    self.toggle.text()) if expanded
            else QCoreApplication.translate(
                "StageTab", "Expand {0}").format(self.toggle.text()))

    def _on_toggled(self, checked: bool) -> None:
        self.container.setVisible(checked)
        self._sync_marker(checked)
        if self._settings_key:
            app_settings().setValue(
                f"stage/section/{self._settings_key}", bool(checked))


class _ElementTile(QtWidgets.QToolButton):
    """A palette tile: click places at stage centre, drag drops in place.

    The drag carries ``ELEMENT_MIME_TYPE`` with the catalog kind as its
    payload; StageView.dropEvent turns it into a stage element at the
    cursor. Clicking is untouched - the drag only starts once the press
    has travelled the platform's startDragDistance.
    """

    def __init__(self, kind: str, parent=None):
        super().__init__(parent)
        self.kind = kind
        self._press_pos = None

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._press_pos = event.position().toPoint()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if (self._press_pos is not None
                and event.buttons() & Qt.MouseButton.LeftButton
                and (event.position().toPoint() - self._press_pos
                     ).manhattanLength()
                >= QtWidgets.QApplication.startDragDistance()):
            self._press_pos = None
            # The press never gets its release once the drag loop takes
            # over; un-sink the button by hand or it stays pressed.
            self.setDown(False)
            self.start_drag()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self._press_pos = None
        super().mouseReleaseEvent(event)

    def start_drag(self):
        from PyQt6.QtGui import QDrag
        from gui.StageView import element_mime_data

        drag = QDrag(self)
        drag.setMimeData(element_mime_data(self.kind))
        pixmap = self.icon().pixmap(30, 30)
        if not pixmap.isNull():
            drag.setPixmap(pixmap)
            drag.setHotSpot(pixmap.rect().center())
        drag.exec(Qt.DropAction.CopyAction)


def ordered_element_specs(specs):
    """Catalog specs with the reference's eight tiles first."""
    by_kind = {spec.kind: spec for spec in specs}
    ordered = [by_kind.pop(kind) for kind in REFERENCE_ELEMENT_ORDER
               if kind in by_kind]
    ordered.extend(spec for spec in specs if spec.kind in by_kind)
    return ordered


def dominant_layer(fixtures) -> str:
    """The layer name most of a group's fixtures sit on ('-' when none).

    Ties break on first appearance, which keeps the readout stable for
    the common "all of them are flown" case.
    """
    counts = {}
    for fixture in fixtures:
        name = (getattr(fixture, "layer", "") or "").strip()
        if name:
            counts[name] = counts.get(name, 0) + 1
    if not counts:
        return "-"
    return max(counts, key=lambda name: counts[name])


def group_row_readout(fixtures) -> str:
    """The mono right-hand readout of a library group row: "4x · FLOWN"."""
    return f"{len(fixtures)}x · {dominant_layer(fixtures).upper()}"


class StageTab(BaseTab):
    """Stage layout and fixture positioning tab.

    Composes the StageView 2D plan with a fixture/element library on the
    left and the 3D preview + selection inspector on the right.
    """

    #: MORPH...: the shell opens the morph screen (Tools > Morph to Venue).
    morph_requested = pyqtSignal()

    def __init__(self, config: Configuration, parent=None):
        """Initialize stage tab

        Args:
            config: Shared Configuration object
            parent: Parent widget (typically MainWindow)
        """
        self._tokens = active_tokens()
        self._drag_note = ""    # what _show_drag_note shows

        super().__init__(config, parent)

        # Tab active state (for pausing TCP updates when not visible)
        self._tab_active = False

        # Throttle timer for TCP updates (avoid flooding during drag)
        self._tcp_update_timer = QTimer()
        self._tcp_update_timer.setSingleShot(True)
        self._tcp_update_timer.setInterval(100)  # 100ms throttle
        self._tcp_update_timer.timeout.connect(self._do_tcp_update)
        self._tcp_update_pending = False

    # ── UI construction ───────────────────────────────────────────────

    def setup_ui(self):
        """Build the reference screen: action strip, library panel, plan
        with overlay chrome, 3D preview + inspector column."""
        self._tokens = active_tokens()

        # Collects the changes of a drag for the panel and the lists.
        self._panel_timer = QTimer(self)
        self._panel_timer.setSingleShot(True)
        self._panel_timer.setInterval(50)
        self._panel_timer.timeout.connect(self._refresh_panel)

        outer_layout = QtWidgets.QVBoxLayout(self)
        outer_layout.setContentsMargins(0, 0, 0, 0)
        outer_layout.setSpacing(0)

        outer_layout.addWidget(self._build_action_strip())

        body_layout = QtWidgets.QHBoxLayout()
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.setSpacing(0)
        body_layout.addWidget(self._build_library_panel())
        body_layout.addWidget(self._build_plan_column(), 1)
        body_layout.addWidget(self._build_right_column())
        outer_layout.addLayout(body_layout, 1)

        self._refresh_layer_list()
        self._refresh_group_rows()
        self._update_selection_inspector([])
        self._refresh_plan_overlays()

    @staticmethod
    def _caption(text):
        """Micro-caption section header (replaces group-box chrome)."""
        from gui.typography import MicroLabel
        label = MicroLabel(text, point_size=8, tracking_em=0.12)
        # A non-wrapping QLabel reports its full text advance as its
        # minimum width, so a long caption would widen the 260px library
        # (and, in the offscreen font-less renders, blow it apart).
        label.setMinimumWidth(1)
        return label

    # -- action strip ---------------------------------------------------

    def _build_action_strip(self) -> QtWidgets.QWidget:
        """38px strip: ACTIVE LAYER chips, lock hint, MORPH, EXPORT."""
        from PyQt6.QtGui import QFont
        from gui.icons import line_icon
        from gui.typography import MicroLabel, display_font, mono_font

        tokens = self._tokens
        self._chip_font = mono_font(8, tracking_em=0.05)

        self.action_strip = strip = QtWidgets.QWidget()
        strip.setObjectName("StageActionStrip")
        strip.setProperty("role", "tab-page")
        strip.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        strip.setFixedHeight(ACTION_STRIP_HEIGHT)
        strip_row = QtWidgets.QHBoxLayout(strip)
        strip_row.setContentsMargins(16, 0, 16, 0)
        strip_row.setSpacing(8)
        strip_row.addStretch(1)

        strip_row.addWidget(
            MicroLabel(QCoreApplication.translate(
                "StageTab", "Active layer"), point_size=8, tracking_em=0.12))

        # Bordered segmented chip group. role="card" supplies the panel
        # background + 1px border; each segment is borderless and paints
        # accent-filled when checked (widget-local, see NEEDED-QSS).
        self.layer_bar = QtWidgets.QWidget()
        self.layer_bar.setProperty("role", "card")
        self.layer_bar.setAttribute(Qt.WidgetAttribute.WA_StyledBackground,
                                    True)
        bar_layout = QtWidgets.QHBoxLayout(self.layer_bar)
        bar_layout.setContentsMargins(0, 0, 0, 0)
        bar_layout.setSpacing(0)

        self._layer_chip_group = QtWidgets.QButtonGroup(self)
        self._layer_chip_group.setExclusive(True)

        self.all_layers_chip = QtWidgets.QPushButton(QCoreApplication.translate(
            "StageTab", "ALL"))
        self.all_layers_chip.setCheckable(True)
        self.all_layers_chip.setChecked(True)
        self.all_layers_chip.setToolTip(
            QCoreApplication.translate(
                "StageTab", "Edit all layers (no active-layer ghosting)"))
        self._style_segment(self.all_layers_chip)
        self._layer_chip_group.addButton(self.all_layers_chip)
        bar_layout.addWidget(self.all_layers_chip)

        # Per-layer chips are rebuilt from the config in
        # _refresh_layer_chips; this sub-layout keeps them grouped
        # between the ALL chip and the + LAYER chip.
        self._chip_host = QtWidgets.QHBoxLayout()
        self._chip_host.setSpacing(0)
        bar_layout.addLayout(self._chip_host)
        self.layer_chips = {}

        self.add_layer_chip = QtWidgets.QPushButton(QCoreApplication.translate(
            "StageTab", "+ LAYER"))
        self.add_layer_chip.setToolTip(QCoreApplication.translate(
            "StageTab", "Add a stage layer (named Z-plane)"))
        self._style_segment(self.add_layer_chip, divider=True)
        bar_layout.addWidget(self.add_layer_chip)

        self.define_layer_chip = QtWidgets.QPushButton(QCoreApplication.translate(
            "StageTab", "DEFINE..."))
        self.define_layer_chip.setToolTip(
            QCoreApplication.translate(
                "StageTab",
                "Rename the active layer or move it to another height"))
        self._style_segment(self.define_layer_chip, divider=True)
        bar_layout.addWidget(self.define_layer_chip)

        strip_row.addWidget(self.layer_bar)

        # Mirrors the reference's "ANDERE: 25 % · GESPERRT" hint - only
        # shown while a layer is active.
        self.layer_lock_hint = MicroLabel(
            QCoreApplication.translate(
                "StageTab", "Others: 25% · locked"), point_size=8, tracking_em=0.12)
        self.layer_lock_hint.setVisible(False)
        strip_row.addWidget(self.layer_lock_hint)

        strip_font = display_font(11, QFont.Weight.DemiBold, tracking_em=0.08)

        # Mark placement toggle: while checked, a click on the plan drops
        # a mark there (_on_aim_clicked). Auto-sized display-caps toggle - NOT
        # fixed-width, so it stays outside the clipping sweep's scope
        # (tests/visual/test_widget_clipping.py); the role's :checked rule
        # tints it while the mode is armed, like the Shows INSPECTOR
        # toggle.
        self.aim_btn = QtWidgets.QPushButton(QCoreApplication.translate(
            "StageTab", "PLACE MARK"))
        self.aim_btn.setProperty("role", "cta-outline")
        self.aim_btn.setFont(strip_font)
        self.aim_btn.setCheckable(True)
        self.aim_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.aim_btn.setToolTip(
            QCoreApplication.translate(
                "StageTab",
                "Click the stage plan to drop one mark there, on the floor.\n"
                "Hold Shift to keep placing. Movement effects and the Live\n"
                "tab aim at marks."))
        strip_row.addWidget(self.aim_btn)

        self.morph_btn = QtWidgets.QPushButton(QCoreApplication.translate(
            "StageTab", "MORPH..."))
        self.morph_btn.setIcon(line_icon("morph", tokens["text_secondary"]))
        self.morph_btn.setProperty("role", "cta-outline")
        self.morph_btn.setFont(strip_font)
        self.morph_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.morph_btn.setToolTip(QCoreApplication.translate(
            "StageTab", "Take this show to another venue's rig"))
        self.morph_btn.clicked.connect(lambda: self.morph_requested.emit())
        strip_row.addWidget(self.morph_btn)

        self.export_rider_btn = QtWidgets.QPushButton(QCoreApplication.translate(
            "StageTab", "EXPORT RIDER PDF"))
        self.export_rider_btn.setIcon(
            line_icon("export", tokens["text_secondary"]))
        self.export_rider_btn.setProperty("role", "cta-outline")
        self.export_rider_btn.setFont(strip_font)
        self.export_rider_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.export_rider_btn.setToolTip(
            QCoreApplication.translate(
                "StageTab", "Export the rig as a PDF or PNG stage plot"))
        strip_row.addWidget(self.export_rider_btn)
        return strip

    def _style_segment(self, chip: QtWidgets.QPushButton,
                       divider: bool = False) -> None:
        """Segmented-chip chrome, theme-owned: QPushButton[role="segment"]
        is borderless, accent-FILLED when checked, and grows a left
        hairline with [divider="true"]."""
        chip.setProperty("role", "segment")
        chip.setProperty("divider", "true" if divider else "false")
        chip.setFont(self._chip_font)
        chip.setCursor(Qt.CursorShape.PointingHandCursor)

    # -- left library panel ---------------------------------------------

    def _make_section(self, title: str, key: str, *, expanded: bool = True,
                      margins=(16, 8, 16, 12), spacing: int = 6,
                      indent: int = 0):
        """A library collapsible, registered under ``self.sections[key]``."""
        section = _CollapsibleSection(
            title, self._tokens["text_secondary"], expanded=expanded,
            settings_key=key, margins=margins, spacing=spacing, indent=indent)
        self.sections[key] = section
        return section

    def _build_library_panel(self) -> QtWidgets.QWidget:
        """The 260px library: settings first, then fixtures, elements,
        trusses; export/visualizer actions pinned at the foot."""
        from gui.typography import MicroLabel

        self.sections = {}

        # role=tab-page so the rail paints the themed window background
        # even when rendered standalone (golden tests grab it bare).
        self.control_panel = QtWidgets.QWidget()
        self.control_panel.setObjectName("StageLibrary")
        self.control_panel.setProperty("role", "tab-page")
        self.control_panel.setAttribute(
            Qt.WidgetAttribute.WA_StyledBackground, True)
        self.control_panel.setFixedWidth(LIBRARY_WIDTH)
        panel_layout = QtWidgets.QVBoxLayout(self.control_panel)
        panel_layout.setContentsMargins(0, 0, 0, 0)
        panel_layout.setSpacing(0)

        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        inner = QtWidgets.QWidget()
        control_layout = QtWidgets.QVBoxLayout(inner)
        control_layout.setContentsMargins(0, 0, 0, 0)
        control_layout.setSpacing(0)
        scroll.setWidget(inner)
        panel_layout.addWidget(scroll, 1)

        # 1. Stage settings - the dimensions come first, so does this.
        control_layout.addWidget(self._build_settings_section())

        # 2. Rig · fixtures.
        fixtures_section = self._make_section(
            QCoreApplication.translate(
                "StageTab", "Rig · fixtures"), "fixtures",
            margins=(0, 0, 0, 0), spacing=0)

        self._group_rows_container = QtWidgets.QWidget()
        self._group_rows_layout = QtWidgets.QVBoxLayout(
            self._group_rows_container)
        self._group_rows_layout.setContentsMargins(0, 0, 0, 0)
        self._group_rows_layout.setSpacing(0)
        fixtures_section.addWidget(self._group_rows_container)

        self.groups_empty_hint = MicroLabel(
            QCoreApplication.translate(
                "StageTab", "No fixture groups yet"), point_size=8, tracking_em=0.1)
        self.groups_empty_hint.setMinimumWidth(1)
        self.groups_empty_hint.setContentsMargins(16, 8, 16, 8)
        fixtures_section.addWidget(self.groups_empty_hint)
        control_layout.addWidget(fixtures_section)

        # 3+4. Element palette: drag a symbol onto the plan to place it
        # where you dropped it, or click it to place it at stage centre.
        # Symbols and footprints come from utils/stage_element_catalog.py.
        from utils.stage_element_catalog import (
            CATEGORY_STAGE, CATEGORY_TRUSS, specs_for_category,
        )
        self.element_buttons = {}

        elements_section = self._make_section(
            QCoreApplication.translate(
                "StageTab", "Stage elements · drag"), "elements",
            margins=(0, 0, 0, 0), spacing=0)
        elements_section.addLayout(
            self._element_grid(ordered_element_specs(
                specs_for_category(CATEGORY_STAGE))))
        control_layout.addWidget(elements_section)

        trusses_section = self._make_section(
            QCoreApplication.translate(
                "StageTab", "Trusses · drag"), "trusses", margins=(0, 0, 0, 0), spacing=0)
        trusses_section.addLayout(
            self._element_grid(specs_for_category(CATEGORY_TRUSS)))

        self.truss_hint = QtWidgets.QLabel(
            QCoreApplication.translate(
                "StageTab",
                "Drag a truss, set height + length; fixtures dock to it. "
                "Ground support = tower at both ends."))
        self.truss_hint.setProperty("role", "hint-box")
        self.truss_hint.setWordWrap(True)
        hint_font = self.truss_hint.font()
        hint_font.setPointSize(8)
        self.truss_hint.setFont(hint_font)
        hint_wrap = QtWidgets.QVBoxLayout()
        hint_wrap.setContentsMargins(12, 10, 12, 10)
        hint_wrap.addWidget(self.truss_hint)
        trusses_section.addLayout(hint_wrap)
        control_layout.addWidget(trusses_section)

        control_layout.addStretch(1)
        panel_layout.addWidget(self._build_action_footer())
        return self.control_panel

    def _element_grid(self, specs) -> QtWidgets.QGridLayout:
        """A 2-column tile grid: 30px symbol above a mono caps label."""
        from PyQt6.QtCore import QSize
        from PyQt6.QtGui import QIcon
        from utils.stage_element_catalog import symbol_path

        grid = QtWidgets.QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(1)
        # Equal columns: without this the wider label ("WEDGE MONITOR")
        # steals the column and the right tile clips at the panel edge.
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        for i, spec in enumerate(specs):
            tile = _ElementTile(spec.kind)
            tile.setIcon(QIcon(symbol_path(spec.kind)))
            tile.setIconSize(QSize(30, 30))
            tile.setText(spec.label.upper())
            tile.setToolButtonStyle(
                Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
            # Theme-owned: QToolButton[role="element-tile"] (mono 9px
            # caption, bordered, accent on hover).
            tile.setProperty("role", "element-tile")
            tile.setStyleSheet("QToolButton { padding: 8px 2px; }")
            tile.setMinimumHeight(62)
            # A QToolButton's minimumSizeHint is its label advance; leave
            # it and the wider label wins the column (and the second tile
            # clips at the panel edge). Explicit minimum + Ignored policy
            # splits the panel in two even halves.
            tile.setMinimumWidth(1)
            # Ignored horizontally: the tile takes exactly half the panel
            # instead of the label's natural advance (which differs per
            # label and would break the 2-column rhythm).
            tile.setSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored,
                               QtWidgets.QSizePolicy.Policy.Fixed)
            tile.setCursor(Qt.CursorShape.PointingHandCursor)
            tile.setToolTip(QCoreApplication.translate(
                "StageTab",
                "{0} ({1:g} x {2:g} m)\nDrag onto the plan, or click to "
                "place it at stage centre").format(
                    spec.label, spec.width, spec.depth))
            tile.clicked.connect(
                lambda _=False, k=spec.kind: self._add_stage_element(k))
            grid.addWidget(tile, i // 2, i % 2)
            self.element_buttons[spec.kind] = tile
        return grid

    # -- stage settings (the old left-rail controls) ---------------------

    def _build_settings_section(self) -> QtWidgets.QWidget:
        """STAGE SETTINGS: expanded by default, split into three sibling
        collapsibles - STAGE (dimensions + grid + view, opened first),
        MARKS, and LAYERS. Attribute names unchanged."""
        from gui.typography import MicroLabel, mono_font

        # The outer section keeps the historical settings_toggle /
        # settings_container attribute names; its content is a stack of
        # nested collapsibles rather than one blob.
        outer = self._make_section(QCoreApplication.translate(
            "StageTab", "Stage settings"), "settings",
                                   expanded=True, margins=(0, 0, 0, 6),
                                   spacing=0)
        self.settings_toggle = outer.toggle
        self.settings_container = outer.container

        def subsection(title, key, expanded=True):
            # Indent nested subsections so they read as children of STAGE
            # SETTINGS rather than siblings: the header shifts right (indent)
            # and the content's left margin matches it.
            section = self._make_section(title, key, expanded=expanded,
                                         margins=(28, 6, 16, 10), indent=12)
            outer.addWidget(section)
            return section

        # -- STAGE: dimensions (set first), then grid, then view, all in
        # one section. The dimensions come first, so this stays open.
        stage_section = subsection(QCoreApplication.translate(
            "StageTab", "Stage"), "stage_dims")
        dims_row = QtWidgets.QHBoxLayout()
        dims_row.setSpacing(6)

        self.stage_width = MetreSpinBox()
        self.stage_width.setRange(1, 1000)
        self.stage_width.setValue(10)  # Default 10 meters
        self.stage_width.setFont(mono_font(10))

        self.stage_height = MetreSpinBox()
        self.stage_height.setRange(1, 1000)
        self.stage_height.setValue(6)  # Default 6 meters
        self.stage_height.setFont(mono_font(10))

        # No "Update Stage" button — the spinboxes' valueChanged signal
        # already drives _set_stage_size live, matching how the grid-size
        # spinbox below works.
        for label_text, spin in ((QCoreApplication.translate(
            "StageTab", "Width / m"), self.stage_width),
                                 (QCoreApplication.translate(
                                     "StageTab", "Depth / m"), self.stage_height)):
            col = QtWidgets.QVBoxLayout()
            col.setSpacing(2)
            col.addWidget(MicroLabel(label_text, point_size=8,
                                     tracking_em=0.1))
            col.addWidget(spin)
            dims_row.addLayout(col)
        stage_section.addLayout(dims_row)

        self.outside_hint = QtWidgets.QLabel()
        self.outside_hint.setProperty("role", "hint-info")
        self.outside_hint.setWordWrap(True)
        self.outside_hint.setVisible(False)
        stage_section.addWidget(self.outside_hint)

        # Grid: 0.5 m default, snap on. Kept in the same STAGE section as
        # the dimensions (a "Grid" micro-caption separates it).
        stage_section.addSpacing(4)
        stage_section.addWidget(self._caption(QCoreApplication.translate(
            "StageTab", "Grid")))

        self.grid_size = MetreSpinBox(short=False)
        self.grid_size.setRange(0.1, 50)
        self.grid_size.setValue(0.5)  # Default 0.5m grid
        self.grid_size.setSingleStep(0.1)
        self.grid_size.setFont(mono_font(10))

        grid_size_row = QtWidgets.QHBoxLayout()
        grid_size_row.setSpacing(6)
        grid_size_row.addWidget(MicroLabel(QCoreApplication.translate(
            "StageTab", "Size / m"), point_size=8,
                                           tracking_em=0.1))
        grid_size_row.addWidget(self.grid_size, 1)
        stage_section.addLayout(grid_size_row)

        self.grid_toggle = QtWidgets.QCheckBox(QCoreApplication.translate(
            "StageTab", "Show grid"))
        self.grid_toggle.setChecked(True)  # Grid visible by default
        stage_section.addWidget(self.grid_toggle)

        self.snap_to_grid = QtWidgets.QCheckBox(QCoreApplication.translate(
            "StageTab", "Snap to grid"))
        self.snap_to_grid.setChecked(True)  # Enable by default
        stage_section.addWidget(self.snap_to_grid)

        # View: orientation axes toggle. Fit View lives in the pinned
        # action footer now (above the exports), so it stays one click away
        # with every section collapsed.
        stage_section.addSpacing(4)
        stage_section.addWidget(self._caption(QCoreApplication.translate(
            "StageTab", "View")))

        # Single checkbox - when on, every fixture draws its XYZ
        # axes. The previous two-checkbox UX (selected-only by
        # default, with a separate "Show all" toggle) was non-
        # discoverable and read as broken.
        self.show_axes_checkbox = QtWidgets.QCheckBox(QCoreApplication.translate(
            "StageTab", "Show orientation axes"))
        self.show_axes_checkbox.setToolTip(QCoreApplication.translate(
            "StageTab", "Show XYZ axes on every fixture"))
        stage_section.addWidget(self.show_axes_checkbox)

        # -- MARKS: named reference points on the plan, managed like the
        # LAYERS list below - select and press Delete or right-click to
        # remove, double-click or Rename to rename.
        # No inner card or repeated caption: the collapsible section header
        # already says MARKS, so the list and buttons sit straight in it.
        marks_section = subsection(QCoreApplication.translate(
            "StageTab", "Marks"), "marks", expanded=False)
        self.marks_list = QtWidgets.QListWidget()
        self.marks_list.setMaximumHeight(110)
        self.marks_list.setToolTip(
            QCoreApplication.translate(
                "StageTab",
                "Named reference points on the stage plan.\n"
                "Select one and press Delete, or right-click, to delete "
                "it.\nDouble-click (or Rename) to rename it.")
        )
        self.marks_list.setContextMenuPolicy(
            Qt.ContextMenuPolicy.CustomContextMenu)
        marks_section.addWidget(self.marks_list)

        marks_btn_row = QtWidgets.QHBoxLayout()
        self.add_spot_btn = QtWidgets.QPushButton("+")
        self.add_spot_btn.setFixedWidth(TOOLBAR_BTN_WIDTH)
        self.add_spot_btn.setToolTip(QCoreApplication.translate(
            "StageTab", "Add a mark at stage centre"))
        self.remove_item_btn = QtWidgets.QPushButton("-")
        self.remove_item_btn.setFixedWidth(TOOLBAR_BTN_WIDTH)
        self.remove_item_btn.setToolTip(QCoreApplication.translate(
            "StageTab", "Delete the selected mark"))
        self.rename_mark_btn = QtWidgets.QPushButton(QCoreApplication.translate(
            "StageTab", "Rename"))
        self.rename_mark_btn.setToolTip(QCoreApplication.translate(
            "StageTab", "Rename the selected mark"))
        marks_btn_row.addWidget(self.add_spot_btn)
        marks_btn_row.addWidget(self.remove_item_btn)
        marks_btn_row.addWidget(self.rename_mark_btn)
        marks_btn_row.addStretch()
        marks_section.addLayout(marks_btn_row)

        # -- LAYERS: named Z-planes (ground stack / mid-truss /
        # top-truss). Checkbox = visibility; hidden layers disappear from
        # the 2D plot and every 3D preview. Fixtures are assigned via the
        # stage right-click menu ("Assign to Layer") or the inspector's
        # Layer combo.
        # Flat, like MARKS above: no inner card or repeated caption, the
        # section header already says LAYERS.
        layers_section = subsection(QCoreApplication.translate(
            "StageTab", "Layers"), "layers", expanded=False)
        self.layer_list = QtWidgets.QListWidget()
        self.layer_list.setMaximumHeight(110)
        self.layer_list.setToolTip(
            QCoreApplication.translate(
                "StageTab",
                "Named Z-planes of the rig. Uncheck a layer to hide its\n"
                "fixtures on the stage plot and in the 3D previews.\n"
                "Assign fixtures via right-click on the stage.\n"
                "\nDouble-click a layer (or press L to cycle) to edit only\n"
                "that layer: its fixtures stay live, everything else "
                "ghosts\nto a faint locked reference.")
        )
        layers_section.addWidget(self.layer_list)

        self.active_layer_label = QtWidgets.QLabel(QCoreApplication.translate(
            "StageTab", "Editing: all layers"))
        self.active_layer_label.setFont(mono_font(8))
        self.active_layer_label.setToolTip(
            QCoreApplication.translate(
                "StageTab",
                "Active-layer editing. Double-click a layer or press L to "
                "cycle;\ndouble-click the active layer again to return to "
                "all layers.")
        )
        layers_section.addWidget(self.active_layer_label)

        layer_btn_row = QtWidgets.QHBoxLayout()
        self.add_layer_btn = QtWidgets.QPushButton("+")
        self.add_layer_btn.setFixedWidth(TOOLBAR_BTN_WIDTH)
        self.add_layer_btn.setToolTip(QCoreApplication.translate(
            "StageTab", "Add Layer"))
        self.remove_layer_btn = QtWidgets.QPushButton("-")
        self.remove_layer_btn.setFixedWidth(TOOLBAR_BTN_WIDTH)
        self.remove_layer_btn.setToolTip(
            QCoreApplication.translate(
                "StageTab", "Delete layer (fixtures keep their height)"))
        self.edit_layer_btn = QtWidgets.QPushButton(QCoreApplication.translate(
            "StageTab", "Edit"))
        self.edit_layer_btn.setToolTip(
            QCoreApplication.translate(
                "StageTab", "Rename the layer or move it to another height"))
        layer_btn_row.addWidget(self.add_layer_btn)
        layer_btn_row.addWidget(self.remove_layer_btn)
        layer_btn_row.addWidget(self.edit_layer_btn)
        layer_btn_row.addStretch()
        layers_section.addLayout(layer_btn_row)

        return outer

    def _build_action_footer(self) -> QtWidgets.QWidget:
        """The library's pinned foot: PLOT STAGE (the deliverable, same
        handler as the strip's EXPORT RIDER PDF), the 3D visualizer
        launch and the TCP status readout. Outside every collapsible so
        the two exports are always one click away."""
        from PyQt6.QtGui import QFont
        from gui.typography import MicroLabel, display_font, mono_font

        self.action_footer = QtWidgets.QWidget()
        self.action_footer.setObjectName("StageLibraryFooter")
        self.action_footer.setProperty("role", "section-caption")
        self.action_footer.setAttribute(
            Qt.WidgetAttribute.WA_StyledBackground, True)
        footer_layout = QtWidgets.QVBoxLayout(self.action_footer)
        footer_layout.setContentsMargins(16, 10, 16, 12)
        footer_layout.setSpacing(6)

        # The three footer actions share one look: display-caps, same size
        # and tracking. The roles carry the only differences - PLOT STAGE is
        # the accent-filled primary (cta-accent); Fit View and Launch
        # Visualizer are outlined secondaries (cta-outline). No per-button
        # font/colour drift.
        footer_font = display_font(11, QFont.Weight.DemiBold, tracking_em=0.08)

        # Fit View sits at the top of the footer (relocated from the STAGE
        # section) so a zoom/pan reset is always one click away. The 'F'
        # shortcut (wired in connect_signals) duplicates it.
        self.fit_view_btn = QtWidgets.QPushButton(QCoreApplication.translate(
            "StageTab", "FIT VIEW (F)"))
        self.fit_view_btn.setProperty("role", "cta-outline")
        self.fit_view_btn.setFont(footer_font)
        self.fit_view_btn.setToolTip(
            QCoreApplication.translate(
                "StageTab",
                "Reset zoom and pan to fit the whole stage.\n"
                "\nStage controls:\n  - Mouse wheel: zoom (around cursor)\n"
                "  - Space + left-drag: pan\n  - F: fit view\n"
                "  - Arrow keys: move the selection by one grid step\n"
                "  - Shift + arrow keys: by 1 cm\n"
                "  - Ctrl+A: select all fixtures\n"
                "  - Ctrl+D: duplicate\n"
                "  - Alt while dragging: do not hang on a truss\n"
                "  - Esc while dragging: put everything back")
        )
        self.fit_view_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        footer_layout.addWidget(self.fit_view_btn)

        self.launch_visualizer_btn = QtWidgets.QPushButton(QCoreApplication.translate(
            "StageTab", "LAUNCH VISUALIZER"))
        self.launch_visualizer_btn.setProperty("role", "cta-outline")
        self.launch_visualizer_btn.setFont(footer_font)
        self.launch_visualizer_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.launch_visualizer_btn.setToolTip(
            QCoreApplication.translate(
                "StageTab", "Start the 3D Visualizer application"))
        footer_layout.addWidget(self.launch_visualizer_btn)

        self.plot_stage_btn = QtWidgets.QPushButton(QCoreApplication.translate(
            "StageTab", "PLOT STAGE"))
        self.plot_stage_btn.setProperty("role", "cta-accent")
        self.plot_stage_btn.setFont(footer_font)
        self.plot_stage_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.plot_stage_btn.setToolTip(
            QCoreApplication.translate(
                "StageTab", "Export the rig as a PDF or PNG stage plot"))
        footer_layout.addWidget(self.plot_stage_btn)

        # TCP status indicator
        tcp_status_layout = QtWidgets.QHBoxLayout()
        tcp_status_layout.setSpacing(6)
        tcp_status_layout.addWidget(
            MicroLabel(QCoreApplication.translate(
                "StageTab", "TCP server"), point_size=8, tracking_em=0.1))
        self.tcp_status_label = QtWidgets.QLabel()
        # Weight + per-status colour: QLabel#StageTcpStatus in the theme.
        self.tcp_status_label.setObjectName("StageTcpStatus")
        self.tcp_status_label.setFont(mono_font(8))
        tcp_status_layout.addWidget(self.tcp_status_label)
        tcp_status_layout.addStretch()
        footer_layout.addLayout(tcp_status_layout)

        # Visualizer process reference
        self.visualizer_process = None

        # Timer to update TCP status
        self.tcp_status_timer = QTimer()
        self.tcp_status_timer.timeout.connect(self._update_tcp_status)
        self.tcp_status_timer.start(1000)  # Update every second

        # Initial status update
        self._update_tcp_status()
        return self.action_footer

    # -- centre plan + overlay chrome ------------------------------------

    def _build_plan_column(self) -> QtWidgets.QWidget:
        """The StageView plus its non-interactive overlay chrome."""
        from gui.typography import MicroLabel, mono_font

        self.stage_view = StageView(self)
        self.stage_view.set_config(self.config)
        self.stage_view.installEventFilter(self)

        def overlay(widget):
            widget.setParent(self.stage_view)
            widget.setAttribute(
                Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            widget.raise_()
            return widget

        self.plan_caption = overlay(
            MicroLabel(QCoreApplication.translate(
                "StageTab", "Stage plan"), point_size=8, tracking_em=0.12))

        def badge(border, ink):
            label = overlay(QtWidgets.QLabel(""))
            label.setObjectName("StagePlanBadge")
            label.setAttribute(
                Qt.WidgetAttribute.WA_StyledBackground, True)
            label.setFont(mono_font(7, tracking_em=0.1))
            bind_style(label, lambda t: (
                "#StagePlanBadge {"
                f" background-color: {t['raised']};"
                f" border: 1px solid {t[border]};"
                f" color: {t[ink]};"
                " padding: 4px 10px; }"))
            label.setVisible(False)
            return label

        self.hidden_note = badge("info", "text")
        self.active_layer_badge = badge("accent", "accent_line")

        self.plan_legend = overlay(self._build_legend())
        self.title_block = overlay(self._build_title_block())
        return self.stage_view

    def _swatch(self, style, width: int, height: int) -> QtWidgets.QWidget:
        """A legend swatch; ``style(tokens)`` returns its declarations."""
        swatch = QtWidgets.QWidget()
        swatch.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        swatch.setFixedSize(width, height)
        bind_style(swatch, lambda t: f"QWidget {{ {style(t)} }}")
        return swatch

    def _build_legend(self) -> QtWidgets.QWidget:
        """Bottom-left legend row (mono 9px, four swatched entries)."""
        from gui.typography import mono_font

        legend = QtWidgets.QWidget()
        row = QtWidgets.QHBoxLayout(legend)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(16)

        def entry(swatch, text):
            holder = QtWidgets.QWidget()
            inner = QtWidgets.QHBoxLayout(holder)
            inner.setContentsMargins(0, 0, 0, 0)
            inner.setSpacing(6)
            inner.addWidget(swatch)
            label = QtWidgets.QLabel(text)
            label.setFont(mono_font(7, tracking_em=0.05))
            bind_style(label, lambda t: f"color: {t['text_secondary']};")
            inner.addWidget(label)
            row.addWidget(holder)
            return label

        self.legend_active_label = entry(
            self._swatch(lambda t: f"border-top: 2px solid {t['stage_outline']};",
                         20, 3),
            QCoreApplication.translate("StageTab", "ALL LAYERS"))
        entry(self._swatch(
            lambda t: f"border-top: 2px dashed {t['text_disabled']};", 20, 3),
              QCoreApplication.translate("StageTab", "OTHER LAYERS"))
        entry(self._swatch(
            lambda t: (f"border: 2px dashed {t['text_disabled']};"
                       " border-radius: 6px;"), 12, 12),
            QCoreApplication.translate("StageTab", "FIXTURE (OTHER LAYER)"))
        entry(self._swatch(
            lambda t: f"border: 2px solid {t['stage_outline']};", 14, 9),
              QCoreApplication.translate("StageTab", "FIXTURE (ACTIVE)"))
        return legend

    def _build_title_block(self) -> QtWidgets.QWidget:
        """Bottom-right 2x2 mono title block (drawing-sheet convention)."""
        from gui.typography import mono_font

        block = QtWidgets.QWidget()
        block.setObjectName("StageTitleBlock")
        block.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        bind_style(block, lambda t: (
            "#StageTitleBlock {"
            f" background-color: {t['raised']};"
            f" border: 1px solid {t['border']}; }}"))
        grid = QtWidgets.QGridLayout(block)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(0)

        def cell(row, col, strong=False):
            label = QtWidgets.QLabel("")
            label.setFont(mono_font(7, tracking_em=0.05))

            def build(t):
                color = t["text"] if strong else t["text_secondary"]
                right = (f"border-right: 1px solid {t['border']};"
                         if col == 0 else "")
                bottom = (f"border-bottom: 1px solid {t['border']};"
                          if row == 0 else "")
                return (f"QLabel {{ color: {color}; padding: 5px 10px;"
                        f" {right} {bottom} }}")
            bind_style(label, build)
            grid.addWidget(label, row, col)
            return label

        self.title_name = cell(0, 0, strong=True)
        self.title_sheet = cell(0, 1)
        self.title_dims = cell(1, 0)
        self.title_date = cell(1, 1)
        return block

    def _position_plan_overlays(self) -> None:
        """Keep the overlay chrome pinned to the plan's corners."""
        if not hasattr(self, "title_block"):
            return
        width = self.stage_view.width()
        height = self.stage_view.height()
        for widget in (self.plan_caption, self.active_layer_badge,
                       self.hidden_note, self.plan_legend, self.title_block):
            widget.adjustSize()
        self.plan_caption.move(14, 10)
        self.active_layer_badge.move(
            max(14, width - self.active_layer_badge.width() - 14), 8)
        # The note stands beside the caption. Without room for both it takes
        # the caption's place: below it are the metre numbers of the plan.
        right = (self.active_layer_badge.x() - 8
                 if self.active_layer_badge.isVisibleTo(self.stage_view)
                 else width - 14)
        x = right - self.hidden_note.width()
        noted = bool(self.hidden_note.text())
        beside = x > self.plan_caption.geometry().right() + 8
        self.plan_caption.setVisible(beside or not noted)
        self.hidden_note.move(x if beside else 14, 8 if x >= 14 else 32)
        self.plan_legend.move(
            14, max(0, height - self.plan_legend.height() - 12))
        self.title_block.move(
            max(14, width - self.title_block.width() - 14),
            max(0, height - self.title_block.height() - 12))

    def _refresh_plan_overlays(self) -> None:
        """Reload the overlay texts from the config + active layer."""
        if not hasattr(self, "title_block"):
            return
        grid_m = getattr(self.stage_view, "grid_size_m", 0.5)
        self.plan_caption.setText(
            QCoreApplication.translate(
                "StageTab", "Stage plan · top view · 1 square = {0:g} m").format(
                    grid_m))

        active = getattr(self.stage_view, "active_layer", None)
        layer = self.config.get_stage_layer(active) if active else None
        if layer is not None:
            self.active_layer_badge.setText(
                QCoreApplication.translate(
                    "StageTab", "ACTIVE LAYER: {0} {1:g} M · OTHERS DIMMED").format(
                        layer.name.upper(), layer.z_height))
            self.active_layer_badge.setVisible(True)
            self.legend_active_label.setText(
                f"{layer.name.upper()} {layer.z_height:g} m")
        else:
            self.active_layer_badge.setVisible(False)
            self.legend_active_label.setText(QCoreApplication.translate(
                "StageTab", "ALL LAYERS"))

        self._refresh_hidden_note()

        loaded_from = getattr(self.config, "_loaded_from", None)
        name = (os.path.splitext(os.path.basename(loaded_from))[0]
                if loaded_from else "") or QCoreApplication.translate(
                    "StageTab", "UNTITLED")
        self.title_name.setText(QCoreApplication.translate(
            "StageTab", "STAGE PLAN · {0}").format(name.upper()))
        self.title_sheet.setText(QCoreApplication.translate(
            "StageTab", "SHEET 1/1"))
        self.title_dims.setText(
            f"{self.config.stage_width:g}x{self.config.stage_height:g} m")
        self.title_date.setText(datetime.date.today().isoformat())
        self._position_plan_overlays()

    def _refresh_hidden_note(self) -> None:
        """The note on the plan that hidden layers are missing there."""
        text = hidden_layers_note(self.config)
        if text != self.hidden_note.text():
            self.hidden_note.setText(text)
            self.hidden_note.setVisible(bool(text))
            self._position_plan_overlays()

    # -- right column: 3D preview + inspector ----------------------------

    def _build_right_column(self) -> QtWidgets.QWidget:
        """3D preview header, the embedded visualizer, the inspector."""
        from PyQt6.QtCore import QSize
        from gui.icons import line_icon
        from gui.typography import MicroLabel, mono_font

        tokens = self._tokens

        column = QtWidgets.QWidget()
        column.setObjectName("StageRightColumn")
        column.setProperty("role", "tab-page")
        column.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        column.setFixedWidth(RIGHT_COLUMN_WIDTH)
        column_layout = QtWidgets.QVBoxLayout(column)
        column_layout.setContentsMargins(0, 0, 0, 0)
        column_layout.setSpacing(0)

        header = QtWidgets.QWidget()
        header.setFixedHeight(PANE_HEADER_HEIGHT)
        header_row = QtWidgets.QHBoxLayout(header)
        header_row.setContentsMargins(14, 0, 10, 0)
        header_row.setSpacing(10)
        header_row.addWidget(MicroLabel(QCoreApplication.translate(
            "StageTab", "3D preview"), point_size=8,
                                        tracking_em=0.12))
        header_row.addStretch()

        self.popout_btn = QtWidgets.QPushButton(QCoreApplication.translate(
            "StageTab", "POP OUT"))
        self.popout_btn.setProperty("role", "pane-icon")
        self.popout_btn.setFont(mono_font(8))
        self.popout_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.popout_btn.setToolTip(QCoreApplication.translate(
            "StageTab", "Pop the 3D preview out to a second screen"))
        header_row.addWidget(self.popout_btn)

        self.preview_collapse_btn = QtWidgets.QToolButton()
        self.preview_collapse_btn.setCheckable(True)
        self.preview_collapse_btn.setIcon(
            line_icon("chevron-right", tokens["text_secondary"]))
        self.preview_collapse_btn.setIconSize(QSize(14, 14))
        self.preview_collapse_btn.setFixedSize(24, 24)
        self.preview_collapse_btn.setProperty("role", "topbar-icon")
        self.preview_collapse_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.preview_collapse_btn.setToolTip(QCoreApplication.translate(
            "StageTab", "Collapse the 3D preview"))
        header_row.addWidget(self.preview_collapse_btn)
        column_layout.addWidget(header)

        # Embedded 3D preview (unchanged); the header above owns pop-out
        # so the widget's own duplicate button is hidden.
        self.embedded_visualizer = EmbeddedVisualizer(self)
        self.embedded_visualizer.set_pop_out_callback(self._launch_visualizer)
        self.embedded_visualizer.set_config(self.config)
        self.embedded_visualizer.set_preview_mode("build")
        # The pane header carries POP-OUT (reference 04); don't offer it twice.
        self.embedded_visualizer.set_inner_pop_out_visible(False)
        self.embedded_visualizer.setMinimumHeight(PREVIEW_MIN_HEIGHT)

        inspector_scroll = QtWidgets.QScrollArea()
        inspector_scroll.setWidgetResizable(True)
        inspector_scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        inspector_scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        inspector_scroll.setWidget(self._build_inspector())

        right_splitter = QtWidgets.QSplitter(Qt.Orientation.Vertical)
        right_splitter.addWidget(self.embedded_visualizer)
        right_splitter.addWidget(inspector_scroll)
        right_splitter.setStretchFactor(0, 4)
        right_splitter.setStretchFactor(1, 6)
        # Shut with the chevron, not by dragging it to a strip.
        right_splitter.setCollapsible(0, False)
        right_splitter.setSizes([400, 600])     # 40 percent, first start
        self._right_splitter = right_splitter

        settings = app_settings()
        right_state = settings.value("stage/right_splitter")
        if right_state is not None:
            try:
                right_splitter.restoreState(right_state)
            except Exception:
                pass

        column_layout.addWidget(right_splitter, 1)
        return column

    def _stat_tile(self, caption_text, value=None):
        """Reference stat tile: raised bordered cell, mono micro caption
        over a mono value, a label or the field ``value``. Theme-owned
        via role="stat-tile" (shared with the Structure inspector)."""
        from gui.typography import MicroLabel, mono_font

        tile = QtWidgets.QWidget()
        tile.setProperty("role", "stat-tile")
        tile.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        layout = QtWidgets.QVBoxLayout(tile)
        layout.setContentsMargins(9, 7, 9, 7)
        layout.setSpacing(2)
        caption = MicroLabel(caption_text, point_size=7, tracking_em=0.1)
        caption.setProperty("role", "stat-caption")
        layout.addWidget(caption)
        value = value or QtWidgets.QLabel("-")
        value.setProperty("role", "stat-value")
        value.setFont(mono_font(11))
        layout.addWidget(value, 1)      # in line with a taller neighbour
        return tile, value

    def _build_inspector(self) -> QtWidgets.QWidget:
        """SELECTION card + LAYERS section (reference right column)."""
        from PyQt6.QtGui import QFont
        from gui.typography import DisplayLabel, MicroLabel, mono_font

        tokens = self._tokens

        self.inspector_panel = QtWidgets.QWidget()
        self.inspector_panel.setObjectName("StageInspector")
        self.inspector_panel.setProperty("role", "inspector")
        self.inspector_panel.setAttribute(
            Qt.WidgetAttribute.WA_StyledBackground, True)
        inspector_layout = QtWidgets.QVBoxLayout(self.inspector_panel)
        inspector_layout.setContentsMargins(16, 14, 16, 14)
        inspector_layout.setSpacing(10)

        # -- SELECTION --------------------------------------------------
        header_row = QtWidgets.QHBoxLayout()
        header_row.setSpacing(8)
        self.selection_label = DisplayLabel(QCoreApplication.translate(
            "StageTab", "No fixture selected"),
                                            point_size=13,
                                            weight=QFont.Weight.Bold)
        self.selection_label.setWordWrap(True)
        header_row.addWidget(self.selection_label, 1)
        self.selection_group_label = MicroLabel("", point_size=8,
                                                tracking_em=0.1)
        header_row.addWidget(self.selection_group_label)
        inspector_layout.addLayout(header_row)

        stats_row = QtWidgets.QHBoxLayout()
        stats_row.setSpacing(8)
        tile_x, self.stat_x = self._stat_tile(QCoreApplication.translate(
            "StageTab", "X / m"), PlaceField())
        self.stat_x.setToolTip(QCoreApplication.translate(
            "StageTab", "Metres from the centre, negative to the left.\n"
            "Enter applies it to all selected fixtures."))
        tile_y, self.stat_y = self._stat_tile(QCoreApplication.translate(
            "StageTab", "Y / m"), PlaceField())
        self.stat_y.setToolTip(QCoreApplication.translate(
            "StageTab", "Metres from the centre, negative to the audience.\n"
            "Enter applies it to all selected fixtures."))
        tile_z, self.stat_z = self._stat_tile(QCoreApplication.translate(
            "StageTab", "Z / m"))
        for tile in (tile_x, tile_y, tile_z):
            stats_row.addWidget(tile, 1)
        inspector_layout.addLayout(stats_row)

        layer_combo_row = QtWidgets.QHBoxLayout()
        layer_combo_row.setSpacing(8)
        layer_combo_row.addWidget(
            MicroLabel(QCoreApplication.translate(
                "StageTab", "Layer"), point_size=8, tracking_em=0.12))
        self.layer_combo = QtWidgets.QComboBox()
        self.layer_combo.setFont(mono_font(9))
        self.layer_combo.setEnabled(False)
        # Accent field, per the reference. Theme-owned:
        # QComboBox[role="accent-field"].
        self.layer_combo.setProperty("role", "accent-field")
        self.layer_combo.setToolTip(
            QCoreApplication.translate(
                "StageTab",
                "Assign the selected fixtures to a stage layer.\n"
                "Assignment snaps the fixtures' Z to the layer height\n"
                "(same as right-click > Assign to Layer).")
        )
        layer_combo_row.addWidget(self.layer_combo, 1)
        inspector_layout.addLayout(layer_combo_row)

        self.selection_hint = QtWidgets.QLabel(
            QCoreApplication.translate(
                "StageTab",
                "Only elements on the active layer are selectable and "
                "movable. To move fixtures on other layers, switch layer or "
                "reassign the fixture."))
        self.selection_hint.setObjectName("StageSelectionHint")
        self.selection_hint.setWordWrap(True)
        hint_font = self.selection_hint.font()
        hint_font.setPointSize(8)
        self.selection_hint.setFont(hint_font)
        # Theme-owned: QLabel[role="hint-accent"].
        self.selection_hint.setProperty("role", "hint-accent")
        # Hidden until the user hovers the active-layer field: it explains
        # the active-layer selection rule, which is only of interest while
        # looking at the layer control. Kept out of the way otherwise.
        # (_reveal_hint_on_hover installs the enter/leave filter.)
        self.selection_hint.setVisible(False)
        inspector_layout.addWidget(self.selection_hint)
        self._reveal_hint_on_hover(self.layer_combo, self.selection_hint)

        # Persistent inline orientation editor — re-bound by the
        # right-click "Set Orientation" flow and by plain selection.
        self.orientation_panel = OrientationPanel([], self.config, self)
        self.orientation_panel.values_changed.connect(
            self._on_inline_orientation_changed)
        # The SELECTION header above owns the selection readout; the
        # panel's internal info label would repeat it.
        self.orientation_panel.info_label.setVisible(False)
        # Keep the panel's single-fixture 3D preview (the gimbal-ring view
        # of the selected fixture) visible above the presets and fine-
        # adjustment controls, so the fixture's orientation is always in
        # view while editing. Cap its height so it stays compact and the
        # controls below remain reachable; the outer inspector scroll
        # absorbs any overflow on short windows.
        self.orientation_panel.preview_group.setMaximumHeight(190)
        inspector_layout.addWidget(self._caption(QCoreApplication.translate(
            "StageTab", "Orientation")))
        # Added directly, no inner scroll: the editor (preview + the two
        # control panels + apply row) now fits the 448px column widthwise,
        # and the whole inspector already lives in an outer vertical scroll
        # (see _build_right_column) that absorbs vertical overflow on short
        # windows. An inner vertical-scroll-off area used to clip the lower
        # controls once the preview was restored above them.
        inspector_layout.addWidget(self.orientation_panel)

        # -- LAYERS -----------------------------------------------------
        inspector_layout.addWidget(self._caption(QCoreApplication.translate(
            "StageTab", "Layers")))
        self._layer_rows_container = QtWidgets.QWidget()
        self._layer_rows_layout = QtWidgets.QVBoxLayout(
            self._layer_rows_container)
        self._layer_rows_layout.setContentsMargins(0, 0, 0, 0)
        self._layer_rows_layout.setSpacing(0)
        inspector_layout.addWidget(self._layer_rows_container)

        self.rider_hint = QtWidgets.QLabel(
            QCoreApplication.translate(
                "StageTab",
                "Rider export: top view + legend + title block as PDF."))
        self.rider_hint.setProperty("role", "hint-box")
        self.rider_hint.setWordWrap(True)
        rider_font = self.rider_hint.font()
        rider_font.setPointSize(8)
        self.rider_hint.setFont(rider_font)
        inspector_layout.addWidget(self.rider_hint)

        inspector_layout.addStretch(1)
        return self.inspector_panel

    # ── Signals ───────────────────────────────────────────────────────

    def connect_signals(self):
        """Connect widget signals to handlers"""
        # Stage dimension controls - auto-update on change.
        self.stage_width.valueChanged.connect(
            lambda metres: self._set_stage_size("stage_width", metres))
        self.stage_height.valueChanged.connect(
            lambda metres: self._set_stage_size("stage_height", metres))

        # Grid controls
        self.grid_toggle.stateChanged.connect(
            lambda state: self.stage_view.updateGrid(visible=bool(state))
        )
        self.grid_size.valueChanged.connect(self._update_grid_size)
        self.snap_to_grid.stateChanged.connect(
            lambda state: self.stage_view.set_snap_to_grid(bool(state))
        )

        # Connect fixture changes to TCP update (for live visualizer sync)
        # AND broadcast a refresh to every embedded visualizer (Stage,
        # Shows, Live) so the 3D previews on other tabs follow 2D edits.
        self.stage_view.fixtures_changed.connect(self._notify_tcp_update)
        self.stage_view.fixtures_changed.connect(self._broadcast_visualizer_refresh)
        self.stage_view.fixtures_changed.connect(self._queue_panel_refresh)

        # A placed element may have created a stage layer (trusses do),
        # so the layer list / chips / combo need a rebuild. Fires for
        # palette clicks and palette drops alike.
        self.stage_view.stage_element_added.connect(
            lambda _element: self._refresh_layer_list())
        self.stage_view.layers_changed.connect(self._refresh_layer_list)
        self.stage_view.layers_changed.connect(self._refresh_group_rows)
        self.stage_view.notice.connect(self._show_status)
        self.stage_view.drag_note.connect(self._show_drag_note)

        # Marks: list managed like the layers list (add / delete / rename,
        # Delete key and a right-click menu on the list).
        from PyQt6.QtGui import QKeySequence, QShortcut
        self.add_spot_btn.clicked.connect(self._add_mark)
        self.remove_item_btn.clicked.connect(self._remove_selected_mark)
        self.rename_mark_btn.clicked.connect(self._rename_selected_mark)
        self.marks_list.itemDoubleClicked.connect(
            lambda _item: self._rename_selected_mark())
        self.marks_list.customContextMenuRequested.connect(
            self._show_marks_menu)
        self.stage_view.spots_changed.connect(self._refresh_marks_list)
        self._marks_delete_shortcut = QShortcut(
            QKeySequence(QKeySequence.StandardKey.Delete), self.marks_list)
        self._marks_delete_shortcut.setContext(
            Qt.ShortcutContext.WidgetShortcut)
        self._marks_delete_shortcut.activated.connect(
            self._remove_selected_mark)

        # Stage layer controls
        self.add_layer_btn.clicked.connect(self._add_layer)
        self.remove_layer_btn.clicked.connect(self._remove_layer)
        self.edit_layer_btn.clicked.connect(self._edit_layer)
        self.layer_list.itemChanged.connect(self._on_layer_item_changed)
        self.layer_list.itemDoubleClicked.connect(self._on_layer_double_clicked)

        # Layer chip row: ALL leaves active-layer editing, + LAYER runs
        # the same add flow as the panel's + button, DEFINE... opens the
        # edit dialog for the active (or first) layer. Per-layer chips
        # connect their own clicked handlers when built.
        self.all_layers_chip.clicked.connect(
            lambda: self._set_active_layer(None))
        self.add_layer_chip.clicked.connect(self._add_layer)
        self.define_layer_chip.clicked.connect(self._define_layer)

        # Inspector layer combo - activated (user picks) only, so
        # programmatic syncs never trigger an assignment.
        self.layer_combo.activated.connect(self._on_layer_combo_activated)

        for axis, field in (("x", self.stat_x), ("y", self.stat_y)):
            field.valueChanged.connect(
                lambda metres, axis=axis: self._set_place(axis, metres))

        # L cycles the active layer (all -> the lowest -> ... -> all), scoped
        # to the Stage tab like the F fit-view shortcut.
        from PyQt6.QtGui import QShortcut, QKeySequence
        self._layer_cycle_shortcut = QShortcut(QKeySequence("L"), self)
        self._layer_cycle_shortcut.setContext(
            Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self._layer_cycle_shortcut.activated.connect(self._cycle_active_layer)

        # Stage plot export: strip CTA and the settings-section button
        # share one handler.
        self.plot_stage_btn.clicked.connect(self._export_stage_plot)
        self.export_rider_btn.clicked.connect(self._export_stage_plot)

        # Visualizer controls
        self.launch_visualizer_btn.clicked.connect(self._launch_visualizer)
        self.popout_btn.clicked.connect(self._launch_visualizer)
        self.preview_collapse_btn.toggled.connect(self._on_preview_collapsed)

        # Library sections own their own show/hide + persistence
        # (_CollapsibleSection); nothing to wire here.

        # Orientation display control
        self.show_axes_checkbox.stateChanged.connect(self._on_show_axes_changed)

        # Orientation dialog trigger from right-click menu
        self.stage_view.set_orientation_requested.connect(self._on_set_orientation_requested)

        # Auto-bind the inline orientation panel whenever the user changes
        # the selection on the 2D StageView — single-click on a fixture is
        # enough to start editing it, no right-click required.
        self.stage_view.scene.selectionChanged.connect(self._on_stage_selection_changed)

        # Fit View — button + F shortcut. The shortcut is scoped to this
        # tab (``WidgetWithChildrenShortcut`` on ``self``) so F doesn't
        # collide with the same key in other tabs / inputs and only
        # fires when the user's focus is somewhere in the Stage tab.
        self.fit_view_btn.clicked.connect(self.stage_view.fit_to_stage)
        self._fit_shortcut = QShortcut(QKeySequence("F"), self)
        self._fit_shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self._fit_shortcut.activated.connect(self.stage_view.fit_to_stage)

        # Click-to-aim (v1.5a focus geometry).
        self.aim_btn.toggled.connect(self._on_aim_mode_toggled)
        self.stage_view.aim_clicked.connect(self._on_aim_clicked)

    # ── Click-to-aim (v1.5a focus geometry) ───────────────────────────

    def share_rig_undo(self, rig_undo) -> None:
        """The undo list this tab shares with the Fixtures tab."""
        self.stage_view.share_rig_undo(rig_undo)
        rig_undo.mouse_busy = lambda: (
            self.stage_view.mouse_is_dragging()
            or self.orientation_panel.ring_is_dragged())
        rig_undo.notice.connect(self._show_status)

    def follow_layer_names(self, step, forward: bool) -> None:
        """Before the plan is built anew after an undo or redo: the active
        layer is known by its name."""
        view = self.stage_view
        for thing, name, before, after in step.change.fields.values():
            if isinstance(thing, StageLayer) and name == "name" \
                    and view.active_layer == (before if forward else after):
                view.active_layer = after if forward else before

    def select_after_undo(self, step, selected) -> None:
        """Select what the step was about, on the plan and in the lists.
        When none of it can be, ``selected`` (what was before) stays."""
        view = self.stage_view
        view.select_models(step.about) or view.select_models(selected)
        self._select_layer_row(next((
            thing.name for thing in step.about
            if isinstance(thing, StageLayer)), None))
        self._select_mark_in_list(next((
            thing.name for thing in step.about
            if isinstance(thing, Spot)), None))

    def _show_status(self, message: str, timeout: int = 5000) -> None:
        """Transient message on the main window's status strip (no-op
        when the tab lives outside the shell, e.g. in tests)."""
        window = self.window()
        bar = window.statusBar() if hasattr(window, "statusBar") else None
        if bar is not None:
            bar.showMessage(message, timeout)

    def _show_drag_note(self, text: str) -> None:
        """What a dragged lamp will hang on, as long as it is true. Another
        message is left alone when it is over."""
        if text:
            self._show_status(text, 0)
        elif self._drag_note:
            window = self.window()
            bar = (window.statusBar() if hasattr(window, "statusBar")
                   else None)
            if bar is not None and bar.currentMessage() == self._drag_note:
                bar.clearMessage()
        self._drag_note = text

    def _on_aim_mode_toggled(self, checked: bool) -> None:
        self.stage_view.set_aim_mode(checked)
        if checked:
            self._show_status(
                QCoreApplication.translate(
                    "StageTab",
                    "PLACE MARK: click the stage plan to drop ONE mark "
                    "there · Shift-click to keep placing"))

    def _mark_near(self, x_m: float, y_m: float):
        """Name of an existing mark within MARK_SNAP_M of a point, else
        None. Nearest wins."""
        spots = getattr(self.config, "spots", {}) or {}
        best, best_distance = None, MARK_SNAP_M
        for name, spot in spots.items():
            distance = math.hypot(spot.x - x_m, spot.y - y_m)
            if distance <= best_distance:
                best, best_distance = name, distance
        return best

    def _on_aim_clicked(self, x_m: float, y_m: float,
                        keep_going: bool) -> None:
        """Drop a mark where the plan was clicked.

        Placement only - it does NOT touch any show block (user call
        2026-08-09). The Stage tab owns rig geometry: marks are placed
        and dragged here. Choosing WHICH mark a movement block aims at
        belongs to the movement block dialog, and pointing real movers
        at a mark belongs to the Live POSITION pool. One job per
        surface; an earlier version of this did all three and duplicated
        both of the others.

        ONE MARK PER ARM: placing disarms the mode, because a sticky
        placement mode drops a mark on every subsequent click, including
        the ones meant to select a fixture (reported 2026-08-09). Hold
        SHIFT to stay armed and place several in a row.

        A click within ``MARK_SNAP_M`` of an existing mark selects that
        one instead of stacking a near-duplicate on top of it, and does
        NOT disarm - nothing was placed yet. New marks land on the floor
        (z=0); edit the height in the MARKS list. The coordinate arrives
        already grid-snapped when Snap to grid is on.

        ``keep_going`` is the Shift flag from the view.
        """
        name = self._mark_near(x_m, y_m)
        if name is not None:
            self._select_mark_in_list(name)
            self._show_status(
                QCoreApplication.translate(
                    "StageTab",
                    "PLACE MARK: '{0}' is already here - selected it").format(
                        name))
            return
        spot = self.stage_view.add_spot(round(x_m, 3), round(y_m, 3), 0.0)
        self._select_mark_in_list(spot.name)
        # Select it on the PLAN too: the plan has focus (you just
        # clicked it), so Delete undoes a misplaced mark straight away.
        self.stage_view.scene.clearSelection()
        spot.setSelected(True)
        if not keep_going:
            self.aim_btn.setChecked(False)      # disarms via toggled
        self._show_status(
            QCoreApplication.translate(
                "StageTab",
                "PLACE MARK: '{0}' at ({1:.2f}, {2:.2f}) m - rename it in "
                "the MARKS list").format(spot.name, x_m, y_m)
            + ("" if keep_going else QCoreApplication.translate(
                "StageTab", " · Shift-click to place several")))

    def changeEvent(self, event):
        """A theme switch (app.setStyleSheet) lands here as a
        StyleChange: refresh the token cache and re-ink the line icons
        rasterized from it. Widget-local sheets follow by themselves
        (bind_style)."""
        if (event.type() == QEvent.Type.StyleChange
                and hasattr(self, "preview_collapse_btn")):
            tokens = active_tokens()
            if tokens is not self._tokens:
                self._tokens = tokens
                self._apply_token_icons()
        super().changeEvent(event)

    def _apply_token_icons(self) -> None:
        from gui.icons import line_icon
        tokens = self._tokens
        self.morph_btn.setIcon(line_icon("morph", tokens["text_secondary"]))
        self.export_rider_btn.setIcon(
            line_icon("export", tokens["text_secondary"]))
        for section in self.sections.values():
            section.set_marker_color(tokens["text_secondary"])
        self.preview_collapse_btn.setIcon(line_icon(
            "chevron-left" if self.preview_collapse_btn.isChecked()
            else "chevron-right", tokens["text_secondary"]))

    def _on_preview_collapsed(self, collapsed: bool) -> None:
        """Chevron in the 3D preview header: hide/show the GL pane."""
        from gui.icons import line_icon
        self.embedded_visualizer.setVisible(not collapsed)
        self.preview_collapse_btn.setIcon(line_icon(
            "chevron-left" if collapsed else "chevron-right",
            self._tokens["text_secondary"]))
        self.preview_collapse_btn.setToolTip(
            QCoreApplication.translate(
                "StageTab", "Expand the 3D preview") if collapsed
            else QCoreApplication.translate(
                "StageTab", "Collapse the 3D preview"))

    def _add_stage_element(self, kind: str):
        """Palette click: place a static element beside the last one. Drops
        go straight to StageView; both paths refresh the layer UI through
        the stage_element_added signal."""
        self.stage_view.add_stage_element(kind)

    # ── Config sync ───────────────────────────────────────────────────

    def update_from_config(self):
        """Refresh stage view from configuration"""
        # The panel looks fixtures up in it: another project may be open.
        self.orientation_panel.config = self.config
        new_project = self.stage_view.config is not self.config
        if self.stage_view:
            self.stage_view.set_config(self.config)

        # Load stage dimensions and grid size from config
        if self.config:
            self.stage_width.blockSignals(True)
            self.stage_height.blockSignals(True)
            self.grid_size.blockSignals(True)

            self.stage_width.setValue(float(self.config.stage_width))
            self.stage_height.setValue(float(self.config.stage_height))
            if hasattr(self.config, 'grid_size'):
                self.grid_size.setValue(self.config.grid_size)

            self.stage_width.blockSignals(False)
            self.stage_height.blockSignals(False)
            self.grid_size.blockSignals(False)

            # The StageView keeps its own stage_width_m / stage_depth_m /
            # grid_size_m attributes (defaulted in __init__). set_config
            # above doesn't refresh them, and blockSignals(True) on the
            # spinboxes suppresses the valueChanged → _update_stage path
            # we'd otherwise rely on. Without the explicit calls below
            # the 2D plot stays at the default 10 × 6 m / 0.5 m grid no
            # matter what the loaded YAML says.
            if self.stage_view:
                size = (float(self.config.stage_width),
                        float(self.config.stage_height))
                # It also resets the zoom, which an undo must not.
                if new_project or size != (self.stage_view.stage_width_m,
                                           self.stage_view.stage_depth_m):
                    self.stage_view.updateStage(*size)
                if hasattr(self.config, 'grid_size'):
                    self.stage_view.updateGrid(size_m=float(self.config.grid_size))
                # meters_to_pixels reads stage_width_m / stage_depth_m, so
                # the items placed by set_config above were mapped with the
                # PREVIOUS stage size. Re-place them now that the view knows
                # the real dimensions - otherwise a 12 m stage draws (and,
                # on the next save, stores) its fixtures at 10 m spacing.
                self.stage_view.update_from_config()

            self._refresh_layer_list()
            self._refresh_group_rows()
            self._refresh_marks_list()
            self._refresh_outside_hint()

        self._refresh_plan_overlays()
        self._refresh_embedded_visualizer()

    def take_typed_places(self) -> None:
        """An X or Y that was typed without Enter counts now."""
        for field in (self.stat_x, self.stat_y):
            field.interpretText()

    def save_to_config(self):
        """Save fixture positions and spots back to configuration, with a
        place that was typed without Enter."""
        self.take_typed_places()
        if self.stage_view:
            self.stage_view.save_positions_to_config()

    def _set_stage_size(self, side: str, metres: float):
        """``side`` is the field of the configuration. The other side
        keeps what the project says, which may be finer than its field."""
        with self.stage_view.rig_undo.step(
                "stage size", [self.config], run=side):
            setattr(self.config, side, metres)
        self.stage_view.updateStage(float(self.config.stage_width),
                                    float(self.config.stage_height))
        self.stage_view.update_from_config()

        # Notify TCP server if running (for live visualizer updates)
        self._notify_tcp_update()

        self._refresh_plan_overlays()
        self._refresh_outside_hint()

        # Push the new dimensions to every embedded 3D preview (Stage's
        # own + Shows + Live). Without this the Shows/Live previews
        # stay stuck on the old stage size until the user manually
        # activates them; even the Stage tab's own preview wouldn't
        # repaint without an explicit refresh because updateStage on
        # its own doesn't emit fixtures_changed.
        self._broadcast_visualizer_refresh()

    def _refresh_outside_hint(self) -> None:
        """Say how many fixtures stand outside the stage. Some do so on
        purpose; after making the stage smaller they do not."""
        half_width = self.config.stage_width / 2 + 0.001
        half_depth = self.config.stage_height / 2 + 0.001
        outside = sum(abs(f.x) > half_width or abs(f.y) > half_depth
                      for f in self.config.fixtures)
        self.outside_hint.setText(QCoreApplication.translate(
            "StageTab", "Fixtures outside the stage: {0}").format(outside))
        self.outside_hint.setVisible(outside > 0)

    # ── The panel follows the plan ────────────────────────────────────

    def _queue_panel_refresh(self) -> None:
        """Something moved on the plan: show it soon. Not on every step of
        the mouse, but during a long drag too."""
        if not self._panel_timer.isActive():
            self._panel_timer.start()

    def _refresh_panel(self) -> None:
        """Bring everything beside the plan up to date with it."""
        self._update_selection_inspector(self._selected_fixture_items())
        self.orientation_panel.refresh()
        self._refresh_group_readouts()
        self._refresh_hidden_note()
        self._refresh_outside_hint()

    def _update_grid_size(self, value: float):
        """Update grid size from spin box value"""
        # Update StageView
        self.stage_view.updateGrid(size_m=value)

        # Update Configuration for TCP sync
        if self.config:
            with self.stage_view.rig_undo.step(
                    "grid size", [self.config], run="grid_size"):
                self.config.grid_size = value

            # Notify TCP server if running (for live visualizer updates)
            self._notify_tcp_update()
            self._broadcast_visualizer_refresh()

        self._refresh_plan_overlays()

    def _launch_visualizer(self):
        """Launch the 3D Visualizer application."""
        # Check if visualizer is already running
        if self.visualizer_process is not None:
            poll_result = self.visualizer_process.poll()
            if poll_result is None:
                # Process is still running
                QtWidgets.QMessageBox.information(
                    self,
                    QCoreApplication.translate(
                        "StageTab", "Visualizer Running"),
                    QCoreApplication.translate(
                        "StageTab", "The Visualizer is already running.")
                )
                return

        # Check if TCP server is running, offer to start it if not
        if not self._ensure_tcp_server_running():
            return

        # Get path to visualizer main.py
        project_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        visualizer_path = os.path.join(project_root, "visualizer", "main.py")

        if not os.path.exists(visualizer_path):
            QtWidgets.QMessageBox.warning(
                self,
                QCoreApplication.translate("StageTab", "Visualizer Not Found"),
                QCoreApplication.translate(
                    "StageTab", "Could not find visualizer at:\n{0}").format(
                        visualizer_path)
            )
            return

        try:
            # Launch visualizer as subprocess
            self.visualizer_process = subprocess.Popen(
                [sys.executable, visualizer_path],
                cwd=project_root
            )
            logger.info(f"Visualizer launched (PID: {self.visualizer_process.pid})")
        except Exception as e:
            QtWidgets.QMessageBox.critical(
                self,
                QCoreApplication.translate("StageTab", "Launch Error"),
                QCoreApplication.translate(
                    "StageTab", "Failed to launch Visualizer:\n{0}").format(
                        str(e))
            )

    def _ensure_tcp_server_running(self) -> bool:
        """
        Ensure TCP server is running before launching visualizer.

        Returns:
            True if server is running (or was started), False if user cancelled
        """
        try:
            main_window = self.window()
            if not main_window:
                return True  # Can't check, proceed anyway

            shows_tab = getattr(main_window, 'shows_tab', None)
            if not shows_tab:
                return True  # Can't check, proceed anyway

            tcp_server = getattr(shows_tab, 'tcp_server', None)

            # Check if server is running
            if tcp_server and tcp_server.is_running():
                return True  # Already running

            # Server not running - ask user if they want to start it
            reply = QtWidgets.QMessageBox.question(
                self,
                QCoreApplication.translate("StageTab", "Start TCP Server?"),
                QCoreApplication.translate(
                    "StageTab",
                    "The TCP server is not running.\n\n"
                    "The Visualizer needs the TCP server to receive the "
                    "stage.\n\n"
                    "Start the TCP server now?"),
                QtWidgets.QMessageBox.StandardButton.Yes | QtWidgets.QMessageBox.StandardButton.No,
                QtWidgets.QMessageBox.StandardButton.Yes
            )

            if reply == QtWidgets.QMessageBox.StandardButton.Yes:
                # Start the TCP server via ShowsTab
                try:
                    # Use _on_tcp_toggle which handles all the init logic
                    if hasattr(shows_tab, '_on_tcp_toggle'):
                        shows_tab._on_tcp_toggle(True)

                        # Update the checkbox in ShowsTab if it exists
                        tcp_checkbox = getattr(shows_tab, 'tcp_checkbox', None)
                        if tcp_checkbox:
                            tcp_checkbox.blockSignals(True)
                            tcp_checkbox.setChecked(True)
                            tcp_checkbox.blockSignals(False)
                    else:
                        QtWidgets.QMessageBox.warning(
                            self,
                            QCoreApplication.translate(
                                "StageTab", "Cannot Start Server"),
                            QCoreApplication.translate(
                                "StageTab",
                                "The TCP server cannot be started from here.\n"
                                "Use OPEN next to VISUALIZER in the top bar.")
                        )
                        return False

                    # Verify it started
                    tcp_server = getattr(shows_tab, 'tcp_server', None)
                    if tcp_server and tcp_server.is_running():
                        logger.info("TCP server started successfully")
                        self._update_tcp_status()
                        return True
                    else:
                        QtWidgets.QMessageBox.warning(
                            self,
                            QCoreApplication.translate(
                                "StageTab", "Server Start Failed"),
                            QCoreApplication.translate(
                                "StageTab",
                                "Failed to start TCP server.\n"
                                "The log file has the details (Help > Open "
                                "Log Folder).")
                        )
                        return False

                except Exception as e:
                    QtWidgets.QMessageBox.warning(
                        self,
                        QCoreApplication.translate(
                            "StageTab", "Server Start Failed"),
                        QCoreApplication.translate(
                            "StageTab", "Failed to start TCP server:\n{0}").format(
                                str(e))
                    )
                    return False
            else:
                # User chose not to start server
                return False

        except Exception as e:
            logger.warning(f"Error checking TCP server: {e}", exc_info=True)
            return True  # Proceed anyway on error

    def _update_tcp_status(self):
        """Update TCP server status indicator."""
        # Try to get TCP server from ShowsTab via parent (MainWindow)
        tcp_server = None
        try:
            # Navigate up to MainWindow via Qt parent hierarchy
            main_window = self.window()
            if main_window:
                shows_tab = getattr(main_window, 'shows_tab', None)
                if shows_tab:
                    tcp_server = getattr(shows_tab, 'tcp_server', None)
        except Exception:
            pass

        if tcp_server is None:
            self.tcp_status_label.setText(QCoreApplication.translate(
                "StageTab", "Not initialized"))
            status = "idle"
        elif not tcp_server.is_running():
            self.tcp_status_label.setText(QCoreApplication.translate(
                "StageTab", "Stopped"))
            status = "stopped"
        else:
            client_count = tcp_server.get_client_count()
            if client_count == 0:
                self.tcp_status_label.setText(QCoreApplication.translate(
                    "StageTab", "Running (no clients)"))
                status = "running"
            else:
                self.tcp_status_label.setText(QCoreApplication.translate(
                    "StageTab", "Connected ({0})").format(client_count))
                status = "connected"
        if self.tcp_status_label.property("status") != status:
            self.tcp_status_label.setProperty("status", status)
            style = self.tcp_status_label.style()
            if style:
                style.unpolish(self.tcp_status_label)
                style.polish(self.tcp_status_label)

    def on_tab_activated(self):
        """Called when stage tab becomes visible."""
        self._tab_active = True
        # Send current state to visualizer when tab becomes active
        self._notify_tcp_update()
        # Embedded preview defaults to build mode (full-on lighting) on the
        # Stage tab — playback lives in the Shows tab.
        if hasattr(self, "embedded_visualizer") and self.embedded_visualizer is not None:
            self.embedded_visualizer.set_preview_mode("build")
            self._refresh_embedded_visualizer()

    def on_tab_deactivated(self):
        """Called when switching away from stage tab."""
        self._tab_active = False
        # Stop any pending updates
        self._tcp_update_timer.stop()
        self._tcp_update_pending = False
        self._save_splitter_state()

    def cleanup(self):
        """Release the tab's GL surfaces (3D preview and the inline
        orientation preview) with their contexts current. Called from
        MainWindow.closeEvent on app shutdown; embedded GL widgets never
        receive a closeEvent of their own."""
        for name in ("embedded_visualizer", "orientation_panel"):
            widget = getattr(self, name, None)
            if widget is None:
                continue
            try:
                widget.cleanup()
            except Exception:
                pass

    def _save_splitter_state(self) -> None:
        """Persist the preview/inspector splitter sizes via QSettings so
        the Stage tab opens with the same proportions next session."""
        if not hasattr(self, "_right_splitter"):
            return
        settings = app_settings()
        settings.setValue("stage/right_splitter", self._right_splitter.saveState())

    def _notify_tcp_update(self):
        """Notify TCP server about configuration changes (throttled for live updates)."""
        # Only send updates when tab is active (reduces lag when working on other tabs)
        if not getattr(self, "_tab_active", False):
            return

        # Use throttle timer to avoid flooding during drag operations
        self._tcp_update_pending = True
        if not self._tcp_update_timer.isActive():
            self._tcp_update_timer.start()

    def _do_tcp_update(self):
        """Actually send the TCP update (called by throttle timer)."""
        if not self._tcp_update_pending:
            return
        self._tcp_update_pending = False

        try:
            # Get shows_tab which hosts the TCP server
            main_window = self.parent()
            while main_window and not hasattr(main_window, 'shows_tab'):
                main_window = main_window.parent()

            if main_window and hasattr(main_window, 'shows_tab'):
                shows_tab = main_window.shows_tab
                tcp_server = getattr(shows_tab, 'tcp_server', None)

                if tcp_server and tcp_server.is_running() and self.config:
                    # Update the server's config and push to clients
                    tcp_server.update_config(self.config)
        except Exception as e:
            logger.warning(f"Error notifying TCP server: {e}", exc_info=True)

    # ── Stage plot export ─────────────────────────────────────────────

    def _export_stage_plot(self):
        """EXPORT RIDER PDF / PLOT STAGE: export the rig as a PDF or PNG.

        Small options dialog (paper size + PNG resolution), then a save
        dialog whose extension picks the format.
        """
        from gui.stage_plot import PAPER_PRESETS, StagePlotRenderer

        if not self.config.fixtures:
            QtWidgets.QMessageBox.warning(
                self, QCoreApplication.translate("StageTab", "No Fixtures"),
                QCoreApplication.translate(
                    "StageTab", "Add fixtures before exporting a stage plot.")
            )
            return

        dialog = QtWidgets.QDialog(self)
        dialog.setWindowTitle(QCoreApplication.translate(
            "StageTab", "Export Stage Plot"))
        layout = QtWidgets.QFormLayout(dialog)

        paper_combo = QtWidgets.QComboBox()
        paper_combo.addItems(list(PAPER_PRESETS.keys()))
        layout.addRow(QCoreApplication.translate(
            "StageTab", "Paper size (landscape):"), paper_combo)

        dpi_combo = QtWidgets.QComboBox()
        dpi_combo.addItems(["150", "300"])
        dpi_combo.setCurrentText("300")
        dpi_combo.setToolTip(QCoreApplication.translate(
            "StageTab", "Only used for PNG output; PDF is vector."))
        layout.addRow(QCoreApplication.translate(
            "StageTab", "PNG resolution (dpi):"), dpi_combo)

        # Off again each time: the plot is what the plan shows. Without
        # anything hidden there is nothing to include.
        hidden_check = QtWidgets.QCheckBox(QCoreApplication.translate(
            "StageTab", "Include hidden layers"))
        hidden_check.setEnabled(bool(StagePlotRenderer(self.config).not_shown()))
        hidden_check.setToolTip(QCoreApplication.translate(
            "StageTab", "Otherwise the plot leaves them out and names them."))
        layout.addRow(hidden_check)

        buttons = dialog_buttons(dialog)
        layout.addRow(buttons)

        if dialog.exec() != QtWidgets.QDialog.DialogCode.Accepted:
            return

        renderer = StagePlotRenderer(
            self.config, include_hidden=hidden_check.isChecked())
        loaded_from = getattr(self.config, '_loaded_from', None)
        default_dir = os.path.dirname(loaded_from) if loaded_from else ""
        default_name = f"{renderer.title}_stage_plot.pdf"
        default_path = os.path.join(default_dir, default_name) if default_dir else default_name

        file_path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self, QCoreApplication.translate(
                "StageTab", "Export Stage Plot"), default_path,
            QCoreApplication.translate("StageTab", "PDF (*.pdf);;PNG (*.png)")
        )
        if not file_path:
            return
        if not os.path.splitext(file_path)[1]:
            file_path += ".pdf"

        try:
            fmt = renderer.render(
                file_path,
                paper=paper_combo.currentText(),
                dpi=int(dpi_combo.currentText()),
            )
        except Exception as e:
            QtWidgets.QMessageBox.critical(
                self, QCoreApplication.translate("StageTab", "Export Failed"),
                QCoreApplication.translate(
                    "StageTab", "Could not export the stage plot:\n{0}").format(
                        e)
            )
            return

        QtWidgets.QMessageBox.information(
            self, QCoreApplication.translate("StageTab", "Exported"),
            QCoreApplication.translate(
                "StageTab", "Stage plot exported as {0}:\n{1}").format(
                    fmt.upper(), file_path)
        )

    # ── Plan overlay chrome ───────────────────────────────────────────

    def _reveal_hint_on_hover(self, trigger, hint) -> None:
        """Show ``hint`` only while the pointer is over ``trigger``."""
        if not hasattr(self, "_hover_hints"):
            self._hover_hints = {}
        self._hover_hints[trigger] = hint
        trigger.installEventFilter(self)

    def eventFilter(self, obj, event):
        """Pin the plan's overlay chrome to the view's corners as the
        StageView resizes or is first shown, and reveal any hover-gated
        hint while its trigger is under the pointer."""
        hover_hints = getattr(self, "_hover_hints", None)
        if hover_hints and obj in hover_hints:
            if event.type() == QEvent.Type.Enter:
                hover_hints[obj].setVisible(True)
            elif event.type() == QEvent.Type.Leave:
                hover_hints[obj].setVisible(False)
        if (hasattr(self, "stage_view") and obj is self.stage_view
                and event.type() in (QEvent.Type.Resize, QEvent.Type.Show)):
            self._position_plan_overlays()
        return super().eventFilter(obj, event)

    # ── Library: fixture group rows ───────────────────────────────────

    def _fixtures_of_group(self, name):
        # Membership spans the whole groups list (multi-group stage 1).
        return [f for f in self.config.fixtures if name in f.groups]

    def _refresh_group_rows(self):
        """Rebuild the RIG · FIXTURES rows from config.groups."""
        if not hasattr(self, "_group_rows_layout"):
            return
        while self._group_rows_layout.count():
            entry = self._group_rows_layout.takeAt(0)
            widget = entry.widget()
            if widget is not None:
                widget.deleteLater()

        self._group_readouts = {}
        names = list(self.config.groups.keys()) if self.config else []
        self.groups_empty_hint.setVisible(not names)
        for name in names:
            self._group_rows_layout.addWidget(self._make_group_row(name))

    def _make_group_row(self, name: str) -> QtWidgets.QWidget:
        from PyQt6.QtGui import QFont
        from gui.fonts import FONT_UI
        from gui.tabs.fixtures_tab import _GroupRow
        from gui.typography import MicroLabel

        group = self.config.groups.get(name)
        data_color = getattr(group, "color", "")
        fixtures = self._fixtures_of_group(name)

        row = _GroupRow(name)
        # Only the DATA color is widget-local; the hairline comes from
        # the theme's #GroupRow rule. No data color: the theme's
        # secondary text, so the row is bound to follow a switch.
        bind_style(row, lambda t: (
            "#GroupRow { border-left: 3px solid "
            f"{data_color or t['text_secondary']}; }}"))
        row.setToolTip(QCoreApplication.translate(
            "StageTab", "Select the fixtures of '{0}' on the plan").format(
                name))

        layout = QtWidgets.QHBoxLayout(row)
        layout.setContentsMargins(13, 8, 16, 8)
        layout.setSpacing(8)

        name_label = QtWidgets.QLabel(name.upper())
        name_font = QFont(FONT_UI, 10)
        name_font.setWeight(QFont.Weight.DemiBold)
        name_label.setFont(name_font)
        name_label.setMinimumWidth(1)  # never widen the 260px library
        layout.addWidget(name_label, 1)
        readout = MicroLabel(group_row_readout(fixtures), point_size=8,
                             tracking_em=0.08)
        readout.setMinimumWidth(1)
        layout.addWidget(readout)
        self._group_readouts[name] = readout

        row.clicked.connect(self._on_group_row_clicked)
        return row

    def _refresh_group_readouts(self) -> None:
        """Count and layer in the group rows, without building them anew."""
        members = {name: [] for name in self._group_readouts}
        for fixture in self.config.fixtures:
            for name in fixture.groups:
                if name in members:
                    members[name].append(fixture)
        for name, readout in self._group_readouts.items():
            readout.setText(group_row_readout(members[name]))

    def _on_group_row_clicked(self, name: str):
        """Select that group's fixtures on the 2D plan, and say which
        cannot be selected. Without any, what an earlier click said goes."""
        selected = {id(item.fixture)
                    for item in self.stage_view.select_group_fixtures(name)}
        left_out = [f for f in self._fixtures_of_group(name)
                    if id(f) not in selected]
        layers = dict.fromkeys(
            f.layer or QCoreApplication.translate("StageTab", "No layer")
            for f in left_out)
        self._show_status(QCoreApplication.translate(
            "StageTab",
            "Not selected, layer hidden or locked: {0} fixture(s) "
            "({1})").format(len(left_out), ", ".join(layers))
            if left_out else "")

    # ── Stage layers ──────────────────────────────────────────────────

    # ── Marks (stage spots) ──────────────────────────────────────────

    def _refresh_marks_list(self):
        """Rebuild the marks list from config.spots."""
        if not hasattr(self, "marks_list"):
            return
        selected = self._selected_mark_name()
        self.marks_list.blockSignals(True)
        self.marks_list.clear()
        spots = getattr(self.config, "spots", {}) if self.config else {}
        for name in spots:
            item = QtWidgets.QListWidgetItem(name)
            item.setData(Qt.ItemDataRole.UserRole, name)
            self.marks_list.addItem(item)
        self.marks_list.blockSignals(False)
        if selected:
            self._select_mark_in_list(selected)

    def _selected_mark_name(self):
        item = self.marks_list.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def _select_mark_in_list(self, name):
        for i in range(self.marks_list.count()):
            if self.marks_list.item(i).data(Qt.ItemDataRole.UserRole) == name:
                self.marks_list.setCurrentRow(i)
                return

    def _add_mark(self):
        """Add a mark at stage centre and select it in the list."""
        spot = self.stage_view.add_spot()  # emits spots_changed -> refresh
        if spot is not None:
            self._select_mark_in_list(spot.name)

    def _remove_selected_mark(self):
        name = self._selected_mark_name()
        if name:
            self.stage_view.delete_spots([name])  # emits spots_changed

    def _rename_selected_mark(self):
        name = self._selected_mark_name()
        if not name:
            return
        new_name, ok = QtWidgets.QInputDialog.getText(
            self, QCoreApplication.translate(
                "StageTab", "Rename Mark"), QCoreApplication.translate(
                "StageTab", "Name:"), text=name)
        if not ok:
            return
        new_name = new_name.strip()
        if not new_name or new_name == name:
            return
        if self.stage_view.rename_spot(name, new_name):
            self._select_mark_in_list(new_name)

    def _show_marks_menu(self, pos):
        item = self.marks_list.itemAt(pos)
        if item is None:
            return
        self.marks_list.setCurrentItem(item)
        menu = QtWidgets.QMenu(self.marks_list)
        rename_action = menu.addAction(QCoreApplication.translate(
            "StageTab", "Rename..."))
        delete_action = menu.addAction(QCoreApplication.translate(
            "StageTab", "Delete"))
        chosen = menu.exec(self.marks_list.viewport().mapToGlobal(pos))
        if chosen == rename_action:
            self._rename_selected_mark()
        elif chosen == delete_action:
            self._remove_selected_mark()

    def _refresh_layer_list(self):
        """Rebuild the layer list widget, the chip row, the inspector's
        LAYERS section and the layer combo. The current row stays on its
        layer when another height moves it."""
        current = self._selected_layer()
        self.layer_list.blockSignals(True)
        self.layer_list.clear()
        for layer in self.config.layers_by_height():
            item = QtWidgets.QListWidgetItem(f"{layer.name} ({layer.z_height:g} m)")
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(
                Qt.CheckState.Checked if layer.visible else Qt.CheckState.Unchecked
            )
            item.setData(Qt.ItemDataRole.UserRole, layer.name)
            self.layer_list.addItem(item)
            if layer is current:
                self.layer_list.setCurrentItem(item)
        self.layer_list.blockSignals(False)
        self._refresh_layer_chips()
        self._refresh_layer_rows()
        self._refresh_layer_combo_items()
        self._update_active_layer_ui()

    def _refresh_layer_rows(self):
        """The inspector's LAYERS section: one mono row per layer."""
        from gui.typography import mono_font

        if not hasattr(self, "_layer_rows_layout"):
            return
        while self._layer_rows_layout.count():
            entry = self._layer_rows_layout.takeAt(0)
            widget = entry.widget()
            if widget is not None:
                widget.deleteLater()

        self._layer_row_labels = {}
        for layer in self.config.layers_by_height():
            row = QtWidgets.QWidget()
            row.setObjectName("GroupRow")  # theme hairline
            row.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
            row_layout = QtWidgets.QHBoxLayout(row)
            row_layout.setContentsMargins(0, 6, 0, 6)
            name_label = QtWidgets.QLabel(layer.name)
            name_label.setFont(mono_font(9))
            row_layout.addWidget(name_label, 1)
            height_label = QtWidgets.QLabel(f"H {layer.z_height:g} m")
            height_label.setFont(mono_font(9))
            row_layout.addWidget(height_label)
            self._layer_row_labels[layer.name] = (name_label, height_label)
            self._layer_rows_layout.addWidget(row)

    # ── Layer chip row ────────────────────────────────────────────────

    @staticmethod
    def _chip_text(layer) -> str:
        """Mono-caps chip label per the reference: 'NAME · <z>M'."""
        return f"{layer.name} · {layer.z_height:g}M".upper()

    def _refresh_layer_chips(self):
        """Rebuild the per-layer chips between ALL and + LAYER."""
        for chip in self.layer_chips.values():
            self._layer_chip_group.removeButton(chip)
            self._chip_host.removeWidget(chip)
            chip.deleteLater()
        self.layer_chips = {}
        if not self.config:
            return
        for layer in self.config.layers_by_height():
            chip = QtWidgets.QPushButton(self._chip_text(layer))
            chip.setCheckable(True)
            self._style_segment(chip)
            chip.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            chip.clicked.connect(
                lambda _=False, n=layer.name: self._set_active_layer(n))
            chip.customContextMenuRequested.connect(
                lambda pos, n=layer.name, c=chip:
                self._show_layer_chip_menu(c, n, pos))
            self._layer_chip_group.addButton(chip)
            self._chip_host.addWidget(chip)
            self.layer_chips[layer.name] = chip

    def _show_layer_chip_menu(self, chip, name, pos):
        """Right-click menu on a layer chip: visibility / edit / remove."""
        layer = self.config.get_stage_layer(name)
        if layer is None:
            return
        menu = QtWidgets.QMenu(self)
        vis_action = menu.addAction(
            QCoreApplication.translate(
                "StageTab", "Hide layer") if layer.visible else QCoreApplication.translate(
                    "StageTab", "Show layer"))
        edit_action = menu.addAction(QCoreApplication.translate(
            "StageTab", "Edit..."))
        remove_action = menu.addAction(QCoreApplication.translate(
            "StageTab", "Delete"))
        action = menu.exec(chip.mapToGlobal(pos))
        if action is vis_action:
            self._set_layer_visible(name, not layer.visible)
        elif action is edit_action:
            self._select_layer_row(name)
            self._edit_layer()
        elif action is remove_action:
            self._select_layer_row(name)
            self._remove_layer()

    def _define_layer(self):
        """DEFINE... segment: edit the active layer (or the first one)."""
        if not self.config.stage_layers:
            return
        name = (self.stage_view.active_layer
                or self.config.stage_layers[0].name)
        self._select_layer_row(name)
        self._edit_layer()

    def _select_layer_row(self, name):
        """Point the panel list's current row at the named layer (the
        edit/remove flows operate on the current row)."""
        for i in range(self.layer_list.count()):
            if self.layer_list.item(i).data(Qt.ItemDataRole.UserRole) == name:
                self.layer_list.setCurrentRow(i)
                return

    def _set_layer_visible(self, name, visible):
        """Flip a layer's visibility through the panel checkbox so the
        chip menu and the list share one code path
        (_on_layer_item_changed)."""
        for i in range(self.layer_list.count()):
            item = self.layer_list.item(i)
            if item.data(Qt.ItemDataRole.UserRole) == name:
                item.setCheckState(
                    Qt.CheckState.Checked if visible
                    else Qt.CheckState.Unchecked)
                return

    # ── Active-layer editing ──────────────────────────────────────────

    def _set_active_layer(self, name):
        """Enter/leave active-layer editing (None = edit all layers).

        Activating a hidden layer force-shows it — editing an invisible
        layer would mean dragging fixtures you can't see.
        """
        if name:
            layer = self.config.get_stage_layer(name)
            if layer is None:
                name = None
            elif not layer.visible:
                layer.visible = True
                self._refresh_layer_list()
                self._notify_tcp_update()
                self._broadcast_visualizer_refresh()
        self.stage_view.set_active_layer(name)
        self._update_active_layer_ui()

    def _on_layer_double_clicked(self, item):
        name = item.data(Qt.ItemDataRole.UserRole)
        if self.stage_view.active_layer == name:
            self._set_active_layer(None)
        else:
            self._set_active_layer(name)

    def _cycle_active_layer(self):
        """L shortcut: all layers -> the lowest -> ... -> all layers. A
        hidden layer is passed over: the key would show it again."""
        order = [None] + [layer.name for layer in
                          self.config.layers_by_height() if layer.visible]
        if len(order) == 1:
            return
        current = self.stage_view.active_layer
        idx = order.index(current) if current in order else 0
        self._set_active_layer(order[(idx + 1) % len(order)])

    def _update_active_layer_ui(self):
        """Sync the chip row, bold the active layer's row, update the
        status label, the lock hint and the plan overlays."""
        active = self.stage_view.active_layer if hasattr(self, "stage_view") else None
        self.active_layer_label.setText(
            QCoreApplication.translate(
                "StageTab", "Editing: {0} only").format(
                    active) if active else QCoreApplication.translate(
                    "StageTab", "Editing: all layers")
        )
        # setFont emits itemChanged; these are not check-state edits.
        self.layer_list.blockSignals(True)
        for i in range(self.layer_list.count()):
            item = self.layer_list.item(i)
            font = item.font()
            font.setBold(item.data(Qt.ItemDataRole.UserRole) == active)
            font.setStrikeOut(item.checkState() == Qt.CheckState.Unchecked)
            item.setFont(font)
        self.layer_list.blockSignals(False)
        self._mark_hidden_layers()

        # Chips: checked = accent fill (exclusive group unchecks the
        # rest). Programmatic setChecked doesn't emit clicked, so no
        # feedback loop into _set_active_layer.
        target = self.layer_chips.get(active) if active else self.all_layers_chip
        if target is not None:
            target.setChecked(True)
        self.layer_lock_hint.setVisible(active is not None)
        self.define_layer_chip.setEnabled(bool(self.config.stage_layers))
        self._refresh_plan_overlays()

    def _mark_hidden_layers(self) -> None:
        """Strike out the chip and the row of every hidden layer."""
        hidden = set(hidden_layer_names(self.config))
        for name, chip in self.layer_chips.items():
            off = name in hidden
            chip.setToolTip((QCoreApplication.translate(
                "StageTab",
                "'{0}' is hidden, its DMX goes on. Click to show it and "
                "edit only it.\nRight-click for visibility / edit / "
                "remove.") if off else QCoreApplication.translate(
                    "StageTab",
                    "Edit only '{0}' (others ghost to a locked reference).\n"
                    "Right-click for visibility / edit / remove.")).format(
                        name))
            value = "true" if off else "false"
            if chip.property("struck") != value:
                chip.setProperty("struck", value)
                chip.style().unpolish(chip)
                chip.style().polish(chip)
        for name, labels in self._layer_row_labels.items():
            off = name in hidden
            for label, token in zip(labels, ("text_secondary", "text")):
                font = label.font()
                font.setStrikeOut(off)
                label.setFont(font)
                bind_style(label, lambda t, token=token, off=off: (
                    f"color: {t['text_disabled' if off else token]};"))

    def _on_layer_item_changed(self, item):
        """Checkbox toggle — flip the layer's visible flag everywhere."""
        layer = self.config.get_stage_layer(item.data(Qt.ItemDataRole.UserRole))
        if layer is None:
            return
        layer.visible = item.checkState() == Qt.CheckState.Checked
        if not layer.visible and self.stage_view.active_layer == layer.name:
            # Hiding the layer being edited ends the editing session —
            # you can't place fixtures you can't see.
            self.stage_view.set_active_layer(None)
        self._update_active_layer_ui()
        self.stage_view.apply_layer_visibility()
        self._notify_tcp_update()
        self._broadcast_visualizer_refresh()

    def _layer_dialog(self, title, name="", z_height=3.0):
        """Small name + height dialog. Returns (name, z_height) or None."""
        dialog = QtWidgets.QDialog(self)
        dialog.setWindowTitle(title)
        layout = QtWidgets.QFormLayout(dialog)

        name_edit = QtWidgets.QLineEdit(name)
        name_edit.setPlaceholderText(QCoreApplication.translate(
            "StageTab", "e.g. Top truss"))
        layout.addRow(QCoreApplication.translate(
            "StageTab", "Name:"), name_edit)

        z_spin = DecimalSpinBox()
        z_spin.setRange(0.0, 100.0)
        z_spin.setSingleStep(0.5)
        z_spin.setValue(z_height)
        layout.addRow(QCoreApplication.translate(
            "StageTab", "Height (m):"), z_spin)

        buttons = dialog_buttons(dialog)
        layout.addRow(buttons)

        if dialog.exec() != QtWidgets.QDialog.DialogCode.Accepted:
            return None
        new_name = name_edit.text().strip()
        if not new_name:
            return None
        return new_name, z_spin.value()

    def _add_layer(self):
        result = self._layer_dialog(QCoreApplication.translate(
            "StageTab", "Add Stage Layer"))
        if result is None:
            return
        name, z_height = result
        if self.config.get_stage_layer(name) is not None:
            QtWidgets.QMessageBox.warning(
                self, QCoreApplication.translate(
                    "StageTab", "Layer Exists"), QCoreApplication.translate(
                        "StageTab", "A layer named '{0}' already exists.").format(
                            name)
            )
            return
        layer = StageLayer(name=name, z_height=z_height)
        with self.stage_view.rig_undo.step("add", [layer]):
            self.config.stage_layers.append(layer)
        self._refresh_layer_list()

    def _selected_layer(self):
        item = self.layer_list.currentItem()
        if item is None:
            return None
        return self.config.get_stage_layer(item.data(Qt.ItemDataRole.UserRole))

    def _edit_layer(self):
        """Rename a layer and/or move it to another height.

        Another height is for the fixtures put on it by hand and for the
        trusses that hang at the height of the layer, with their lamps. A
        truss at another height keeps it, and so does a tower when the layer
        goes to the floor: it would hold no lamps. Lamps on a tower keep
        theirs, but come down to a lower top.
        """
        layer = self._selected_layer()
        if layer is None:
            return
        result = self._layer_dialog(QCoreApplication.translate(
            "StageTab", "Edit Stage Layer"), layer.name, layer.z_height)
        if result is None:
            return
        new_name, new_z = result
        if new_name != layer.name and self.config.get_stage_layer(new_name) is not None:
            QtWidgets.QMessageBox.warning(
                self, QCoreApplication.translate(
                    "StageTab", "Layer Exists"), QCoreApplication.translate(
                        "StageTab", "A layer named '{0}' already exists.").format(
                            new_name)
            )
            return

        with self.stage_view.rig_undo.step("edit", [layer]):
            said = self._change_layer(layer, new_name, new_z)
        self.stage_view.say(said)

        self._refresh_layer_list()
        self._refresh_group_rows()
        self.stage_view.update_from_config()
        self._notify_tcp_update()
        self._broadcast_visualizer_refresh()

    def _change_layer(self, layer, new_name, new_z) -> str:
        """Returns what to tell the user, "" for nothing."""
        if new_name != layer.name:
            self.stage_view.rename_layer(layer.name, new_name)
        if new_z != layer.z_height:
            going = {}      # the trusses that go along, and which lamps
            down = {}       # the lamps that come down on a tower
            for element in self.config.stage_elements:
                if is_truss(element.kind) and element.layer == layer.name \
                        and element.z_height == layer.z_height \
                        and (new_z > 0 or not is_tower(element.kind)):
                    going[element.element_id] = (
                        element, goes_with(element, new_z))
                    element.z_height = new_z
            for fixture in self.config.fixtures:
                # In a project from before v1.6 a lamp can hang on a truss
                # of another layer than its own.
                if fixture.docked_to:
                    truss, goes = going.get(fixture.docked_to, (None, None))
                    if truss is None or not goes(fixture.get_effective_z(
                            primary_group(self.config, fixture))):
                        continue
                    down[truss.element_id] = down.get(truss.element_id, 0) + 1
                if fixture.docked_to or fixture.layer == layer.name:
                    fixture.z = new_z
                    fixture.z_uses_group_default = False
            layer.z_height = new_z
            return " · ".join(filter(None, (
                self.stage_view.came_down(going[truss][0], count)
                for truss, count in down.items())))
        return ""

    def _remove_layer(self):
        """Delete a layer. What is on it loses the assignment but keeps
        its height; lamps go on hanging on their truss."""
        layer = self._selected_layer()
        if layer is None:
            return
        assigned, elements = (
            sum(thing.layer == layer.name for thing in things) for things in
            (self.config.fixtures, self.config.stage_elements))
        if assigned or elements:
            reply = QtWidgets.QMessageBox.question(
                self, QCoreApplication.translate("StageTab", "Delete layer?"),
                QCoreApplication.translate(
                    "StageTab",
                    "'{0}' has {1} fixture(s) and {2} stage element(s).\n"
                    "\nDelete the layer? They keep their place and height "
                    "and are on no layer then.").format(
                        layer.name, assigned, elements),
                QtWidgets.QMessageBox.StandardButton.Yes |
                QtWidgets.QMessageBox.StandardButton.No,
                QtWidgets.QMessageBox.StandardButton.No
            )
            if reply != QtWidgets.QMessageBox.StandardButton.Yes:
                return
        with self.stage_view.rig_undo.step("delete", [layer]):
            for fixture in self.config.fixtures:
                if fixture.layer == layer.name:
                    fixture.layer = ""
            for element in self.config.stage_elements:
                if element.layer == layer.name:
                    element.layer = ""
            # By identity: an equal layer is another one.
            self.config.stage_layers[:] = [
                other for other in self.config.stage_layers
                if other is not layer]
        if self.stage_view.active_layer == layer.name:
            self.stage_view.set_active_layer(None)
        self._refresh_layer_list()
        self._refresh_group_rows()
        self.stage_view.update_from_config()
        self._notify_tcp_update()
        self._broadcast_visualizer_refresh()

    def _on_show_axes_changed(self, state):
        """Handle show orientation axes checkbox change.

        Toggling a class-level attribute doesn't dirty any individual
        QGraphicsItem, so ``viewport().update()`` alone wasn't
        reliably getting the items to re-paint in the live app — each
        item keeps its own bounding-rect-based dirty tracking and
        treats itself as "still clean" when nothing about *itself*
        changed. Calling ``item.update()`` on every fixture is the
        canonical way to force a per-item repaint; ``scene.update()``
        adds the viewport-level invalidation as defence in depth.
        """
        FixtureItem.show_orientation_axes = bool(state)
        scene = self.stage_view.scene
        for item in scene.items():
            item.update()
        scene.update()

    def _on_set_orientation_requested(self, fixture_items: list):
        """Handle right-click "Set Orientation...".

        Binds the inline OrientationPanel AND opens the modal dialog.
        The inline panel alone was not enough: it sits under the 3D
        preview inside the 380px inspector column, so on normal window
        sizes the user could not reach it at all and had no way to set
        fixture rotation. The modal is size-independent; the inline
        panel stays for quick edits.
        """
        if not fixture_items:
            return
        self._inline_orientation_fixtures = list(fixture_items)
        self.orientation_panel.set_fixtures(self._inline_orientation_fixtures)

        dialog = OrientationDialog(fixture_items, self.config, self)
        if dialog.exec() == QtWidgets.QDialog.DialogCode.Accepted:
            with self.stage_view.rig_undo.step(
                    "orientation", [item.fixture for item in fixture_items]):
                self._apply_orientation_to_fixtures(
                    fixture_items, dialog.get_orientation_values())
            self.orientation_panel.set_fixtures(fixture_items)

    def _on_stage_selection_changed(self):
        """Re-bind the inline orientation panel to whatever fixtures are
        currently selected on the 2D StageView. Empty selection → panel
        shows "No fixture selected" and disables its inputs.
        """
        selected = [
            item for item in self.stage_view.scene.selectedItems()
            if isinstance(item, FixtureItem)
        ]
        self._inline_orientation_fixtures = selected
        self.orientation_panel.set_fixtures(selected)
        for field in (self.stat_x, self.stat_y):
            field.drop_typing()
        self._update_selection_inspector(selected)

    def _set_place(self, axis: str, metres: float) -> None:
        """A number typed or stepped in the X or Y field."""
        selected = self._selected_fixture_items()
        if selected:
            stage_arrange.set_place(self.stage_view, selected, axis, metres)
        QTimer.singleShot(0, self._refresh_panel)   # a truss may have it

    # ── Selection inspector (layer field) ─────────────────────────────

    def _refresh_layer_combo_items(self):
        """Rebuild the inspector's layer combo, the lowest layer first.
        Item data carries the layer name ('' = no layer)."""
        self.layer_combo.blockSignals(True)
        self.layer_combo.clear()
        self.layer_combo.addItem(QCoreApplication.translate(
            "StageTab", "No layer"), "")
        if self.config:
            for layer in self.config.layers_by_height():
                self.layer_combo.addItem(
                    f"{layer.name} · {layer.z_height:g} m", layer.name)
        self.layer_combo.blockSignals(False)
        self._sync_layer_combo_to_selection()

    def _selected_fixture_items(self):
        if not hasattr(self, "stage_view"):
            return []
        return [
            item for item in self.stage_view.scene.selectedItems()
            if isinstance(item, FixtureItem)
        ]

    def _update_selection_inspector(self, selected):
        """Selection name, group color, X/Y/Z stat tiles, combo enable."""
        if not selected:
            self.selection_label.setText(QCoreApplication.translate(
                "StageTab", "No fixture selected"))
        elif len(selected) == 1:
            self.selection_label.setText(selected[0].fixture_name)
        else:
            self.selection_label.setText(QCoreApplication.translate(
                "StageTab", "{0} fixtures").format(len(selected)))

        group_names = {getattr(item, "group", "") or "" for item in selected}
        if len(group_names) == 1 and next(iter(group_names)):
            name = next(iter(group_names))
            group = self.config.groups.get(name) if self.config else None
            data_color = getattr(group, "color", "")
            self.selection_group_label.setText(name)
            bind_style(self.selection_group_label, lambda t: (
                f"color: {data_color or t['text_secondary']};"))
        else:
            self.selection_group_label.setText("")
            unbind_style(self.selection_group_label)

        places = [self.stage_view.pixels_to_meters(item.x(), item.y())
                  for item in selected]
        for n, field in enumerate((self.stat_x, self.stat_y)):
            field.setEnabled(bool(selected))
            field.show_places([place[n] for place in places])
        heights = {round(float(item.shown("z_height")), 2)
                   for item in selected}
        self.stat_z.setText(
            self.stat_x.locale().toString(heights.pop(), "f", 2)
            if len(heights) == 1 else "-")

        self.layer_combo.setEnabled(
            bool(selected) and self.layer_combo.count() > 1)
        self._sync_layer_combo_to_selection()

    def _sync_layer_combo_to_selection(self):
        """Point the combo at the selection's layer; mixed selection or
        no selection shows no entry."""
        selected = self._selected_fixture_items()
        layers = {item.shown("layer") for item in selected}
        self.layer_combo.blockSignals(True)
        if len(layers) == 1:
            index = self.layer_combo.findData(layers.pop())
            self.layer_combo.setCurrentIndex(index if index >= 0 else 0)
        else:
            self.layer_combo.setCurrentIndex(-1)
        self.layer_combo.blockSignals(False)

    def _on_layer_combo_activated(self, index):
        """User picked a layer in the inspector - assign the selection
        through the same StageView path as the right-click menu (snaps
        Z to the layer plane, saves, re-applies visibility/ghosting)."""
        name = self.layer_combo.itemData(index) or ""
        self.stage_view.assign_selected_to_layer(name)
        # Z changed with the assignment: re-load the orientation panel
        # so its Z-Height spin shows the layer plane.
        selected = self._selected_fixture_items()
        self._inline_orientation_fixtures = selected
        self.orientation_panel.set_fixtures(selected)
        self._sync_layer_combo_to_selection()
        self._update_selection_inspector(selected)
        self._refresh_group_rows()

    def _on_inline_orientation_changed(self):
        """Slot fired by OrientationPanel.values_changed — push edits live
        to the currently-bound fixtures, the config, and any group default."""
        fixture_items = getattr(self, "_inline_orientation_fixtures", None)
        if not fixture_items:
            return
        panel = self.orientation_panel
        run = panel.edit_run
        values = panel.get_orientation_values()
        fields = panel.take_changed_fields()
        things = [item.fixture for item in fixture_items]
        with self.stage_view.rig_undo.step(
                "height" if fields == {"z_height"} else "orientation", things,
                run=None if run is None else ("panel", run, *map(id, things)),
                # A ring stays one drag, however long it is held still.
                **({"pause": None} if isinstance(run, tuple) else {})):
            self._apply_orientation_to_fixtures(
                fixture_items, values, fields)

    def _apply_orientation_to_fixtures(self, fixture_items: list, values: dict,
                                       fields=("orientation", "z_height")) -> None:
        """Write a values dict (mounting, yaw, pitch, roll, z_height,
        apply_to_group) back to the fixture items, the config, and group
        defaults if requested. Shared by the inline panel and the modal.

        ``fields`` says whether the pose, the height or both are written:
        the inline panel passes what the user changed, so the rest of a
        mixed selection stays; the modal's Apply writes both. The invert
        flags are written when ``values`` has them."""
        pose = "orientation" in fields
        height = "z_height" in fields
        for fixture_item in fixture_items:
            if pose:
                fixture_item.mounting = values['mounting']
                fixture_item.rotation_angle = values['yaw']  # yaw maps to rotation_angle
                fixture_item.pitch = values['pitch']
                fixture_item.roll = values['roll']
                fixture_item.orientation_uses_group_default = False
            if height:
                height_m = self.stage_view.height_for(
                    fixture_item, values['z_height'])
                fixture_item.z_height = height_m
                fixture_item.z_uses_group_default = False
            fixture_item.update()

            if self.config:
                config_fixture = fixture_item.fixture
                if config_fixture:
                    if pose:
                        config_fixture.mounting = values['mounting']
                        config_fixture.yaw = values['yaw']
                        config_fixture.pitch = values['pitch']
                        config_fixture.roll = values['roll']
                        config_fixture.orientation_uses_group_default = False
                    if height:
                        config_fixture.z = height_m
                        config_fixture.z_uses_group_default = False
                    # Per-fixture DMX inversion (v1.5a): only written
                    # when the panel provided the keys, which it does
                    # for a box the user clicked.
                    if 'invert_pan' in values:
                        config_fixture.invert_pan = values['invert_pan']
                    if 'invert_tilt' in values:
                        config_fixture.invert_tilt = values['invert_tilt']

        if values.get('apply_to_group') and self.config:
            groups = set(f.group for f in fixture_items if hasattr(f, 'group') and f.group)
            selected_fixtures = {id(f.fixture) for f in fixture_items}
            stage_items = {id(item.fixture): item
                           for item in self.stage_view.fixtures.values()}

            for group_name in groups:
                if group_name in self.config.groups:
                    group = self.config.groups[group_name]
                    if pose:
                        group.default_mounting = values['mounting']
                        group.default_yaw = values['yaw']
                        group.default_pitch = values['pitch']
                        group.default_roll = values['roll']
                    if height:
                        group.default_z_height = values['z_height']

                    for config_fixture in self.config.fixtures:
                        if (primary_group_name(config_fixture) == group_name and
                                id(config_fixture) not in selected_fixtures):
                            if pose and config_fixture.orientation_uses_group_default:
                                config_fixture.mounting = values['mounting']
                                config_fixture.yaw = values['yaw']
                                config_fixture.pitch = values['pitch']
                                config_fixture.roll = values['roll']
                            if height and config_fixture.z_uses_group_default:
                                config_fixture.z = values['z_height']

                            stage_item = stage_items.get(id(config_fixture))
                            if stage_item is not None:
                                if pose and config_fixture.orientation_uses_group_default:
                                    stage_item.mounting = values['mounting']
                                    stage_item.rotation_angle = values['yaw']
                                    stage_item.pitch = values['pitch']
                                    stage_item.roll = values['roll']
                                if height and config_fixture.z_uses_group_default:
                                    stage_item.z_height = values['z_height']
                                stage_item.update()

        self.stage_view.save_positions_to_config()
        self._update_selection_inspector(self._selected_fixture_items())
        self._notify_tcp_update()
        self._broadcast_visualizer_refresh()

    def _refresh_embedded_visualizer(self) -> None:
        """Push the latest config to the embedded 3D preview. Cheap to call
        repeatedly — RenderEngine batches GL state internally."""
        if hasattr(self, "embedded_visualizer") and self.embedded_visualizer is not None:
            self.embedded_visualizer.set_config(self.config)

    def _broadcast_visualizer_refresh(self) -> None:
        """Ask MainWindow to refresh every embedded visualizer (Stage,
        Shows, Live). Used after stage edits / fixture moves so all
        three 3D previews stay in sync — without it, only Stage tab's
        preview tracks edits made on the 2D Stage view, and the Shows /
        Live previews go stale until the user manually activates them.

        Falls back to a local-only refresh if MainWindow doesn't expose
        the central method (e.g. tab being driven from a test harness).
        """
        main_window = self.window()
        broadcast = getattr(main_window, "on_visualizer_config_changed", None)
        if callable(broadcast):
            broadcast()
        else:
            self._refresh_embedded_visualizer()
