"""The dialog for the name and height of a stage layer: OK is off while the
name is empty or taken, and the dialog says why. A wrong name used to end in
silence or in a second window.

Stage 8 of docs/stage-setup-plan.md, finding 48.
"""

import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import (QApplication, QDialog, QDialogButtonBox,
                             QDoubleSpinBox, QLabel, QLineEdit)

from tests.unit.test_layer_picker import (  # noqa: F401 (fixtures)
    LONG, layer_names, make_tab, tab)

NO_NAME = "The layer needs a name."
USED = "Another layer has this name."


class Form:
    """What the user sees of the open dialog."""

    def __init__(self, dialog):
        self.dialog = dialog
        self.name = next(field for field in dialog.findChildren(QLineEdit)
                         if not isinstance(field.parent(), QDoubleSpinBox))
        self.height = dialog.findChild(QDoubleSpinBox)
        self.ok = dialog.findChild(QDialogButtonBox).button(
            QDialogButtonBox.StandardButton.Ok)

    def type(self, text):
        self.name.selectAll()
        QTest.keyClick(self.name, Qt.Key.Key_Delete)
        QTest.keyClicks(self.name, text)
        return self.says()

    def says(self):
        """Whether OK is on, and the reason shown."""
        reasons = [label.text() for label in self.dialog.findChildren(QLabel)
                   if label.property("role") == "hint-info"
                   and label.isVisible()]
        return self.ok.isEnabled(), *reasons


@pytest.fixture
def opened(monkeypatch):
    """``opened(work)``: ``work`` is done in the next dialog."""
    def use(work):
        def run(dialog):
            dialog.show()
            form = Form(dialog)
            work(form)
            dialog.hide()
            return dialog.result()
        monkeypatch.setattr(QDialog, "exec", run)
    return use


def test_a_new_layer(tab, opened):  # noqa: F811
    seen = []

    def work(form):
        seen.append(form.says())
        QApplication.processEvents()
        size, ok_y = form.dialog.size(), form.ok.y()
        seen.append(form.type("Mid"))
        assert form.name.property("state") == "invalid"
        QTest.keyClick(form.name, Qt.Key.Key_Return)    # does nothing
        assert form.dialog.isVisible()
        seen.append(form.type("  Mid "))
        seen.append(form.type("   "))
        seen.append(form.type("Mid 2"))
        assert form.name.property("state") == ""
        QApplication.processEvents()
        assert form.dialog.size() == size       # nothing jumped
        assert form.ok.y() == ok_y
        form.height.setValue(2.0)
        QTest.keyClick(form.name, Qt.Key.Key_Return)
        assert form.dialog.result() == QDialog.DialogCode.Accepted
    opened(work)
    tab.layer_picker.add_button.click()
    assert seen == [(False, NO_NAME), (False, USED), (False, USED),
                    (False, NO_NAME), (True,)]
    assert layer_names(tab) == ["Ground", "Mid 2", "Mid", "Sky"]


def test_a_layer_may_keep_its_name(tab, opened):  # noqa: F811
    seen = []

    def work(form):
        seen.append(form.says())
        seen.append(form.type("Sky"))
        seen.append(form.type("Mid"))
        form.height.setValue(6.0)
        form.ok.click()
    opened(work)
    tab._set_active_layer("Mid")
    tab.layer_picker.define_button.click()
    assert seen == [(True,), (False, USED), (True,)]
    assert layer_names(tab) == ["Ground", "Sky", "Mid"]


@pytest.mark.parametrize("german", [False, True])
def test_the_reasons_are_whole(qapp, tab, opened, german):  # noqa: F811
    from tests.visual.test_german_dialogs import _German
    translator, checked = _German(), []

    def work(form):
        for name in ("", LONG):
            form.type(name)
            qapp.processEvents()
            label = next(x for x in form.dialog.findChildren(QLabel)
                         if x.property("role") == "hint-info"
                         and x.isVisible())
            assert label.width() >= label.sizeHint().width(), label.text()
            assert (label.text() in (NO_NAME, USED)) != german
            checked.append(label.text())
    if german:
        qapp.installTranslator(translator)
    try:
        opened(work)
        tab.config.stage_layers[0].name = LONG
        tab._add_layer()
    finally:
        qapp.removeTranslator(translator)
    assert len(set(checked)) == 2
