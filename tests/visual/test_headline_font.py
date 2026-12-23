"""Headlines render in Barlow Condensed at the weight the code asks for.

DisplayLabel sets the condensed font with setFont, but the app-wide
QWidget font-family rule won and every headline came out in Barlow. The
check runs on the realised label under the applied theme.
"""

import pytest
from PyQt6.QtGui import QFont, QFontInfo

from gui.typography import FONT_DISPLAY, DisplayLabel


@pytest.mark.parametrize("theme", ["dark", "light"])
def test_a_headline_is_condensed(qapp, theme):
    from gui.theme_manager import ThemeManager
    ThemeManager().apply(qapp, theme)
    for weight in (QFont.Weight.Bold, QFont.Weight.ExtraBold):
        label = DisplayLabel("Prechorus", point_size=19, weight=weight)
        label.show()
        label.grab()
        assert QFontInfo(label.font()).family() == FONT_DISPLAY
        assert label.font().weight() == weight
        assert label.font().pointSize() == 19
        label.deleteLater()


def test_the_song_and_part_names_are_condensed(qapp, sample_configuration):
    from gui.tabs.structure_tab import StructureTab
    from gui.theme_manager import ThemeManager
    ThemeManager().apply(qapp, "dark")
    tab = StructureTab(sample_configuration, parent=None)
    try:
        tab.show()
        tab.grab()
        for label in (tab.song_title, tab.inspector_title):
            assert QFontInfo(label.font()).family() == FONT_DISPLAY
    finally:
        tab.deleteLater()
