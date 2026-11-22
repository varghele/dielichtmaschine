# timeline_ui/undo_commands.py
"""Undo/redo commands for timeline operations."""

from PyQt6.QtCore import QCoreApplication
from PyQt6.QtGui import QUndoCommand
from config.models import LightBlock
from utils.timeline_edit_lock import TIMELINE_EDIT_LOCK
from typing import List, TYPE_CHECKING

if TYPE_CHECKING:
    from timeline_ui.light_lane_widget import LightLaneWidget


def _index_of(blocks, block) -> int:
    """Index of ``block`` in ``blocks`` by IDENTITY, -1 when absent.

    Blocks are dataclasses, so ``in`` and ``list.remove`` compare by
    value: two pastes of one clipboard at one time are equal objects,
    and an equality lookup would take the wrong one out of the lane
    while the command drops the other one's widget."""
    for i, b in enumerate(blocks):
        if b is block:
            return i
    return -1


def _remove_identical(blocks, block) -> bool:
    """Remove ``block`` itself (not an equal one); True when it was there."""
    i = _index_of(blocks, block)
    if i < 0:
        return False
    del blocks[i]
    return True


def _add_block(lane_widget, block) -> None:
    """Put ``block`` back into the lane (under the edit lock, playback
    reads the list) and build its widget (outside the lock)."""
    with TIMELINE_EDIT_LOCK:
        added = _index_of(lane_widget.lane.light_blocks, block) < 0
        if added:
            lane_widget.lane.light_blocks.append(block)
    if added:
        lane_widget.create_light_block_widget(block)


def _remove_block(lane_widget, block) -> None:
    """Take ``block`` out of the lane (under the edit lock) and drop its
    widget (outside the lock)."""
    with TIMELINE_EDIT_LOCK:
        removed = _remove_identical(lane_widget.lane.light_blocks, block)
    if not removed:
        return
    for widget in list(lane_widget.light_block_widgets):
        if widget.block is block:
            lane_widget.light_block_widgets.remove(widget)
            widget.deleteLater()
            break


class InsertRiffCommand(QUndoCommand):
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
        super().__init__(description or QCoreApplication.translate(
            "UndoCommands", "Insert Riff"))
        self.lane_widget = lane_widget
        self.new_block = new_block
        self.removed_blocks = removed_blocks
        self._new_block_widget = None

    def redo(self):
        """Insert the riff block and remove overlapping blocks."""
        blocks = self.lane_widget.lane.light_blocks
        # The lane list changes under the edit lock (playback reads it);
        # the widgets are built and torn down outside it.
        with TIMELINE_EDIT_LOCK:
            removed = [b for b in self.removed_blocks
                       if _remove_identical(blocks, b)]
            added = _index_of(blocks, self.new_block) < 0
            if added:
                blocks.append(self.new_block)
        for block in removed:
            widget = self._find_widget_for_block(block)
            if widget:
                self.lane_widget.light_block_widgets.remove(widget)
                widget.deleteLater()
        if added:
            self.lane_widget.create_light_block_widget(self.new_block)
            # Store reference to the widget for undo
            self._new_block_widget = self._find_widget_for_block(self.new_block)

    def undo(self):
        """Remove the riff block and restore overlapping blocks."""
        blocks = self.lane_widget.lane.light_blocks
        with TIMELINE_EDIT_LOCK:
            removed = _remove_identical(blocks, self.new_block)
            restored = [b for b in self.removed_blocks
                        if _index_of(blocks, b) < 0]
            blocks.extend(restored)
        if removed:
            widget = self._find_widget_for_block(self.new_block)
            if widget:
                self.lane_widget.light_block_widgets.remove(widget)
                widget.deleteLater()
        for block in restored:
            self.lane_widget.create_light_block_widget(block)

    def _find_widget_for_block(self, block: LightBlock):
        """Find the widget for a given block."""
        for widget in self.lane_widget.light_block_widgets:
            if widget.block is block:
                return widget
        return None


