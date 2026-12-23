# timeline_ui/undo_commands.py
"""Undo/redo commands for timeline operations."""

from PyQt6.QtCore import QCoreApplication
from PyQt6.QtGui import QUndoCommand
from config.models import LightBlock
from utils.timeline_edit_lock import TIMELINE_EDIT_LOCK
from typing import List, TYPE_CHECKING

if TYPE_CHECKING:
    from timeline_ui.light_lane_widget import LightLaneWidget


def light_blocks_in_history(undo_stack):
    """Every light block undo or redo could bring back, and the envelope
    states that hold movements trimmed off a block."""
    def walk(command):
        yield from getattr(command, "removed_blocks", ())
        for attribute in ("block", "new_block", "before", "after"):
            block = getattr(command, attribute, None)
            if block is not None:
                yield block
        yield from getattr(getattr(command, "lane", None),
                           "light_blocks", ())
        for i in range(command.childCount()):
            yield from walk(command.child(i))
    for i in range(undo_stack.count()):
        yield from walk(undo_stack.command(i))


class _BlockCommand(QUndoCommand):
    """Base of the commands that edit blocks on one lane.

    Holds the runtime LANE, not its widget: removing and restoring a lane
    builds a new widget around the same lane, and the old one is deleted.
    The current widget is looked up on the Shows tab when undo or redo
    runs. A lane widget outside a Shows tab has no such list and is kept."""

    def __init__(self, lane_widget: 'LightLaneWidget', text: str):
        super().__init__(text)
        self.lane = getattr(lane_widget, "lane", None)
        find_tab = getattr(lane_widget, "_get_shows_tab", None)
        self._shows_tab = find_tab() if find_tab is not None else None
        self._standalone = lane_widget if self._shows_tab is None else None

    def _lane_widget(self):
        """The widget showing the lane now, or None."""
        if self._shows_tab is None:
            return self._standalone
        for widget in self._shows_tab.lane_widgets:
            if widget.lane is self.lane:
                return widget
        return None

    def _block_widget(self, block: LightBlock):
        """The widget showing the block now, or None."""
        lane_widget = self._lane_widget()
        if lane_widget is not None:
            for widget in lane_widget.light_block_widgets:
                if widget.block is block:
                    return widget
        return None

    # Blocks are compared by identity: a pasted copy equals its original.

    def _add_block(self, block: LightBlock):
        """Put the block on the lane, unless it is there."""
        if any(b is block for b in self.lane.light_blocks):
            return
        self.lane.light_blocks.append(block)
        lane_widget = self._lane_widget()
        if lane_widget is not None:
            lane_widget.create_light_block_widget(block)

    def _remove_block(self, block: LightBlock):
        """Take the block off the lane, if it is there."""
        for i, candidate in enumerate(self.lane.light_blocks):
            if candidate is block:
                break
        else:
            return
        widget = self._block_widget(block)
        if widget is not None:
            self._lane_widget().light_block_widgets.remove(widget)
            widget.deleteLater()
        del self.lane.light_blocks[i]


class InsertRiffCommand(_BlockCommand):
    """Command to insert a riff as a LightBlock, removing overlapping blocks."""

    def __init__(self, lane_widget: 'LightLaneWidget', new_block: LightBlock,
                 removed_blocks: List[LightBlock], description: str = None):
        """Create insert riff command.

        Args:
            lane_widget: The LightLaneWidget where the riff is inserted
            new_block: The new LightBlock created from the riff
            removed_blocks: List of blocks that were removed due to overlap
            description: Optional description for undo stack
        """
        super().__init__(lane_widget, description or QCoreApplication.translate(
            "UndoCommands", "Insert Riff"))
        self.new_block = new_block
        self.removed_blocks = removed_blocks

    def redo(self):
        """Insert the riff block and remove overlapping blocks."""
        for block in self.removed_blocks:
            self._remove_block(block)
        self._add_block(self.new_block)

    def undo(self):
        """Remove the riff block and restore overlapping blocks."""
        self._remove_block(self.new_block)
        for block in self.removed_blocks:
            self._add_block(block)


