# gui/tabs/structure_tab.py
"""Show > Structure, rebuilt to the reference screen
docs/design/screens/05b-show-structure-v2-setlist.html.

Anatomy (top to bottom):

- a slim 38px action strip: no tab title (the shell subnav names the
  screen); the mono audio readout ("neon_ruinen.wav . 03:42 ANALYZED",
  the status word in green) and a bordered display-caps
  "AUTOGENERATE SONG..." button on the right. (The old "SHOW
  DIRECTORY..." chip is gone: shows_directory is a legacy hint that
  self-maintains on import/save; merging pre-v1.0 CSV songs is now the
  explicit File > Import Legacy CSV Songs action.)
- a 330px setlist rail on the left (reference screen 05b): header with
  "SETLIST . NAME", "N SONGS . MM MIN" and the SYNC segment row
  (MIDI / MTC / SMPTE / MANUAL writing setlist.sync_mode), then one
  numbered song card per setlist entry (duration, colour edge, mono
  trigger line, accent border + OPEN tag on the open song) with dashed
  pause-look rows between them, a dashed "+ SONG" tile, a defensive
  UNLISTED section for songs missing from the setlist, and a wrapping
  mono footer hint. Clicking a card drives the (hidden) song combo, so
  the centre editor and sibling tabs stay in sync.
- the centre song editor (28px padding, 28px gaps): the song title row
  (name in condensed display caps, the mono meta line "120.0 BPM . 4/4
  . 48 BARS . 01:33" under it, RENAME / DELETE outline chips), the "PARTS"
  caption over the horizontal strip of 190px part cards (3px top bar +
  tint in the part color, clickable "INSTANT ." transition chips
  between the cards, a dashed 44x44 add tile at the end), then the
  master grid with its own 150px header column ("MASTER . N BARS" for
  the parts band, "AUDIO" + filename + LOAD for the waveform row), a
  compact transport row and the mono snap-hint row.
- a 340px inspector (S2c, mock right column), four sections over a
  pinned footer: SONG (caption "SONG . NAME", the START TRIGGER
  segment rows - all six trigger modes over two rows of three - the
  per-mode value editors, the disabled LEARN placeholder and the mono
  MTC/SMPTE hint; hidden behind an honest hint when the open song has
  no setlist entry), AFTER THE SONG (pause-look mode chip + QMenu,
  warm-white level spin, until trigger/duration pair), PART (the part
  name in display caps *in the part color*, the 2x2 stat tiles BPM /
  TIME SIG / BARS / DURATION plus the COLOUR tile carrying the painted
  swatch button, the editors, the TRANSITION OUT combo, reorder), and
  AUDIO ANALYSIS (energy / vocals / contrast as 6px meter bars from
  the autogen section report, accent fill on the leading metric, an
  honest empty state before any analysis ran). DELETE PART is pinned
  at the bottom, outside the scroll.
- a mono status strip: "N PARTS . N BARS . mm:ss".

Gone since S2b: the SHOW combo row (the setlist rail is the selector;
the combo object stays alive but hidden because rail cards and gui.py
still drive song switching through it), the per-show TRIGGER + CH row
(triggers live on the setlist entries, edited in the S2c inspector),
and the bottom "Pause Show" group (replaced by the per-entry pause
looks in the rail; the PauseShowConfig model is untouched).

The part cards are display-only; every edit goes through the inspector,
writes straight into the ShowPart model, and refreshes the cards, the
title row, the stat tiles, the grid caption, the timelines and the
status strip.
"""

import logging
import os
import re
import csv
import zlib
from PyQt6.QtWidgets import (QVBoxLayout, QHBoxLayout, QWidget, QLabel,
                             QPushButton, QComboBox, QScrollArea, QFrame,
                             QLineEdit, QSpinBox, QColorDialog,
                             QMessageBox, QInputDialog, QSlider,
                             QGridLayout, QButtonGroup,
                             QSizePolicy, QMenu, QFileDialog)
from PyQt6.QtCore import QT_TRANSLATE_NOOP, QCoreApplication, Qt, QTimer, pyqtSignal, QMimeData
from PyQt6.QtGui import (QPainter, QColor, QFont, QAction,
                         QFontMetrics, QDrag, QCursor)


# Drag-and-drop contract for reordering song parts: the payload is the
# dragged card's part index, UTF-8 encoded.
PART_MIME_TYPE = "application/x-lichtmaschine-part"
# Same contract for reordering setlist entries in the left rail.
SETLIST_MIME_TYPE = "application/x-lichtmaschine-setlist-entry"
from config.models import (Configuration, Song, ShowPart, TimelineData,
                           SetlistEntry)
from gui.group_palette import GROUP_PALETTE
from gui.theme_style import active_tokens, bind_style, ink_on, unbind_style
from gui.typography import DisplayLabel, MicroLabel, display_font, mono_font
from gui.ui_metrics import ACTION_STRIP_HEIGHT, STATUS_STRIP_HEIGHT
from gui.widgets.chip import Chip
from gui.widgets.decimal_spin_box import DecimalSpinBox
from timeline.song_structure import SongStructure
from utils import user_warnings
from utils.audio_bundle import (bundle_audio_file, bundled_audio_of,
                                delete_unused_audio, resolve_audio_file)
from timeline_ui import AudioLaneWidget, MasterTimelineContainer, TimelineGrid
from timeline_ui.locking import (LockedControls, clear_locked_note,
                                 flash_locked, say_lanes_dropped,
                                 say_locked_in_menu)
from .base_tab import BaseTab

logger = logging.getLogger(__name__)


def format_clock(seconds: float) -> str:
    """Seconds as mm:ss (the reference's '03:42' readouts)."""
    total = max(0, int(seconds))
    return f"{total // 60:02d}:{total % 60:02d}"


def energy_words(relative_energy: float) -> str:
    """'0.82 HIGH' - the reference's Energy read-out."""
    if relative_energy >= 0.66:
        band = QCoreApplication.translate("StructureTab", "HIGH")
    elif relative_energy >= 0.33:
        band = QCoreApplication.translate("StructureTab", "MID")
    else:
        band = QCoreApplication.translate("StructureTab", "LOW")
    return f"{relative_energy:.2f} {band}"


def _width_for_texts(button, floor: int, labels) -> int:
    """Fixed width for a button whose label switches between ``labels``,
    given as (english_source, shown_text) pairs.

    ``floor`` is the width tuned for the English labels. A translation
    that renders wider than the widest English label adds the
    difference instead of clipping inside the fixed rect (CLAUDE.md
    glyph rule); with English, or a shorter translation, the width
    stays exactly ``floor``.
    """
    button.ensurePolished()
    metrics = button.fontMetrics()
    english = max(metrics.horizontalAdvance(src) for src, _ in labels)
    shown = max(metrics.horizontalAdvance(text) for _, text in labels)
    return floor + max(0, shown - english)


def contrast_words(spectral_contrast: float) -> str:
    """'0.64 RICH' - the reference's Contrast read-out."""
    if spectral_contrast >= 0.5:
        band = QCoreApplication.translate("StructureTab", "RICH")
    else:
        band = QCoreApplication.translate("StructureTab", "FLAT")
    return f"{spectral_contrast:.2f} {band}"


def vocal_words(vocal_presence: float) -> str:
    """'PRESENT' / 'ABSENT' - the reference's Vocals read-out."""
    if vocal_presence >= 0.5:
        return QCoreApplication.translate("StructureTab", "PRESENT")
    return QCoreApplication.translate("StructureTab", "ABSENT")


_NOTE_NAMES = ("C", "C#", "D", "D#", "E", "F",
               "F#", "G", "G#", "A", "A#", "B")

# The six SongTrigger modes, in inspector segment order (mock collapses
# to four; the model has six - all six stay honest, two rows of three
# so nothing clips at the 340px inspector width).
# Labels are marked with QT_TRANSLATE_NOOP and translated where the
# buttons are built (the protocol names MIDI / MTC / SMPTE stay as is).
TRIGGER_MODES = (("manual", QT_TRANSLATE_NOOP("StructureTab", "MANUAL")),
                 ("midi_pc", QT_TRANSLATE_NOOP("StructureTab", "MIDI PC")),
                 ("midi_note", QT_TRANSLATE_NOOP("StructureTab", "MIDI NOTE")),
                 ("mtc", "MTC"),
                 ("smpte", "SMPTE"),
                 ("follow", QT_TRANSLATE_NOOP("StructureTab", "FOLLOW")))

# One-line mono hints for the trigger modes that carry no value editor.
# Marked with QT_TRANSLATE_NOOP, translated where they are shown.
TRIGGER_MODE_HINTS = {
    "manual": QT_TRANSLATE_NOOP("StructureTab", "Started from the app"),
    "follow": QT_TRANSLATE_NOOP(
        "StructureTab", "Chains after the previous song's pause look"),
}

# PauseLook.mode display texts, in mock dropdown order. Shared between
# the rail's pause rows and the inspector's mode chip + menu.
# Marked with QT_TRANSLATE_NOOP; pause_mode_text() translates them.
PAUSE_MODE_TEXTS = {
    "blackout": QT_TRANSLATE_NOOP("StructureTab", "Blackout"),
    "warm_white": QT_TRANSLATE_NOOP("StructureTab", "Warm white"),
    "scene": QT_TRANSLATE_NOOP("StructureTab", "Scene"),
    "hold_last": QT_TRANSLATE_NOOP("StructureTab", "Hold last look"),
    "ambient_loop": QT_TRANSLATE_NOOP("StructureTab", "Ambient loop"),
}


def pause_mode_text(mode: str) -> str:
    """The display text of a PauseLook.mode (unknown modes verbatim)."""
    text = PAUSE_MODE_TEXTS.get(mode)
    if text is None:
        return mode
    return QCoreApplication.translate("StructureTab", text)

# Loose HH:MM:SS:FF check for the MTC/SMPTE start-time field.
TIMECODE_RE = re.compile(r"^\d{1,2}:\d{2}:\d{2}:\d{2}$")


def midi_note_name(note: int) -> str:
    """MIDI note number as name + octave, middle C convention (60 = C4,
    so the reference's NOTE C2 is note 36)."""
    note = max(0, min(127, int(note)))
    return f"{_NOTE_NAMES[note % 12]}{note // 12 - 1}"


def trigger_line(trigger) -> str:
    """The mono trigger read-out under a setlist song card."""
    mode = trigger.mode
    if mode == "follow":
        return QCoreApplication.translate("StructureTab", "Follows automatically")
    if mode == "midi_pc":
        return f"PC#{trigger.value} · CH {trigger.channel}"
    if mode == "midi_note":
        return (f"NOTE {midi_note_name(trigger.value)}"
                f" · CH {trigger.channel}")
    if mode in ("mtc", "smpte"):
        # The timecode string is the trigger; fall back to the mode name
        # while the start time is still unset.
        return trigger.timecode or mode.upper()
    return QCoreApplication.translate("StructureTab", "Manual start")


def pause_look_line(pause) -> str:
    """The dashed pause row between two setlist cards."""
    text = pause_mode_text(pause.mode)
    if pause.mode == "warm_white":
        text = f"{text} {pause.level}%"
    elif pause.mode == "scene" and getattr(pause, "scene", ""):
        text = f"{text} · {pause.scene.split('/')[-1]}"
    tail = (QCoreApplication.translate("StructureTab", "until trigger") if pause.until == "trigger"
            else f"{pause.duration_s:g}s")
    return QCoreApplication.translate("StructureTab", "PAUSE LOOK · {0} · {1}").format(text, tail)


def song_edge_color(name: str, song=None) -> str:
    """The 3px colour edge of a setlist card: the song's first part
    colour when it has one, else a stable pick from the shared data
    palette (crc32 of the name - Python's hash() is salted per run)."""
    if song is not None and song.parts:
        tint = QColor(song.parts[0].color)
        if tint.isValid():
            return tint.name()
    index = zlib.crc32((name or "").encode("utf-8"))
    return GROUP_PALETTE[index % len(GROUP_PALETTE)]


class StatTile(QFrame):
    """A bordered read-out tile of the inspector's 2x2 grid: mono micro
    caption over a big mono value (reference: BPM / TIME SIG / BARS /
    DURATION).

    Chrome is theme-owned: ``QWidget[role="stat-tile"]`` plus the
    stat-caption / stat-value label roles in the QSS template.
    """

    def __init__(self, caption: str, parent=None):
        super().__init__(parent)
        self.setObjectName("StatTile")
        self.setProperty("role", "stat-tile")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 6, 10, 6)
        layout.setSpacing(2)

        self.caption_label = MicroLabel(caption, point_size=7,
                                        tracking_em=0.1)
        self.caption_label.setProperty("role", "stat-caption")
        layout.addWidget(self.caption_label)

        self.value_label = QLabel("-")
        self.value_label.setObjectName("StatTileValue")
        self.value_label.setProperty("role", "stat-value")
        self.value_label.setFont(mono_font(14))   # mock: 14px values
        layout.addWidget(self.value_label)

    def apply_tokens(self, tokens: dict) -> None:
        """Kept for callers that re-apply on theme switch; chrome now
        comes from the QSS template, so this only repolishes."""
        style = self.style()
        if style:
            style.unpolish(self)
            style.polish(self)

    def set_value(self, text: str) -> None:
        self.value_label.setText(text)


class MeterBar(QWidget):
    """The mock's 6px analysis meter: a full-width track in the border
    tone with a fraction-wide fill (accent for the leading metric,
    text_secondary for the rest). Painted, not styled: the fill width
    is data."""

    BAR_HEIGHT = 6

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(self.BAR_HEIGHT)
        self.setSizePolicy(QSizePolicy.Policy.Expanding,
                           QSizePolicy.Policy.Fixed)
        self._fraction = 0.0
        tokens = active_tokens()
        self._track = QColor(tokens["meter_track"])
        self._fill = QColor(tokens["meter_fill"])

    def set_state(self, fraction: float, track: str, fill: str) -> None:
        self._fraction = max(0.0, min(1.0, float(fraction)))
        self._track = QColor(track)
        self._fill = QColor(fill)
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), self._track)
        fill_width = int(round(self.width() * self._fraction))
        if fill_width > 0:
            painter.fillRect(0, 0, fill_width, self.height(), self._fill)
        painter.end()


class AnalysisRow(QWidget):
    """One row of the inspector's AUDIO ANALYSIS block: mono label,
    6px meter bar, mono value words. The whole row hides while no
    autogen section report exists (the section shows an honest empty
    hint instead)."""

    LABEL_WIDTH = 56

    def __init__(self, caption: str, parent=None):
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 2, 0, 2)
        layout.setSpacing(8)

        self.name_label = QLabel(caption)
        self.name_label.setFont(mono_font(9))
        self.name_label.setProperty("role", "micro")
        self.name_label.setFixedWidth(self.LABEL_WIDTH)
        layout.addWidget(self.name_label)

        self.bar = MeterBar()
        layout.addWidget(self.bar, 1)

        self.value_label = QLabel("")
        self.value_label.setObjectName("AnalysisValue")
        self.value_label.setFont(mono_font(9))
        layout.addWidget(self.value_label)

        self._tokens = active_tokens()
        self._fraction = 0.0
        self._text = ""
        self._leading = False
        self._render()

    def apply_tokens(self, tokens: dict) -> None:
        self._tokens = tokens
        self._render()

    def set_value(self, fraction: float, text: str,
                  leading: bool = False) -> None:
        """A 0..1 fraction for the bar, the mono read-out words, and
        whether this is the strongest metric (accent fill)."""
        self._fraction = max(0.0, min(1.0, float(fraction)))
        self._text = text
        self._leading = leading
        self._render()

    def _render(self) -> None:
        tokens = self._tokens
        fill = (tokens["accent_line"] if self._leading
                else tokens["text_secondary"])
        self.bar.set_state(self._fraction, tokens["border"], fill)
        self.value_label.setText(self._text)
        value_color = tokens["text"] if self._leading \
            else tokens["text_secondary"]
        self.value_label.setStyleSheet(
            f"color: {value_color}; background: transparent;")


class MenuChip(Chip):
    """A clickable Chip that opens a QMenu (popup, never exec): the
    inspector's pause-look mode dropdown, same pattern as the parts
    strip's TransitionChip. The ↓ is the established dropdown
    indicator."""

    clicked = pyqtSignal()

    def __init__(self, text: str = "", parent=None):
        super().__init__(text, variant="neutral", point_size=8,
                         parent=parent)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        event.accept()


class TimeSignatureWidget(QWidget):
    """Custom widget for editing time signature with two spinboxes."""

    valueChanged = pyqtSignal(str)  # Emits signature as "4/4" string

    def __init__(self, signature: str = "4/4", parent=None):
        super().__init__(parent)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(4, 0, 4, 0)
        layout.setSpacing(2)

        # Parse initial signature
        try:
            num, denom = map(int, signature.split('/'))
        except (ValueError, AttributeError):
            num, denom = 4, 4

        # Numerator spinbox
        self.numerator = QSpinBox()
        self.numerator.setRange(1, 99)
        self.numerator.setValue(num)
        self.numerator.setMaximumWidth(50)
        self.numerator.valueChanged.connect(self._on_value_changed)
        layout.addWidget(self.numerator)

        # Separator
        separator = QLabel("/")
        # Colour from the theme template (QLabel#TimeSignatureSeparator).
        separator.setObjectName("TimeSignatureSeparator")
        layout.addWidget(separator)

        # Denominator spinbox
        self.denominator = QSpinBox()
        self.denominator.setRange(1, 99)
        self.denominator.setValue(denom)
        self.denominator.setMaximumWidth(50)
        self.denominator.valueChanged.connect(self._on_value_changed)
        layout.addWidget(self.denominator)

        layout.addStretch()

    def _on_value_changed(self):
        """Emit valueChanged signal when either spinbox changes."""
        self.valueChanged.emit(self.get_signature())

    def get_signature(self) -> str:
        """Get current signature as string (e.g., '4/4')."""
        return f"{self.numerator.value()}/{self.denominator.value()}"

    def set_signature(self, signature: str):
        """Set signature from string (e.g., '4/4')."""
        try:
            num, denom = map(int, signature.split('/'))
            self.numerator.blockSignals(True)
            self.denominator.blockSignals(True)
            self.numerator.setValue(num)
            self.denominator.setValue(denom)
            self.numerator.blockSignals(False)
            self.denominator.blockSignals(False)
        except (ValueError, AttributeError):
            pass


