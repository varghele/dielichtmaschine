"""The size of a stage element, asked for in the words of its kind: the
length of a straight truss, the arms of a corner, the diameter of a circle,
profile and height of a tower, width and depth of everything else."""

from typing import NamedTuple, Optional

from PyQt6.QtCore import QCoreApplication
from PyQt6.QtWidgets import QCheckBox, QDialog, QFormLayout, QLabel, QVBoxLayout

from gui.dialog_buttons import dialog_buttons
from gui.widgets.metre_spin_box import MetreSpinBox


class Size(NamedTuple):
    width: float
    depth: float
    height: Optional[float] = None      # of a tower


def size_entry(kind: str) -> str:
    """The entry in the menu of an element of this kind."""
    if kind == "truss-straight":
        return QCoreApplication.translate("StageItems", "Truss Length...")
    if kind == "truss-corner":
        return QCoreApplication.translate("StageItems", "Arm Length...")
    if kind == "truss-circle":
        return QCoreApplication.translate("StageItems", "Diameter...")
    if kind == "truss-tower":
        return QCoreApplication.translate("StageItems", "Tower Size...")
    return QCoreApplication.translate("StageItems", "Element Size...")


class ElementSizeDialog(QDialog):
    """``size()`` is what to give the element. A number that was not
    touched stays what it is, also beyond the two decimals shown. The
    fields: ``width_field``, ``depth_field``, ``height_field``, those the
    kind has."""

    def __init__(self, element, parent=None):
        super().__init__(parent)
        self._element = element
        self.setWindowTitle(size_entry(element.kind).rstrip("."))
        layout = QVBoxLayout(self)
        self._form = QFormLayout()
        #: Of the element, in the order of the dialog: field and value.
        self._values = {}
        round_one = abs(element.width - element.depth) < 0.005
        self.arms_differ = None

        if element.kind == "truss-straight":
            self.width_field = self._field(QCoreApplication.translate(
                "ElementSizeDialog", "Length:"), element.width)
        elif element.kind == "truss-corner":
            self.width_field = self._field(QCoreApplication.translate(
                "ElementSizeDialog", "Arm length:"), element.width)
            self.arms_differ = QCheckBox(QCoreApplication.translate(
                "ElementSizeDialog", "Arms of different length"))
            self.arms_differ.setChecked(not round_one)
            self._form.addRow(self.arms_differ)
            self.depth_field = self._field(QCoreApplication.translate(
                "ElementSizeDialog", "Second arm:"), element.depth)
            self.depth_field.setEnabled(not round_one)
            self.arms_differ.toggled.connect(self.depth_field.setEnabled)
        elif element.kind == "truss-circle":
            if not round_one:
                self._note(layout, QCoreApplication.translate(
                    "ElementSizeDialog",
                    "This circle is an oval of {0:g} x {1:g} m. OK makes it "
                    "round."))
            self.width_field = self._field(QCoreApplication.translate(
                "ElementSizeDialog", "Diameter:"), element.width)
        elif element.kind == "truss-tower":
            if not round_one:
                self._note(layout, QCoreApplication.translate(
                    "ElementSizeDialog",
                    "The profile of this tower is {0:g} x {1:g} m. OK makes "
                    "it square."))
            self.width_field = self._field(QCoreApplication.translate(
                "ElementSizeDialog", "Profile:"), element.width)
            self.height_field = self._field(QCoreApplication.translate(
                "ElementSizeDialog", "Height:"), element.z_height, 30.0)
            self.height_field.setToolTip(QCoreApplication.translate(
                "ElementSizeDialog",
                "The top of the tower. Fixtures on it hang between the floor "
                "and there, each at its own height"))
        else:
            self.width_field = self._field(QCoreApplication.translate(
                "ElementSizeDialog", "Width:"), element.width)
            self.depth_field = self._field(QCoreApplication.translate(
                "ElementSizeDialog", "Depth:"), element.depth)

        layout.addLayout(self._form)
        layout.addWidget(dialog_buttons(self))
        self.width_field.setFocus()
        self.width_field.selectAll()

    def _field(self, caption, value, maximum=100.0):
        field = MetreSpinBox()
        field.setRange(0.1, maximum)
        field.setSingleStep(0.5)
        field.setSuffix(" m")
        field.setValue(value)
        self._form.addRow(caption, field)
        self._values[field] = (field.value(), value)
        return field

    def _note(self, layout, text) -> None:
        self.note = QLabel(text.format(self._element.width,
                                       self._element.depth))
        self.note.setWordWrap(True)
        layout.addWidget(self.note)

    def _value(self, field) -> float:
        shown, value = self._values[field]
        return value if field.value() == shown else field.value()

    def size(self) -> Size:
        width, kind = self._value(self.width_field), self._element.kind
        if kind == "truss-straight":
            return Size(width, self._element.depth)
        if kind == "truss-tower":
            return Size(width, width, self._value(self.height_field))
        if kind == "truss-circle" or (
                self.arms_differ is not None
                and not self.arms_differ.isChecked()):
            return Size(width, width)
        return Size(width, self._value(self.depth_field))
