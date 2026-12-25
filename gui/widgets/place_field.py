"""PlaceField: a place in metres in the panel of the Stage tab."""

from gui.widgets.metre_spin_box import MetreSpinBox


class PlaceField(MetreSpinBox):
    """The X or Y of one or several lamps. Lamps with different ones show
    "-", and a number typed over it is for all.

    ``valueChanged`` comes only when the number is finished: with Enter, by
    leaving the field or from its arrows. On the way to 12 a lamp must not
    go to 1 and be caught by a truss there."""

    REACH_M = 1000.0

    def __init__(self, parent=None):
        super().__init__(parent, short=False)
        # The lowest number stands for "-": nobody types it.
        self.setRange(-self.REACH_M, self.REACH_M)
        self.setSingleStep(0.1)
        self.setKeyboardTracking(False)
        self.editingFinished.connect(self._finished)

    def show_places(self, places) -> None:
        """Show what lamps have, but not over a number that is being
        typed."""
        if self.hasFocus() and self.lineEdit().isModified():
            return
        same = {round(place, 2) + 0.0 for place in places}
        self.blockSignals(True)
        self.setSpecialValueText("" if len(same) == 1 else "-")
        self.setValue(same.pop() if len(same) == 1 else self.minimum())
        self.blockSignals(False)

    def drop_typing(self) -> None:
        """The field is for other lamps now."""
        self.lineEdit().setModified(False)

    def stepEnabled(self):
        """No arrows on "-": there is no number to step from."""
        if self.specialValueText() and self.value() == self.minimum():
            return self.StepEnabledFlag.StepNone
        return super().stepEnabled()

    def _finished(self) -> None:
        """What was typed is done: it neither keeps the field from showing
        something else nor does Ctrl+Z take it back in here."""
        line = self.lineEdit()
        if line.isModified():
            line.setText(line.text())