class ColorButton(QPushButton):
    """Button that opens color picker and displays current color."""

    colorChanged = pyqtSignal(str)  # Emits color as hex string

    def __init__(self, color: str = "#FFFFFF", parent=None):
        super().__init__(parent)
        self.current_color = QColor(color)
        self.setMinimumHeight(25)
        self.clicked.connect(self._pick_color)
        self._update_style()

    def _pick_color(self):
        """Open color picker dialog."""
        # Temporarily clear the stylesheet so it cannot cascade into the
        # dialog (a child of this button), then re-bind it.
        build = unbind_style(self)

        color = QColorDialog.getColor(self.current_color, self, QCoreApplication.translate("StructureTab", "Select Colour"))

        if build is not None:
            bind_style(self, build)

        if color.isValid():
            self.current_color = color
            self._update_style()
            self.colorChanged.emit(color.name())

    def _update_style(self):
        """Update button background to show current color and display hex value."""
        text_color = ink_on(self.current_color)

        self.setText(self.current_color.name().upper())
        fill = self.current_color.name()
        # The fill and its contrast ink are DATA (the part colour); the
        # borders are chrome and follow theme switches.
        bind_style(self, lambda t: f"""
            QPushButton {{
                background-color: {fill};
                color: {text_color};
                border: 1px solid {t['color_button_border']};
                border-radius: 0;
                font-weight: bold;
            }}
            QPushButton:hover {{
                border: 2px solid {t['color_button_border_hover']};
            }}
        """)

    def get_color(self) -> str:
        """Get current color as hex string."""
        return self.current_color.name()

    def set_color(self, color: str):
        """Set color from hex string."""
        self.current_color = QColor(color)
        self._update_style()


class PartCard(QWidget):
    """One song part as a reference card: 190px wide, 14px/16px padding,
    a 3px top bar and a low-alpha tint in the part's data color, the
    name in condensed caps (a small accent check top-right when
    selected, like the mock), then the mono "8 BARS . 4/4" line and a
    "<bpm> BPM . <duration> s" line whose number is bright and whose
    tail is secondary.

    Display-only; editing happens in the part inspector. Emits
    ``clicked(index)`` on press.
    """

    clicked = pyqtSignal(int)
    # (source index, target index): the dragged card asks to move to the
    # slot of the card it was dropped on.
    reorder_requested = pyqtSignal(int, int)

    CARD_WIDTH = 190

    def __init__(self, index: int, parent=None):
        super().__init__(parent)
        self.index = index
        self.setObjectName("PartCard")
        # Theme chrome: 1px border from role="card", accent border when
        # selected="true" (same convention as the Universes row cards).
        self.setProperty("role", "card")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedWidth(self.CARD_WIDTH)
        # Cards reorder by drag-and-drop: each is both a drag source and a
        # drop target.
        self.setAcceptDrops(True)
        self._press_pos = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 12)
        layout.setSpacing(0)

        name_row = QHBoxLayout()
        name_row.setContentsMargins(0, 0, 0, 0)
        name_row.setSpacing(6)
        self.name_label = DisplayLabel("", point_size=15,
                                       weight=QFont.Weight.Bold,
                                       tracking_em=0.06)
        self.name_label.setObjectName("PartCardName")
        name_row.addWidget(self.name_label)
        name_row.addStretch(1)
        # Small accent check on the selected card (mock top-right; the
        # glyph exists in Plex Mono, same as the home screen's marker).
        self.check_label = QLabel("✓")
        self.check_label.setObjectName("PartCardCheck")
        self.check_label.setFont(mono_font(9))
        self.check_label.hide()
        name_row.addWidget(self.check_label, 0,
                           Qt.AlignmentFlag.AlignTop)
        layout.addLayout(name_row)

        layout.addSpacing(8)

        self.meta_label = QLabel("")
        self.meta_label.setObjectName("PartCardMeta")
        self.meta_label.setFont(mono_font(9))
        layout.addWidget(self.meta_label)

        # "<value> BPM . <duration> s": value in $text$, tail in
        # $text_secondary$ (the reference splits the line into two
        # colors).
        bpm_row = QHBoxLayout()
        bpm_row.setContentsMargins(0, 4, 0, 0)
        bpm_row.setSpacing(5)
        self.bpm_label = QLabel("")
        self.bpm_label.setObjectName("PartCardBpm")
        self.bpm_label.setFont(mono_font(9))
        bpm_row.addWidget(self.bpm_label)
        self.bpm_unit_label = QLabel("BPM")
        self.bpm_unit_label.setObjectName("PartCardBpmUnit")
        self.bpm_unit_label.setFont(mono_font(9))
        bpm_row.addWidget(self.bpm_unit_label)
        bpm_row.addStretch()
        layout.addLayout(bpm_row)

        layout.addStretch(1)

    def update_data(self, part: ShowPart, selected: bool,
                    playing: bool = False, tokens: dict = None) -> None:
        self.name_label.setText(part.name)
        self.meta_label.setText(QCoreApplication.translate("StructureTab", "{0} BARS · {1}").format(part.num_bars, part.signature))
        self.bpm_label.setText(f"{part.bpm:.1f}")
        self.bpm_unit_label.setText(
            f"BPM · {getattr(part, 'duration', 0.0):.1f} s")
        self.check_label.setVisible(selected)
        self._apply_part_style(part.color, selected, playing,
                               tokens or active_tokens())

    def _apply_part_style(self, color: str, selected: bool,
                          playing: bool, tokens: dict) -> None:
        """Part colors are data colors, so tint + 3px top bar are a
        widget-local stylesheet (the sanctioned pattern, see
        light_lane_widget._apply_group_border). The 1px chrome border and
        the accent selected border stay with the theme's role="card"
        rules; only background and border-top are overridden here."""
        tint = QColor(color)
        if not tint.isValid():
            tint = QColor(tokens["text_secondary"])
        # Reference alphas: 0.12 idle, 0.14 selected. The playing tint is
        # ours (no playhead in a static mockup).
        alpha = "24%" if playing else ("14%" if selected else "12%")
        rgb = f"{tint.red()}, {tint.green()}, {tint.blue()}"
        rules = [
            f"QWidget#PartCard {{"
            f" background-color: rgba({rgb}, {alpha});"
            f" border-top: 3px solid {tint.name()}; }}",
            "QLabel#PartCardMeta, QLabel#PartCardBpmUnit"
            f" {{ color: {tokens['text_secondary']};"
            " background: transparent; }",
            f"QLabel#PartCardBpm {{ color: {tokens['text']};"
            " background: transparent; }",
        ]
        # Selection reads as accent everywhere in the design system: the
        # theme paints the 1px accent border via [selected="true"], the
        # title and the small check follow it.
        title_color = tokens["accent_line"] if selected else tokens["text"]
        rules.append(f"QLabel#PartCardName {{ color: {title_color};"
                     " background: transparent; }")
        rules.append(f"QLabel#PartCardCheck {{"
                     f" color: {tokens['accent_line']};"
                     " background: transparent; }")
        self.setStyleSheet("\n".join(rules))
        self.setProperty("selected", "true" if selected else "false")
        style = self.style()
        if style:
            style.unpolish(self)
            style.polish(self)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._press_pos = event.position().toPoint()
        self.clicked.emit(self.index)   # press selects; a drag may follow
        event.accept()

    def mouseMoveEvent(self, event):
        from PyQt6.QtWidgets import QApplication
        if (self._press_pos is None
                or not (event.buttons() & Qt.MouseButton.LeftButton)):
            return
        if ((event.position().toPoint() - self._press_pos).manhattanLength()
                < QApplication.startDragDistance()):
            return
        mime = QMimeData()
        mime.setData(PART_MIME_TYPE,
                     str(self.index).encode("utf-8"))
        drag = QDrag(self)
        drag.setMimeData(mime)
        drag.setPixmap(self.grab())
        drag.exec(Qt.DropAction.MoveAction)
        self._press_pos = None

    def _source_index(self, mime) -> int:
        if mime is None or not mime.hasFormat(PART_MIME_TYPE):
            return -1
        try:
            return int(bytes(mime.data(PART_MIME_TYPE)).decode("utf-8"))
        except ValueError:
            return -1

    def dragEnterEvent(self, event):
        if self._source_index(event.mimeData()) >= 0:
            event.acceptProposedAction()

    def dragMoveEvent(self, event):
        if self._source_index(event.mimeData()) >= 0:
            event.acceptProposedAction()

    def dropEvent(self, event):
        source = self._source_index(event.mimeData())
        if source >= 0 and source != self.index:
            self.reorder_requested.emit(source, self.index)
            event.acceptProposedAction()


class TransitionChip(Chip):
    """The mono chip between two part cards ("INSTANT ↓"): shows the
    preceding part's transition out and opens the transition menu on
    click. The ↓ is the established dropdown indicator (the mock's ▾ is
    tofu in the brand fonts). ``index`` is the part whose transition
    the chip carries."""

    clicked = pyqtSignal(int)

    def __init__(self, index: int, parent=None):
        super().__init__("", variant="neutral", point_size=8,
                         parent=parent)
        self.index = index
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(QCoreApplication.translate("StructureTab", "Transition out of this part"))

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self.index)
        event.accept()


class PauseLookRow(QLabel):
    """The dashed mono row between two setlist cards: the preceding
    entry's pause look ("PAUSE LOOK · Warm white 20% · until trigger").
    Display-only; edited from the inspector's AFTER THE SONG section.
    Dashed chrome comes from the theme's role="hint-box"."""

    def __init__(self, text: str = "", parent=None):
        super().__init__(text, parent)
        self.setObjectName("PauseLookRow")
        self.setProperty("role", "hint-box")
        self.setFont(mono_font(8))
        self.setWordWrap(True)


class SetlistSongCard(QWidget):
    """One setlist entry in the left rail: "NN · Name" with the duration
    right-aligned, a 3px colour edge on the left, and the mono trigger
    line below. The OPEN song swaps the colour edge for the accent
    border (role="card" [selected="true"]) plus an OPEN tag, matching
    the reference's GEOEFFNET marker. Unlisted songs (defensive: in
    config.songs but missing from the setlist) render without a number
    and carry an UNLISTED chip instead.

    Emits ``clicked(song_name)`` on press; setlist cards are also drag
    sources / drop targets for entry reordering (same pattern as
    PartCard, its own mime type)."""

    clicked = pyqtSignal(str)
    # (source entry index, target entry index)
    reorder_requested = pyqtSignal(int, int)

    def __init__(self, entry_index: int, song_name: str, parent=None):
        super().__init__(parent)
        self.entry_index = entry_index   # -1 = unlisted (not in setlist)
        self.song_name = song_name
        self.setObjectName("SetlistSongCard")
        self.setProperty("role", "card")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAcceptDrops(entry_index >= 0)
        self._press_pos = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(3)

        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(8)
        self.title_label = QLabel("")
        self.title_label.setObjectName("SetlistCardTitle")
        title_font = self.title_label.font()
        title_font.setPointSize(10)
        title_font.setWeight(QFont.Weight.DemiBold)
        self.title_label.setFont(title_font)
        top.addWidget(self.title_label)
        top.addStretch(1)
        self.unlisted_tag = Chip(QCoreApplication.translate("StructureTab", "Unlisted"), variant="neutral")
        self.unlisted_tag.setObjectName("SetlistCardUnlistedTag")
        self.unlisted_tag.hide()
        top.addWidget(self.unlisted_tag)
        self.open_tag = MicroLabel(QCoreApplication.translate("StructureTab", "Open"), point_size=7, tracking_em=0.1)
        self.open_tag.setObjectName("SetlistCardOpenTag")
        self.open_tag.hide()
        top.addWidget(self.open_tag)
        self.duration_label = QLabel("")
        self.duration_label.setObjectName("SetlistCardDuration")
        self.duration_label.setFont(mono_font(8))
        top.addWidget(self.duration_label)
        layout.addLayout(top)

        self.trigger_label = QLabel("")
        self.trigger_label.setObjectName("SetlistCardTrigger")
        self.trigger_label.setFont(mono_font(8))
        layout.addWidget(self.trigger_label)

    def update_data(self, *, duration_text: str, trigger, color: str,
                    is_open: bool, tokens: dict) -> None:
        unlisted = self.entry_index < 0
        if unlisted:
            self.title_label.setText(self.song_name)
        else:
            self.title_label.setText(
                f"{self.entry_index + 1:02d} · {self.song_name}")
        self.duration_label.setText(duration_text)
        self.open_tag.setVisible(is_open)
        self.unlisted_tag.setVisible(unlisted)
        armed = False
        if trigger is None:
            self.trigger_label.hide()
        else:
            self.trigger_label.setText(trigger_line(trigger))
            self.trigger_label.show()
            armed = trigger.mode in ("midi_pc", "midi_note", "mtc", "smpte")
        self._apply_style(color, is_open, armed, tokens)

    def _apply_style(self, color: str, is_open: bool, armed: bool,
                     tokens: dict) -> None:
        """Restyles only when something differs: every trigger, pause and
        part edit comes through here for all cards of the setlist.

        Colour edge and trigger colour are data colours, widget-local
        (the sanctioned pattern, same as PartCard). The 1px chrome border
        and the accent open border stay with the theme's role="card"
        rules; the open card only overrides the background tint."""
        rules = []
        if is_open:
            rules.append(
                f"QWidget#SetlistSongCard {{"
                f" background-color: {tokens['accent_tint']}; }}")
        else:
            tint = QColor(color)
            if not tint.isValid():
                tint = QColor(tokens["text_secondary"])
            rules.append(
                f"QWidget#SetlistSongCard {{"
                f" background-color: {tokens['raised']};"
                f" border-left: 3px solid {tint.name()}; }}")
        rules.append(f"QLabel#SetlistCardTitle {{ color: {tokens['text']};"
                     " background: transparent; }")
        rules.append("QLabel#SetlistCardDuration"
                     f" {{ color: {tokens['text_disabled']};"
                     " background: transparent; }")
        trigger_color = (tokens["accent_line"] if armed
                         else tokens["text_secondary"])
        rules.append(f"QLabel#SetlistCardTrigger {{ color: {trigger_color};"
                     " background: transparent; }")
        rules.append("QLabel#SetlistCardOpenTag"
                     f" {{ color: {tokens['accent_line']};"
                     " background: transparent; }")
        sheet = "\n".join(rules)
        if sheet == self.styleSheet():
            return          # an open card has another sheet than a closed one
        self.setStyleSheet(sheet)
        self.setProperty("selected", "true" if is_open else "false")
        self.setProperty("open", "true" if is_open else "false")
        style = self.style()
        if style:
            style.unpolish(self)
            style.polish(self)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._press_pos = event.position().toPoint()
        self.clicked.emit(self.song_name)   # press opens; a drag may follow
        event.accept()

    def mouseMoveEvent(self, event):
        from PyQt6.QtWidgets import QApplication
        if (self.entry_index < 0 or self._press_pos is None
                or not (event.buttons() & Qt.MouseButton.LeftButton)):
            return
        if ((event.position().toPoint() - self._press_pos).manhattanLength()
                < QApplication.startDragDistance()):
            return
        mime = QMimeData()
        mime.setData(SETLIST_MIME_TYPE,
                     str(self.entry_index).encode("utf-8"))
        drag = QDrag(self)
        drag.setMimeData(mime)
        drag.setPixmap(self.grab())
        drag.exec(Qt.DropAction.MoveAction)
        self._press_pos = None

    def _source_index(self, mime) -> int:
        if mime is None or not mime.hasFormat(SETLIST_MIME_TYPE):
            return -1
        try:
            return int(bytes(mime.data(SETLIST_MIME_TYPE)).decode("utf-8"))
        except ValueError:
            return -1

    def dragEnterEvent(self, event):
        if self._source_index(event.mimeData()) >= 0:
            event.acceptProposedAction()

    def dragMoveEvent(self, event):
        if self._source_index(event.mimeData()) >= 0:
            event.acceptProposedAction()

    def dropEvent(self, event):
        source = self._source_index(event.mimeData())
        if source >= 0 and source != self.entry_index:
            self.reorder_requested.emit(source, self.entry_index)
            event.acceptProposedAction()


