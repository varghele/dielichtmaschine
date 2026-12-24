"""Whether the window tells the output of every edit on the timeline
(TIMELINE_EDIT_LOCK). The output would find a forgotten one by itself, but
only after a moment (utils/frame_table/sources.TimelineSource)."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from PyQt6.QtCore import QEvent, QObject
from PyQt6.QtWidgets import QApplication

from config.models import Configuration, FixtureGroup
from tests.e2e.conftest import PAR_MFR, PAR_MODEL
from utils.artnet.arbiter import OutputArbiter
from utils.artnet.shows_artnet_controller import ShowsArtNetController
from utils.fixture_utils import get_cached_fixture_definitions
from utils.frame_table.table import FrameTable

EDITS = {QEvent.Type.MouseButtonPress, QEvent.Type.MouseMove,
         QEvent.Type.MouseButtonRelease, QEvent.Type.KeyPress}


class EditWatch(QObject):
    """An output that plays the lanes on the screen, whatever they are for,
    and looks before each click whether it missed something."""

    def __init__(self, tab):
        super().__init__()
        from tests.e2e.test_output_follows_rig import par
        lamp = par("Watched", 1)
        config = Configuration(fixtures=[lamp], universes={}, groups={
            "Pars": FixtureGroup("Pars", [lamp])})
        self.tab, self.missed = tab, []
        self.player = ShowsArtNetController(
            config, get_cached_fixture_definitions({(PAR_MFR, PAR_MODEL)}),
            arbiter=OutputArbiter(config, SimpleNamespace(
                send_dmx=lambda *args, **kwargs: True, close=lambda: None)))
        self.player._get_resolved_fixtures_cached = \
            lambda lane: ([lamp], None)
        table = FrameTable(config, self.player.arbiter._fixture_maps,
                           (self.player,))
        self.source = table.sources[0]
        self.edits = 0
        self.follow()

    def follow(self):
        self.player.light_lanes = [w.lane for w in self.tab.lane_widgets]
        self.source._sync()

    def look(self, what="the end of the test"):
        self.follow()
        wrong = [n for n in self.source._walk_all() if n is not None]
        if wrong:
            self.missed.append(what)
            self.source.blocks_changed(None)

    def eventFilter(self, _widget, event):
        if event.type() in EDITS:
            self.look(f"before {event.type().name}")
        return False


@pytest.fixture
def every_edit_is_told(tab):
    """Ask for it after the fixtures that change blocks themselves."""
    watch = EditWatch(tab)
    QApplication.instance().installEventFilter(watch)
    yield watch
    QApplication.instance().removeEventFilter(watch)
    watch.look()
    assert not watch.missed, watch.missed
