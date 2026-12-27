# timeline_ui/light_block_widget.py
# Visual widget for light effect blocks on timeline
# Adapted from midimaker_and_show_structure/ui/midi_block_widget.py

import logging
from PyQt6.QtWidgets import QApplication, QWidget
from PyQt6.QtCore import QCoreApplication, Qt, pyqtSignal, QPoint, QRect
from PyQt6.QtGui import (
    QPainter, QColor, QPen, QBrush, QMouseEvent, QFont, QLinearGradient,
    QPolygonF,
)
from PyQt6.QtCore import QPointF
from config.models import LightBlock
from effects.content import PICTURE, TEXT, look_content
from utils import envelope_edit
from utils import sublane_edit
from utils.envelope_edit import EnvelopeState
from utils.timeline_edit_lock import TIMELINE_EDIT_LOCK
from .locking import flash_locked, say_locked_in_menu
from .timeline_widget import STRIP_ZONE_HEIGHT, sublane_band_geometry

logger = logging.getLogger(__name__)


def token_qcolor(key: str, alpha: int = 255) -> QColor:
    """Brand token as a QColor, optionally with an alpha override.

    Only the solid ``#rrggbb`` tokens are used here; the ``rgba(...)``
    string tokens (e.g. accent_tint) are not QColor-parseable, so we
    pass the base accent through with an explicit alpha instead.
    """
    # Deferred: importing the gui package pulls in timeline_ui.
    from gui.theme_style import active_tokens
    tok = active_tokens()
    color = QColor(tok[key])
    if alpha != 255:
        color.setAlpha(alpha)
    return color


def _tinted(base: QColor, alpha: int) -> QColor:
    """A copy of ``base`` at the given alpha (for low-alpha row tints)."""
    color = QColor(base)
    color.setAlpha(alpha)
    return color


# ── Block anatomy (timeline v3 stage T3, screen 06b) ─────────────────────
#
# The block reads as: muted colour-tint body, a 16px header strip
# ("BASE · PULSE" left, "BARS 3-8" right), and one labelled segment per
# sub-row in compact mono. The label helpers below are pure functions,
# unit-tested in tests/unit/test_timeline_lane_visuals.py.

# Painted height of the block header strip. It fills the shared strip
# zone (timeline_widget.sublane_band_geometry) that the lane reserves
# ABOVE the sublane bands, so the strip stacks on top of the dimmer
# band instead of covering it - the dimmer bar and its intensity
# handle stay fully visible and mouse-accessible.
HEADER_STRIP_HEIGHT = STRIP_ZONE_HEIGHT

# Quiet placeholder for a sub-row the block leaves empty (mock 06b shows
# a dim "- · -" instead of a bare band).
EMPTY_SUBROW_TEXT = "- · -"

# Alpha levels from the mock: ~0.08 body, ~0.2 header strip and chrome
# segments; colour segments carry real data colour so they read
# stronger; hairlines between sub-rows stay faint.
BODY_TINT_ALPHA = 20
STRIP_TINT_ALPHA = 56
SEGMENT_TINT_ALPHA = 51
COLOUR_SEGMENT_ALPHA = 120
ROW_HAIRLINE_ALPHA = 64

# v1.7 fades and crossfades (docs/timeline-ramps-plan.md D7). Painted
# only when a block has a ramp, a crossfade or an overlap, so a show
# without them renders exactly as before.
RAMP_SHADE_ALPHA = 120        # the faded-away triangle (window token)
RAMP_LINE_ALPHA = 220         # the ramp line on its hypotenuse (text)
XFADE_TINT_ALPHA = 40         # accent tint under the crossfade X
XFADE_LINE_ALPHA = 200        # the crossfade X (accent)
HARD_CUT_HATCH_ALPHA = 150    # unflagged overlap hatch (destructive)

# A look on the timeline swings from its first colour to the second over
# this width, and back.
LOOK_SWING_PX = 24

# Two colour blocks whose boundary times differ by no more than this
# render as one painted gradient ("COL #A → #B").
GRADIENT_CONTIGUITY_EPS = 0.02  # seconds


def dimmer_effect_caps(effect_type: str) -> str:
    """Compact caps name of a dimmer effect: "ping_pong_smooth" ->
    "PING PONG", "waterfall_down" -> "WATERFALL ↓"."""
    label = (effect_type or "static").replace("_", " ").title()
    label = label.replace("Ping Pong Smooth", "Ping Pong")
    label = label.replace("Random Strobe", "Random")
    label = label.replace("Waterfall Down", "Waterfall ↓")
    label = label.replace("Waterfall Up", "Waterfall ↑")
    return label.upper()


def dimmer_segment_label(effect_type: str, effect_speed: str,
                         intensity: float) -> str:
    """"PULSE 1/2" when the rate is non-default, else "FADE 208"
    (effect + intensity value)."""
    name = dimmer_effect_caps(effect_type)
    speed = str(effect_speed or "1")
    if speed != "1":
        return f"{name} {speed}"
    return f"{name} {int(intensity)}"


def blend_white_channel(r: float, g: float, b: float, w: float) -> tuple:
    """RGB display values with the white channel blended in (same math
    as the colour-segment fill)."""
    r, g, b, w = int(r), int(g), int(b), int(w)
    if w > 0:
        factor = w / 255.0
        r = min(255, int(r + (255 - r) * factor))
        g = min(255, int(g + (255 - g) * factor))
        b = min(255, int(b + (255 - b) * factor))
    return r, g, b


def common_color_name(r: int, g: int, b: int, w: int) -> str:
    """Human-readable name for common colours, or "" when no match.

    Tolerance-matched against the primaries/secondaries plus a few
    stage staples (amber, pink, lime); the white channel counts as
    white when RGB is dark.
    """
    tolerance = 30

    def close_to(val, target):
        return abs(val - target) <= tolerance

    if w > 200 and r < tolerance and g < tolerance and b < tolerance:
        return "White"
    if close_to(r, 255) and close_to(g, 255) and close_to(b, 255):
        return "White"
    if r < tolerance and g < tolerance and b < tolerance and w < tolerance:
        return "Off"
    if close_to(r, 255) and g < tolerance and b < tolerance:
        return "Red"
    if r < tolerance and close_to(g, 255) and b < tolerance:
        return "Green"
    if r < tolerance and g < tolerance and close_to(b, 255):
        return "Blue"
    if close_to(r, 255) and close_to(g, 255) and b < tolerance:
        return "Yellow"
    if close_to(r, 255) and g < tolerance and close_to(b, 255):
        return "Magenta"
    if r < tolerance and close_to(g, 255) and close_to(b, 255):
        return "Cyan"
    if close_to(r, 255) and close_to(g, 165) and b < tolerance:
        return "Orange"
    if close_to(r, 255) and close_to(g, 100) and b < tolerance:
        return "Amber"
    if close_to(r, 128) and g < tolerance and close_to(b, 128):
        return "Purple"
    if close_to(r, 255) and close_to(g, 105) and close_to(b, 180):
        return "Pink"
    if close_to(r, 180) and close_to(g, 255) and b < tolerance:
        return "Lime"
    return ""


def colour_display_name(r: float, g: float, b: float, w: float = 0) -> str:
    """Caps colour name when common ("MAGENTA"), else the blended hex
    ("#E17126")."""
    name = common_color_name(int(r), int(g), int(b), int(w))
    if name:
        return name.upper()
    r2, g2, b2 = blend_white_channel(r, g, b, w)
    return f"#{r2:02X}{g2:02X}{b2:02X}"


def colour_segment_label(rgbw: tuple, next_rgbw: tuple = None) -> str:
    """"COL #E17126", or "COL #E17126 → MAGENTA" when the segment
    gradients into a following colour block."""
    base = colour_display_name(*rgbw)
    if next_rgbw is not None:
        return f"COL {base} → {colour_display_name(*next_rgbw)}"
    return f"COL {base}"


def look_segment_label(look: str, speed: str, rgbw: tuple,
                       second=None, text: str = "") -> str:
    """"WAVE RED · BLUE", "ROLL 1/2 AMBER", "TEXT HELLO · RED": the look, its
    speed when it is not 1, its words, and the colours it runs in."""
    # Deferred: importing the gui tabs pulls in timeline_ui.
    from gui.tabs.live_tab import look_label
    parts = [look_label(look).upper()]
    if speed != "1":
        parts.append(speed)
    if look not in ("rainbow", "picture"):  # which bring their colours
        colours = [text] if text else []
        colours += [colour_display_name(*rgbw)]
        if second:
            colours.append(colour_display_name(*second, 0))
        parts.append(" · ".join(colours))
    return " ".join(parts)


def look_gradient(left: int, look: str, first: QColor,
                  second=None, picture=None) -> QLinearGradient:
    """The fill of a look on the timeline: it swings between the two
    colours, or one and dark, along the block. ``picture``: some of its
    colours from left to right, for a look that is one."""
    if picture is not None:
        gradient = QLinearGradient(left, 0, left + 6 * LOOK_SWING_PX, 0)
        gradient.setSpread(QLinearGradient.Spread.RepeatSpread)
        stops = [QColor(*(int(v) for v in rgb)) for rgb in picture]
    elif look == "rainbow":
        gradient = QLinearGradient(left, 0, left + 6 * LOOK_SWING_PX, 0)
        gradient.setSpread(QLinearGradient.Spread.RepeatSpread)
        stops = [QColor.fromHsv(60 * n % 360, 255, 255) for n in range(7)]
    else:
        gradient = QLinearGradient(left, 0, left + LOOK_SWING_PX, 0)
        gradient.setSpread(QLinearGradient.Spread.ReflectSpread)
        stops = [first, QColor(*(int(v) for v in second)) if second
                 else token_qcolor("window")]
    for n, stop in enumerate(stops):
        gradient.setColorAt(n / (len(stops) - 1),
                            _tinted(stop, COLOUR_SEGMENT_ALPHA))
    return gradient


def movement_segment_label(effect_type: str) -> str:
    """"MOV · FIGURE-8" style movement label."""
    kind = (effect_type or "static").replace("_", "-").upper()
    return f"MOV · {kind}"


def special_segment_label(gobo_index: int = 0,
                          prism_enabled: bool = False) -> str:
    """Honest special-row label: the active features, or "BEAM" when
    only focus/zoom apply."""
    parts = []
    if gobo_index:
        parts.append(f"GOBO {int(gobo_index)}")
    if prism_enabled:
        parts.append("PRISM")
    return "SPC · " + (" + ".join(parts) if parts else "BEAM")


def block_kind_label(block) -> str:
    """The block's content kind for the header strip: the first dimmer
    effect ("PULSE"), else the effect_name function part ("WASH" for
    "verse.wash"), else ""."""
    if block.dimmer_blocks:
        return dimmer_effect_caps(
            getattr(block.dimmer_blocks[0], "effect_type", "static"))
    effect_name = getattr(block, "effect_name", "") or ""
    if effect_name:
        return effect_name.split(".")[-1].upper()
    return ""


def block_header_label(name, kind="", modified=False, selected=False) -> str:
    """Header-strip left text: "BASE · PULSE" (+" *" when modified,
    +" ✓" when the block is selected)."""
    left = (name or "base").upper()
    if kind:
        left = f"{left} · {kind}"
    if modified:
        left += " *"
    if selected:
        left += " ✓"
    return left


def bar_index_at(song_structure, time: float):
    """1-based global bar number at ``time``, accumulating bars across
    parts (same counting as the toolbar BAR readout). None when there
    is no song structure. Past the end pins to the final bar."""
    parts = getattr(song_structure, "parts", None) if song_structure else None
    if not parts:
        return None
    bars_before = 0
    for part in parts:
        duration = part.duration or 0.0
        if duration > 0 and time < part.start_time + duration:
            frac = max(0.0, (time - part.start_time) / duration)
            bar_in_part = min(int(frac * part.num_bars), part.num_bars - 1)
            return bars_before + bar_in_part + 1
        bars_before += part.num_bars
    return max(1, bars_before)


def bar_range_label(song_structure, start_time: float,
                    end_time: float) -> str:
    """"BARS 3-8" for the bars a block occupies ("BAR 3" when it stays
    within one); "" without a song structure. The end bar is the last
    bar the block reaches into - a block ending exactly on a bar line
    does not claim the next bar."""
    start_bar = bar_index_at(song_structure, start_time)
    if start_bar is None:
        return ""
    end_bar = bar_index_at(song_structure, max(start_time, end_time - 1e-6))
    if end_bar is None or end_bar <= start_bar:
        return f"BAR {start_bar}"
    return f"BARS {start_bar}-{end_bar}"


def part_containing_span(song_structure, start_time: float, end_time: float,
                         eps: float = 1e-3):
    """The ShowPart whose region fully contains [start, end], or None.

    This is the mock's block-tint rule: a block living inside one part
    reads in that part's colour; a block crossing part boundaries falls
    back to the lane's group colour.
    """
    parts = getattr(song_structure, "parts", None) if song_structure else None
    if not parts:
        return None
    for part in parts:
        duration = part.duration or 0.0
        if duration <= 0:
            continue
        if (part.start_time - eps <= start_time
                and end_time <= part.start_time + duration + eps):
            return part
    return None


def elided(metrics, text: str, width: float) -> str:
    """``text`` elided with "…" to fit ``width`` px; "" when nothing
    fits at all (labels never paint outside their segment)."""
    if width <= 0 or not text:
        return ""
    out = metrics.elidedText(text, Qt.TextElideMode.ElideRight, int(width))
    if metrics.horizontalAdvance(out) > width:
        return ""
    return out


def repaint_block_widgets_from(lane_widget) -> bool:
    """Repaint every block widget in the tab hosting ``lane_widget``.

    Walks up to whoever owns ``lane_widgets`` (the Shows tab) and
    repaints all of its lanes' block widgets. Returns False when there
    is no such host, so the caller can fall back to repainting itself.

    Exists because Song.apply_palette() rewrites role-tagged colour
    blocks across the WHOLE song: repainting only the block whose dialog
    was open left its siblings showing the old colour (2026-08-09).
    Module-level so it is testable without building a real widget.
    """
    host = lane_widget
    while host is not None and not hasattr(host, "lane_widgets"):
        host = host.parent() if hasattr(host, "parent") else None
    if host is None:
        return False
    for lane in host.lane_widgets:
        for widget in getattr(lane, "light_block_widgets", []):
            widget.update()
    return True


def clear_sublane_selection(lane_widget, keep=None) -> bool:
    """Clear the sublane highlight on every block widget except ``keep``.

    Sublane selection (``selected_sublane_type`` / ``selected_sublane_block``)
    lives on EACH LightBlockWidget and was never exclusive: selecting a
    colour block in one clip left the previously selected sub-block in
    another clip still highlighted, and Escape did not clear it either
    (it only clears the SelectionManager's envelope selection). Reported
    2026-08-09 as "some sort of selection gets stuck".

    Returns False when no host owning ``lane_widgets`` is above the
    given lane widget.
    """
    host = lane_widget
    while host is not None and not hasattr(host, "lane_widgets"):
        host = host.parent() if hasattr(host, "parent") else None
    if host is None:
        return False
    for lane in host.lane_widgets:
        for widget in getattr(lane, "light_block_widgets", []):
            if widget is keep:
                continue
            if widget.selected_sublane_block is not None or                     widget.selected_sublane_type is not None:
                widget.selected_sublane_type = None
                widget.selected_sublane_block = None
                widget.update()
    return True


