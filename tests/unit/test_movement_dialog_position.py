# tests/unit/test_movement_dialog_position.py
"""The movement block editor's manual position fields
(timeline_ui/movement_block_dialog.py).

The dialog used to carry a "Fine Adjustment" group (Pan Fine / Tilt
Fine) that wrote MovementBlock.pan_fine / tilt_fine, which no output
path ever read. Since Stage 4 of docs/yoke-export-parity-plan.md a
movement writes its pan/tilt at 16 bits where the mode has fine
channels, so the fraction of the Pan / Tilt fields IS the fine
adjustment. The dead group is gone, the fields carry two decimals, and
the slider (whole bytes) no longer wipes a typed fraction.

The model fields stay for file round-trips: an accept never touches
them."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QGroupBox

from config.models import MovementBlock


def _dialog(block):
    from timeline_ui.movement_block_dialog import MovementBlockDialog
    return MovementBlockDialog(block)


class TestNoDeadFineFields:
    def test_no_fine_adjustment_group(self, qapp):
        dialog = _dialog(MovementBlock(0.0, 4.0))
        titles = {g.title() for g in dialog.findChildren(QGroupBox)}
        assert "Fine Adjustment" not in titles
        assert not hasattr(dialog, "pan_fine_spinbox")
        assert not hasattr(dialog, "tilt_fine_spinbox")
        dialog.deleteLater()

    def test_accept_keeps_the_stored_fine_fields(self, qapp):
        block = MovementBlock(0.0, 4.0, pan_fine=12.0, tilt_fine=34.0)
        dialog = _dialog(block)
        assert "pan_fine" not in dialog.pending_values()
        dialog.pan_spinbox.setValue(140.0)
        dialog.accept()
        assert (block.pan_fine, block.tilt_fine) == (12.0, 34.0)
        assert block.pan == 140.0


class TestFractionalPosition:
    def test_fields_carry_two_decimals(self, qapp):
        dialog = _dialog(MovementBlock(0.0, 4.0))
        assert dialog.pan_spinbox.decimals() == 2
        assert dialog.tilt_spinbox.decimals() == 2
        dialog.deleteLater()

    def test_a_typed_fraction_survives_the_slider_sync(self, qapp):
        """Setting 150.75 moves the slider to 150; the slider's echo
        must not truncate the spin box back to 150."""
        block = MovementBlock(0.0, 4.0, pan=100.0, tilt=100.0)
        dialog = _dialog(block)
        dialog.pan_spinbox.setValue(150.75)
        dialog.tilt_spinbox.setValue(40.25)
        assert dialog.pan_slider.value() == 150
        assert dialog.pan_spinbox.value() == 150.75
        assert dialog.tilt_spinbox.value() == 40.25
        dialog.accept()
        assert (block.pan, block.tilt) == (150.75, 40.25)

    def test_a_slider_move_sets_the_whole_byte(self, qapp):
        dialog = _dialog(MovementBlock(0.0, 4.0, pan=100.25, tilt=100.0))
        dialog.pan_slider.setValue(200)
        assert dialog.pan_spinbox.value() == 200.0
        dialog.deleteLater()

    def test_a_fraction_moves_the_preview(self, qapp):
        dialog = _dialog(MovementBlock(0.0, 4.0, pan=100.0, tilt=100.0))
        seen = []
        dialog.pan_tilt_widget.set_position = \
            lambda pan, tilt: seen.append((pan, tilt))
        dialog.pan_spinbox.setValue(100.5)
        assert seen and seen[-1] == (100.5, 100.0)
        dialog.deleteLater()

    def test_an_untouched_accept_keeps_the_exact_value(self, qapp):
        block = MovementBlock(0.0, 4.0, pan=127.123, tilt=63.987)
        dialog = _dialog(block)
        dialog.accept()
        assert (block.pan, block.tilt) == (127.123, 63.987)
