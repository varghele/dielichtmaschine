"""v1.7 stage 4: Fade in / Fade out in the dimmer and colour block
dialogs (docs/timeline-ramps-plan.md D7), and the atomic accept of all
four sublane block dialogs (every field assigned in one pass under
TIMELINE_EDIT_LOCK, the changed fields kept for the undo step).
Constructed offscreen and accepted through accept() (never exec(),
qt-gotchas #7)."""

from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from config.models import ColourBlock, DimmerBlock
from timeline_ui.colour_block_dialog import ColourBlockDialog
from timeline_ui.dimmer_block_dialog import DimmerBlockDialog


def _dimmer_dialog(block, bpm=None):
    return DimmerBlockDialog(block, bpm=bpm)


def _colour_dialog(block, bpm=None):
    return ColourBlockDialog(block, bpm=bpm)


@pytest.mark.parametrize("make, block_cls", [
    (_dimmer_dialog, DimmerBlock), (_colour_dialog, ColourBlock)])
class TestFadeFields:
    def test_loads_the_block_ramps(self, qapp, make, block_cls):
        block = block_cls(start_time=0.0, end_time=4.0, ramp_in=1.25,
                          ramp_out=0.5)
        dialog = make(block)
        try:
            assert dialog.fade_in_spin.value() == pytest.approx(1.25)
            assert dialog.fade_out_spin.value() == pytest.approx(0.5)
            assert dialog.fade_in_spin.maximum() == pytest.approx(4.0)
            assert dialog.fade_in_spin.suffix() == " s"
        finally:
            dialog.deleteLater()

    def test_accept_writes_the_fades(self, qapp, make, block_cls):
        block = block_cls(start_time=2.0, end_time=6.0)
        dialog = make(block)
        try:
            dialog.fade_in_spin.setValue(1.0)
            dialog.fade_out_spin.setValue(2.0)
            dialog.accept()
            assert (block.ramp_in, block.ramp_out) == (1.0, 2.0)
        finally:
            dialog.deleteLater()

    def test_accept_writes_the_fades_under_the_edit_lock(
            self, qapp, make, block_cls, monkeypatch):
        """Playback reads the blocks on the arbiter thread: the fade in /
        fade out pair changes inside TIMELINE_EDIT_LOCK, never torn."""
        import utils.sublane_edit as sublane_edit

        writes = []

        class RecordingBlock(block_cls):
            def __setattr__(self, name, value):
                if name in ("ramp_in", "ramp_out"):
                    writes.append((name, recorder.held))
                super().__setattr__(name, value)

        class Recorder:
            held = False

            def __enter__(self):
                Recorder.held = True

            def __exit__(self, *exc):
                Recorder.held = False

        recorder = Recorder()
        monkeypatch.setattr(sublane_edit, "TIMELINE_EDIT_LOCK", recorder)
        block = RecordingBlock(start_time=0.0, end_time=4.0)
        dialog = make(block)
        try:
            writes.clear()
            dialog.fade_in_spin.setValue(1.0)
            dialog.fade_out_spin.setValue(0.5)
            dialog.accept()
            assert writes and all(held for _, held in writes)
            assert (block.ramp_in, block.ramp_out) == (1.0, 0.5)
        finally:
            dialog.deleteLater()

    def test_accept_clamps_the_fades_to_the_block(self, qapp, make, block_cls):
        block = block_cls(start_time=0.0, end_time=4.0)
        dialog = make(block)
        try:
            dialog.fade_in_spin.setValue(3.0)
            dialog.fade_out_spin.setValue(3.0)
            dialog.accept()
            assert block.ramp_in == pytest.approx(3.0)
            assert block.ramp_out == pytest.approx(1.0)
        finally:
            dialog.deleteLater()

    def test_untouched_fields_keep_a_block_without_fades(self, qapp, make,
                                                         block_cls):
        block = block_cls(start_time=0.0, end_time=4.0)
        dialog = make(block)
        try:
            dialog.accept()
            assert (block.ramp_in, block.ramp_out) == (0.0, 0.0)
            assert "ramp_in" not in block.to_dict()
        finally:
            dialog.deleteLater()

    def test_beat_hint_only_with_a_tempo(self, qapp, make, block_cls):
        block = block_cls(start_time=0.0, end_time=4.0)
        with_tempo = make(block, bpm=120.0)
        without = make(block)
        try:
            assert with_tempo.fade_hint_label.text() == "1 beat = 0.50 s"
            assert with_tempo.fade_hint_label.property("role") == "micro"
            assert without.fade_hint_label is None
        finally:
            with_tempo.deleteLater()
            without.deleteLater()