class DeleteBlockCommand(_BlockCommand):
    """Command to delete a LightBlock."""

    def __init__(self, lane_widget: 'LightLaneWidget', block: LightBlock,
                 description: str = None):
        """Create delete block command.

        Args:
            lane_widget: The LightLaneWidget containing the block
            block: The block to delete
            description: Optional description for undo stack
        """
        super().__init__(lane_widget, description or QCoreApplication.translate(
            "UndoCommands", "Delete Block"))
        self.block = block

    def redo(self):
        """Delete the block."""
        self._remove_block(self.block)

    def undo(self):
        """Restore the block."""
        self._add_block(self.block)


class MoveBlockCommand(_BlockCommand):
    """Command to move a LightBlock to a new position.

    Pass ``already_applied=True`` when the move has ALREADY happened
    (the live drag mutated the block per pixel and the command is
    pushed on mouse release): QUndoStack.push() calls redo()
    immediately, and re-applying would shift the sublane blocks a
    second time.
    """

    def __init__(self, lane_widget: 'LightLaneWidget', block: LightBlock,
                 old_start: float, old_end: float,
                 new_start: float, new_end: float,
                 description: str = None, already_applied: bool = False):
        """Create move block command.

        Args:
            lane_widget: The LightLaneWidget containing the block
            block: The block being moved
            old_start: Original start time
            old_end: Original end time
            new_start: New start time
            new_end: New end time
            description: Optional description
            already_applied: The first redo() is a no-op (see class doc)
        """
        super().__init__(lane_widget, description or QCoreApplication.translate(
            "UndoCommands", "Move Block"))
        self.block = block
        self.old_start = old_start
        self.old_end = old_end
        self.new_start = new_start
        self.new_end = new_end
        self._skip_first_redo = already_applied

    def redo(self):
        """Apply the move."""
        if self._skip_first_redo:
            self._skip_first_redo = False
            return
        with TIMELINE_EDIT_LOCK:
            self.block.start_time = self.new_start
            self.block.end_time = self.new_end
            self._update_sublane_times(self.old_start, self.new_start)
        self._update_block_widget()

    def undo(self):
        """Revert the move."""
        with TIMELINE_EDIT_LOCK:
            self.block.start_time = self.old_start
            self.block.end_time = self.old_end
            self._update_sublane_times(self.new_start, self.old_start)
        self._update_block_widget()

    def _update_sublane_times(self, old_start: float, new_start: float):
        """Update sublane block times based on offset."""
        offset = new_start - old_start

        for sub_block in self.block.dimmer_blocks:
            sub_block.start_time += offset
            sub_block.end_time += offset

        for sub_block in self.block.colour_blocks:
            sub_block.start_time += offset
            sub_block.end_time += offset

        for sub_block in self.block.movement_blocks:
            sub_block.start_time += offset
            sub_block.end_time += offset

        for sub_block in self.block.special_blocks:
            sub_block.start_time += offset
            sub_block.end_time += offset

    def _update_block_widget(self):
        """Update the block widget's position."""
        widget = self._block_widget(self.block)
        if widget is not None:
            widget.update_position()


class EnvelopeEditCommand(_BlockCommand):
    """An envelope-edge trim or stretch (utils/envelope_edit): restores
    whole EnvelopeState snapshots, so a trim's dropped sublane blocks come
    back as the same objects on undo. Pushed already applied (the drag
    changed the block live), so the push-time redo is skipped."""

    def __init__(self, lane_widget: 'LightLaneWidget', block: LightBlock,
                 before, after, description: str = None):
        super().__init__(lane_widget, description or QCoreApplication.translate(
            "UndoCommands", "Trim Block"))
        self.block = block
        self.before = before
        self.after = after
        self._skip_first_redo = True

    def redo(self):
        if self._skip_first_redo:
            self._skip_first_redo = False
            return
        with TIMELINE_EDIT_LOCK:
            self.after.restore(self.block)
        self._update_block_widget()

    def undo(self):
        with TIMELINE_EDIT_LOCK:
            self.before.restore(self.block)
        self._update_block_widget()

    def _update_block_widget(self):
        widget = self._block_widget(self.block)
        if widget is not None:
            widget.update_position()
            widget.update()


