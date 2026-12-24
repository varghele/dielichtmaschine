# tests/unit/test_light_block_ramps_ui.py
"""v1.7 stage 4: fades and crossfades on the Shows-tab timeline
(docs/timeline-ramps-plan.md D4, D7).

Drives the real LightBlockWidget press/move/release handlers against
stub timeline/lane objects (100 px per second, the envelope at x = 0):
fade handle geometry and hit priority against the header trim zone, the
8 px edge resize zones and the intensity line; fade drags with snap and
clamp; one undo step per drag (SublaneEditCommand) restoring ramps and
the crossfade flag; the automatic crossfade flag on overlap-creating
edits; the Crossfade / Hard cut menu; the locked-song fence. The pure
rules live in utils/sublane_edit.py and are pinned at the bottom.
"""

from types import SimpleNamespace

import pytest
from PyQt6.QtCore import QEvent, QPoint, QPointF, Qt
from PyQt6.QtGui import QMouseEvent, QUndoStack
from PyQt6.QtWidgets import QWidget

from config.models import (
    ColourBlock, DimmerBlock, FixtureGroupCapabilities, LightBlock,
    MovementBlock, SpecialBlock,
)
from timeline_ui.light_block_widget import LightBlockWidget
from utils import sublane_edit

PPS = 100.0


class _StubTimeline:
    pixels_per_second = PPS
    song_structure = None
    snap_to_grid = True
    snap_step = None            # seconds; None = no snapping grid

    def time_to_pixel(self, t):
        return t * self.pixels_per_second

    def pixel_to_time(self, px):
        return px / self.pixels_per_second

    def height(self):
        return 200

    def find_nearest_beat_time(self, t):
        if not self.snap_step:
            return t
        return round(t / self.snap_step) * self.snap_step


class _StubLaneWidget:
    sublane_height = 40
    num_sublanes = 4
    capabilities = FixtureGroupCapabilities(
        has_dimmer=True, has_colour=True, has_movement=True,
        has_special=True)
    _ROWS = {"dimmer": 0, "colour": 1, "movement": 2, "special": 3}

    def __init__(self, stack):
        self.lane = SimpleNamespace(light_blocks=[])
        self.light_block_widgets = []
        self.config = None
        self._stack = stack

    def get_sublane_index(self, sublane_type):
        return self._ROWS[sublane_type]

    def _get_undo_stack(self):
        return self._stack

    def parent(self):
        return None


@pytest.fixture
def rig(qapp):
    """(make_widget, lane_widget, stack, timeline): widgets share one
    lane (several envelopes) and one undo stack."""
    stack = QUndoStack()
    lane_widget = _StubLaneWidget(stack)
    timeline = _StubTimeline()
    parent = QWidget()
    parent.resize(4000, 200)

    def make(block):
        lane_widget.lane.light_blocks.append(block)
        widget = LightBlockWidget(block, timeline, lane_widget, parent=parent)
        lane_widget.light_block_widgets.append(widget)
        return widget

    yield make, lane_widget, stack, timeline
    parent.deleteLater()


def _event(kind, x, y, modifiers=Qt.KeyboardModifier.NoModifier):
    types = {"press": QEvent.Type.MouseButtonPress,
             "move": QEvent.Type.MouseMove,
             "release": QEvent.Type.MouseButtonRelease}
    button = Qt.MouseButton.LeftButton
    buttons = Qt.MouseButton.NoButton if kind == "release" else button
    point = QPointF(x, y)
    return QMouseEvent(types[kind], point, point, point, button, buttons,
                       modifiers)


def _drag(widget, start, end):
    widget.mousePressEvent(_event("press", *start))
    widget.mouseMoveEvent(_event("move", *end))
    widget.mouseReleaseEvent(_event("release", *end))


def _envelope(start, end, dimmers=(), colours=(), movements=(), specials=()):
    return LightBlock(start_time=start, end_time=end, effect_name="t",
                      dimmer_blocks=list(dimmers), colour_blocks=list(colours),
                      movement_blocks=list(movements),
                      special_blocks=list(specials))


def _dimmer(start, end, **kw):
    kw.setdefault("intensity", 255.0)
    return DimmerBlock(start_time=start, end_time=end, **kw)


def _centre(rect):
    return rect.center().x(), rect.center().y()


# ── handle geometry ─────────────────────────────────────────────────────