class StructureTab(BaseTab):
    """Tab for editing song structure (reference screen 05b).

    Features:
    - Setlist rail (left) + song title row with rename/delete chips
    - Song parts as colored cards (3px top bar + tint in the part color)
      with clickable transition chips between them and a dashed add tile
    - Master grid (master timeline + audio waveform) behind a 150px
      MASTER / AUDIO header column, with a compact transport row
    - 340px inspector on the right: SONG (setlist-entry trigger
      editing + LEARN placeholder), AFTER THE SONG (pause look), PART
      (stat tiles incl. the COLOUR swatch, all editing: name, BPM,
      signature, bars, transition, color, reorder, delete) and the
      AUDIO ANALYSIS meter bars
    - Action-strip directory chip, audio readout + "AUTOGENERATE
      SONG..." entry point
    - CSV import/export, audio playback
    """

    #: Emitted with the current show name when the action strip's
    #: AUTOGENERATE button is pressed. A shell that wants to own the
    #: flow (e.g. so generated lanes land in the Timeline tab's lane
    #: widgets) can connect this; when nothing is connected and no
    #: sibling Shows tab is reachable, the tab runs the same
    #: AutogenDialog flow itself and writes the lanes into the show.
    autogenerate_requested = pyqtSignal(str)

    #: ARM CHASE toggled by the operator (docs/ltc-plan.md phase 3).
    #: The SHELL arms/disarms the LTC chase and reflects the outcome
    #: via set_chase_armed - arming can fail (audio input won't open).
    chase_arm_requested = pyqtSignal(bool)

    def __init__(self, config: Configuration, parent=None):
        self.current_song_name = ""
        self.current_show = None
        # (file, reference) of the load that opening the song started,
        # until it is decoded.
        self._opened_audio = None
        # (config, bundled file) of the songs deleted since the last save.
        self._deleted_songs_audio = []

        # Parts strip / inspector state (set before setup_ui runs)
        self._selected_index = -1
        self._playing_index = -1
        self._cards = []
        self._chips = []

        # Setlist rail state (built in setup_ui; guarded until then)
        self._rail_host = None
        self._rail_cards = []
        self._rail_pause_rows = []
        self._unlisted_divider = None

        # Generation report from this tab's own autogen run (the sibling
        # Shows tab's report is used when we have none of our own).
        self._autogen_report = None
        # This tab's own running autogen worker and the AutogenJob it
        # was launched for (see _open_autogen_dialog).
        self._autogen_worker = None
        self._autogen_job = None

        # Playback state
        self.is_playing = False
        self._chase_armed = False   # the LTC desk drives the transport
        self.playhead_position = 0.0

        # Song audio: the app's shared pygame player once opened (lazy,
        # on first play); the Shows tab plays through the same one, so
        # it is only driven while this tab owns it (_owns_audio).
        self.simple_audio_player = None
        self._audio_controls_wired = False

        # Playback timer
        self.playback_timer = QTimer()
        self.playback_timer.setInterval(16)  # ~60 FPS
        self.playback_timer.timeout.connect(self._update_playback)

        # Flag to prevent recursive activation
        self._is_activating = False

        # Active theme tokens; refreshed on every update_from_config so a
        # theme switch re-colors the data-colored bits.
        self._tokens = None

        super().__init__(config, parent)

    def setup_ui(self):
        """Build the reference screen: action strip, centre song editor
        (title row, parts strip, master grid + transport + hint), 340px
        inspector (SONG / AFTER THE SONG / PART / AUDIO ANALYSIS), mono
        status strip."""
        self._tokens = active_tokens()

        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        main_layout.addWidget(self._create_action_strip())

        # Keep reference to song structure for duration calculations
        self.song_structure = None

        # Build order matters: the parts strip refreshes the inspector,
        # the title row, the grid caption, the status strip and the
        # setlist rail while it populates, so all of them must exist
        # before _create_parts_strip runs.
        inspector = self._build_inspector()
        setlist_rail = self._build_setlist_rail()
        self.grid_caption = MicroLabel(QCoreApplication.translate("StructureTab", "Master"), point_size=8,
                                       tracking_em=0.12)
        status_strip = self._create_status_strip()

        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)

        left_host = QWidget()
        left_column = QVBoxLayout(left_host)
        left_column.setContentsMargins(28, 28, 28, 28)
        left_column.setSpacing(28)
        # 720p floor (2026-07-18): the centre column's layout demands
        # ~589x578, which put the tab ~30px over the height a 720p
        # display leaves under the shell chrome - and the tab minimum
        # propagates into the WM-enforced window minimum. The explicit
        # minimum overrides the hint (qSmartMinSize); squeezed the
        # column just compresses its 28px gaps, pinned by the 720p
        # golden in tests/visual/test_720p_layout.py.
        left_host.setMinimumSize(560, 500)

        # Song title row: name + meta line + rename/delete chips.
        left_column.addLayout(self._create_title_row())

        # Parts strip: micro caption + horizontal card row.
        parts_section = QVBoxLayout()
        parts_section.setSpacing(12)
        self.parts_caption = MicroLabel(QCoreApplication.translate("StructureTab", "Parts · Drag to reorder"),
                                        point_size=8, tracking_em=0.12)
        parts_section.addWidget(self.parts_caption)
        parts_section.addWidget(self._create_parts_strip())
        left_column.addLayout(parts_section)

        # Master grid: shared master/audio grid behind this tab's own
        # 150px header column (the mock's MASTER / AUDIO cells).
        # Master + audio share a single horizontal scrollbar inside
        # TimelineGrid. Lane references stay so signal/method dispatch works.
        grid_section = QVBoxLayout()
        grid_section.setSpacing(12)
        self.master_timeline = MasterTimelineContainer()
        self.audio_lane = AudioLaneWidget()
        self.timeline_grid = TimelineGrid()
        self.timeline_grid.set_master(self.master_timeline)
        self.timeline_grid.set_audio_lane(self.audio_lane)
        self.timeline_grid.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Fixed
        )
        # Structure tab only ever has master + audio rows - no light lanes -
        # so vertical scrolling inside the grid makes no sense here. Force
        # the scrollbar off; otherwise small height-budget squeezes (e.g.
        # the master row height bump in v1.0) leave room for Qt to decide
        # the content is one pixel too tall and pop the scrollbar in.
        self.timeline_grid.stripes_scroll.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        # Cap the grid height so the sections below still get space.
        # 200 / 240 fits the current 76-px master + 100-px audio + horizontal
        # scrollbar + frame margins comfortably on both Windows and Linux Qt
        # builds, with belt-and-braces headroom in case row metrics shift.
        self.timeline_grid.setMinimumHeight(200)
        self.timeline_grid.setMaximumHeight(240)
        # The grid's built-in header column (timeline lane controls) has
        # no place in the mock's structure screen: hide it and show this
        # tab's own 150px MASTER / AUDIO header cells instead. Audio
        # loading stays reachable through the LOAD chip in the AUDIO
        # cell; mute/volume are Timeline-tab concerns.
        self.timeline_grid.headers_scroll.hide()
        grid_host = QWidget()
        grid_host.setObjectName("MasterGridFrame")
        grid_host.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._grid_frame = grid_host
        grid_row = QHBoxLayout(grid_host)
        grid_row.setContentsMargins(1, 1, 1, 1)
        grid_row.setSpacing(0)
        grid_row.addWidget(self._build_master_grid_header())
        grid_row.addWidget(self.timeline_grid, 1)
        grid_section.addWidget(grid_host)
        # Compact transport: the only way to audition a song from this
        # tab (it drives audio playback, the playheads and the playing
        # card highlight), so it stays, right under the grid it scrubs.
        grid_section.addLayout(self._create_playback_controls())
        grid_section.addLayout(self._create_grid_hint_row())
        left_column.addLayout(grid_section)
        left_column.addStretch(1)

        body.addWidget(setlist_rail)
        body.addWidget(left_host, 1)
        body.addWidget(inspector)
        main_layout.addLayout(body, 1)

        main_layout.addWidget(status_strip)

    def _create_action_strip(self) -> QWidget:
        """38px strip: mono audio readout + AUTOGENERATE SONG button on
        the right.

        No tab title - the shell subnav already names the screen. The
        shows_directory hint has no UI here anymore: it self-maintains
        (import/export dialogs remember their folder) and legacy CSV
        merging is File > Import Legacy CSV Songs.
        """
        strip = QWidget()
        strip.setObjectName("StructureActionStrip")
        strip.setFixedHeight(ACTION_STRIP_HEIGHT)
        row = QHBoxLayout(strip)
        row.setContentsMargins(16, 0, 16, 0)
        row.setSpacing(10)

        row.addStretch()

        # "neon_ruinen.wav · 03:42 · " + green "ANALYZED". Two labels
        # because a QLabel cannot carry two colors without rich text.
        self.audio_readout = QLabel(QCoreApplication.translate("StructureTab", "no audio loaded"))
        # Whether the readout names a file; _style_action_strip reads
        # this, never the (translated) label text.
        self._audio_readout_has_file = False
        self.audio_readout.setObjectName("AudioReadout")
        self.audio_readout.setFont(mono_font(8))
        row.addWidget(self.audio_readout)

        self.audio_status = QLabel(QCoreApplication.translate("StructureTab", "ANALYSED"))
        self.audio_status.setObjectName("AudioReadoutStatus")
        self.audio_status.setFont(mono_font(8))
        self.audio_status.hide()
        row.addWidget(self.audio_status)

        # Bordered display-caps CTA (the reference's outlined button:
        # transparent fill, 1px $border$, Barlow Condensed caps).
        self.autogen_btn = QPushButton(QCoreApplication.translate("StructureTab", "AUTOGEN"))
        self.autogen_btn.setObjectName("AutogenButton")
        self._autogen_font = display_font(11, QFont.Weight.DemiBold,
                                          tracking_em=0.08)
        self.autogen_btn.setFont(self._autogen_font)
        self.autogen_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.autogen_btn.setToolTip(
            QCoreApplication.translate("StructureTab", "Analyse the audio and generate a light show for this song"))
        # Pin the width from the display font's own metrics (theme's
        # 14px horizontal padding + border + slack) so the glyph never
        # clips inside the content rect and the geometry stays stable
        # for pixel diffs.
        metrics = QFontMetrics(self._autogen_font)
        self.autogen_btn.setFixedWidth(
            metrics.horizontalAdvance(self.autogen_btn.text()) + 40)
        row.addSpacing(6)
        row.addWidget(self.autogen_btn)

        self._style_action_strip()
        return strip

    def _style_action_strip(self):
        """The audio readout's dim/green states (data-ish states, kept
        widget-local). The CTA's chrome is theme-owned via
        ``QPushButton[role="cta-outline"]``.
        """
        tokens = self._tokens or active_tokens()
        has_audio = getattr(self, "_audio_readout_has_file", False)
        color = tokens["text_secondary"] if has_audio else tokens["text_disabled"]
        self.audio_readout.setStyleSheet(
            f"color: {color}; background: transparent;")
        self.audio_status.setStyleSheet(
            f"color: {tokens['success']}; background: transparent;")
        self.autogen_btn.setProperty("role", "cta-outline")
        style = self.autogen_btn.style()
        if style:
            style.unpolish(self.autogen_btn)
            style.polish(self.autogen_btn)

    def _create_grid_hint_row(self) -> QHBoxLayout:
        """The mono line under the master grid: snap resolutions, a
        separator dot, and what the grid governs."""
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(10)
        row.addWidget(MicroLabel(QCoreApplication.translate("StructureTab", "Snap: bar · 1/2 beat · 1/4 beat"),
                                 point_size=8, tracking_em=0.12))
        dot = QLabel("·")
        dot.setFont(mono_font(8))
        dot.setProperty("role", "micro")
        row.addWidget(dot)
        # Plain QLabel (not MicroLabel): sentence case must survive, and
        # role="micro" still hands it the secondary color from the theme.
        self.grid_hint = QLabel(
            QCoreApplication.translate("StructureTab", "Blocks, riffs and "
            "generated phrases snap to this grid."))
        self.grid_hint.setObjectName("GridHint")
        self.grid_hint.setFont(mono_font(8))
        self.grid_hint.setProperty("role", "micro")
        # The setlist rail narrowed the centre column: wrap instead of
        # clipping at 1600x900.
        self.grid_hint.setWordWrap(True)
        row.addWidget(self.grid_hint, 1)
        return row

    def _create_status_strip(self) -> QWidget:
        """26px mono footer: "N PARTS · N BARS · mm:ss"."""
        strip = QWidget()
        strip.setObjectName("StructureStatusStrip")
        strip.setFixedHeight(STATUS_STRIP_HEIGHT)
        row = QHBoxLayout(strip)
        row.setContentsMargins(16, 0, 16, 0)
        row.setSpacing(24)
        self.status_summary = MicroLabel(QCoreApplication.translate("StructureTab", "0 parts"), point_size=8,
                                         tracking_em=0.1)
        row.addWidget(self.status_summary)
        row.addStretch()
        return strip

    PARTS_STRIP_HEIGHT = 128

    def _create_parts_strip(self) -> QWidget:
        """Horizontal strip of part cards with transition chips between
        them and a dashed add tile at the end (card 1e anatomy)."""
        self.parts_host = QWidget()
        self.parts_host.setContextMenuPolicy(
            Qt.ContextMenuPolicy.CustomContextMenu)
        self.parts_host.customContextMenuRequested.connect(
            self._show_context_menu)
        self.parts_row = QHBoxLayout(self.parts_host)
        self.parts_row.setContentsMargins(0, 0, 0, 0)
        self.parts_row.setSpacing(0)

        # Persistent add tile (re-attached on every strip rebuild).
        # Dashed chrome comes from the theme's role="add-tile".
        self.add_part_tile = QPushButton("+")
        self.add_part_tile.setObjectName("AddPartTile")
        self.add_part_tile.setProperty("role", "add-tile")
        self.add_part_tile.setFixedSize(44, 44)
        self.add_part_tile.setCursor(Qt.CursorShape.PointingHandCursor)
        self.add_part_tile.setToolTip(QCoreApplication.translate("StructureTab", "Add Part"))

        self.parts_scroll = QScrollArea()
        self.parts_scroll.setWidgetResizable(True)
        self.parts_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.parts_scroll.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.parts_scroll.setWidget(self.parts_host)
        self.parts_scroll.setFixedHeight(self.PARTS_STRIP_HEIGHT)

        self._rebuild_parts_strip()
        return self.parts_scroll

    RAIL_WIDTH = 330

    # ------------------------------------------------------------------
    # Setlist rail (reference screen 05b, left column)
    # ------------------------------------------------------------------
    def _build_setlist_rail(self) -> QWidget:
        """The 330px left rail: header (setlist name + totals + SYNC
        segments + device hint), the scrolling card list, footer hint."""
        tokens = self._tokens or active_tokens()

        rail = QWidget()
        rail.setObjectName("SetlistRail")
        rail.setProperty("role", "inspector")
        rail.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        rail.setFixedWidth(self.RAIL_WIDTH)
        self.setlist_rail = rail
        column = QVBoxLayout(rail)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)

        # -- header ----------------------------------------------------
        header = QWidget()
        header_column = QVBoxLayout(header)
        header_column.setContentsMargins(14, 10, 14, 10)
        header_column.setSpacing(8)

        title_row = QHBoxLayout()
        title_row.setSpacing(8)
        self.rail_title = MicroLabel(QCoreApplication.translate("StructureTab", "Setlist"), point_size=8,
                                     tracking_em=0.12)
        title_row.addWidget(self.rail_title)
        title_row.addStretch(1)
        self.rail_summary = MicroLabel(QCoreApplication.translate("StructureTab", "0 songs · 0 min"), point_size=8,
                                       tracking_em=0.1)
        title_row.addWidget(self.rail_summary)
        header_column.addLayout(title_row)

        sync_row = QHBoxLayout()
        sync_row.setSpacing(8)
        sync_row.addWidget(MicroLabel(QCoreApplication.translate("StructureTab", "Sync"), point_size=8,
                                      tracking_em=0.12))
        segment_host = QWidget()
        segment_host.setObjectName("SyncSegmentGroup")
        # 1px box around the segment chips (the theme's segment role is
        # borderless; the box border reads the theme token, same
        # sanctioned pattern as the tab's other data-coloured chrome).
        segment_host.setAttribute(Qt.WidgetAttribute.WA_StyledBackground,
                                  True)
        self._sync_segment_host = segment_host
        segment_row = QHBoxLayout(segment_host)
        segment_row.setContentsMargins(1, 1, 1, 1)
        segment_row.setSpacing(0)
        self.sync_buttons = {}
        self._sync_group = QButtonGroup(self)
        self._sync_group.setExclusive(True)
        for i, (mode, label) in enumerate((("midi", "MIDI"),
                                           ("mtc", "MTC"),
                                           ("smpte", "SMPTE"),
                                           ("manual", QCoreApplication.translate("StructureTab", "MANUAL")))):
            btn = QPushButton(label)
            btn.setCheckable(True)
            btn.setProperty("role", "segment")
            btn.setProperty("divider", "true" if i else "false")
            btn.setFont(mono_font(8))
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.toggled.connect(
                lambda checked, m=mode:
                self._on_sync_mode_selected(m) if checked else None)
            self._sync_group.addButton(btn)
            segment_row.addWidget(btn)
            self.sync_buttons[mode] = btn
        sync_row.addWidget(segment_host)
        sync_row.addStretch(1)
        header_column.addLayout(sync_row)
        # ARM row (docs/ltc-plan.md phase 3). Own row: inline after
        # four segments it overflows 330px and squeezes the SMPTE/
        # MANUAL glyphs. The sync input DEVICE moved to the Live tab's
        # SYNC cluster 2026-07-22 (a venue concern, not show
        # structure); ARM CHASE asks the shell to start/stop the LTC
        # chase - the SHELL owns the policy, this row only requests
        # and reflects.
        device_row = QHBoxLayout()
        device_row.setSpacing(8)
        device_row.addStretch(1)
        self.chase_arm_btn = QPushButton(QCoreApplication.translate("StructureTab", "ARM CHASE"))
        self.chase_arm_btn.setCheckable(True)
        self.chase_arm_btn.setProperty("role", "cta-outline")
        self.chase_arm_btn.setProperty("density", "compact")
        self.chase_arm_btn.setFont(display_font(8, QFont.Weight.DemiBold,
                                                tracking_em=0.08))
        self.chase_arm_btn.setToolTip(
            QCoreApplication.translate("StructureTab", "Follow incoming SMPTE timecode: songs with an SMPTE "
            "trigger fire at their start time and the playhead chases"))
        self.chase_arm_btn.toggled.connect(self._on_chase_arm_toggled)
        device_row.addWidget(self.chase_arm_btn)
        header_column.addLayout(device_row)
        self._refresh_sync_chase_row()
        column.addWidget(header)
        self._rail_static_dividers = [self._rail_divider(tokens)]
        column.addWidget(self._rail_static_dividers[0])

        # -- card list ---------------------------------------------------
        self._rail_host = QWidget()
        self._rail_layout = QVBoxLayout(self._rail_host)
        self._rail_layout.setContentsMargins(10, 6, 10, 10)
        self._rail_layout.setSpacing(4)

        # Persistent "+ SONG" tile (re-attached on every rail rebuild).
        self.add_song_tile = QPushButton(QCoreApplication.translate("StructureTab", "+ SONG"))
        self.add_song_tile.setObjectName("AddSongTile")
        self.add_song_tile.setProperty("role", "add-tile")
        self.add_song_tile.setFont(mono_font(9))
        self.add_song_tile.setFixedHeight(32)
        self.add_song_tile.setCursor(Qt.CursorShape.PointingHandCursor)
        self.add_song_tile.setToolTip(
            QCoreApplication.translate("StructureTab", "Add a song and append it to the setlist"))

        rail_scroll = QScrollArea()
        rail_scroll.setWidgetResizable(True)
        rail_scroll.setFrameShape(QFrame.Shape.NoFrame)
        rail_scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        rail_scroll.setWidget(self._rail_host)
        column.addWidget(rail_scroll, 1)

        # -- footer hint -------------------------------------------------
        self._rail_static_dividers.append(self._rail_divider(tokens))
        column.addWidget(self._rail_static_dividers[1])
        footer = QWidget()
        footer_column = QVBoxLayout(footer)
        footer_column.setContentsMargins(14, 10, 14, 10)
        footer_column.setSpacing(0)
        self.rail_footer_hint = QLabel(
            QCoreApplication.translate("StructureTab", "Order = setlist. Triggers per song (MIDI PC/NOTE, MTC/SMPTE "
            "time) · 'Follows automatically' chains without a trigger."))
        self.rail_footer_hint.setObjectName("SetlistRailFooter")
        self.rail_footer_hint.setFont(mono_font(8))
        self.rail_footer_hint.setProperty("role", "micro")
        self.rail_footer_hint.setWordWrap(True)
        footer_column.addWidget(self.rail_footer_hint)
        column.addWidget(footer)

        self._style_rail_chrome(tokens)
        self._rebuild_setlist_rail()
        return rail

    def _style_rail_chrome(self, tokens: dict) -> None:
        """Token-read chrome of the rail that survives rebuilds: the
        SYNC segment box and the header/footer hairlines."""
        self._sync_segment_host.setStyleSheet(
            f"QWidget#SyncSegmentGroup {{"
            f" border: 1px solid {tokens['border']}; }}")
        for divider in self._rail_static_dividers:
            divider.setStyleSheet(
                f"background-color: {tokens['border']}; border: none;")

    @staticmethod
    def _rail_divider(tokens: dict) -> QFrame:
        """1px hairline between the rail's header / list / footer."""
        divider = QFrame()
        divider.setObjectName("SetlistRailDivider")
        divider.setFixedHeight(1)
        divider.setStyleSheet(f"background-color: {tokens['border']};"
                              " border: none;")
        return divider

    def _config_display_name(self) -> str:
        """Fallback rail title when the setlist has no name: the config
        file's stem, or Untitled before the first save."""
        loaded_from = getattr(self.config, "_loaded_from", None)
        if loaded_from:
            return os.path.splitext(os.path.basename(loaded_from))[0]
        return QCoreApplication.translate("StructureTab", "Untitled")

    def _song_duration_seconds(self, song_name: str) -> float:
        """A song's duration via the same SongStructure math the master
        grid uses (bars * beats-per-bar / BPM, incl. gradual ramps)."""
        song = self.config.songs.get(song_name)
        if song is None or not song.parts:
            return 0.0
        structure = SongStructure()
        structure.load_from_show_parts(song.parts)
        return structure.get_total_duration()

    def _rebuild_setlist_rail(self):
        """Rebuild the rail's card/pause-row widgets from
        config.setlist.entries (+ the defensive unlisted section)."""
        if self._rail_host is None:
            return

        # Detach the persistent add tile, clear everything else.
        while self._rail_layout.count():
            item = self._rail_layout.takeAt(0)
            widget = item.widget()
            if widget is self.add_song_tile:
                continue
            if widget:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()
        self._rail_cards = []
        self._rail_pause_rows = []
        self._unlisted_divider = None

        entries = self.config.setlist.entries
        for i, entry in enumerate(entries):
            if i > 0:
                # The row above card N shows entry N-1's pause look.
                row = PauseLookRow(pause_look_line(entries[i - 1].pause_after))
                self._rail_pause_rows.append(row)
                self._rail_layout.addWidget(row)
            card = SetlistSongCard(i, entry.song)
            card.clicked.connect(self._on_rail_card_clicked)
            card.reorder_requested.connect(self._reorder_setlist_entry)
            self._rail_cards.append(card)
            self._rail_layout.addWidget(card)

        self._rail_layout.addSpacing(4)
        self._rail_layout.addWidget(self.add_song_tile)
        self.add_song_tile.show()

        # Defensive: songs that exist but are missing from the setlist.
        listed = {entry.song for entry in entries}
        unlisted = [name for name in sorted(self.config.songs)
                    if name not in listed]
        if unlisted:
            tokens = self._tokens or active_tokens()
            self._unlisted_divider = self._rail_divider(tokens)
            self._rail_layout.addSpacing(6)
            self._rail_layout.addWidget(self._unlisted_divider)
            self._rail_layout.addSpacing(2)
            for name in unlisted:
                card = SetlistSongCard(-1, name)
                card.clicked.connect(self._on_rail_card_clicked)
                self._rail_cards.append(card)
                self._rail_layout.addWidget(card)

        self._rail_layout.addStretch(1)
        self._refresh_setlist_rail()

    def _refresh_setlist_rail(self):
        """Push header totals, sync state and per-card data into the
        existing rail widgets (no rebuild: keeps a pressed card alive
        for the drag that may follow the press)."""
        if self._rail_host is None:
            return
        tokens = self._tokens or active_tokens()
        setlist = self.config.setlist

        name = setlist.name or self._config_display_name()
        self.rail_title.setText(QCoreApplication.translate("StructureTab", "Setlist · {0}").format(name))

        entries = setlist.entries
        total = sum(self._song_duration_seconds(e.song) for e in entries)
        minutes = int(round(total / 60.0))
        if len(entries) == 1:
            summary = QCoreApplication.translate(
                "StructureTab", "1 song · {0} min").format(minutes)
        else:
            summary = QCoreApplication.translate(
                "StructureTab", "{0} songs · {1} min").format(
                    len(entries), minutes)
        self.rail_summary.setText(summary)

        for mode, btn in self.sync_buttons.items():
            btn.blockSignals(True)
            btn.setChecked(mode == setlist.sync_mode)
            btn.blockSignals(False)
        self._refresh_sync_chase_row()

        for card in self._rail_cards:
            entry = (entries[card.entry_index]
                     if 0 <= card.entry_index < len(entries) else None)
            song = self.config.songs.get(card.song_name)
            card.update_data(
                duration_text=format_clock(
                    self._song_duration_seconds(card.song_name)),
                trigger=entry.trigger if entry else None,
                color=song_edge_color(card.song_name, song),
                is_open=(bool(card.song_name)
                         and card.song_name == self.current_song_name),
                tokens=tokens,
            )
        for i, row in enumerate(self._rail_pause_rows):
            if i < len(entries):
                row.setText(pause_look_line(entries[i].pause_after))

        # The inspector's SONG / AFTER THE SONG sections edit the same
        # entries the rail renders: keep them in lockstep (pure model
        # read, signal-blocked - no write-back loop).
        self._refresh_entry_sections()

    def _on_rail_card_clicked(self, song_name: str):
        """Open the clicked song in the centre editor through the
        existing song combo (single source of song-switching truth)."""
        if song_name not in self.config.songs:
            return
        if song_name == self.current_song_name:
            return
        self.show_combo.setCurrentText(song_name)

    def _on_sync_mode_selected(self, mode: str):
        """SYNC segment writes setlist.sync_mode (SMPTE chases for real
        since v1.4; MIDI/MTC listening arrives with v1.8)."""
        if self.config.setlist.sync_mode == mode:
            return
        self.config.setlist.sync_mode = mode
        self._auto_save()
        self._refresh_sync_chase_row()

    # -- LTC chase row (docs/ltc-plan.md phase 3) ----------------------

    def _refresh_sync_chase_row(self):
        """ARM CHASE reflects the setlist. Only shows in SMPTE mode;
        offered only when a chase could do something - at least one
        SMPTE trigger. (The sync input DEVICE is picked on the Live
        tab's SYNC cluster - a venue concern, not show structure.)"""
        setlist = self.config.setlist
        smpte = setlist.sync_mode == "smpte"
        armable = smpte and any(
            e.trigger.mode == "smpte" and e.trigger.timecode
            for e in setlist.entries)
        self.chase_arm_btn.setVisible(smpte)
        self.chase_arm_btn.setEnabled(
            armable or self.chase_arm_btn.isChecked())

    def _on_chase_arm_toggled(self, checked: bool):
        self.chase_arm_requested.emit(bool(checked))

    def set_chase_armed(self, armed: bool):
        """The shell reflects the ACTUAL chase state here (arming can
        fail; disarm can come from the timeline's STOP). While armed the
        desk is the master: a song playing here pauses, and
        _start_playback refuses."""
        self._chase_armed = armed
        if armed and self.is_playing:
            self._pause_playback()
        btn = self.chase_arm_btn
        btn.blockSignals(True)
        btn.setChecked(armed)
        btn.setText(QCoreApplication.translate("StructureTab", "CHASING") if armed else QCoreApplication.translate("StructureTab", "ARM CHASE"))
        btn.blockSignals(False)
        self._refresh_sync_chase_row()

    def _reorder_setlist_entry(self, source: int, target: int):
        """Move the entry at ``source`` to the slot of the card dropped
        on (``target``). Driven by drag-and-drop between rail cards."""
        entries = self.config.setlist.entries
        if not (0 <= source < len(entries)) or source == target:
            return
        entry = entries.pop(source)
        target = max(0, min(target, len(entries)))
        entries.insert(target, entry)
        self._rebuild_setlist_rail()
        self._auto_save()

    INSPECTOR_WIDTH = 340

    def _build_inspector(self) -> QWidget:
        """The 340px inspector (mock right column): SONG, AFTER THE
        SONG, PART and AUDIO ANALYSIS sections in a scroll body, with
        DELETE PART pinned at the bottom outside the scroll."""
        panel = QWidget()
        panel.setObjectName("PartInspector")
        panel.setProperty("role", "inspector")
        panel.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        panel.setFixedWidth(self.INSPECTOR_WIDTH)
        column = QVBoxLayout(panel)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)

        tokens = self._tokens or active_tokens()
        self._inspector_dividers = []
        self._inspector_segment_hosts = []

        body = QWidget()
        body_column = QVBoxLayout(body)
        body_column.setContentsMargins(0, 0, 0, 0)
        body_column.setSpacing(0)
        for section in (self._build_song_section(),
                        self._build_pause_section(),
                        self._build_part_section(),
                        self._build_analysis_section()):
            body_column.addWidget(section)
            divider = self._rail_divider(tokens)
            self._inspector_dividers.append(divider)
            body_column.addWidget(divider)
        # The last divider doubles as the footer's top hairline.
        body_column.addStretch(1)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(body)
        column.addWidget(scroll, 1)

        # -- pinned footer: DELETE PART (mock bottom row) ---------------
        footer = QWidget()
        footer_row = QHBoxLayout(footer)
        footer_row.setContentsMargins(14, 10, 14, 10)
        self.delete_part_btn = QPushButton(QCoreApplication.translate("StructureTab", "Delete Part"))
        self.delete_part_btn.setProperty("role", "destructive-outline")
        footer_row.addWidget(self.delete_part_btn)
        column.addWidget(footer)

        self._style_inspector_chrome(tokens)
        return panel

    @staticmethod
    def _segment_button(label: str) -> QPushButton:
        """One chip of a role="segment" row (the S2a SYNC pattern),
        stretched so a row of them fills the inspector width."""
        btn = QPushButton(label)
        btn.setCheckable(True)
        btn.setProperty("role", "segment")
        btn.setFont(mono_font(8))
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setSizePolicy(QSizePolicy.Policy.Expanding,
                          QSizePolicy.Policy.Fixed)
        return btn

    def _segment_host(self) -> QWidget:
        """The 1px box around a segment row (the theme's segment role
        is borderless; same sanctioned pattern as SyncSegmentGroup)."""
        host = QWidget()
        host.setObjectName("InspectorSegmentGroup")
        host.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._inspector_segment_hosts.append(host)
        row = QHBoxLayout(host)
        row.setContentsMargins(1, 1, 1, 1)
        row.setSpacing(0)
        return host

    def _build_song_section(self) -> QWidget:
        """SONG section: edits the open song's setlist entry trigger.
        Hidden behind an honest hint when the song has no entry."""
        section = QWidget()
        col = QVBoxLayout(section)
        col.setContentsMargins(14, 6, 14, 6)
        col.setSpacing(4)

        self.song_caption = MicroLabel(QCoreApplication.translate("StructureTab", "Song · -"), point_size=8,
                                       tracking_em=0.12)
        col.addWidget(self.song_caption)

        # Honest hint for the unlisted case (song exists but has no
        # setlist entry): triggers live on entries, so there is nothing
        # to edit here.
        self.song_unlisted_hint = QLabel(
            QCoreApplication.translate("StructureTab", "No setlist entry for this song · add it to the setlist to "
            "give it a start trigger and a pause look."))
        self.song_unlisted_hint.setObjectName("SongUnlistedHint")
        self.song_unlisted_hint.setFont(mono_font(8))
        self.song_unlisted_hint.setProperty("role", "micro")
        self.song_unlisted_hint.setWordWrap(True)
        self.song_unlisted_hint.hide()
        col.addWidget(self.song_unlisted_hint)

        self.trigger_host = QWidget()
        host_col = QVBoxLayout(self.trigger_host)
        host_col.setContentsMargins(0, 0, 0, 0)
        host_col.setSpacing(4)

        # "START TRIGGER" + the disabled LEARN placeholder on one row.
        label_row = QHBoxLayout()
        label_row.setSpacing(8)
        label_row.addWidget(MicroLabel(QCoreApplication.translate("StructureTab", "Start trigger"), point_size=8,
                                       tracking_em=0.1))
        label_row.addStretch(1)
        self.learn_btn = QPushButton(QCoreApplication.translate("StructureTab", "LEARN"))
        self.learn_btn.setObjectName("TriggerLearnChip")
        self.learn_btn.setProperty("role", "cta-outline")
        self.learn_btn.setProperty("density", "compact")
        learn_font = display_font(8, QFont.Weight.DemiBold,
                                  tracking_em=0.08)
        self.learn_btn.setFont(learn_font)
        self.learn_btn.setFixedWidth(
            QFontMetrics(learn_font).horizontalAdvance(
                self.learn_btn.text()) + 24)
        self.learn_btn.setEnabled(False)   # honest placeholder
        self.learn_btn.setToolTip(QCoreApplication.translate("StructureTab", "Arrives with the sync engine"))
        label_row.addWidget(self.learn_btn)
        host_col.addLayout(label_row)

        # Six trigger modes, two segment rows of three (one row of six
        # clips MIDI NOTE at 340px). One exclusive group across both.
        self.trigger_buttons = {}
        self._trigger_group = QButtonGroup(self)
        self._trigger_group.setExclusive(True)
        for row_modes in (TRIGGER_MODES[:3], TRIGGER_MODES[3:]):
            host = self._segment_host()
            row = host.layout()
            for i, (mode, label) in enumerate(row_modes):
                btn = self._segment_button(
                    QCoreApplication.translate("StructureTab", label))
                btn.setProperty("divider", "true" if i else "false")
                btn.toggled.connect(
                    lambda checked, m=mode:
                    self._on_trigger_mode_selected(m) if checked else None)
                self._trigger_group.addButton(btn)
                row.addWidget(btn)
                self.trigger_buttons[mode] = btn
            host_col.addWidget(host)

        # Per-mode value editors, visibility swapped in
        # _update_trigger_editors.
        editor_row = QHBoxLayout()
        editor_row.setSpacing(6)
        self.trigger_value_spin = QSpinBox()
        self.trigger_value_spin.setRange(0, 127)
        self.trigger_value_spin.setToolTip(
            QCoreApplication.translate("StructureTab", "MIDI program / note number (0-127)"))
        editor_row.addWidget(self.trigger_value_spin)
        self.trigger_note_label = QLabel("")
        self.trigger_note_label.setObjectName("TriggerNoteName")
        self.trigger_note_label.setFont(mono_font(9))
        editor_row.addWidget(self.trigger_note_label)
        self.trigger_channel_caption = MicroLabel("CH", point_size=8,
                                                  tracking_em=0.1)
        editor_row.addWidget(self.trigger_channel_caption)
        self.trigger_channel_spin = QSpinBox()
        self.trigger_channel_spin.setRange(1, 16)
        self.trigger_channel_spin.setToolTip(QCoreApplication.translate("StructureTab", "MIDI channel (1-16)"))
        editor_row.addWidget(self.trigger_channel_spin)
        self.trigger_timecode_edit = QLineEdit()
        self.trigger_timecode_edit.setObjectName("TriggerTimecodeEdit")
        self.trigger_timecode_edit.setFont(mono_font(9))
        self.trigger_timecode_edit.setPlaceholderText("00:14:32:00")
        self.trigger_timecode_edit.setFixedWidth(120)
        editor_row.addWidget(self.trigger_timecode_edit)
        self.trigger_mode_hint = QLabel("")
        self.trigger_mode_hint.setObjectName("TriggerModeHint")
        self.trigger_mode_hint.setFont(mono_font(8))
        self.trigger_mode_hint.setProperty("role", "micro")
        editor_row.addWidget(self.trigger_mode_hint)
        editor_row.addStretch(1)
        host_col.addLayout(editor_row)

        # The mock's mono micro line under the trigger block.
        self.trigger_micro_hint = QLabel(
            QCoreApplication.translate("StructureTab", "MTC/SMPTE: start time e.g. 00:14:32:00 · devices in Settings"))
        self.trigger_micro_hint.setObjectName("TriggerMicroHint")
        self.trigger_micro_hint.setFont(mono_font(8))
        self.trigger_micro_hint.setProperty("role", "micro")
        self.trigger_micro_hint.setWordWrap(True)
        host_col.addWidget(self.trigger_micro_hint)

        col.addWidget(self.trigger_host)

        self._timecode_invalid = False
        self.trigger_value_spin.valueChanged.connect(
            self._on_trigger_value_changed)
        self.trigger_channel_spin.valueChanged.connect(
            self._on_trigger_channel_changed)
        self.trigger_timecode_edit.editingFinished.connect(
            self._on_trigger_timecode_edited)
        return section

    def _build_pause_section(self) -> QWidget:
        """AFTER THE SONG: the open entry's pause look (mode chip +
        menu, warm-white level, until trigger/duration)."""
        self.pause_section = QWidget()
        col = QVBoxLayout(self.pause_section)
        col.setContentsMargins(14, 6, 14, 6)
        col.setSpacing(4)

        col.addWidget(MicroLabel(QCoreApplication.translate("StructureTab", "After the song"), point_size=8,
                                 tracking_em=0.12))

        self.pause_mode_chip = MenuChip(QCoreApplication.translate("StructureTab", "Hold last look ↓"))
        self.pause_mode_chip.setObjectName("PauseModeChip")
        self.pause_mode_chip.setToolTip(
            QCoreApplication.translate("StructureTab", "The look on stage after this song ends"))
        self.pause_mode_chip.clicked.connect(
            self._on_pause_mode_chip_clicked)
        col.addWidget(self.pause_mode_chip, 0,
                      Qt.AlignmentFlag.AlignLeft)

        # Warm-white level, only visible for that mode.
        self.pause_level_row = QWidget()
        level_row = QHBoxLayout(self.pause_level_row)
        level_row.setContentsMargins(0, 0, 0, 0)
        level_row.setSpacing(6)
        level_row.addWidget(MicroLabel(QCoreApplication.translate("StructureTab", "Level"), point_size=8,
                                       tracking_em=0.1))
        self.pause_level_spin = QSpinBox()
        self.pause_level_spin.setRange(0, 100)
        self.pause_level_spin.setSuffix(" %")
        self.pause_level_spin.valueChanged.connect(
            self._on_pause_level_changed)
        level_row.addWidget(self.pause_level_spin)
        level_row.addStretch(1)
        col.addWidget(self.pause_level_row)

        # Until: trigger / duration pair + the duration spin.
        until_row = QHBoxLayout()
        until_row.setSpacing(6)
        until_row.addWidget(MicroLabel(QCoreApplication.translate("StructureTab", "Until"), point_size=8,
                                       tracking_em=0.1))
        host = self._segment_host()
        row = host.layout()
        self.pause_until_buttons = {}
        self._pause_until_group = QButtonGroup(self)
        self._pause_until_group.setExclusive(True)
        for i, (until, label) in enumerate((("trigger", QCoreApplication.translate("StructureTab", "TRIGGER")),
                                            ("duration", QCoreApplication.translate("StructureTab", "DURATION")))):
            btn = self._segment_button(label)
            btn.setProperty("divider", "true" if i else "false")
            btn.toggled.connect(
                lambda checked, u=until:
                self._on_pause_until_selected(u) if checked else None)
            self._pause_until_group.addButton(btn)
            row.addWidget(btn)
            self.pause_until_buttons[until] = btn
        until_row.addWidget(host, 1)
        self.pause_duration_spin = QSpinBox()
        self.pause_duration_spin.setRange(0, 3600)
        self.pause_duration_spin.setSuffix(" s")
        self.pause_duration_spin.valueChanged.connect(
            self._on_pause_duration_changed)
        until_row.addWidget(self.pause_duration_spin)
        col.addLayout(until_row)

        self.pause_micro_hint = QLabel(
            QCoreApplication.translate("StructureTab", "Ambient loop = the screensaver rig behaviour · engine "
            "arrives in a later release"))
        self.pause_micro_hint.setObjectName("PauseMicroHint")
        self.pause_micro_hint.setFont(mono_font(8))
        self.pause_micro_hint.setProperty("role", "micro")
        self.pause_micro_hint.setWordWrap(True)
        col.addWidget(self.pause_micro_hint)
        return self.pause_section

    def _build_part_section(self) -> QWidget:
        """PART section: mock shape (stat tiles + COLOUR swatch tile),
        keeping every existing editor as the write path."""
        section = QWidget()
        layout = QVBoxLayout(section)
        layout.setContentsMargins(14, 6, 14, 6)
        layout.setSpacing(4)

        # The coloured part title is the section caption (mock:
        # "PART · CHORUS 1" carries the part colour).
        self.inspector_title = DisplayLabel(QCoreApplication.translate("StructureTab", "No part selected"),
                                            point_size=13,
                                            weight=QFont.Weight.Bold,
                                            tracking_em=0.05)
        self.inspector_title.setObjectName("PartInspectorTitle")
        layout.addWidget(self.inspector_title)

        # 2x2 read-out tiles + the COLOUR tile carrying the painted
        # swatch button (the write path for the part colour).
        tiles = QGridLayout()
        tiles.setHorizontalSpacing(8)
        tiles.setVerticalSpacing(8)
        self.stat_bpm = StatTile(QCoreApplication.translate("StructureTab", "BPM"))
        self.stat_signature = StatTile(QCoreApplication.translate("StructureTab", "Time sig"))
        self.stat_bars = StatTile(QCoreApplication.translate("StructureTab", "Bars"))
        self.stat_duration = StatTile(QCoreApplication.translate("StructureTab", "Duration"))
        tiles.addWidget(self.stat_bpm, 0, 0)
        tiles.addWidget(self.stat_signature, 0, 1)
        tiles.addWidget(self.stat_bars, 1, 0)
        tiles.addWidget(self.stat_duration, 1, 1)
        self._stat_tiles = (self.stat_bpm, self.stat_signature,
                            self.stat_bars, self.stat_duration)
        self.stat_colour = StatTile(QCoreApplication.translate("StructureTab", "Colour"))
        self.stat_colour.value_label.hide()
        self.part_color_btn = ColorButton("#4CAF50")
        self.part_color_btn.setToolTip(QCoreApplication.translate("StructureTab", "Part colour · click to change"))
        self.part_color_btn.setFixedHeight(22)
        self.stat_colour.layout().addWidget(self.part_color_btn)
        tiles.addWidget(self.stat_colour, 2, 0, 1, 2)
        layout.addLayout(tiles)

        # Editors: the write path. The tiles above are pure read-outs
        # and refresh from these.
        self.part_name_edit = QLineEdit()
        self.part_name_edit.setPlaceholderText(QCoreApplication.translate("StructureTab", "Part name"))
        layout.addWidget(self.part_name_edit)

        grid = QGridLayout()
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(2)
        grid.addWidget(MicroLabel(QCoreApplication.translate("StructureTab", "BPM"), point_size=8, tracking_em=0.1),
                       0, 0)
        grid.addWidget(MicroLabel(QCoreApplication.translate("StructureTab", "Time sig"), point_size=8,
                                  tracking_em=0.1), 0, 1)
        self.bpm_spin = DecimalSpinBox()
        self.bpm_spin.setRange(1.0, 999.0)
        self.bpm_spin.setDecimals(1)
        self.bpm_spin.setSingleStep(1.0)  # Scroll/arrow increment by 1 BPM
        grid.addWidget(self.bpm_spin, 1, 0)
        self.signature_widget = TimeSignatureWidget("4/4")
        grid.addWidget(self.signature_widget, 1, 1)
        grid.addWidget(MicroLabel(QCoreApplication.translate("StructureTab", "Bars"), point_size=8, tracking_em=0.1),
                       2, 0)
        grid.addWidget(MicroLabel(QCoreApplication.translate("StructureTab", "Transition out"), point_size=8,
                                  tracking_em=0.1), 2, 1)
        self.bars_spin = QSpinBox()
        self.bars_spin.setRange(1, 9999)
        grid.addWidget(self.bars_spin, 3, 0)
        self.transition_combo = QComboBox()
        self.transition_combo.addItems(["instant", "gradual"])
        grid.addWidget(self.transition_combo, 3, 1)
        layout.addLayout(grid)

        move_row = QHBoxLayout()
        move_row.setSpacing(6)
        self.move_left_btn = QPushButton(QCoreApplication.translate("StructureTab", "< Move"))
        self.move_left_btn.setToolTip(QCoreApplication.translate("StructureTab", "Move part earlier"))
        self.move_left_btn.setProperty("density", "compact")
        move_row.addWidget(self.move_left_btn)
        self.move_right_btn = QPushButton(QCoreApplication.translate("StructureTab", "Move >"))
        self.move_right_btn.setToolTip(QCoreApplication.translate("StructureTab", "Move part later"))
        self.move_right_btn.setProperty("density", "compact")
        move_row.addWidget(self.move_right_btn)
        layout.addLayout(move_row)
        return section

    def _build_analysis_section(self) -> QWidget:
        """AUDIO ANALYSIS: meter bars from the autogen section report,
        or the honest empty state before any analysis ran."""
        section = QWidget()
        layout = QVBoxLayout(section)
        layout.setContentsMargins(14, 6, 14, 6)
        layout.setSpacing(4)

        layout.addWidget(MicroLabel(QCoreApplication.translate("StructureTab", "Audio analysis"), point_size=8,
                                    tracking_em=0.12))
        self.analysis_empty_hint = QLabel(
            QCoreApplication.translate("StructureTab", "No analysis yet · runs with Autogenerate"))
        self.analysis_empty_hint.setObjectName("AnalysisEmptyHint")
        self.analysis_empty_hint.setFont(mono_font(8))
        self.analysis_empty_hint.setProperty("role", "micro")
        self.analysis_empty_hint.setWordWrap(True)
        layout.addWidget(self.analysis_empty_hint)

        self.analysis_energy = AnalysisRow(QCoreApplication.translate("StructureTab", "Energy"))
        self.analysis_vocals = AnalysisRow(QCoreApplication.translate("StructureTab", "Vocals"))
        self.analysis_contrast = AnalysisRow(QCoreApplication.translate("StructureTab", "Contrast"))
        self._analysis_rows = (self.analysis_energy, self.analysis_vocals,
                               self.analysis_contrast)
        for analysis_row in self._analysis_rows:
            analysis_row.hide()
            layout.addWidget(analysis_row)
        return section

    def _style_inspector_chrome(self, tokens: dict) -> None:
        """Token-read chrome of the inspector: section hairlines and the
        segment row boxes. The timecode warning tint rides the theme's
        QLineEdit[state="invalid"] rule, no widget-local styling."""
        for divider in self._inspector_dividers:
            divider.setStyleSheet(
                f"background-color: {tokens['border']}; border: none;")
        for host in self._inspector_segment_hosts:
            host.setStyleSheet(
                f"QWidget#InspectorSegmentGroup {{"
                f" border: 1px solid {tokens['border']}; }}")

    # ------------------------------------------------------------------
    # SONG + AFTER THE SONG sections (the open song's setlist entry)
    # ------------------------------------------------------------------
    def _open_entry(self):
        """The open song's setlist entry, or None (unlisted song /
        no song)."""
        for entry in self.config.setlist.entries:
            if entry.song == self.current_song_name:
                return entry
        return None

    def _refresh_entry_sections(self):
        """Load the open song's setlist entry into the SONG and AFTER
        THE SONG sections (signal-blocked: pure model read)."""
        name = self.current_song_name or "-"
        self.song_caption.setText(QCoreApplication.translate("StructureTab", "Song · {0}").format(name))
        entry = self._open_entry()
        listed = entry is not None
        self.trigger_host.setVisible(listed)
        self.song_unlisted_hint.setVisible(not listed)
        self.pause_section.setVisible(listed)
        if not listed:
            return

        trigger = entry.trigger
        for mode, btn in self.trigger_buttons.items():
            btn.blockSignals(True)
            btn.setChecked(mode == trigger.mode)
            btn.blockSignals(False)
        for spin, value in ((self.trigger_value_spin, trigger.value),
                            (self.trigger_channel_spin, trigger.channel)):
            spin.blockSignals(True)
            spin.setValue(value)
            spin.blockSignals(False)
        self.trigger_timecode_edit.setText(trigger.timecode)
        self._set_timecode_invalid(False)
        self._update_trigger_editors(trigger)

        pause = entry.pause_after
        self.pause_mode_chip.setText(
            f"{pause_mode_text(pause.mode)} ↓")
        self.pause_level_row.setVisible(pause.mode == "warm_white")
        self.pause_level_spin.blockSignals(True)
        self.pause_level_spin.setValue(pause.level)
        self.pause_level_spin.blockSignals(False)
        for until, btn in self.pause_until_buttons.items():
            btn.blockSignals(True)
            btn.setChecked(until == pause.until)
            btn.blockSignals(False)
        self.pause_duration_spin.setVisible(pause.until == "duration")
        self.pause_duration_spin.blockSignals(True)
        self.pause_duration_spin.setValue(int(round(pause.duration_s)))
        self.pause_duration_spin.blockSignals(False)

    def _update_trigger_editors(self, trigger) -> None:
        """Show the value editors that belong to the trigger mode."""
        mode = trigger.mode
        midi = mode in ("midi_pc", "midi_note")
        self.trigger_value_spin.setVisible(midi)
        self.trigger_value_spin.setPrefix(
            "PC#" if mode == "midi_pc" else "")
        self.trigger_note_label.setVisible(mode == "midi_note")
        self.trigger_note_label.setText(
            midi_note_name(trigger.value) if mode == "midi_note" else "")
        self.trigger_channel_caption.setVisible(midi)
        self.trigger_channel_spin.setVisible(midi)
        self.trigger_timecode_edit.setVisible(mode in ("mtc", "smpte"))
        hint = TRIGGER_MODE_HINTS.get(mode, "")
        if hint:
            hint = QCoreApplication.translate("StructureTab", hint)
        self.trigger_mode_hint.setVisible(bool(hint))
        self.trigger_mode_hint.setText(hint)

    def _on_trigger_mode_selected(self, mode: str):
        entry = self._open_entry()
        if entry is None or entry.trigger.mode == mode:
            return
        entry.trigger.mode = mode
        self._update_trigger_editors(entry.trigger)
        self._refresh_setlist_rail()   # trigger lines update live
        self._auto_save()

    def _on_trigger_value_changed(self, value: int):
        entry = self._open_entry()
        if entry is None:
            return
        entry.trigger.value = value
        self._refresh_setlist_rail()
        self._auto_save()

    def _on_trigger_channel_changed(self, channel: int):
        entry = self._open_entry()
        if entry is None:
            return
        entry.trigger.channel = channel
        self._refresh_setlist_rail()
        self._auto_save()

    def _on_trigger_timecode_edited(self):
        """Loose HH:MM:SS:FF validation: invalid input keeps the old
        value and tints the field (quiet warning, no popup)."""
        entry = self._open_entry()
        if entry is None:
            return
        text = self.trigger_timecode_edit.text().strip()
        if text and not TIMECODE_RE.match(text):
            self.trigger_timecode_edit.setText(entry.trigger.timecode)
            self._set_timecode_invalid(True)
            return
        self._set_timecode_invalid(False)
        if text == entry.trigger.timecode:
            return
        entry.trigger.timecode = text
        self._refresh_setlist_rail()
        self._auto_save()

    def _set_timecode_invalid(self, invalid: bool) -> None:
        """The quiet warning tint on the timecode field: the ``state``
        property drives the theme's QLineEdit[state="invalid"] rule.
        Property selectors are only re-evaluated on repolish, so
        unpolish/polish after changing it."""
        self._timecode_invalid = invalid
        edit = self.trigger_timecode_edit
        edit.setProperty("state", "invalid" if invalid else "")
        edit.setToolTip(
            QCoreApplication.translate("StructureTab", "Timecode must be HH:MM:SS:FF · kept the previous value")
            if invalid else QCoreApplication.translate("StructureTab", "MTC/SMPTE start time (HH:MM:SS:FF)"))
        edit.style().unpolish(edit)
        edit.style().polish(edit)

    def _build_pause_mode_menu(self) -> QMenu:
        """The pause-look mode menu: one checkable action per
        PauseLook.mode, the entry's current one checked."""
        menu = QMenu(self)
        entry = self._open_entry()
        current = entry.pause_after.mode if entry else ""
        for mode in PAUSE_MODE_TEXTS:
            action = menu.addAction(pause_mode_text(mode).upper())
            action.setCheckable(True)
            action.setChecked(mode == current)
            action.triggered.connect(
                lambda checked, m=mode: self._set_pause_mode(m))
        return menu

    def _on_pause_mode_chip_clicked(self):
        menu = self._build_pause_mode_menu()
        menu.popup(QCursor.pos())

    def _set_pause_mode(self, mode: str):
        entry = self._open_entry()
        if entry is None or entry.pause_after.mode == mode:
            return
        entry.pause_after.mode = mode
        self._refresh_setlist_rail()   # pause rows + chip/level update
        self._auto_save()

    def _on_pause_level_changed(self, level: int):
        entry = self._open_entry()
        if entry is None:
            return
        entry.pause_after.level = level
        self._refresh_setlist_rail()
        self._auto_save()

    def _on_pause_until_selected(self, until: str):
        entry = self._open_entry()
        if entry is None or entry.pause_after.until == until:
            return
        entry.pause_after.until = until
        self._refresh_setlist_rail()
        self._auto_save()

    def _on_pause_duration_changed(self, seconds: int):
        entry = self._open_entry()
        if entry is None:
            return
        entry.pause_after.duration_s = float(seconds)
        self._refresh_setlist_rail()
        self._auto_save()

    def _create_title_row(self) -> QHBoxLayout:
        """The song title row (mock centre column, top): the open
        song's name in condensed display caps with the mono meta line
        ("120.0 BPM · 4/4 · 48 BARS · 01:33") under it, then the LOCK,
        RENAME and DELETE outline chips.

        The old SHOW combo row is gone: the setlist rail is the song
        selector. The combo object itself stays alive but hidden - it
        remains the single source of song-switching truth (rail cards
        call setCurrentText, gui.py rebinds through it)."""
        self.show_combo = QComboBox(self)
        self.show_combo.hide()

        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)

        self.song_title = DisplayLabel(QCoreApplication.translate("StructureTab", "No song"), point_size=19,
                                       weight=QFont.Weight.ExtraBold,
                                       tracking_em=0.04)
        self.song_title.setObjectName("SongTitle")

        self.song_meta = QLabel("")
        self.song_meta.setObjectName("SongMeta")
        self.song_meta.setFont(mono_font(9))
        self.song_meta.setProperty("role", "micro")
        # Under the name, not beside it: at 1280 px the buttons leave no
        # room for both, and the duration was cut off. Both may be cut by
        # an extreme name instead of sliding under the buttons.
        self.song_title.setMinimumWidth(1)
        self.song_meta.setMinimumWidth(1)
        text = QVBoxLayout()
        text.setSpacing(0)
        text.addWidget(self.song_title)
        text.addWidget(self.song_meta)
        row.addLayout(text, 1)

        self.lock_song_btn = QPushButton(QCoreApplication.translate("StructureTab", "LOCK"))
        self.lock_song_btn.setObjectName("LockSongChip")
        self.lock_song_btn.setCheckable(True)
        self.lock_song_btn.setProperty("role", "cta-outline")
        self.lock_song_btn.setToolTip(
            QCoreApplication.translate("StructureTab", "Lock this song against timeline and structure edits · "
            "playback, export and mute/solo stay live"))
        self.lock_song_btn.toggled.connect(self._on_lock_toggled)
        self.rename_show_btn = QPushButton(QCoreApplication.translate("StructureTab", "RENAME"))
        self.rename_show_btn.setObjectName("RenameSongChip")
        self.rename_show_btn.setProperty("role", "cta-outline")
        self.rename_show_btn.setToolTip(QCoreApplication.translate("StructureTab", "Rename this song"))
        self.delete_show_btn = QPushButton(QCoreApplication.translate("StructureTab", "DELETE"))
        self.delete_show_btn.setObjectName("DeleteSongChip")
        self.delete_show_btn.setProperty("role", "destructive-outline")
        self.delete_show_btn.setProperty("caps", "true")
        self.delete_show_btn.setToolTip(
            QCoreApplication.translate("StructureTab", "Delete this song and its setlist entries"))
        chip_font = display_font(10, QFont.Weight.DemiBold,
                                 tracking_em=0.08)
        metrics = QFontMetrics(chip_font)
        for chip in (self.lock_song_btn, self.rename_show_btn,
                     self.delete_show_btn):
            chip.setFont(chip_font)
            chip.setCursor(Qt.CursorShape.PointingHandCursor)
            # Width from the font's own metrics (+ theme padding slack)
            # so the caps never clip inside the content rect.
            chip.setFixedWidth(
                metrics.horizontalAdvance(chip.text()) + 36)
            row.addWidget(chip)

        return row

    # -- Song lock (v1.5) ---------------------------------------------------

    def _locked(self) -> bool:
        return bool(self.current_show is not None
                    and getattr(self.current_show, "locked", False))

    def refresh_lock_ui(self) -> None:
        """Public: re-derive every lock-driven enable state (called by
        the Shows tab when its LOCK chip toggles, and internally)."""
        self._update_title_row()
        self._refresh_inspector()

    def _on_lock_toggled(self, checked: bool) -> None:
        if self.current_show is None:
            return
        self.current_show.locked = bool(checked)
        delegate = self._shows_tab_delegate()
        if delegate is not None and hasattr(delegate, "mark_config_dirty"):
            delegate.mark_config_dirty()
        if delegate is not None and hasattr(delegate, "_refresh_lock_ui"):
            delegate._refresh_lock_ui()
        self.refresh_lock_ui()

    def _flash_locked(self) -> None:
        flash_locked(self)

    def _watch_locked_controls(self) -> None:
        """A click on what the lock has switched off gets its answer."""
        self.song_lock_button = self.lock_song_btn
        self._locked_controls = LockedControls(self, self._locked)
        self._locked_controls.watch(
            self.rename_show_btn, self.delete_show_btn, self.add_part_tile,
            self.autogen_btn, self.load_audio_btn, self.part_name_edit,
            self.bpm_spin, self.signature_widget, self.bars_spin,
            self.transition_combo, self.part_color_btn, self.move_left_btn,
            self.move_right_btn, self.delete_part_btn)

    def _update_title_row(self):
        """Song name + the mono meta line: the leading part's tempo and
        signature, then the song totals (the S2a duration math)."""
        has_song = self.current_show is not None
        locked = self._locked()
        self.lock_song_btn.blockSignals(True)
        self.lock_song_btn.setChecked(locked)
        self.lock_song_btn.blockSignals(False)
        self.lock_song_btn.setEnabled(has_song)
        if not locked:
            clear_locked_note(self)
        self.rename_show_btn.setEnabled(has_song and not locked)
        self.delete_show_btn.setEnabled(has_song and not locked)
        # Lock-only gating: with no song these stay enabled as before
        # (their handlers own the "No Song Selected" warning - pinned
        # behavior).
        for widget_name in ("add_part_tile", "autogen_btn",
                            "load_audio_btn"):
            widget = getattr(self, widget_name, None)
            if widget_name == "autogen_btn" and self._autogen_running():
                continue           # stays GENERATING... until the run ends
            if widget is not None:
                widget.setEnabled(not locked)
        if not has_song:
            self.song_title.setText(QCoreApplication.translate("StructureTab", "No song"))
            self.song_title.setToolTip("")
            self.song_meta.setText(QCoreApplication.translate("StructureTab", "no song loaded"))
            return
        self.song_title.setText(self.current_song_name)
        self.song_title.setToolTip(self.current_song_name)
        parts = self.current_show.parts
        count, total_bars, total = self._total_bars_and_duration()
        if parts:
            lead = parts[0]
            self.song_meta.setText(
                QCoreApplication.translate("StructureTab", "{0:.1f} BPM · {1} · {2} BARS · {3}").format(lead.bpm, lead.signature, total_bars, format_clock(total)))
        else:
            self.song_meta.setText(QCoreApplication.translate("StructureTab", "0 BARS · 00:00"))

    MASTER_HEADER_WIDTH = 150

    def _build_master_grid_header(self) -> QWidget:
        """The mock's 150px header column beside the master grid:
        a "MASTER · N BARS" cell for the parts band and an "AUDIO" +
        filename + LOAD cell for the waveform row.

        Cell heights mirror the row heights TimelineGrid just fixed on
        the master/audio stripes, so the cells stay row-aligned without
        touching timeline_ui. Must run after set_master/set_audio_lane.
        """
        host = QWidget()
        host.setObjectName("MasterGridHeaderCol")
        host.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        host.setFixedWidth(self.MASTER_HEADER_WIDTH)
        self._grid_header_col = host
        column = QVBoxLayout(host)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(2)   # TimelineGrid's row spacing

        self._master_header_cell = QWidget()
        self._master_header_cell.setFixedHeight(
            max(self.master_timeline.timeline_widget.maximumHeight(), 26))
        master_layout = QVBoxLayout(self._master_header_cell)
        master_layout.setContentsMargins(10, 8, 10, 8)
        master_layout.setSpacing(0)
        master_layout.addWidget(self.grid_caption)   # "MASTER · N BARS"
        master_layout.addStretch(1)
        column.addWidget(self._master_header_cell)

        self._audio_header_cell = QWidget()
        self._audio_header_cell.setFixedHeight(
            max(self.audio_lane.timeline_widget.maximumHeight(), 26))
        audio_layout = QVBoxLayout(self._audio_header_cell)
        audio_layout.setContentsMargins(10, 8, 10, 8)
        audio_layout.setSpacing(4)
        audio_layout.addWidget(MicroLabel(QCoreApplication.translate("StructureTab", "Audio"), point_size=8,
                                          tracking_em=0.12))
        self.audio_header_file = QLabel("-")
        self.audio_header_file.setObjectName("AudioHeaderFile")
        self.audio_header_file.setFont(mono_font(8))
        self.audio_header_file.setProperty("role", "micro")
        audio_layout.addWidget(self.audio_header_file)
        self.load_audio_btn = QPushButton(QCoreApplication.translate("StructureTab", "LOAD..."))
        self.load_audio_btn.setObjectName("LoadAudioChip")
        self.load_audio_btn.setProperty("role", "cta-outline")
        self.load_audio_btn.setProperty("density", "compact")
        load_font = display_font(8, QFont.Weight.DemiBold,
                                 tracking_em=0.08)
        self.load_audio_btn.setFont(load_font)
        self.load_audio_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.load_audio_btn.setToolTip(QCoreApplication.translate("StructureTab", "Load an audio file for this song"))
        self.load_audio_btn.setFixedWidth(
            QFontMetrics(load_font).horizontalAdvance(
                self.load_audio_btn.text()) + 24)
        audio_layout.addWidget(self.load_audio_btn, 0,
                               Qt.AlignmentFlag.AlignLeft)
        audio_layout.addStretch(1)
        column.addWidget(self._audio_header_cell)

        column.addStretch(1)
        self._style_master_grid_header()
        return host

    def _style_master_grid_header(self):
        """Hairline chrome of the master grid frame + header column
        (token-read, so it follows theme switches)."""
        tokens = self._tokens or active_tokens()
        self._grid_frame.setStyleSheet(
            f"QWidget#MasterGridFrame {{"
            f" border: 1px solid {tokens['border']}; }}")
        self._grid_header_col.setStyleSheet(
            f"QWidget#MasterGridHeaderCol {{"
            f" background-color: {tokens['panel']};"
            f" border-right: 1px solid {tokens['border']}; }}")

    def _set_audio_header_file(self, name: str):
        """Filename readout in the AUDIO header cell, middle-elided to
        the cell width (QLabel does not elide on its own); the tooltip
        carries the full name."""
        name = name or "-"
        metrics = QFontMetrics(self.audio_header_file.font())
        self.audio_header_file.setText(metrics.elidedText(
            name, Qt.TextElideMode.ElideMiddle,
            self.MASTER_HEADER_WIDTH - 24))
        self.audio_header_file.setToolTip("" if name == "-" else name)

    def _on_load_audio_clicked(self):
        """LOAD... in the AUDIO header cell: same flow as the audio
        lane's own (hidden) load button - file dialog, background load,
        then the grid-level audio_file_changed signal bundles the file
        next to the config."""
        if self._locked():
            self._flash_locked()
            return
        file_path, _ = QFileDialog.getOpenFileName(
            self, QCoreApplication.translate("StructureTab", "Select Audio File"), "",
            QCoreApplication.translate("StructureTab", "Audio Files")
            + " (*.wav *.mp3 *.flac *.ogg);;"
            + QCoreApplication.translate("StructureTab", "All Files")
            + " (*)")
        if file_path:
            self.audio_lane.load_audio_file(file_path, force=True)

    def _create_playback_controls(self):
        """Compact transport row under the master grid: play/stop, the
        time readout and the position slider. Kept (the reference
        screen has no transport) because it is the only way to audition
        a song from this tab."""
        controls = QHBoxLayout()
        controls.setSpacing(10)

        # Playback buttons (transport — colors from active theme via role props).
        self.play_btn = QPushButton(QCoreApplication.translate("StructureTab", "Play"))
        # 70px floor (the English layout); a longer translation widens
        # the button instead of clipping its label (CLAUDE.md glyph rule).
        self.play_btn.setFixedWidth(_width_for_texts(
            self.play_btn, 70,
            (("Play", QCoreApplication.translate("StructureTab", "Play")),
             ("Pause", QCoreApplication.translate("StructureTab", "Pause")))))
        self.play_btn.setProperty("role", "success")
        controls.addWidget(self.play_btn)

        self.stop_btn = QPushButton(QCoreApplication.translate("StructureTab", "Stop"))
        self.stop_btn.setFixedWidth(_width_for_texts(
            self.stop_btn, 70,
            (("Stop", QCoreApplication.translate("StructureTab", "Stop")),)))
        self.stop_btn.setProperty("role", "destructive")
        controls.addWidget(self.stop_btn)

        controls.addSpacing(20)

        # Time display — styled by `#TimeReadout` rule in the active theme
        # (16px mono + 8px padding per side: 100px clipped the last digit
        # on Windows metrics, 120px fits "00:00.00" with slack).
        self.time_label = QLabel("00:00.00")
        self.time_label.setObjectName("TimeReadout")
        self.time_label.setFixedWidth(120)
        controls.addWidget(self.time_label)

        controls.addSpacing(10)

        # Position slider
        self.position_slider = QSlider(Qt.Orientation.Horizontal)
        self.position_slider.setRange(0, 1000)
        self.position_slider.setValue(0)
        controls.addWidget(self.position_slider, 1)

        # Total time display
        self.total_time_label = QLabel("/ 00:00")
        self.total_time_label.setObjectName("TimeReadoutSecondary")
        controls.addWidget(self.total_time_label)

        return controls

    def connect_signals(self):
        """Connect widget signals."""
        self._watch_locked_controls()
        # Song switching (hidden combo: rail cards + gui.py drive it)
        self.show_combo.currentTextChanged.connect(self._on_show_changed)

        # Title row chips
        self.rename_show_btn.clicked.connect(self._rename_show)
        self.delete_show_btn.clicked.connect(self._delete_show)

        # Action strip
        self.autogen_btn.clicked.connect(self._on_autogenerate)

        # Master grid header
        self.load_audio_btn.clicked.connect(self._on_load_audio_clicked)

        # Parts strip buttons
        self.add_part_tile.clicked.connect(self._add_new_part)
        self.delete_part_btn.clicked.connect(self._delete_part)

        # Setlist rail: + SONG reuses the new-song flow (which also
        # appends the setlist entry).
        self.add_song_tile.clicked.connect(self._create_new_show)

        # Part inspector editors (act on the selected part)
        self.part_name_edit.textEdited.connect(self._on_part_name_edited)
        self.bpm_spin.valueChanged.connect(self._on_bpm_changed)
        self.signature_widget.valueChanged.connect(self._on_signature_changed)
        self.bars_spin.valueChanged.connect(self._on_bars_changed)
        self.transition_combo.currentTextChanged.connect(
            self._on_transition_changed)
        self.part_color_btn.colorChanged.connect(self._on_color_changed)
        self.move_left_btn.clicked.connect(lambda: self._move_part(-1))
        self.move_right_btn.clicked.connect(lambda: self._move_part(1))

        # Playback controls
        self.play_btn.clicked.connect(self._toggle_playback)
        self.stop_btn.clicked.connect(self._stop_playback)
        self.position_slider.sliderPressed.connect(self._on_position_slider_pressed)
        self.position_slider.sliderReleased.connect(self._on_position_slider_released)
        self.position_slider.valueChanged.connect(self._on_position_slider_changed)

        # TimelineGrid is the single source of truth for playhead/zoom/audio.
        self.timeline_grid.playhead_moved.connect(self._on_playhead_moved)
        self.timeline_grid.zoom_changed.connect(self._sync_zoom)
        self.timeline_grid.audio_file_changed.connect(self._on_audio_file_loaded)

    def _sync_zoom(self, zoom_factor: float):
        """Apply zoom to every stripe via the grid."""
        self.timeline_grid.set_zoom_factor(zoom_factor)

    def _on_playhead_moved(self, position: float):
        """Handle playhead position change from timeline click."""
        self.playhead_position = position

        # Update master timeline playhead
        self.master_timeline.set_playhead_position(position)

        # Update audio lane playhead
        self.audio_lane.set_playhead_position(position)

    def _recalculate_structure(self):
        """Recalculate timing for all parts."""
        if not self.current_show or not self.current_show.parts:
            self.song_structure = None
            return

        self.song_structure = SongStructure()
        self.song_structure.load_from_show_parts(self.current_show.parts)

    def _rebuild_parts_strip(self):
        """Rebuild card + chip widgets from the current show's parts.

        The chip after card N shows part N's transition (the mockup's
        "TRANSITION OUT" semantic); the last part's transition only
        appears in the inspector."""
        # Recalculate durations first (cards show them via the inspector)
        self._recalculate_structure()

        # Detach the persistent add tile, clear everything else.
        while self.parts_row.count():
            item = self.parts_row.takeAt(0)
            widget = item.widget()
            if widget is self.add_part_tile:
                continue
            if widget:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()
        self._cards = []
        self._chips = []

        parts = self.current_show.parts if self.current_show else []
        if self._selected_index >= len(parts):
            self._selected_index = len(parts) - 1

        for i in range(len(parts)):
            if i > 0:
                # The chip between cards i-1 and i carries part i-1's
                # transition out and opens the transition menu on click.
                chip = TransitionChip(i - 1)
                chip.clicked.connect(self._on_transition_chip_clicked)
                self._chips.append(chip)
                self.parts_row.addSpacing(6)
                self.parts_row.addWidget(
                    chip, 0, Qt.AlignmentFlag.AlignVCenter)
                self.parts_row.addSpacing(6)
            card = PartCard(i)
            card.clicked.connect(self._select_part)
            card.reorder_requested.connect(self._reorder_part)
            self._cards.append(card)
            self.parts_row.addWidget(card)

        self.parts_row.addSpacing(14)
        self.parts_row.addWidget(self.add_part_tile, 0,
                                 Qt.AlignmentFlag.AlignVCenter)
        self.add_part_tile.show()
        self.parts_row.addStretch(1)

        self._refresh_cards()
        self._refresh_inspector()

    def _refresh_cards(self):
        """Push part data into the existing cards and chips."""
        parts = self.current_show.parts if self.current_show else []
        tokens = self._tokens or active_tokens()
        for i, card in enumerate(self._cards):
            if i < len(parts):
                card.update_data(parts[i], i == self._selected_index,
                                 i == self._playing_index, tokens)
        for i, chip in enumerate(self._chips):
            if i < len(parts):
                # The chip after card N carries part N's transition out.
                # Literal model value + the ↓ menu indicator.
                chip.setText(f"{parts[i].transition} ↓")
        self._update_title_row()
        self._update_grid_caption()
        self._update_status_strip()
        # Part edits change song durations; keep the rail readouts live.
        self._refresh_setlist_rail()

    def _total_bars_and_duration(self):
        parts = self.current_show.parts if self.current_show else []
        total_bars = sum(p.num_bars for p in parts)
        total = (self.song_structure.get_total_duration()
                 if self.song_structure else 0.0)
        return len(parts), total_bars, total

    def _update_grid_caption(self):
        """The MASTER header cell ("MASTER · N BARS"); the total
        duration lives in the title row's meta line now."""
        count, total_bars, total = self._total_bars_and_duration()
        if not count:
            self.grid_caption.setText(QCoreApplication.translate("StructureTab", "Master"))
            return
        self.grid_caption.setText(QCoreApplication.translate("StructureTab", "Master · {0} bars").format(total_bars))

    def _update_status_strip(self):
        count, total_bars, total = self._total_bars_and_duration()
        if count == 1:
            summary = QCoreApplication.translate(
                "StructureTab", "1 part · {0} bars · {1}").format(
                    total_bars, format_clock(total))
        else:
            summary = QCoreApplication.translate(
                "StructureTab", "{0} parts · {1} bars · {2}").format(
                    count, total_bars, format_clock(total))
        self.status_summary.setText(summary)

    # ------------------------------------------------------------------
    # Action strip: audio readout + autogenerate
    # ------------------------------------------------------------------
    def _generation_report(self):
        """The most recent autogen GenerationReport, if a sibling Shows
        tab holds one. Read-only lookup - nothing is stored on the model,
        so the AUDIO ANALYSIS rows fall back to their placeholder."""
        if getattr(self, "_autogen_report", None) is not None:
            return self._autogen_report
        window = self.window()
        shows_tab = getattr(window, "shows_tab", None) if window else None
        return getattr(shows_tab, "_generation_report", None)

    def _section_report(self, part: ShowPart):
        """The SectionReport for the selected part. Names may repeat, so
        the section at the part's own place comes first, then the name
        (parts moved since the run), then the place alone."""
        report = self._generation_report()
        sections = getattr(report, "sections", None) or []
        if not sections:
            return None
        target = (part.name or "").strip().lower()
        index = self._selected_index
        at_index = sections[index] if 0 <= index < len(sections) else None
        for section in ([at_index] if at_index else []) + list(sections):
            if (getattr(section, "name", "") or "").strip().lower() == target:
                return section
        return at_index

    def _update_audio_readout(self):
        """Mono "<file>.wav · mm:ss" plus the green ANALYZED word once an
        autogen analysis has run for this session."""
        path = ""
        if self.current_show and self.current_show.timeline_data:
            path = self.current_show.timeline_data.audio_file_path or ""

        if not path:
            self.audio_readout.setText(QCoreApplication.translate("StructureTab", "no audio loaded"))
            self._audio_readout_has_file = False
            self.audio_status.hide()
            self._set_audio_header_file("-")
            self._style_action_strip()
            return

        duration = 0.0
        audio_file = self.audio_lane.get_audio_file()
        if audio_file is not None:
            duration = float(getattr(audio_file, "duration", 0.0) or 0.0)
        if duration <= 0.0 and self.song_structure:
            duration = self.song_structure.get_total_duration()

        self.audio_readout.setText(
            f"{os.path.basename(path)} · {format_clock(duration)} ·")
        self._audio_readout_has_file = True
        self.audio_status.setVisible(self._generation_report() is not None)
        self._set_audio_header_file(os.path.basename(path))
        self._style_action_strip()

    def _shows_tab_delegate(self):
        """A sibling Shows/Timeline tab that owns the autogen flow (it is
        where generated lanes become lane widgets)."""
        window = self.window()
        shows_tab = getattr(window, "shows_tab", None) if window else None
        if shows_tab is not None and hasattr(shows_tab, "_on_autogenerate"):
            return shows_tab
        return None

    def _sync_shows_tab(self):
        """The song was written to: let the Shows tab, which holds its
        own copy of the open song, catch up."""
        delegate = self._shows_tab_delegate()
        if delegate is not None and hasattr(delegate, "sync_from_config"):
            delegate.sync_from_config()

    def _store_audio_reference(self, stored: str):
        """Write the open song's audio reference. Every finished decode
        lands here, also of a song that was merely opened. The Shows
        tab hears of it either way: a missing file that was loaded again
        keeps its name."""
        if self.current_show.timeline_data is None:
            self.current_show.timeline_data = TimelineData()
        self.current_show.timeline_data.audio_file_path = stored
        self._sync_shows_tab()

    def _autogen_running(self) -> bool:
        """A run is in flight: its worker is still running, or its
        result is queued but not handled yet."""
        if getattr(self, "_autogen_job", None) is not None:
            return True
        worker = getattr(self, "_autogen_worker", None)
        return worker is not None and worker.isRunning()

    def _on_autogen_thread_done(self):
        """QThread.finished of the autogen worker: the safety net for a
        run that ended without delivering a result or an error, so the
        button never stays stuck on GENERATING..."""
        if self.sender() is not self._autogen_worker:
            return
        if self._autogen_job is not None:
            self._autogen_job = None
            self._reset_autogen_button()

    def _on_autogenerate(self):
        """Run the same AutogenDialog flow the Timeline tab exposes.

        Preference order: hand off to the sibling Shows tab (its lane
        widgets consume the result), else let a connected shell handle
        ``autogenerate_requested``, else run the dialog + worker here and
        write the lanes into the show's timeline data.
        """
        if self._locked():
            self._flash_locked()
            return
        if self._autogen_running():
            # One run at a time: replacing the worker reference would
            # let Python destroy a QThread that is still running.
            return
        if not self.current_show:
            QMessageBox.warning(self, QCoreApplication.translate("StructureTab", "No Song Selected"),
                                QCoreApplication.translate("StructureTab", "Please select a song first."))
            return

        delegate = self._shows_tab_delegate()
        # The Shows tab generates for ITS open song, which is another one
        # while a running show or an armed chase keeps it from following.
        if delegate is not None and self.current_song_name == getattr(
                delegate, "current_song_name", self.current_song_name):
            delegate._on_autogenerate()
            self._update_audio_readout()
            return

        if self.receivers(self.autogenerate_requested) > 0:
            self.autogenerate_requested.emit(self.current_song_name)
            return

        self._open_autogen_dialog()

    def _autogen_audio_path(self):
        """Absolute path of the current show's audio file, or None."""
        path = self.audio_lane.get_audio_file_path()
        if not path:
            return None
        if not os.path.isabs(path):
            bundle_dir = self.config.audio_bundle_dir()
            if not bundle_dir:
                return None
            path = os.path.join(bundle_dir, path)
        return path if os.path.exists(path) else None

    def _open_autogen_dialog(self):
        """Self-contained autogen path: same dialog + worker as the
        Timeline tab, result written into ``show.timeline_data.lanes``
        (the Timeline tab picks them up on its next refresh)."""
        from PyQt6.QtWidgets import QDialog
        from gui.dialogs.autogen_dialog import (
            AutogenDialog, AutogenJob, AutogenWorker)

        show = self.current_show
        if not show.parts:
            QMessageBox.warning(self, QCoreApplication.translate("StructureTab", "No Song Structure"),
                                QCoreApplication.translate("StructureTab", "Add song parts before generating the song."))
            return
        if not self.config.groups:
            QMessageBox.warning(self, QCoreApplication.translate("StructureTab", "No Fixture Groups"),
                                QCoreApplication.translate("StructureTab", "Define fixture groups in the Fixtures tab "
                                "first."))
            return
        audio_path = self._autogen_audio_path()
        if not audio_path:
            QMessageBox.warning(self, QCoreApplication.translate("StructureTab", "No Audio File"),
                                QCoreApplication.translate("StructureTab", "Load an audio file for this song first."))
            return

        dialog = AutogenDialog(self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return

        self._recalculate_structure()
        song_structure = self.song_structure or SongStructure()

        self.autogen_btn.setEnabled(False)
        self.autogen_btn.setText(QCoreApplication.translate("StructureTab", "GENERATING..."))
        # Bound to THIS song, reading a snapshot: the user may switch
        # songs or edit the rig while the worker runs.
        self._autogen_job = AutogenJob(self.config, show)
        self._autogen_worker = AutogenWorker(
            audio_path, song_structure, self._autogen_job.snapshot,
            dialog.result_config, dialog.result_key_signature,
            dialog.result_palette,
        )
        self._autogen_worker.generated.connect(self._on_autogen_finished)
        self._autogen_worker.error.connect(self._on_autogen_error)
        self._autogen_worker.finished.connect(self._on_autogen_thread_done)
        self._autogen_worker.start()

    def _reset_autogen_button(self):
        """Back from GENERATING... on every exit path of a run."""
        self.autogen_btn.setText(QCoreApplication.translate("StructureTab", "AUTOGEN"))
        self.autogen_btn.setEnabled(not self._locked())

    def _on_autogen_finished(self, lanes, report=None):
        """Store generated lanes on the song the run was launched for
        (the Timeline tab renders them) and keep the report for the
        AUDIO ANALYSIS rows when that song is the open one."""
        job, self._autogen_job = self._autogen_job, None
        self._reset_autogen_button()
        song_name = job.song_name(self.config) if job is not None else None
        if song_name is None:
            QMessageBox.information(
                self, QCoreApplication.translate("StructureTab", "Autogenerate"),
                QCoreApplication.translate("StructureTab", "The song this generation was started for is no longer "
                "in the project. The result was discarded."))
            return
        song = job.song
        if getattr(song, "locked", False):
            if song is self.current_show:
                self._flash_locked()
            else:
                say_lanes_dropped(self, song_name)
            return
        from config.models import LightLane

        is_current = song is self.current_show
        if is_current:
            self._autogen_report = report
        if not lanes:
            QMessageBox.information(self, QCoreApplication.translate("StructureTab", "Autogenerate"),
                                    QCoreApplication.translate("StructureTab", "No lanes were generated. Check fixture "
                                    "groups and song structure."))
            return
        if song.timeline_data is None:
            song.timeline_data = TimelineData()
        new_lanes = []
        for lane_data in lanes:
            lane = LightLane(lane_data.name)
            lane.fixture_targets = lane_data.fixture_targets
            lane.light_blocks = lane_data.light_blocks
            new_lanes.append(lane)
        # Edits still pending on the Shows tab go in first, so that they
        # are what gets replaced and not what wins later.
        delegate = self._shows_tab_delegate()
        if delegate is not None and hasattr(delegate, "save_to_config"):
            delegate.save_to_config()
        song.timeline_data.lanes = new_lanes
        job.adopt_new_spots()
        self._sync_shows_tab()
        self._auto_save()
        if is_current:
            self._refresh_inspector()
            self._update_audio_readout()
        where = "" if is_current else QCoreApplication.translate("StructureTab", " for \"{0}\"").format(song_name)
        QMessageBox.information(
            self, QCoreApplication.translate("StructureTab", "Autogenerate"),
            QCoreApplication.translate("StructureTab", "Generated {0} lanes{1}. Open the Timeline tab to review them.").format(len(new_lanes), where))

    def _on_autogen_error(self, error_msg):
        self._autogen_job = None
        self._reset_autogen_button()
        QMessageBox.critical(self, QCoreApplication.translate("StructureTab", "Autogenerate Error"),
                             QCoreApplication.translate("StructureTab", "Generation failed:\n{0}").format(error_msg))

    def _selected_part(self):
        parts = self.current_show.parts if self.current_show else []
        if 0 <= self._selected_index < len(parts):
            return parts[self._selected_index]
        return None

    def _select_part(self, index: int):
        """Select a part card and load it into the inspector."""
        parts = self.current_show.parts if self.current_show else []
        self._selected_index = index if 0 <= index < len(parts) else -1
        self._refresh_cards()
        self._refresh_inspector()

    def _update_stat_tiles(self, part):
        """Push the selected part's read-outs into the 2x2 tile grid."""
        if part is None:
            for tile in self._stat_tiles:
                tile.set_value("-")
            return
        self.stat_bpm.set_value(f"{part.bpm:.1f}")
        self.stat_signature.set_value(part.signature)
        self.stat_bars.set_value(str(part.num_bars))
        self.stat_duration.set_value(f"{part.duration:.1f} s")

    def _update_analysis_rows(self, part):
        """AUDIO ANALYSIS meter bars from the autogen section report
        when one exists; otherwise the honest empty state (the model
        carries no per-part audio features - analysis lives only in the
        session's GenerationReport)."""
        section = self._section_report(part) if part is not None else None
        has_report = section is not None
        self.analysis_empty_hint.setVisible(not has_report)
        for analysis_row in self._analysis_rows:
            analysis_row.setVisible(has_report)
        if not has_report:
            return
        energy = getattr(section, "relative_energy", 0.0)
        vocals = getattr(section, "vocal_presence", 0.0)
        contrast = getattr(section, "spectral_contrast", 0.0)
        strongest = max(energy, vocals, contrast)
        self.analysis_energy.set_value(
            energy, energy_words(energy), leading=(energy == strongest))
        self.analysis_vocals.set_value(
            vocals, vocal_words(vocals),
            leading=(vocals == strongest and vocals > energy))
        self.analysis_contrast.set_value(
            contrast, contrast_words(contrast),
            leading=(contrast == strongest and contrast > energy
                     and contrast > vocals))

    def _refresh_inspector(self):
        """Load the selected part into the inspector editors."""
        part = self._selected_part()
        locked = self._locked()
        editors = (self.part_name_edit, self.bpm_spin, self.signature_widget,
                   self.bars_spin, self.transition_combo, self.part_color_btn,
                   self.move_left_btn, self.move_right_btn,
                   self.delete_part_btn)
        for widget in editors:
            widget.setEnabled(part is not None and not locked)

        self._update_stat_tiles(part)
        self._update_analysis_rows(part)

        if part is None:
            self.inspector_title.setStyleSheet("")
            self.inspector_title.setText(QCoreApplication.translate("StructureTab", "No part selected"))
            self.part_name_edit.setText("")
            return

        self.inspector_title.setText(part.name)
        # Part color is a data color: title tinted widget-locally.
        title_color = QColor(part.color)
        if title_color.isValid():
            self.inspector_title.setStyleSheet(
                f"color: {title_color.name()}; background: transparent;")
        else:
            self.inspector_title.setStyleSheet("")

        for widget in (self.bpm_spin, self.bars_spin, self.transition_combo):
            widget.blockSignals(True)
        self.part_name_edit.setText(part.name)  # textEdited: user-only
        self.bpm_spin.setValue(part.bpm)
        self.signature_widget.set_signature(part.signature)  # blocks itself
        self.bars_spin.setValue(part.num_bars)
        self.transition_combo.setCurrentText(part.transition)
        self.part_color_btn.set_color(part.color)  # emits only on pick
        for widget in (self.bpm_spin, self.bars_spin, self.transition_combo):
            widget.blockSignals(False)

        parts = self.current_show.parts
        locked = self._locked()
        self.move_left_btn.setEnabled(self._selected_index > 0
                                      and not locked)
        self.move_right_btn.setEnabled(
            self._selected_index < len(parts) - 1 and not locked)

    def _add_new_part(self):
        """Add a new part to the current show."""
        if self._locked():
            self._flash_locked()
            return
        if not self.current_show:
            QMessageBox.warning(self, QCoreApplication.translate("StructureTab", "No Song"), QCoreApplication.translate("StructureTab", "Please create or select a song first."))
            return

        # Create new part with default values
        new_part = ShowPart(
            name=f"Part {len(self.current_show.parts) + 1}",
            color="#4CAF50",
            signature="4/4",
            bpm=120.0,
            num_bars=8,
            transition="instant"
        )

        # Add to show
        self.current_show.parts.append(new_part)

        # Select the new part, rebuild the strip, update timelines
        self._selected_index = len(self.current_show.parts) - 1
        self._rebuild_parts_strip()
        self._update_timelines()

        # Auto-save
        self._auto_save()

    def _refresh_selected_card(self):
        """Update the selected part's card (and chips) after an edit."""
        self._refresh_cards()

    def _on_part_name_edited(self, text: str):
        """Handle name edit from the inspector."""
        if self._locked():
            return
        part = self._selected_part()
        if part is None:
            return
        part.name = text
        self.inspector_title.setText(part.name)
        self._recalculate_structure()
        self._refresh_selected_card()
        self._update_timelines()
        self._auto_save()

    def _on_bpm_changed(self, value: float):
        """Handle BPM spinbox change."""
        if self._locked():
            return
        part = self._selected_part()
        if part is None:
            return
        part.bpm = value

        # Recalculate durations and update display
        self._recalculate_structure()
        self._refresh_selected_card()
        self._update_stat_tiles(part)
        self._update_timelines()
        self._auto_save()

    def _on_signature_changed(self, signature: str):
        """Handle time signature widget change."""
        if self._locked():
            return
        part = self._selected_part()
        if part is None:
            return
        part.signature = signature

        # Recalculate durations and update display
        self._recalculate_structure()
        self._refresh_selected_card()
        self._update_stat_tiles(part)
        self._update_timelines()
        self._auto_save()

    def _on_bars_changed(self, value: int):
        """Handle bars spinbox change."""
        if self._locked():
            return
        part = self._selected_part()
        if part is None:
            return
        part.num_bars = value

        # Recalculate durations and update display
        self._recalculate_structure()
        self._refresh_selected_card()
        self._update_stat_tiles(part)
        self._update_timelines()
        self._auto_save()

    def _on_transition_changed(self, transition: str):
        """Handle transition combobox change."""
        if self._locked():
            return
        part = self._selected_part()
        if part is None:
            return
        part.transition = transition
        self._refresh_selected_card()  # chip between cards shows it
        self._auto_save()

    def _transition_options(self) -> list:
        """The transition values on offer - read from the inspector
        combo so chip menu and combo can never drift apart."""
        return [self.transition_combo.itemText(i)
                for i in range(self.transition_combo.count())]

    def _build_transition_menu(self, index: int) -> QMenu:
        """The menu a transition chip opens: one checkable action per
        transition value, the part's current one checked."""
        menu = QMenu(self)
        locked = self._locked()
        if locked:
            say_locked_in_menu(menu)
        parts = self.current_show.parts if self.current_show else []
        current = parts[index].transition if 0 <= index < len(parts) else ""
        for value in self._transition_options():
            action = menu.addAction(value.upper())
            action.setCheckable(True)
            action.setChecked(value == current)
            action.setEnabled(not locked)
            action.triggered.connect(
                lambda checked, v=value, i=index:
                self._set_transition_out(i, v))
        return menu

    def _on_transition_chip_clicked(self, index: int):
        """Open the transition menu under the cursor (popup, not exec:
        non-blocking, and tests can drive the actions directly)."""
        menu = self._build_transition_menu(index)
        menu.popup(QCursor.pos())

    def _set_transition_out(self, index: int, transition: str):
        """Write a transition picked from a chip menu into the model
        (same write path as the inspector combo)."""
        if self._locked():
            self._flash_locked()
            return
        parts = self.current_show.parts if self.current_show else []
        if not (0 <= index < len(parts)):
            return
        parts[index].transition = transition
        if index == self._selected_index:
            self.transition_combo.blockSignals(True)
            self.transition_combo.setCurrentText(transition)
            self.transition_combo.blockSignals(False)
        self._refresh_cards()
        self._auto_save()

    def _on_color_changed(self, color: str):
        """Handle color button change."""
        if self._locked():
            return
        part = self._selected_part()
        if part is None:
            return
        part.color = color

        # Update card tint / top bar, inspector title and timelines
        self._refresh_selected_card()
        self._refresh_inspector()
        self._update_timelines()
        self._auto_save()

    def _move_part(self, delta: int):
        """Reorder: swap the selected part with its neighbor."""
        if self._locked():
            self._flash_locked()
            return
        parts = self.current_show.parts if self.current_show else []
        source = self._selected_index
        target = source + delta
        if not (0 <= source < len(parts) and 0 <= target < len(parts)):
            return
        parts[source], parts[target] = parts[target], parts[source]
        self._selected_index = target
        self._rebuild_parts_strip()
        self._update_timelines()
        self._auto_save()

    def _reorder_part(self, source: int, target: int):
        """Move the part at ``source`` to the slot of the card dropped on
        (``target``). Driven by drag-and-drop between part cards."""
        if self._locked():
            self._flash_locked()
            return
        parts = self.current_show.parts if self.current_show else []
        if not (0 <= source < len(parts)) or source == target:
            return
        part = parts.pop(source)
        target = max(0, min(target, len(parts)))
        parts.insert(target, part)
        self._selected_index = target
        self._rebuild_parts_strip()
        self._update_timelines()
        self._auto_save()

    def _update_timelines(self):
        """Update timeline widgets with current song structure."""
        if self.song_structure:
            self.audio_lane.set_song_structure(self.song_structure)
            self.master_timeline.timeline_widget.set_song_structure(self.song_structure)

    def _update_playing_highlight(self):
        """Emphasize the card whose part contains the playhead."""
        if not self.song_structure or not self.current_show:
            return

        playing = -1
        for i, part in enumerate(self.current_show.parts):
            if part.start_time <= self.playhead_position < part.start_time + part.duration:
                playing = i
                break

        if playing != self._playing_index:
            self._playing_index = playing
            self._refresh_cards()

    def changeEvent(self, event):
        """A theme switch (app.setStyleSheet) lands here as a
        StyleChange: re-run the token pass and rebuild the part cards
        (their data-tinted sheets are built from the token cache)."""
        from PyQt6.QtCore import QEvent
        if (event.type() == QEvent.Type.StyleChange
                and getattr(self, "_tokens", None) is not None
                and active_tokens() is not self._tokens):
            self._apply_tokens()
            self._refresh_cards()
        super().changeEvent(event)

    def _apply_tokens(self):
        """Re-read the active theme's tokens and push them into the
        widget-local (data-colored) chrome."""
        self._tokens = active_tokens()
        for tile in self._stat_tiles + (self.stat_colour,):
            tile.apply_tokens(self._tokens)
        for analysis_row in self._analysis_rows:
            analysis_row.apply_tokens(self._tokens)
        self._style_action_strip()
        self._style_master_grid_header()
        self._style_rail_chrome(self._tokens)
        self._style_inspector_chrome(self._tokens)
        self._refresh_setlist_rail()

    def update_from_config(self):
        """Refresh from configuration."""
        self._apply_tokens()

        # Update show combo
        current = self.show_combo.currentText()
        self.show_combo.blockSignals(True)
        self.show_combo.clear()
        self.show_combo.addItems(sorted(self.config.songs.keys()))

        if current and current in self.config.songs:
            self.show_combo.setCurrentText(current)
        elif self.config.songs:
            self.show_combo.setCurrentIndex(0)

        self.show_combo.blockSignals(False)

        # Rebuild the setlist rail (entries/songs may have changed);
        # _load_show then refreshes the OPEN marker.
        self._rebuild_setlist_rail()

        # Load the current show
        self._load_show(self.show_combo.currentText())

    def _on_show_changed(self, show_name):
        """Handle show selection change."""
        self._load_show(show_name)

        # Notify parent to sync with other tabs
        self._notify_show_selected(show_name)

    def _notify_show_selected(self, show_name: str):
        """Tell the shell which song is open here, after opening,
        creating, renaming or deleting one. window(), not parent(): the
        tab widget owns the tabs."""
        if hasattr(self.window(), 'on_show_selected'):
            self.window().on_show_selected(show_name, 'structure')

    def _create_new_show(self):
        """Create a new show with a dialog.

        No shows-directory gate: since v1.0 the config YAML is the single
        source of truth for shows and ``shows_directory`` is only a
        last-used import/export hint. The old gate silently returned when
        that hint was unset (the normal case), so "+ New" did nothing.
        """
        name, ok = QInputDialog.getText(
            self,
            QCoreApplication.translate("StructureTab", "Create New Song"),
            QCoreApplication.translate("StructureTab", "Enter song name:"),
            text=QCoreApplication.translate("StructureTab", "New Song")
        )

        if ok and name:
            # Check if name already exists
            if name in self.config.songs:
                QMessageBox.warning(
                    self,
                    QCoreApplication.translate("StructureTab", "Name Exists"),
                    QCoreApplication.translate("StructureTab", "A song named '{0}' already exists. Please choose a different name.").format(name),
                    QMessageBox.StandardButton.Ok
                )
                return

            # Create new show with default part
            new_show = Song(
                name=name,
                parts=[
                    ShowPart(
                        name="Intro",
                        color="#4CAF50",
                        signature="4/4",
                        bpm=120.0,
                        num_bars=8,
                        transition="instant"
                    )
                ],
                effects=[],
                timeline_data=TimelineData()
            )

            # Add to config
            self.config.songs[name] = new_show

            # Append the setlist entry (manual trigger, hold-last pause
            # look - the SetlistEntry defaults) and rebuild the rail.
            self.config.setlist.entries.append(SetlistEntry(song=name))
            self._rebuild_setlist_rail()

            # Update combo and select new show
            self.show_combo.blockSignals(True)
            self.show_combo.addItem(name)
            self.show_combo.setCurrentText(name)
            self.show_combo.blockSignals(False)

            # Load the new show
            self._load_show(name)

            # Notify parent to sync with other tabs
            self._notify_show_selected(name)

    def _rename_show(self):
        """Rename the current song."""
        if self._locked():
            self._flash_locked()
            return
        if not self.current_song_name:
            QMessageBox.warning(self, QCoreApplication.translate("StructureTab", "No Song Selected"), QCoreApplication.translate("StructureTab", "Please select a song to rename."))
            return

        old_name = self.current_song_name

        # Get new name from user
        new_name, ok = QInputDialog.getText(
            self,
            QCoreApplication.translate("StructureTab", "Rename Song"),
            QCoreApplication.translate("StructureTab", "Enter new song name:"),
            text=old_name
        )

        if ok and new_name and new_name != old_name:
            # Check if new name already exists
            if new_name in self.config.songs:
                QMessageBox.warning(
                    self,
                    QCoreApplication.translate("StructureTab", "Name Exists"),
                    QCoreApplication.translate("StructureTab", "A song named '{0}' already exists. Please choose a different name.").format(new_name)
                )
                return

            # Rename in config
            self.config.songs[new_name] = self.config.songs.pop(old_name)
            self.config.songs[new_name].name = new_name

            # Setlist entries reference songs by name key: follow the
            # rename so the rail cards stay bound.
            for entry in self.config.setlist.entries:
                if entry.song == old_name:
                    entry.song = new_name
            self._rebuild_setlist_rail()

            # Rename CSV file
            try:
                project_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
                shows_dir = os.path.join(project_root, "shows")
                old_csv = os.path.join(shows_dir, f"{old_name}.csv")
                new_csv = os.path.join(shows_dir, f"{new_name}.csv")

                if os.path.exists(old_csv):
                    os.rename(old_csv, new_csv)
            except Exception as e:
                logger.warning(f"Failed to rename CSV file: {e}", exc_info=True)

            # Update current show name
            self.current_song_name = new_name

            # Update dropdown
            self.show_combo.blockSignals(True)
            self.show_combo.clear()
            self.show_combo.addItems(sorted(self.config.songs.keys()))
            self.show_combo.setCurrentText(new_name)
            self.show_combo.blockSignals(False)

            # The title row reads current_song_name; the combo above is
            # signal-blocked, so refresh it directly.
            self._update_title_row()

            # Notify parent to sync
            self._notify_show_selected(new_name)

            QMessageBox.information(self, QCoreApplication.translate("StructureTab", "Success"), QCoreApplication.translate("StructureTab", "Song renamed from '{0}' to '{1}'.").format(old_name, new_name))

    def _delete_show(self):
        """Delete the current song; its audio file goes with the next save
        (delete_unused_audio)."""
        if self._locked():
            self._flash_locked()
            return
        if not self.current_song_name:
            QMessageBox.warning(self, QCoreApplication.translate("StructureTab", "No Song Selected"), QCoreApplication.translate("StructureTab", "Please select a song to delete."))
            return

        reply = QMessageBox.question(
            self,
            QCoreApplication.translate("StructureTab", "Confirm Delete"),
            QCoreApplication.translate("StructureTab", "Are you sure you want to delete song '{0}'?\n\nThis will delete:\n- The song and its setlist entries\n- Its audio file, when you save, unless another song uses it\n\nThis action cannot be undone.").format(self.current_song_name),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No
        )

        if reply != QMessageBox.StandardButton.Yes:
            return

        show = self.config.songs.get(self.current_song_name)

        # The bundled audio file goes with the next save: until then the
        # project file on disk still has the song. CSVs on disk are
        # user-managed (File -> Export Show Structure) and stay.
        audio_path = bundled_audio_of(show, self.config.audio_bundle_dir()) \
            if show else None
        if audio_path:
            self._deleted_songs_audio.append((self.config, audio_path))

        # Delete from config, including the song's setlist entries
        # (a stale entry would render a ghost card in the rail).
        deleted_name = self.current_song_name
        del self.config.songs[deleted_name]
        self.config.setlist.entries = [
            entry for entry in self.config.setlist.entries
            if entry.song != deleted_name
        ]

        # Clear UI
        self.current_song_name = ""
        self.current_show = None
        self._rebuild_setlist_rail()

        # Refresh dropdown
        self.show_combo.blockSignals(True)
        self.show_combo.clear()
        self.show_combo.addItems(sorted(self.config.songs.keys()))
        if self.config.songs:
            self.show_combo.setCurrentIndex(0)
        self.show_combo.blockSignals(False)

        # Load first show if available
        if self.show_combo.currentText():
            self._load_show(self.show_combo.currentText())
        else:
            self._clear_timeline()
        self._notify_show_selected(self.current_song_name)

        QMessageBox.information(self, QCoreApplication.translate("StructureTab", "Success"), QCoreApplication.translate("StructureTab", "Song deleted successfully."))

    def delete_unused_audio(self):
        """After a real save: remove the audio of the songs deleted since
        the last one, if nothing in the project uses it."""
        pending, self._deleted_songs_audio = self._deleted_songs_audio, []
        for config, path in pending:
            if config is not self.config:
                continue        # deleted in a project that was not saved
            try:
                delete_unused_audio(path, config.songs.values(),
                                    config.audio_bundle_dir(),
                                    config._loaded_from)
            except OSError as e:
                logger.warning(f"Failed to delete audio file: {e}", exc_info=True)

    def _clear_timeline(self):
        """Clear the timeline and the parts strip."""
        self._selected_index = -1
        self._rebuild_parts_strip()
        self.audio_lane.set_song_structure(None)
        self.master_timeline.timeline_widget.set_song_structure(None)

    def _load_show(self, show_name):
        """Load a show for editing."""
        if not show_name or show_name not in self.config.songs:
            self.current_song_name = ""
            self.current_show = None
            self._selected_index = -1
            # Of the song that was open, in another project perhaps.
            self._stop_playback()
            self._opened_audio = None
            self.audio_lane.clear_audio()
            self.total_time_label.setText("/ 00:00")
            self._rebuild_parts_strip()
            self.audio_lane.set_song_structure(None)
            self.master_timeline.timeline_widget.set_song_structure(None)
            self._update_audio_readout()
            self._refresh_setlist_rail()
            return

        self.current_song_name = show_name
        self.current_show = self.config.songs[show_name]

        # Rebuild the parts strip; select the first part so the
        # inspector opens on something useful.
        self._selected_index = 0 if self.current_show.parts else -1
        self._playing_index = -1
        self._rebuild_parts_strip()

        # Set song structure on both audio lane and master timeline
        if self.song_structure:
            self.audio_lane.set_song_structure(self.song_structure)
            self.master_timeline.timeline_widget.set_song_structure(self.song_structure)

        self._load_song_audio()
        self._update_audio_readout()
        # Move the OPEN marker (accent border + tag) to this song's card.
        self._refresh_setlist_rail()

    def _audio_reference(self) -> str:
        """The open song's stored audio reference, "" without one."""
        timeline = self.current_show.timeline_data if self.current_show \
            else None
        return (timeline.audio_file_path if timeline else "") or ""

    def _load_song_audio(self):
        """Point the audio lane at the open song's file; it stays empty
        when the song has none or the file cannot be found."""
        reference = self._audio_reference()
        self._opened_audio = None
        if not reference:
            self.audio_lane.clear_audio()
            return
        bundle_dir = self.config.audio_bundle_dir()
        audio_path = resolve_audio_file(reference, bundle_dir)
        if audio_path is None:
            user_warnings.warn(f"Audio file not found for '{reference}' (looked in {bundle_dir}); the song plays without audio", category="audio")
            self.audio_lane.clear_audio()
            return
        self._opened_audio = (audio_path, reference)
        self.audio_lane.load_audio_file(audio_path)

    def _delete_part(self):
        """Delete the selected part."""
        if self._locked():
            self._flash_locked()
            return
        if self._selected_part() is None:
            QMessageBox.warning(self, QCoreApplication.translate("StructureTab", "No Selection"), QCoreApplication.translate("StructureTab", "Please select a part to delete."))
            return

        reply = QMessageBox.question(
            self,
            QCoreApplication.translate("StructureTab", "Confirm Delete"),
            QCoreApplication.translate("StructureTab", "Are you sure you want to delete this part?"),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No
        )

        if reply == QMessageBox.StandardButton.Yes:
            # Delete from show parts
            del self.current_show.parts[self._selected_index]

            # Rebuild the strip (clamps the selection) and update timelines
            self._rebuild_parts_strip()
            self._update_timelines()

            self._auto_save()

    def _show_context_menu(self, position):
        """Show context menu for the parts strip right-click."""
        menu = QMenu(self)
        locked = self._locked()
        if locked:
            say_locked_in_menu(menu)

        # Add Part action
        add_action = QAction(QCoreApplication.translate("StructureTab", "Add Part"), self)
        add_action.triggered.connect(self._add_new_part)
        add_action.setEnabled(not locked)
        menu.addAction(add_action)

        # Delete Part action (only if a part is selected)
        if self._selected_part() is not None:
            delete_action = QAction(QCoreApplication.translate("StructureTab", "Delete Selected Part"), self)
            delete_action.triggered.connect(self._delete_part)
            delete_action.setEnabled(not locked)
            menu.addAction(delete_action)

        # Show menu at cursor position
        menu.exec(self.parts_host.mapToGlobal(position))

    def _auto_save(self):
        """Hook called after in-memory edits.

        Edits already mutate self.config.songs in place, so there is nothing
        to save here: the user persists via ``File > Save Project``,
        and autosave (utils/autosave.py) covers unsaved edits via a
        content-fingerprint timer. Only the Shows tab, which may have the
        song open, has to hear of them.
        """
        self._sync_shows_tab()

    def _on_audio_file_loaded(self, file_path: str):
        """Handle audio file loaded - copy to <config_dir>/audiofiles/."""
        if not file_path or not self.current_show:
            return

        opened, self._opened_audio = self._opened_audio, None
        if opened is not None and opened[0] == file_path \
                and opened[1] != self._audio_reference():
            # Only opening the song started this decode, and the song got
            # another file on the Shows tab meanwhile: that one counts.
            self._load_song_audio()
            self._update_audio_readout()
            return

        # Resolve the bundle dir next to the config (creates it if needed).
        # If the config has never been saved (no _loaded_from), we can't
        # bundle - warn and keep the absolute path so playback still works.
        audiofiles_dir = self.config.audio_bundle_dir(create=True)
        if not audiofiles_dir:
            timeline = self.current_show.timeline_data
            if timeline and timeline.audio_file_path == \
                    os.path.abspath(file_path):
                self._sync_shows_tab()
                self._update_audio_readout()
                return   # merely opened: the user was told when loading it
            QMessageBox.warning(
                self,
                QCoreApplication.translate("StructureTab", "Audio Not Bundled"),
                QCoreApplication.translate("StructureTab", "The project has not been "
                "saved yet, so the audio file path will be stored as an "
                "absolute path.\n\n"
                "Save the project to bundle audio in an audiofiles folder "
                "next to it on the next audio load.")
            )
            self._store_audio_reference(os.path.abspath(file_path))
            self._auto_save()
            return

        try:
            filename = bundle_audio_file(file_path, audiofiles_dir)
            dest_path = os.path.join(audiofiles_dir, filename)
            self.audio_lane.audio_file_path = dest_path
            self.audio_lane.file_path_edit.setText(filename)
            self.audio_lane.file_path_edit.setToolTip(dest_path)

            # Store just the filename in timeline_data
            self._store_audio_reference(filename)

            self._auto_save()

        except Exception as e:
            QMessageBox.warning(
                self,
                QCoreApplication.translate("StructureTab", "Audio Copy Error"),
                QCoreApplication.translate("StructureTab", "Failed to copy audio file to bundle directory:\n{0}").format(str(e))
            )

        # Update time display
        if self.song_structure:
            total_duration = self.song_structure.get_total_duration()
            self.total_time_label.setText(f"/ {self._format_time(total_duration)}")

        self._update_audio_readout()

    def _toggle_playback(self):
        """Toggle play/pause."""
        if self.is_playing:
            self._pause_playback()
        else:
            self._start_playback()

    def _start_playback(self):
        """Start playback, unless a timecode chase is armed."""
        if not self.song_structure:
            return
        if self._chase_armed:
            statusbar = getattr(self.window(), "statusbar", None)
            if statusbar is not None:
                statusbar.showMessage(QCoreApplication.translate(
                    "StructureTab", "The timecode chase is armed and starts "
                    "the songs. Disarm it first to play here."), 6000)
            return

        self.is_playing = True
        self.play_btn.setText(QCoreApplication.translate("StructureTab", "Pause"))

        audio_path = self.audio_lane.get_audio_file_path()
        if audio_path:
            self._init_audio_engine()
            player = self.simple_audio_player
            if player:
                try:
                    if player.claim(self, audio_path):
                        player.set_volume(
                            self.audio_lane.volume_slider.value() / 100.0)
                        player.set_muted(
                            self.audio_lane.mute_button.isChecked())
                        player.play(self.playhead_position)
                except Exception as e:
                    logger.warning(f"Audio playback failed: {e}", exc_info=True)

        self.playback_timer.start()

    def _pause_playback(self):
        """Pause playback."""
        self.is_playing = False
        self.play_btn.setText(QCoreApplication.translate("StructureTab", "Play"))
        self.playback_timer.stop()

        if self._owns_audio():
            self.simple_audio_player.pause()

    def _stop_playback(self):
        """Stop playback and reset position."""
        self.is_playing = False
        self.play_btn.setText(QCoreApplication.translate("StructureTab", "Play"))
        self.playback_timer.stop()

        if self._owns_audio():
            self.simple_audio_player.stop()

        self.playhead_position = 0.0
        self.time_label.setText("00:00.00")
        self.position_slider.setValue(0)

    def _update_playback(self):
        """Called by timer during playback to update position."""
        if not self.is_playing or not self.song_structure:
            return

        # Get position from audio if available, otherwise use timer
        if self._owns_audio() and self.simple_audio_player.is_playing():
            position = self.simple_audio_player.get_current_position()
        else:
            # Fallback: increment by timer interval
            position = self.playhead_position + 0.016  # 16ms

        total = self.song_structure.get_total_duration()
        if position >= total:
            self._stop_playback()
            return

        self.playhead_position = position
        self.time_label.setText(self._format_time(position))

        # Update position slider
        if total > 0:
            slider_pos = int((position / total) * 1000)
            self.position_slider.blockSignals(True)
            self.position_slider.setValue(slider_pos)
            self.position_slider.blockSignals(False)

        # Update playhead on all timelines
        self.master_timeline.set_playhead_position(position)
        self.audio_lane.set_playhead_position(position)

        # Update the playing-part card highlight
        self._update_playing_highlight()

    def _on_position_slider_pressed(self):
        """Handle position slider press - pause updates during drag."""
        self._slider_dragging = True

    def _on_position_slider_released(self):
        """Handle position slider release - seek to position."""
        self._slider_dragging = False
        if self.song_structure:
            total = self.song_structure.get_total_duration()
            position = (self.position_slider.value() / 1000.0) * total
            self.playhead_position = position
            if self._owns_audio():
                self.simple_audio_player.seek(position)

    def _on_position_slider_changed(self, value: int):
        """Handle position slider value change during drag."""
        if hasattr(self, '_slider_dragging') and self._slider_dragging:
            if self.song_structure:
                total = self.song_structure.get_total_duration()
                position = (value / 1000.0) * total
                self.time_label.setText(self._format_time(position))

    def _format_time(self, seconds: float) -> str:
        """Format time as MM:SS.ss"""
        minutes = int(seconds // 60)
        secs = seconds % 60
        return f"{minutes:02d}:{secs:05.2f}"

    def _owns_audio(self) -> bool:
        """True while this tab is the shared player's driver."""
        return bool(self.simple_audio_player
                    and self.simple_audio_player.is_owned_by(self))

    def _init_audio_engine(self):
        """Open the shared song player on first use (stored Audio
        Settings) and wire this tab's lane volume + mute to it once.
        Without an audio output the playhead still runs on the timer."""
        from audio import simple_audio_player as song_audio
        if self.simple_audio_player is None:
            self.simple_audio_player = song_audio.ensure_shared_player()
            if self.simple_audio_player is None:
                return
        if not self._audio_controls_wired:
            self.audio_lane.volume_slider.valueChanged.connect(
                self._on_lane_volume_changed)
            self.audio_lane.mute_button.toggled.connect(
                self._on_lane_mute_toggled)
            self._audio_controls_wired = True

    def _on_lane_volume_changed(self, value: int) -> None:
        if self._owns_audio():
            self.simple_audio_player.set_volume(value / 100.0)

    def _on_lane_mute_toggled(self, muted: bool) -> None:
        if self._owns_audio():
            self.simple_audio_player.set_muted(muted)

    def save_to_config(self):
        """Flush UI state into the in-memory Configuration. No-op today.

        Other tabs use this hook to copy widget state back to the config
        object before File -> Save / Export. The structure tab's edits
        already mutate self.config.songs in place as the user edits, so
        nothing extra is needed here. Previously this method wrote a CSV
        per show to disk - that behaviour moved to the explicit
        File -> Export Show Structure action in v1.0.
        """
        return

    def on_tab_activated(self):
        """Called when tab becomes visible.

        v1.0 made config.yaml the single source of truth, so this hook just
        refreshes the UI from the in-memory config. Previously it prompted
        for a shows_directory on first activation and silently scanned that
        directory for CSV files; both behaviours are gone (shows_directory
        is a self-maintaining hint, and legacy CSV songs are merged via
        File > Import Legacy CSV Songs).
        """
        if self._is_activating:
            return
        try:
            self._is_activating = True
            self.update_from_config()
        finally:
            self._is_activating = False

    def on_tab_deactivated(self):
        """Called when leaving tab."""
        self._pause_playback()  # Pause when leaving tab

    def cleanup(self):
        """Clean up audio resources."""
        self._stop_playback()

        # The player is shared with the Shows tab, which closes it on
        # quit; this tab only lets go of it.
        if self.simple_audio_player:
            self.simple_audio_player.release(self)
