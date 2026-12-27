"""Fixture list (rig) import/export, surfaced via File menu actions.

Round-trips the rig — patch, grouping, position, orientation — without the
rest of the project, so a rig can be sent to another QLC+ user, pre-filled
from a venue's spec sheet, or version-controlled on its own.

Two formats, mirroring utils/show_io.py's CSV/YAML split:

- **CSV** (.csv): one row per fixture, spec-sheet friendly. Columns:
  ``name, manufacturer, model, type, mode, channels, universe, address,
  group, groups, layer, x, y, z, mounting, yaw, pitch, roll, number``. Z
  and orientation are the *effective* values (group defaults resolved), so
  the sheet reads as the physical truth; on import they become explicit
  per-fixture values.
  ``number`` is empty for a fixture without one, and may be missing.
  Only ``manufacturer, model, universe, address`` are required — a
  hand-written venue sheet with just those columns imports fine. Fixtures
  without ``x`` and ``y`` get places from ``apply_fixture_list``.
  ``group`` is the primary group; ``groups`` lists every membership
  separated by ``;`` (primary first). Readers take ``groups`` when it is
  filled and fall back to ``group`` (also split on ``;``), so an old
  single-group sheet imports unchanged and an older build reading a new
  sheet still gets the primary.
- **JSON** (.json): full fidelity. Fixture definitions (manufacturer,
  model, type, modes) are deduplicated into a ``definitions`` list that
  fixtures reference by index, group metadata (color, defaults, lighting
  role) is preserved, and the group-default override flags, the pan/tilt
  invert flags and the venue calibration survive the round-trip exactly.

Neither read function touches the QLC+ fixture library; CSV rows fall back
to a single synthesized mode. Call ``resolve_modes_from_library`` afterwards
to swap those for the real mode lists where a .qxf can be found.
"""
from __future__ import annotations
import csv
import json
import os
from typing import Dict, List, Optional, Tuple

from config.models import (
    Fixture, FixtureGroup, FixtureMode, StageLayer, primary_group,
    primary_group_name,
)
from utils.dmx_conflicts import fixture_channel_count
from utils.fixture_numbers import number_from
from utils.free_places import place_new_lamps

CSV_FIELDNAMES = [
    'name', 'manufacturer', 'model', 'type', 'mode', 'channels',
    'universe', 'address', 'group', 'groups', 'layer', 'x', 'y', 'z',
    'mounting', 'yaw', 'pitch', 'roll', 'number',
]

GROUPS_SEPARATOR = ';'

JSON_FORMAT_NAME = 'lichtmaschine-fixture-list'
# Rigs exported before the Die Lichtmaschine rebrand carry the old
# format stamp; they stay importable forever.
LEGACY_JSON_FORMAT_NAMES = frozenset({'qlcshowcreator-fixture-list'})
JSON_FORMAT_VERSION = 1

GROUP_PROP_KEYS = [
    'color', 'default_mounting', 'default_yaw', 'default_pitch',
    'default_roll', 'default_z_height', 'lighting_role', 'export_intensity',
]


def detect_format(path: str) -> str:
    """Return 'csv' or 'json' based on the file extension. Raises ValueError
    for anything else."""
    ext = os.path.splitext(path)[1].lower()
    if ext == '.csv':
        return 'csv'
    if ext == '.json':
        return 'json'
    raise ValueError(f"Unsupported extension: {ext!r}. Use .csv or .json.")


# ---------------------------------------------------------------------------
# CSV
# ---------------------------------------------------------------------------

def parse_group_cells(group: Optional[str], groups: Optional[str] = None) -> List[str]:
    """Group memberships from a sheet row: the ``groups`` cell when it
    is filled, else the ``group`` cell. Both split on ``;``; blanks and
    repeats drop, order is kept (first = primary)."""
    cell = groups if (groups or '').strip() else group
    names: List[str] = []
    for part in (cell or '').split(GROUPS_SEPARATOR):
        name = part.strip()
        if name and name not in names:
            names.append(name)
    return names


def _place(x, y) -> dict:
    """The place of a fixture from a file. None for both when the file has
    none, until ``apply_fixture_list`` finds one."""
    if x in (None, '') and y in (None, ''):
        return {'x': None, 'y': None}
    return {'x': float(x or 0.0), 'y': float(y or 0.0)}


