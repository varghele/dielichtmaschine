"""Dimmer effects over the grid (docs/matrix-plan.md, stage 2): places,
mirror, blocks, native output against the export, loops, saving, dialog."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from config.models import (ColourBlock, Configuration, DimmerBlock, Fixture,
                           FixtureGroup, FixtureMode, LightBlock, MatrixGrid,
                           RiffDimmerBlock, Universe)
from effects.spread import SPREADS, TRAVELLING, place
from tests.unit.test_export_live_parity import TIMES, _parse_step
from utils.artnet.dmx_manager import DMXManager
from utils.fixture_library import get_definition
from utils.matrix_grid import lane_grid
from utils.to_xml.sequence_loop import find_loop
from utils.to_xml.unified_sequence import (build_blended_step,
                                           build_unified_step,
                                           generate_unified_sequence_steps)

PAR = ("Varytec", "Giga Bar 5 LED RGBW", "8 Channels", 8, "WASH")
BAR = ("Varghele", "LED BAR", "40 Channels Mode", 40, "PIXELBAR")
PANEL = ("Stairville", "LED Matrix Blinder 5x5", "26-Channel", 26, "SUNSTRIP")
HEAD = ("Varytec", "Hero Spot 60", "14 Channel", 14, "MH")


class Lane:
    """Fixtures at (kind, x, depth) with both ways to play them. The bar,
    which stands, lies on its side: its pixels are one row."""

    def __init__(self, *spots, matrix=None):
        self.fixtures = []
        for i, (kind, x, y) in enumerate(spots):
            make, model, mode, channels, ftype = kind
            self.fixtures.append(Fixture(
                universe=1, address=1 + sum(
                    f.available_modes[0].channels for f in self.fixtures),
                manufacturer=make, model=model, name=f"F{i}", groups=["G"],
                current_mode=mode, type=ftype, x=x, y=y, z=4.0,
                pitch=90.0, roll=-90.0 if kind is BAR else 0.0, orientation_uses_group_default=False,
                z_uses_group_default=False,
                available_modes=[FixtureMode(name=mode, channels=channels)]))
        self.config = Configuration(
            fixtures=self.fixtures,
            groups={"G": FixtureGroup("G", list(self.fixtures),
                                      matrix=matrix)},
            universes={1: Universe(id=1, name="U", output={})})
        self.defs = {f"{k[0]}_{k[1]}": get_definition(k[0], k[1])
                     .to_legacy_dict() for k, _, _ in spots}
        self.sorted = sorted(self.fixtures, key=lambda f: f.x)
        self.ids = {(1, f.address): i for i, f in enumerate(self.fixtures)}
        self.manager = DMXManager(self.config, self.defs)

    def native(self, blocks, time_s, colour=None):
        manager = self.manager
        manager.clear_active_blocks()
        manager.schedule_lane("L", self.fixtures, [LightBlock(
            start_time=0, end_time=8, effect_name="", dimmer_blocks=blocks,
            colour_blocks=[colour] if colour else [])], time_s)
        manager.update_dmx(time_s)
        frame = manager.dmx_state[1]
        return {self.ids[1, f.address]: list(frame[f.address - 1:
                f.address - 1 + f.available_modes[0].channels])
                for f in self.fixtures}

    def exported(self, blocks, time_s, colour=None):
        colours = [colour] if colour else []
        if len(blocks) == 1:
            step = build_unified_step(
                0, time_s, 50, self.sorted, self.ids, self.defs, blocks,
                colours, [], [], 1, all_lane_fixtures=self.sorted,
                config=self.config)
        else:
            step = build_blended_step(
                0, time_s, 50, self.sorted, self.ids, self.defs,
                {"dimmer_blocks": [(blocks[0], 1.0), (blocks[1], 0.5)],
                 "colour_blocks": [(c, 1.0) for c in colours]}, 1,
                all_lane_fixtures=self.sorted, config=self.config)
        return _parse_step(step)

    def levels(self, block, time_s, channel=5):
        """The dimmer (of a HEAD) of each fixture in the given order."""
        frame = self.native([block], time_s)
        return [frame[i][channel] for i in range(len(self.fixtures))]


def _block(effect="wave", spread="column", **kw):
    params = dict(start_time=0.0, end_time=8.0, intensity=200.0,
                  effect_type=effect, spread=spread)
    params.update(kw)
    return DimmerBlock(**params)


class TestPlace:
    def row_of(self, spread, mirror=False, blocks=1, cols=6, rows=1, row=0):
        return [place(spread, mirror, blocks, row, c, rows, cols)[0]
                for c in range(cols)]

    def test_directions(self):
        assert self.row_of("column") == [0, 1, 2, 3, 4, 5]
        assert self.row_of("row", rows=3, row=2) == [2] * 6
        assert self.row_of("diagonal", rows=3, row=2) == [2, 3, 4, 5, 6, 7]
        assert self.row_of("centre") == [2, 1, 0, 0, 1, 2]
        assert self.row_of("centre", cols=5) == [2, 1, 0, 1, 2]

    def test_mirror_and_blocks(self):
        assert self.row_of("column", mirror=True) == [0, 1, 2, 2, 1, 0]
        assert self.row_of("column", mirror=True, cols=5) == [0, 1, 2, 1, 0]
        assert self.row_of("column", blocks=2) == [0, 0, 1, 1, 2, 2]
        # Mirrored first: seven stay alike on both sides in pairs too.
        assert self.row_of("column", True, 2, cols=7) == [0, 0, 1, 1, 1, 0, 0]
        assert place("row", True, 1, 2, 4, 3, 6) == (0, 2)

    @pytest.mark.parametrize("spread", SPREADS[1:])
    @pytest.mark.parametrize("mirror", [False, True])
    @pytest.mark.parametrize("blocks", [1, 2, 3])
    def test_every_place_is_used_and_none_beyond(self, spread, mirror,
                                                 blocks):
        for rows in range(1, 6):
            for cols in range(1, 8):
                found = [place(spread, mirror, blocks, r, c, rows, cols)
                         for r in range(rows) for c in range(cols)]
                (count,) = {n for _, n in found}
                assert {i for i, _ in found} == set(range(count))


class TestWhatIsSeen:
    """Two trusses of four heads; the lane goes by X, front and back
    alternate in it, so along the line no effect runs over the picture."""

    def two_rows(self, **kw):
        return Lane(*[(HEAD, x, y) for y in (3.0, -3.0) for x in range(4)],
                    **kw)

    def test_by_column(self):
        levels = self.two_rows().levels(_block(), 0.6)
        assert levels[:4] == levels[4:]
        assert len(set(levels[:4])) > 1

    def test_by_row(self):
        levels = self.two_rows().levels(_block("ping_pong", "row"), 0.0)
        assert levels == [200] * 4 + [0] * 4                # back first

    def test_from_the_centre(self):
        levels = self.two_rows().levels(_block("ping_pong", "centre"), 0.0)
        assert levels == [0, 200, 200, 0] * 2

    def test_mirror(self):
        levels = self.two_rows().levels(
            _block("ping_pong", spread_mirror=True), 0.0)
        assert levels == [200, 0, 0, 200] * 2

    def test_blocks(self):
        levels = self.two_rows().levels(
            _block("ping_pong", spread_blocks=2), 0.0)
        assert levels == [200, 200, 0, 0] * 2

    def test_fill_opens_from_the_middle(self):
        lane = self.two_rows()
        for spread in ("column", "centre"):
            half = lane.levels(_block("fill", spread), 0.4)
            assert half[0] == half[3] == 0 < half[1] == half[2]
            assert lane.levels(_block("fill", spread), 1.0) == [200] * 8

    def test_rows_set_by_hand_count(self):
        """The lane's group is a matrix whose rows are swapped."""
        lane = self.two_rows(matrix=MatrixGrid(rows={
            f"F{i}": int(i < 4) for i in range(8)}))
        assert lane.levels(_block("ping_pong", "row"), 0.0) \
            == [0] * 4 + [200] * 4

    def test_a_moved_fixture_gets_a_new_grid(self):
        lane = self.two_rows()
        block = _block("ping_pong", "row")
        lane.levels(block, 0.0)
        for f in lane.fixtures[:4]:
            f.y = -6.0
        assert lane.levels(block, 0.0) == [0] * 4 + [200] * 4

    def test_each_pixel_of_a_panel(self):
        frame = Lane((PANEL, 0.0, 0.0)).native(
            [_block("ping_pong", "row")], 0.0)[0]
        assert frame[1:26] == [200] * 5 + [0] * 20

    def test_bars_are_one_chain(self):
        colour = ColourBlock(start_time=0, end_time=8, red=200)
        frame = Lane((BAR, 0, 0), (BAR, 2, 0)).native(
            [_block("ping_pong", end_time=30.0)], 5.25, colour)
        red = frame[0][0::4] + frame[1][0::4]
        assert [i for i, v in enumerate(red) if v] == [10]

    def test_an_effect_that_does_not_travel_is_untouched(self):
        lane = self.two_rows()
        assert lane_grid(lane.config, lane.sorted, [_block("strobe")]) is None
        assert lane.levels(_block("throb"), 0.6) \
            == lane.levels(_block("throb", "line"), 0.6)


