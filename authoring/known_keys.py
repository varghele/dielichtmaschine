"""Does this version of the program know everything in a project file?

Loading skips what it does not know, and the next save writes the project
without it. For a person in the app that is said in Help > Warnings; a
program that writes files must not do it at all. So this looks for keys
nobody reads, in the raw file, next to a table of the known ones."""

from dataclasses import fields
from typing import Dict, List

import yaml

from authoring.errors import AuthoringError
from config import models
from config.compact_serializer import (SUBLANE_BLOCK_KEYS,
                                       SUBLANE_TYPE_FOR_KEY)
from config.migrations import CURRENT_SCHEMA_VERSION, migrate, read_version

_LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)


def _of(*classes) -> set:
    return {f.name for cls in classes for f in fields(cls)}


_BLOCKS = {"dimmer": _of(models.DimmerBlock),
           "colour": _of(models.ColourBlock),
           "movement": _of(models.MovementBlock),
           "special": _of(models.SpecialBlock)}

# What a mapping may hold: key -> what is inside of it. None: anything, it
# is kept as it is. A list means a list of such mappings, _Each a mapping
# with names of the user as keys.


class _Each:
    def __init__(self, inside):
        self.inside = inside


def _table(names, **inside) -> dict:
    return {**dict.fromkeys(names), **inside}


_FIXTURE = _table(_of(models.Fixture) | {"group"},
                  available_modes=[_table(_of(models.FixtureMode))])
_REFERENCE = _table(("ref", "offset", "end"))
_LIGHT_BLOCK_DEF = _table(
    ("effect_name", "name", "riff_source", "riff_version"),
    **{key: [_REFERENCE] for key in SUBLANE_BLOCK_KEYS})
#: Short (a reference) or in full, as before the short form. ``duration``
#: and the single blocks are older still.
_LIGHT_BLOCK = _table(
    _of(models.LightBlock) | {"ref", "start", "end", "placements",
                              "duration"},
    **{key: [_table(_BLOCKS[kind])]
       for key, kind in SUBLANE_TYPE_FOR_KEY.items()},
    **{key[:-1]: _table(_BLOCKS[kind])
       for key, kind in SUBLANE_TYPE_FOR_KEY.items()})
_LANE = _table(_of(models.LightLane) | {"fixture_group"},
               light_blocks=[_LIGHT_BLOCK])
_SONG = _table(
    _of(models.Song) - {"name"},
    parts=[_table(_of(models.ShowPart) - {"start_time", "duration"})],
    effects=[_table(_of(models.ShowEffect))],
    timeline_data=_table(("audio_file_path",), lanes=[_LANE]))
_PROJECT = _table(
    ("midi_input_devices", "workspace_path", "shows_directory",
     "stage_width", "stage_height", "grid_size", "removed_universes"),
    fixtures=[_FIXTURE],
    groups=_Each(_table(
        _of(models.FixtureGroup) - {"capabilities"}, fixtures=[_FIXTURE],
        matrix=_table(_of(models.MatrixGrid)))),
    universes=_Each(_table(("name", "output"))),
    songs=_Each(_SONG),
    setlist=_table(_of(models.Setlist), entries=[_table(
        _of(models.SetlistEntry),
        trigger=_table(_of(models.SongTrigger)),
        pause_after=_table(_of(models.PauseLook)))]),
    pause_show=_table(_of(models.PauseShowConfig)),
    spots=_Each(_table(_of(models.Spot))),
    stage_layers=[_table(_of(models.StageLayer))],
    stage_elements=[_table(_of(models.StageElement))],
    midi_boards=_Each(_table(_of(models.MidiBoardMap))),
    look_pool=_Each(_table(_of(models.SavedLook))),
    block_defs={kind: _Each(_table(names))
                for kind, names in _BLOCKS.items()},
    light_block_defs=_Each(_LIGHT_BLOCK_DEF))
_PROJECT["midi_input_devices"] = [_table(_of(models.MidiInputDevice))]


def refuse_unknown(data: bytes) -> None:
    """Raise when saving a project with these bytes would lose something."""
    try:
        raw = yaml.load(data, Loader=_LOADER)
    except yaml.YAMLError:
        raw = None
    if not isinstance(raw, dict):
        raise AuthoringError("unreadable_project",
                             "The file is no project, or it is damaged")
    version, _problem = read_version(raw)
    if version > CURRENT_SCHEMA_VERSION:
        raise AuthoringError(
            "newer_file", f"The project was written by a newer version of "
            f"the program (schema {version}, this one knows "
            f"{CURRENT_SCHEMA_VERSION}). It can be read, but saving it here "
            f"would lose data. Update the program first")
    lost = unknown_keys(raw)
    if lost:
        shown = ", ".join(lost[:8]) + (
            f" and {len(lost) - 8} more" if len(lost) > 8 else "")
        raise AuthoringError(
            "newer_file", f"The project holds data this version of the "
            f"program does not know: {shown}. It can be read, but saving it "
            f"here would lose that. Update the program first")


def unknown_keys(raw: dict) -> List[str]:
    """Such as "songs.lanes.colour_defs", each once. Changes ``raw``: it is
    brought to the current schema."""
    migrate(raw)
    found: Dict[str, None] = {}
    _look(raw, _PROJECT, "", found)
    return list(found)


def _look(value, table, where: str, found: Dict[str, None]) -> None:
    if table is None or value is None:
        return
    if isinstance(table, list):
        for item in value if isinstance(value, list) else ():
            _look(item, table[0], where, found)
    elif not isinstance(value, dict):
        return
    elif isinstance(table, _Each):
        for item in value.values():
            _look(item, table.inside, where, found)
    else:
        for key, item in value.items():
            place = f"{where}.{key}".lstrip(".")
            if key not in table:
                found[place] = None
            else:
                _look(item, table[key], place, found)
