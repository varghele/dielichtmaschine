"""Giving lamps their numbers, the same on the Stage tab and on the Fixtures
tab: the question before numbers are replaced, and what the app says. The
rules are in utils/fixture_numbers.py."""

from PyQt6.QtCore import QCoreApplication
from PyQt6.QtWidgets import QMessageBox

from gui.stage_undo import name_of
from utils.fixture_numbers import doubles, new_numbers


def number_lamps(parent, config, rig_undo, lamps) -> str:
    """"Number fixtures" for these lamps, one undo step. Asks before it
    replaces numbers. Returns what to tell the user, "" when it was
    cancelled."""
    pairs = new_numbers(config, lamps)
    changed = [(lamp, number) for lamp, number in pairs
               if lamp.number != number]
    if not changed:
        return QCoreApplication.translate(
            "FixtureNumbering", "The fixtures are numbered already.")
    replaced = sum(lamp.number is not None for lamp, _number in changed)
    if replaced:
        yes = QMessageBox.StandardButton.Yes
        if QMessageBox.question(
                parent, QCoreApplication.translate(
                    "FixtureNumbering", "Number Fixtures?"),
                QCoreApplication.translate(
                    "FixtureNumbering",
                    "{0} fixture(s) have another number already.\n"
                    "\nNumber them anew? Labels on the real fixtures and "
                    "printed lists may not match any more.").format(replaced),
                yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No) != yes:
            return ""
    with rig_undo.step("number", [lamp for lamp, _number in pairs]):
        for lamp, number in changed:
            lamp.number = number
    return QCoreApplication.translate(
        "FixtureNumbering", "{0} fixture(s) numbered.").format(len(changed))


def double_note(config, lamps) -> str:
    """What to say when one of these lamps has a number that another one on
    its truss has too, "" when none has."""
    found, twice = {}, doubles(config)
    for lamp in lamps:
        if lamp.number in twice.get(lamp.docked_to, ()):
            found.setdefault(lamp.docked_to, set()).add(lamp.number)
    trusses = {element.element_id: element
               for element in config.stage_elements}
    text = QCoreApplication.translate(
        "FixtureNumbering", "Number {0} is on {1} more than once.")
    return " · ".join(text.format(
        ", ".join(map(str, sorted(numbers))), name_of(trusses[key]))
        for key, numbers in found.items())
