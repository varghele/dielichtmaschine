"""Every field for a decimal number takes 8.5 and 8,5, whatever the
language of the system. Qt's own field swallows the point on a German
system: 1.5 seconds become 15."""

import ast
from pathlib import Path

import pytest
from PyQt6.QtCore import QLocale
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QDialog

from config.models import DimmerBlock
from gui.widgets import decimal_spin_box
from gui.widgets.decimal_spin_box import DecimalSpinBox
from timeline_ui.fade_fields import FadeFields

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(params=["en_US", "de_DE"])
def language(request, qapp):
    before = QLocale()
    QLocale.setDefault(QLocale(request.param))
    yield request.param
    QLocale.setDefault(before)


def type_into(field, text):
    field.lineEdit().selectAll()
    QTest.keyClicks(field.lineEdit(), text)
    field.interpretText()
    return field.value()


@pytest.mark.parametrize("typed", ["{}.5", "{},5"])
@pytest.mark.parametrize("whole", [1, 12, 120])
@pytest.mark.parametrize("suffix", ["", " s", " Hz", "\N{DEGREE SIGN}"])
def test_both_marks_are_the_decimal_mark(language, typed, whole, suffix):
    field = DecimalSpinBox()
    field.setRange(-999, 999)
    field.setSuffix(suffix)
    assert type_into(field, typed.format(whole)) == whole + 0.5
    assert type_into(field, "-" + typed.format(whole)) == -whole - 0.5


def test_a_second_mark_is_not_taken(language):
    field = DecimalSpinBox()
    field.setRange(0, 9999)
    assert type_into(field, "1.2,5") == 1.25


def test_the_number_is_shown_as_the_system_writes_it(language):
    field = DecimalSpinBox()
    field.setValue(1.5)
    assert field.text() == ("1,50" if language == "de_DE" else "1.50")


@pytest.mark.parametrize("typed", ["1.5", "1,5"])
def test_a_fade_of_one_and_a_half_seconds(language, typed):
    fades = FadeFields(DimmerBlock(start_time=0.0, end_time=20.0))
    assert type_into(fades.fade_in, typed) == 1.5


class TestTheDialog:
    @pytest.mark.parametrize("typed", ["12.5", "12,5"])
    def test_a_number_is_asked_for(self, language, monkeypatch, typed):
        def answer(dialog):
            assert dialog.windowTitle() == "Truss Length"
            assert dialog.field.value() == 3.0
            # The old number is selected, so typing replaces it.
            QTest.keyClicks(dialog.field.lineEdit(), typed)
            dialog.accept()
            return dialog.result()

        monkeypatch.setattr(QDialog, "exec", answer)
        assert decimal_spin_box.get_double(
            None, "Truss Length", "Length (m):", 3.0, 0.1, 100.0, 2
        ) == (12.5, True)

    def test_cancel(self, qapp, monkeypatch):
        monkeypatch.setattr(
            QDialog, "exec", lambda dialog: QDialog.DialogCode.Rejected)
        assert decimal_spin_box.get_double(
            None, "Truss Length", "Length (m):", 3.0, 0.1, 100.0, 2
        ) == (3.0, False)


def test_no_field_of_qt_is_left():
    found = []
    for folder in ("gui", "timeline_ui", "visualizer"):
        for path in sorted((ROOT / folder).rglob("*.py")):
            if path.name == "decimal_spin_box.py":
                continue
            for node in ast.walk(ast.parse(path.read_text("utf-8"))):
                if isinstance(node, ast.Call):
                    name = getattr(node.func, "attr",
                                   getattr(node.func, "id", ""))
                    if name in ("QDoubleSpinBox", "getDouble"):
                        found.append(f"{path.relative_to(ROOT)}:{node.lineno}")
    assert not found, ("use gui/widgets/decimal_spin_box.py: "
                       + ", ".join(found))