class TestHandleGeometry:
    def test_zero_ramps_sit_just_inside_the_edge_zones(self, rig):
        make, *_ = rig
        dim = _dimmer(0.0, 4.0)
        widget = make(_envelope(0.0, 4.0, [dim]))
        band_y, _h = widget.sublane_band_rect("dimmer")
        rin = widget._ramp_handle_rect(dim, "dimmer", "in")
        rout = widget._ramp_handle_rect(dim, "dimmer", "out")
        edge = widget.RESIZE_HANDLE_WIDTH
        assert (rin.width(), rin.height()) == (7, 7)
        assert rin.left() == edge + 1               # x_min + 9
        assert rout.right() == 400 - edge - 1       # x_max - 9
        for rect in (rin, rout):
            assert rect.top() >= widget.HEADER_HEIGHT
            assert rect.top() == int(band_y) + 2    # the block's top edge
            for x in range(rect.left(), rect.right() + 1):
                assert widget._is_on_sublane_block_edge(
                    QPoint(x, rect.top()), "dimmer", dim) is None
                assert widget._envelope_edge_at(QPoint(x, rect.top())) is None

    def test_handle_sits_at_the_ramp_end(self, rig):
        make, *_ = rig
        dim = _dimmer(0.0, 4.0, ramp_in=1.0, ramp_out=0.5)
        widget = make(_envelope(0.0, 4.0, [dim]))
        assert widget._ramp_handle_rect(dim, "dimmer", "in").center().x() == 100
        assert widget._ramp_handle_rect(dim, "dimmer", "out").center().x() == 350

    def test_colour_blocks_have_handles_movement_and_special_none(self, rig):
        make, *_ = rig
        col = ColourBlock(start_time=0.0, end_time=4.0)
        mov = MovementBlock(start_time=0.0, end_time=4.0)
        spc = SpecialBlock(start_time=0.0, end_time=4.0)
        widget = make(_envelope(0.0, 4.0, colours=[col], movements=[mov],
                                specials=[spc]))
        assert widget._ramp_handle_rect(col, "colour", "in") is not None
        assert widget._ramp_handle_rect(mov, "movement", "in") is None
        assert widget._ramp_handle_rect(spc, "special", "out") is None

    def test_narrow_block_has_no_handles(self, rig):
        make, *_ = rig
        width_s = (LightBlockWidget.RAMP_HANDLE_MIN_WIDTH - 1) / PPS
        dim = _dimmer(0.0, width_s)
        ok = _dimmer(1.0, 1.0 + LightBlockWidget.RAMP_HANDLE_MIN_WIDTH / PPS)
        widget = make(_envelope(0.0, 2.0, [dim, ok]))
        assert LightBlockWidget.RAMP_HANDLE_MIN_WIDTH == 2 * (8 + 7) + 8
        assert widget._ramp_handle_rect(dim, "dimmer", "in") is None
        assert widget._ramp_handle_rect(ok, "dimmer", "in") is not None

    def test_crossfade_hides_its_ramp_in_and_the_covered_ramp_out(self, rig):
        make, *_ = rig
        a = _dimmer(0.0, 6.0, ramp_out=1.0)
        b = _dimmer(4.0, 10.0, crossfade=True)
        widget = make(_envelope(0.0, 10.0, [a, b]))
        assert widget._ramp_handle_rect(b, "dimmer", "in") is None
        assert widget._ramp_handle_rect(b, "dimmer", "out") is not None
        assert widget._ramp_handle_rect(a, "dimmer", "out") is None
        assert widget._ramp_handle_rect(a, "dimmer", "in") is not None


# ── hit priority: header > edge resize > fade handle > intensity > body ─

class TestHitPriority:
    def _widget(self, rig):
        make, *_ = rig
        dim = _dimmer(0.0, 4.0)
        return make(_envelope(0.0, 4.0, [dim])), dim

    def test_handle_beats_the_intensity_line(self, rig):
        widget, dim = self._widget(rig)
        x, y = _centre(widget._ramp_handle_rect(dim, "dimmer", "in"))
        # full intensity: the line sits on the same top edge
        assert widget._is_on_intensity_handle(QPoint(x, y), "dimmer", dim)
        widget.mousePressEvent(_event("press", x, y))
        assert widget.dragging_ramp == (dim, "in")
        assert widget.dragging_intensity_handle is None

    def test_rest_of_the_top_edge_is_the_intensity_line(self, rig):
        widget, dim = self._widget(rig)
        rect = widget._ramp_handle_rect(dim, "dimmer", "in")
        widget.mousePressEvent(_event("press", 200, rect.top() + 1))
        assert widget.dragging_intensity_handle is dim
        assert widget.dragging_ramp is None

    def test_edge_zone_beats_handle_and_intensity(self, rig):
        widget, dim = self._widget(rig)
        rect = widget._ramp_handle_rect(dim, "dimmer", "in")
        widget.mousePressEvent(_event("press", 4, rect.top() + 1))
        assert widget.resizing_sublane is dim
        assert widget.resizing_sublane_edge == "left"
        assert widget.dragging_ramp is None
        assert widget.dragging_intensity_handle is None

    def test_header_beats_everything(self, rig):
        widget, dim = self._widget(rig)
        widget.mousePressEvent(_event("press", widget.width() - 2, 2))
        assert widget.resizing_right
        assert widget.dragging_ramp is None
        assert widget.dragging_intensity_handle is None

    def test_body_drags_the_block(self, rig):
        widget, dim = self._widget(rig)
        band_y, band_h = widget.sublane_band_rect("dimmer")
        widget.mousePressEvent(_event("press", 200, int(band_y + band_h - 6)))
        assert widget.dragging_sublane is dim

    def test_hover_shows_handles_on_that_block(self, rig):
        widget, dim = self._widget(rig)
        band_y, band_h = widget.sublane_band_rect("dimmer")
        widget.mouseMoveEvent(_event("move", 200, int(band_y + band_h - 6)))
        assert widget._hover_sublane_block is dim
        widget.leaveEvent(QEvent(QEvent.Type.Leave))
        assert widget._hover_sublane_block is None


# ── fade drags, snap, clamp, undo ───────────────────────────────────────

