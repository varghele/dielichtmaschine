"""Renaming a stage mark also reaches the movement blocks that only an
undo step still holds: undo must not bring the old name back."""

from types import SimpleNamespace

import pytest
from PyQt6.QtGui import QUndoStack

from config.models import LightBlock, LightLane, MovementBlock
from timeline_ui.undo_commands import (
    AddSublaneBlockCommand, SublaneEditCommand, light_blocks_in_history,
)
from utils.sublane_edit import SublaneChange


@pytest.fixture
def lane_widget(qapp):
    envelope = LightBlock(start_time=0.0, end_time=4.0, effect_name="")
    return SimpleNamespace(lane=LightLane(name="L", fixture_targets=[],
                                          light_blocks=[envelope]),
                           light_block_widgets=[])


def _move(spot):
    return MovementBlock(start_time=0.0, end_time=4.0, target_spot_name=spot)


def _rename(stack, old, new):
    for envelope in light_blocks_in_history(stack):
        for block in envelope.movement_blocks:
            if block.target_spot_name == old:
                block.target_spot_name = new


def test_a_drawn_block_that_was_undone(lane_widget):
    envelope, block = lane_widget.lane.light_blocks[0], _move("Old")
    envelope.movement_blocks.append(block)
    stack = QUndoStack()
    stack.push(AddSublaneBlockCommand(lane_widget, envelope,
                                      "movement_blocks", block,
                                      (0.0, 4.0), (0.0, 4.0)))
    stack.undo()
    assert not envelope.movement_blocks
    _rename(stack, "Old", "New")
    stack.redo()
    assert [b.target_spot_name for b in envelope.movement_blocks] == ["New"]


def test_the_target_a_dialog_edit_replaced(lane_widget):
    envelope, block = lane_widget.lane.light_blocks[0], _move("Other")
    envelope.movement_blocks.append(block)
    stack = QUndoStack()
    stack.push(SublaneEditCommand(lane_widget, [SublaneChange(
        block, envelope, {"target_spot_name": "Old"},
        {"target_spot_name": "Other"})]))
    _rename(stack, "Old", "New")
    stack.undo()
    assert block.target_spot_name == "New"
