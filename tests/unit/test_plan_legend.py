"""The legend on the stage plan: an entry for each sign that is on the plan
and for no other, drawn as it is there, and no text is cut.

It showed dashed lines that are nowhere on the plan, did not explain the dots,
and the title block covered its end. Stage 8 of docs/stage-setup-plan.md,
finding 48.
"""

import pytest
from PyQt6.QtCore import QRect
from PyQt6.QtGui import QColor, QFontMetrics, QFontMetricsF

from config.models import (
    Configuration, Fixture, FixtureMode, Spot, StageElement, StageLayer)
from gui.stage_items import FixtureItem


def lamp(n, mounting="hanging", pitch=90.0, layer="", x_m=None, **more):
    return Fixture(
        universe=1, address=n, manufacturer="M", model="X", name=f"P{n}",
        groups=[], current_mode="S",
        available_modes=[FixtureMode(name="S", channels=4)], type="PAR",
        x=n - 4.0 if x_m is None else x_m, y=0.0, z=1.0, z_uses_group_default=False,
        orientation_uses_group_default=False, mounting=mounting, pitch=pitch,
        layer=layer, **more)


def full_config():
    return Configuration(
        fixtures=[lamp(1, layer="Sky"), lamp(2, "standing", -90.0),
                  lamp(3, pitch=45.0), lamp(4, "wall_back", 0.0),
                  lamp(5, "standing", -20.0), lamp(6, "custom", 33.0),
                  lamp(7, docked_to="t")],
        stage_layers=[StageLayer("Sky", 5.0), StageLayer("Floor", 0.0)],
        stage_elements=[StageElement(kind="truss-straight", x=3.0, y=0.0,
                                     width=3.0, depth=0.3, element_id="t")],
        spots={"A": Spot(name="A", x=-3.0, y=-2.0)})


@pytest.fixture
def make_tab(qapp):
    from gui.tabs.stage_tab import StageTab
    from gui.theme_manager import ThemeManager
    ThemeManager().apply(qapp, "dark")
    tabs = []

    def make(config):
        tab = StageTab(config)
        tab.update_from_config()
        tabs.append(tab)
        return tab
    axes = FixtureItem.show_orientation_axes
    yield make
    FixtureItem.show_orientation_axes = axes
    for tab in tabs:
        tab.deleteLater()
    ThemeManager().apply(qapp, "dark")      # the next test expects it


def texts(tab):
    """The legend, brought up to date as after a change on the plan."""
    if tab._panel_timer.isActive():
        tab._panel_timer.stop()
        tab._refresh_panel()
    return tab.plan_legend.texts()


ALL = ["HANGING", "HANGING, TILTED", "STANDING", "STANDING, TILTED", "WALL",
       "OWN ANGLE", "ON A TRUSS", "TRUSS", "MARK"]


def test_an_empty_plan_has_no_legend(make_tab):
    tab = make_tab(Configuration())
    assert texts(tab) == [] and tab.plan_legend.isHidden()


def test_everything_on_the_plan_has_an_entry(make_tab):
    tab = make_tab(full_config())
    assert texts(tab) == ALL
    tab.show_axes_checkbox.setChecked(True)
    assert texts(tab) == ALL + ["X", "Y", "Z"]
    tab.show_axes_checkbox.setChecked(False)
    assert texts(tab) == ALL


def test_only_what_is_there(make_tab):
    tab = make_tab(Configuration(fixtures=[lamp(1)]))
    assert texts(tab) == ["HANGING"]
    tab = make_tab(Configuration(stage_elements=[
        StageElement(kind="drum-riser", element_id="d")]))
    assert texts(tab) == []         # a picture explains itself


def test_the_entries_of_the_layers_need_an_active_one(make_tab):
    config = full_config()
    tab = make_tab(config)
    tab._set_active_layer("Sky")
    assert texts(tab) == ["ACTIVE LAYER", "OTHER LAYERS"] + ALL
    tab._set_active_layer("Floor")      # nothing is on it
    assert texts(tab) == ["OTHER LAYERS"] + ALL
    tab._set_active_layer(None)
    for fixture in config.fixtures:
        fixture.layer = "Sky"
    config.stage_elements[0].layer = "Sky"
    tab.update_from_config()
    tab._set_active_layer("Sky")
    assert texts(tab) == ["ACTIVE LAYER"] + ALL


def test_lamps_on_no_layer_that_can_be_hung_on_the_active_truss(make_tab):
    config = full_config()
    config.stage_elements[0].layer = config.fixtures[6].layer = "Sky"
    tab = make_tab(config)
    tab._set_active_layer("Sky")
    assert texts(tab) == ["ACTIVE LAYER", "NO LAYER"] + ALL
    config.fixtures[1].layer = "Floor"
    tab.update_from_config()
    assert texts(tab) == ["ACTIVE LAYER", "NO LAYER", "OTHER LAYERS"] + ALL


