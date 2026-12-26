"""NEW PROJECT: an empty stage of a typed size, or one of the starter rigs."""

from PyQt6.QtCore import QCoreApplication, Qt
from PyQt6.QtWidgets import (
    QCheckBox, QDialog, QFormLayout, QLabel, QListWidget, QListWidgetItem,
    QVBoxLayout)

from config.models import Configuration
from gui.dialog_buttons import dialog_buttons
from gui.widgets.metre_spin_box import MetreSpinBox


class NewProjectDialog(QDialog):
    def __init__(self, templates, parent=None):
        super().__init__(parent)
        self.setWindowTitle(QCoreApplication.translate(
            "NewProjectDialog", "New Project"))
        self.resize(560, 440)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(QCoreApplication.translate(
            "NewProjectDialog", "Start with:")))

        self.list = QListWidget()
        empty = QListWidgetItem(
            QCoreApplication.translate("NewProjectDialog", "Empty stage")
            + "\n    " + QCoreApplication.translate(
                "NewProjectDialog", "No fixtures yet, only the stage"))
        self.list.addItem(empty)
        for template in templates:
            item = QListWidgetItem(QCoreApplication.translate(
                "NewProjectDialog", "{0}  ({1} fixtures)\n    {2}").format(
                    template.name, template.fixture_count,
                    template.description))
            item.setData(Qt.ItemDataRole.UserRole, template)
            self.list.addItem(item)
        layout.addWidget(self.list)

        # The fields of the Stage tab, with its limits.
        form = QFormLayout()
        fresh = Configuration()
        self.width_field, self.depth_field = MetreSpinBox(), MetreSpinBox()
        for field, metres, label in (
                (self.width_field, fresh.stage_width,
                 QCoreApplication.translate(
                     "NewProjectDialog", "Stage width / m")),
                (self.depth_field, fresh.stage_height,
                 QCoreApplication.translate(
                     "NewProjectDialog", "Stage depth / m"))):
            field.setRange(1, 1000)
            field.setValue(metres)
            form.addRow(label, field)
        layout.addLayout(form)

        self.include_show = QCheckBox(QCoreApplication.translate(
            "NewProjectDialog",
            "Include the ready-to-play demo show + audio clip"))
        self.include_show.setChecked(True)
        layout.addWidget(self.include_show)
        layout.addWidget(dialog_buttons(self))

        self.list.currentItemChanged.connect(self._follow_choice)
        self.list.itemDoubleClicked.connect(lambda _item: self.accept())
        self.list.setCurrentRow(0)

    def template(self):
        """The chosen starter rig, None for the empty stage."""
        return self.list.currentItem().data(Qt.ItemDataRole.UserRole)

    def _follow_choice(self, *_) -> None:
        rig = self.template() is not None
        self.width_field.setEnabled(not rig)
        self.depth_field.setEnabled(not rig)
        self.include_show.setEnabled(rig)
