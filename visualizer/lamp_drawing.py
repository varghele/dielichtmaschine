"""Which of the two ways draws the lamps in 3D.

One by one (``renderer/fixtures.py``, the default) or equal lamps together
(``renderer/batched_fixtures.py``, much less work with many lamps). Chosen
with Settings > "Faster 3D view (trial)"; ``LAMP_DRAWING=batched`` or
``LAMP_DRAWING=single`` in the environment goes before the setting.
"""
import logging
import os
from typing import Optional

from utils.app_logging import warn_once

logger = logging.getLogger(__name__)

SETTING = "visualizer/faster_lamps"
VALUES = {"batched": True, "single": False}


def forced() -> Optional[bool]:
    """What the environment asks for; None: the setting decides."""
    from visualizer.renderer import fixtures
    value = os.environ.get("LAMP_DRAWING", "").strip().lower()
    if value and value not in VALUES:
        warn_once(logger, f"LAMP_DRAWING={value}", "LAMP_DRAWING=%s is not "
                  "known and is ignored. Possible: %s", value,
                  ", ".join(VALUES), exc_info=False)
    if not fixtures.USE_COMPOSABLE_RENDERER:
        if VALUES.get(value):
            warn_once(logger, "LAMP_DRAWING and legacy", "LAMP_DRAWING=%s "
                      "has no effect with FIXTURE_RENDERER=legacy", value,
                      exc_info=False)
        return False
    return VALUES.get(value)


def together() -> bool:
    """True when equal lamps are to be drawn together."""
    choice = forced()
    if choice is None:
        from utils.app_settings import app_settings
        choice = app_settings().value(SETTING, False, type=bool)
    return choice


def create_fixture_manager(ctx):
    """What draws the lamps, for the 3D views and the video export."""
    from visualizer.renderer.fixtures import FixtureManager
    if together():
        try:
            from visualizer.renderer.batched_fixtures import (
                BatchedFixtureManager)
            logger.info("3D view: equal lamps are drawn together")
            return BatchedFixtureManager(ctx)
        except Exception:
            logger.exception("The faster 3D view does not start, lamps are "
                             "drawn one by one")
    return FixtureManager(ctx)
