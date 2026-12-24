"""A renamed mark or stage layer takes everything that refers to it along
(code review 2026-12: #10, #69), driven through the real MainWindow."""
from __future__ import annotations

import pytest
from PyQt6.QtCore import QPointF, Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QMessageBox

from config.models import (Configuration, Fixture, FixtureGroup, FixtureMode,
                           LightBlock, LightLane, MovementBlock, Song,
                           ShowPart, Spot, TimelineData, Universe)
from tests.e2e.conftest import (MH_MFR, MH_MODEL, TAB_SHOWS, TAB_STAGE,
                                goto_tab)
from tests.e2e.test_project_file_safety import save


def _block(start, spot):
    return LightBlock(start_time=start, end_time=start + 1.0, effect_name="",
                      movement_blocks=[MovementBlock(
                          start_time=start, end_time=start + 1.0,
                          target_spot_name=spot)])


def _song(name, *blocks):
    return Song(name=name, parts=[ShowPart(
        name="A", color="#fff", signature="4/4", bpm=120, num_bars=8,
        transition="instant")], timeline_data=TimelineData(
        lanes=[LightLane(name="Lane", fixture_targets=["Movers"],
                         light_blocks=list(blocks))]))


@pytest.fixture
def window(main_window, tmp_path):
    mover = Fixture(universe=1, address=1, manufacturer=MH_MFR,
                    model=MH_MODEL, name="MH", groups=["Movers"],
                    current_mode="Std", type="MH", z=2.6,
                    available_modes=[FixtureMode(name="Std", channels=16)])
    config = Configuration(
        fixtures=[mover], groups={"Movers": FixtureGroup("Movers", [mover])},
        songs={"One": _song("One", _block(0, "Singer"), _block(2, "Crowd"),
                            _block(4, "Singer")),
               "Two": _song("Two", _block(0, "Singer"))},
        spots={n: Spot(name=n, x=1.0, y=0.0)
               for n in ("Crowd", "Singer", "Stage")},
        universes={1: Universe(id=1, name="U", output={})})
    path = str(tmp_path / "p.lms")
    config.save(path)
    main_window._pending_config_path = path
    main_window._do_load_configuration()
    return main_window


def targets(config):
    return {name: [m.target_spot_name
                   for lane in song.timeline_data.lanes
                   for block in lane.light_blocks
                   for m in block.movement_blocks]
            for name, song in config.songs.items()}


def rename_mark(window, inputs, old, new):
    goto_tab(window, TAB_STAGE)
    window.stage_tab._select_mark_in_list(old)
    inputs.answer("Rename Mark", new)
    window.stage_tab._rename_selected_mark()