def test_lamps_in_one_place(make_tab):
    config = Configuration(fixtures=[lamp(1), lamp(2)])
    tab = make_tab(config)
    assert texts(tab) == ["HANGING"]
    config.fixtures[1].x = config.fixtures[0].x
    tab.update_from_config()
    assert texts(tab) == ["HANGING", "STACKED"]
    config.stage_layers = [StageLayer("Sky", 5.0, visible=False)]
    config.fixtures[1].layer = "Sky"
    tab.update_from_config()
    assert texts(tab) == ["HANGING"]


def test_a_hidden_layer_is_not_on_the_plan(make_tab, monkeypatch):
    from PyQt6.QtWidgets import QMessageBox
    monkeypatch.setattr(QMessageBox, "question",
                        lambda *a, **k: QMessageBox.StandardButton.Yes)
    config = Configuration(
        fixtures=[lamp(1, layer="Sky"), lamp(2, "standing", -90.0)],
        stage_layers=[StageLayer("Sky", 5.0)])
    tab = make_tab(config)
    assert texts(tab) == ["HANGING", "STANDING"]
    tab.layer_picker.eye_clicked.emit("Sky")
    assert texts(tab) == ["STANDING"]
    tab._select_layer_row("Sky")
    tab._remove_layer()         # its lamps are back, without a layer
    assert texts(tab) == ["HANGING", "STANDING"]


def test_it_follows_changes_on_the_plan(make_tab):
    config = Configuration(fixtures=[lamp(1)])
    tab = make_tab(config)
    view = tab.stage_view
    view.add_stage_element_at("truss-straight", 0.0, 2.0)
    assert texts(tab) == ["HANGING", "TRUSS"]
    view.add_spot(0.0, 0.0)
    assert texts(tab) == ["HANGING", "TRUSS", "MARK"]
    view.delete_spots(list(config.spots))
    assert texts(tab) == ["HANGING", "TRUSS"]


@pytest.mark.parametrize("german", [False, True])
@pytest.mark.parametrize("width", [1400, 900, 560, 420])
def test_no_text_is_cut_and_nothing_covers_it(qapp, make_tab, german, width):
    from tests.visual.test_german_dialogs import _German
    translator = _German()
    if german:
        qapp.installTranslator(translator)
    try:
        tab = make_tab(full_config())
        tab.show_axes_checkbox.setChecked(True)
        tab._set_active_layer("Sky")
        view, legend = tab.stage_view, tab.plan_legend
        view.setFixedSize(width, 500)
        tab._position_plan_overlays()
        assert view.rect().contains(legend.geometry())
        assert not legend.geometry().intersects(tab.title_block.geometry())
        metrics = QFontMetrics(legend.font())
        places = legend._places
        for n, (_, text, mark, rect) in enumerate(places):
            assert legend.rect().contains(rect)
            assert rect.width() >= mark + metrics.horizontalAdvance(text)
            assert not any(rect.intersects(other[3])
                           for other in places[n + 1:])
        assert (legend.texts()[0] == "ACTIVE LAYER") != german
    finally:
        qapp.removeTranslator(translator)


@pytest.mark.parametrize("german", [False, True])
@pytest.mark.parametrize("size", [
    (1920, 1000), (1920, 960), (1600, 820), (1280, 640), (2560, 1360)])
def test_it_does_not_cover_the_word_at_the_front_edge(
        qapp, make_tab, german, size):
    """In the window of a normal screen, with every sign on the plan."""
    from gui.fonts import register_brand_fonts
    from tests.visual.test_german_dialogs import _German
    register_brand_fonts()
    translator = _German()
    if german:
        qapp.installTranslator(translator)
    try:
        config = full_config()
        config.stage_width, config.stage_height = 16.0, 12.0
        config.fixtures.append(lamp(8, x_m=-3.0))
        tab = make_tab(config)
        tab.resize(*size)
        tab.show()
        qapp.processEvents()
        view, legend = tab.stage_view, tab.plan_legend
        font, *word = view._audience()
        for axes, layer in ((False, None), (False, "Sky"), (True, "Sky")):
            tab.show_axes_checkbox.setChecked(axes)
            tab._set_active_layer(layer)
            qapp.processEvents()
            word_rect = view.mapFromScene(QFontMetricsF(
                font, view.viewport()).boundingRect(*word)).boundingRect()
            for _, text, _, rect in legend._places:
                assert not rect.translated(legend.pos()).intersects(
                    word_rect), text
            # The view knows its place also before it is fitted anew.
            assert view.audience_rect().adjusted(-2, -2, 2, 2).contains(
                word_rect)
            assert view.rect().contains(legend.geometry())
            assert not legend.geometry().intersects(
                tab.title_block.geometry())
        tab.hide()
    finally:
        qapp.removeTranslator(translator)


