"""Stage layers stand in the order of their height wherever they are listed,
the lowest first, and a hidden one is passed over by the key L.

Stage 8 of docs/stage-setup-plan.md, finding 48.
"""

import pickle

import pytest
from PyQt6.QtWidgets import QMenu

from config.models import Configuration, StageLayer
from tests.unit.test_layer_picker import layer_names
from tests.unit.test_plot_truth import page
from tests.unit.test_stage_mouse import Plan, _lamp, right_click

MADE = [("Top", 6.0), ("Floor", 0.0), ("Mid B", 3.0), ("Mid A", 3.0)]
SHOWN = ["Floor", "Mid B", "Mid A", "Top"]


@pytest.fixture
def tab(qapp):
    from gui.tabs.stage_tab import StageTab
    config = Configuration(
        fixtures=[_lamp("PAR 1", -3.0, -2.0), _lamp("PAR 2", 3.0, -2.0)],
        stage_layers=[StageLayer(*layer) for layer in MADE])
    tab = StageTab(config)
    tab.update_from_config()
    tab.resize(1280, 642)
    tab.show()
    qapp.processEvents()
    yield tab
    tab.hide()
    tab.cleanup()
    tab.deleteLater()


def names(texts):
    """The layers among some texts that start with their name."""
    known = [name for name, _ in MADE] + ["Truss 1"]
    return [name for text in texts for name in known
            if text.upper().startswith(name.upper())]


def every_list(tab):
    """What each place that lists the layers shows, by its name."""
    config, layer_list, combo = tab.config, tab.layer_list, tab.layer_combo
    return {
        "drop-down": layer_names(tab),
        "side panel": names(layer_list.item(n).text()
                            for n in range(layer_list.count())),
        "inspector": list(tab._layer_row_labels),
        "combo": names(combo.itemText(n) for n in range(combo.count())),
        "plot": [text.split(" = ")[1].rsplit(" (", 1)[0]
                 for text in page(config).texts if text.startswith("L")
                 and " = " in text],
    }


def test_every_list_starts_with_the_lowest(tab):
    before = pickle.dumps(tab.config)
    lists = every_list(tab)
    assert lists == dict.fromkeys(lists, SHOWN)
    texts = page(tab.config).texts
    assert "L1 = Floor (0 m, 0)" in texts and "L4 = Top (6 m, 0)" in texts
    # Sorting is only for the eye: nothing to save.
    assert [x.name for x in tab.config.stage_layers] == [n for n, _ in MADE]
    assert pickle.dumps(tab.config) == before


@pytest.mark.parametrize("thing", ["lamp", "truss"])
def test_the_menus_too(tab, monkeypatch, thing):
    plan = Plan(tab.stage_view, tab.config)
    place = (-3.0, -2.0)
    if thing == "truss":
        place = (0.0, 1.0)
        plan.truss(*place)
    offered = []
    monkeypatch.setattr(QMenu, "exec", lambda menu, *_: offered.extend(
        action.text() for entry in menu.actions() if entry.menu()
        and entry.text() == "Assign to Layer"
        for action in entry.menu().actions()))
    right_click(plan, *place)
    assert names(offered) == (
        ["Floor", "Mid B", "Mid A", "Truss 1", "Top"] if thing == "truss"
        else SHOWN)


def test_another_height_moves_a_layer_at_once(tab, monkeypatch):
    monkeypatch.setattr(tab, "_layer_dialog", lambda *a, **k: ("Floor", 5.0))
    tab._select_layer_row("Floor")
    tab._edit_layer()
    lists = every_list(tab)
    assert lists == dict.fromkeys(lists, ["Mid B", "Mid A", "Floor", "Top"])
    # Edit and - are for the layer that was chosen, not for its old row.
    assert tab._selected_layer().name == "Floor"
    tab.stage_view.rig_undo.stack.undo()
    tab.update_from_config()
    lists = every_list(tab)
    assert lists == dict.fromkeys(lists, SHOWN)


def test_a_higher_truss_takes_its_layer_along(tab):
    plan = Plan(tab.stage_view, tab.config)
    truss = plan.truss()
    assert every_list(tab)["side panel"][3:] == ["Truss 1", "Top"]
    tab.stage_view.set_truss_height(truss, 7.0)
    lists = every_list(tab)
    assert lists == dict.fromkeys(lists, [*SHOWN, "Truss 1"])


def test_the_key_passes_over_hidden_layers(tab):
    tab._set_layer_visible("Mid B", False)
    seen = []
    for _ in range(4):
        tab._layer_cycle_shortcut.activated.emit()
        seen.append(tab.stage_view.active_layer)
    assert seen == ["Floor", "Mid A", "Top", None]
    assert not tab.config.get_stage_layer("Mid B").visible
    for name in SHOWN:
        tab._set_layer_visible(name, False)
    tab._layer_cycle_shortcut.activated.emit()
    assert tab.stage_view.active_layer is None


def test_a_hidden_layer_keeps_its_number_on_the_plot(tab):
    tab._set_layer_visible("Mid B", False)
    tab.config.fixtures[0].layer = "Mid B"
    tab.config.fixtures[1].layer = "Floor"
    tab._set_layer_visible("Floor", False)
    texts = page(tab.config).texts
    assert "L3 = Mid A (3 m, 0)" in texts
    assert "Not shown: Floor (1 lamp), Mid B (1 lamp)" in texts
