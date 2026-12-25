"""Duplicate on the plan of the Stage tab: how many copies, and how far
apart they stand."""

from PyQt6.QtCore import QCoreApplication
from PyQt6.QtWidgets import (
    QDialog, QDialogButtonBox, QFormLayout, QSpinBox, QVBoxLayout)

from gui.dialog_buttons import dialog_buttons
from gui.widgets.metre_spin_box import MetreSpinBox


class DuplicateDialog(QDialog):
    def __init__(self, lamps, x_m: float, y_m: float = 0.0, parent=None):
        """``lamps``: the items to copy. ``x_m`` and ``y_m``: the distance
        to start with, to the right and to the back."""
        super().__init__(parent)
        self.setWindowTitle(
            QCoreApplication.translate(
                "DuplicateDialog", "Duplicate {0}").format(
                    lamps[0].fixture_name) if len(lamps) == 1
            else QCoreApplication.translate(
                "DuplicateDialog", "Duplicate {0} fixtures").format(
                    len(lamps)))
        layout = QVBoxLayout(self)
        form = QFormLayout()
        layout.addLayout(form)

        self.count = QSpinBox()
        self.count.setRange(1, 100)
        self.x, self.y = MetreSpinBox(), MetreSpinBox()
        for field, value in ((self.x, x_m), (self.y, y_m)):
            field.setRange(-100.0, 100.0)
            field.setSingleStep(0.5)
            field.setSuffix(" m")
            field.setValue(value)
        self.x.setToolTip(QCoreApplication.translate(
            "DuplicateDialog",
            "From one copy to the next, to the right. Negative: to the left"))
        self.y.setToolTip(QCoreApplication.translate(
            "DuplicateDialog",
            "From one copy to the next, to the back. Negative: to the "
            "audience"))
        form.addRow(QCoreApplication.translate("DuplicateDialog", "Copies:"),
                    self.count)
        form.addRow(QCoreApplication.translate(
            "DuplicateDialog", "Distance X:"), self.x)
        form.addRow(QCoreApplication.translate(
            "DuplicateDialog", "Distance Y:"), self.y)

        self._buttons = dialog_buttons(self, QCoreApplication.translate(
            "DuplicateDialog", "Duplicate"))
        layout.addWidget(self._buttons)
        for field in (self.x, self.y):
            field.valueChanged.connect(self._check)
        self.count.setFocus()
        self.count.selectAll()

    def _check(self) -> None:
        """Without a distance the copies would lie on the originals."""
        self._buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(
            bool(self.x.value() or self.y.value()))

    def values(self) -> tuple:
        """Copies, metres to the right, metres to the back."""
        return self.count.value(), self.x.value(), self.y.value()
