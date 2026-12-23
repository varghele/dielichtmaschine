"""Golden screenshot of the MIDI tab: the APC mini mk2 with its default
layout, a group selected, a colour and a fader in use, an effect queued,
one function whose group is gone, and four pads selected.

    QLC_REGEN_GOLDENS=1 pytest tests/visual/test_midi_tab_golden.py
"""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from copy import deepcopy

from tests.visual.harness import compare_to_golden
from tests.visual.test_live_tab_golden import scene_config     # noqa: F401


def test_midi_tab_golden(qapp, scene_config):       # noqa: F811
    from config.models import Riff
    from gui.tabs.live_tab import LiveTab
    from gui.tabs.midi_tab import MidiTab
    from gui.theme_manager import ThemeManager
    from riffs.riff_library import RiffLibrary
    from utils.app_settings import app_settings

    ThemeManager().apply(qapp, "dark")
    app_settings().remove("midi/board")
    live = LiveTab(scene_config)
    library = RiffLibrary()
    library.riffs = {f"intensity/{n}": Riff(name=n, category="intensity")
                     for n in ("Chase", "Pulse", "Wave")}
    live.set_effect_library(library)
    tab = MidiTab(scene_config, live)
    try:
        tab.update_from_config()
        key = tab.key
        layout = deepcopy(tab.midi.map(key))
        layout.pages[0]["pad.64"] = "flash:Old Group"
        tab.midi.set_map(key, layout)
        live.state.toggle_group("Movers")
        live.state.stage_colour("red")
        live.state.set_submaster("Movers", 55)
        live.state.enqueue("composite", "ballad", "Ballad")
        tab.setFixedSize(1280, 660)
        tab.refresh()
        tab.view.select([f"pad.{n}" for n in (19, 20, 21, 22)])
        compare_to_golden(tab.grab().toImage(), "midi_tab_dark")
    finally:
        tab.cleanup()
        tab.deleteLater()
        live.deleteLater()
