"""The rules of authoring/edits.py are those of the app: the same edit is
made on the widgets of the timeline and as an operation, and has to give
the same blocks."""

import copy
import os
from types import SimpleNamespace

import pytest
from PyQt6.QtCore import QEvent, QPointF, Qt
from PyQt6.QtGui import QMouseEvent

from authoring import edits
from authoring.difference import same
from authoring.edits import apply_operations
from config.models import (ColourBlock, Configuration, DimmerBlock,
                           LightBlock, LightLane, MovementBlock, ShowPart,
                           Song, SpecialBlock, TimelineData)
from riffs.riff_library import RiffLibrary
from timeline.light_lane import LightLane as RuntimeLane
from timeline.song_structure import SongStructure
from timeline_ui import effect_clipboard
from timeline_ui.light_block_widget import LightBlockWidget
from timeline_ui.light_lane_widget import LightLaneWidget, add_pasted_effects

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(__file__)))
LIBRARY = RiffLibrary()


def _part(name, bars=4, bpm=120.0, transition="instant"):
    return ShowPart(name=name, color="#ffffff", signature="4/4", bpm=bpm,
                    num_bars=bars, transition=transition)


@pytest.fixture
def config():
    config = Configuration.load(
        os.path.join(ROOT, "demos", "shows", "club_band.lms"))
    first = LightBlock(0, 8, "", provenance="morphed:x", dimmer_blocks=[
        DimmerBlock(0, 8, intensity=100, ramp_out=1)], colour_blocks=[
        ColourBlock(0, 4, red=255), ColourBlock(4, 8, blue=255)],
        special_blocks=[SpecialBlock(0, 2)])
    second = LightBlock(10, 12, "", dimmer_blocks=[DimmerBlock(10, 12)],
                        movement_blocks=[MovementBlock(10, 11)])
    config.songs = {"Song": Song(
        name="Song", parts=[_part("Verse"), _part("Chorus"),
                            _part("Glide", 4, 180, "gradual"),
                            _part("Fast", 8, 180)],
        palette={"primary": [10, 20, 30]},
        timeline_data=TimelineData(lanes=[LightLane(
            "A", ["Movers"], light_blocks=[first, second])]))}
    return config


@pytest.fixture
def app(qapp, config):
    """The lane as the app has it, on blocks of its own."""
    structure = SongStructure()
    structure.load_from_show_parts(copy.deepcopy(config.songs["Song"].parts))
    lane = RuntimeLane.from_data_model(copy.deepcopy(
        config.songs["Song"].timeline_data.lanes[0]))
    widget = LightLaneWidget(lane, list(config.groups), config=config)
    widget.set_song_structure(structure)
    widget.riff_library = LIBRARY
    # Blocks are put at exact times here.
    widget.timeline_widget.set_snap_to_grid(False)
    yield widget
    widget.deleteLater()


def _same_as(app, config, *operations):
    """Do the operations and compare the lane with that of the app."""
    apply_operations(config, "Song", list(operations), LIBRARY)
    ours = config.songs["Song"].timeline_data.lanes[0].light_blocks
    theirs = app.lane.light_blocks
    assert same(ours, theirs), f"\n{ours}\n{theirs}"
    assert [b.provenance for b in ours] == [b.provenance for b in theirs]
    return ours


def _widget_of(app, number) -> LightBlockWidget:
    block = app.lane.light_blocks[number]
    return next(w for w in app.light_block_widgets if w.block is block)


class TestNewBlocks:
    @pytest.mark.parametrize("start", [13.0, 6.0, 1.0],
                             ids=["free", "crossfade", "inside"])
    def test_add_block(self, app, config, start):
        app.timeline_widget.playhead_position = start
        app.add_light_block()
        kinds = {kind: {} for kind in edits.FIELDS
                 if getattr(app.capabilities, f"has_{kind}")}
        assert {"dimmer", "movement"} <= set(kinds)
        _same_as(app, config, {"op": "add_block", "lane": "L1",
                               "start": start, "end": start + 4, **kinds})

    @pytest.mark.parametrize("kind", ["dimmer", "colour", "movement",
                                      "special"])
    @pytest.mark.parametrize("start, end", [(9, 11), (5, 14), (3, 4)])
    def test_into_a_block(self, app, config, kind, start, end):
        _widget_of(app, 0)._create_sublane_block(kind, start, end)
        ours = _same_as(app, config, {
            "op": "add_block", "block": "L1.B1",
            kind: {"start": start, "end": end}})
        assert ours[0].modified == app.lane.light_blocks[0].modified

    def test_special_blocks_do_not_overlap(self, app, config):
        _widget_of(app, 0)._create_sublane_block("special", 1, 3)
        assert len(app.lane.light_blocks[0].special_blocks) == 1
        with pytest.raises(edits.AuthoringError):
            _same_as(app, config, {"op": "add_block", "block": "L1.B1",
                                   "special": {"start": 1, "end": 3}})

    def test_shortest_block(self):
        assert edits.SHORTEST_NEW_S \
            == LightBlockWidget.MIN_SUBLANE_BLOCK_DURATION

    def test_names_of_lanes(self, config):
        from gui.tabs.shows_tab import ShowsTab
        for names in (["Lane 1"], ["Lane 2"], ["Lane 3", "x"]):
            lanes = [LightLane(name) for name in names]
            made = []
            ShowsTab._add_new_lane(SimpleNamespace(
                current_song_name="Song",
                is_current_song_locked=lambda: False,
                lane_widgets=[SimpleNamespace(lane=lane) for lane in lanes],
                _add_lane_widget=made.append,
                _get_undo_stack=lambda: None))
            config.songs["Song"].timeline_data.lanes = lanes
            apply_operations(config, "Song", [
                {"op": "add_lane", "targets": ["Movers"]}])
            assert config.songs["Song"].timeline_data.lanes[-1].name \
                == made[0].name


