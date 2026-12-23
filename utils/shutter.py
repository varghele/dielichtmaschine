"""The DMX value at which a fixture's shutter is open.

It is not the same for every fixture: on many 0 is open, on others 0 is
closed, and 255 is open on some and the fastest strobe on others. Only the
fixture definition knows. The native output and the QLC+ export both ask here.
"""

import re

from utils.effects_utils import get_channels_by_property
from utils.export_memo import kept

#: How a definition marks a shutter channel (preset or group).
SHUTTER_PROPERTIES = ["ShutterStrobeOpen", "ShutterStrobeFast",
                      "ShutterStrobeRandom", "Shutter"]

_OPEN_NAME = re.compile(
    r"\b(open|no strobe|strobe off|leds? (turn )?on|no function)\b", re.I)
_MOVING_NAME = re.compile(r"slow|fast|hz\b|random|pulse|speed", re.I)


def _is_open(capability) -> bool:
    preset = capability.get("preset")
    if preset:
        return preset == "ShutterOpen"
    name = capability.get("name") or ""
    return bool(_OPEN_NAME.search(name)) and not _MOVING_NAME.search(name)


def _open_ranges(channel_def) -> list:
    return sorted((int(c["min"]), int(c["max"]))
                  for c in (channel_def or {}).get("capabilities") or []
                  if _is_open(c))


def open_value(channel_def) -> int:
    """The open value of one shutter channel: 255 if that is open or the
    definition does not say, else 0 if that is, else the middle of the
    first open range."""
    ranges = _open_ranges(channel_def)
    for value in (255, 0):
        if not ranges or any(low <= value <= high for low, high in ranges):
            return value
    low, high = ranges[0]
    return (low + high) // 2


def _shutter_channels(fixture_def, mode_name) -> dict:
    """{channel of the mode: its definition}"""
    found = get_channels_by_property(fixture_def, mode_name,
                                     SHUTTER_PROPERTIES)
    numbers = {c["channel"] for channels in found.values() for c in channels}
    if not numbers:
        return {}
    mode = next(m for m in fixture_def["modes"] if m["name"] == mode_name)
    names = {c["number"]: c["name"] for c in mode["channels"]}
    channels = {c["name"]: c for c in fixture_def["channels"]}
    return {n: channels.get(names[n]) for n in sorted(numbers)}


def shutter_open_values(fixture_def, mode_name) -> dict:
    """{channel of the mode: its open value} of every shutter channel."""
    return {n: open_value(channel) for n, channel
            in _shutter_channels(fixture_def, mode_name).items()}


def shutter_values_to_export(fixture_def, mode_name) -> dict:
    """The shutter channels a workspace has to open. QLC+ sends 0 on every
    channel the export leaves out, and on many fixtures that is open."""
    return kept("shutter", (fixture_def,), (mode_name,), lambda: {
        n: open_value(channel) for n, channel
        in _shutter_channels(fixture_def, mode_name).items()
        if _open_ranges(channel) and _open_ranges(channel)[0][0] > 0})
