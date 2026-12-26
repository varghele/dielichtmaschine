"""The size of a stage element, asked for in the words of its kind: the
length of a straight truss, the arms of a corner, the diameter of a circle,
profile and height of a tower, width and depth of everything else."""

from typing import NamedTuple, Optional

from PyQt6.QtCore import QCoreApplication
from PyQt6.QtWidgets import QCheckBox, QDialog, QFormLayout, QLabel, QVBoxLayout

from gui.dialog_buttons import dialog_buttons
from gui.widgets.metre_spin_box import MetreSpinBox
from utils.stage_element_catalog import HIGHEST_TRUSS_M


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


def size_words(kind: str) -> tuple:
    """What the width, the depth and the height of a kind are called where
    they are asked for, None for those that are not."""
    if kind == "truss-straight":
        return QCoreApplication.translate(
            "ElementSizeDialog", "Length:"), None, None
    if kind == "truss-corner":
        return (QCoreApplication.translate("ElementSizeDialog", "Arm length:"),
                QCoreApplication.translate("ElementSizeDialog", "Second arm:"),
                None)
    if kind == "truss-circle":
        return QCoreApplication.translate(
            "ElementSizeDialog", "Diameter:"), None, None
    if kind == "truss-tower":
        return (QCoreApplication.translate("ElementSizeDialog", "Profile:"),
                None,
                QCoreApplication.translate("ElementSizeDialog", "Height:"))
    return (QCoreApplication.translate("ElementSizeDialog", "Width:"),
            QCoreApplication.translate("ElementSizeDialog", "Depth:"), None)


def is_even(element) -> bool:
    """Whether width and depth are the same: arms of one length, a round
    circle, a square tower."""
    return abs(element.width - element.depth) < 0.005


def size_with(element, width=None, depth=None, height=None,
              arms_differ=True) -> Size:
    """The size of an element when these numbers are typed, None for what
    was not. A circle gets round and a tower square by it, and a corner
    without ``arms_differ`` has two equal arms."""
    width = element.width if width is None else width
    depth = element.depth if depth is None else depth
    if element.kind == "truss-tower":
        return Size(width, width,
                    element.z_height if height is None else height)
    if element.kind == "truss-circle" or (
            element.kind == "truss-corner" and not arms_differ):
        return Size(width, width)
    return Size(width, depth)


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
        self.arms_differ = None
        width, depth, height = size_words(element.kind)
        if element.kind == "truss-circle" and not is_even(element):
            self._note(layout, QCoreApplication.translate(
                "ElementSizeDialog",
                "This circle is an oval of {0:g} x {1:g} m. OK makes it "
                "round."))
        elif element.kind == "truss-tower" and not is_even(element):
            self._note(layout, QCoreApplication.translate(
                "ElementSizeDialog",
                "The profile of this tower is {0:g} x {1:g} m. OK makes "
                "it square."))
        self.width_field = self._field(width, element.width)
        if element.kind == "truss-corner":
            self.arms_differ = QCheckBox(QCoreApplication.translate(
                "ElementSizeDialog", "Arms of different length"))
            self.arms_differ.setChecked(not is_even(element))
            self._form.addRow(self.arms_differ)
        if depth is not None:
            self.depth_field = self._field(depth, element.depth)
        if self.arms_differ is not None:
            self.depth_field.setEnabled(self.arms_differ.isChecked())
            self.arms_differ.toggled.connect(self.depth_field.setEnabled)
        if height is not None:
            self.height_field = self._field(
                height, element.z_height, HIGHEST_TRUSS_M)
            self.height_field.setToolTip(QCoreApplication.translate(
                "ElementSizeDialog",
                "The top of the tower. Fixtures on it hang between the floor "
                "and there, each at its own height"))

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
        typed = {name: self._value(field) for name in (
            "width", "depth", "height") if (
                field := getattr(self, f"{name}_field", None)) is not None}
        return size_with(self._element, **typed, arms_differ=(
            self.arms_differ is None or self.arms_differ.isChecked()))
