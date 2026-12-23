# timeline_ui/slider_link.py
# A slider beside a spinbox for the same value in the block dialogs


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
