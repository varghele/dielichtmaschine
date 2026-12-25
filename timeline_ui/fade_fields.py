# timeline_ui/fade_fields.py
"""Fade in / Fade out spin boxes for the dimmer and colour block dialogs
(v1.7 edge ramps, docs/timeline-ramps-plan.md D7).

The dialogs own the translated labels (pylupdate6 only sees literal
translate calls in their own contexts); this helper builds the two
seconds spin boxes, loads them from a block and computes the values to
write with the editor's clamp (the two fades never exceed the block
together). ``kept_value`` is the shared rule of all four sublane block
dialogs for a spin box the user left alone.
"""

from PyQt6.QtWidgets import QDoubleSpinBox

from gui.widgets.decimal_spin_box import DecimalSpinBox
from utils import sublane_edit


class FadeFields:
    """Two DecimalSpinBoxes in seconds: ``fade_in`` and ``fade_out``."""

    def __init__(self, block):
        self.block = block
        duration = max(0.0, block.end_time - block.start_time)
        self.fade_in = self._spin(duration)
        self.fade_out = self._spin(duration)
        self.fade_in.setObjectName("FadeInSpin")
        self.fade_out.setObjectName("FadeOutSpin")

    @staticmethod
    def _spin(duration: float) -> DecimalSpinBox:
        spin = DecimalSpinBox()
        spin.setDecimals(2)
        spin.setSingleStep(0.1)
        spin.setRange(0.0, duration)
        spin.setSuffix(" s")
        return spin

    def load(self) -> None:
        self.fade_in.setValue(float(getattr(self.block, "ramp_in", 0.0) or 0.0))
        self.fade_out.setValue(float(getattr(self.block, "ramp_out", 0.0) or 0.0))

    def values(self) -> dict:
        """The ``ramp_in`` / ``ramp_out`` the dialog writes: the fade in
        as entered, the fade out clamped to what the fade in leaves of
        the block. Computed only; the dialog assigns them together with
        its other fields (utils.sublane_edit.apply_fields)."""
        return sublane_edit.dialog_fades(
            self.block,
            kept_value(self.fade_in, getattr(self.block, "ramp_in", 0.0) or 0.0),
            kept_value(self.fade_out, getattr(self.block, "ramp_out", 0.0) or 0.0))


def kept_value(spin, stored):
    """``stored`` when ``spin`` still shows it as loaded (an int spin box
    shows int(stored), a double one the value rounded to its decimals),
    else the spin box value. So an untouched field keeps its exact value
    on accept instead of being truncated to the widget's precision, and
    an accept that changes nothing writes nothing new (one undo step per
    real change)."""
    shown = spin.value()
    try:
        exact = float(stored)
    except (TypeError, ValueError):
        return shown
    if isinstance(spin, QDoubleSpinBox):
        decimals = spin.decimals()
        if round(exact, decimals) == round(shown, decimals):
            return stored
    elif int(exact) == shown:
        return stored
    return shown


def beat_seconds(bpm) -> float:
    """Length of one beat at ``bpm`` in seconds (0 when unknown)."""
    try:
        bpm = float(bpm)
    except (TypeError, ValueError):
        return 0.0
    return 60.0 / bpm if bpm > 0 else 0.0