class TestFadeDrag:
    def test_drag_sets_the_ramp_and_snaps_its_end(self, rig):
        make, _lw, stack, timeline = rig
        timeline.snap_step = 0.5
        dim = _dimmer(0.0, 4.0)
        widget = make(_envelope(0.0, 4.0, [dim]))
        start = _centre(widget._ramp_handle_rect(dim, "dimmer", "in"))
        _drag(widget, start, (138, start[1]))          # 1.38 s -> 1.5
        assert dim.ramp_in == pytest.approx(1.5)
        assert dim.ramp_out == 0.0
        assert widget.dragging_ramp is None

    def test_fade_out_drag(self, rig):
        make, *_ = rig
        dim = _dimmer(0.0, 4.0)
        widget = make(_envelope(0.0, 4.0, [dim]))
        start = _centre(widget._ramp_handle_rect(dim, "dimmer", "out"))
        _drag(widget, start, (250, start[1]))
        assert dim.ramp_out == pytest.approx(1.5)

    def test_drag_clamps_to_the_block_and_the_other_ramp(self, rig):
        make, *_ = rig
        dim = _dimmer(0.0, 4.0, ramp_out=1.0)
        widget = make(_envelope(0.0, 4.0, [dim]))
        start = _centre(widget._ramp_handle_rect(dim, "dimmer", "in"))
        _drag(widget, start, (900, start[1]))           # past the end
        assert dim.ramp_in == pytest.approx(3.0)        # 4 - ramp out
        start = _centre(widget._ramp_handle_rect(dim, "dimmer", "in"))
        _drag(widget, start, (-50, start[1]))           # before the start
        assert dim.ramp_in == 0.0

    def test_one_undo_step_per_drag(self, rig):
        make, _lw, stack, _tl = rig
        dim = _dimmer(0.0, 4.0)
        widget = make(_envelope(0.0, 4.0, [dim]))
        start = _centre(widget._ramp_handle_rect(dim, "dimmer", "in"))
        widget.mousePressEvent(_event("press", *start))
        for x in (40, 70, 100):                         # several moves
            widget.mouseMoveEvent(_event("move", x, start[1]))
        widget.mouseReleaseEvent(_event("release", 100, start[1]))
        assert stack.count() == 1
        assert stack.undoText() == "Adjust Fade In"
        assert dim.ramp_in == pytest.approx(1.0)
        stack.undo()
        assert dim.ramp_in == 0.0
        stack.redo()
        assert dim.ramp_in == pytest.approx(1.0)

    def test_click_without_moving_pushes_nothing(self, rig):
        make, _lw, stack, _tl = rig
        dim = _dimmer(0.0, 4.0)
        widget = make(_envelope(0.0, 4.0, [dim]))
        start = _centre(widget._ramp_handle_rect(dim, "dimmer", "in"))
        widget.mousePressEvent(_event("press", *start))
        widget.mouseReleaseEvent(_event("release", *start))
        assert stack.count() == 0

    def test_drag_emits_block_edited_and_marks_the_hand_edit(self, rig):
        make, *_ = rig
        dim = _dimmer(0.0, 4.0)
        block = _envelope(0.0, 4.0, [dim])
        block.provenance = "morphed:a"
        widget = make(block)
        fired = []
        widget.block_edited.connect(lambda: fired.append(1))
        start = _centre(widget._ramp_handle_rect(dim, "dimmer", "out"))
        _drag(widget, start, (300, start[1]))
        assert fired == [1]
        assert block.modified and block.provenance == "hand_edited"


class TestSublaneMoveAndResizeUndo:
    def test_move_is_one_undo_step(self, rig):
        make, _lw, stack, _tl = rig
        a = _dimmer(0.0, 2.0)
        b = _dimmer(2.0, 4.0)
        block = _envelope(0.0, 4.0, [a, b])
        widget = make(block)
        band_y, band_h = widget.sublane_band_rect("dimmer")
        y = int(band_y + band_h - 6)
        widget.mousePressEvent(_event("press", 300, y))
        widget.mouseMoveEvent(_event("move", 400, y))
        widget.mouseMoveEvent(_event("move", 500, y))
        widget.mouseReleaseEvent(_event("release", 500, y))
        assert (b.start_time, b.end_time) == (4.0, 6.0)
        assert block.end_time == 6.0
        assert stack.count() == 1
        assert stack.undoText() == "Move Sublane Block"
        stack.undo()
        assert (b.start_time, b.end_time) == (2.0, 4.0)
        assert block.end_time == 4.0                    # bounds re-derived
        stack.redo()
        assert (b.start_time, b.end_time) == (4.0, 6.0)

    def test_resize_is_one_undo_step_and_keeps_the_ramp(self, rig):
        make, _lw, stack, _tl = rig
        dim = _dimmer(0.0, 4.0, ramp_in=1.0)
        widget = make(_envelope(0.0, 4.0, [dim]))
        band_y, band_h = widget.sublane_band_rect("dimmer")
        y = int(band_y + band_h - 6)
        _drag(widget, (398, y), (298, y))
        assert dim.end_time == pytest.approx(3.0)
        assert dim.ramp_in == 1.0
        assert stack.undoText() == "Resize Sublane Block"
        stack.undo()
        assert dim.end_time == pytest.approx(4.0)


# ── the automatic crossfade flag (D4) ───────────────────────────────────