CASES = [dict(effect=e, spread=s) for e in sorted(TRAVELLING)
         for s in SPREADS[1:]] + [
    dict(effect="chase", spread="column", spread_mirror=True),
    dict(effect="wave", spread="diagonal", spread_blocks=2),
    dict(effect="waterfall", spread="row", direction="up"),
    dict(effect="sparkle", spread="row", spread_mirror=True, spread_blocks=3)]


@pytest.mark.parametrize("case", CASES, ids=lambda c: "-".join(
    str(v) for v in c.values()))
def test_export_plays_what_the_rig_plays(case):
    lane = Lane((BAR, -2, 3), (BAR, 2, 3), (PANEL, 0, 1), (HEAD, -1, -3),
                (PAR, 1, -3))
    colour = ColourBlock(start_time=0, end_time=8, red=200.6, green=90,
                         blue=30, white=10)
    block = _block(intensity=208.675, **case)
    dimmers = {0: range(40), 1: range(40), 2: range(1, 26), 3: [5],
               4: range(5)}
    seen = set()
    for time_s in TIMES[1:]:
        native = lane.native([block], time_s, colour)
        exported = lane.exported([block], time_s, colour)
        for fixture, channels in dimmers.items():
            for ch in channels:
                assert exported.get(fixture, {}).get(ch, 0) == native[fixture][ch], (
                    time_s, fixture, ch)
                seen.add(native[fixture][ch])
    assert len(seen) > 10