class LightBlockWidget(QWidget):
    """Visual representation of a light effect block on the timeline.

    Supports dragging to move, edge dragging to resize, and double-click to edit.
    """

    remove_requested = pyqtSignal(object)  # Emits self when delete requested
    position_changed = pyqtSignal(object, float)  # Emits (self, new_start_time)
    duration_changed = pyqtSignal(object, float)  # Emits (self, new_duration)
    block_edited = pyqtSignal()  # Emitted when block content is edited (for auto-save)

    RESIZE_HANDLE_WIDTH = 8  # Pixels for resize handle area
    # The strip zone doubles as the whole-effect drag handle. It must
    # not reach below the strip: the sublane bands start right under it
    # and their full height (dimmer handle included) belongs to sublane
    # interactions.
    HEADER_HEIGHT = STRIP_ZONE_HEIGHT
    # Minimum duration for a sublane block created by drag — anything shorter
    # is treated as an accidental mouse slip and rejected.
    MIN_SUBLANE_BLOCK_DURATION = 0.05  # seconds
    # Shift+drag copies the effect from this distance on (pixels); below it
    # the press is a click with an unsteady hand.
    DRAG_COPY_THRESHOLD = 4
    # Hit-test buffer (in pixels) so very narrow sublane blocks remain clickable.
    SUBLANE_HIT_BUFFER = 3
    # v1.7 fade handles: a square on the top edge of a dimmer/colour
    # sublane block at the ramp end, always outside the 8 px edge
    # resize zones; blocks narrower than two zones plus two squares plus
    # a grab gap get none (edit through the dialog), D7.
    RAMP_HANDLE_SIZE = 7
    RAMP_HANDLE_MIN_WIDTH = 2 * (RESIZE_HANDLE_WIDTH + RAMP_HANDLE_SIZE) \
        + RESIZE_HANDLE_WIDTH

    def __init__(self, block: LightBlock, timeline_widget, lane_widget, parent=None):
        """Create a light block widget.

        Args:
            block: LightBlock data model
            timeline_widget: Parent TimelineWidget for coordinate conversion
            lane_widget: Parent LightLaneWidget for capability/sublane info
            parent: Parent widget (defaults to timeline_widget)
        """
        super().__init__(parent or timeline_widget)
        self.block = block
        self.timeline_widget = timeline_widget
        self.lane_widget = lane_widget

        self.dragging = False
        self.resizing_left = False
        self.resizing_right = False
        self._envelope_drag_state = None   # EnvelopeState during an edge drag
        self._envelope_drag_stretch = False
        self.drag_start_pos = None
        self.drag_start_time = None
        self.drag_start_duration = None
        self.shift_drag_copying = False  # True when shift+drag to copy

        # Sublane interaction state
        self.clicked_sublane_type = None  # Which sublane type was clicked (if any)
        self.selected_sublane_type = None  # Which sublane type is currently selected (for highlighting)
        self.selected_sublane_block = None  # Which specific sublane block is selected
        self.resizing_sublane = None  # Block being resized (block reference)
        self.resizing_sublane_edge = None  # 'left' or 'right'
        self.dragging_sublane = None  # Block being dragged (block reference)
        self.drag_start_sublane_start = None  # Start time of sublane being resized/dragged
        self.drag_start_sublane_end = None  # End time of sublane being resized/dragged

        # Drag-to-create state
        self.creating_sublane = None  # Which sublane type is being created
        self.create_start_time = None  # Start time for new block being created
        self.create_end_time = None  # End time for new block being created (updated during drag)

        # Overlap feedback state
        self.overlap_detected = False  # True when current drag/resize would create overlap

        # Intensity handle state (for dimmer blocks)
        self.dragging_intensity_handle = None  # Which dimmer block's intensity handle is being dragged
        self.drag_start_intensity = None  # Initial intensity value when drag started

        # Fade handle drag (v1.7): (sublane_block, "in" / "out")
        self.dragging_ramp = None
        # Sublane edit undo: a sublane_edit.capture of the lane at press,
        # the overlap kinds at press (the auto crossfade flag) and the
        # undo label of the drag in progress.
        self._sublane_edit_before = None
        self._intensity_drag_before = None
        self._overlap_kinds_before = None
        self._sublane_edit_label = None
        # The sublane block under the pointer: its fade handles show.
        self._hover_sublane_block = None

        # Multi-selection state
        self._is_multi_selected = False

        # Right-button marquee selection of sublane blocks within this effect.
        # Pending = right-button down but drag hasn't crossed threshold yet.
        # Active = drawing the marquee. On release with active marquee, the
        # native contextMenuEvent is suppressed once via _suppress_next_context_menu.
        self._sublane_marquee_pending = False
        self._sublane_marquee_active = False
        self._sublane_marquee_start = QPoint()
        self._sublane_marquee_current = QPoint()
        self._suppress_next_context_menu = False
        # Where the left button went down in a locked song.
        self._locked_press = None
        self.MARQUEE_DRAG_THRESHOLD = 6  # pixels

        self.setMinimumHeight(30)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMouseTracking(True)  # Enable mouse tracking for cursor updates on hover

        self.setup_ui()
        self.update_position()

    def setup_ui(self):
        """Set up the block's visual appearance."""
        # No UI widgets needed - we'll draw everything in paintEvent
        pass

    def update_display(self):
        """Update the display after block data changes."""
        self.update()  # Trigger repaint

    def _flip_morph_provenance(self):
        """The editor's hand-edit hook (morph design doc 5.3): a block
        a morph compile wrote (provenance ``morphed:<edges>``) becomes
        ``hand_edited`` on first touch, so a re-morph can list exactly
        what its replace would destroy. Authored blocks (empty
        provenance) are never tagged - only morphed ones change state.
        """
        if self.block.provenance.startswith("morphed:"):
            self.block.provenance = "hand_edited"

    def _mark_hand_edit(self):
        """Every sublane content edit funnels through here instead of
        setting ``block.modified`` directly, so the morph provenance
        flip cannot be forgotten by a new edit path. ``modified`` keeps
        its original meaning (content diverged from the riff source);
        envelope moves/resizes call _flip_morph_provenance alone."""
        self.block.modified = True
        self._flip_morph_provenance()

    def set_multi_selected(self, selected: bool) -> None:
        """Set multi-selection state.

        Args:
            selected: True to mark as multi-selected
        """
        if self._is_multi_selected != selected:
            self._is_multi_selected = selected
            self.update()  # Trigger repaint for visual update

    def get_block_time_bounds(self) -> tuple:
        """Get the time bounds of this block.

        Returns:
            Tuple of (start_time, end_time)
        """
        return (self.block.start_time, self.block.end_time)

    def update_position(self):
        """Update widget position and size based on block envelope data."""
        # Calculate position based on envelope start/end times
        x = int(self.timeline_widget.time_to_pixel(self.block.start_time))
        duration = self.block.end_time - self.block.start_time
        width = int(self.timeline_widget.time_to_pixel(duration))
        width = max(20, width)  # Minimum width

        # Height: the strip zone and all sublane bands. The canvas may be
        # taller, to fit the lane header.
        strip, bands = self.band_geometry()
        height = round(strip + sum(h for _y, h in bands))

        # Position at top of timeline (y=0)
        self.setGeometry(x, 0, width, height)

    @property
    def snap_to_grid(self) -> bool:
        """The lane's snap state (the toolbar's SNAP chip)."""
        return self.timeline_widget.snap_to_grid

    def pixel_to_time(self, pixel_x):
        """Convert pixel X position (relative to envelope) to absolute time."""
        envelope_start_pixel = self.timeline_widget.time_to_pixel(self.block.start_time)
        absolute_pixel = envelope_start_pixel + pixel_x
        return self.timeline_widget.pixel_to_time(absolute_pixel)

    # ── Shared band geometry (timeline_widget.sublane_band_geometry) ──────
    #
    # Everything vertical in this widget - strip painting, sub-row
    # painting, hit-testing (dimmer handle, sublane blocks, marquee) -
    # derives from the one shared helper, the same one the canvas
    # separators and the lane header labels use.

    def band_geometry(self):
        """``(strip, bands)`` for this block's lane.

        The band count prefers the lane's ``num_sublanes``; lane stubs
        without one fall back to the rows this block renders."""
        lane = self.lane_widget
        num = getattr(lane, "num_sublanes", 0) or \
            len(self._visible_sublane_rows())
        return sublane_band_geometry(num, lane.sublane_height)

    def sublane_band_rect(self, sublane_type) -> tuple:
        """``(y, height)`` of the band for ``sublane_type`` - always
        below the strip zone."""
        _strip, bands = self.band_geometry()
        index = self.lane_widget.get_sublane_index(sublane_type)
        return bands[min(index, len(bands) - 1)]

    def header_strip_rect(self) -> QRect:
        """The painted header-strip rect (inside the 1px frame). Its
        bottom never reaches the first band: ``bottom() < bands[0].y``."""
        strip, _bands = self.band_geometry()
        return QRect(1, 1, self.width() - 2, max(0, int(strip) - 1))

    def paintEvent(self, event):
        """Draw the effect envelope and sublane blocks."""
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        # Draw effect envelope (muted tint body + frame + row hairlines)
        self._draw_envelope(painter)

        # Draw individual sublane blocks (and "- · -" empty-row marks)
        self._draw_sublane_blocks(painter)

        # Draw resize handles on envelope
        self._draw_resize_handles(painter)

        # Draw preview of block being created
        if self.creating_sublane and self.create_start_time is not None and self.create_end_time is not None:
            self._draw_create_preview(painter)

        # Header strip (name/kind + bar range) on top of the segments
        self._draw_header_strip(painter)

        # Draw riff indicator if this block came from a riff
        if self.block.riff_source:
            self._draw_riff_indicator(painter)

        # Selection chrome last: accent border + soft glow rim
        if self._is_multi_selected:
            self._draw_selection_overlay(painter)

        # Draw the sublane marquee rectangle on top of everything else.
        if self._sublane_marquee_active:
            rect = self._compute_sublane_marquee_rect()
            # Selection marks follow the theme's accent token.
            marquee_fill = token_qcolor("accent", 40)
            marquee_pen = token_qcolor("accent", 200)
            painter.setBrush(QBrush(marquee_fill))
            painter.setPen(QPen(marquee_pen, 2))
            painter.drawRect(rect)

    def _group_base_color(self) -> QColor:
        """Base color for this block's fills and hairlines.

        The lane's group data color when resolvable (North Star: blocks
        read in their group's color), else a faint brand neutral so the
        block still reads on the dark surface without inventing a
        Material color.
        """
        if hasattr(self.lane_widget, "group_color"):
            group = self.lane_widget.group_color()
            if group:
                return QColor(group)
        return token_qcolor("text_secondary")

    def sublane_fill_color(self, sublane_type: str, sublane_block=None) -> QColor:
        """Base (pre-alpha) fill color for a sublane row.

        Colour rows use the block's own RGBW data color (the real
        content); every other row is a tint of the block's base colour
        (part colour when the block sits inside one part region, lane
        group colour otherwise). Exposed so tests can assert fills
        derive from data colours rather than a fixed Material palette.
        """
        if sublane_type == "colour" and sublane_block is not None:
            return self._get_colour_block_color(sublane_block)
        return self.block_base_color()

    def block_base_color(self) -> QColor:
        """The block's chrome colour (body tint, header strip, frame,
        segment tints).

        Mock 06b tint rule: a block fully inside one part region reads
        in that part's colour; a block crossing part boundaries (or
        with no song structure) falls back to the lane's group colour;
        no resolvable group keeps the brand neutral. Deterministic in
        the block's span and the loaded song structure.
        """
        song_structure = getattr(self.timeline_widget, "song_structure", None)
        part = part_containing_span(
            song_structure, self.block.start_time, self.block.end_time)
        part_color = getattr(part, "color", None) if part is not None else None
        if part_color:
            return QColor(part_color)
        return self._group_base_color()

    def _visible_sublane_rows(self):
        """Ordered (sublane_type, sublane_blocks) rows this block
        renders - the exact row order get_sublane_index assigns."""
        caps = getattr(self.lane_widget, "capabilities", None)
        has_dimmer = caps.has_dimmer if caps else True
        has_colour = caps.has_colour if caps else False
        has_movement = caps.has_movement if caps else False
        has_special = caps.has_special if caps else False

        rows = []
        # Dimmer row shows when the group has dimmer OR colour (dimmer
        # drives RGB intensity for no-dimmer fixtures).
        if has_dimmer or has_colour:
            rows.append(("dimmer", self.block.dimmer_blocks))
        if has_colour:
            rows.append(("colour", self.block.colour_blocks))
        if has_movement:
            rows.append(("movement", self.block.movement_blocks))
        if has_special:
            rows.append(("special", self.block.special_blocks))
        return rows

    def _draw_envelope(self, painter):
        """Muted block body (mock 06b): base colour at ~0.08 alpha
        fill, faint same-colour hairlines between the sub-rows, and a
        solid 1px base-colour frame. Selected blocks skip the frame -
        _draw_selection_overlay paints the accent chrome on top."""
        base = self.block_base_color()
        w, h = self.width(), self.height()

        painter.fillRect(1, 1, w - 2, h - 2, _tinted(base, BODY_TINT_ALPHA))

        # Sub-row hairlines at the interior band boundaries (shared
        # geometry: bands sit below the strip zone).
        rows = self._visible_sublane_rows()
        _strip, bands = self.band_geometry()
        painter.setPen(QPen(_tinted(base, ROW_HAIRLINE_ALPHA), 1))
        for i in range(1, len(rows)):
            y = int(bands[min(i, len(bands) - 1)][0])
            painter.drawLine(1, y, w - 2, y)

        if not self._is_multi_selected:
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(base, 1))
            # Hard corners (datasheet aesthetic, radius 0)
            painter.drawRect(0, 0, w - 1, h - 1)

    def _draw_header_strip(self, painter):
        """16px header strip: block label left ("BASE · PULSE"), bar
        range right ("BARS 3-8"). Fill = block colour at the stronger
        strip alpha; a selected block tints the strip with the accent
        and its label carries the check. The strip renders in the
        dedicated strip zone ABOVE the first sublane band - it never
        covers the dimmer band or its intensity handle."""
        from gui.typography import mono_font

        strip = self.header_strip_rect()
        if strip.width() <= 0 or strip.height() <= 0:
            return
        # Opaque lane-surface backing keeps the strip tone constant
        # regardless of the body tint underneath (mock 06b reading).
        painter.fillRect(strip, token_qcolor("timeline_lane_bg"))
        if self._is_multi_selected:
            painter.fillRect(strip, token_qcolor("accent", STRIP_TINT_ALPHA + 8))
        else:
            painter.fillRect(strip, _tinted(self.block_base_color(),
                                            STRIP_TINT_ALPHA))

        painter.setFont(mono_font(7, QFont.Weight.DemiBold))
        metrics = painter.fontMetrics()
        pad = 5
        avail = strip.width() - 2 * pad
        if avail <= 0:
            return

        left_text = block_header_label(
            self.block.name, block_kind_label(self.block),
            modified=self.block.modified, selected=self._is_multi_selected)
        bar_text = bar_range_label(
            getattr(self.timeline_widget, "song_structure", None),
            self.block.start_time, self.block.end_time)

        # The name wins on narrow blocks: the bar range only renders
        # when both fit side by side.
        gap = 8
        if bar_text and (metrics.horizontalAdvance(left_text) + gap
                         + metrics.horizontalAdvance(bar_text)) > avail:
            bar_text = ""
        left_avail = avail
        if bar_text:
            left_avail -= metrics.horizontalAdvance(bar_text) + gap

        left_drawn = elided(metrics, left_text, left_avail)
        if left_drawn:
            painter.setPen(QPen(token_qcolor("text")))
            painter.drawText(
                QRect(strip.left() + pad, strip.top(), int(left_avail),
                      strip.height()),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                left_drawn)
        if bar_text:
            painter.setPen(QPen(token_qcolor("text_secondary")))
            painter.drawText(
                QRect(strip.left() + pad, strip.top(), int(avail),
                      strip.height()),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                bar_text)

    def _draw_selection_overlay(self, painter):
        """Selected-block chrome: soft accent glow + crisp 1.5px accent
        border. The mock's box-shadow is approximated with one wide
        low-alpha stroke under the border - cheap, no real blur."""
        w, h = self.width(), self.height()
        painter.setBrush(Qt.BrushStyle.NoBrush)

        glow = QPen(token_qcolor("accent", 45), 4)
        painter.setPen(glow)
        painter.drawRect(2, 2, w - 5, h - 5)

        border = QPen(token_qcolor("accent"), 1)
        border.setWidthF(1.5)
        painter.setPen(border)
        painter.drawRect(2, 2, w - 5, h - 5)

    def _draw_riff_indicator(self, painter):
        """Draw indicator badge showing this block came from a riff."""
        from PyQt6.QtCore import QRect

        # Choose indicator text and color based on modification state.
        # Modified reads in the brand accent; unmodified stays a quiet
        # neutral chip (brand tokens, no Material tan/green).
        if self.block.modified:
            indicator_text = "R*"
            bg_color = token_qcolor("accent", 220)
            border_color = token_qcolor("accent_line")
            text_color = token_qcolor("on_accent")
        else:
            indicator_text = "R"
            bg_color = token_qcolor("raised", 220)
            border_color = token_qcolor("border")
            text_color = token_qcolor("text_secondary")

        # Set font
        font = QFont()
        font.setPointSize(7)
        font.setBold(True)
        painter.setFont(font)

        # Calculate text size
        metrics = painter.fontMetrics()
        text_width = metrics.horizontalAdvance(indicator_text)
        text_height = metrics.height()

        # Position in top-right corner, below the header strip (the
        # strip's right side carries the bar range)
        padding = 3
        x_pos = self.width() - text_width - padding * 2 - 4
        y_pos = HEADER_STRIP_HEIGHT + 5

        # Draw badge background
        bg_rect = QRect(x_pos - padding, y_pos - padding,
                       text_width + 2 * padding, text_height + 2 * padding)
        painter.setBrush(QBrush(bg_color))
        painter.setPen(QPen(border_color, 1))
        painter.drawRect(bg_rect)

        # Draw text
        painter.setPen(QPen(text_color))
        painter.drawText(x_pos, y_pos + text_height - 3, indicator_text)

    def _draw_sublane_blocks(self, painter):
        """Draw the sub-row segments within the envelope (mock 06b).

        Non-colour rows are labelled segments tinted in the block's
        base colour; colour rows carry the block's own RGBW data colour
        (painted as a real gradient when two colour blocks meet). A row
        the block leaves empty gets a quiet "- · -" placeholder.
        """
        base = self.block_base_color()

        for sublane_type, sublane_blocks in self._visible_sublane_rows():
            if not sublane_blocks:
                self._draw_empty_sublane_row(painter, sublane_type)
                continue
            local = self._local_sublane_blocks(sublane_type)
            for sublane_block in sublane_blocks:
                if sublane_type == "colour":
                    color = self._get_colour_block_color(sublane_block)
                else:
                    color = _tinted(base, SEGMENT_TINT_ALPHA)
                self._draw_sublane_block(
                    painter,
                    sublane_block,
                    sublane_type,
                    color,
                    border_color=QColor(base),
                    local_blocks=local,
                )
            if local is not None:
                self._draw_overlap_marks(painter, sublane_type, local)

    def _colour_gradient_target(self, colour_block):
        """The colour block this one gradients into, or None.

        A following colour block that starts where this one ends
        (within GRADIENT_CONTIGUITY_EPS) and shows a different colour
        makes the segment paint A -> B and its label read "COL A → B".
        """
        ordered = sorted(self.block.colour_blocks,
                         key=lambda b: (b.start_time, b.end_time))
        if colour_block.look:
            return None
        try:
            index = ordered.index(colour_block)
        except ValueError:
            return None
        if index + 1 >= len(ordered):
            return None
        nxt = ordered[index + 1]
        if nxt.look or abs(
                nxt.start_time - colour_block.end_time) > GRADIENT_CONTIGUITY_EPS:
            return None
        if self._get_colour_block_color(nxt) == \
                self._get_colour_block_color(colour_block):
            return None
        return nxt

    def _draw_empty_sublane_row(self, painter, sublane_type):
        """Quiet "- · -" placeholder for a sub-row the block leaves
        empty (dim disabled-text tone, never a bare band)."""
        from gui.typography import mono_font

        y, sublane_height = self.sublane_band_rect(sublane_type)

        painter.setFont(mono_font(7))
        metrics = painter.fontMetrics()
        pad = 6
        avail = self.width() - 2 * pad
        text = elided(metrics, EMPTY_SUBROW_TEXT, avail)
        if not text:
            return
        painter.setPen(QPen(token_qcolor("text_disabled")))
        painter.drawText(
            QRect(pad, int(y), int(avail), int(sublane_height)),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            text)

    def _draw_sublane_block(self, painter, sublane_block, sublane_type, color,
                            border_color=None, local_blocks=None):
        """Draw a single sublane block. ``local_blocks`` is the row's
        _local_sublane_blocks (computed here when not given)."""
        if local_blocks is None:
            local_blocks = self._local_sublane_blocks(sublane_type)
        # Band position/height from the shared geometry (below the
        # strip zone).
        y_offset, sublane_height = self.sublane_band_rect(sublane_type)

        # Calculate x position and width based on block times relative to envelope
        block_start_pixel = self.timeline_widget.time_to_pixel(sublane_block.start_time)
        block_end_pixel = self.timeline_widget.time_to_pixel(sublane_block.end_time)
        envelope_start_pixel = self.timeline_widget.time_to_pixel(self.block.start_time)

        x_offset = block_start_pixel - envelope_start_pixel
        width = block_end_pixel - block_start_pixel

        # Draw the sublane block. Colour rows carry the real content
        # colour; when a following colour block starts where this one
        # ends the segment paints the actual A -> B gradient (mock
        # "COL #E17126 → MAGENTA"). A look swings between its colours. Other rows are a flat muted tint of
        # the block's base colour.
        segment_border = border_color
        if sublane_type == "colour":
            if sublane_block.look:
                painter.setBrush(QBrush(look_gradient(
                    int(x_offset), sublane_block.look, color,
                    sublane_block.second_color,
                    look_content(sublane_block, 1, 6).rgb[0]
                    if sublane_block.look == PICTURE else None)))
            else:
                gradient = QLinearGradient(int(x_offset), 0,
                                           int(x_offset + width), 0)
                gradient.setColorAt(0.0, _tinted(color, COLOUR_SEGMENT_ALPHA))
                gradient_target = self._colour_gradient_target(sublane_block)
                right = (self._get_colour_block_color(gradient_target)
                         if gradient_target is not None else color)
                gradient.setColorAt(1.0, _tinted(right, COLOUR_SEGMENT_ALPHA))
                painter.setBrush(QBrush(gradient))
            segment_border = QColor(color)  # data colour frames its segment
        else:
            painter.setBrush(QBrush(color))

        # Thicker accent border if this specific block is selected;
        # otherwise a solid 1px line in the segment's own colour.
        is_selected = (sublane_block is self.selected_sublane_block)
        if is_selected:
            painter.setPen(QPen(token_qcolor("accent"), 3))  # selected
        else:
            hairline = segment_border if segment_border is not None \
                else color.darker(130)
            painter.setPen(QPen(hairline, 1))

        # Draw with some margin from edges; hard corners (radius 0)
        margin = 2
        painter.drawRect(
            int(x_offset + margin),
            int(y_offset + margin),
            int(width - 2 * margin),
            int(sublane_height - 2 * margin),
        )

        # Draw grid and intensity handle for dimmer blocks
        if sublane_type == "dimmer":
            self._draw_dimmer_block_grid(painter, sublane_block, x_offset, y_offset, width, sublane_height, margin)
            self._draw_intensity_handle(painter, sublane_block, x_offset, y_offset, width, sublane_height, margin)

            # Draw RGB icon if controlling RGB instead of dimmer
            has_dimmer = self.lane_widget.capabilities.has_dimmer if hasattr(self.lane_widget, 'capabilities') and self.lane_widget.capabilities else True
            has_colour = self.lane_widget.capabilities.has_colour if hasattr(self.lane_widget, 'capabilities') and self.lane_widget.capabilities else False
            if not has_dimmer and has_colour and width >= 40:
                self._draw_rgb_icon(painter, x_offset, y_offset, width, sublane_height, margin)

        # Draw grid for movement blocks (similar to dimmer blocks)
        if sublane_type == "movement":
            self._draw_movement_block_grid(painter, sublane_block, x_offset, y_offset, width, sublane_height, margin)

        # v1.7 fade triangles (only when the block has a ramp)
        if local_blocks is not None and sublane_type in ("dimmer", "colour"):
            self._draw_ramp_shading(painter, sublane_block, sublane_type,
                                    local_blocks, x_offset, y_offset, width,
                                    sublane_height, margin)

        # Draw text label if block is wide enough
        self._draw_sublane_block_label(painter, sublane_block, sublane_type, x_offset, y_offset, width, sublane_height, margin)

        # Draw resize handles if this specific block is selected.
        if is_selected:
            handle_color = token_qcolor("accent", 180)
            painter.setBrush(QBrush(handle_color))
            painter.setPen(Qt.PenStyle.NoPen)

            # Left handle
            painter.drawRect(int(x_offset + margin), int(y_offset + margin),
                           4, int(sublane_height - 2 * margin))
            # Right handle
            painter.drawRect(int(x_offset + width - margin - 4), int(y_offset + margin),
                           4, int(sublane_height - 2 * margin))

        # v1.7 fade handles on the selected or hovered block
        if (local_blocks is not None and sublane_type in ("dimmer", "colour")
                and (is_selected
                     or sublane_block is self._hover_sublane_block)):
            self._draw_ramp_handles(painter, sublane_block, sublane_type,
                                    local_blocks)

    def _sublane_segment_text(self, sublane_block, sublane_type) -> str:
        """Compact mono label for a sub-row segment (mock 06b): "PULSE
        1/2", "FADE 208", "COL #E17126 → MAGENTA", "MOV · FIGURE-8",
        "SPC · GOBO 2 + PRISM"."""
        if sublane_type == "dimmer":
            return dimmer_segment_label(
                getattr(sublane_block, "effect_type", "static"),
                getattr(sublane_block, "effect_speed", "1"),
                getattr(sublane_block, "intensity", 255.0))
        if sublane_type == "colour":
            rgbw = (sublane_block.red, sublane_block.green,
                    sublane_block.blue, getattr(sublane_block, "white", 0))
            if sublane_block.look:
                return look_segment_label(
                    sublane_block.look, sublane_block.effect_speed, rgbw,
                    sublane_block.second_color,
                    sublane_block.look_text
                    if sublane_block.look == TEXT else "")
            nxt = self._colour_gradient_target(sublane_block)
            next_rgbw = ((nxt.red, nxt.green, nxt.blue,
                          getattr(nxt, "white", 0))
                         if nxt is not None else None)
            return colour_segment_label(rgbw, next_rgbw)
        if sublane_type == "movement":
            return movement_segment_label(
                getattr(sublane_block, "effect_type", "static"))
        if sublane_type == "special":
            return special_segment_label(
                getattr(sublane_block, "gobo_index", 0),
                getattr(sublane_block, "prism_enabled", False))
        return ""

    def _draw_sublane_block_label(self, painter, sublane_block, sublane_type, x_offset, y_offset, width, sublane_height, margin):
        """Left-aligned compact mono segment label, elided with "…" to
        the segment width - text never paints outside the segment."""
        from gui.typography import mono_font

        text = self._sublane_segment_text(sublane_block, sublane_type)
        if not text:
            return

        painter.setFont(mono_font(7))
        metrics = painter.fontMetrics()
        pad = 4
        avail = width - 2 * margin - 2 * pad
        text = elided(metrics, text, avail)
        if not text:
            return  # segment too narrow for any glyph

        painter.setPen(QPen(token_qcolor("text")))
        painter.drawText(
            QRect(int(x_offset + margin + pad), int(y_offset + margin),
                  int(avail), int(sublane_height - 2 * margin)),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            text)

    def _draw_rgb_icon(self, painter, x_offset, y_offset, width, sublane_height, margin):
        """Draw small RGB icon in corner of dimmer block to indicate RGB control mode."""
        from PyQt6.QtGui import QFont
        from PyQt6.QtCore import QRect

        # Draw "RGB" text in top-right corner
        font = QFont()
        font.setPointSize(6)
        font.setBold(True)
        painter.setFont(font)

        icon_text = "RGB"
        metrics = painter.fontMetrics()
        text_width = metrics.horizontalAdvance(icon_text)
        text_height = metrics.height()

        # Position in top-right corner with padding
        icon_x = int(x_offset + width - text_width - 6)
        icon_y = int(y_offset + margin + text_height)

        # Draw semi-transparent background (brand surface + text tokens)
        bg_rect = QRect(icon_x - 2, icon_y - text_height, text_width + 4, text_height + 2)
        painter.setBrush(QBrush(token_qcolor("window", 150)))
        painter.setPen(QPen(token_qcolor("text", 200), 1))
        painter.drawRect(bg_rect)

        # Draw text
        painter.setPen(QPen(token_qcolor("text")))
        painter.drawText(icon_x, icon_y, icon_text)

    def _draw_intensity_handle(self, painter, sublane_block, x_offset, y_offset, width, sublane_height, margin):
        """Draw intensity handle and darkened area above it for dimmer blocks."""
        try:
            # Get intensity (0-255)
            intensity = getattr(sublane_block, 'intensity', 255.0)

            # Calculate handle Y position (top=255, bottom=0)
            # Invert: higher intensity = higher position (toward top)
            usable_height = sublane_height - 2 * margin
            intensity_ratio = intensity / 255.0
            handle_y_offset = y_offset + margin + (usable_height * (1.0 - intensity_ratio))

            # Draw darkened overlay above the handle
            if intensity < 255:
                dark_overlay = token_qcolor("window", 120)
                painter.setBrush(QBrush(dark_overlay))
                painter.setPen(Qt.PenStyle.NoPen)
                painter.drawRect(
                    int(x_offset + margin),
                    int(y_offset + margin),
                    int(width - 2 * margin),
                    int(handle_y_offset - (y_offset + margin))
                )

            # Draw intensity handle line
            handle_pen = QPen(token_qcolor("text", 220), 2)
            painter.setPen(handle_pen)
            painter.drawLine(
                int(x_offset + margin),
                int(handle_y_offset),
                int(x_offset + width - margin),
                int(handle_y_offset)
            )

            # Draw intensity label if dragging this handle
            if hasattr(self, 'dragging_intensity_handle') and self.dragging_intensity_handle is sublane_block:
                from PyQt6.QtGui import QFont
                from PyQt6.QtCore import QRect

                # Draw intensity value label
                font = QFont()
                font.setPointSize(8)
                font.setBold(True)
                painter.setFont(font)

                intensity_text = f"{int(intensity)}"
                metrics = painter.fontMetrics()
                text_width = metrics.horizontalAdvance(intensity_text)
                text_height = metrics.height()

                # Position label near the handle
                label_x = int(x_offset + width / 2 - text_width / 2)
                label_y = int(handle_y_offset - 5)

                # Draw background (brand surface + text tokens)
                bg_rect = QRect(label_x - 3, label_y - text_height, text_width + 6, text_height + 3)
                painter.setBrush(QBrush(token_qcolor("panel", 210)))
                painter.setPen(QPen(token_qcolor("text"), 1))
                painter.drawRect(bg_rect)

                # Draw text
                painter.setPen(QPen(token_qcolor("text")))
                painter.drawText(label_x, label_y, intensity_text)

        except Exception as e:
            # Silently fail if handle cannot be drawn
            pass

    def _draw_dimmer_block_grid(self, painter, sublane_block, x_offset, y_offset, width, sublane_height, margin):
        """Draw beat grid lines inside dimmer block based on speed setting."""
        try:
            # Get speed setting
            effect_speed = getattr(sublane_block, 'effect_speed', '1')

            # Convert speed to multiplier
            if '/' in effect_speed:
                num, denom = map(int, effect_speed.split('/'))
                speed_multiplier = num / denom
            else:
                speed_multiplier = float(effect_speed)

            # Get BPM at block start time
            if hasattr(self.timeline_widget, 'song_structure') and self.timeline_widget.song_structure:
                part_at_block = self.timeline_widget.song_structure.get_part_at_time(sublane_block.start_time)
                if part_at_block:
                    bpm = part_at_block.bpm
                    # Parse time signature
                    numerator, denominator = map(int, part_at_block.signature.split('/'))
                    beats_per_bar = (numerator * 4) / denominator
                else:
                    bpm = 120
                    beats_per_bar = 4.0
            else:
                bpm = 120
                beats_per_bar = 4.0

            # Calculate time per step (in seconds)
            seconds_per_beat = 60.0 / bpm
            seconds_per_step = seconds_per_beat / speed_multiplier

            # Calculate block duration
            block_duration = sublane_block.end_time - sublane_block.start_time

            # Calculate number of steps
            num_steps = int(block_duration / seconds_per_step)

            # Draw beat grid lines (faint brand neutral, readable on the
            # group-color tint over the dark surface)
            grid_pen = QPen(token_qcolor("text_disabled", 150), 1, Qt.PenStyle.DotLine)
            painter.setPen(grid_pen)

            for step in range(1, num_steps):  # Skip first (start) and last (end)
                step_time = sublane_block.start_time + (step * seconds_per_step)
                step_pixel = self.timeline_widget.time_to_pixel(step_time)
                envelope_start_pixel = self.timeline_widget.time_to_pixel(self.block.start_time)

                x = step_pixel - envelope_start_pixel

                # Draw vertical line
                painter.drawLine(
                    int(x),
                    int(y_offset + margin),
                    int(x),
                    int(y_offset + sublane_height - margin)
                )
        except Exception as e:
            # Silently fail if grid cannot be drawn
            pass

    def _draw_movement_block_grid(self, painter, sublane_block, x_offset, y_offset, width, sublane_height, margin):
        """Draw beat grid lines inside movement block based on speed setting."""
        try:
            # Get speed setting (movement blocks now have effect_speed like dimmer blocks)
            effect_speed = getattr(sublane_block, 'effect_speed', '1')

            # Convert speed to multiplier
            if '/' in effect_speed:
                num, denom = map(int, effect_speed.split('/'))
                speed_multiplier = num / denom
            else:
                speed_multiplier = float(effect_speed)

            # Get BPM at block start time
            if hasattr(self.timeline_widget, 'song_structure') and self.timeline_widget.song_structure:
                part_at_block = self.timeline_widget.song_structure.get_part_at_time(sublane_block.start_time)
                if part_at_block:
                    bpm = part_at_block.bpm
                    # Parse time signature
                    numerator, denominator = map(int, part_at_block.signature.split('/'))
                    beats_per_bar = (numerator * 4) / denominator
                else:
                    bpm = 120
                    beats_per_bar = 4.0
            else:
                bpm = 120
                beats_per_bar = 4.0

            # Calculate time per step (in seconds)
            seconds_per_beat = 60.0 / bpm
            seconds_per_step = seconds_per_beat / speed_multiplier

            # Calculate block duration
            block_duration = sublane_block.end_time - sublane_block.start_time

            # Calculate number of steps
            num_steps = int(block_duration / seconds_per_step)

            # Draw beat grid lines (faint brand neutral, matches dimmer)
            grid_pen = QPen(token_qcolor("text_disabled", 150), 1, Qt.PenStyle.DotLine)
            painter.setPen(grid_pen)

            for step in range(1, num_steps):  # Skip first (start) and last (end)
                step_time = sublane_block.start_time + (step * seconds_per_step)
                step_pixel = self.timeline_widget.time_to_pixel(step_time)
                envelope_start_pixel = self.timeline_widget.time_to_pixel(self.block.start_time)

                x = step_pixel - envelope_start_pixel

                # Draw vertical line
                painter.drawLine(
                    int(x),
                    int(y_offset + margin),
                    int(x),
                    int(y_offset + sublane_height - margin)
                )
        except Exception as e:
            # Silently fail if grid cannot be drawn
            pass

    def _draw_resize_handles(self, painter):
        """Draw resize handles on the envelope edges."""
        handle_color = token_qcolor("text", 100)
        painter.setBrush(QBrush(handle_color))
        painter.setPen(Qt.PenStyle.NoPen)

        # Left handle
        painter.drawRect(0, 0, 3, self.height())
        # Right handle
        painter.drawRect(self.width() - 3, 0, 3, self.height())

    def _draw_create_preview(self, painter):
        """Draw preview of block being created."""
        # Band position/height from the shared geometry.
        y_offset, sublane_height = self.sublane_band_rect(self.creating_sublane)

        # Calculate x position and width
        start_pixel = self.timeline_widget.time_to_pixel(self.create_start_time)
        end_pixel = self.timeline_widget.time_to_pixel(self.create_end_time)
        envelope_start_pixel = self.timeline_widget.time_to_pixel(self.block.start_time)

        x_offset = start_pixel - envelope_start_pixel
        width = end_pixel - start_pixel

        # Preview tint from the group data color; the destructive token
        # flags an invalid (overlapping) placement.
        if self.overlap_detected:
            color = token_qcolor("destructive", 150)  # overlap warning
            border_color = token_qcolor("destructive", 220)
        else:
            color = _tinted(self.block_base_color(), 120)
            border_color = token_qcolor("text", 150)

        # Draw preview block
        painter.setBrush(QBrush(color))
        painter.setPen(QPen(border_color, 2, Qt.PenStyle.DashLine))

        margin = 2
        painter.drawRect(
            int(x_offset + margin),
            int(y_offset + margin),
            int(width - 2 * margin),
            int(sublane_height - 2 * margin),
        )

    # ── v1.7 fades, crossfades and overlaps (plan D7) ──────────────────
    #
    # Everything here paints only when a block has a ramp, a crossfade
    # or an overlap, so a show without them renders as before. Values
    # come from the sampler's own rules (utils.sublane_edit wraps
    # utils.timeline_sampling), so the drawing is what plays.

    def _lane_envelopes(self):
        """Every envelope of this block's lane (this one included)."""
        return sublane_edit.lane_envelopes(
            getattr(self.lane_widget, "lane", None), self.block)

    def _local_sublane_blocks(self, sublane_type):
        """The lane-sublane blocks that can interact with this
        envelope's blocks of ``sublane_type``: every block of the
        envelopes overlapping this one in time, in lane order. None for
        sublanes without fades or crossfades (special)."""
        attr = sublane_edit.TYPE_ATTRS.get(sublane_type)
        if attr not in sublane_edit.CROSSFADE_ATTRS:
            return None
        lo, hi = self.block.start_time, self.block.end_time
        envelopes = [env for env in self._lane_envelopes()
                     if env is self.block
                     or (env.start_time < hi and lo < env.end_time)]
        return sublane_edit.sublane_blocks(envelopes, attr)

    def _sublane_x_range(self, sublane_block):
        """(x_min, x_max) of a sublane block in widget pixels."""
        env_px = self.timeline_widget.time_to_pixel(self.block.start_time)
        return (self.timeline_widget.time_to_pixel(sublane_block.start_time) - env_px,
                self.timeline_widget.time_to_pixel(sublane_block.end_time) - env_px)

    def _time_x(self, t: float) -> float:
        """Widget x of an absolute time."""
        return (self.timeline_widget.time_to_pixel(t)
                - self.timeline_widget.time_to_pixel(self.block.start_time))

    def _ramp_top_y(self, sublane_block, sublane_type, y_offset,
                    sublane_height, margin) -> float:
        """Top of the fade triangles: the intensity line on a dimmer
        block (the level the fade reaches), the block top otherwise."""
        top = y_offset + margin
        if sublane_type == "dimmer":
            intensity = getattr(sublane_block, "intensity", 255.0)
            usable = sublane_height - 2 * margin
            top += usable * (1.0 - max(0.0, min(255.0, intensity)) / 255.0)
        return top

    def _draw_ramp_shading(self, painter, sublane_block, sublane_type,
                           local_blocks, x_offset, y_offset, width,
                           sublane_height, margin):
        """Fade triangles (D7): the faded-away part of the block, from
        the bottom corner at the edge to the top at the ramp end, shaded
        darker with a ramp line on the hypotenuse. A crossfade's ramp in
        is the overlap and gets the X instead (_draw_overlap_marks)."""
        r_in, r_out, crossfading, _hidden = sublane_edit.displayed_ramps(
            sublane_block, local_blocks)
        if crossfading:
            r_in = 0.0
        if r_in <= 0 and r_out <= 0:
            return
        left = x_offset + margin
        right = x_offset + width - margin
        bottom = y_offset + sublane_height - margin
        top = self._ramp_top_y(sublane_block, sublane_type, y_offset,
                               sublane_height, margin)
        shade = QBrush(token_qcolor("window", RAMP_SHADE_ALPHA))
        line = QPen(token_qcolor("text", RAMP_LINE_ALPHA))
        line.setWidthF(1.5)
        triangles = []
        if r_in > 0:
            end_x = min(max(self._time_x(sublane_block.start_time + r_in),
                            left), right)
            triangles.append((QPointF(left, bottom), QPointF(left, top),
                              QPointF(end_x, top)))
        if r_out > 0:
            start_x = min(max(self._time_x(sublane_block.end_time - r_out),
                              left), right)
            triangles.append((QPointF(right, bottom), QPointF(right, top),
                              QPointF(start_x, top)))
        for corner, edge_top, ramp_end in triangles:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(shade)
            painter.drawPolygon(QPolygonF([corner, edge_top, ramp_end]))
            painter.setPen(line)
            painter.drawLine(corner, ramp_end)

    def _draw_overlap_marks(self, painter, sublane_type, local_blocks):
        """Overlap marks over one sub-row (D7): a crossfade gets the X
        over a low-alpha accent tint, an overlap no flag covers (a hard
        cut, or an unramped block inside another) a diagonal hatch in
        the destructive colour. Drawn by the widget that owns the upper
        block only, so a cross-envelope overlap is not painted twice."""
        from utils.timeline_sampling import (
            CROSSFADE, crossfade_predecessor, find_overlaps,
            needs_attention,
        )
        if len(local_blocks) < 2:
            return
        overlaps = find_overlaps(local_blocks)
        if not overlaps:
            return
        own = getattr(self.block, sublane_edit.TYPE_ATTRS[sublane_type], [])
        y_offset, sublane_height = self.sublane_band_rect(sublane_type)
        margin = 2
        top = y_offset + margin
        bottom = y_offset + sublane_height - margin
        for overlap in overlaps:
            if not any(b is overlap.upper for b in own):
                continue
            x0 = self._time_x(overlap.start)
            x1 = self._time_x(overlap.end)
            if x1 - x0 < 1:
                continue
            rect = QRect(int(x0), int(top), max(1, int(x1 - x0)),
                         int(bottom - top))
            pred = (crossfade_predecessor(local_blocks, overlap.upper)
                    if overlap.kind == CROSSFADE else None)
            if overlap.kind == CROSSFADE and pred is overlap.lower:
                painter.fillRect(rect, token_qcolor("accent", XFADE_TINT_ALPHA))
                pen = QPen(token_qcolor("accent", XFADE_LINE_ALPHA))
                pen.setWidthF(1.5)
                painter.setPen(pen)
                painter.drawLine(QPointF(x0, top), QPointF(x1, bottom))
                painter.drawLine(QPointF(x0, bottom), QPointF(x1, top))
                continue
            if overlap.kind == CROSSFADE and pred is not None:
                continue        # the X belongs to the real predecessor
            if needs_attention(overlap) or overlap.kind == CROSSFADE:
                # (a faded insert needs none: its triangles show it)
                painter.fillRect(rect, QBrush(
                    token_qcolor("destructive", HARD_CUT_HATCH_ALPHA),
                    Qt.BrushStyle.BDiagPattern))

    def _ramp_handle_rect(self, sublane_block, sublane_type, which,
                          local_blocks=None):
        """The fade handle square of ``which`` ("in"/"out") on a
        dimmer/colour sublane block, or None (other sublanes, a block
        narrower than RAMP_HANDLE_MIN_WIDTH, a crossfade's ramp in, a
        ramp out a crossfade disregards). It sits on the top edge at the
        ramp end and never enters the 8 px edge resize zones."""
        if sublane_type not in ("dimmer", "colour"):
            return None
        x_min, x_max = self._sublane_x_range(sublane_block)
        if x_max - x_min < self.RAMP_HANDLE_MIN_WIDTH:
            return None
        if local_blocks is None:
            local_blocks = self._local_sublane_blocks(sublane_type)
        r_in, r_out, crossfading, out_hidden = sublane_edit.displayed_ramps(
            sublane_block, local_blocks)
        if (which == "in" and crossfading) or (which == "out" and out_hidden):
            return None
        half = self.RAMP_HANDLE_SIZE // 2
        lo = x_min + self.RESIZE_HANDLE_WIDTH + 1 + half
        hi = x_max - self.RESIZE_HANDLE_WIDTH - 1 - half
        if which == "in":
            cx = self._time_x(sublane_block.start_time + r_in)
        else:
            cx = self._time_x(sublane_block.end_time - r_out)
        cx = int(round(min(max(cx, lo), hi)))
        y_offset, _height = self.sublane_band_rect(sublane_type)
        return QRect(cx - half, int(y_offset) + 2,
                     self.RAMP_HANDLE_SIZE, self.RAMP_HANDLE_SIZE)

    def _ramp_handle_at(self, pos):
        """(sublane_type, sublane_block, "in"/"out") of the fade handle
        under ``pos``, or None."""
        for sublane_type, blocks in self._visible_sublane_rows():
            if sublane_type not in ("dimmer", "colour") or not blocks:
                continue
            y_offset, _height = self.sublane_band_rect(sublane_type)
            if not (y_offset <= pos.y() < y_offset + 2 + self.RAMP_HANDLE_SIZE):
                continue
            local = self._local_sublane_blocks(sublane_type)
            for sublane_block in blocks:
                for which in ("in", "out"):
                    rect = self._ramp_handle_rect(sublane_block, sublane_type,
                                                  which, local)
                    if rect is not None and rect.contains(pos):
                        return sublane_type, sublane_block, which
        return None

    def _draw_ramp_handles(self, painter, sublane_block, sublane_type,
                           local_blocks):
        """The fade handle squares of a selected or hovered block."""
        painter.setBrush(QBrush(token_qcolor("accent")))
        painter.setPen(QPen(token_qcolor("window"), 1))
        for which in ("in", "out"):
            rect = self._ramp_handle_rect(sublane_block, sublane_type, which,
                                          local_blocks)
            if rect is not None:
                painter.drawRect(rect.adjusted(0, 0, -1, -1))

    def _get_colour_block_color(self, colour_block):
        """Get display color for colour block based on its RGBW values.

        Args:
            colour_block: The ColourBlock instance to get color from

        Returns:
            QColor for display
        """
        if not colour_block:
            return self.block_base_color()  # No content: read in base color

        # Blend white channel into RGB for display (same as preview logic)
        r, g, b = blend_white_channel(
            colour_block.red, colour_block.green, colour_block.blue,
            getattr(colour_block, 'white', 0))

        # Use blended RGB values if any color is present
        if r > 0 or g > 0 or b > 0:
            return QColor(r, g, b)

        # No color set: read in the block's base data color, not an
        # arbitrary hue
        return self.block_base_color()

    def _get_sublane_row_at_y(self, y_pos):
        """Detect which sublane row a Y position is in.

        Args:
            y_pos: Y coordinate relative to widget

        Returns:
            Sublane type string ("dimmer", "colour", "movement", "special") or None
        """
        # Check each sublane row based on capabilities
        sublane_types = []
        # Show dimmer sublane if has dimmer OR colour (dimmer controls RGB for no-dimmer fixtures)
        if self.lane_widget.capabilities.has_dimmer or self.lane_widget.capabilities.has_colour:
            sublane_types.append("dimmer")
        if self.lane_widget.capabilities.has_colour:
            sublane_types.append("colour")
        if self.lane_widget.capabilities.has_movement:
            sublane_types.append("movement")
        if self.lane_widget.capabilities.has_special:
            sublane_types.append("special")

        # Band bounds from the shared geometry: rows start below the
        # strip zone, so a y inside the strip hits no sublane row.
        _strip, bands = self.band_geometry()
        for i, sublane_type in enumerate(sublane_types):
            y_min, band_h = bands[min(i, len(bands) - 1)]
            if y_min <= y_pos < y_min + band_h:
                return sublane_type

        return None

    def _get_sublane_block_at_pos(self, pos):
        """Detect which sublane block (if any) contains the given position.

        Args:
            pos: QPoint position relative to widget

        Returns:
            Tuple of (sublane_type, sublane_block) or (None, None)
        """
        # Build list of sublane types based on fixture capabilities
        # This must match the rendering logic exactly
        sublane_block_lists = []
        caps = self.lane_widget.capabilities

        # Show dimmer sublane if has dimmer OR colour (dimmer controls RGB for no-dimmer fixtures)
        if caps.has_dimmer or caps.has_colour:
            sublane_block_lists.append(("dimmer", self.block.dimmer_blocks))
        if caps.has_colour:
            sublane_block_lists.append(("colour", self.block.colour_blocks))
        if caps.has_movement:
            sublane_block_lists.append(("movement", self.block.movement_blocks))
        if caps.has_special:
            sublane_block_lists.append(("special", self.block.special_blocks))

        for sublane_type, sublane_blocks in sublane_block_lists:
            # Band bounds for this sublane row (shared geometry, below
            # the strip zone)
            y_min, band_h = self.sublane_band_rect(sublane_type)
            y_max = y_min + band_h

            # Check if Y position is in this sublane row
            if not (y_min <= pos.y() <= y_max):
                continue

            # Two-pass hit test: first try strict bounds (cheaper, preferred when
            # multiple narrow blocks sit close together), then fall back to a
            # buffered test so tiny blocks below the buffer width remain clickable.
            strict_match = None
            buffered_match = None
            for sublane_block in sublane_blocks:
                # Calculate x bounds relative to envelope
                block_start_pixel = self.timeline_widget.time_to_pixel(sublane_block.start_time)
                block_end_pixel = self.timeline_widget.time_to_pixel(sublane_block.end_time)
                envelope_start_pixel = self.timeline_widget.time_to_pixel(self.block.start_time)

                x_min = block_start_pixel - envelope_start_pixel
                x_max = block_end_pixel - envelope_start_pixel

                if x_min <= pos.x() <= x_max:
                    strict_match = (sublane_type, sublane_block)
                    break

                if (x_min - self.SUBLANE_HIT_BUFFER) <= pos.x() <= (x_max + self.SUBLANE_HIT_BUFFER):
                    if buffered_match is None:
                        buffered_match = (sublane_type, sublane_block)

            if strict_match is not None:
                return strict_match
            if buffered_match is not None:
                return buffered_match

        return (None, None)

    def _is_on_intensity_handle(self, pos, sublane_type, sublane_block):
        """Check if position is on the intensity handle of a dimmer block.

        Args:
            pos: QPoint position relative to widget
            sublane_type: Type of sublane
            sublane_block: The sublane block object

        Returns:
            True if on intensity handle, False otherwise
        """
        if sublane_type != "dimmer":
            return False

        try:
            margin = 2

            # Band position/height from the shared geometry
            y_offset, sublane_height = self.sublane_band_rect(sublane_type)

            # Calculate handle Y position
            intensity = getattr(sublane_block, 'intensity', 255.0)
            usable_height = sublane_height - 2 * margin
            intensity_ratio = intensity / 255.0
            handle_y_offset = y_offset + margin + (usable_height * (1.0 - intensity_ratio))

            # Check if Y position is near the handle (within 8 pixels)
            handle_tolerance = 8
            if abs(pos.y() - handle_y_offset) <= handle_tolerance:
                # Also check X position is within block bounds
                block_start_pixel = self.timeline_widget.time_to_pixel(sublane_block.start_time)
                block_end_pixel = self.timeline_widget.time_to_pixel(sublane_block.end_time)
                envelope_start_pixel = self.timeline_widget.time_to_pixel(self.block.start_time)

                x_min = block_start_pixel - envelope_start_pixel
                x_max = block_end_pixel - envelope_start_pixel

                if x_min <= pos.x() <= x_max:
                    return True

        except Exception:
            pass

        return False

    def _is_on_sublane_block_edge(self, pos, sublane_type, sublane_block):
        """Check if position is on the left or right edge of a sublane block.

        Args:
            pos: QPoint position relative to widget
            sublane_type: Type of sublane ("dimmer", "colour", etc.)
            sublane_block: The sublane block object

        Returns:
            'left', 'right', or None
        """
        # Calculate x bounds relative to envelope
        block_start_pixel = self.timeline_widget.time_to_pixel(sublane_block.start_time)
        block_end_pixel = self.timeline_widget.time_to_pixel(sublane_block.end_time)
        envelope_start_pixel = self.timeline_widget.time_to_pixel(self.block.start_time)

        x_min = block_start_pixel - envelope_start_pixel
        x_max = block_end_pixel - envelope_start_pixel

        # Check edges (8 pixel handle width)
        if abs(pos.x() - x_min) <= self.RESIZE_HANDLE_WIDTH:
            return 'left'
        elif abs(pos.x() - x_max) <= self.RESIZE_HANDLE_WIDTH:
            return 'right'

        return None

    def mousePressEvent(self, event: QMouseEvent):
        """Handle mouse press for dragging/resizing envelope or sublane blocks."""
        if event.button() == Qt.MouseButton.RightButton:
            if self._locked():
                # No marquee pickup (its only action is bulk delete); a
                # plain right-click still reaches contextMenuEvent,
                # whose mutating items are disabled when locked.
                return
            # Track press position. If the user drags, mouseMoveEvent activates
            # a marquee for sublane blocks. A plain right-click (no drag) falls
            # through to the existing contextMenuEvent.
            self._sublane_marquee_pending = True
            self._sublane_marquee_start = event.pos()
            self._sublane_marquee_current = event.pos()
            return

        if event.button() == Qt.MouseButton.LeftButton:
            pos = event.pos()

            # Check if Shift is held for copy operation
            shift_held = event.modifiers() & Qt.KeyboardModifier.ShiftModifier

            # Hit priority (v1.7, plan D7): header strip (envelope move,
            # trim/stretch) > sublane edge resize > fade handle >
            # intensity line > sublane body.
            sublane_type, sublane_block = self._get_sublane_block_at_pos(pos)

            if self._locked():
                # LOCKED: selection only. No drag flag is ever picked
                # up, so the whole mutation family rooted here (move,
                # resize, drag-to-create, intensity drag, shift-copy)
                # is unreachable while copy/save-as-riff keep working.
                self.selected_sublane_type = sublane_type
                self.selected_sublane_block = sublane_block
                self._make_sublane_selection_exclusive()
                self.update()
                # A click only selects, which is allowed. A drag is a try
                # to edit: mouseMoveEvent answers it.
                self._locked_press = pos
                return
            # Header zone (top area): drags or trims the entire envelope
            if pos.y() < self.HEADER_HEIGHT:
                # Deselect any sublane block
                self.selected_sublane_type = None
                self.selected_sublane_block = None
                self.update()

                # The header's edges trim (Alt: stretch) the effect, the
                # rest of the header moves it.
                edge = self._envelope_edge_at(pos)
                if edge == "left":
                    self.resizing_left = True
                elif edge == "right":
                    self.resizing_right = True
                else:
                    self.dragging = True
                    if shift_held:
                        self.shift_drag_copying = True

                self.drag_start_pos = event.globalPosition().toPoint()
                self.drag_start_time = self.block.start_time
                self.drag_start_duration = self.block.end_time - self.block.start_time
                self._envelope_drag_state = (
                    EnvelopeState.capture(self.block) if edge else None)
                self._begin_overlap_watch()
                return

            # Below header: sublane edge resize wins over the fade
            # handles (they never enter the 8 px zones anyway), the fade
            # handles over the intensity line, the line over the body.
            on_edge = (sublane_block is not None and
                       self._is_on_sublane_block_edge(pos, sublane_type,
                                                      sublane_block))
            ramp_hit = None if on_edge else self._ramp_handle_at(pos)
            if ramp_hit is not None:
                ramp_type, ramp_block, which = ramp_hit
                self.selected_sublane_type = ramp_type
                self.selected_sublane_block = ramp_block
                self._make_sublane_selection_exclusive()
                self.dragging_ramp = (ramp_block, which)
                self._begin_sublane_edit(
                    QCoreApplication.translate("LightBlockWidget", "Adjust Fade In")
                    if which == "in" else
                    QCoreApplication.translate("LightBlockWidget", "Adjust Fade Out"))
                self.drag_start_pos = event.globalPosition().toPoint()
                self.update()
                return
            if (sublane_block is not None and not on_edge
                    and self._is_on_intensity_handle(pos, sublane_type,
                                                     sublane_block)):
                # Clicking on intensity handle - start intensity drag
                self.selected_sublane_type = sublane_type
                self.selected_sublane_block = sublane_block
                self._make_sublane_selection_exclusive()
                self.dragging_intensity_handle = sublane_block
                self._intensity_drag_before = sublane_block.intensity
                self.drag_start_pos = event.globalPosition().toPoint()
                self.update()
                return

            if sublane_block is not None:
                # Clicked on a sublane block - select it.
                self.clicked_sublane_type = sublane_type
                self.selected_sublane_type = sublane_type
                self.selected_sublane_block = sublane_block  # Store block reference
                self._make_sublane_selection_exclusive()
                self.update()  # Trigger repaint to show selection

                # Store initial sublane times for resizing
                self.drag_start_sublane_start = sublane_block.start_time
                self.drag_start_sublane_end = sublane_block.end_time

                # Check if clicking on edge for resizing
                # (intensity handle is already checked at the top of this function)
                if on_edge:
                    # Start resizing sublane block.
                    self.resizing_sublane = sublane_block
                    self.resizing_sublane_edge = on_edge
                    self._begin_sublane_edit(QCoreApplication.translate(
                        "LightBlockWidget", "Resize Sublane Block"))
                else:
                    # Clicked on sublane block body - enable dragging.
                    self.dragging_sublane = sublane_block
                    self._begin_sublane_edit(QCoreApplication.translate(
                        "LightBlockWidget", "Move Sublane Block"))

            else:
                # Clicked on envelope background - deselect any sublane
                self.selected_sublane_type = None
                self.selected_sublane_block = None
                self.update()  # Trigger repaint

                # Check if clicking within a sublane row (for drag-to-create)
                sublane_row = self._get_sublane_row_at_y(pos.y())

                if sublane_row:
                    # Clicking in a sublane row - start drag-to-create
                    self.creating_sublane = sublane_row
                    # Convert click position to time
                    click_time = self.pixel_to_time(pos.x())
                    if self.snap_to_grid:
                        click_time = self.timeline_widget.find_nearest_beat_time(click_time)
                    self.create_start_time = click_time
                    self.create_end_time = click_time  # Will be updated in mouseMoveEvent
                else:
                    # Not in a sublane row: move the effect (the envelope
                    # edges live in the header, _envelope_edge_at).
                    self.dragging = True
                    self._begin_overlap_watch()
                    # Check if shift is held for copy operation
                    if shift_held:
                        self.shift_drag_copying = True

            self.drag_start_pos = event.globalPosition().toPoint()
            self.drag_start_time = self.block.start_time
            self.drag_start_duration = self.block.end_time - self.block.start_time

    def mouseMoveEvent(self, event: QMouseEvent):
        """Handle mouse move for dragging/resizing."""
        if self._locked_press is not None \
                and event.buttons() & Qt.MouseButton.LeftButton:
            if (event.pos() - self._locked_press).manhattanLength() \
                    >= QApplication.startDragDistance():
                self._locked_press = None
                flash_locked(self)
            return

        # Right-button drag: start or continue the sublane marquee.
        if (self._sublane_marquee_pending or self._sublane_marquee_active) and \
                (event.buttons() & Qt.MouseButton.RightButton):
            pos = event.pos()
            if self._sublane_marquee_pending:
                if (pos - self._sublane_marquee_start).manhattanLength() >= self.MARQUEE_DRAG_THRESHOLD:
                    self._sublane_marquee_pending = False
                    self._sublane_marquee_active = True
            if self._sublane_marquee_active:
                self._sublane_marquee_current = pos
                self.update()
            return

        if not (self.dragging or self.resizing_left or self.resizing_right or self.resizing_sublane or self.dragging_sublane or self.creating_sublane or self.dragging_intensity_handle or self.dragging_ramp):
            # Update cursor based on position (same priority as the
            # press: header > edge resize > fade handle > intensity)
            pos = event.pos()

            sublane_type, sublane_block = self._get_sublane_block_at_pos(pos)
            ramp_hit = self._ramp_handle_at(pos) if pos.y() >= self.HEADER_HEIGHT else None
            self._set_hover_sublane_block(
                ramp_hit[1] if ramp_hit is not None else sublane_block)

            # Check if hovering over header zone (drag handle for entire effect)
            if pos.y() < self.HEADER_HEIGHT:
                if self._envelope_edge_at(pos):
                    self.setCursor(Qt.CursorShape.SizeHorCursor)
                else:
                    self.setCursor(Qt.CursorShape.SizeAllCursor)
                return

            # Check if hovering over a sublane block
            if sublane_block:
                # Check if hovering over edge
                edge = self._is_on_sublane_block_edge(pos, sublane_type, sublane_block)
                if edge:
                    # On sublane edge - show resize cursor
                    self.setCursor(Qt.CursorShape.SizeHorCursor)
                    return
            if ramp_hit is not None:
                self.setCursor(Qt.CursorShape.SizeHorCursor)
                return
            if sublane_block and self._is_on_intensity_handle(pos, sublane_type, sublane_block):
                # On intensity handle - show vertical resize cursor
                self.setCursor(Qt.CursorShape.SizeVerCursor)
                return

            # Envelope edges (header only, where the press honours them)
            if self._envelope_edge_at(pos):
                self.setCursor(Qt.CursorShape.SizeHorCursor)
            else:
                self.setCursor(Qt.CursorShape.PointingHandCursor)
            return

        current_pos = event.globalPosition().toPoint()
        delta_pixels = current_pos.x() - self.drag_start_pos.x()
        delta_time = delta_pixels / self.timeline_widget.pixels_per_second

        if self.dragging:
            # Move the block
            new_time = max(0.0, self.drag_start_time + delta_time)

            if self.snap_to_grid:
                new_time = self.timeline_widget.find_nearest_beat_time(new_time)

            # Calculate actual delta to apply to sublane blocks
            actual_delta = new_time - self.block.start_time

            # Move entire effect (envelope + all sublane blocks) by the
            # same delta, as one step for the playback thread.
            with self._editing():
                if actual_delta != 0:
                    # Move envelope
                    self.block.end_time += actual_delta

                    # Move all sublane blocks
                    for sublane_block in self.block.dimmer_blocks:
                        sublane_block.start_time += actual_delta
                        sublane_block.end_time += actual_delta
                    for sublane_block in self.block.colour_blocks:
                        sublane_block.start_time += actual_delta
                        sublane_block.end_time += actual_delta
                    for sublane_block in self.block.movement_blocks:
                        sublane_block.start_time += actual_delta
                        sublane_block.end_time += actual_delta
                    for sublane_block in self.block.special_blocks:
                        sublane_block.start_time += actual_delta
                        sublane_block.end_time += actual_delta

                self.block.start_time = new_time
            self.update_position()
            self.position_changed.emit(self, new_time)

        elif (self.resizing_left or self.resizing_right) and \
                getattr(self, "_envelope_drag_state", None) is not None:
            # Envelope edge: plain drag TRIMS the sublane blocks at the
            # edge, Alt-drag STRETCHES them around the opposite edge;
            # both snap to any beat (decision 2026-10-13).
            state = self._envelope_drag_state
            edge = "left" if self.resizing_left else "right"
            origin = state.start if edge == "left" else state.end
            new_time = origin + delta_time
            if self.snap_to_grid:
                new_time = self.timeline_widget.find_nearest_beat_time(new_time)
            stretch = bool(event.modifiers() & Qt.KeyboardModifier.AltModifier)
            with self._editing():
                envelope_edit.apply(self.block, state, edge, new_time, stretch)
            self._envelope_drag_stretch = stretch
            self.update_position()
            self.update()

        elif self.resizing_sublane:
            # Resize sublane block.
            sublane_block = self.resizing_sublane

            if self.resizing_sublane_edge == 'left':
                # Resize from left edge (changes start time)
                new_start = self.drag_start_sublane_start + delta_time

                if self.snap_to_grid:
                    new_start = self.timeline_widget.find_nearest_beat_time(new_start)

                # Don't allow shrinking below minimum duration
                if new_start >= 0 and (self.drag_start_sublane_end - new_start) >= 0.1:
                    with self._editing():
                        sublane_block.start_time = new_start
                        # Update envelope bounds
                        self.block.update_envelope_bounds()
                    self._mark_hand_edit()
                    self.update_position()
                    self.update()  # Redraw

            elif self.resizing_sublane_edge == 'right':
                # Resize from right edge (changes end time)
                new_end = self.drag_start_sublane_end + delta_time

                if self.snap_to_grid:
                    new_end = self.timeline_widget.find_nearest_beat_time(new_end)

                # Don't allow shrinking below minimum duration
                if (new_end - self.drag_start_sublane_start) >= 0.1:
                    with self._editing():
                        sublane_block.end_time = new_end
                        # Update envelope bounds
                        self.block.update_envelope_bounds()
                    self._mark_hand_edit()
                    self.update_position()
                    self.update()  # Redraw

        elif self.dragging_sublane:
            # Drag sublane block.
            sublane_block = self.dragging_sublane

            # Calculate new start time
            new_start = self.drag_start_sublane_start + delta_time

            if self.snap_to_grid:
                new_start = self.timeline_widget.find_nearest_beat_time(new_start)

            # Calculate duration and new end time
            duration = self.drag_start_sublane_end - self.drag_start_sublane_start
            new_end = new_start + duration

            # Don't allow negative start time
            if new_start >= 0:
                with self._editing():
                    sublane_block.start_time = new_start
                    sublane_block.end_time = new_end
                    # Update envelope bounds
                    self.block.update_envelope_bounds()
                self._mark_hand_edit()
                self.update_position()
                self.update()  # Redraw

        elif self.dragging_ramp:
            # Fade handle: the ramp END follows the pointer (snapped to
            # the beat grid), clamped to the block (plan D1, D3).
            sublane_block, which = self.dragging_ramp
            t = self.pixel_to_time(event.pos().x())
            if self.snap_to_grid:
                t = self.timeline_widget.find_nearest_beat_time(t)
            seconds = (t - sublane_block.start_time if which == "in"
                       else sublane_block.end_time - t)
            with self._editing():
                sublane_edit.set_ramp(sublane_block, which, seconds)
            self.update()

        elif self.creating_sublane:
            # Update end time for block being created
            pos = event.pos()
            current_time = self.pixel_to_time(pos.x())

            if self.snap_to_grid:
                current_time = self.timeline_widget.find_nearest_beat_time(current_time)

            self.create_end_time = max(current_time, self.create_start_time + 0.1)  # Minimum duration

            # Special blocks refuse overlaps; dimmer, colour and (since
            # v1.7) movement blocks crossfade over each other instead.
            if self.creating_sublane == "special":
                self.overlap_detected = self._check_overlap(
                    self.creating_sublane,
                    self.create_start_time,
                    self.create_end_time
                )
            else:
                self.overlap_detected = False

            self.update()  # Redraw to show preview

        elif self.dragging_intensity_handle:
            # Drag intensity handle vertically
            pos = event.pos()

            # Get sublane info
            sublane_type = "dimmer"  # Intensity handle only for dimmer blocks
            margin = 2

            # Band position/height from the shared geometry (below the
            # strip zone), matching _is_on_intensity_handle and the
            # painted handle exactly
            y_offset, sublane_height = self.sublane_band_rect(sublane_type)

            # Calculate new intensity from Y position
            usable_height = sublane_height - 2 * margin
            # Y position relative to sublane top
            y_in_sublane = pos.y() - (y_offset + margin)

            # Clamp to usable height
            y_in_sublane = max(0, min(y_in_sublane, usable_height))

            # Convert to intensity (inverted: top=255, bottom=0)
            intensity_ratio = 1.0 - (y_in_sublane / usable_height)
            new_intensity = intensity_ratio * 255.0

            # Clamp intensity
            new_intensity = max(0.0, min(255.0, new_intensity))

            # Update intensity
            with self._editing():
                self.dragging_intensity_handle.intensity = new_intensity

            # Mark block as modified
            self._mark_hand_edit()

            # Redraw to update handle position and label
            self.update()

    def _check_overlap(self, sublane_type, start_time, end_time, exclude_block=None):
        """Check if a time range would overlap with existing blocks in a sublane.

        Args:
            sublane_type: Type of sublane to check
            start_time: Proposed start time
            end_time: Proposed end time
            exclude_block: Block to exclude from overlap check (when resizing/moving existing block)

        Returns:
            True if overlap detected, False otherwise
        """
        # Get the list of blocks for this sublane type
        if sublane_type == "dimmer":
            blocks = self.block.dimmer_blocks
        elif sublane_type == "colour":
            blocks = self.block.colour_blocks
        elif sublane_type == "movement":
            blocks = self.block.movement_blocks
        elif sublane_type == "special":
            blocks = self.block.special_blocks
        else:
            return False

        # Check for overlaps with existing blocks
        for existing_block in blocks:
            if existing_block is exclude_block:
                continue  # Skip the block we're currently editing

            # Two ranges overlap if: start1 < end2 AND start2 < end1
            if start_time < existing_block.end_time and existing_block.start_time < end_time:
                return True  # Overlap detected

        return False

    def _create_sublane_block(self, sublane_type, start_time, end_time):
        """Create a new sublane block of the specified type.

        Args:
            sublane_type: Type of sublane ("dimmer", "colour", "movement", "special")
            start_time: Start time for the block
            end_time: End time for the block
        """
        if self._locked():
            flash_locked(self)
            return
        from config.models import DimmerBlock, ColourBlock, MovementBlock, SpecialBlock

        # Reject mouse-slip-tiny blocks that would be near-impossible to grab afterward.
        if (end_time - start_time) < self.MIN_SUBLANE_BLOCK_DURATION:
            return

        # Special blocks refuse overlaps (no crossfade, plan D3); the
        # other sublanes crossfade, flagged automatically below.
        if sublane_type == "special":
            if self._check_overlap(sublane_type, start_time, end_time):
                logger.warning(f"Cannot create {sublane_type} block - overlaps with existing block")
                return  # Abort creation

        envelopes = self._lane_envelopes()
        kinds_before = sublane_edit.overlap_kinds(envelopes)

        # Build the appropriate sublane block first.
        if sublane_type == "dimmer":
            new_block = DimmerBlock(
                start_time=start_time,
                end_time=end_time,
                intensity=255.0
            )
        elif sublane_type == "colour":
            new_block = ColourBlock(
                start_time=start_time,
                end_time=end_time,
                color_mode="RGB",
                red=255.0,
                green=255.0,
                blue=255.0,
                # A plain colour does nothing on lamps without one
                look="wave" if getattr(self.lane_widget, "looks_only",
                                       False) else ""
            )
        elif sublane_type == "movement":
            new_block = MovementBlock(
                start_time=start_time,
                end_time=end_time,
                pan=127.5,
                tilt=127.5
            )
        elif sublane_type == "special":
            new_block = SpecialBlock(
                start_time=start_time,
                end_time=end_time
            )
        else:
            return
        attr = sublane_edit.TYPE_ATTRS[sublane_type]

        # Append, re-derive the envelope bounds and flag the crossfade a
        # new block over an earlier one makes (plan D4) as ONE change for
        # the playback thread, then ONE undo step for all of it.
        bounds_before = (self.block.start_time, self.block.end_time)
        with self._editing():
            getattr(self.block, attr).append(new_block)
            self.block.update_envelope_bounds()
            flags = sublane_edit.flag_changes(envelopes, kinds_before)
        bounds_after = (self.block.start_time, self.block.end_time)
        stack = self._undo_stack()
        if stack is not None:
            from .undo_commands import AddSublaneBlockCommand
            stack.push(AddSublaneBlockCommand(
                self.lane_widget, self.block, attr, new_block,
                bounds_before, bounds_after, flags,
                QCoreApplication.translate("LightBlockWidget",
                                           "Add Sublane Block")))
        self._mark_hand_edit()
        if flags:
            self._repaint_all_block_widgets()
        self.update_position()
        self.update()
        self.block_edited.emit()

    def mouseReleaseEvent(self, event: QMouseEvent):
        """Handle mouse release to stop dragging/resizing."""
        self._locked_press = None
        if event.button() == Qt.MouseButton.RightButton:
            if self._sublane_marquee_active:
                # Drag-marquee was active. Find sublane blocks inside the rect
                # and offer a bulk-delete menu. Suppress the native context menu
                # that would otherwise fire on right-button release.
                rect = self._compute_sublane_marquee_rect()
                hits = self._sublane_blocks_in_rect(rect)
                self._sublane_marquee_active = False
                self._suppress_next_context_menu = True
                self.update()  # Clear the marquee rendering
                self._show_sublane_marquee_menu(event.globalPosition().toPoint(), hits)
                return
            # No drag — clear pending state and let contextMenuEvent fire.
            self._sublane_marquee_pending = False
            return

        if event.button() == Qt.MouseButton.LeftButton:
            # Handle shift+drag copy completion
            if self.shift_drag_copying and self.dragging:
                # Create a copy of the effect at the new position. A click
                # is no drag: the copy would hide the original.
                new_start_time = self.block.start_time  # Current position after drag
                travel = abs(event.globalPosition().toPoint().x()
                             - self.drag_start_pos.x())
                dragged = (travel >= self.DRAG_COPY_THRESHOLD
                           and new_start_time != self.drag_start_time)
                with self._editing():
                    # Reset original block to its starting position
                    self.block.start_time = self.drag_start_time
                    self.block.end_time = self.drag_start_time + self.drag_start_duration
                    # Update sublane blocks back to original times
                    self._restore_sublane_times(new_start_time)
                self.update_position()

                # Create copy at new position via lane widget
                if dragged and hasattr(self.lane_widget, 'paste_effect_at_time'):
                    from .effect_clipboard import copy_effect
                    copy_effect(self.block, self.lane_widget)
                    self.lane_widget.paste_effect_at_time(new_start_time)

                self.shift_drag_copying = False

            # Handle drag-to-create completion
            if self.creating_sublane and self.create_start_time is not None and self.create_end_time is not None:
                # Only create if no overlap (overlap_detected flag is set during mouseMoveEvent)
                if not self.overlap_detected:
                    # Create the new sublane block
                    self._create_sublane_block(self.creating_sublane, self.create_start_time, self.create_end_time)
                # Clear creation state
                self.creating_sublane = None
                self.create_start_time = None
                self.create_end_time = None
                self.overlap_detected = False
                self.update()

            # One undo command per COMPLETED envelope drag (the live
            # drag already mutated the block per pixel, so the command
            # is pushed already-applied). Also emits block_edited -
            # moves/resizes previously never triggered auto-save.
            self._push_envelope_drag_undo()
            # Same for a sublane move/resize or a fade handle drag (v1.7)
            self._finish_sublane_edit()
            self._finish_intensity_drag()
            self._overlap_kinds_before = None

            self.dragging = False
            self.resizing_left = False
            self.resizing_right = False
            self._envelope_drag_state = None
            self._envelope_drag_stretch = False
            self.drag_start_pos = None

            # Clear sublane interaction state
            self.clicked_sublane_type = None
            self.resizing_sublane = None
            self.resizing_sublane_edge = None
            self.dragging_sublane = None
            self.dragging_intensity_handle = None
            self.dragging_ramp = None
            # Note: We keep self.selected_sublane_block so the selection persists after release

    def _push_envelope_drag_undo(self):
        """Push ONE Move/Resize command for a completed envelope drag.

        Called from mouseReleaseEvent while the drag flags are still
        set. The drag mutated the block live, so commands are pushed
        already-applied (a Move's first redo must not shift the sublane
        blocks a second time). A click without movement pushes nothing.
        """
        if self.drag_start_time is None or self.drag_start_duration is None:
            return
        moved = self.dragging and not self.shift_drag_copying
        resized = self.resizing_left or self.resizing_right
        if not (moved or resized):
            return
        if resized:
            self._push_envelope_edge_undo()
            return
        old_start = self.drag_start_time
        old_end = self.drag_start_time + self.drag_start_duration
        new_start, new_end = self.block.start_time, self.block.end_time
        if abs(new_start - old_start) < 1e-9 and abs(new_end - old_end) < 1e-9:
            return
        stack = self._undo_stack()
        flags = self._flag_new_overlaps()
        if stack is not None:
            from .undo_commands import MoveBlockCommand, ResizeBlockCommand
            if moved:
                command = MoveBlockCommand(
                    self.lane_widget, self.block, old_start, old_end,
                    new_start, new_end, already_applied=True)
            else:
                # ResizeBlockCommand.redo sets absolute times, so the
                # push-time redo is a harmless re-set of current values.
                command = ResizeBlockCommand(
                    self.lane_widget, self.block, old_start, old_end,
                    new_start, new_end)
            self._push_with_flags(stack, command, flags)
        # Envelope moves/resizes are hand edits too: flip morphed
        # provenance at the drag's single finalize point. They do NOT
        # set block.modified - that flag means "content diverged from
        # the riff source" and a move keeps content intact.
        self._flip_morph_provenance()
        self.block_edited.emit()

    # ── v1.7 sublane edit undo and the automatic crossfade flag ────────

    def _editing(self):
        """The edit lock, with the lane this block is on."""
        return TIMELINE_EDIT_LOCK.of(getattr(self.lane_widget, "lane", None))

    def _undo_stack(self):
        if hasattr(self.lane_widget, "_get_undo_stack"):
            return self.lane_widget._get_undo_stack()
        return None

    def _begin_overlap_watch(self):
        """Remember the lane's overlaps when a drag starts, so its
        release can flag the overlaps the drag created (plan D4)."""
        self._overlap_kinds_before = sublane_edit.overlap_kinds(
            self._lane_envelopes())

    def _begin_sublane_edit(self, label: str):
        """A sublane move/resize or fade drag starts: snapshot the lane
        for its one undo step."""
        envelopes = self._lane_envelopes()
        self._sublane_edit_before = sublane_edit.capture(envelopes)
        self._overlap_kinds_before = sublane_edit.overlap_kinds(envelopes)
        self._sublane_edit_label = label

    def _flag_new_overlaps(self):
        """Set the crossfade flag on the overlaps the drag in progress
        created; returns them as flag-only undo entries."""
        before = self._overlap_kinds_before
        if before is None:
            return []
        with self._editing():
            changes = sublane_edit.flag_changes(self._lane_envelopes(), before)
        if changes:
            self._repaint_all_block_widgets()
        return changes

    def _push_with_flags(self, stack, command, flags):
        """Push ``command``; with flags set by the same edit, both go in
        ONE undo step (a macro), so undo clears the flag with the move."""
        if not flags:
            stack.push(command)
            return
        from .undo_commands import SublaneEditCommand
        stack.beginMacro(command.text())
        stack.push(command)
        stack.push(SublaneEditCommand(self.lane_widget, flags,
                                      command.text()))
        stack.endMacro()

    def _finish_sublane_edit(self):
        """Finish a sublane move/resize or fade drag: flag the overlaps
        it created, then ONE already-applied SublaneEditCommand for
        everything it changed (nothing when nothing changed), the
        hand-edit marks and block_edited."""
        before = self._sublane_edit_before
        label = self._sublane_edit_label
        self._sublane_edit_before = None
        self._sublane_edit_label = None
        if before is None:
            return
        envelopes = self._lane_envelopes()
        kinds_before = self._overlap_kinds_before or {}
        with self._editing():
            flagged = sublane_edit.flag_new_overlaps(envelopes, kinds_before)
        changes = sublane_edit.diff(before, sublane_edit.capture(envelopes))
        if not changes:
            return
        stack = self._undo_stack()
        if stack is not None:
            from .undo_commands import SublaneEditCommand
            stack.push(SublaneEditCommand(self.lane_widget, changes, label))
        self._mark_hand_edit()
        if flagged:
            self._repaint_all_block_widgets()
        self.block_edited.emit()

    def _finish_intensity_drag(self):
        """Finish an intensity drag: ONE already-applied
        SublaneEditCommand for the intensity it changed (nothing when the
        drag ended where it started) and block_edited."""
        block = self.dragging_intensity_handle
        before = getattr(self, "_intensity_drag_before", None)
        self._intensity_drag_before = None
        if block is None or before is None or block.intensity == before:
            return
        stack = self._undo_stack()
        if stack is not None:
            from .undo_commands import SublaneEditCommand
            stack.push(SublaneEditCommand(
                self.lane_widget,
                [sublane_edit.SublaneChange(block, self.block,
                                            {"intensity": before},
                                            {"intensity": block.intensity})],
                QCoreApplication.translate("LightBlockWidget",
                                           "Adjust Intensity")))
        self.block_edited.emit()

    def _set_hover_sublane_block(self, sublane_block):
        if sublane_block is not self._hover_sublane_block:
            self._hover_sublane_block = sublane_block
            self.update()

    def leaveEvent(self, event):
        self._set_hover_sublane_block(None)
        super().leaveEvent(event)

    def crossfade_targets(self, sublane_type, sublane_block):
        """The later blocks of the head overlaps ``sublane_block`` takes
        part in (what Crossfade / Hard cut act on), [] for none."""
        attr = sublane_edit.TYPE_ATTRS.get(sublane_type)
        if attr not in sublane_edit.CROSSFADE_ATTRS:
            return []
        return sublane_edit.head_overlap_partners(
            self._lane_envelopes(), attr, sublane_block)

    def set_crossfade(self, targets, enabled: bool) -> bool:
        """Convert the overlaps of ``targets`` to crossfades (True) or
        hard cuts (False) in one undo step. Locked songs refuse."""
        if self._locked():
            flash_locked(self)
            return False
        envelopes = self._lane_envelopes()
        changes = []
        with self._editing():
            for block in targets:
                if bool(getattr(block, "crossfade", False)) == enabled:
                    continue
                changes.append(sublane_edit.SublaneChange(
                    block, sublane_edit.owning_envelope(envelopes, block),
                    {"crossfade": not enabled}, {"crossfade": enabled}))
                block.crossfade = enabled
        if not changes:
            return False
        stack = self._undo_stack()
        if stack is not None:
            from .undo_commands import SublaneEditCommand
            label = (QCoreApplication.translate("LightBlockWidget", "Crossfade")
                     if enabled else
                     QCoreApplication.translate("LightBlockWidget", "Hard Cut"))
            stack.push(SublaneEditCommand(self.lane_widget, changes, label))
        self._mark_hand_edit()
        self._repaint_all_block_widgets()
        self.block_edited.emit()
        return True

    def _envelope_edge_at(self, pos):
        """"left" / "right" when ``pos`` is on an envelope edge handle,
        else None. The handles sit at the ends of the header strip (below
        it, a click belongs to the sublane rows), and a block too narrow
        for two handles plus a grab area has none: it only moves."""
        if pos.y() >= self.HEADER_HEIGHT:
            return None
        if self.width() < 3 * self.RESIZE_HANDLE_WIDTH:
            return None
        if pos.x() <= self.RESIZE_HANDLE_WIDTH:
            return "left"
        if pos.x() >= self.width() - self.RESIZE_HANDLE_WIDTH:
            return "right"
        return None

    def _push_envelope_edge_undo(self):
        """Finish an envelope-edge trim/stretch: ONE already-applied
        EnvelopeEditCommand, the hand-edit marks (the sublane content
        changed), block_edited. An edge drag that changed nothing pushes
        nothing."""
        before = getattr(self, "_envelope_drag_state", None)
        if before is None:
            return
        after = EnvelopeState.capture(self.block)
        if after == before:
            return
        stack = self._undo_stack()
        flags = self._flag_new_overlaps()
        if stack is not None:
            from .undo_commands import EnvelopeEditCommand
            if getattr(self, "_envelope_drag_stretch", False):
                label = QCoreApplication.translate("LightBlockWidget", "Stretch Block")
            else:
                label = QCoreApplication.translate("LightBlockWidget", "Trim Block")
            self._push_with_flags(stack, EnvelopeEditCommand(
                self.lane_widget, self.block, before, after, label), flags)
        self._mark_hand_edit()
        self.block_edited.emit()

    def mouseDoubleClickEvent(self, event: QMouseEvent):
        """Handle double-click to open effect editor or sublane block editor."""
        if self._locked():
            flash_locked(self)
            return
        if event.button() == Qt.MouseButton.LeftButton:
            pos = event.position().toPoint()
            sublane_type, sublane_block = self._get_sublane_block_at_pos(pos)

            if sublane_block is not None:
                # Double-clicked on a sublane block - open sublane-specific dialog
                self.open_sublane_dialog(sublane_type, sublane_block)
            else:
                # Double-clicked on envelope - open rename dialog
                self.set_block_name()

    def contextMenuEvent(self, event):
        """Handle right-click context menu."""
        # Suppressed once after a marquee release — the marquee shows its own menu.
        if self._suppress_next_context_menu:
            self._suppress_next_context_menu = False
            return

        from PyQt6.QtWidgets import QMenu
        menu = QMenu(self)

        # LOCKED: mutating items are disabled in place (Copy and Save
        # as Riff stay live - they read, never write).
        locked = self._locked()
        if locked:
            say_locked_in_menu(menu)

        # Check if right-clicked on a sublane block
        pos = self.mapFromGlobal(event.globalPos())
        sublane_type, sublane_block = self._get_sublane_block_at_pos(pos)

        if sublane_block is not None:
            # Sublane block context menu
            sublane_labels = {
                "dimmer": QCoreApplication.translate("LightBlockWidget", "Dimmer"),
                "colour": QCoreApplication.translate("LightBlockWidget", "Colour"),
                "movement": QCoreApplication.translate("LightBlockWidget", "Movement"),
                "special": QCoreApplication.translate("LightBlockWidget", "Special")
            }
            label = sublane_labels.get(sublane_type, sublane_type.capitalize())

            edit_sublane_action = menu.addAction(
                QCoreApplication.translate("LightBlockWidget", "Edit {0} Block...").format(label))
            edit_sublane_action.triggered.connect(
                lambda: self.open_sublane_dialog(sublane_type, sublane_block)
            )
            edit_sublane_action.setEnabled(not locked)

            delete_sublane_action = menu.addAction(
                QCoreApplication.translate("LightBlockWidget", "Delete {0} Block").format(label))
            delete_sublane_action.triggered.connect(
                lambda: self._delete_sublane_block(sublane_type, sublane_block)
            )
            delete_sublane_action.setEnabled(not locked)

            # v1.7: an overlap converts between crossfade and hard cut
            targets = self.crossfade_targets(sublane_type, sublane_block)
            if targets:
                menu.addSeparator()
                all_flagged = all(getattr(t, "crossfade", False)
                                  for t in targets)
                crossfade_action = menu.addAction(QCoreApplication.translate(
                    "LightBlockWidget", "Crossfade"))
                crossfade_action.setCheckable(True)
                crossfade_action.setChecked(all_flagged)
                crossfade_action.triggered.connect(
                    lambda: self.set_crossfade(targets, True))
                crossfade_action.setEnabled(not locked)
                hard_cut_action = menu.addAction(QCoreApplication.translate(
                    "LightBlockWidget", "Hard Cut"))
                hard_cut_action.setCheckable(True)
                hard_cut_action.setChecked(
                    not any(getattr(t, "crossfade", False) for t in targets))
                hard_cut_action.triggered.connect(
                    lambda: self.set_crossfade(targets, False))
                hard_cut_action.setEnabled(not locked)

            menu.addSeparator()

        set_name_action = menu.addAction(QCoreApplication.translate(
            "LightBlockWidget",
            "Set Name..."))
        set_name_action.triggered.connect(self.set_block_name)
        set_name_action.setEnabled(not locked)

        menu.addSeparator()

        # Dynamic copy label based on selection count
        copy_label = QCoreApplication.translate("LightBlockWidget", "Copy Effect")
        if self._is_multi_selected:
            shows_tab = self._get_shows_tab()
            if shows_tab and hasattr(shows_tab, 'selection_manager'):
                count = shows_tab.selection_manager.get_selection_count()
                if count > 1:
                    copy_label = QCoreApplication.translate("LightBlockWidget", "Copy {0} Effects").format(count)

        copy_action = menu.addAction(copy_label)
        copy_action.triggered.connect(self.copy_effect)

        menu.addSeparator()

        save_riff_action = menu.addAction(QCoreApplication.translate(
            "LightBlockWidget",
            "Save as Riff..."))
        save_riff_action.triggered.connect(self.save_as_riff)

        menu.addSeparator()

        # Dynamic delete label based on selection count
        delete_label = QCoreApplication.translate("LightBlockWidget", "Delete Entire Effect")
        if self._is_multi_selected:
            shows_tab = self._get_shows_tab()
            if shows_tab and hasattr(shows_tab, 'selection_manager'):
                count = shows_tab.selection_manager.get_selection_count()
                if count > 1:
                    delete_label = QCoreApplication.translate("LightBlockWidget", "Delete {0} Effects").format(count)

        delete_action = menu.addAction(delete_label)
        delete_action.triggered.connect(self._delete_effect_or_selection)
        delete_action.setEnabled(not locked)

        menu.exec(event.globalPos())

    def save_as_riff(self):
        """Save this light block as a reusable riff."""
        from .save_riff_dialog import SaveRiffDialog

        # Get riff library from main window
        main_window = self.window()
        riff_library = getattr(main_window, 'riff_library', None)

        if not riff_library:
            from PyQt6.QtWidgets import QMessageBox
            QMessageBox.warning(
                self, QCoreApplication.translate("LightBlockWidget", "Error"),
                QCoreApplication.translate(
                    "LightBlockWidget",
                    "Riff library not available. Cannot save riff.")
            )
            return

        # Get BPM at block start for beat conversion
        timeline_widget = self.parent()
        song_structure = getattr(timeline_widget, 'song_structure', None)
        if song_structure and hasattr(song_structure, 'get_bpm_at_time'):
            bpm = song_structure.get_bpm_at_time(self.block.start_time)
        else:
            bpm = getattr(timeline_widget, 'bpm', 120.0)

        # Show save dialog
        dialog = SaveRiffDialog(self.block, bpm, riff_library, parent=self)
        dialog.exec()

    def set_block_name(self):
        """Set or change the custom name for this effect block."""
        if self._locked():
            flash_locked(self)
            return
        from PyQt6.QtWidgets import QInputDialog

        # Get current name (or empty string if None)
        current_name = self.block.name if self.block.name else ""

        # Show input dialog
        name, ok = QInputDialog.getText(
            self,
            QCoreApplication.translate("LightBlockWidget", "Set Effect Name"),
            QCoreApplication.translate("LightBlockWidget", "Enter name for this effect block:"),
            text=current_name
        )

        if ok:
            # Set name (or None if empty)
            self.block.name = name if name.strip() else None
            self.update_display()
            self.block_edited.emit()  # Trigger auto-save

    def open_sublane_dialog(self, sublane_type: str, sublane_block):
        """Open the appropriate dialog for a sublane block.

        Args:
            sublane_type: Type of sublane ("dimmer", "colour", "movement", "special")
            sublane_block: The sublane block to edit
        """
        if self._locked():
            # Also fences the palette editor, which only opens from the
            # colour block dialog.
            flash_locked(self)
            return
        dialog = None

        bpm = self._bpm_at(getattr(sublane_block, "start_time", 0.0))
        if sublane_type == "dimmer":
            from .dimmer_block_dialog import DimmerBlockDialog
            dialog = DimmerBlockDialog(sublane_block, parent=self, bpm=bpm)
        elif sublane_type == "colour":
            from .colour_block_dialog import ColourBlockDialog
            # Get color wheel options from fixture if available
            color_wheel_options = self._get_color_wheel_options()
            # The owning Song enables the palette-role picker (v1.5).
            dialog = ColourBlockDialog(sublane_block,
                                       color_wheel_options=color_wheel_options,
                                       parent=self,
                                       song=self._find_owning_song(),
                                       has_rgb=self._target_has_rgb(),
                                       bpm=bpm, grid=self._lane_surface(),
                                       config=self.lane_widget.config
                                       if self.lane_widget else None)
        elif sublane_type == "movement":
            from .movement_block_dialog import MovementBlockDialog
            # Pass config for spot selection
            config = self.lane_widget.config if self.lane_widget else None
            dialog = MovementBlockDialog(sublane_block, parent=self, config=config)
        elif sublane_type == "special":
            from .special_block_dialog import SpecialBlockDialog
            dialog = SpecialBlockDialog(sublane_block, parent=self)

        if dialog and dialog.exec():
            # The dialog wrote every field in one locked change; the
            # fields it changed are ONE undo step (none when it changed
            # nothing; a cancelled dialog never gets here).
            change = getattr(dialog, "applied_change", None)
            if change is not None:
                change.envelope = self.block
                stack = self._undo_stack()
                if stack is not None:
                    from .undo_commands import SublaneEditCommand
                    labels = {
                        "dimmer": QCoreApplication.translate(
                            "LightBlockWidget", "Edit Dimmer Block"),
                        "colour": QCoreApplication.translate(
                            "LightBlockWidget", "Edit Colour Block"),
                        "movement": QCoreApplication.translate(
                            "LightBlockWidget", "Edit Movement Block"),
                        "special": QCoreApplication.translate(
                            "LightBlockWidget", "Edit Special Block"),
                    }
                    stack.push(SublaneEditCommand(
                        self.lane_widget, [change], labels.get(sublane_type)))
                # Mark effect as modified since sublane was changed
                self._mark_hand_edit()
            self.update_display()
            if sublane_type == "colour":
                # EDIT PALETTE re-resolves every role-tagged colour block
                # in the SONG (Song.apply_palette), not just this one, so
                # repainting only self left the other tagged blocks
                # showing their old colour until something else forced a
                # repaint (found 2026-08-09).
                self._repaint_all_block_widgets()
            self.block_edited.emit()  # Trigger auto-save

    def _bpm_at(self, t: float):
        """Tempo at ``t`` from the loaded song structure, or None."""
        structure = getattr(self.timeline_widget, "song_structure", None)
        try:
            part = structure.get_part_at_time(t) if structure else None
        except Exception:
            part = None
        return getattr(part, "bpm", None) if part is not None else None

    def _make_sublane_selection_exclusive(self) -> None:
        """Only one sub-block is selected at a time, across all clips."""
        clear_sublane_selection(self.lane_widget, keep=self)

    def _repaint_all_block_widgets(self) -> None:
        if not repaint_block_widgets_from(self.lane_widget):
            self.update()

    def _find_owning_song(self):
        """The Song whose timeline contains this envelope block, or None.

        Identity lookup: the runtime lane shares its LightBlock objects
        with the data model (timeline.light_lane copies the LIST, not
        the blocks), so the block sitting in a song's timeline_data IS
        self.block. Data-driven, so it works from any host tab.
        """
        config = getattr(self.lane_widget, "config", None)
        for song in (getattr(config, "songs", None) or {}).values():
            timeline = getattr(song, "timeline_data", None)
            if timeline is None:
                continue
            for lane in timeline.lanes:
                if any(b is self.block for b in lane.light_blocks):
                    return song
        return None

    def _locked(self) -> bool:
        """True when the owning song refuses edits (Song.locked). Data
        driven via _find_owning_song, so the fence holds from any host;
        blocks not (yet) in a song - e.g. mid-construction - are open."""
        song = self._find_owning_song()
        return bool(song is not None and getattr(song, "locked", False))

    def _target_fixtures(self) -> list:
        """The fixtures the lane drives (empty without a config)."""
        config = self.lane_widget.config if self.lane_widget else None
        if not config:
            return []
        from utils.target_resolver import resolve_targets_unique
        return resolve_targets_unique(
            self.lane_widget.lane.fixture_targets, config)

    def _target_has_rgb(self) -> bool:
        """Whether the lane's fixtures have RGB channels (True without
        fixtures, so the colour editor never locks)."""
        from utils.fixture_utils import group_has_rgb
        return group_has_rgb(self._target_fixtures())

    def _lane_surface(self):
        """The grid the looks of this lane run over, None without one."""
        fixtures = sorted(self._target_fixtures(), key=lambda f: f.x)
        if not fixtures:
            return None
        from utils.matrix_grid import lane_surface
        return lane_surface(self.lane_widget.config, fixtures)

    def _get_color_wheel_options(self):
        """Colour wheel slots of the lane's fixtures.

        Returns:
            List of (name, dmx_value, hex_color) tuples, or empty list
        """
        from utils.fixture_utils import get_color_wheel_options
        return get_color_wheel_options(self._target_fixtures())

    def _delete_sublane_block(self, sublane_type: str, sublane_block):
        """Delete a specific sublane block.

        Args:
            sublane_type: Type of sublane
            sublane_block: The block to delete
        """
        if self._locked():
            flash_locked(self)
            return
        block_list = None
        if sublane_type == "dimmer":
            block_list = self.block.dimmer_blocks
        elif sublane_type == "colour":
            block_list = self.block.colour_blocks
        elif sublane_type == "movement":
            block_list = self.block.movement_blocks
        elif sublane_type == "special":
            block_list = self.block.special_blocks

        if block_list and sublane_block in block_list:
            with self._editing():
                block_list.remove(sublane_block)
            # Clear selection if deleted block was selected
            if self.selected_sublane_block == sublane_block:
                self.selected_sublane_block = None
                self.selected_sublane_type = None
            self._mark_hand_edit()
            self.update_display()

    # ── Right-click sublane marquee helpers ───────────────────────────────

    def _compute_sublane_marquee_rect(self) -> QRect:
        """Return the marquee rectangle in widget-local coordinates, normalised."""
        x1 = min(self._sublane_marquee_start.x(), self._sublane_marquee_current.x())
        y1 = min(self._sublane_marquee_start.y(), self._sublane_marquee_current.y())
        x2 = max(self._sublane_marquee_start.x(), self._sublane_marquee_current.x())
        y2 = max(self._sublane_marquee_start.y(), self._sublane_marquee_current.y())
        return QRect(x1, y1, x2 - x1, y2 - y1)

    def _sublane_blocks_in_rect(self, rect: QRect):
        """Find all sublane blocks whose bounding box intersects the rect.

        Returns:
            List of (sublane_type, sublane_block) tuples.
        """
        caps = self.lane_widget.capabilities

        sublane_lists = []
        if caps.has_dimmer or caps.has_colour:
            sublane_lists.append(("dimmer", self.block.dimmer_blocks))
        if caps.has_colour:
            sublane_lists.append(("colour", self.block.colour_blocks))
        if caps.has_movement:
            sublane_lists.append(("movement", self.block.movement_blocks))
        if caps.has_special:
            sublane_lists.append(("special", self.block.special_blocks))

        envelope_start_pixel = self.timeline_widget.time_to_pixel(self.block.start_time)
        results = []

        for sublane_type, sublane_blocks in sublane_lists:
            # Band bounds from the shared geometry
            row_top, band_h = self.sublane_band_rect(sublane_type)
            row_bottom = row_top + band_h
            # Vertical overlap with marquee rect.
            if rect.bottom() < row_top or rect.top() > row_bottom:
                continue

            for sb in sublane_blocks:
                start_px = self.timeline_widget.time_to_pixel(sb.start_time) - envelope_start_pixel
                end_px = self.timeline_widget.time_to_pixel(sb.end_time) - envelope_start_pixel
                # Horizontal overlap with marquee rect.
                if end_px < rect.left() or start_px > rect.right():
                    continue
                results.append((sublane_type, sb))

        return results

    def _show_sublane_marquee_menu(self, global_pos: QPoint, hits):
        """Show the bulk-action menu after a sublane marquee finalises."""
        from PyQt6.QtWidgets import QMenu

        menu = QMenu(self)
        count = len(hits)
        if count == 0:
            empty = menu.addAction(QCoreApplication.translate(
                "LightBlockWidget",
                "No blocks in selection"))
            empty.setEnabled(False)
        else:
            if count == 1:
                label = QCoreApplication.translate("LightBlockWidget", "Delete Block")
            else:
                label = QCoreApplication.translate("LightBlockWidget", "Delete {0} Blocks").format(count)
            delete = menu.addAction(label)
            delete.triggered.connect(lambda: self._bulk_delete_sublane_blocks(hits))
            delete.setEnabled(not self._locked())
            menu.addSeparator()
            cancel = menu.addAction(QCoreApplication.translate("LightBlockWidget", "Cancel"))
            cancel.triggered.connect(lambda: None)
        menu.exec(global_pos)

    def _bulk_delete_sublane_blocks(self, hits):
        """Delete every (sublane_type, sublane_block) in the list."""
        for sublane_type, sb in hits:
            self._delete_sublane_block(sublane_type, sb)
        # Update envelope bounds in case deletions shrank the effect.
        with self._editing():
            self.block.update_envelope_bounds()
        self.update_position()
        self.update()
        self.block_edited.emit()

    def _restore_sublane_times(self, dragged_start: float):
        """Shift every sublane block back from the dragged envelope
        position ``dragged_start`` to the drag's starting position.

        Used when finishing a shift+drag copy: the live drag moved the
        envelope AND its sublane blocks, and the original must return
        whole before it is copied. The caller resets the envelope first,
        so the offset comes from ``dragged_start`` (computing it from the
        already-reset envelope gave 0 and left the sublane blocks at the
        drop position, which the paste then shifted a second time).
        """
        time_delta = self.drag_start_time - dragged_start

        for dimmer_block in self.block.dimmer_blocks:
            dimmer_block.start_time += time_delta
            dimmer_block.end_time += time_delta

        for colour_block in self.block.colour_blocks:
            colour_block.start_time += time_delta
            colour_block.end_time += time_delta

        for movement_block in self.block.movement_blocks:
            movement_block.start_time += time_delta
            movement_block.end_time += time_delta

        for special_block in self.block.special_blocks:
            special_block.start_time += time_delta
            special_block.end_time += time_delta

    def copy_effect(self):
        """Copy this effect (or all selected effects) to the clipboard."""
        from .effect_clipboard import copy_effect, copy_multiple_effects

        # Check if this block is part of a multi-selection
        if self._is_multi_selected:
            # Try to get selection manager from parent chain
            shows_tab = self._get_shows_tab()
            if shows_tab and hasattr(shows_tab, 'selection_manager'):
                selected_blocks = shows_tab.selection_manager.get_selected_blocks()
                if len(selected_blocks) > 1:
                    copy_multiple_effects(selected_blocks)
                    return

        # Fall back to single block copy
        copy_effect(self.block, self.lane_widget)

    def _get_shows_tab(self):
        """Get the ShowsTab parent widget if available."""
        if self.lane_widget:
            # Walk up the parent chain to find ShowsTab (has selection_manager)
            widget = self.lane_widget.parent()
            while widget is not None:
                if hasattr(widget, 'selection_manager'):
                    return widget
                widget = widget.parent()
        return None

    def _delete_effect_or_selection(self):
        """Delete this effect or all selected effects."""
        if self._locked():
            flash_locked(self)
            return
        # Check if this block is part of a multi-selection
        if self._is_multi_selected:
            shows_tab = self._get_shows_tab()
            if shows_tab and hasattr(shows_tab, '_delete_selected_blocks'):
                shows_tab._delete_selected_blocks()
                return

        # Fall back to single block delete
        self.remove_requested.emit(self)

    def wheelEvent(self, event):
        """Handle mouse wheel for speed adjustment (Ctrl+wheel) on dimmer and movement blocks."""
        from PyQt6.QtCore import Qt

        # Check if Ctrl is pressed and a dimmer or movement block is selected
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            if self._locked():
                event.accept()
                flash_locked(self)
                return
            if self.selected_sublane_type in ["dimmer", "movement"] and self.selected_sublane_block:
                # Speed options in order
                speed_options = ["1/16", "1/8", "1/4", "1/2", "1", "2", "4", "8", "16"]

                # Get current speed
                current_speed = getattr(self.selected_sublane_block, 'effect_speed', '1')

                # Find current index
                try:
                    current_index = speed_options.index(current_speed)
                except ValueError:
                    current_index = 2  # Default to "1"

                # Determine direction (up = faster, down = slower)
                delta = event.angleDelta().y()
                if delta > 0:
                    # Scroll up - increase speed
                    new_index = min(current_index + 1, len(speed_options) - 1)
                else:
                    # Scroll down - decrease speed
                    new_index = max(current_index - 1, 0)

                # Update speed
                self.selected_sublane_block.effect_speed = speed_options[new_index]

                # Mark block as modified
                self._mark_hand_edit()

                # Repaint to update grid
                self.update()

                # Accept event to prevent propagation
                event.accept()
                return

        # If not handled, pass to parent
        super().wheelEvent(event)

    def keyPressEvent(self, event):
        """Handle key press for deletion."""
        if event.key() == Qt.Key.Key_Delete or event.key() == Qt.Key.Key_Backspace:
            if self._locked():
                flash_locked(self)
                return
            self.remove_requested.emit(self)
        else:
            super().keyPressEvent(event)
