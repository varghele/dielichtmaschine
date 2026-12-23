"""The shared sizes (gui/ui_metrics.py) are the sizes on screen."""

import pytest
from PyQt6.QtWidgets import QPushButton, QTableWidget

from gui import ui_metrics as m


def test_the_same_strip_has_one_height_on_every_tab(qapp):
    """Each tab carried its own copy of these numbers."""
    from PyQt6.QtWidgets import QWidget
    from config.models import Configuration
    from gui.tabs.auto_tab import AutoTab
    from gui.tabs.fixtures_tab import FixturesTab
    from gui.tabs.stage_tab import StageTab
    from gui.tabs.structure_tab import StructureTab
    config = Configuration()
    tabs = [cls(config, parent=None)
            for cls in (AutoTab, FixturesTab, StageTab, StructureTab)]
    try:
        auto, fixtures, stage, structure = tabs
        assert {stage.findChild(QWidget, "StageActionStrip").height(),
                structure.findChild(QWidget, "StructureActionStrip").height(),
                fixtures.add_btn.parentWidget().height(),
                } == {m.ACTION_STRIP_HEIGHT}
        assert {auto._pop_out_btn.parentWidget().height(),
                stage.popout_btn.parentWidget().height(),
                } == {m.PANE_HEADER_HEIGHT}
    finally:
        for tab in tabs:
            tab.deleteLater()


def test_a_shared_table_takes_the_shared_row_height(qapp):
    from gui.widgets.modern_table import apply_modern_table_style
    table = QTableWidget(1, 1)
    apply_modern_table_style(table)
    assert table.rowHeight(0) == m.TABLE_ROW_HEIGHT
    assert table.horizontalHeader().height() == m.TABLE_HEADER_HEIGHT


@pytest.mark.parametrize("theme", ["dark", "light"])
def test_the_theme_draws_a_performance_button_at_its_size(qapp, theme):
    from gui.theme_manager import ThemeManager
    from gui.typography import mono_font
    ThemeManager().apply(qapp, theme)
    button = QPushButton("TAP")
    button.setProperty("role", "output-select")
    button.setProperty("density", "performance")
    button.setFont(mono_font(m.TEXT_MICRO))
    button.adjustSize()
    width, height = m.PERFORMANCE_BTN_MIN
    assert button.width() >= width and button.height() >= height
    button.deleteLater()