class DeleteBlockCommand(QUndoCommand):
    """Command to delete a LightBlock."""

    def __init__(self, lane_widget: 'LightLaneWidget', block: LightBlock,
                 description: str = None):
        """Create delete block command.

        Args:
            lane_widget: The LightLaneWidget containing the block
            block: The block to delete
            description: Optional description for undo stack
        """
        super().__init__(description or QCoreApplication.translate(
            "UndoCommands", "Delete Block"))
        self.lane_widget = lane_widget
        self.block = block

    def redo(self):
        """Delete the block."""
        _remove_block(self.lane_widget, self.block)

    def undo(self):
        """Restore the block."""
        _add_block(self.lane_widget, self.block)

    def _find_widget_for_block(self, block: LightBlock):
        """Find the widget for a given block."""
        for widget in self.lane_widget.light_block_widgets:
            if widget.block is block:
                return widget
        return None


class MoveBlockCommand(QUndoCommand):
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
        super().__init__(description or QCoreApplication.translate(
            "UndoCommands", "Move Block"))
        self.lane_widget = lane_widget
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
        for widget in self.lane_widget.light_block_widgets:
            if widget.block is self.block:
                widget.update_position()
                break


class EnvelopeEditCommand(QUndoCommand):
    """An envelope-edge trim or stretch (utils/envelope_edit): restores
    whole EnvelopeState snapshots, so a trim's dropped sublane blocks come
    back as the same objects on undo. Pushed already applied (the drag
    changed the block live), so the push-time redo is skipped."""

    def __init__(self, lane_widget: 'LightLaneWidget', block: LightBlock,
                 before, after, description: str = None):
        super().__init__(description or QCoreApplication.translate(
            "UndoCommands", "Trim Block"))
        self.lane_widget = lane_widget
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
        for widget in self.lane_widget.light_block_widgets:
            if widget.block is self.block:
                widget.update_position()
                widget.update()
                break


class ResizeBlockCommand(QUndoCommand):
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
        super().__init__(description or QCoreApplication.translate(
            "UndoCommands", "Resize Block"))
        self.lane_widget = lane_widget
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
        for widget in self.lane_widget.light_block_widgets:
            if widget.block is self.block:
                widget.update_position()
                break


class AddLaneCommand(QUndoCommand):
    """Command for adding a whole lane to the Shows tab timeline.

    Built AFTER the lane was created and its widget added (the first
    redo is a no-op); undo/redo then remove/re-add the SAME runtime
    lane object through the tab's helpers, so block identities (and
    every block widget's ``.block`` reference) survive round trips.
    """

    def __init__(self, shows_tab, lane, description: str = None):
        super().__init__(description or QCoreApplication.translate(
            "UndoCommands", "Add Lane"))
        self.shows_tab = shows_tab
        self.lane = lane
        self._skip_first_redo = True

    def redo(self):
        if self._skip_first_redo:
            self._skip_first_redo = False
            return
        self.shows_tab._add_lane_widget(self.lane)

    def undo(self):
        for widget in list(self.shows_tab.lane_widgets):
            if widget.lane is self.lane:
                self.shows_tab._remove_lane_widget(widget)
                break


class RemoveLaneCommand(QUndoCommand):
    """Command for removing a lane.

    Undo re-adds the SAME runtime lane object (its widget is rebuilt
    from lane.light_blocks by the LightLaneWidget constructor, so every
    block survives). The restored lane appears at the BOTTOM of the
    timeline - the grid only appends rows; index-preserving restore is
    a future nicety.
    """

    def __init__(self, shows_tab, lane_widget, description: str = None):
        super().__init__(description or QCoreApplication.translate(
            "UndoCommands", "Remove Lane"))
        self.shows_tab = shows_tab
        self.lane = lane_widget.lane

    def redo(self):
        for widget in list(self.shows_tab.lane_widgets):
            if widget.lane is self.lane:
                self.shows_tab._remove_lane_widget(widget)
                break

    def undo(self):
        self.shows_tab._add_lane_widget(self.lane)


