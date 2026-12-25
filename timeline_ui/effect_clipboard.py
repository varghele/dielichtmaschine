# timeline_ui/effect_clipboard.py
# Clipboard storage for copied light effects

from typing import Optional, Dict, List, TYPE_CHECKING
import copy

if TYPE_CHECKING:
    from .light_block_widget import LightBlockWidget

# Module-level clipboard storage
_clipboard_data: Optional[Dict] = None

# Where the single copied effect came from (see _lane_reference)
_clipboard_lane: Optional[Dict] = None

# Multi-block clipboard storage
_multi_clipboard_data: List[Dict] = []


def _lane_reference(lane_widget) -> Dict:
    """Which lane an effect was copied from. The lane itself, because names
    repeat; its name and its place among the lanes of that name find the
    counterpart once the song was reloaded or another one is open."""
    lane = getattr(lane_widget, "lane", None)
    name = lane.name if lane is not None else None
    find_tab = getattr(lane_widget, "_get_shows_tab", None)
    tab = find_tab() if find_tab is not None else None
    namesakes = [w.lane for w in (tab.lane_widgets if tab else [])
                 if w.lane.name == name]
    place = next((i for i, other in enumerate(namesakes) if other is lane), 0)
    return {"lane": lane, "name": name, "place": place}


def _find_lane(reference: Optional[Dict], lane_widgets: List):
    """The widget of the referenced lane; the first one if it is gone."""
    if reference:
        for widget in lane_widgets:
            if widget.lane is reference["lane"]:
                return widget
        namesakes = [w for w in lane_widgets
                     if w.lane.name and w.lane.name == reference["name"]]
        if namesakes:
            return namesakes[min(reference["place"], len(namesakes) - 1)]
    return lane_widgets[0] if lane_widgets else None


def copy_effect(light_block, lane_widget=None) -> None:
    """Copy a LightBlock to the clipboard.

    Creates a deep copy of the block data (as dictionary) so modifications
    to the original don't affect the clipboard.

    Args:
        light_block: LightBlock instance to copy
        lane_widget: The LightLaneWidget it is on
    """
    global _clipboard_data, _clipboard_lane, _multi_clipboard_data
    _clipboard_data = light_block.to_dict()
    _clipboard_lane = _lane_reference(lane_widget)
    _multi_clipboard_data = []  # Clear multi-clipboard when single copy


def has_clipboard_data() -> bool:
    """Check if there's data in the clipboard (single or multi)."""
    return _clipboard_data is not None or len(_multi_clipboard_data) > 0


def has_multi_clipboard_data() -> bool:
    """Check if there's multi-block data in the clipboard."""
    return len(_multi_clipboard_data) > 0


def clipboard_lane_widget(lane_widgets: List):
    """The lane a single copied effect goes back to: the one it came from."""
    return _find_lane(_clipboard_lane, lane_widgets)


def copied_from_one_lane() -> bool:
    """Whether all effects of the multi-block clipboard shared a lane."""
    return len({id(entry['lane']['lane'])
                for entry in _multi_clipboard_data}) == 1


def paste_effect(target_start_time: float):
    """Paste the clipboard data at a new time position.

    Creates a new LightBlock from the clipboard data, adjusting times
    to start at the target position.

    Args:
        target_start_time: Start time for the pasted effect

    Returns:
        New LightBlock instance, or None if clipboard is empty
    """
    global _clipboard_data

    if _clipboard_data is None:
        return None

    from config.models import LightBlock

    # Calculate time offset
    original_start = _clipboard_data.get("start_time", 0.0)
    time_offset = target_start_time - original_start

    # Create a copy of the clipboard data with adjusted times
    adjusted_data = _adjust_times(copy.deepcopy(_clipboard_data), time_offset)

    # Create new LightBlock from adjusted data
    return LightBlock.from_dict(adjusted_data)