def fixture_row(config, fixture) -> dict:
    """A fixture as the lists have it, in the columns ``CSV_FIELDNAMES``: the
    CSV file and the patch pages of the plot (utils/patch_list.py)."""
    group = primary_group(config, fixture)
    mounting, yaw, pitch, roll = fixture.get_effective_orientation(group)
    return {
        'name': fixture.name,
        'manufacturer': fixture.manufacturer,
        'model': fixture.model,
        'type': fixture.type,
        'mode': fixture.current_mode,
        'channels': fixture_channel_count(fixture),
        'universe': fixture.universe,
        'address': fixture.address,
        'group': primary_group_name(fixture),
        'groups': GROUPS_SEPARATOR.join(fixture.groups),
        'layer': fixture.layer,
        'x': fixture.x,
        'y': fixture.y,
        'z': fixture.get_effective_z(group),
        'mounting': mounting,
        'yaw': yaw,
        'pitch': pitch,
        'roll': roll,
        'number': fixture.number or '',
    }


def write_fixture_list_csv(path: str, config) -> None:
    """Write config.fixtures as a flat CSV rig sheet.

    Z and orientation columns carry the effective values (group defaults
    resolved) — the sheet describes where fixtures physically are, not the
    internal override bookkeeping.
    """
    with open(path, 'w', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=CSV_FIELDNAMES)
        writer.writeheader()
        for fixture in config.fixtures:
            writer.writerow(fixture_row(config, fixture))


def read_fixture_list_csv(path: str) -> List[Fixture]:
    """Read a rig CSV into Fixture objects.

    Tolerates hand-written sheets: only manufacturer, model, universe and
    address are required per row. Each fixture gets a single synthesized
    mode from the ``mode``/``channels`` columns (defaults: 'Default', 1
    channel); resolve_modes_from_library upgrades that when possible. ``x``
    and ``y`` are None in a row without a place.
    """
    fixtures: List[Fixture] = []
    with open(path, 'r', newline='') as f:
        reader = csv.DictReader(f)
        for line, row in enumerate(reader, start=2):
            try:
                # Keep manufacturer/model verbatim — QLC+ model names can
                # carry trailing spaces and library lookup matches exactly.
                manufacturer = row.get('manufacturer') or ''
                model = row.get('model') or ''
                if not manufacturer.strip() or not model.strip():
                    raise ValueError("manufacturer and model are required")
                mode = (row.get('mode') or '').strip() or 'Default'
                channels = int(row.get('channels') or 1)
                fixtures.append(Fixture(
                    universe=int(row['universe']),
                    address=int(row['address']),
                    manufacturer=manufacturer,
                    model=model,
                    name=(row.get('name') or '').strip() or model,
                    groups=parse_group_cells(row.get('group'),
                                             row.get('groups')),
                    layer=(row.get('layer') or '').strip(),
                    current_mode=mode,
                    available_modes=[FixtureMode(name=mode, channels=channels)],
                    type=(row.get('type') or '').strip() or 'PAR',
                    **_place((row.get('x') or '').strip(),
                             (row.get('y') or '').strip()),
                    z=float(row.get('z') or 0.0),
                    mounting=(row.get('mounting') or '').strip() or 'hanging',
                    yaw=float(row.get('yaw') or 0.0),
                    pitch=float(row.get('pitch') or 0.0),
                    roll=float(row.get('roll') or 0.0),
                    # CSV carries resolved values, so they are this
                    # fixture's own from here on.
                    orientation_uses_group_default=False,
                    z_uses_group_default=False,
                    number=number_from(row.get('number')),
                ))
            except (KeyError, ValueError) as e:
                raise ValueError(f"{os.path.basename(path)}, line {line}: {e}") from e
    return fixtures


# ---------------------------------------------------------------------------
# JSON
# ---------------------------------------------------------------------------

