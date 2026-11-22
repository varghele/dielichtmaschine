"""v1.7 stage 4: Fade in / Fade out in the dimmer and colour block
dialogs (docs/timeline-ramps-plan.md D7). Constructed offscreen and
accepted through accept() (never exec(), qt-gotchas #7)."""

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
        import timeline_ui.fade_fields as fade_fields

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
        monkeypatch.setattr(fade_fields, "TIMELINE_EDIT_LOCK", recorder)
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