def _adjust_times(data: Dict, offset: float) -> Dict:
    """Adjust all times in the block data by the given offset.

    Args:
        data: Block data dictionary
        offset: Time offset to add

    Returns:
        Adjusted data dictionary
    """
    # Adjust envelope times
    data["start_time"] = data.get("start_time", 0.0) + offset
    data["end_time"] = data.get("end_time", 0.0) + offset

    # Adjust sublane block times
    for key in ["dimmer_blocks", "colour_blocks", "movement_blocks", "special_blocks"]:
        if key in data and data[key]:
            for block in data[key]:
                block["start_time"] = block.get("start_time", 0.0) + offset
                block["end_time"] = block.get("end_time", 0.0) + offset

    return data


def copied_movements() -> List[Dict]:
    """The movements on the clipboard, as they are kept there."""
    copied = [entry['block_data'] for entry in _multi_clipboard_data]
    if _clipboard_data is not None:
        copied.append(_clipboard_data)
    return [block for data in copied
            for block in data.get("movement_blocks") or []]


def retarget_spot(old_name: str, new_name: str) -> None:
    """Copied movements that aim at a renamed mark follow it."""
    for block in copied_movements():
        if block.get("target_spot_name") == old_name:
            block["target_spot_name"] = new_name


def clear_clipboard() -> None:
    """Clear the clipboard."""
    global _clipboard_data, _clipboard_lane, _multi_clipboard_data
    _clipboard_data = None
    _clipboard_lane = None
    _multi_clipboard_data = []


def copy_multiple_effects(block_widgets: List['LightBlockWidget']) -> None:
    """Copy multiple LightBlockWidgets to the clipboard.

    Stores blocks with their relative timing information so they can be
    pasted while preserving their relative positions.

    Args:
        block_widgets: List of LightBlockWidget instances to copy
    """
    global _clipboard_data, _clipboard_lane, _multi_clipboard_data

    if not block_widgets:
        return

    # Clear single clipboard
    _clipboard_data = None
    _clipboard_lane = None
    _multi_clipboard_data = []

    # Find the earliest start time to use as reference
    min_start_time = min(w.block.start_time for w in block_widgets)

    # Store each block's data along with its lane and relative offset
    for widget in block_widgets:
        block_data = widget.block.to_dict()

        # Store the relative offset from the earliest block
        relative_offset = widget.block.start_time - min_start_time

        entry = {
            'block_data': block_data,
            'relative_offset': relative_offset,
            'lane': _lane_reference(widget.lane_widget),
            'original_start': widget.block.start_time
        }
        _multi_clipboard_data.append(entry)


def paste_multiple_effects(target_time: float, lane_widgets: List) -> List:
    """Paste multiple effects at the target time.

    Pastes all copied blocks, preserving their relative timing, each on the
    lane it was copied from.

    Args:
        target_time: Base time to paste at (earliest block will start here)
        lane_widgets: List of LightLaneWidget instances to paste into

    Returns:
        List of (lane_widget, new_block) tuples for successfully pasted blocks
    """
    global _multi_clipboard_data

    if not _multi_clipboard_data:
        return []

    from config.models import LightBlock

    results = []

    for entry in _multi_clipboard_data:
        block_data = copy.deepcopy(entry['block_data'])
        relative_offset = entry['relative_offset']

        # Calculate new start time
        new_start_time = target_time + relative_offset

        # Adjust all times in block data
        original_start = block_data.get("start_time", 0.0)
        time_offset = new_start_time - original_start
        adjusted_data = _adjust_times(block_data, time_offset)

        # Create new LightBlock
        new_block = LightBlock.from_dict(adjusted_data)

        target_lane = _find_lane(entry['lane'], lane_widgets)
        if target_lane:
            results.append((target_lane, new_block))

    return results


def get_multi_clipboard_count() -> int:
    """Get number of blocks in multi-clipboard.

    Returns:
        Number of blocks stored in multi-clipboard
    """
    return len(_multi_clipboard_data)