@pytest.mark.parametrize("theme", ["dark", "light"])
def test_the_marks_have_the_colours_of_the_plan(qapp, make_tab, theme):
    from gui.theme_manager import ThemeManager
    from gui.theme_style import active_tokens
    from tests.visual.harness import qimage_to_array
    tab = make_tab(full_config())
    tab.show_axes_checkbox.setChecked(True)
    ThemeManager().apply(qapp, theme)       # a switch reaches it
    tokens = active_tokens()
    legend = tab.plan_legend
    picture = legend.grab().toImage()

    def shows(text, token):
        place = next(p for p in legend._places if p[1] == text)
        rect = QRect(place[3].topLeft(), place[3].size())
        rect.setWidth(place[2])
        rgb = qimage_to_array(picture.copy(rect))[:, :, :3].astype(int)
        want = QColor(tokens[token]).getRgb()[:3]
        return (abs(rgb - want).max(axis=2) <= 30).any()
    for text, token in (
            ("HANGING", "mount_hanging"), ("HANGING, TILTED", "mount_hanging"),
            ("STANDING", "mount_standing"), ("WALL", "mount_wall"),
            ("OWN ANGLE", "mount_unknown"), ("TRUSS", "plan_truss"),
            ("X", "plan_axis_red"), ("Y", "plan_axis_green"),
            ("Z", "plan_axis_blue")):
        assert shows(text, token), (text, token)
    assert not shows("STANDING", "mount_hanging")


#: label, yaw, pitch, roll: the sign, tilted
SIGNS = {
    ("hanging", 0, 90, 0): ("hanging", False),
    ("custom", 45, 90, 0): ("hanging", False),      # turned on the plan
    ("custom", -170, -90, 0): ("standing", False),
    ("standing", 30, 90, 0): ("hanging", False),    # the angles count
    ("hanging", 30, 45, 0): ("hanging", True),
    ("custom", 0, 45, 0): ("own", True),
    ("custom", 90, 0, 0): ("wall", False),
    ("custom", -180, 0, 0): ("wall", False),        # as +180
    ("custom", 45, 0, 0): ("own", True),            # which wall is that?
    ("wall_left", 45, 0, 0): ("wall", False),       # turned with its truss
    # Nobody set them yet: a lamp that was just added.
    ("hanging", 0, 0, 0): ("hanging", False),
    ("standing", 0, 0, 0): ("standing", False),
}


@pytest.mark.parametrize("pose", SIGNS)
def test_a_turned_lamp_still_hangs(make_tab, pose):
    """Finding 51: the dot, the legend and the panel say the same, and
    looking at a lamp does not change its angles."""
    mounting, yaw, pitch, roll = pose
    name, tilted = SIGNS[pose]
    config = Configuration(fixtures=[lamp(1, mounting, pitch, yaw=yaw,
                                          roll=roll)])
    tab = make_tab(config)
    item = tab.stage_view.fixtures["P1"]
    assert item.mounting_sign() == (name, tilted)
    assert (item._wall_mark() is not None) == (name == "wall")
    assert texts(tab) == [{
        "hanging": "HANGING", "standing": "STANDING", "wall": "WALL",
        "own": "OWN ANGLE"}[name] + ", TILTED" * (tilted and name != "own")]
    item.setSelected(True)
    checked = [key for key, button in
               tab.orientation_panel.preset_buttons.items()
               if button.isChecked()]
    if not tilted and pose[0] != "wall_left":
        assert checked[0].split("_")[0] == name
    fixture = config.fixtures[0]
    assert (fixture.mounting, fixture.yaw, fixture.pitch, fixture.roll) == pose


def test_a_lamp_turned_in_the_panel_stays_hanging(make_tab):
    config = Configuration(fixtures=[lamp(1)])
    tab = make_tab(config)
    tab.stage_view.fixtures["P1"].setSelected(True)
    tab.orientation_panel.yaw_spin.setValue(30.0)
    fixture = config.fixtures[0]
    assert (fixture.mounting, fixture.yaw, fixture.pitch) == (
        "hanging", 30.0, 90.0)
    assert texts(tab) == ["HANGING"]
    tab.orientation_panel.pitch_spin.setValue(40.0)
    assert fixture.mounting == "custom" and texts(tab) == ["OWN ANGLE"]
