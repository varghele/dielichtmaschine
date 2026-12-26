"""No test hands a pressed Ctrl or Shift on to the next one
(``_let_go_of_the_keys`` in tests/conftest.py)."""

import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QWidget

CTRL = Qt.KeyboardModifier.ControlModifier
SHIFT = Qt.KeyboardModifier.ShiftModifier


@pytest.mark.parametrize("held", [CTRL, SHIFT, CTRL])
def test_the_next_test_starts_without_a_key(qapp, held):
    assert QApplication.keyboardModifiers() == Qt.KeyboardModifier.NoModifier
    QTest.keyClick(QWidget(), Qt.Key.Key_A, held)
    assert QApplication.keyboardModifiers() == held