def write_fixture_list_json(path: str, config) -> None:
    """Write config.fixtures + group metadata as a self-contained JSON rig."""
    definitions: List[dict] = []
    def_index: Dict[Tuple[str, str], int] = {}

    fixture_dicts = []
    for fixture in config.fixtures:
        key = (fixture.manufacturer, fixture.model)
        if key not in def_index:
            def_index[key] = len(definitions)
            definitions.append({
                'manufacturer': fixture.manufacturer,
                'model': fixture.model,
                'type': fixture.type,
                'source': fixture.definition_source,
                'gdtf_fixture_type_id': fixture.gdtf_fixture_type_id,
                'modes': [
                    {'name': m.name, 'channels': m.channels}
                    for m in fixture.available_modes
                ],
            })
        fixture_dicts.append({
            'name': fixture.name,
            'definition': def_index[key],
            'mode': fixture.current_mode,
            'universe': fixture.universe,
            'address': fixture.address,
            # `groups` is the source of truth; the single `group`
            # (= primary) stays in the interchange file so older builds
            # and external tools keep importing it unchanged.
            'group': primary_group_name(fixture),
            'groups': list(fixture.groups),
            'layer': fixture.layer,
            'x': fixture.x,
            'y': fixture.y,
            'z': fixture.z,
            'mounting': fixture.mounting,
            'yaw': fixture.yaw,
            'pitch': fixture.pitch,
            'roll': fixture.roll,
            'orientation_uses_group_default': fixture.orientation_uses_group_default,
            'z_uses_group_default': fixture.z_uses_group_default,
            'invert_pan': fixture.invert_pan,
            'invert_tilt': fixture.invert_tilt,
            'calibration': dict(fixture.calibration),
            **({'number': fixture.number}
               if fixture.number is not None else {}),
        })

    groups = {
        name: {key: getattr(group, key) for key in GROUP_PROP_KEYS}
        for name, group in config.groups.items()
    }

    data = {
        'format': JSON_FORMAT_NAME,
        'version': JSON_FORMAT_VERSION,
        'definitions': definitions,
        'groups': groups,
        'layers': [
            {'name': l.name, 'z_height': l.z_height, 'visible': l.visible}
            for l in getattr(config, 'stage_layers', [])
        ],
        'fixtures': fixture_dicts,
    }
    with open(path, 'w') as f:
        json.dump(data, f, indent=2)


def read_fixture_list_json(path: str) -> Tuple[List[Fixture], Dict[str, dict], List[StageLayer]]:
    """Read a JSON rig back into (fixtures, group_props, layers).

    group_props maps group name -> the GROUP_PROP_KEYS subset that was
    exported; apply_fixture_list uses it to seed groups that don't exist
    in the target config yet. layers are the exported StageLayer planes.
    """
    with open(path, 'r') as f:
        data = json.load(f)
    fmt = data.get('format')
    if fmt != JSON_FORMAT_NAME and fmt not in LEGACY_JSON_FORMAT_NAMES:
        raise ValueError(
            f"Not a fixture list file (format field is {fmt!r})"
        )

    definitions = data.get('definitions', [])
    fixtures: List[Fixture] = []
    for i, fd in enumerate(data.get('fixtures', [])):
        try:
            definition = definitions[fd['definition']]
            fixtures.append(Fixture(
                universe=int(fd['universe']),
                address=int(fd['address']),
                manufacturer=definition['manufacturer'],
                model=definition['model'],
                name=fd['name'],
                # `groups` (newer files) wins; a legacy file with only
                # `group` migrates to a one-element list in __post_init__.
                group=fd.get('group', ''),
                groups=[str(g) for g in (fd.get('groups') or [])],
                layer=fd.get('layer', ''),
                current_mode=fd['mode'],
                available_modes=[
                    FixtureMode(name=m['name'], channels=int(m['channels']))
                    for m in definition['modes']
                ],
                type=definition.get('type', 'PAR'),
                **_place(fd.get('x'), fd.get('y')),
                z=float(fd.get('z', 0.0)),
                mounting=fd.get('mounting', 'hanging'),
                yaw=float(fd.get('yaw', 0.0)),
                pitch=float(fd.get('pitch', 0.0)),
                roll=float(fd.get('roll', 0.0)),
                orientation_uses_group_default=bool(
                    fd.get('orientation_uses_group_default', True)),
                z_uses_group_default=bool(fd.get('z_uses_group_default', True)),
                invert_pan=bool(fd.get('invert_pan', False)),
                invert_tilt=bool(fd.get('invert_tilt', False)),
                calibration=dict(fd.get('calibration') or {}),
                number=number_from(fd.get('number')),
                definition_source=definition.get('source', 'qxf'),
                gdtf_fixture_type_id=definition.get('gdtf_fixture_type_id'),
            ))
        except (KeyError, IndexError, TypeError, ValueError) as e:
            raise ValueError(
                f"{os.path.basename(path)}, fixture #{i}: {e}"
            ) from e

    group_props = {
        name: {key: props[key] for key in GROUP_PROP_KEYS if key in props}
        for name, props in (data.get('groups') or {}).items()
    }
    layers = [
        StageLayer(
            name=ld['name'],
            z_height=float(ld.get('z_height', 3.0)),
            visible=bool(ld.get('visible', True)),
        )
        for ld in (data.get('layers') or [])
    ]
    return fixtures, group_props, layers