def test_blended_export_uses_the_grid():
    lane = Lane(*[(HEAD, x, y) for y in (3.0, -3.0) for x in range(4)])
    out = lane.exported([_block("static"), _block("ping_pong", "row")], 0.0)
    assert [out[i][5] for i in range(8)] == [200] * 4 + [100] * 4


class TestLoops:
    # Two rows of four heads, bounced: 2 * (places - 1) beats.
    @pytest.mark.parametrize("spread, beats", [
        ("column", 6), ("row", 2), ("centre", 2)])
    def test_the_period_is_that_of_the_grid(self, spread, beats):
        lane = Lane(*[(HEAD, x, y) for y in (3.0, -3.0) for x in range(4)])
        block = _block("ping_pong", spread, end_time=60.0)
        loop = find_loop([[block], [], [], []], 120.0, lane.sorted, 60000,
                         lane_grid(lane.config, lane.sorted, [block]))
        assert loop.length_ms == beats * 500

    def test_a_waterfall_over_pixels_repeats(self):
        lane = Lane((BAR, 0, 0))
        block = _block("waterfall", end_time=60.0)
        grid = lane_grid(lane.config, lane.sorted, [block])
        assert find_loop([[block], [], [], []], 120.0, lane.sorted, 60000,
                         grid).length_ms == 5000

    def test_a_long_block_exports_as_that_loop(self):
        lane = Lane(*[(HEAD, x, 0) for x in range(4)])
        steps, loops = generate_unified_sequence_steps(
            lane.sorted, lane.ids, lane.defs, LightBlock(
                start_time=0, end_time=240, effect_name="", dimmer_blocks=[
                    _block("ping_pong", end_time=240.0)]),
            120.0, config=lane.config)
        assert loops
        assert sum(int(s.get("Hold")) for s in steps) == 3000


