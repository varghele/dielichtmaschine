"""Brand typography helpers.

The North Star design uses three text voices (see
docs/design/GUIDE.md, "Type"):

- display: Barlow Condensed 600-800, ALL CAPS, tracked 0.04-0.12em -
  headlines, tab labels, panel titles
- ui: Barlow 400-600 - body text (set app-wide by the QSS template)
- mono: IBM Plex Mono 400-600 - numeric readouts and micro-labels,
  micro-labels tracked 0.1-0.2em

QSS cannot express letter-spacing or text-transform, so tracking and
uppercasing live here. Use these helpers instead of hand-building
QFonts; the QSS template can hook the labels via their ``role``
dynamic property (``display`` / ``micro``) for colors.
"""

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QFont, QPainter
from PyQt6.QtWidgets import QLabel, QSizePolicy

from gui.fonts import FONT_DISPLAY, FONT_MONO
from gui.ui_metrics import TEXT_HEADLINE, TEXT_MICRO


def _apply_tracking(font: QFont, tracking_em: float) -> QFont:
    """Letter-spacing as a fraction of an em (0.06 = +6%)."""
    if tracking_em:
        font.setLetterSpacing(
            QFont.SpacingType.PercentageSpacing, 100.0 + tracking_em * 100.0)
    return font


def display_font(point_size: int, weight: QFont.Weight = QFont.Weight.DemiBold,
                 tracking_em: float = 0.06) -> QFont:
    """Barlow Condensed with tracking; pair with ALL-CAPS text."""
    font = QFont(FONT_DISPLAY, point_size)
    font.setWeight(weight)
    return _apply_tracking(font, tracking_em)


def mono_font(point_size: int, weight: QFont.Weight = QFont.Weight.Medium,
              tracking_em: float = 0.0) -> QFont:
    """IBM Plex Mono for readouts (no tracking) and micro-labels
    (pass 0.1-0.2)."""
    font = QFont(FONT_MONO, point_size)
    font.setWeight(weight)
    return _apply_tracking(font, tracking_em)


class _CapsLabel(QLabel):
    """QLabel that renders its text uppercased (the stored/original
    text stays as set, so translations keep their natural casing)."""

    def setText(self, text: str) -> None:  # noqa: N802 (Qt API)
        super().setText((text or "").upper())


class DisplayLabel(_CapsLabel):
    """Condensed-caps display text (headlines, panel titles, wordmark)."""

    def __init__(self, text: str = "", point_size: int = TEXT_HEADLINE,
                 weight: QFont.Weight = QFont.Weight.DemiBold,
                 tracking_em: float = 0.06, parent=None):
        super().__init__(parent)
        self.setProperty("role", "display")
        self.setFont(display_font(point_size, weight, tracking_em))
        self.setText(text)


class MicroLabel(_CapsLabel):
    """Tiny tracked mono caps (BPM/DMX tags, filenames, status text)."""

    def __init__(self, text: str = "", point_size: int = TEXT_MICRO,
                 weight: QFont.Weight = QFont.Weight.Medium,
                 tracking_em: float = 0.12, parent=None):
        super().__init__(parent)
        self.setProperty("role", "micro")
        self.setFont(mono_font(point_size, weight, tracking_em))
        self.setText(text)


class ElidedLabel(QLabel):
    """A line that ends in "…" where its room ends, instead of making the
    window or panel as wide as its text. ``text()`` stays whole; put it into
    the tooltip as well."""

    def __init__(self, *args, **options):
        super().__init__(*args, **options)
        self.setMinimumWidth(1)
        self.setSizePolicy(QSizePolicy.Policy.Maximum,
                           QSizePolicy.Policy.Preferred)

    def paintEvent(self, event) -> None:  # noqa: N802 (Qt API)
        if self.width() >= self.sizeHint().width():
            super().paintEvent(event)
            return
        room = self.contentsRect()
        cut = self.fontMetrics().elidedText(
            self.text(), Qt.TextElideMode.ElideRight, room.width())
        self.style().drawItemText(
            QPainter(self), room, int(self.alignment()), self.palette(),
            self.isEnabled(), cut, self.foregroundRole())


class StatusLabel(ElidedLabel, MicroLabel):
    """A status line at the bottom of a tab."""

    def __init__(self, text: str = "", parent=None):
        super().__init__(text, point_size=8, tracking_em=0.1, parent=parent)
