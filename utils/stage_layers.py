"""What a stage layer does to a lamp, the same on the Stage tab and on the
Fixtures tab: which lamps are locked while one layer is edited, and what a
lamp gets that is put on a layer. And the layer a truss has for itself."""

import copy as copying
import re
import uuid

from config.models import StageLayer
from utils.stage_element_catalog import height_on, is_truss


def names_its_layer(element) -> bool:
    """A truss and the layer made for it have one name, until one of them is
    given another."""
    return bool(is_truss(element.kind) and element.layer
                and element.label == element.layer)


def add_element_copy(config, original, active=None):
    """Append a copy of a stage element to the project, in the same place.
    Its name is the next free one: Truss 2 after Truss 1, Front 2 after
    Front. A truss with a layer of its own gets a new one of its name. Any
    other copy stays on the layer of the original, or goes on ``active``, the
    one that is edited (None: all are)."""
    new = copying.deepcopy(original)
    new.element_id = uuid.uuid4().hex[:12]
    if original.label:
        taken = {layer.name for layer in config.stage_layers} | {
            element.label for element in config.stage_elements}
        stem, n = re.fullmatch(r"(.*?)\s*(\d{0,6})", original.label,
                               re.DOTALL).groups()
        n = int(n or 1) + 1
        while (label := f"{stem} {n}".strip()) in taken:
            n += 1
        new.label = label
    if names_its_layer(original) \
            and config.get_stage_layer(original.layer) is not None:
        config.stage_layers.append(
            StageLayer(new.label, z_height=new.z_height))
        new.layer = new.label
    elif active:
        new.layer = active
    config.stage_elements.append(new)
    return new


def has_truss(config, layer_name: str) -> bool:
    """Whether lamps can be hung on a truss of this layer."""
    return any(is_truss(element.kind) and element.element_id
               and element.layer == layer_name
               for element in config.stage_elements or [])


def locks(config, active, layer_name: str) -> bool:
    """Whether a lamp on ``layer_name`` ("" = on none) is locked while the
    layer ``active`` is edited (None: all are). One on no layer is not when
    it can be hung on a truss of the active one."""
    return bool(active) and layer_name != active and (
        bool(layer_name) or not has_truss(config, active))


def put_on(config, lamp, z_m: float, layer_name: str) -> dict:
    """What changes when the user puts a lamp, a fixture or its item on the
    plan, on a layer ("" = on none): {name: value} with the names of the
    item, ``z_height`` for the height.

    A layer is a Z-plane: the lamp goes to its height. On no layer it keeps
    its own, ``z_m``. A lamp that hangs on a truss of another layer comes
    off; on the layer of its truss it keeps hanging, at the height of the
    truss (on a tower at its own)."""
    layer = config.get_stage_layer(layer_name) if layer_name else None
    changes = {"layer": layer.name if layer is not None else ""}
    truss = next((element for element in config.stage_elements or []
                  if lamp.docked_to
                  and element.element_id == lamp.docked_to), None)
    if truss is not None and truss.layer == changes["layer"]:
        changes["z_height"] = height_on(truss, z_m)
    else:
        changes["docked_to"] = ""
        if layer is not None:
            changes["z_height"] = layer.z_height
    if "z_height" in changes:
        changes["z_uses_group_default"] = False
    return changes


def write(fixture, changes: dict) -> None:
    """The changes for an item of the plan, into a fixture itself."""
    for name, value in changes.items():
        setattr(fixture, "z" if name == "z_height" else name, value)


def layer_of_copy(config, active, copy, original) -> None:
    """The layer and height of a new copy while the layer ``active`` is
    edited (None: nothing to do). It goes on that layer, at its height, when
    it would be locked at once, or came off a truss and is on no layer now.
    One that only came off a truss of the active layer keeps its height: on
    a tower that is its own."""
    came_off = bool(original.layer and not copy.layer)
    if active and came_off and original.layer == active:
        copy.layer = active
    elif active and (came_off or locks(config, active, copy.layer)):
        write(copy, put_on(config, copy, copy.z, active))