class _Tempo:
    def get_bpm_at_time(self, _time):
        return 120.0


class TestSaved:
    @pytest.mark.parametrize("cls, start, end", [
        (DimmerBlock, "start_time", "end_time"),
        (RiffDimmerBlock, "start_beat", "end_beat")])
    def test_round_trip_and_clean_default(self, cls, start, end):
        plain = cls(**{start: 0, end: 4})
        assert not any(k.startswith("spread") for k in plain.to_dict())
        block = cls(**{start: 0, end: 4}, spread="row", spread_mirror=True,
                    spread_blocks=3)
        assert cls.from_dict(block.to_dict()) == block

    def test_a_riff_hands_it_on(self):
        from config.models import Riff
        riff = Riff(name="r", category="c", length_beats=4, dimmer_blocks=[
            RiffDimmerBlock(0, 4, effect_type="wave", spread="centre",
                            spread_mirror=True, spread_blocks=2)])
        made = riff.to_light_block(0.0, _Tempo()).dimmer_blocks[0]
        assert (made.spread, made.spread_mirror, made.spread_blocks) \
            == ("centre", True, 2)


class TestDialog:
    @pytest.fixture
    def dialog(self, qapp):
        from timeline_ui.dimmer_block_dialog import DimmerBlockDialog
        dialog = DimmerBlockDialog(_block("chase", "line"))
        yield dialog
        dialog.deleteLater()

    def shown(self, dialog):
        return [name for name in ("spread_combo", "mirror_check",
                                  "blocks_spin", "chase_scope_combo")
                if not getattr(dialog, name).isHidden()]

    def test_only_what_has_an_effect_is_shown(self, dialog):
        assert self.shown(dialog) == ["spread_combo", "chase_scope_combo"]
        dialog.spread_combo.setCurrentIndex(1)
        assert self.shown(dialog) == ["spread_combo", "mirror_check",
                                      "blocks_spin"]
        dialog.spread_combo.setCurrentIndex(
            dialog.spread_combo.findData("centre"))
        assert self.shown(dialog) == ["spread_combo", "blocks_spin"]
        dialog.effect_type_combo.setCurrentText("strobe")
        assert self.shown(dialog) == []

    def test_ok_writes_the_block(self, dialog):
        dialog.spread_combo.setCurrentIndex(
            dialog.spread_combo.findData("row"))
        dialog.mirror_check.setChecked(True)
        dialog.blocks_spin.setValue(2)
        dialog.accept()
        block = dialog.block
        assert (block.spread, block.spread_mirror, block.spread_blocks) \
            == ("row", True, 2)

    def test_an_untouched_ok_changes_nothing(self, qapp):
        from timeline_ui.dimmer_block_dialog import DimmerBlockDialog
        dialog = DimmerBlockDialog(_block("wave", "diagonal",
                                          spread_mirror=True,
                                          spread_blocks=3))
        dialog.accept()
        assert dialog.applied_change is None
        assert dialog.block.spread == "diagonal"
        dialog.deleteLater()
