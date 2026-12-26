"""Ordered schema migrations for project files (YAML and .lms).

Every project save stamps ``schema_version: CURRENT_SCHEMA_VERSION`` at
the top level. A file without the key is version 0 (everything written
before the stamp existed). ``Configuration.load`` calls
:func:`migrate` on the RAW loaded dict, before ``expand_compact``, and
runs every step from the file's version up to CURRENT, in order.

Rule for adding a step (keep it boring):

1. Append ONE ``MigrationStep(from_version=N, name=..., apply=...)``
   to ``STEPS`` where N is ``CURRENT_SCHEMA_VERSION``, then bump
   ``CURRENT_SCHEMA_VERSION`` to N + 1 (one step per version). Never
   reorder, renumber or delete a released step: files in the wild are
   stamped with it.
2. A step takes the raw file dict (compact format: ``block_defs`` /
   ``light_block_defs`` tables, ``light_blocks`` as refs) and mutates it
   in place. It must be idempotent and must not touch Qt or the
   fixture library.
3. Ship a test in ``tests/unit/test_config_migrations.py`` that feeds
   a dict at version N through the step.

Repairs that must run on EVERY load regardless of the stamp stay at
the object level, not here: the orientation correction
(``utils/orientation.migrate_orientation_angles`` in
``Configuration.load``) also repairs hand-edited values, the legacy
``Fixture(group=...)`` constructor keyword is used by the CSV/JSON
fixture import (``utils/fixture_io.py``), and ``LightBlock.from_dict``'s
legacy ``duration`` is shared with the effect clipboard and the
standalone song YAML import (``utils/show_io.py``). Morph plans and riff/scene
library files carry their own format/version fields and are out of
scope.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Tuple

SCHEMA_VERSION_KEY = "schema_version"


@dataclass(frozen=True)
class MigrationStep:
    from_version: int          # migrates from_version -> from_version + 1
    name: str
    apply: Callable[[Dict], None]


def _songs_key(data: Dict) -> None:
    """Configs written before the setlist rework store the songs under a
    top-level ``shows:`` key. The per-file block tables are untouched by
    the rename, so ``expand_compact`` works on the migrated key."""
    if 'songs' not in data and 'shows' in data:
        data['songs'] = data.pop('shows')


def _fixture_group_list(data: Dict) -> None:
    """Pre-multi-group fixtures carry one ``group:`` string. Same rule as
    ``Fixture.__post_init__``: a null ``groups`` is empty, a non-empty
    ``groups`` wins, ``""`` stays ungrouped."""
    for f_data in data.get('fixtures') or []:
        if not isinstance(f_data, dict) or 'group' not in f_data:
            continue
        group = f_data.pop('group')
        groups = f_data.get('groups')
        if groups is None:
            groups = []
        if not groups and group:
            groups = [group]
        f_data['groups'] = groups


def _drop_fixture_direction_rotation(data: Dict) -> None:
    """``direction`` and ``rotation`` predate yaw/pitch/roll and carry
    nothing the model reads any more."""
    for f_data in data.get('fixtures') or []:
        if isinstance(f_data, dict):
            f_data.pop('direction', None)
            f_data.pop('rotation', None)


def _v0_legacy_keys(data: Dict) -> None:
    """Version 0 -> 1: the raw-key renames every pre-versioning load
    already applied (``shows`` -> ``songs``, fixture ``group`` ->
    ``groups``, deprecated ``direction`` / ``rotation`` dropped)."""
    _songs_key(data)
    _fixture_group_list(data)
    _drop_fixture_direction_rotation(data)


def _artnet_universe_numbers(data: Dict) -> None:
    """Version 1 -> 2: the native output sends the ArtNet universe number
    set in the Setup tab; it always sent the id minus one before. Numbers
    the app filled in itself get that value, so the project sends what it
    always sent: the 1-based id of an auto-created universe (those carry
    a ``port``), and the "0" that picking ArtNet gave every universe (no
    ``port``). Any other number was typed by the user and stays."""
    for uid_key, universe in (data.get('universes') or {}).items():
        output = universe.get('output') if isinstance(universe, dict) else None
        if not isinstance(output, dict) or output.get('plugin') != 'ArtNet':
            continue
        params = output.get('parameters')
        if not isinstance(params, dict):
            continue
        filled_in = str(uid_key) if 'port' in params else '0'
        if str(params.get('universe')) == filled_in:
            params['universe'] = str(max(0, int(uid_key) - 1))


_DEAD_MOVEMENT_KEYS = ('interpolate_from_previous',)


def _inline_movement_blocks(data: Dict):
    """Movement block dicts written inline (pre-compact files): each
    lane's non-ref light blocks, ``movement_blocks`` plus the legacy
    single ``movement_block``."""
    songs = data.get('songs')
    if not isinstance(songs, dict):
        return
    for song in songs.values():
        td = song.get('timeline_data') if isinstance(song, dict) else None
        if not isinstance(td, dict):
            continue
        for lane in td.get('lanes') or []:
            if not isinstance(lane, dict):
                continue
            for lb in lane.get('light_blocks') or []:
                if not isinstance(lb, dict) or 'ref' in lb:
                    continue
                for mb in lb.get('movement_blocks') or []:
                    yield mb
                if lb.get('movement_block'):
                    yield lb['movement_block']


def _v2_drop_interpolate_from_previous(data: Dict) -> None:
    """Version 2 -> 3: ``MovementBlock.interpolate_from_previous`` was
    stored (default True) but never read by playback or export; v1.7
    crossfades define movement blending, so the field is gone. Dropped
    from the compact ``block_defs['movement']`` templates and from
    inline movement blocks."""
    block_defs = data.get('block_defs')
    movement = (block_defs.get('movement')
                if isinstance(block_defs, dict) else None)
    templates = list(movement.values()) if isinstance(movement, dict) else []
    for mb in templates + list(_inline_movement_blocks(data)):
        if isinstance(mb, dict):
            for key in _DEAD_MOVEMENT_KEYS:
                mb.pop(key, None)


def _v3_truss_height(data: Dict) -> None:
    """Version 3 -> 4: a truss has its own ``z_height``. It hung at the
    height of its layer before. One without a layer takes the height most
    of its lamps have; without lamps it gets the default of the model.
    The height of a tower is its top: no lower than its highest lamp, and
    not the floor when its layer is there."""
    layers = {layer.get('name'): layer.get('z_height', 3.0)
              for layer in data.get('stage_layers') or []
              if isinstance(layer, dict)}
    groups = data.get('groups') or {}

    def lamp_height(fixture):
        group = groups.get(next(iter(fixture.get('groups') or []), None))
        if fixture.get('z_uses_group_default', True) and group:
            return group.get('default_z_height', 3.0)
        return fixture.get('z', 0.0)

    for element in data.get('stage_elements') or []:
        if (not isinstance(element, dict)
                or not str(element.get('kind')).startswith('truss-')
                or element.get('z_height') is not None):
            continue
        height = layers.get(element.get('layer') or None)
        truss_id = element.get('element_id')
        hung = Counter(lamp_height(f) for f in data.get('fixtures') or []
                       if truss_id and isinstance(f, dict)
                       and f.get('docked_to') == truss_id)
        if element['kind'] == 'truss-tower':
            height = max(height or 0.0, 0.0, *hung) or None
        elif height is None and hung:
            height = hung.most_common(1)[0][0]
        if height is not None:
            element['z_height'] = height


STEPS: List[MigrationStep] = [
    MigrationStep(0, "v0_legacy_keys", _v0_legacy_keys),
    MigrationStep(1, "artnet_universe_numbers", _artnet_universe_numbers),
    MigrationStep(2, "v2_drop_interpolate_from_previous",
                  _v2_drop_interpolate_from_previous),
    MigrationStep(3, "v3_truss_height", _v3_truss_height),
]

CURRENT_SCHEMA_VERSION = 4


def read_version(data: Dict) -> Tuple[int, Optional[str]]:
    """The file's schema version and a warning for a bad stamp.

    Missing -> 0. A non-integer (or negative, or bool) value -> 0 with a
    warning, so a garbage stamp still gets every migration."""
    if SCHEMA_VERSION_KEY not in data:
        return 0, None
    raw = data[SCHEMA_VERSION_KEY]
    if isinstance(raw, bool) or not isinstance(raw, int) or raw < 0:
        return 0, (f"Project file has an unreadable schema_version "
                   f"({raw!r}); loaded it as a pre-versioning file.")
    return raw, None


def steps_between(start: int, end: int) -> List[MigrationStep]:
    """The steps that bring a version ``start`` file to ``end``, in order."""
    return [step for step in STEPS if start <= step.from_version < end]


def migrate(data: Dict) -> Tuple[int, List[str]]:
    """Run the pending steps on ``data`` in place and drop the stamp.

    Returns ``(file_version, warnings)``. A file newer than this build
    runs no steps and loads best effort; it gets a warning."""
    version, problem = read_version(data)
    data.pop(SCHEMA_VERSION_KEY, None)
    warnings = [problem] if problem else []
    if version > CURRENT_SCHEMA_VERSION:
        warnings.append(
            f"Project file was written by a newer version of Lichtmaschine "
            f"(schema {version}, this build knows {CURRENT_SCHEMA_VERSION}); "
            f"loaded best effort, newer settings may be missing.")
        return version, warnings
    for step in steps_between(version, CURRENT_SCHEMA_VERSION):
        step.apply(data)
    return version, warnings
