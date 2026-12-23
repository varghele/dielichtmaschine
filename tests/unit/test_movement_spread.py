"""Movement shapes over the grid (docs/matrix-plan.md, stage 5): which head
moves when, native output against the export, saving, dialog."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from config.models import (LightBlock, MatrixGrid, MovementBlock, Riff,
                           RiffMovementBlock)
from effects.spread import MOVING, SPREADS, head_place
from tests.unit.test_dimmer_spread import HEAD, PAR, Lane, _Tempo
from tests.unit.test_export_live_parity import _NoSend, _parse_step
from utils.artnet import OutputArbiter
from utils.matrix_grid import head_grid
from utils.to_xml.unified_sequence import (build_blended_step,
                                           build_unified_step)

PAN, TILT = 0, 2


def _move(shape="circle", spread="column", **kw):
    params = dict(start_time=0.0, end_time=8.0, effect_type=shape,
                  pan_amplitude=40.0, tilt_amplitude=30.0,
                  phase_offset_enabled=True, phase_offset_degrees=90.0,
                  spread=spread)
    params.update(kw)
    return MovementBlock(**params)


class MoveLane(Lane):
    """``layers``: [(block, weight)], bottom up."""

    def played(self, layers, time_s):
        self.manager.clear_active_blocks()
        self.manager.set_block_layers("L", self.sorted, layers, "movement",
                                      time_s)
        self.manager.update_dmx(time_s)

    def poses(self, block, time_s=0.0):
        """(pan, tilt) of each fixture in the given order, as the solver
        counts them."""
        self.played([(block, 1.0)], time_s)
        frame = self.manager.dmx_state[1]
        return [(frame[f.address - 1 + PAN], frame[f.address - 1 + TILT])
                for f in self.fixtures]

    def wire(self, layers, time_s):
        self.played(layers, time_s)
        return OutputArbiter(sender=_NoSend())._hardware_frame(
            {u: bytearray(b) for u, b in self.manager.dmx_state.items()},
            self.manager.fixture_maps, dict(self.manager.pan_references))[1]

    def exported_move(self, layers, time_s):
        if len(layers) == 1:
            step = build_unified_step(
                0, time_s, 50, self.sorted, self.ids, self.defs, [], [],
                [layers[0][0]], [], 1, all_lane_fixtures=self.sorted,
                config=self.config)
        else:
            step = build_blended_step(
                0, time_s, 50, self.sorted, self.ids, self.defs,
                {"movement_blocks": layers}, 1,
                all_lane_fixtures=self.sorted, config=self.config)
        return _parse_step(step)


def two_rows(**kw):
    """F0 to F3 at the back, F4 to F7 in front of them."""
    return MoveLane(*[(HEAD, x, y) for y in (3.0, -3.0) for x in range(4)],
                    **kw)


class TestWhoMovesWhen:
    # A circle at 0, 90, 180 and 270 degrees.
    AT = [(167, 127), (127, 157), (87, 127), (127, 97)]

    def groups(self, poses):
        """For each head the first one that stands alike."""
        return [poses.index(pose) for pose in poses]

    def test_by_column_the_offset_is_from_column_to_column(self):
        poses = two_rows().poses(_move())
        assert poses[:4] == poses[4:] == self.AT

    def test_by_row(self):
        poses = two_rows().poses(_move(spread="row"))
        assert poses == [self.AT[0]] * 4 + [self.AT[1]] * 4

    def test_diagonal(self):
        poses = two_rows().poses(_move(spread="diagonal"))
        assert poses[:4] == self.AT
        assert poses[4:] == self.AT[1:] + self.AT[:1]

    def test_from_the_centre(self):
        poses = two_rows().poses(_move(spread="centre"))
        assert poses == [self.AT[i] for i in (1, 0, 0, 1)] * 2

    def test_mirror_and_blocks(self):
        lane = two_rows()
        assert lane.poses(_move(spread_mirror=True)) \
            == [self.AT[i] for i in (0, 1, 1, 0)] * 2
        assert lane.poses(_move(spread_blocks=2)) \
            == [self.AT[i] for i in (0, 0, 1, 1)] * 2

    def test_along_the_line_as_before(self):
        """By X, so back and front take turns."""
        lane = two_rows()
        poses = lane.poses(_move(spread="line", phase_offset_degrees=45.0))
        assert self.groups(poses) == list(range(8))
        assert head_grid(lane.config, lane.sorted, [_move(spread="line")]) \
            is None

    def test_a_fan_needs_no_offset(self):
        block = _move("fan", phase_offset_enabled=False)
        pans = [pan for pan, _ in two_rows().poses(block, 1.0)]
        assert pans[:4] == pans[4:] == sorted(pans[:4])
        assert len(set(pans)) == 4

    @pytest.mark.parametrize("columns, settings", [
        (6, dict(spread="row")),
        (2, dict(spread_mirror=True)),
        (6, dict(spread_blocks=6)),
        (2, dict(spread="diagonal", spread_blocks=2)),
        (2, dict(spread="centre"))],
        ids=("one truss", "mirror", "blocks", "diagonal", "one ring"))
    @pytest.mark.parametrize("offset", [False, True])
    def test_a_fan_with_one_place_moves_in_step(self, columns, settings,
                                                offset):
        """Like the other shapes; it stood still in the middle."""
        lane = MoveLane(*[(HEAD, x, 0) for x in range(columns)])
        block = _move("fan", phase_offset_enabled=offset, **settings)
        poses = [lane.poses(block, t / 4) for t in range(32)]
        assert all(len(set(heads)) == 1 for heads in poses)
        pans = [heads[0][0] for heads in poses]
        # From the aim out to the full pan amplitude, as an outer head.
        assert max(pans) - min(pans) >= 38
        assert _same(lane, [(block, 1.0)]) > 10

    def test_a_fan_of_one_head_along_the_line_as_before(self):
        lane = MoveLane((HEAD, 0, 0))
        block = _move("fan", "line")
        assert {lane.poses(block, t)[0] for t in range(8)} == {(127, 127)}

    def test_without_an_offset_all_move_alike(self):
        poses = two_rows().poses(_move(phase_offset_enabled=False), 0.7)
        assert len(set(poses)) == 1

    def test_only_heads_that_move_count(self):
        """A row and a column of lamps between the heads change nothing."""
        lane = MoveLane((HEAD, 0, 6), (HEAD, 2, 6), (PAR, 0, 3), (PAR, 1, 3),
                        (PAR, 3, 3), (HEAD, 0, 0), (HEAD, 2, 0))
        heads = [0, 1, 5, 6]
        assert [lane.poses(_move())[i] for i in heads] == self.AT[:2] * 2
        by_row = [self.AT[0]] * 2 + [self.AT[1]] * 2
        assert [lane.poses(_move(spread="row"))[i] for i in heads] == by_row
        # Also when the rows were set by hand and the lamps have their own.
        lane.config.groups["G"].matrix = MatrixGrid(rows={
            f.name: row for f, row in zip(lane.fixtures,
                                          (0, 0, 1, 1, 1, 2, 2))})
        assert [lane.poses(_move(spread="row"))[i] for i in heads] == by_row

    def test_a_head_with_pixels_is_one_place(self, monkeypatch):
        import utils.matrix_grid as grids
        monkeypatch.setattr(grids, "fixture_cells", lambda definition, mode: (
            grids.ONE_CELL if definition is None
            else grids.CellLayout(4, 1, tuple((i, 0) for i in range(4)),
                                  ((5,), (6,), (7,), (8,)))))
        grids.clear_lane_grids()
        lane = two_rows()
        grid = head_grid(lane.config, lane.sorted, [_move()])
        assert (grid.grid.cols, grid.grid.rows) == (4, 2)
        grids.clear_lane_grids()

    def test_rows_set_by_hand_count(self):
        poses = two_rows(matrix=MatrixGrid(rows={
            f"F{i}": int(i < 4) for i in range(8)})).poses(_move(spread="row"))
        assert poses == [self.AT[1]] * 4 + [self.AT[0]] * 4

    def test_a_static_position_has_no_direction(self):
        lane = two_rows()
        block = _move("static")
        grid = head_grid(lane.config, lane.sorted, [block])
        assert grid is None and head_place(block, grid, 3, 8) == (3, 8)


def _same(lane, layers):
    """The export writes the bytes the rig gets; how many were seen."""
    seen = set()
    for time_s in (0.0, 0.31, 1.0, 2.77, 5.5, 7.9):
        wire = lane.wire(layers, time_s)
        exported = lane.exported_move(layers, time_s)
        for i, fixture in enumerate(lane.fixtures):
            if fixture.type != "MH":
                continue
            for ch in range(4):         # pan and tilt with their fine bytes
                value = wire[fixture.address - 1 + ch]
                assert exported[i].get(ch, 0) == value, (time_s, i, ch)
                seen.add(value)
    return len(seen)


def _mixed():
    """Three uneven rows with lamps in between."""
    return MoveLane((HEAD, -3, 5), (HEAD, -1, 5), (HEAD, 1, 5), (HEAD, 3, 5),
                    (PAR, 0, 3), (HEAD, -1, 1), (HEAD, 2, 1), (PAR, 1, -1),
                    (HEAD, 0, -3))


@pytest.mark.parametrize("shape", sorted(MOVING))
@pytest.mark.parametrize("spread", SPREADS)
def test_export_moves_as_the_rig_moves(shape, spread):
    assert _same(_mixed(), [(_move(shape, spread,
                                   phase_offset_degrees=50.0), 1.0)]) > 10


@pytest.mark.parametrize("more", [
    dict(spread_mirror=True), dict(spread_blocks=2),
    dict(target_point=[1.0, -4.0, 0.0]), dict(target_plane_name="Floor")],
    ids=lambda more: next(iter(more)))
def test_export_agrees_with_the_settings_beside_it(more):
    from autogen.spatial import compute_stage_planes
    lane = _mixed()
    lane.manager.set_stage_planes(
        {plane.name: plane for plane in compute_stage_planes(lane.config)})
    assert _same(lane, [(_move(**more), 1.0)]) > 10


def test_a_crossfade_between_two_directions():
    assert _same(_mixed(), [(_move("circle", "column"), 1.0),
                            (_move("figure_8", "row"), 0.4)]) > 10


class TestSaved:
    @pytest.mark.parametrize("cls, start, end", [
        (MovementBlock, "start_time", "end_time"),
        (RiffMovementBlock, "start_beat", "end_beat")])
    def test_round_trip_and_clean_default(self, cls, start, end):
        plain = cls(**{start: 0, end: 4})
        assert not any(k.startswith("spread") for k in plain.to_dict())
        assert cls.from_dict(plain.to_dict()) == plain
        block = cls(**{start: 0, end: 4}, spread="row", spread_mirror=True,
                    spread_blocks=3)
        assert cls.from_dict(block.to_dict()) == block

    def test_a_riff_hands_it_on(self):
        riff = Riff(name="r", category="c", length_beats=4, movement_blocks=[
            RiffMovementBlock(0, 4, effect_type="circle", spread="centre",
                              spread_mirror=True, spread_blocks=2)])
        block: LightBlock = riff.to_light_block(0.0, _Tempo())
        made = block.movement_blocks[0]
        assert (made.spread, made.spread_mirror, made.spread_blocks) \
            == ("centre", True, 2)


class TestDialog:
    @pytest.fixture
    def open_dialog(self, qapp):
        from timeline_ui.movement_block_dialog import MovementBlockDialog
        opened = []

        def make(block):
            opened.append(MovementBlockDialog(block))
            return opened[-1]
        yield make
        for dialog in opened:
            dialog.deleteLater()

    FIELDS = ("phase_spinbox", "spread_combo", "mirror_check", "blocks_spin")

    def shown(self, dialog):
        return [n for n in self.FIELDS if not getattr(dialog, n).isHidden()]

    def enabled(self, dialog):
        return [n for n in self.FIELDS
                if getattr(dialog, n).isEnabledTo(dialog)]

    def pick(self, dialog, spread):
        dialog.spread_combo.setCurrentIndex(
            dialog.spread_combo.findData(spread))

    def test_rows_of_the_grid_show_when_it_counts(self, open_dialog):
        dialog = open_dialog(_move(spread="line"))
        assert self.shown(dialog) == ["phase_spinbox", "spread_combo"]
        self.pick(dialog, "row")
        assert self.shown(dialog) == list(self.FIELDS)
        self.pick(dialog, "centre")
        assert self.shown(dialog) == ["phase_spinbox", "spread_combo",
                                      "blocks_spin"]

    def test_what_has_no_effect_is_disabled(self, open_dialog):
        dialog = open_dialog(_move(phase_offset_enabled=False))
        assert self.enabled(dialog) == []
        dialog.effect_type_combo.setCurrentText("fan")
        assert self.enabled(dialog) == list(self.FIELDS[1:])
        dialog.phase_enabled_checkbox.setChecked(True)
        assert self.enabled(dialog) == list(self.FIELDS)

    def test_ok_writes_the_block(self, open_dialog):
        dialog = open_dialog(_move(spread="line"))
        self.pick(dialog, "row")
        dialog.mirror_check.setChecked(True)
        dialog.blocks_spin.setValue(2)
        dialog.accept()
        block = dialog.block
        assert (block.spread, block.spread_mirror, block.spread_blocks) \
            == ("row", True, 2)

    def test_an_untouched_ok_changes_nothing(self, open_dialog):
        dialog = open_dialog(_move(spread="diagonal", spread_mirror=True,
                                   spread_blocks=3))
        dialog.accept()
        assert dialog.applied_change is None
        assert dialog.block.spread == "diagonal"
