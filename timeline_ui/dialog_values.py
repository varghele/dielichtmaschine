# timeline_ui/dialog_values.py
# How the block dialogs show a value and write it back


def changed_fields(opened_with: dict, shown: dict) -> dict:
    """The fields that differ from what the dialog showed when it opened,
    with their new value. It cannot show every value a block can hold
    (fractions of an intensity, an unlisted speed), so an untouched field
    is left alone. The dialog writes them all at once
    (utils.sublane_edit.apply_fields)."""
    return {name: value for name, value in shown.items()
            if value != opened_with[name]}


def link_slider(slider, spinbox, scale: int = 1) -> None:
    """Keep a slider and a decimal spinbox on the same value.

    The slider has whole steps, ``scale`` of them per unit. It follows a
    value in between (22.5 degrees) as closely as it can, and must not
    write its rounded position back into the spinbox.
    """
    def step(value: float) -> int:
        # round() first: 2.3 * 10 is 22.999999999999996
        return int(round(value * scale, 6))

    def on_slider(position: int) -> None:
        if step(spinbox.value()) != position:
            spinbox.setValue(position / scale)

    slider.valueChanged.connect(on_slider)
    spinbox.valueChanged.connect(lambda value: slider.setValue(step(value)))