class AddBlockCommand(QUndoCommand):
    """Command to add a new LightBlock."""

    def __init__(self, lane_widget: 'LightLaneWidget', block: LightBlock,
                 description: str = None):
        """Create add block command.

        Args:
            lane_widget: The LightLaneWidget where the block is added
            block: The new block
            description: Optional description
        """
        super().__init__(description or QCoreApplication.translate(
            "UndoCommands", "Add Block"))
        self.lane_widget = lane_widget
        self.block = block

    def redo(self):
        """Add the block."""
        _add_block(self.lane_widget, self.block)

    def undo(self):
        """Remove the block."""
        _remove_block(self.lane_widget, self.block)

    def _find_widget_for_block(self, block: LightBlock):
        """Find the widget for a given block."""
        for widget in self.lane_widget.light_block_widgets:
            if widget.block is block:
                return widget
        return None


class SublaneEditCommand(QUndoCommand):
    """One completed sublane edit on the Shows tab (v1.7 stage 4): a
    sublane block move or edge resize, a fade handle drag, an intensity
    drag, an accepted block dialog (every field it changed), the
    Crossfade / Hard cut menu, and the crossfade flags an edit sets
    automatically.

    Carries utils.sublane_edit.SublaneChange entries (the fields of the
    blocks the edit touched, before and after), so the auto-set flag
    undoes with the drag that set it. Pushed already applied (the drag
    changed the blocks live), so the push-time redo is skipped.
    """

    def __init__(self, lane_widget: 'LightLaneWidget', changes,
                 description: str = None):
        super().__init__(description or QCoreApplication.translate(
            "UndoCommands", "Edit Sublane Block"))
        self.lane_widget = lane_widget
        self.changes = list(changes)
        self._skip_first_redo = True

    def redo(self):
        if self._skip_first_redo:
            self._skip_first_redo = False
            return
        self._apply("after")

    def undo(self):
        self._apply("before")

    def _apply(self, which: str):
        from utils.sublane_edit import apply_changes
        with TIMELINE_EDIT_LOCK:
            apply_changes(self.changes, which)
        for widget in getattr(self.lane_widget, "light_block_widgets", []):
            widget.update_position()
            widget.update()


class AddSublaneBlockCommand(QUndoCommand):
    """A sublane block drawn into an effect (drag-to-create on the Shows
    tab): its list membership, the envelope bounds the creation changed
    and the crossfade flags it set (utils.sublane_edit.SublaneChange
    entries) in ONE step. Pushed already applied (the block is in its
    list), so the push-time redo is skipped; undo takes the SAME block
    object out, redo puts it back."""

    def __init__(self, lane_widget: 'LightLaneWidget', envelope: LightBlock,
                 attr: str, block, bounds_before, bounds_after, flags=(),
                 description: str = None):
        super().__init__(description or QCoreApplication.translate(
            "UndoCommands", "Add Sublane Block"))
        self.lane_widget = lane_widget
        self.envelope = envelope
        self.attr = attr
        self.block = block
        self.bounds_before = tuple(bounds_before)
        self.bounds_after = tuple(bounds_after)
        self.flags = list(flags)
        self._skip_first_redo = True

    def redo(self):
        if self._skip_first_redo:
            self._skip_first_redo = False
            return
        from utils.sublane_edit import apply_changes
        with TIMELINE_EDIT_LOCK:
            blocks = getattr(self.envelope, self.attr)
            if not any(b is self.block for b in blocks):
                blocks.append(self.block)
            self.envelope.start_time, self.envelope.end_time = self.bounds_after
            apply_changes(self.flags, "after")
        self._refresh()

    def undo(self):
        from utils.sublane_edit import apply_changes
        with TIMELINE_EDIT_LOCK:
            apply_changes(self.flags, "before")
            setattr(self.envelope, self.attr,
                    [b for b in getattr(self.envelope, self.attr)
                     if b is not self.block])
            self.envelope.start_time, self.envelope.end_time = self.bounds_before
        self._refresh()

    def _refresh(self):
        for widget in getattr(self.lane_widget, "light_block_widgets", []):
            if (getattr(widget, "selected_sublane_block", None) is self.block
                    and not any(b is self.block for b in
                                getattr(self.envelope, self.attr))):
                widget.selected_sublane_block = None
                widget.selected_sublane_type = None
            widget.update_position()
            widget.update()