class TestRenamedMark:
    def test_every_song_follows(self, window, inputs, message_boxes):
        rename_mark(window, inputs, "Singer", "Lead")
        saved = save(window, message_boxes)
        assert list(saved.spots) == ["Crowd", "Lead", "Stage"]
        assert targets(saved) == {"One": ["Lead", "Crowd", "Lead"],
                                  "Two": ["Lead"]}

    def test_pending_undone_and_copied_blocks_follow(self, window, inputs):
        from timeline_ui.effect_clipboard import copy_effect, paste_effect
        from timeline_ui.undo_commands import DeleteBlockCommand
        goto_tab(window, TAB_SHOWS)
        window.shows_tab._load_show("One")
        widget = window.shows_tab.lane_widgets[0]
        first, _crowd, last = widget.lane.light_blocks
        copy_effect(first)
        window.undo_stack.push(DeleteBlockCommand(widget, first))
        assert len(widget.lane.light_blocks) == 2
        fresh = _block(6, "Singer")
        widget.lane.light_blocks.append(fresh)      # not written back yet

        rename_mark(window, inputs, "Singer", "Lead")
        assert paste_effect(0.0).movement_blocks[0].target_spot_name == "Lead"
        window.undo_stack.undo()
        assert {b.movement_blocks[0].target_spot_name
                for b in (first, last, fresh)} == {"Lead"}

    def test_a_movement_trimmed_off_follows(self, window, inputs):
        """Undoing the trim brings it back."""
        from timeline_ui.undo_commands import EnvelopeEditCommand
        from utils.envelope_edit import EnvelopeState, apply
        goto_tab(window, TAB_SHOWS)
        window.shows_tab._load_show("One")
        widget = window.shows_tab.lane_widgets[0]
        block = widget.lane.light_blocks[0]
        block.movement_blocks[0].end_time = 0.4
        block.movement_blocks.append(MovementBlock(
            start_time=0.6, end_time=1.0, target_spot_name="Singer"))
        before = EnvelopeState.capture(block)
        apply(block, before, "right", 0.5, False)
        window.undo_stack.push(EnvelopeEditCommand(
            widget, block, before, EnvelopeState.capture(block)))
        assert len(block.movement_blocks) == 1

        rename_mark(window, inputs, "Singer", "Lead")
        window.undo_stack.undo()
        assert [m.target_spot_name for m in block.movement_blocks] == \
            ["Lead", "Lead"]

    def test_the_live_position_stays(self, window, inputs):
        from utils.position_presets import mark_id
        state = window.live_tab.state
        state.set_selection(["Movers"])
        state.positions = {"Movers": mark_id("Singer")}
        state.position_labels = {mark_id("Singer"): "Singer"}
        rename_mark(window, inputs, "Singer", "Lead")
        for index in range(7):
            goto_tab(window, index)
        assert state.positions == {"Movers": mark_id("Lead")}
        assert state.position_labels == {mark_id("Lead"): "Lead"}


class TestDeletedMark:
    @pytest.mark.parametrize("from_plan", [False, True])
    def test_asks_when_a_song_aims_at_it(self, window, message_boxes,
                                         from_plan):
        stage = window.stage_tab
        goto_tab(window, TAB_STAGE)

        def delete(name):
            if from_plan:
                stage.stage_view.scene.clearSelection()
                stage.stage_view.spots[name].setSelected(True)
                QTest.keyClick(stage.stage_view, Qt.Key.Key_Delete)
            else:
                stage._select_mark_in_list(name)
                stage._remove_selected_mark()
        message_boxes.expect("Delete Mark?")    # answers No
        delete("Singer")
        assert "Singer" in window.config.spots
        with pytest.MonkeyPatch.context() as m:
            m.setattr(QMessageBox, "question",
                      lambda *a, **k: QMessageBox.StandardButton.Yes)
            delete("Singer")
        assert "Singer" not in window.config.spots
        delete("Stage")     # no block aims at it: no question
        assert list(window.config.spots) == ["Crowd"]


class TestTrussLayer:
    def _drop(self, window):
        """Drop the fixture onto the truss."""
        view = window.stage_tab.stage_view
        item = view.fixtures["MH"]
        item.setPos(QPointF(*view.meters_to_pixels(0.0, 0.0)))
        view.handle_fixture_drop(item)
        fixture = window.config.fixtures[0]
        return fixture.layer, fixture.z

    def _with_truss(self, window):
        goto_tab(window, TAB_STAGE)
        stage = window.stage_tab
        truss = stage.stage_view.add_stage_element("truss-straight")
        stage._refresh_layer_list()
        stage.layer_list.setCurrentRow(0)
        return stage, truss

    def test_a_renamed_layer_keeps_its_truss(self, window, monkeypatch,
                                             message_boxes):
        stage, truss = self._with_truss(window)
        monkeypatch.setattr(stage, "_layer_dialog",
                            lambda *a, **k: ("Front", 5.0))
        stage._edit_layer()
        assert truss.label == "Front"
        assert self._drop(window) == ("Front", 5.0)
        assert [e.layer for e in save(window, message_boxes).stage_elements] \
            == ["Front"]

    def test_a_removed_layer_is_not_referred_to(self, window, monkeypatch):
        """A later layer of the same name is another layer."""
        stage, truss = self._with_truss(window)
        monkeypatch.setattr(QMessageBox, "question",
                            lambda *a, **k: QMessageBox.StandardButton.Yes)
        stage._remove_layer()
        assert truss.layer == ""
        assert self._drop(window) == ("", 4.0)  # the height of the truss
