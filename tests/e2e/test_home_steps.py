"""The steps on the start screen open their tab, also the one that was open
last (docs/stage-setup-plan.md, finding 32)."""

import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest


@pytest.mark.parametrize("last", [0, 2])
def test_every_step_opens_its_tab(main_window, last):
    window = main_window
    window.show()
    for row in window.home_screen.checklist_rows:
        window.tabWidget.setCurrentIndex(last)
        window.show_home()
        QTest.mouseClick(row, Qt.MouseButton.LeftButton)
        assert window.page_stack.currentWidget() is window.tabWidget
        assert window.tabWidget.currentIndex() == row.tab_index


def test_ctrl_l_opens_auto_from_home(main_window):
    main_window.tabWidget.setCurrentIndex(5)
    main_window.show_home()
    main_window.actionGotoAuto.trigger()
    assert main_window.page_stack.currentWidget() is main_window.tabWidget