class TestAutoCrossfade:
    def test_sublane_drag_into_an_overlap_flags_the_later_block(self, rig):
        make, _lw, stack, _tl = rig
        a = _dimmer(0.0, 4.0)
        b = _dimmer(5.0, 9.0)
        widget = make(_envelope(0.0, 9.0, [a, b]))
        band_y, band_h = widget.sublane_band_rect("dimmer")
        y = int(band_y + band_h - 6)
        _drag(widget, (700, y), (500, y))               # b -> [3, 7)
        assert (b.start_time, b.end_time) == (3.0, 7.0)
        assert b.crossfade is True and a.crossfade is False
        assert stack.count() == 1                       # same undo step
        stack.undo()
        assert b.crossfade is False
        assert (b.start_time, b.end_time) == (5.0, 9.0)

    def test_dragging_the_earlier_block_flags_the_later_one(self, rig):
        make, *_ = rig
        a = _dimmer(0.0, 4.0)
        b = _dimmer(5.0, 9.0)
        widget = make(_envelope(0.0, 9.0, [a, b]))
        band_y, band_h = widget.sublane_band_rect("dimmer")
        y = int(band_y + band_h - 6)
        _drag(widget, (200, y), (400, y))               # a -> [2, 6)
        assert b.crossfade is True and a.crossfade is False

    def test_a_legacy_hard_cut_stays_a_hard_cut(self, rig):
        make, *_ = rig
        a = _dimmer(0.0, 6.0)
        b = _dimmer(4.0, 10.0)                          # unflagged overlap
        widget = make(_envelope(0.0, 10.0, [a, b]))
        band_y, band_h = widget.sublane_band_rect("dimmer")
        y = int(band_y + band_h - 6)
        _drag(widget, (800, y), (750, y))               # still overlapping
        assert b.start_time == pytest.approx(3.5)
        assert b.crossfade is False

    def test_envelope_move_over_another_flags_in_one_undo_step(self, rig):
        make, _lw, stack, _tl = rig
        a = _dimmer(0.0, 4.0)
        b = _dimmer(5.0, 9.0)
        make(_envelope(0.0, 4.0, [a]))
        second = make(_envelope(5.0, 9.0, [b]))
        _drag(second, (200, 2), (0, 2))                 # header: -2 s
        assert (b.start_time, b.end_time) == (3.0, 7.0)
        assert b.crossfade is True
        assert stack.count() == 1
        stack.undo()
        assert b.crossfade is False
        assert (b.start_time, b.end_time) == (5.0, 9.0)
        assert second.block.start_time == 5.0

    def test_stretch_into_a_neighbour_flags(self, rig):
        make, _lw, stack, _tl = rig
        a = _dimmer(0.0, 4.0)
        b = _dimmer(5.0, 9.0)
        first = make(_envelope(0.0, 4.0, [a]))
        make(_envelope(5.0, 9.0, [b]))
        _drag(first, (first.width() - 2, 2), (first.width() - 2 + 200, 2),)
        # a plain drag trims and cannot grow past the content; Alt stretches
        assert b.crossfade is False
        first.mousePressEvent(_event("press", first.width() - 2, 2))
        first.mouseMoveEvent(_event("move", first.width() - 2 + 200, 2,
                                    Qt.KeyboardModifier.AltModifier))
        first.mouseReleaseEvent(_event("release", first.width() - 2 + 200, 2,
                                       Qt.KeyboardModifier.AltModifier))
        assert a.end_time == pytest.approx(6.0)
        assert b.crossfade is True
        stack.undo()
        assert b.crossfade is False and a.end_time == pytest.approx(4.0)

    def test_created_block_over_another_is_flagged(self, rig):
        make, *_ = rig
        a = _dimmer(0.0, 4.0)
        block = _envelope(0.0, 4.0, [a])
        widget = make(block)
        widget._create_sublane_block("dimmer", 3.0, 6.0)
        assert block.dimmer_blocks[-1].crossfade is True

    def test_movement_may_overlap_special_may_not(self, rig):
        make, *_ = rig
        block = _envelope(0.0, 4.0,
                          movements=[MovementBlock(start_time=0.0, end_time=4.0)],
                          specials=[SpecialBlock(start_time=0.0, end_time=4.0)])
        widget = make(block)
        widget._create_sublane_block("movement", 3.0, 6.0)
        widget._create_sublane_block("special", 3.0, 6.0)
        assert len(block.movement_blocks) == 2
        assert block.movement_blocks[-1].crossfade is True
        assert len(block.special_blocks) == 1

    def test_touching_blocks_never_flag(self, rig):
        make, *_ = rig
        a = _dimmer(0.0, 4.0)
        block = _envelope(0.0, 4.0, [a])
        widget = make(block)
        widget._create_sublane_block("dimmer", 4.0, 6.0)
        assert block.dimmer_blocks[-1].crossfade is False


# ── context menu ────────────────────────────────────────────────────────

class TestContextMenu:
    def _menu_actions(self, widget, monkeypatch, x, y):
        from PyQt6.QtGui import QContextMenuEvent
        from PyQt6.QtWidgets import QMenu
        seen = []
        monkeypatch.setattr(QMenu, "exec",
                            lambda self, *a, **k: seen.append(self))
        monkeypatch.setattr(widget, "mapFromGlobal", lambda p: QPoint(x, y))
        widget.contextMenuEvent(QContextMenuEvent(
            QContextMenuEvent.Reason.Mouse, QPoint(x, y), QPoint(x, y)))
        return {a.text(): a for a in seen[0].actions() if a.text()}

    def test_overlap_offers_crossfade_and_hard_cut(self, rig, monkeypatch):
        make, _lw, stack, _tl = rig
        a = _dimmer(0.0, 6.0)
        b = _dimmer(4.0, 10.0, crossfade=True)
        widget = make(_envelope(0.0, 10.0, [a, b]))
        band_y, band_h = widget.sublane_band_rect("dimmer")
        actions = self._menu_actions(widget, monkeypatch, 200,
                                     int(band_y + band_h - 6))
        assert actions["Crossfade"].isChecked()
        assert not actions["Hard Cut"].isChecked()
        actions["Hard Cut"].trigger()
        assert b.crossfade is False
        assert stack.undoText() == "Hard Cut"
        stack.undo()
        assert b.crossfade is True

    def test_no_overlap_no_entries(self, rig, monkeypatch):
        make, *_ = rig
        a = _dimmer(0.0, 4.0)
        widget = make(_envelope(0.0, 4.0, [a]))
        band_y, band_h = widget.sublane_band_rect("dimmer")
        actions = self._menu_actions(widget, monkeypatch, 200,
                                     int(band_y + band_h - 6))
        assert "Crossfade" not in actions and "Hard Cut" not in actions

    def test_containment_is_no_crossfade(self, rig):
        make, *_ = rig
        a = _dimmer(0.0, 10.0)
        b = _dimmer(4.0, 6.0)
        widget = make(_envelope(0.0, 10.0, [a, b]))
        assert widget.crossfade_targets("dimmer", b) == []

    def test_crossfade_converts_a_hard_cut(self, rig):
        make, _lw, stack, _tl = rig
        a = _dimmer(0.0, 6.0)
        b = _dimmer(4.0, 10.0)
        widget = make(_envelope(0.0, 10.0, [a, b]))
        targets = widget.crossfade_targets("dimmer", a)   # from the lower
        assert targets == [b]
        assert widget.set_crossfade(targets, True)
        assert b.crossfade is True
        assert stack.undoText() == "Crossfade"