# ---------------------------------------------------------------------------
# Format-agnostic entry points
# ---------------------------------------------------------------------------

def read_fixture_list(path: str) -> Tuple[List[Fixture], Dict[str, dict], List[StageLayer], str]:
    """Returns (fixtures, group_props, layers, format). CSV has no group or
    layer metadata sections, so those are empty for it (fixtures still carry
    layer names; apply_fixture_list synthesizes missing layers)."""
    fmt = detect_format(path)
    if fmt == 'csv':
        return read_fixture_list_csv(path), {}, [], 'csv'
    fixtures, group_props, layers = read_fixture_list_json(path)
    return fixtures, group_props, layers, 'json'


def write_fixture_list(path: str, config) -> str:
    """Format-agnostic entry point. Returns the chosen format string."""
    fmt = detect_format(path)
    if fmt == 'csv':
        write_fixture_list_csv(path, config)
    else:
        write_fixture_list_json(path, config)
    return fmt


# ---------------------------------------------------------------------------
# Library resolution + applying to a config
# ---------------------------------------------------------------------------

def resolve_modes_from_library(fixtures: List[Fixture]) -> List[str]:
    """Replace synthesized single-mode lists with the real .qxf mode lists.

    Scans the QLC+ fixture library (and custom_fixtures/) for each distinct
    (manufacturer, model) via the shared definitions cache. Fixtures whose
    definition can't be found keep their synthesized mode. Returns a list of
    human-readable warnings for the unresolved models.
    """
    from utils.fixture_utils import get_cached_fixture_definitions

    needed = {(f.manufacturer, f.model) for f in fixtures}
    definitions = get_cached_fixture_definitions(needed)

    warnings = []
    for manufacturer, model in sorted(needed):
        key = f"{manufacturer}_{model}"
        alt_key = f"{manufacturer}_{model.replace(' ', '_')}"
        definition = definitions.get(key) or definitions.get(alt_key)
        if not definition or not definition.get('modes'):
            warnings.append(
                f"{manufacturer} {model}: no .qxf found in the fixture "
                f"library; keeping the mode from the imported file"
            )
            continue
        modes = [
            FixtureMode(name=m['name'], channels=len(m['channels']))
            for m in definition['modes']
        ]
        # Provenance: record which format the definition resolved from
        # (GDTF wins identity clashes in the library, see fixture_library).
        from utils.fixture_library import get_definition
        resolved = get_definition(manufacturer, model)
        for fixture in fixtures:
            if (fixture.manufacturer, fixture.model) != (manufacturer, model):
                continue
            fixture.available_modes = [
                FixtureMode(name=m.name, channels=m.channels) for m in modes
            ]
            if resolved is not None:
                fixture.definition_source = resolved.source
                fixture.gdtf_fixture_type_id = resolved.gdtf_fixture_type_id
            if not any(m.name == fixture.current_mode for m in modes):
                warnings.append(
                    f"{fixture.name}: mode {fixture.current_mode!r} not in "
                    f"the .qxf; falling back to {modes[0].name!r}"
                )
                fixture.current_mode = modes[0].name
    return warnings


