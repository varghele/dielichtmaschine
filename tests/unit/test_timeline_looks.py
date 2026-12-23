"""Looks in the colour sublane (docs/matrix-plan.md, stage 4): saving, riffs
and palette, native output against the export on every channel, fades,
crossfades, loops, the dialog and the timeline label."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import math
import time
from fractions import Fraction

import numpy as np
import pytest

from config.models import (ColourBlock, Configuration, DimmerBlock,
                           LightBlock, MatrixGrid, Riff, RiffColourBlock,
                           Song)
from effects.looks import (LOOK_REGISTRY, Places, look_colours,
                           look_cycle_beats)
from tests.unit.test_dimmer_spread import (BAR, HEAD, PANEL, PAR, Lane,
                                           _block, _Tempo)
from tests.unit.test_export_live_parity import TIMES, _parse_step
from utils.artnet.dmx_manager import DMXManager
from utils.matrix_grid import lane_surface
from utils.timeline_sampling import active_layers
from utils.to_xml.sequence_loop import find_loop
from utils.to_xml.unified_sequence import (build_blended_step,
                                           build_unified_step,
                                           generate_unified_sequence_steps)

AURA = ("Martin", "MAC Aura", "Standard", 14, "MH")
BLADE = ("Ayrton", "MagicBlade R", "St (20ch)", 20, "MH")
BLUE = [0.0, 60.0, 255.0]


def _look(look="wave", start=0.0, end=8.0, **kw):
    params = dict(red=255.0, green=90.4, blue=30.0, look=look)
    params.update(kw)
    return ColourBlock(start, end, **params)


def _mixed(**kw):
    """Pixels, a panel of dimmers, a head with a wheel and a par."""
    return Lane((BAR, -2, 3), (BAR, 2, 3), (PANEL, 0, 1), (HEAD, -1, -3),
                (PAR, 1, -3), **kw)


def _native(lane, dimmers, colours, time_s, manager=None):
    manager = manager or lane.manager
    manager.clear_active_blocks()
    manager.schedule_lane("L", lane.fixtures, [LightBlock(
        0, 8, "", dimmer_blocks=dimmers, colour_blocks=colours)], time_s)
    manager.update_dmx(time_s)
    return {i: list(manager.dmx_state[1][f.address - 1: f.address - 1
                    + f.available_modes[0].channels])
            for i, f in enumerate(lane.fixtures)}


def _exported(lane, dimmers, colours, time_s, blended, bpm=120.0):
    common = dict(all_lane_fixtures=lane.sorted, config=lane.config, bpm=bpm)
    if not blended:
        return _parse_step(build_unified_step(
            0, time_s, 50, lane.sorted, lane.ids, lane.defs, dimmers,
            colours, [], [], 1, **common))
    return _parse_step(build_blended_step(
        0, time_s, 50, lane.sorted, lane.ids, lane.defs,
        {"dimmer_blocks": active_layers(dimmers, time_s),
         "colour_blocks": active_layers(colours, time_s)}, 1, **common))


def _light_channels(lane):
    for i, f in enumerate(lane.fixtures):
        fm = lane.manager.fixture_maps[f.name]
        skip = set(fm.shutter_open) | set(fm.pan_channels) \
            | set(fm.tilt_channels) | set(fm.pan_fine_channels) \
            | set(fm.tilt_fine_channels)
        for ch in range(f.available_modes[0].channels):
            if ch not in skip:
                yield i, ch


def _assert_alike(lane, dimmers, colours, times=TIMES[1:], blended=False,
                  bpm=120.0, manager=None):
    """Same on every channel at every moment. Returns the frames."""
    frames = []
    channels = list(_light_channels(lane))
    for time_s in times:
        native = _native(lane, dimmers, colours, time_s, manager)
        exported = _exported(lane, dimmers, colours, time_s, blended, bpm)
        wrong = [(i, ch, native[i][ch], exported.get(i, {}).get(ch, 0))
                 for i, ch in channels
                 if native[i][ch] != exported.get(i, {}).get(ch, 0)]
        assert not wrong, (time_s, wrong[:10])
        frames.append(native)
    return frames


class TestSaved:
    @pytest.mark.parametrize("cls", [ColourBlock, RiffColourBlock])
    def test_round_trip_and_clean_default(self, cls):
        plain = cls(0, 4)
        assert not {"look", "effect_speed", "second_color", "second_role"} \
            & set(plain.to_dict())
        block = cls(0, 4, look="roll", effect_speed="1/2",
                    second_color=list(BLUE), second_role="accent")
        assert cls.from_dict(block.to_dict()) == block

    def test_a_project_file_keeps_it(self, tmp_path):
        from config.models import LightLane, TimelineData
        block = _look("rain", second_color=list(BLUE), effect_speed="2")
        config = Configuration(songs={"S": Song("S", timeline_data=(
            TimelineData(lanes=[LightLane("L", ["G"], light_blocks=[
                LightBlock(0, 8, "", colour_blocks=[block])])])))})
        path = str(tmp_path / "p.lms")
        config.save(path)
        lane, = Configuration.load(path).songs["S"].timeline_data.lanes
        assert lane.light_blocks[0].colour_blocks == [block]

    def test_a_riff_keeps_it_both_ways(self, qapp):
        riff = Riff(name="r", category="c", length_beats=4, colour_blocks=[
            RiffColourBlock(0, 4, look="roll", effect_speed="2",
                            second_color=list(BLUE), second_role="accent")])
        made = riff.to_light_block(0.0, _Tempo()).colour_blocks[0]
        assert (made.look, made.effect_speed, made.second_color,
                made.second_role) == ("roll", "2", BLUE, "accent")

        from types import SimpleNamespace
        from timeline_ui.save_riff_dialog import SaveRiffDialog
        saved = SaveRiffDialog._convert_block_to_riff(
            SimpleNamespace(block=riff.to_light_block(0.0, _Tempo()),
                            bpm=120.0), "n", "c", "", [])
        assert saved.colour_blocks == riff.colour_blocks

    def test_the_palette_reaches_the_second_colour(self):
        from config.models import LightLane, TimelineData
        block = _look(second_role="accent", second_color=[1.0, 2.0, 3.0])
        song = Song("S", timeline_data=TimelineData(lanes=[LightLane(
            "L", ["G"], light_blocks=[
                LightBlock(0, 8, "", colour_blocks=[block])])]))
        song.palette = {"accent": [0, 60, 255]}
        song.apply_palette()
        assert [int(v) for v in block.second_color] == [0, 60, 255]
        assert (block.red, block.green) == (255.0, 90.4)


class TestExportPlaysWhatTheRigPlays:
    @pytest.mark.parametrize("second", [None, BLUE], ids=["dark", "blue"])
    @pytest.mark.parametrize("look", LOOK_REGISTRY)
    def test_every_look(self, look, second):
        frames = _assert_alike(
            _mixed(), [_block("static", "line", intensity=208.675)],
            [_look(look, second_color=second, white=20.0,
                   effect_speed="1/2")])
        assert len({str(f) for f in frames}) >= (2 if look == "checker" else 10)

    @pytest.mark.parametrize("effect", [
        "static", "strobe", "wave", "waterfall", "sparkle", "pulse"])
    def test_a_dimmer_effect_on_top(self, effect):
        _assert_alike(_mixed(), [_block(effect, "line")],
                      [_look("wave", second_color=BLUE)])

    def test_no_dimmer_block(self):
        _assert_alike(_mixed(), [], [_look("roll")])

    @pytest.mark.parametrize("kind", [AURA, BLADE], ids=["aura", "blade"])
    def test_heads_of_the_festival(self, kind):
        _assert_alike(Lane((kind, 0, 0), (kind, 1, 0), (kind, 2, 0)),
                      [_block("wave", "line")],
                      [_look("plasma", second_color=BLUE, white=30.0,
                             amber=20.0)])

    def test_an_explicit_wheel_slot(self):
        lane = Lane((HEAD, 0, 0), (HEAD, 1, 0))
        frames = _assert_alike(lane, [_block("static")], [_look(
            "wave", color_mode="Wheel", color_wheel_position=77)])
        assert {f[0][7] for f in frames} == {77}

    def test_ramps(self):
        frames = _assert_alike(
            _mixed(), [_block("static", ramp_in=2.0)],
            [_look("sparkle", second_color=BLUE, ramp_in=3.0,
                   ramp_out=2.0)], blended=True)
        assert max(frames[0][0]) < max(frames[8][0])

    @pytest.mark.parametrize("pair", [
        (_look("wave", 0, 5), ColourBlock(3, 8, green=200.0, crossfade=True)),
        (ColourBlock(0, 5, green=200.0), _look("roll", 3, 8,
                                               crossfade=True)),
        (_look("rain", 0, 5, second_color=BLUE),
         _look("rainbow", 3, 8, crossfade=True))],
        ids=["look-plain", "plain-look", "look-look"])
    def test_crossfades(self, pair):
        _assert_alike(_mixed(), [_block("wave", "line")], list(pair),
                      times=np.arange(0.1, 7.9, 0.31), blended=True)

    def test_a_crossfade_of_the_dimmer_below(self):
        _assert_alike(_mixed(), [
            _block("static", end_time=5.0),
            _block("waterfall", start_time=3.0, crossfade=True)],
            [_look("ripple")], times=np.arange(0.1, 7.9, 0.31), blended=True)

    def test_the_tempo_of_the_song(self):
        class Tempo:
            def get_bpm_at_time(self, _time):
                return 97.0
        lane = _mixed()
        manager = DMXManager(lane.config, lane.defs, Tempo())
        fast = _assert_alike(lane, [], [_look("roll")], bpm=97.0,
                             manager=manager)
        assert fast != [_native(lane, [], [_look("roll")], t)
                        for t in TIMES[1:]]


class TestWhatIsSeen:
    def test_a_plain_colour_is_untouched_by_the_fields_of_a_look(self):
        lane = _mixed()
        plain = ColourBlock(0, 8, red=255.0, green=90.4, blue=30.0)
        odd = _look("", second_color=BLUE, effect_speed="4")
        for t in TIMES[1:]:
            assert _native(lane, [_block()], [plain], t) \
                == _native(lane, [_block()], [odd], t)

    def test_the_picture_is_that_of_the_grid(self):
        """The bar shows the colours the preview draws."""
        lane = Lane((BAR, 0, 0))
        block = _look("wave", second_color=BLUE)
        frame = _native(lane, [], [block], 1.3)[0]
        light, colours = look_colours(
            "wave", Places.of(lane_surface(lane.config, lane.sorted)),
            1.3 * 2, (255.0, 90.4, 30.0), BLUE)
        assert np.abs(np.array(frame).reshape(-1, 4)[:, :3]
                      - colours * light[:, None]).max() <= 0.5

    def test_the_level_multiplies(self):
        lane = Lane((BAR, 0, 0))
        full = _native(lane, [_block("static", intensity=255.0)],
                       [_look()], 1.3)[0]
        half = _native(lane, [_block("static", intensity=127.5)],
                       [_look()], 1.3)[0]
        assert max(full) > 200
        assert all(abs(a * 127 / 255 - b) <= 1 for a, b in zip(full, half))

    def test_rows_set_by_hand_count(self):
        """Two bars behind each other are two rows, unless set to one."""
        spots = [(PAR, x, y) for y in (3.0, -3.0) for x in range(3)]
        block = _look("wave")
        one = _native(Lane(*spots), [], [block], 1.3)
        lane = Lane(*spots)
        lane.config.groups["G"].matrix = MatrixGrid(
            rows={f.name: 0 for f in lane.fixtures})
        assert lane_surface(lane.config, lane.sorted).rows == 1
        assert _native(lane, [], [block], 1.3) != one

    def test_an_unknown_look_does_not_crash(self):
        """From a newer version."""
        lane = _mixed()
        _assert_alike(lane, [_block()], [_look("newer")])


    def test_a_wheel_slot_without_a_colour_is_skipped(self):
        """A "Color temperature" range has none. It used to stop the frame,
        and the output drops a layer that fails: every lamp went dark."""
        lane = Lane((HEAD, 0, 0), (PAR, 1, 0))
        slots = [c for d in lane.defs.values() for channel in d["channels"]
                 for c in channel["capabilities"] if c.get("color")]
        assert len(slots) > 2
        slots[0]["color"] = None
        lane.manager = DMXManager(lane.config, lane.defs)
        frames = _assert_alike(lane, [_block("static")], [_look("roll")])
        assert any(max(f[1]) for f in frames)
        # None of its slots has a colour: the usual ones stand in.
        for slot in slots:
            slot["color"] = None
        lane.manager = DMXManager(lane.config, lane.defs)
        assert any(max(_native(lane, [_block("static")], [_look("roll")],
                               t)[1]) for t in TIMES[1:])


class TestLoops:
    @pytest.mark.parametrize("second", [None, BLUE], ids=["dark", "blue"])
    @pytest.mark.parametrize("look", LOOK_REGISTRY)
    def test_a_look_is_the_same_one_cycle_later(self, look, second):
        lane = _mixed()
        beats = look_cycle_beats(look, second is not None)
        assert 0 < beats <= 16
        block = _look(look, end=60.0, second_color=second)
        for t in (0.3, 2.21, 7.13):
            here, later = (_native(lane, [], [block], at)
                           for at in (t, t + beats / 2))
            assert all(abs(a - b) <= 1 for i in here
                       for a, b in zip(here[i], later[i])), t

    def test_the_period_follows_the_speed(self):
        lane = Lane((BAR, 0, 0))
        for speed, length in (("1", 2000), ("1/2", 4000), ("2", 1000)):
            loop = find_loop([[], [_look("roll", end=60.0,
                                         effect_speed=speed)], [], []],
                             120.0, lane.sorted, 60000, None)
            assert loop.length_ms == length

    def test_a_long_look_exports_as_one_cycle(self):
        lane = Lane((BAR, 0, 0))
        steps, loops = generate_unified_sequence_steps(
            lane.sorted, lane.ids, lane.defs, LightBlock(
                0, 64, "", colour_blocks=[_look("roll", end=64.0)]),
            120.0, config=lane.config)
        assert loops
        assert sum(int(s.get("Hold")) for s in steps) == 2000
        assert 15 <= len(steps) <= 50

    @pytest.mark.parametrize("ramp", [0.0, 1.0])
    def test_the_steps_stay_on_the_beat(self, ramp):
        """At 97 BPM no step is a whole number of milliseconds long; the
        chessboard still swaps on the beat to the end."""
        from utils.to_xml.unified_sequence import (
            LaneSampler, generate_lane_segment_steps)
        lane = Lane((BAR, 0, 0))
        beat = 60 / 97
        end = 40 * beat
        env = LightBlock(0, end + beat, "", colour_blocks=[
            _look("checker", end=end, ramp_in=ramp),
            ColourBlock(end, end + beat, red=9)])      # two blocks: no loop
        common = dict(all_lane_fixtures=lane.sorted, config=lane.config)
        if ramp:
            steps, _ = generate_lane_segment_steps(
                lane.sorted, lane.ids, lane.defs, LaneSampler([env]), [env],
                97.0, collapse=False, **common)
        else:
            steps, loops = generate_unified_sequence_steps(
                lane.sorted, lane.ids, lane.defs, env, 97.0, **common)
            assert not loops
        at, starts = 0, []
        for step in steps:
            starts.append(at)
            at += int(step.get("Hold"))
        # Not inside the ramp and at its end: its own steps come first there.
        for n in range(3 if ramp else 1, 40):
            assert min(abs(s - n * beat * 1000) for s in starts) < 1.5, n

    @pytest.mark.parametrize("look, longest", [
        ("roll", 100), ("wave", 100), ("gradient", 200), ("rainbow", 200)])
    @pytest.mark.parametrize("speed", ["1/8", "1/16"])
    def test_a_slow_look_does_not_go_in_stairs(self, look, longest, speed):
        lane = Lane((BAR, 0, 0))
        steps, _ = generate_unified_sequence_steps(
            lane.sorted, lane.ids, lane.defs, LightBlock(
                0, 30, "", colour_blocks=[_look(look, end=30.0,
                                                effect_speed=speed)]),
            120.0, config=lane.config)
        assert sum(int(s.get("Hold")) for s in steps) == 30000
        # Steps that turn out alike are one: the dark parts of a roll.
        holds = [int(s.get("Hold")) for s in steps]
        assert sorted(holds)[len(holds) // 2] <= longest + 1

    @pytest.mark.parametrize("speed, end", [("1/8", 15.0), ("1/4", 14.75),
                                            ("1/4", 7.75)])
    def test_a_slow_chessboard_swaps_on_its_beat(self, speed, end):
        """Also when the block ends inside one."""
        lane = Lane((BAR, 0, 0))
        steps, loops = generate_unified_sequence_steps(
            lane.sorted, lane.ids, lane.defs, LightBlock(
                0, end, "", colour_blocks=[_look("checker", end=end,
                                                 effect_speed=speed)]),
            120.0, config=lane.config)
        beat = 500 / float(Fraction(speed))
        at = 0
        for n, step in enumerate(steps):
            assert 0 <= at - n * beat <= (1 if loops else 101)
            at += int(step.get("Hold"))
        assert len(steps) == (2 if loops else math.ceil(end * 1000 / beat))

    def test_a_steady_colour_still_is_one_step(self):
        lane = Lane((BAR, 0, 0))
        steps, loops = generate_unified_sequence_steps(
            lane.sorted, lane.ids, lane.defs, LightBlock(
                0, 64, "", colour_blocks=[_look("", end=64.0)]),
            120.0, config=lane.config)
        assert len(steps) == 1 and not loops


def test_the_festival_rig_stays_fast():
    """All 60 lamps with every pixel, with a dimmer effect and a fade.
    Measured below 3 ms; the target is 5 ms, the bound is for a busy
    computer."""
    from utils.fixture_utils import load_fixture_definitions_from_qlc
    config = Configuration.load("demos/rigs/festival_mainstage.lms")
    manager = DMXManager(config, load_fixture_definitions_from_qlc(
        {(f.manufacturer, f.model) for f in config.fixtures}))
    for look in LOOK_REGISTRY:
        block = LightBlock(0, 30, "", dimmer_blocks=[
            DimmerBlock(0, 30, effect_type="wave")], colour_blocks=[
            _look(look, end=30.0, second_color=BLUE, ramp_in=30.0)])
        times = []
        for n in range(20):
            start = time.perf_counter()
            manager.clear_active_blocks()
            manager.schedule_lane("L", config.fixtures, [block], 2 + n / 44)
            manager.update_dmx(2 + n / 44)
            times.append(time.perf_counter() - start)
        assert sorted(times)[10] < 0.010, look


def test_many_lanes_keep_their_grids(monkeypatch):
    """With more lanes than the cache wants to hold, every grid was built
    again in every frame. What nobody asks for any more still goes."""
    from utils import matrix_grid
    now = [100.0]
    monkeypatch.setattr(matrix_grid, "monotonic", lambda: now[0])
    monkeypatch.setattr(matrix_grid, "_lane_grids", {})
    lane = Lane(*[(PAR, x, 0) for x in range(200)])
    pairs = [lane.fixtures[n:n + 2] for n in range(0, 200, 2)]
    first = [lane_surface(lane.config, pair) for pair in pairs]
    now[0] += 1
    again = [lane_surface(lane.config, pair) for pair in pairs]
    assert all(a is b for a, b in zip(first, again))
    now[0] += 60
    lane_surface(lane.config, lane.fixtures)
    assert len(matrix_grid._lane_grids) == 1


class TestDialog:
    @pytest.fixture
    def make(self, qapp):
        from timeline_ui.colour_block_dialog import ColourBlockDialog
        made = []

        def dialog(block, **kw):
            lane = Lane((BAR, 0, 0))
            made.append(ColourBlockDialog(
                block, grid=lane_surface(lane.config, lane.sorted), **kw))
            return made[-1]
        yield dialog
        for d in made:
            d.deleteLater()

    def shown(self, dialog):
        return [name for name in ("speed_combo", "second_row",
                                  "look_preview")
                if not getattr(dialog, name).isHidden()]

    def choose(self, dialog, look):
        dialog.look_combo.setCurrentIndex(dialog.look_combo.findData(look))

    def test_only_what_has_an_effect_is_shown(self, make):
        dialog = make(ColourBlock(0, 4, red=255))
        assert self.shown(dialog) == []
        self.choose(dialog, "wave")
        assert self.shown(dialog) == ["speed_combo", "second_row",
                                      "look_preview"]
        self.choose(dialog, "rainbow")
        assert self.shown(dialog) == ["speed_combo", "look_preview"]

    def test_ok_writes_the_look(self, make):
        dialog = make(ColourBlock(0, 4, red=255))
        self.choose(dialog, "roll")
        dialog.speed_combo.setCurrentText("1/2")
        dialog.set_second(BLUE)
        dialog.accept()
        block = dialog.block
        assert (block.look, block.effect_speed, block.second_color,
                block.second_role) == ("roll", "1/2", BLUE, "")

    def test_a_role_for_the_second_colour(self, make):
        song = Song("S")
        song.palette = {"accent": [0, 60, 255]}
        dialog = make(ColourBlock(0, 4, red=255), song=song)
        self.choose(dialog, "roll")
        dialog.second_combo.setCurrentIndex(
            dialog.second_combo.findData("accent"))
        dialog.accept()
        assert dialog.block.second_role == "accent"
        assert dialog.block.second_color == BLUE

    def test_an_untouched_ok_changes_nothing(self, make):
        for block in (_look("newer", effect_speed="3", second_role="gone",
                            second_color=[1.5, 2.0, 3.0]),
                      ColourBlock(0, 4, red=255)):
            before = block.to_dict()
            dialog = make(block)
            dialog.accept()
            assert dialog.applied_change is None
            assert block.to_dict() == before

    def test_back_to_plain_leaves_nothing_behind(self, make):
        dialog = make(_look("roll", effect_speed="2", second_color=BLUE))
        self.choose(dialog, "")
        dialog.accept()
        assert not {"look", "effect_speed", "second_color"} \
            & set(dialog.block.to_dict())

    def test_the_preview_moves(self, make):
        dialog = make(_look("roll"))
        preview = dialog.look_preview
        preview.resize(400, preview.height())
        pictures = []
        for beat in (0.0, 1.0):
            preview.beat = lambda b=beat: b
            pictures.append(preview.grab().toImage())
        assert pictures[0] != pictures[1]


class TestOnTheTimeline:
    @pytest.fixture
    def widget(self, qapp):
        from timeline.light_lane import LightLane
        from timeline_ui.light_lane_widget import LightLaneWidget
        made = []

        def make(*spots, look=""):
            rig = Lane(*spots)
            lane = LightLane(name="L", fixture_targets=["G"])
            lane.light_blocks.append(LightBlock(
                0, 8, "", dimmer_blocks=[DimmerBlock(0, 8)],
                colour_blocks=[_look(look)] if look else []))
            made.append(LightLaneWidget(lane=lane, fixture_groups=["G"],
                                        config=rig.config))
            return made[-1]
        yield make
        for w in made:
            w.deleteLater()

    @pytest.mark.parametrize("spots", [[(PANEL, 0, 0)],
                                       [(PANEL, -1, 0), (PANEL, 1, 0)]])
    def test_a_panel_of_dimmers_has_a_row_for_looks(self, widget, spots):
        lane = widget(*spots, look="wave")
        block, = lane.light_block_widgets
        assert [row for row, _ in lane.sublane_label_rows()] \
            == ["dimmer", "colour"]
        assert [row for row, _ in block._visible_sublane_rows()] \
            == ["dimmer", "colour"]
        y, height = block.sublane_band_rect("colour")
        assert block._get_sublane_row_at_y(y + height / 2) == "colour"

    def test_a_block_drawn_there_is_a_look(self, widget):
        """A plain colour does nothing on lamps that have none."""
        block, = widget((PANEL, 0, 0)).light_block_widgets
        block._create_sublane_block("colour", 0, 4)
        assert [b.look for b in block.block.colour_blocks] == ["wave"]
        block, = widget((BAR, 0, 0)).light_block_widgets
        block._create_sublane_block("colour", 0, 4)
        assert [b.look for b in block.block.colour_blocks] == [""]

    def test_a_new_effect_there_has_no_colour(self, widget):
        for kind, count in ((PANEL, 0), (BAR, 1)):
            lane = widget((kind, 0, 0))
            lane.timeline_widget.playhead_position = 20.0
            lane.add_light_block()
            assert len(lane.lane.light_blocks[-1].colour_blocks) == count

    def test_the_label(self, qapp):
        from timeline_ui.light_block_widget import look_segment_label
        assert look_segment_label("wave", "1", (255, 0, 0, 0),
                                  [0, 0, 255]) == "WAVE RED · BLUE"
        assert look_segment_label("roll", "1/2", (255, 0, 0, 0)) \
            == "ROLL 1/2 RED"
        assert look_segment_label("rainbow", "1", (255, 0, 0, 0)) \
            == "RAINBOW"

    def test_a_look_does_not_run_into_the_next_colour(self, qapp):
        """The arrow of two touching colours is a promise of its own."""
        from timeline_ui.light_block_widget import LightBlockWidget
        look, plain = _look("wave", 0, 4), ColourBlock(4, 8, blue=255)
        stub = type("Stub", (), {"block": LightBlock(
            0, 8, "", colour_blocks=[look, plain])})()
        target = LightBlockWidget._colour_gradient_target
        assert target(stub, look) is None
        stub.block.colour_blocks = [ColourBlock(0, 4), _look("wave", 4, 8)]
        assert target(stub, stub.block.colour_blocks[0]) is None