# ── the locked-song fence ───────────────────────────────────────────────

class TestLockedSong:
    def _locked_widget(self, rig, monkeypatch):
        make, lane_widget, stack, _tl = rig
        a = _dimmer(0.0, 6.0)
        b = _dimmer(4.0, 10.0)
        widget = make(_envelope(0.0, 10.0, [a, b]))
        song = SimpleNamespace(locked=True, timeline_data=SimpleNamespace(
            lanes=[lane_widget.lane]))
        lane_widget.config = SimpleNamespace(songs={"s": song})
        monkeypatch.setattr("timeline_ui.light_block_widget.flash_locked",
                            lambda w: None)
        assert widget._locked()
        return widget, a, b, stack

    def test_press_on_a_handle_starts_nothing(self, rig, monkeypatch):
        widget, a, _b, stack = self._locked_widget(rig, monkeypatch)
        x, y = _centre(widget._ramp_handle_rect(a, "dimmer", "in"))
        _drag(widget, (x, y), (x + 100, y))
        assert widget.dragging_ramp is None
        assert a.ramp_in == 0.0
        assert stack.count() == 0

    def test_menu_entries_are_disabled_and_the_sink_refuses(
            self, rig, monkeypatch):
        widget, a, b, stack = self._locked_widget(rig, monkeypatch)
        assert widget.set_crossfade([b], True) is False
        assert b.crossfade is False
        actions = TestContextMenu()._menu_actions(
            widget, monkeypatch, 500,
            int(sum(widget.sublane_band_rect("dimmer")) - 6))
        assert not actions["Crossfade"].isEnabled()
        assert not actions["Hard Cut"].isEnabled()


# ── undo for dialogs, drag-to-create and the intensity drag ─────────────

_DIALOGS = {
    "dimmer": "timeline_ui.dimmer_block_dialog.DimmerBlockDialog",
    "colour": "timeline_ui.colour_block_dialog.ColourBlockDialog",
    "movement": "timeline_ui.movement_block_dialog.MovementBlockDialog",
    "special": "timeline_ui.special_block_dialog.SpecialBlockDialog",
}


def _sublane(kind):
    cls = {"dimmer": DimmerBlock, "colour": ColourBlock,
           "movement": MovementBlock, "special": SpecialBlock}[kind]
    return cls(start_time=0.0, end_time=4.0)


def _dialog_edit(kind, dialog):
    """Change two fields (the fades where the dialog has them)."""
    if kind == "dimmer":
        dialog.intensity_spinbox.setValue(100)
        dialog.fade_in_spin.setValue(1.0)
    elif kind == "colour":
        dialog.sliders["red"][1].setValue(10)
        dialog.fade_out_spin.setValue(0.5)
    elif kind == "movement":
        dialog.pan_spinbox.setValue(40.0)
        dialog.tilt_spinbox.setValue(30.0)
    else:
        dialog.focus_spinbox.setValue(33)
        dialog.zoom_spinbox.setValue(44)


def _patch_exec(monkeypatch, kind, behaviour):
    """Replace the dialog's exec() (qt-gotchas #7): "edit" changes fields
    and accepts, "noop" accepts untouched, "cancel" edits and rejects."""
    def fake_exec(dialog):
        if behaviour != "noop":
            _dialog_edit(kind, dialog)
        if behaviour == "cancel":
            dialog.reject()
            return 0
        dialog.accept()
        return 1
    monkeypatch.setattr(_DIALOGS[kind] + ".exec", fake_exec)


