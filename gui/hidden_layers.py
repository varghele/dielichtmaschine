"""What the hidden stage layers take off the plan and the 3D previews, in
words. A hidden layer is only not drawn: its fixtures go on playing."""

from PyQt6.QtCore import QCoreApplication


def hidden_layer_names(config) -> list:
    return [layer.name for layer in config.stage_layers if not layer.visible]


def hidden_fixture_count(config) -> int:
    hidden = set(hidden_layer_names(config))
    return sum(f.layer in hidden for f in config.fixtures) if hidden else 0


def strike_hidden(action, layer) -> None:
    """An entry of a menu for a layer: struck out when that is hidden. What
    is put on it vanishes from the plan."""
    if not layer.visible:
        font = action.font()
        font.setStrikeOut(True)
        action.setFont(font)


def tick_layer(action, present: bool) -> None:
    """An entry of a menu to choose a layer: a tick when all that it is for
    is on that one now."""
    action.setCheckable(True)
    action.setChecked(present)


def hidden_layers_note(config) -> str:
    """The note beside a view of the stage, "" while nothing is hidden."""
    return hidden_note_text(len(hidden_layer_names(config)),
                            hidden_fixture_count(config))


def hidden_note_text(layers: int, fixtures: int) -> str:
    """The same from the numbers: the 3D window of its own has no project,
    only what the feed sends it."""
    if not layers:
        return ""
    if not fixtures:
        return QCoreApplication.translate(
            "HiddenLayers", "Hidden layers: {0}").format(layers)
    return QCoreApplication.translate(
        "HiddenLayers",
        "Hidden layers: {0} · Fixtures: {1} · DMX goes on").format(
            layers, fixtures)