# -- the atomic accept of every sublane block dialog ------------------------

def _make_dialog(kind, block):
    if kind == "dimmer":
        return DimmerBlockDialog(block)
    if kind == "colour":
        return ColourBlockDialog(block)
    if kind == "movement":
        from timeline_ui.movement_block_dialog import MovementBlockDialog
        return MovementBlockDialog(block)
    from timeline_ui.special_block_dialog import SpecialBlockDialog
    return SpecialBlockDialog(block)


def _block_cls(kind):
    from config.models import MovementBlock, SpecialBlock
    return {"dimmer": DimmerBlock, "colour": ColourBlock,
            "movement": MovementBlock, "special": SpecialBlock}[kind]


def _edit(kind, dialog):
    """Change one field and (where the dialog has them) the fades; returns
    {field: expected value}."""
    if kind == "dimmer":
        dialog.intensity_spinbox.setValue(100)
        dialog.fade_in_spin.setValue(1.0)
        return {"intensity": 100.0, "ramp_in": 1.0}
    if kind == "colour":
        dialog.sliders["red"][1].setValue(10)
        dialog.fade_out_spin.setValue(0.5)
        return {"red": 10.0, "ramp_out": 0.5}
    if kind == "movement":
        dialog.pan_spinbox.setValue(40.0)
        return {"pan": 40.0}
    dialog.focus_spinbox.setValue(33)
    return {"focus": 33.0}


KINDS = ("dimmer", "colour", "movement", "special")


@pytest.mark.parametrize("kind", KINDS)
class TestAtomicAccept:
    def test_every_field_is_written_under_the_edit_lock(
            self, qapp, kind, monkeypatch):
        import utils.sublane_edit as sublane_edit

        writes = []

        class Recorder:
            held = False

            def __enter__(self):
                Recorder.held = True

            def __exit__(self, *exc):
                Recorder.held = False

        class RecordingBlock(_block_cls(kind)):
            def __setattr__(self, name, value):
                writes.append((name, Recorder.held))
                super().__setattr__(name, value)

        monkeypatch.setattr(sublane_edit, "TIMELINE_EDIT_LOCK", Recorder())
        block = RecordingBlock(start_time=0.0, end_time=4.0)
        dialog = _make_dialog(kind, block)
        try:
            expected = _edit(kind, dialog)
            writes.clear()
            dialog.accept()
            names = {name for name, _ in writes}
            assert set(dialog.pending_values()) <= names
            assert writes and all(held for _, held in writes)
            for name, value in expected.items():
                assert getattr(block, name) == pytest.approx(value)
        finally:
            dialog.deleteLater()

    def test_another_thread_never_sees_a_half_applied_block(
            self, qapp, kind):
        """A reader holding the real lock (as the playback frame does)
        sees the block untouched, and the accept lands whole after it."""
        import threading
        import time
        from utils.timeline_edit_lock import TIMELINE_EDIT_LOCK

        block = _block_cls(kind)(start_time=0.0, end_time=4.0)
        dialog = _make_dialog(kind, block)
        try:
            expected = _edit(kind, dialog)
            old = {name: getattr(block, name) for name in expected}
            held = threading.Event()
            seen = {}

            def frame():
                with TIMELINE_EDIT_LOCK:
                    held.set()
                    time.sleep(0.2)     # the UI thread blocks in accept()
                    seen.update({n: getattr(block, n) for n in expected})

            reader = threading.Thread(target=frame)
            reader.start()
            assert held.wait(5)
            dialog.accept()
            reader.join(5)
            assert seen == old
            for name, value in expected.items():
                assert getattr(block, name) == pytest.approx(value)
        finally:
            dialog.deleteLater()

    def test_applied_change_lists_only_changed_fields(self, qapp, kind):
        block = _block_cls(kind)(start_time=0.0, end_time=4.0)
        dialog = _make_dialog(kind, block)
        try:
            expected = _edit(kind, dialog)
            old = {name: getattr(block, name) for name in expected}
            dialog.accept()
            change = dialog.applied_change
            assert change is not None and change.block is block
            assert set(change.after) == set(expected)
            assert change.before == old
        finally:
            dialog.deleteLater()

    def test_accept_without_changes_has_no_change(self, qapp, kind):
        block = _block_cls(kind)(start_time=0.0, end_time=4.0)
        dialog = _make_dialog(kind, block)
        try:
            dialog.accept()
            assert dialog.applied_change is None
        finally:
            dialog.deleteLater()

    def test_cancel_writes_nothing(self, qapp, kind):
        block = _block_cls(kind)(start_time=0.0, end_time=4.0)
        before = block.to_dict()
        dialog = _make_dialog(kind, block)
        try:
            _edit(kind, dialog)
            dialog.reject()
            assert dialog.applied_change is None
            assert block.to_dict() == before
        finally:
            dialog.deleteLater()


