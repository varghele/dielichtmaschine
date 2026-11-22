# timeline_ui/fade_fields.py
"""Fade in / Fade out spin boxes for the dimmer and colour block dialogs
(v1.7 edge ramps, docs/timeline-ramps-plan.md D7).

The dialogs own the translated labels (pylupdate6 only sees literal
translate calls in their own contexts); this helper builds the two
seconds spin boxes, loads them from a block and writes them back with
the editor's clamp (the two fades never exceed the block together).
"""

from PyQt6.QtWidgets import QDoubleSpinBox

from utils import sublane_edit
from utils.timeline_edit_lock import TIMELINE_EDIT_LOCK


class FadeFields:
    """Two QDoubleSpinBoxes in seconds: ``fade_in`` and ``fade_out``."""

    def __init__(self, block):
        self.block = block
        duration = max(0.0, block.end_time - block.start_time)
        self.fade_in = self._spin(duration)
        self.fade_out = self._spin(duration)
        self.fade_in.setObjectName("FadeInSpin")
        self.fade_out.setObjectName("FadeOutSpin")

    @staticmethod
    def _spin(duration: float) -> QDoubleSpinBox:
        spin = QDoubleSpinBox()
        spin.setDecimals(2)
        spin.setSingleStep(0.1)
        spin.setRange(0.0, duration)
        spin.setSuffix(" s")
        return spin

    def load(self) -> None:
        self.fade_in.setValue(float(getattr(self.block, "ramp_in", 0.0) or 0.0))
        self.fade_out.setValue(float(getattr(self.block, "ramp_out", 0.0) or 0.0))

    def apply(self) -> None:
        """Write the fades to the block: the fade in as entered, the fade
        out clamped to what the fade in leaves of the block. Both fields
        change under TIMELINE_EDIT_LOCK, so a playback frame never sees
        the new fade in with the fade out still cleared."""
        block = self.block
        fade_in = self.fade_in.value()
        fade_out = self.fade_out.value()
        with TIMELINE_EDIT_LOCK:
            duration = max(0.0, block.end_time - block.start_time)
            block.ramp_in = max(0.0, min(fade_in, duration))
            block.ramp_out = 0.0
            sublane_edit.set_ramp(block, "out", fade_out)


def beat_seconds(bpm) -> float:
    """Length of one beat at ``bpm`` in seconds (0 when unknown)."""
    try:
        bpm = float(bpm)
    except (TypeError, ValueError):
        return 0.0
    return 60.0 / bpm if bpm > 0 else 0.0