@pytest.mark.parametrize("kind", ["dimmer", "colour", "movement", "special"])
class TestDialogUndo:
    def _open(self, rig, monkeypatch, kind, behaviour):
        make, _lw, stack, _tl = rig
        sub = _sublane(kind)
        envelope = _envelope(0.0, 4.0)
        getattr(envelope, sublane_edit.TYPE_ATTRS[kind]).append(sub)
        widget = make(envelope)
        before = sub.to_dict()
        _patch_exec(monkeypatch, kind, behaviour)
        widget.open_sublane_dialog(kind, sub)
        return widget, sub, before, stack

    def test_accept_is_one_undo_step_covering_every_field(
            self, rig, monkeypatch, kind):
        widget, sub, before, stack = self._open(rig, monkeypatch, kind,
                                                "edit")
        after = sub.to_dict()
        assert after != before
        assert stack.count() == 1
        assert stack.undoText() == "Edit {0} Block".format(kind.capitalize())
        stack.undo()
        assert sub.to_dict() == before
        stack.redo()
        assert sub.to_dict() == after

    def test_accept_without_changes_pushes_nothing(self, rig, monkeypatch,
                                                   kind):
        _w, sub, before, stack = self._open(rig, monkeypatch, kind, "noop")
        assert stack.count() == 0
        assert sub.to_dict() == before

    def test_cancel_pushes_nothing(self, rig, monkeypatch, kind):
        _w, sub, before, stack = self._open(rig, monkeypatch, kind, "cancel")
        assert stack.count() == 0
        assert sub.to_dict() == before

    def test_locked_song_never_opens_the_dialog(self, rig, monkeypatch,
                                                kind):
        make, lane_widget, stack, _tl = rig
        sub = _sublane(kind)
        envelope = _envelope(0.0, 4.0)
        getattr(envelope, sublane_edit.TYPE_ATTRS[kind]).append(sub)
        widget = make(envelope)
        lane_widget.config = SimpleNamespace(songs={"s": SimpleNamespace(
            locked=True, timeline_data=SimpleNamespace(
                lanes=[lane_widget.lane]))})
        monkeypatch.setattr("timeline_ui.light_block_widget.flash_locked",
                            lambda w: None)

        def boom(dialog):
            raise AssertionError("a locked song opened a dialog")
        monkeypatch.setattr(_DIALOGS[kind] + ".exec", boom)
        widget.open_sublane_dialog(kind, sub)
        assert stack.count() == 0


class TestCreateUndo:
    def test_drawn_block_is_one_step_with_its_flag_and_bounds(self, rig):
        make, _lw, stack, _tl = rig
        a = _dimmer(0.0, 4.0)
        block = _envelope(0.0, 4.0, [a])
        widget = make(block)
        widget._create_sublane_block("dimmer", 3.0, 6.0)
        new = block.dimmer_blocks[-1]
        assert new.crossfade is True and block.end_time == 6.0
        assert stack.count() == 1
        assert stack.undoText() == "Add Sublane Block"
        stack.undo()
        assert block.dimmer_blocks == [a]
        assert new.crossfade is False
        assert (block.start_time, block.end_time) == (0.0, 4.0)
        stack.redo()
        assert block.dimmer_blocks[-1] is new
        assert new.crossfade is True and block.end_time == 6.0

    def test_flag_on_a_neighbouring_effect_rides_in_the_same_step(self, rig):
        """The new block is the EARLIER one of the overlap: the flag goes
        on the neighbour (another envelope), still in one step."""
        make, _lw, stack, _tl = rig
        later = _dimmer(5.0, 8.0)
        make(_envelope(5.0, 8.0, [later]))
        first = _envelope(0.0, 4.0, [_dimmer(0.0, 4.0)])
        widget = make(first)
        widget._create_sublane_block("dimmer", 2.0, 6.0)
        assert later.crossfade is True
        assert stack.count() == 1
        stack.undo()
        assert later.crossfade is False and len(first.dimmer_blocks) == 1

    def test_mouse_drag_in_an_empty_row_creates_one_step(self, rig):
        make, _lw, stack, _tl = rig
        block = _envelope(0.0, 8.0, [_dimmer(0.0, 2.0)])
        widget = make(block)
        band_y, band_h = widget.sublane_band_rect("dimmer")
        y = int(band_y + band_h - 6)
        _drag(widget, (400, y), (600, y))
        assert len(block.dimmer_blocks) == 2
        created = block.dimmer_blocks[-1]
        assert (created.start_time, created.end_time) == (4.0, 6.0)
        assert stack.count() == 1
        stack.undo()
        assert len(block.dimmer_blocks) == 1

    def test_every_list_write_holds_the_edit_lock(self, rig, monkeypatch):
        import timeline_ui.light_block_widget as lbw
        import timeline_ui.undo_commands as uc
        make, _lw, stack, _tl = rig
        state = {"held": False, "writes": []}

        class Recorder:
            def __enter__(self):
                state["held"] = True

            def __exit__(self, *exc):
                state["held"] = False

            def of(self, lane):
                return self

        class RecordingList(list):
            def append(self, item):
                state["writes"].append(state["held"])
                super().append(item)

        monkeypatch.setattr(lbw, "TIMELINE_EDIT_LOCK", Recorder())
        monkeypatch.setattr(uc, "TIMELINE_EDIT_LOCK", Recorder())
        block = _envelope(0.0, 4.0)
        block.dimmer_blocks = RecordingList()
        widget = make(block)
        widget._create_sublane_block("dimmer", 1.0, 3.0)
        stack.undo()
        block.dimmer_blocks = RecordingList(block.dimmer_blocks)
        stack.redo()
        assert state["writes"] == [True, True]

    def test_locked_song_creates_nothing(self, rig, monkeypatch):
        make, lane_widget, stack, _tl = rig
        block = _envelope(0.0, 4.0, [_dimmer(0.0, 4.0)])
        widget = make(block)
        lane_widget.config = SimpleNamespace(songs={"s": SimpleNamespace(
            locked=True, timeline_data=SimpleNamespace(
                lanes=[lane_widget.lane]))})
        widget._create_sublane_block("dimmer", 3.0, 6.0)
        assert len(block.dimmer_blocks) == 1 and stack.count() == 0