class TestUntouchedFieldsKeepTheirValue:
    """An OK on an untouched dialog writes nothing new: values finer than
    a spin box (a dragged intensity, the 127.5 beam defaults) survive,
    and the movement dialog no longer resets speed 255 to 0 (its spin
    box was never loaded)."""

    def test_fractional_dimmer_intensity_survives(self, qapp):
        block = DimmerBlock(start_time=0.0, end_time=4.0, intensity=173.4,
                            ramp_in=1.234)
        dialog = DimmerBlockDialog(block)
        try:
            dialog.accept()
            assert block.intensity == 173.4 and block.ramp_in == 1.234
            assert dialog.applied_change is None
        finally:
            dialog.deleteLater()

    def test_special_beam_defaults_survive(self, qapp):
        from config.models import SpecialBlock
        from timeline_ui.special_block_dialog import SpecialBlockDialog
        block = SpecialBlock(start_time=0.0, end_time=4.0)
        dialog = SpecialBlockDialog(block)
        try:
            dialog.accept()
            assert (block.focus, block.zoom) == (127.5, 127.5)
        finally:
            dialog.deleteLater()

    def test_movement_speed_survives(self, qapp):
        from config.models import MovementBlock
        from timeline_ui.movement_block_dialog import MovementBlockDialog
        block = MovementBlock(start_time=0.0, end_time=4.0, speed=200.0)
        dialog = MovementBlockDialog(block)
        try:
            assert dialog.speed_spinbox.value() == 200
            dialog.accept()
            assert block.speed == 200.0
        finally:
            dialog.deleteLater()

    def test_fractional_special_rotations_survive(self, qapp):
        """The rotation spin boxes used to be loaded through the integer
        slider, so an untouched OK truncated 12.5 to 12.0 (review fix)."""
        from config.models import SpecialBlock
        from timeline_ui.special_block_dialog import SpecialBlockDialog
        block = SpecialBlock(start_time=0.0, end_time=4.0,
                             gobo_rotation=12.5, prism_enabled=True,
                             prism_rotation=-33.3)
        dialog = SpecialBlockDialog(block)
        try:
            dialog.accept()
            assert (block.gobo_rotation, block.prism_rotation) == (12.5, -33.3)
            assert dialog.applied_change is None
        finally:
            dialog.deleteLater()

    @pytest.mark.parametrize("effect_type,direction", [
        ("fade", "in"), ("fade", "out"),
        ("waterfall", "down"), ("waterfall", "up")])
    def test_dimmer_direction_survives(self, qapp, effect_type, direction):
        """Repopulating the direction combo selected index 0, so an
        untouched OK turned a fade "out" into "in" and a waterfall "up"
        into "down" (review fix)."""
        block = DimmerBlock(start_time=0.0, end_time=4.0,
                            effect_type=effect_type, direction=direction)
        dialog = DimmerBlockDialog(block)
        try:
            assert dialog.direction_combo.currentText() == direction
            dialog.accept()
            assert block.direction == direction
            assert dialog.applied_change is None
        finally:
            dialog.deleteLater()

    def test_dimmer_direction_switch_offers_the_new_set(self, qapp):
        block = DimmerBlock(start_time=0.0, end_time=4.0,
                            effect_type="fade", direction="out")
        dialog = DimmerBlockDialog(block)
        try:
            dialog.effect_type_combo.setCurrentText("waterfall")
            items = [dialog.direction_combo.itemText(i)
                     for i in range(dialog.direction_combo.count())]
            assert items == ["down", "up"]
            assert dialog.direction_combo.currentText() == "down"
        finally:
            dialog.deleteLater()

    def test_an_edited_field_still_takes_the_spin_box_value(self, qapp):
        block = DimmerBlock(start_time=0.0, end_time=4.0, intensity=173.4)
        dialog = DimmerBlockDialog(block)
        try:
            dialog.intensity_spinbox.setValue(90)
            dialog.accept()
            assert block.intensity == 90.0
        finally:
            dialog.deleteLater()
