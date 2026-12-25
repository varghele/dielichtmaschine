"""Faults in a project file that nothing else reports.

A file edited by hand, by a script or by another program can hold values
the editor never writes. The app used to load them without a word: an
unknown effect plays as a plain one, a movement at a deleted mark uses
its raw pan and tilt, and a tempo of 0 stops the load with a division by
zero.

``Configuration.load`` calls both functions. :func:`repair_tempo` changes
the one value nothing can work with, :func:`check_project` only reports.
Qt-free: the command line and the tests use it as well.
"""

from typing import Dict, List

#: Tempo of a part whose own cannot be used (SongStructure.default_bpm).
DEFAULT_BPM = 120.0

_COLOUR_CHANNELS = ("red", "green", "blue", "white", "amber", "cyan",
                    "magenta", "yellow", "uv", "lime")


def usable_tempo(bpm) -> bool:
    """A number above 0 (NaN and infinity are none)."""
    try:
        return 0 < float(bpm) < float("inf")
    except (TypeError, ValueError):
        return False


def repair_tempo(song) -> List[str]:
    """Give parts without a usable tempo the default one."""
    messages = []
    for part in song.parts:
        if not usable_tempo(part.bpm):
            messages.append(
                f"Song '{song.name}': part '{part.name}' has the tempo "
                f"{part.bpm}; {DEFAULT_BPM:g} BPM is used instead")
            part.bpm = DEFAULT_BPM
    return messages


def check_project(config) -> List[str]:
    """One sentence per kind of fault and song, empty for a sound file."""
    from autogen.spatial import compute_stage_planes

    outside = list(faults_outside_songs(config))
    messages = [text for code, text in outside if code == "unknown_group"]
    planes = {plane.name for plane in compute_stage_planes(config)}
    for name, song in config.songs.items():
        messages.extend(_check_song(name, song, config, planes))
    messages.extend(text for code, text in outside if code == "unknown_song")
    return messages


def faults_outside_songs(config):
    """(code, sentence) for the fixtures and the setlist."""
    for fixture in config.fixtures:
        for name in fixture.groups:
            if name not in config.groups:
                yield ("unknown_group",
                       f"Fixture '{fixture.name}' is in the group '{name}', "
                       f"which the project does not have")
    if config.setlist:
        for entry in config.setlist.entries:
            if entry.song not in config.songs:
                yield ("unknown_song",
                       f"The setlist names the song '{entry.song}', "
                       f"which the project does not have")


def _check_song(name: str, song, config, planes) -> List[str]:
    if song.timeline_data is None:
        return []
    from utils.target_resolver import validate_targets
    from utils.timeline_sampling import SUBLANE_ATTRS

    faults: Dict[str, int] = {}      # what is wrong -> how many blocks

    def found(what: str) -> None:
        faults[what] = faults.get(what, 0) + 1

    messages = []
    for lane in song.timeline_data.lanes:
        for problem in validate_targets(lane.fixture_targets, config):
            messages.append(f"Song '{name}', lane '{lane.name}': {problem}")
        for envelope in lane.light_blocks:
            for attr, kind in SUBLANE_ATTRS.items():
                for block in getattr(envelope, attr):
                    for _code, problem in block_faults(kind, block, config,
                                                       planes):
                        found(problem)
    for what, count in faults.items():
        blocks = "1 block" if count == 1 else f"{count} blocks"
        messages.append(f"Song '{name}': {blocks}: {what}")
    return messages


def block_faults(kind: str, block, config, planes):
    """(code, what is wrong) for one sublane block. ``planes``: the names
    of the stage planes. The text reads after "3 blocks:"."""
    if not block.end_time > block.start_time:
        yield "never_plays", "end before they start and never play"
    yield from _BLOCK_CHECKS[kind](block, config, planes)


def _off_scale(value) -> bool:
    return not 0 <= value <= 255


def _dimmer(block, _config, _planes):
    from effects.dimmer_effects import DIMMER_REGISTRY
    if block.effect_type not in DIMMER_REGISTRY:
        yield ("unknown_effect",
               f"unknown dimmer effect '{block.effect_type}', "
               f"plays as static")
    if _off_scale(block.intensity):
        yield "out_of_range", "intensity outside 0 to 255"


def _colour(block, _config, _planes):
    from effects.content import CONTENT_LOOKS
    from effects.looks import LOOK_REGISTRY
    if block.look and block.look not in LOOK_REGISTRY \
            and block.look not in CONTENT_LOOKS:
        yield "unknown_look", f"unknown look '{block.look}'"
    if any(_off_scale(getattr(block, channel))
           for channel in _COLOUR_CHANNELS):
        yield "out_of_range", "colour outside 0 to 255"


def _movement(block, config, planes):
    from effects.movement_effects import MOVEMENT_REGISTRY
    if block.effect_type not in MOVEMENT_REGISTRY:
        yield ("unknown_effect",
               f"unknown movement '{block.effect_type}', plays as static")
    if block.target_plane_name:
        if block.target_plane_name not in planes:
            yield ("unknown_plane",
                   f"unknown stage plane '{block.target_plane_name}'")
    elif block.target_spot_name and not block.target_point \
            and block.target_spot_name not in config.spots:
        yield ("unknown_mark",
               f"the mark '{block.target_spot_name}' does not exist, "
               f"the raw pan and tilt are used")


def _special(_block, _config, _planes):
    return ()


_BLOCK_CHECKS = {"dimmer": _dimmer, "colour": _colour,
                 "movement": _movement, "special": _special}
