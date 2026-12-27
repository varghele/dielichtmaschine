"""Fixture names are labels: renaming one, or giving two fixtures the same
name, must not cost a fixture its place, its pose or its light (code
review 2026-12: #12, #67)."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest

from config.models import (Configuration, Fixture, FixtureGroup, FixtureMode,
                           Universe)
from tests.e2e.conftest import (MH_MFR, MH_MODEL, TAB_FIXTURES, TAB_STAGE,
                                goto_tab)
from tests.e2e.test_project_file_safety import save


def _mover(name, address, **kw):
    return Fixture(universe=1, address=address, manufacturer=MH_MFR,
                   model=MH_MODEL, name=name, groups=["Movers"],
                   current_mode="Std", type="MH",
                   available_modes=[FixtureMode(name="Std", channels=16)],
                   orientation_uses_group_default=False,
                   z_uses_group_default=False, mounting="hanging",
                   pitch=90.0, **kw)


def rig(*names):
    fixtures = [_mover(name, 1 + 16 * i, x=-3.0 + 3 * i, y=1.0, z=3.0 + i,
                       invert_pan=i == 0)
                for i, name in enumerate(names)]
    return Configuration(
        fixtures=fixtures,
        groups={"Movers": FixtureGroup("Movers", list(fixtures))},
        universes={1: Universe(id=1, name="U", output={})})


@pytest.fixture
def opened(main_window, tmp_path):
    def open_rig(*names):
        path = str(tmp_path / "rig.lms")
        rig(*names).save(path)
        main_window._pending_config_path = path
        main_window._do_load_configuration()
        return main_window
    return open_rig


def places(config):
    return [(f.name, round(f.x, 2), round(f.y, 2), round(f.z, 2))
            for f in config.fixtures]


def move(stage_tab, index, x, y):
    view = stage_tab.stage_view
    item = list(view.fixtures.values())[index]
    item.setPos(*view.meters_to_pixels(x, y))


def rename_first(window, name):
    window.fixtures_tab.table.selectRow(0)
    edit = window.fixtures_tab.insp_name
    edit.selectAll()
    QTest.keyClicks(edit, name)
    QTest.keyClick(edit, Qt.Key.Key_Return)


def test_a_renamed_fixture_still_moves_on_the_stage(opened, message_boxes):
    window = opened("A", "B")
    goto_tab(window, TAB_STAGE)
    goto_tab(window, TAB_FIXTURES)
    rename_first(window, "Lead")
    move(window.stage_tab, 0, 3.0, 2.0)     # before the views catch up
    assert places(save(window, message_boxes))[0] == ("Lead", 3.0, 2.0, 3.0)
    goto_tab(window, TAB_STAGE)
    move(window.stage_tab, 0, 1.0, 0.5)
    assert places(save(window, message_boxes)) == [
        ("Lead", 1.0, 0.5, 3.0), ("B", 0.0, 1.0, 4.0)]


class TestTwoFixturesWithOneName:
    def test_each_keeps_its_place(self, opened, message_boxes):
        window = opened("Par", "Par", "Par")
        goto_tab(window, TAB_STAGE)
        before = places(window.config)
        assert before == [("Par", -3.0, 1.0, 3.0), ("Par", 0.0, 1.0, 4.0),
                          ("Par", 3.0, 1.0, 5.0)]
        assert places(save(window, message_boxes)) == before
        move(window.stage_tab, 1, 0.5, -1.0)
        before[1] = ("Par", 0.5, -1.0, 4.0)
        assert places(save(window, message_boxes)) == before

    def test_the_panel_edits_the_selected_one(self, opened):
        window = opened("Par", "Par")
        goto_tab(window, TAB_STAGE)
        list(window.stage_tab.stage_view.fixtures.values())[1].setSelected(
            True)
        panel = window.stage_tab.orientation_panel
        assert not panel.invert_pan_checkbox.isChecked()
        panel.z_spin.setValue(6.0)
        assert [f.z for f in window.config.fixtures] == [3.0, 6.0]

    def test_the_group_order_survives_a_reopen(self, opened, message_boxes):
        window = opened("Par", "Other", "Par")
        group = window.config.groups["Movers"]
        first, other, last = window.config.fixtures
        group.fixtures = [first, other, last]
        window.fixtures_tab._update_groups()
        saved = save(window, message_boxes)
        assert [f.address for f in saved.groups["Movers"].fixtures] == [
            1, 17, 33]

    def test_both_get_light(self):
        """One channel map per fixture, and each finds its own."""
        from utils.artnet.dmx_manager import DMXManager, channel_map_of
        config = rig("Par", "Par")
        maps = DMXManager.build_fixture_maps(config)
        assert [channel_map_of(maps, f).base_address
                for f in config.fixtures] == [0, 16]

    def test_an_unknown_model_does_not_drive_its_namesake(self):
        """The second fixture has no definition, so nothing may be
        written for it, least of all to the first one's channels."""
        from utils.artnet.dmx_manager import DMXManager, channel_map_of
        config = rig("Par", "Par")
        known, unknown = config.fixtures
        unknown.model = "No such model"
        maps = DMXManager.build_fixture_maps(config)
        assert channel_map_of(maps, known).base_address == 0
        assert channel_map_of(maps, unknown) is None

    def test_both_are_in_the_3d_view(self, monkeypatch):
        from visualizer.renderer.fixtures import FixtureManager
        manager = FixtureManager(None)
        monkeypatch.setattr(manager, "_create_fixture", lambda data:
                            SimpleNamespace(
                                position=data["position"], universe=1,
                                address=data["address"], release=lambda: None,
                                mounting="hanging", yaw=0.0, pitch=0.0,
                                roll=0.0))
        payload = [{"name": "Par", "address": a,
                    "position": {"x": a, "y": 0, "z": 0}} for a in (1, 17)]
        manager.update_fixtures(payload)
        assert [f.address for f in manager.fixtures.values()] == [1, 17]
        manager.update_fixtures(payload[:1])
        assert [f.address for f in manager.fixtures.values()] == [1]


def test_a_renamed_fixture_keeps_its_place_in_the_group(opened):
    from utils.fixture_io import apply_fixture_list
    window = opened("A", "B", "C")
    goto_tab(window, TAB_FIXTURES)
    rename_first(window, "Lead")
    apply_fixture_list(window.config, [_mover("New", 100)])
    assert [f.name for f in window.config.groups["Movers"].fixtures] == [
        "Lead", "B", "C", "New"]


def test_a_fixture_keeps_its_light_while_it_is_renamed(opened):
    """The output rebuilds its maps only after the typing stops."""
    from utils.artnet.dmx_manager import channel_map_of
    window = opened("A", "B")
    goto_tab(window, TAB_FIXTURES)
    maps = window.output_arbiter()._fixture_maps
    rename_first(window, "B2")
    assert maps is window._output_arbiter._fixture_maps
    assert [channel_map_of(maps, f).base_address
            for f in window.config.fixtures] == [0, 16]
