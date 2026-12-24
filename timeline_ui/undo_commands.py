# timeline_ui/undo_commands.py
"""Undo/redo commands for timeline operations."""

from PyQt6.QtCore import QCoreApplication
from PyQt6.QtGui import QUndoCommand
from config.models import LightBlock
from utils.timeline_edit_lock import TIMELINE_EDIT_LOCK
from types import SimpleNamespace
from typing import List, TYPE_CHECKING

if TYPE_CHECKING:
    from timeline_ui.light_lane_widget import LightLaneWidget


class _FieldView:
    """Attribute access to the stored fields of a sublane edit."""

    def __init__(self, fields: dict):
        self.__dict__ = fields


def light_blocks_in_history(undo_stack):
    """Every light block undo or redo could bring back, and the envelope
    states that hold movements trimmed off a block."""
    def walk(command):
        yield from getattr(command, "removed_blocks", ())
        if isinstance(command, AddSublaneBlockCommand):
            # Its block is a sublane block; undone, it is in no envelope.
            if command.attr == "movement_blocks":
                yield SimpleNamespace(movement_blocks=[command.block])
        else:
            for attribute in ("block", "new_block", "before", "after"):
                block = getattr(command, attribute, None)
                if block is not None:
                    yield block
        for change in getattr(command, "changes", ()):
            # A dialog edit keeps the target as a field value.
            yield SimpleNamespace(movement_blocks=[
                _FieldView(fields) for fields in (change.before, change.after)
                if "target_spot_name" in fields])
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

    def _swap_blocks(self, remove=(), add=()):
        """Take blocks off the lane and put others on it, where that is
        not already so. The list changes in one go under the edit lock
        (playback reads it), the widgets follow outside it."""
        blocks = self.lane.light_blocks
        removed, added = [], []
        with TIMELINE_EDIT_LOCK.of(self.lane):
            for block in remove:
                for i, candidate in enumerate(blocks):
                    if candidate is block:
                        del blocks[i]
                        removed.append(block)
                        break
            for block in add:
                if not any(b is block for b in blocks):
                    blocks.append(block)
                    added.append(block)
        lane_widget = self._lane_widget()
        if lane_widget is None:
            return
        for block in removed:
            widget = self._block_widget(block)
            if widget is not None:
                lane_widget.light_block_widgets.remove(widget)
                widget.deleteLater()
        for block in added:
            lane_widget.create_light_block_widget(block)

    def _add_block(self, block: LightBlock):
        """Put the block on the lane, unless it is there."""
        self._swap_blocks(add=[block])

    def _remove_block(self, block: LightBlock):
        """Take the block off the lane, if it is there."""
        self._swap_blocks(remove=[block])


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
        self._swap_blocks(self.removed_blocks, [self.new_block])

    def undo(self):
        """Remove the riff block and restore overlapping blocks."""
        self._swap_blocks([self.new_block], self.removed_blocks)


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
        with TIMELINE_EDIT_LOCK.of(self.lane):
            self.block.start_time = self.new_start
            self.block.end_time = self.new_end
            self._update_sublane_times(self.old_start, self.new_start)
        self._update_block_widget()

    def undo(self):
        """Revert the move."""
        with TIMELINE_EDIT_LOCK.of(self.lane):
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
        with TIMELINE_EDIT_LOCK.of(self.lane):
            self.after.restore(self.block)
        self._update_block_widget()

    def undo(self):
        with TIMELINE_EDIT_LOCK.of(self.lane):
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
        with TIMELINE_EDIT_LOCK.of(self.lane):
            self.block.start_time = self.new_start
            self.block.end_time = self.new_end
        self._update_block_widget()

    def undo(self):
        """Revert the resize."""
        with TIMELINE_EDIT_LOCK.of(self.lane):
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
                             "UndoCommands", "Delete lane"))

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


class SublaneEditCommand(_BlockCommand):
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
        super().__init__(lane_widget, description or QCoreApplication.translate(
            "UndoCommands", "Edit Sublane Block"))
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
        with TIMELINE_EDIT_LOCK.of(self.lane):
            apply_changes(self.changes, which)
        for widget in getattr(self._lane_widget(), "light_block_widgets", []):
            widget.update_position()
            widget.update()


class AddSublaneBlockCommand(_BlockCommand):
    """A sublane block drawn into an effect (drag-to-create on the Shows
    tab): its list membership, the envelope bounds the creation changed
    and the crossfade flags it set (utils.sublane_edit.SublaneChange
    entries) in ONE step. Pushed already applied (the block is in its
    list), so the push-time redo is skipped; undo takes the SAME block
    object out, redo puts it back."""

    def __init__(self, lane_widget: 'LightLaneWidget', envelope: LightBlock,
                 attr: str, block, bounds_before, bounds_after, flags=(),
                 description: str = None):
        super().__init__(lane_widget, description or QCoreApplication.translate(
            "UndoCommands", "Add Sublane Block"))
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
        with TIMELINE_EDIT_LOCK.of(self.lane):
            blocks = getattr(self.envelope, self.attr)
            if not any(b is self.block for b in blocks):
                blocks.append(self.block)
            self.envelope.start_time, self.envelope.end_time = self.bounds_after
            apply_changes(self.flags, "after")
        self._refresh()

    def undo(self):
        from utils.sublane_edit import apply_changes
        with TIMELINE_EDIT_LOCK.of(self.lane):
            apply_changes(self.flags, "before")
            setattr(self.envelope, self.attr,
                    [b for b in getattr(self.envelope, self.attr)
                     if b is not self.block])
            self.envelope.start_time, self.envelope.end_time = self.bounds_before
        self._refresh()

    def _refresh(self):
        for widget in getattr(self._lane_widget(), "light_block_widgets", []):
            if (getattr(widget, "selected_sublane_block", None) is self.block
                    and not any(b is self.block for b in
                                getattr(self.envelope, self.attr))):
                widget.selected_sublane_block = None
                widget.selected_sublane_type = None
            widget.update_position()
            widget.update()