class TestChanges:
    def _drag(self, widget, x, y, seconds,
              modifiers=Qt.KeyboardModifier.NoModifier):
        shift = seconds * widget.timeline_widget.pixels_per_second
        for kind, at in ((QEvent.Type.MouseButtonPress, x),
                         (QEvent.Type.MouseMove, x + shift),
                         (QEvent.Type.MouseButtonRelease, x + shift)):
            point = QPointF(at, y)
            released = kind == QEvent.Type.MouseButtonRelease
            event = QMouseEvent(
                kind, point, point, point, Qt.MouseButton.LeftButton,
                Qt.MouseButton.NoButton if released
                else Qt.MouseButton.LeftButton, modifiers)
            {QEvent.Type.MouseButtonPress: widget.mousePressEvent,
             QEvent.Type.MouseMove: widget.mouseMoveEvent,
             QEvent.Type.MouseButtonRelease: widget.mouseReleaseEvent
             }[kind](event)

    def test_move(self, app, config):
        widget = _widget_of(app, 0)
        self._drag(widget, widget.width() / 2, 5, 4)
        ours = _same_as(app, config, {"op": "update_block",
                                      "block": "L1.B1", "start": 4})
        # Over the other one: that one lies inside now.
        assert ours[0].end_time == 12

    @pytest.mark.parametrize("stretch", [False, True])
    @pytest.mark.parametrize("edge, seconds", [("left", 3), ("right", -3)])
    def test_edges(self, app, config, stretch, edge, seconds):
        widget = _widget_of(app, 0)
        self._drag(widget, 2 if edge == "left" else widget.width() - 2, 5,
                   seconds, Qt.KeyboardModifier.AltModifier if stretch
                   else Qt.KeyboardModifier.NoModifier)
        _same_as(app, config, {
            "op": "update_block", "block": "L1.B1",
            "how": "stretch" if stretch else "trim",
            **({"start": 3} if edge == "left" else {"end": 5})})

    @pytest.mark.parametrize("start, end", [(2, 8), (0, 5)])
    def test_edges_of_a_sublane_block(self, app, config, start, end):
        """The left edge over the first colour: they crossfade."""
        widget = _widget_of(app, 0)
        kind, number, handle = ("colour", 1, "L1.B1.C2") if start \
            else ("dimmer", 0, "L1.B1.D1")
        block = getattr(widget.block, f"{kind}_blocks")[number]
        top, height = widget.sublane_band_rect(kind)
        left, right = widget._sublane_x_range(block)
        edge, seconds = (left + 2, start - 4) if start \
            else (right - 2, end - 8)
        self._drag(widget, edge, top + height * 0.8, seconds)
        ours = _same_as(app, config, {"op": "update_block", "block": handle,
                                      "start": start, "end": end})
        assert ours[0].colour_blocks[1].crossfade == bool(start)
        assert ours[0].provenance == "hand_edited"

    def test_remove_sublane_blocks(self, app, config):
        widget = _widget_of(app, 0)
        block = widget.block
        widget._bulk_delete_sublane_blocks([
            ("dimmer", block.dimmer_blocks[0]),
            ("colour", block.colour_blocks[1])])
        ours = _same_as(
            app, config, {"op": "remove_block", "block": "L1.B1.D1"},
            {"op": "remove_block", "block": "L1.B1.C2"})
        assert ours[0].end_time == 4

    def test_remove(self, app, config):
        app.remove_light_block_widget(_widget_of(app, 0), use_undo=False)
        _same_as(app, config, {"op": "remove_block", "block": "L1.B1"})