class TestIntensityDragUndo:
    def _press_point(self, widget, dim):
        rect = widget._ramp_handle_rect(dim, "dimmer", "in")
        return 200, rect.top() + 1          # the intensity line, no handle

    def test_one_undo_step_per_drag(self, rig):
        make, _lw, stack, _tl = rig
        dim = _dimmer(0.0, 4.0)
        widget = make(_envelope(0.0, 4.0, [dim]))
        x, y = self._press_point(widget, dim)
        widget.mousePressEvent(_event("press", x, y))
        assert widget.dragging_intensity_handle is dim
        for dy in (5, 10, 15):
            widget.mouseMoveEvent(_event("move", x, y + dy))
        widget.mouseReleaseEvent(_event("release", x, y + 15))
        dragged = dim.intensity
        assert dragged < 255.0
        assert stack.count() == 1
        assert stack.undoText() == "Adjust Intensity"
        stack.undo()
        assert dim.intensity == 255.0
        stack.redo()
        assert dim.intensity == dragged

    def test_click_without_moving_pushes_nothing(self, rig):
        make, _lw, stack, _tl = rig
        dim = _dimmer(0.0, 4.0)
        widget = make(_envelope(0.0, 4.0, [dim]))
        x, y = self._press_point(widget, dim)
        widget.mousePressEvent(_event("press", x, y))
        widget.mouseReleaseEvent(_event("release", x, y))
        assert stack.count() == 0

    def test_locked_song_never_starts_the_drag(self, rig, monkeypatch):
        make, lane_widget, stack, _tl = rig
        dim = _dimmer(0.0, 4.0)
        widget = make(_envelope(0.0, 4.0, [dim]))
        lane_widget.config = SimpleNamespace(songs={"s": SimpleNamespace(
            locked=True, timeline_data=SimpleNamespace(
                lanes=[lane_widget.lane]))})
        monkeypatch.setattr("timeline_ui.light_block_widget.flash_locked",
                            lambda w: None)
        x, y = self._press_point(widget, dim)
        _drag(widget, (x, y), (x, y + 15))
        assert dim.intensity == 255.0 and stack.count() == 0


# ── the pure rules (utils/sublane_edit.py) ──────────────────────────────

class TestSublaneEditRules:
    def test_set_ramp_clamps(self):
        dim = _dimmer(0.0, 4.0, ramp_out=1.0)
        assert sublane_edit.set_ramp(dim, "in", 10.0) == pytest.approx(3.0)
        assert sublane_edit.set_ramp(dim, "in", -1.0) == 0.0
        assert sublane_edit.set_ramp(dim, "out", 5.0) == pytest.approx(4.0)

    def test_displayed_ramps_follow_the_sampler(self):
        a = _dimmer(0.0, 6.0, ramp_out=2.0)
        b = _dimmer(4.0, 10.0, crossfade=True, ramp_out=1.0)
        assert sublane_edit.displayed_ramps(b, [a, b]) == (2.0, 1.0, True, False)
        assert sublane_edit.displayed_ramps(a, [a, b]) == (0.0, 0.0, False, True)
        lone = _dimmer(0.0, 2.0, ramp_in=2.0, ramp_out=2.0)
        assert sublane_edit.displayed_ramps(lone, [lone]) == (1.0, 1.0, False, False)

    def test_diff_and_apply_round_trip(self):
        dim = _dimmer(0.0, 4.0)
        env = _envelope(0.0, 4.0, [dim])
        before = sublane_edit.capture([env])
        dim.end_time, dim.ramp_in, dim.crossfade = 5.0, 1.0, True
        env.update_envelope_bounds()
        changes = sublane_edit.diff(before, sublane_edit.capture([env]))
        assert len(changes) == 1
        sublane_edit.apply_changes(changes, "before")
        assert (dim.end_time, dim.ramp_in, dim.crossfade) == (4.0, 0.0, False)
        assert env.end_time == 4.0
        sublane_edit.apply_changes(changes, "after")
        assert (dim.end_time, dim.ramp_in, dim.crossfade) == (5.0, 1.0, True)

    def test_ramp_summary_lists_only_faded_blocks(self):
        env = _envelope(0.0, 8.0,
                        [_dimmer(0.0, 4.0), _dimmer(4.0, 8.0, ramp_in=1.0)],
                        [ColourBlock(start_time=0.0, end_time=8.0,
                                     crossfade=True)])
        assert sublane_edit.ramp_summary(env) == [
            ("DIM", 1.0, 0.0, False), ("COL", 0.0, 0.0, True)]
        assert sublane_edit.ramp_summary(_envelope(0.0, 4.0,
                                                   [_dimmer(0.0, 4.0)])) == []


# ── paste over an existing effect (LightLaneWidget) ─────────────────────

