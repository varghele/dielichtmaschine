"""A caption over a value, in a raised cell: a number of a panel."""

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QLabel, QVBoxLayout, QWidget

from gui.typography import MicroLabel, mono_font


def stat_tile(caption_text, value=None) -> tuple:
    """(the tile, its value): a label, or the field ``value``. The caption
    is ``tile.caption``. Theme-owned: role="stat-tile" (shared with the
    Structure inspector)."""
    tile = QWidget()
    tile.setProperty("role", "stat-tile")
    tile.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
    layout = QVBoxLayout(tile)
    layout.setContentsMargins(9, 7, 9, 7)
    layout.setSpacing(2)
    tile.caption = MicroLabel(caption_text, point_size=7, tracking_em=0.1)
    tile.caption.setProperty("role", "stat-caption")
    layout.addWidget(tile.caption)
    value = value or QLabel("-")
    value.setProperty("role", "stat-value")
    value.setFont(mono_font(11))
    layout.addWidget(value, 1)      # in line with a taller neighbour
    return tile, value