def reconcile_fixture_modes(fixtures: List[Fixture]) -> List[str]:
    """Re-point fixtures whose stored mode name is absent from the
    definition the library resolves today.

    Happens when a GDTF definition shadows a same-identity .qxf (mode
    names differ between the formats). Conservative: fixtures whose
    mode still exists are untouched. The replacement is the mode with
    the closest channel footprint to the stored one. Returns warnings.
    """
    from utils.fixture_library import get_definition

    warnings = []
    for fixture in fixtures:
        defn = get_definition(fixture.manufacturer, fixture.model)
        if defn is None or not defn.modes:
            continue
        mode_names = [m.name for m in defn.modes]
        if fixture.current_mode in mode_names:
            continue
        stored = next(
            (m.channels for m in fixture.available_modes
             if m.name == fixture.current_mode), None)
        if stored is None and fixture.available_modes:
            stored = fixture.available_modes[0].channels
        best = min(
            defn.modes,
            key=lambda m: (abs(len(m.channels) - (stored or 0)), mode_names.index(m.name)))
        warnings.append(
            f"{fixture.name}: mode {fixture.current_mode!r} not in the "
            f"resolved {defn.source} definition; using {best.name!r} "
            f"({len(best.channels)} ch, stored footprint {stored})")
        fixture.current_mode = best.name
        fixture.available_modes = [
            FixtureMode(name=m.name, channels=len(m.channels))
            for m in defn.modes
        ]
        fixture.definition_source = defn.source
        fixture.gdtf_fixture_type_id = defn.gdtf_fixture_type_id
    return warnings


def _unique_name(name: str, existing: set) -> str:
    if name not in existing:
        return name
    n = 2
    while f"{name} ({n})" in existing:
        n += 1
    return f"{name} ({n})"


def apply_fixture_list(config, fixtures: List[Fixture],
                       group_props: Optional[Dict[str, dict]] = None,
                       layers: Optional[List[StageLayer]] = None,
                       replace: bool = False) -> None:
    """Apply an imported fixture list to a Configuration.

    replace=True swaps the whole rig; replace=False appends, renaming
    imported fixtures whose names collide ("Name (2)"). Groups are rebuilt
    from fixture membership; existing groups keep their properties, groups
    new to the config are seeded from group_props (JSON) or defaults (CSV).
    Stage layers merge by name (existing layers win); a fixture referencing
    a layer nobody defines gets one synthesized at its own height. Fixtures
    without a place (x and y None) get one in a free row.
    """
    if replace:
        config.fixtures = []
        config.groups = {}
        config.stage_layers = []
        config.removed_universes = []   # nothing is left on them

    existing_names = {f.name for f in config.fixtures}
    for fixture in fixtures:
        fixture.name = _unique_name(fixture.name, existing_names)
        existing_names.add(fixture.name)
        config.fixtures.append(fixture)
    place_new_lamps(config, [f for f in fixtures if f.x is None])

    existing_layers = {l.name for l in config.stage_layers}
    for layer in (layers or []):
        if layer.name not in existing_layers:
            config.stage_layers.append(layer)
            existing_layers.add(layer.name)
    for fixture in fixtures:
        if fixture.layer and fixture.layer not in existing_layers:
            config.stage_layers.append(
                StageLayer(name=fixture.layer, z_height=fixture.z)
            )
            existing_layers.add(fixture.layer)

    # Rebuild group membership, preserving props of groups already present.
    # A fixture joins EVERY group in its `groups` list (multi-group plan
    # stage 1), not just the primary one.
    old_groups = config.groups
    config.groups = {}
    for fixture in config.fixtures:
        for group_name in fixture.groups:
            if group_name not in config.groups:
                if group_name in old_groups:
                    group = old_groups[group_name]
                    group.fixtures = []
                else:
                    group = FixtureGroup(group_name, [])
                    for key, value in (group_props or {}).get(group_name, {}).items():
                        setattr(group, key, value)
                config.groups[group_name] = group
            config.groups[group_name].fixtures.append(fixture)

    # Groups that were waiting for fixtures stay (replace: none left).
    for name, group in old_groups.items():
        if not group.fixtures:
            config.groups.setdefault(name, group)

    # Canonical topology: imported groups keep their import order
    # (manual mode) but snapshot it; pre-existing groups re-apply
    # theirs with the newcomers appended.
    for group in config.groups.values():
        group.apply_fixture_order()

    config.ensure_universes_for_fixtures()