class TestPasteCrossfade:
    def test_paste_over_an_effect_flags_in_the_paste_undo_step(
            self, qapp, monkeypatch):
        from config.models import Configuration, FixtureGroup
        from timeline.light_lane import LightLane
        from timeline_ui import effect_clipboard
        from timeline_ui.light_lane_widget import LightLaneWidget

        config = Configuration()
        config.groups["G"] = FixtureGroup("G", [])
        lane = LightLane(name="L", fixture_targets=["G"])
        existing = _dimmer(2.0, 6.0)
        lane.light_blocks.append(_envelope(2.0, 6.0, [existing]))
        widget = LightLaneWidget(lane=lane, fixture_groups=["G"],
                                 config=config)
        stack = QUndoStack()
        monkeypatch.setattr(widget, "_get_undo_stack", lambda: stack)
        try:
            effect_clipboard.copy_effect(_envelope(0.0, 4.0,
                                                   [_dimmer(0.0, 4.0)]))
            widget.paste_effect_at_time(5.0)        # pasted [5, 9)
            pasted = lane.light_blocks[-1].dimmer_blocks[0]
            assert (pasted.start_time, pasted.end_time) == (5.0, 9.0)
            assert pasted.crossfade is True
            assert existing.crossfade is False
            assert stack.count() == 1
            effect_clipboard.copy_effect(_envelope(0.0, 1.0,
                                                   [_dimmer(0.0, 1.0)]))
            widget.paste_effect_at_time(1.5)        # [1.5, 2.5) under the head
            assert existing.crossfade is True
            assert stack.count() == 2
            stack.undo()
            assert existing.crossfade is False
            assert len(lane.light_blocks) == 2
        finally:
            widget.deleteLater()

    def test_add_block_over_an_effect_flags_in_the_add_undo_step(
            self, qapp, monkeypatch):
        """+ BLOCK at the playhead over an existing effect crossfades
        like a paste (plan D4; review fix: it used to leave an unflagged
        hard cut the timeline hatches red)."""
        from config.models import Configuration, FixtureGroup
        from timeline.light_lane import LightLane
        from timeline_ui.light_lane_widget import LightLaneWidget
        from utils.timeline_sampling import HARD_CUT, find_overlaps

        config = Configuration()
        config.groups["G"] = FixtureGroup("G", [])
        lane = LightLane(name="L", fixture_targets=["G"])
        existing = _dimmer(0.0, 6.0)
        existing_colour = ColourBlock(start_time=0.0, end_time=6.0)
        lane.light_blocks.append(_envelope(0.0, 6.0, [existing],
                                           colours=[existing_colour]))
        widget = LightLaneWidget(lane=lane, fixture_groups=["G"],
                                 config=config)
        widget.capabilities = FixtureGroupCapabilities(
            has_dimmer=True, has_colour=True)
        stack = QUndoStack()
        monkeypatch.setattr(widget, "_get_undo_stack", lambda: stack)
        try:
            widget.timeline_widget.playhead_position = 4.0
            widget.add_light_block()                # [4, 8)
            added = lane.light_blocks[-1]
            assert (added.dimmer_blocks[0].start_time,
                    added.dimmer_blocks[0].end_time) == (4.0, 8.0)
            assert added.dimmer_blocks[0].crossfade is True
            assert added.colour_blocks[0].crossfade is True
            assert existing.crossfade is False
            assert stack.count() == 1
            for attr in ("dimmer_blocks", "colour_blocks"):
                blocks = [b for env in lane.light_blocks
                          for b in getattr(env, attr)]
                assert HARD_CUT not in [o.kind for o in
                                        find_overlaps(blocks)]
            stack.undo()
            assert len(lane.light_blocks) == 1
            stack.redo()
            assert added.dimmer_blocks[0].crossfade is True
            # clear of every effect: no flag, a plain one-command step
            widget.timeline_widget.playhead_position = 20.0
            widget.add_light_block()
            assert lane.light_blocks[-1].dimmer_blocks[0].crossfade is False
            assert stack.count() == 2
        finally:
            widget.deleteLater()


# ── undo finds the block by identity (review fix) ───────────────────────

class TestUndoByIdentity:
    """Blocks are dataclasses, so two pastes of one clipboard at one
    playhead are EQUAL objects. Undo used to remove the first one from
    the lane by equality while it dropped the second one's widget, which
    left the only widget on screen editing an orphaned block."""

    def test_double_paste_undo_redo_keeps_list_and_widgets_in_step(
            self, qapp, monkeypatch):
        from config.models import Configuration, FixtureGroup
        from timeline.light_lane import LightLane
        from timeline_ui import effect_clipboard
        from timeline_ui.light_lane_widget import LightLaneWidget

        config = Configuration()
        config.groups["G"] = FixtureGroup("G", [])
        lane = LightLane(name="L", fixture_targets=["G"])
        widget = LightLaneWidget(lane=lane, fixture_groups=["G"],
                                 config=config)
        stack = QUndoStack()
        monkeypatch.setattr(widget, "_get_undo_stack", lambda: stack)

        def in_step():
            listed = lane.light_blocks
            shown = [w.block for w in widget.light_block_widgets]
            assert len(listed) == len(shown)
            assert all(any(b is s for s in shown) for b in listed)

        try:
            effect_clipboard.copy_effect(_envelope(0.0, 4.0,
                                                   [_dimmer(0.0, 4.0)]))
            widget.paste_effect_at_time(5.0)
            first = lane.light_blocks[-1]
            widget.paste_effect_at_time(5.0)
            second = lane.light_blocks[-1]
            assert first == second and first is not second
            assert stack.count() == 2
            stack.undo()
            assert len(lane.light_blocks) == 1
            assert lane.light_blocks[0] is first
            in_step()
            stack.redo()
            assert len(lane.light_blocks) == 2
            assert lane.light_blocks[-1] is second
            in_step()
            stack.undo()
            stack.undo()
            assert lane.light_blocks == []
            in_step()
        finally:
            widget.deleteLater()

    def test_lane_remove_takes_the_identical_block(self):
        from timeline.light_lane import LightLane
        lane = LightLane(name="L", fixture_targets=["G"])
        first = _envelope(0.0, 4.0, [_dimmer(0.0, 4.0)])
        second = _envelope(0.0, 4.0, [_dimmer(0.0, 4.0)])
        lane.light_blocks.extend([first, second])
        lane.remove_light_block(second)
        assert len(lane.light_blocks) == 1 and lane.light_blocks[0] is first
