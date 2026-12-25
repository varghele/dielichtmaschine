"""Lamps that come without a place get one in a row at the front edge, those
that bring one keep it (finding 15 of docs/stage-setup-plan.md). Adding and
duplicating on the Fixtures tab: test_fixtures_undo.py."""

import copy

import pytest
from PyQt6.QtWidgets import QDialog, QFileDialog, QMessageBox

from config.models import Configuration
from tests.e2e.test_stage_undo import rig
from tests.unit.test_csv_table_import import VENUE_CSV, write_csv
from utils.create_workspace import create_qlc_workspace
from utils.fixture_io import write_fixture_list_json

PLACES = [(f.x, f.y) for f in rig().fixtures]


def places(config):
    return [(f.x, f.y) for f in config.fixtures]


@pytest.fixture
def window(main_window, monkeypatch):
    main_window.config = rig()
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)
    monkeypatch.setattr(main_window, "_confirm_replace_project",
                        lambda *a: True)
    return main_window


def choose(monkeypatch, path):
    monkeypatch.setattr(QFileDialog, "getOpenFileName",
                        lambda *a, **k: (str(path), ""))


def test_a_workspace_of_qlc(window, monkeypatch, tmp_path):
    path = tmp_path / "rig.qxw"
    create_qlc_workspace(rig(), output_path=str(path))
    choose(monkeypatch, path)
    window.import_workspace()
    assert places(window.config) == [(n - 3.0, -2.5) for n in range(7)]
    items = window.stage_tab.stage_view.fixtures.values()
    assert len({(i.pos().x(), i.pos().y()) for i in items}) == 7


def test_a_lighting_table(window, dialogs, tmp_path):
    path = write_csv(tmp_path / "venue.csv", VENUE_CSV)

    def fill(wizard):
        wizard.set_source_file(str(path))
        for _ in range(3):
            wizard._go_next()
        return QDialog.DialogCode.Accepted

    dialogs.on("CsvImportWizard", fill)
    window.import_csv_lighting_table()
    assert places(window.config) == PLACES + [
        (x, -2.5) for x in (-1.0, 0.0, 1.0)]


def test_a_fixture_list_keeps_its_places(window, monkeypatch, tmp_path):
    path = str(tmp_path / "rig.json")
    write_fixture_list_json(path, rig())
    choose(monkeypatch, path)
    monkeypatch.setattr(QMessageBox, "exec", lambda *a: 0)
    monkeypatch.setattr(QMessageBox, "clickedButton", lambda box: next(
        b for b in box.buttons() if b.text() == "Replace"))
    window.import_fixture_list_file()
    assert places(window.config) == [pytest.approx(p) for p in PLACES]


@pytest.mark.parametrize("answer", ["Replace", "Add"])
def test_a_fixture_list_without_places(
        window, monkeypatch, tmp_path, answer):
    """Only the required columns, and one lamp that says where it is."""
    path = tmp_path / "rig.csv"
    path.write_text(
        "manufacturer,model,universe,address,name,x,y\n"
        + "".join(f"M,X,2,{n * 10 + 1},New {n},,\n" for n in range(5))
        + "M,X,2,101,Placed,1.5,0\n")
    choose(monkeypatch, path)
    monkeypatch.setattr(QMessageBox, "exec", lambda *a: 0)
    monkeypatch.setattr(QMessageBox, "clickedButton", lambda box: next(
        b for b in box.buttons() if b.text() == answer))
    window.import_fixture_list_file()
    new = places(window.config)[-6:]
    assert new == [(n - 2.0, -2.5) for n in range(5)] + [(1.5, 0.0)]
    if answer == "Add":
        assert places(window.config)[:-6] == PLACES


def test_opening_and_saving_move_nothing(window, tmp_path):
    """Not even the pile of an older project."""
    config = rig()
    for lamp in config.fixtures[:3]:
        lamp.x = lamp.y = 0.0
    before = copy.deepcopy(places(config))
    path = str(tmp_path / "pile.lms")
    config.save(path)
    window._pending_config_path = path
    window._do_load_configuration()
    assert places(window.config) == before
    window.config.save(path)
    assert places(Configuration.load(path)) == before
