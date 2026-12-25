"""The rig in words: what a group can do, where its lamps are, what heads
can aim at. No universes, addresses or nodes."""

from collections import Counter
from typing import List, Optional, Sequence

from authoring.errors import unknown

_KINDS = ("dimmer", "colour", "movement", "special")


def rig_text(config, groups: Optional[Sequence[str]] = None) -> str:
    from autogen.spatial import compute_stage_planes
    for name in groups or ():
        if name not in config.groups:
            raise unknown("group", name, config.groups)
    out = [f"Stage {config.stage_width:g} m wide, {config.stage_height:g} m "
           f"deep. Places are x,y,z in metres: x to stage right, y to the "
           f"back (audience negative, 0 in the middle), z up."]
    out.append("Groups, fixtures in the order effects run (target one as "
               "Group:0, Group:1, ...):" if config.groups else "Groups: none")
    for name, group in config.groups.items():
        if groups is None or name in groups:
            out.extend(_group(config, name, group))
    if groups is not None:
        left_out = len(config.groups) - len(set(groups))
        if left_out:
            out.append(f"({left_out} more groups)")
        return "\n".join(out)
    loose = [f.name for f in config.fixtures if not f.groups]
    if loose:
        out.append(f"In no group, so no lane can use them: "
                   f"{', '.join(loose)}")
    out.append("Marks to aim at:" if config.spots else "Marks: none")
    out.extend(f"  {name}: {_place(spot.x, spot.y, spot.z)}"
               f"{_off(config, spot)}"
               for name, spot in config.spots.items())
    out.append("Planes to aim at, by their centre:")
    out.extend(f"  {plane.name}: {_place(*plane.point)}"
               for plane in compute_stage_planes(config))
    return "\n".join(out)


def _group(config, name, group) -> List[str]:
    title = f"'{name}': {len(group.fixtures)} fixtures"
    if group.lighting_role:
        title += f", role {group.lighting_role}"
    if group.export_intensity != 255:
        title += f", at most {group.export_intensity} of 255 in the export"
    out = [title]
    if not group.fixtures:
        return out
    # Fixtures of one model and mode are alike; the first stands for all.
    models = Counter((f.manufacturer, f.model, f.current_mode)
                     for f in group.fixtures)
    for key, count in models.items():
        first = next(f for f in group.fixtures
                     if (f.manufacturer, f.model, f.current_mode) == key)
        out.append(f"  {count} x {key[0]} {key[1].strip()} ({key[2]}): "
                   f"{_abilities(first)}")
    out.append(f"  {_grid(config, group)}")
    for number, fixture in enumerate(group.fixtures):
        z = fixture.get_effective_z(group)
        out.append(f"  :{number} {fixture.name} "
                   f"{_place(fixture.x, fixture.y, z)}"
                   f"{_off(config, fixture)}")
    return out


def _abilities(fixture) -> str:
    from utils.fixture_utils import (detect_fixture_group_capabilities,
                                     get_color_wheel_options, group_has_rgb)
    caps = detect_fixture_group_capabilities([fixture])
    have = [kind for kind in _KINDS if getattr(caps, f"has_{kind}")]
    if not have:
        return "abilities unknown, no definition of this fixture found"
    if "colour" in have and not group_has_rgb([fixture]):
        wheel = ", ".join(f"{name} {value}" for name, value, _hex
                          in get_color_wheel_options([fixture]))
        if wheel:
            have[have.index("colour")] = f"colour by wheel ({wheel})"
    return ", ".join(have)


def _grid(config, group) -> str:
    from utils.matrix_grid import group_grid
    grid = group_grid(config, group)
    text = f"grid {grid.rows} rows x {grid.cols} columns, " \
        f"{len(grid.cells)} cells"
    if group.matrix is None:
        return text
    return text + (", a matrix with rows set by hand" if group.matrix.rows
                   else ", a matrix")


def _off(config, thing) -> str:
    """Right for a truss in front, and else a place that was mistyped."""
    outside = abs(thing.x) > config.stage_width / 2 + 0.01 \
        or abs(thing.y) > config.stage_height / 2 + 0.01
    return " (outside the stage)" if outside else ""


def _place(x, y, z) -> str:
    return ",".join(f"{round(v, 2) + 0.0:g}" for v in (x, y, z))
