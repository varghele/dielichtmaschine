"""PlaceField: a number of one or several things in the panel of the Stage tab:
a place, a size, a height, an angle."""

from PyQt6.QtCore import QEvent, Qt, QTimer

from gui.widgets.metre_spin_box import MetreSpinBox


class PlaceField(MetreSpinBox):
    """The X or Y of one or several lamps or elements, by default. Things
    with different ones show "-", and a number typed over it is for all.

    ``valueChanged`` comes only when the number is finished: with Enter, by
    leaving the field or from its arrows. On the way to 12 a lamp must not
    go to 1 and be caught by a truss there. Esc takes the typing back.

    The "-" is a text like any other for Qt: typed behind it, 2.5 would be
    -2.5. So it is always selected as a whole and typing replaces it."""

    REACH_M = 1000.0

    def __init__(self, parent=None, *, lowest: float = -REACH_M,
                 highest: float = REACH_M, step: float = 0.1,
                 short: bool = False):
        super().__init__(parent, short=short)
        self._lowest = lowest
        # One below the lowest number stands for "-".
        self.setRange(lowest - 1, highest)
        self.setSingleStep(step)
        self.setKeyboardTracking(False)
        self.editingFinished.connect(self._finished)
        self._typed = None      # the text after the last key
        #: While an arrow or the wheel changes the number: the steps, up or
        #: down (negative). 0 for a number that was typed.
        self.stepping = 0
        self.lineEdit().textEdited.connect(self._keep_typed)
        self.lineEdit().installEventFilter(self)

    def _keep_typed(self, text: str) -> None:
        self._typed = text

    def _is_typed(self) -> bool:
        """Whether a number is being typed. ``isModified`` of the line
        forgets it when a comma is turned into the mark of the system."""
        return self._typed == self.lineEdit().text()

    def show_places(self, places) -> None:
        """Show what lamps have, but not over a number that is being
        typed."""
        if self.hasFocus() and self._is_typed():
            return
        same = {round(place, 2) + 0.0 for place in places}
        self.blockSignals(True)
        self.setMinimum(self._lowest - (len(same) != 1))
        self.setSpecialValueText("" if len(same) == 1 else "-")
        self.setValue(same.pop() if len(same) == 1 else self.minimum())
        self.blockSignals(False)

    def set_lowest(self, lowest: float) -> None:
        """Before ``show_places``, which makes room for "-"."""
        self._lowest = lowest

    def drop_typing(self) -> None:
        """The field is for other lamps now."""
        self._typed = None

    def _differs(self) -> bool:
        """Whether it shows "-"."""
        return bool(self.specialValueText()) \
            and self.value() == self.minimum()

    def _select_mark(self) -> None:
        if self._differs() and not self._is_typed():
            self.lineEdit().selectAll()

    def eventFilter(self, line, event):
        if event.type() in (QEvent.Type.MouseButtonRelease,
                            QEvent.Type.MouseButtonDblClick):
            QTimer.singleShot(0, self._select_mark)     # after the click
        return super().eventFilter(line, event)

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self._select_mark()

    def keyPressEvent(self, event):
        line = self.lineEdit()
        if event.key() == Qt.Key.Key_Escape and self._is_typed():
            self.drop_typing()
            line.setText(self.specialValueText() if self._differs()
                         else self.textFromValue(self.value()))
            line.selectAll()
            event.accept()
            return
        self._select_mark()
        super().keyPressEvent(event)

    def valueFromText(self, text: str) -> float:
        value = super().valueFromText(text)
        return value if text == self.specialValueText() \
            else max(self._lowest, value)

    def stepBy(self, steps: int) -> None:
        self.stepping = steps
        try:
            super().stepBy(steps)
        finally:
            self.stepping = 0

    def stepEnabled(self):
        """No arrows on "-": there is no number to step from."""
        if self._differs():
            return self.StepEnabledFlag.StepNone
        return super().stepEnabled()

    def _finished(self) -> None:
        """What was typed is done: it neither keeps the field from showing
        something else nor does Ctrl+Z take it back in here."""
        line = self.lineEdit()
        if self._is_typed():
            self.drop_typing()
            line.setText(line.text())