class TestRiffsAndCopies:
    @pytest.mark.parametrize("riff", ["loops/pulse_4bar",
                                      "builds/strobe_build_4bar"])
    @pytest.mark.parametrize("at", [0.0, 9.0, 14.0, 17.0, 24.0])
    def test_riff(self, app, config, riff, at):
        """At 14 s it runs into the gliding tempo, at 17 s it begins
        there."""
        assert riff in LIBRARY
        group = config.groups["Movers"]
        assert LIBRARY.riffs[riff].is_compatible_with(group)[0]
        app.on_riff_dropped(riff, at)
        _same_as(app, config, {"op": "insert_riff", "lane": "L1",
                               "riff": riff, "at": at, "replace": True})

    def test_every_riff(self, app, config):
        for name, riff in LIBRARY.riffs.items():
            fits = riff.is_compatible_with(config.groups["Movers"])[0]
            given = copy.deepcopy(config)
            theirs = list(app.lane.light_blocks)
            if not fits:
                with pytest.raises(edits.AuthoringError) as error:
                    apply_operations(given, "Song", [
                        {"op": "insert_riff", "lane": "L1", "riff": name,
                         "at": 13}], LIBRARY)
                assert error.value.code == "riff_does_not_fit"
                continue
            app.on_riff_dropped(name, 13.0)
            _same_as(app, given, {"op": "insert_riff", "lane": "L1",
                                  "riff": name, "at": 13, "replace": True})
            app.lane.light_blocks[:] = theirs

    def test_copy_between_equal_parts(self, app, config):
        """The same as copy and paste, when tempo and length are equal."""
        song = config.songs["Song"]
        song.timeline_data.lanes[0].light_blocks.pop(1)
        app.remove_light_block_widget(_widget_of(app, 1), use_undo=False)
        effect_clipboard.copy_multiple_effects(app.light_block_widgets)
        add_pasted_effects(effect_clipboard.paste_multiple_effects(
            8.0, [app]), None)
        effect_clipboard.clear_clipboard()
        _same_as(app, config, {"op": "copy_part", "from": "Verse",
                               "to": "Chorus"})


class TestDialogs:
    """What a dialog writes when one field of it is changed."""

    def _compare(self, config, handle, block, dialog, fields):
        dialog.accept()
        dialog.deleteLater()
        apply_operations(config, "Song", [
            {"op": "update_block", "block": handle, "set": fields}])
        ours = edits.resolve(config.songs["Song"], handle).block
        assert same(ours, block), f"\n{ours}\n{block}"

    @staticmethod
    def _choose(combo, data):
        index = combo.findData(data)
        assert index >= 0
        combo.setCurrentIndex(index)

    @pytest.fixture
    def colour(self, qapp, config):
        from timeline_ui.colour_block_dialog import ColourBlockDialog
        song = config.songs["Song"]

        def make(**fields):
            block = song.timeline_data.lanes[0].light_blocks[0] \
                .colour_blocks[0]
            for name, value in fields.items():
                setattr(block, name, value)
            theirs = copy.deepcopy(block)
            return theirs, ColourBlockDialog(theirs, song=song)
        return make

    def test_role(self, config, colour):
        block, dialog = colour()
        self._choose(dialog.role_combo, "primary")
        self._compare(config, "L1.B1.C1", block, dialog,
                      {"palette_role": "primary"})
        assert block.green == 20

    def test_role_stays_while_another_channel_changes(self, config, colour):
        block, dialog = colour(palette_role="primary")
        dialog.sliders["white"][1].setValue(77)
        self._compare(config, "L1.B1.C1", block, dialog, {"white": 77})
        assert (block.red, block.white) == (10, 77)

    @pytest.mark.parametrize("look", ["", "wave"])
    def test_another_look(self, config, colour, look):
        block, dialog = colour(
            look="text", look_text="HI", effect_speed="2",
            second_color=[1.0, 2.0, 3.0])
        self._choose(dialog.look_combo, look)
        self._compare(config, "L1.B1.C1", block, dialog, {"look": look})
        assert block.look_text == ""

    def test_colour_ends_the_wheel(self, config, colour):
        block, dialog = colour(color_mode="Wheel", color_wheel_position=9)
        dialog.sliders["red"][1].setValue(20)
        self._compare(config, "L1.B1.C1", block, dialog, {"red": 20})
        assert block.color_mode == "RGB"

    @pytest.mark.parametrize("before", [
        {"target_point": [1.0, 2.0, 0.0]}, {"target_spot_name": "Crowd"},
        {"target_plane_name": "Front"}, {}])
    @pytest.mark.parametrize("aim, field", [
        (("spot", "Stage"), "target_spot_name"),
        (("plane", "Floor"), "target_plane_name")])
    def test_aim(self, qapp, config, before, aim, field):
        from timeline_ui.movement_block_dialog import MovementBlockDialog
        block = config.songs["Song"].timeline_data.lanes[0] \
            .light_blocks[1].movement_blocks[0]
        for name, value in before.items():
            setattr(block, name, value)
        theirs = copy.deepcopy(block)
        dialog = MovementBlockDialog(theirs, config=config)
        combo = dialog.target_combo
        combo.setCurrentIndex(next(
            i for i in range(combo.count()) if combo.itemData(i) == aim))
        self._compare(config, "L1.B2.M1", theirs, dialog, {field: aim[1]})

    def test_fades(self, qapp, config):
        from timeline_ui.dimmer_block_dialog import DimmerBlockDialog
        block = config.songs["Song"].timeline_data.lanes[0] \
            .light_blocks[0].dimmer_blocks[0]
        theirs = copy.deepcopy(block)
        dialog = DimmerBlockDialog(theirs)
        dialog.fade_fields.fade_in.setValue(3)
        self._compare(config, "L1.B1.D1", theirs, dialog, {"ramp_in": 3})
        assert (theirs.ramp_in, theirs.ramp_out) == (3, 1)