class ResizeBlockCommand(_BlockCommand):
    """Command to resize a LightBlock."""

    def __init__(self, lane_widget: 'LightLaneWidget', block: LightBlock,
                 old_start: float, old_end: float,
                 new_start: float, new_end: float,
                 description: str = None):
        """Create resize block command.

        Args:
            lane_widget: The LightLaneWidget containing the block
            block: The block being resized
            old_start: Original start time
            old_end: Original end time
            new_start: New start time
            new_end: New end time
            description: Optional description
        """
        super().__init__(lane_widget, description or QCoreApplication.translate(
            "UndoCommands", "Resize Block"))
        self.block = block
        self.old_start = old_start
        self.old_end = old_end
        self.new_start = new_start
        self.new_end = new_end

    def redo(self):
        """Apply the resize."""
        with TIMELINE_EDIT_LOCK:
            self.block.start_time = self.new_start
            self.block.end_time = self.new_end
        self._update_block_widget()

    def undo(self):
        """Revert the resize."""
        with TIMELINE_EDIT_LOCK:
            self.block.start_time = self.old_start
            self.block.end_time = self.old_end
        self._update_block_widget()

    def _update_block_widget(self):
        """Update the block widget's size."""
        widget = self._block_widget(self.block)
        if widget is not None:
            widget.update_position()


class _LaneCommand(QUndoCommand):
    """Base of the commands that add or remove a whole lane.

    Works on the SAME runtime lane object through the tab's helpers (its
    widget is rebuilt from lane.light_blocks), so block identities
    survive round trips. A removal remembers the lane's row: which lane
    wins on a shared channel follows from the lane order."""

    def __init__(self, shows_tab, lane, text: str):
        super().__init__(text)
        self.shows_tab = shows_tab
        self.lane = lane
        self._index = None

    def _remove(self):
        for index, widget in enumerate(self.shows_tab.lane_widgets):
            if widget.lane is self.lane:
                self._index = index
                self.shows_tab._remove_lane_widget(widget)
                break

    def _restore(self):
        self.shows_tab._add_lane_widget(self.lane, self._index)


class AddLaneCommand(_LaneCommand):
    """Command for adding a whole lane to the Shows tab timeline.

    Built AFTER the lane was created and its widget added (the first
    redo is a no-op)."""

    def __init__(self, shows_tab, lane, description: str = None):
        super().__init__(shows_tab, lane,
                         description or QCoreApplication.translate(
                             "UndoCommands", "Add Lane"))
        self._skip_first_redo = True

    def redo(self):
        if self._skip_first_redo:
            self._skip_first_redo = False
            return
        self._restore()

    def undo(self):
        self._remove()


class RemoveLaneCommand(_LaneCommand):
    """Command for removing a lane."""

    def __init__(self, shows_tab, lane_widget, description: str = None):
        super().__init__(shows_tab, lane_widget.lane,
                         description or QCoreApplication.translate(
                             "UndoCommands", "Remove Lane"))

    def redo(self):
        self._remove()

    def undo(self):
        self._restore()


class AddBlockCommand(_BlockCommand):
    """Command to add a new LightBlock."""

    def __init__(self, lane_widget: 'LightLaneWidget', block: LightBlock,
                 description: str = None):
        """Create add block command.

        Args:
            lane_widget: The LightLaneWidget where the block is added
            block: The new block
            description: Optional description
        """
        super().__init__(lane_widget, description or QCoreApplication.translate(
            "UndoCommands", "Add Block"))
        self.block = block

    def redo(self):
        """Add the block."""
        self._add_block(self.block)

    def undo(self):
        """Remove the block."""
        self._remove_block(self.block)
