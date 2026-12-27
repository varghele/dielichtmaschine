"""The standalone viewer behind the TCP feed gets the rig as it is
patched now (code review 2026-12: #64, #77). Real server and a real client, on loopback."""
from __future__ import annotations

import json
import socket
import time

import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication

from config.models import StageLayer
from tests.e2e.conftest import TAB_FIXTURES, TAB_STAGE, goto_tab
from tests.e2e.test_output_follows_rig import make_config, open_config, par
from utils.tcp.server import VisualizerTCPServer


class Viewer:
    """The receiving end: the fixtures of the last message."""

    def __init__(self, port):
        self._socket = socket.create_connection(("127.0.0.1", port), 2.0)
        self._socket.settimeout(0.02)
        self._pending = b""
        self.fixtures = {}
        self.hidden = None

    def shows(self, expected, timeout=2.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            QApplication.processEvents()
            try:
                self._pending += self._socket.recv(65536)
            except TimeoutError:
                pass
            *lines, self._pending = self._pending.split(b"\n")
            for message in map(json.loads, filter(None, lines)):
                if message["type"] == "fixtures":
                    self.fixtures = {
                        f["name"]: (f["address"], f["artnet_universe"])
                        for f in message["fixtures"]}
                    self.hidden = message["hidden"]
            if self.fixtures == expected:
                return True
        return False

    def close(self):
        self._socket.close()


@pytest.fixture
def feed(main_window, monkeypatch):
    """The window with one PAR on 1.1; ``connect()`` is a viewer."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        feed_port = probe.getsockname()[1]
    monkeypatch.setattr(
        "gui.tabs.shows_tab.VisualizerTCPServer",
        lambda config, port: VisualizerTCPServer(config, feed_port))
    open_config(main_window, make_config([par("P1", 1)]))
    viewers = []

    def connect():
        viewers.append(Viewer(feed_port))
        return viewers[-1]
    main_window.connect_viewer = connect
    yield main_window
    for viewer in viewers:
        viewer.close()
    if main_window.shows_tab.tcp_server is not None:
        main_window.shows_tab.tcp_server.stop()
    if getattr(main_window, "_output_arbiter", None) is not None:
        main_window._output_arbiter.shutdown()


class TestPatchEdits:
    def test_an_address_typed_on_the_fixtures_tab(self, feed):
        feed.shows_tab.toggle_tcp()
        viewer = feed.connect_viewer()
        assert viewer.shows({"P1": (1, 0)})
        goto_tab(feed, TAB_FIXTURES)
        feed.fixtures_tab.table.selectRow(0)
        QApplication.processEvents()
        feed.fixtures_tab.insp_address.setValue(101)
        assert viewer.shows({"P1": (101, 0)})

    def test_an_artnet_number_from_the_setup_tab(self, feed, monkeypatch):
        monkeypatch.setattr("utils.artnet.arbiter.ArtNetSender", _NoSender)
        feed.shows_tab.toggle_tcp()
        viewer = feed.connect_viewer()
        assert viewer.shows({"P1": (1, 0)})
        feed.config.universes[1].output["parameters"]["universe"] = "7"
        feed._toggle_artnet()
        assert viewer.shows({"P1": (1, 7)})


class TestHiddenLayers:
    """The viewer window says that layers are hidden, so it is told."""

    def test_a_layer_hidden_and_shown_on_the_stage_tab(self, feed):
        config = make_config([par("P1", 1), par("P2", 11)])
        config.stage_layers = [StageLayer("Air", 4.0),
                               StageLayer("Ground", 0.0)]
        config.fixtures[1].layer = "Air"
        open_config(feed, config)
        feed.shows_tab.toggle_tcp()
        viewer = feed.connect_viewer()
        assert viewer.shows({"P1": (1, 0), "P2": (11, 0)})
        assert viewer.hidden == {"layers": 0, "fixtures": 0}
        goto_tab(feed, TAB_STAGE)
        rows = feed.stage_tab.layer_list
        row = next(rows.item(i) for i in range(rows.count())
                   if rows.item(i).data(Qt.ItemDataRole.UserRole) == "Air")
        row.setCheckState(Qt.CheckState.Unchecked)
        assert viewer.shows({"P1": (1, 0)})
        assert viewer.hidden == {"layers": 1, "fixtures": 1}
        row.setCheckState(Qt.CheckState.Checked)
        # The tab is left before the update is due.
        goto_tab(feed, TAB_FIXTURES)
        assert viewer.shows({"P1": (1, 0), "P2": (11, 0)})
        assert viewer.hidden == {"layers": 0, "fixtures": 0}


class TestProjectSwitch:
    """#77"""

    @staticmethod
    def _other(songs):
        config = make_config([par("X1", 51)])
        if not songs:
            config.songs.clear()
            config.setlist.entries.clear()
        return config

    @pytest.mark.parametrize("songs", [True, False])
    def test_while_the_feed_runs(self, feed, songs):
        feed.shows_tab.toggle_tcp()
        viewer = feed.connect_viewer()
        assert viewer.shows({"P1": (1, 0)})
        open_config(feed, self._other(songs))
        assert viewer.shows({"X1": (51, 0)})

    def test_while_it_is_stopped(self, feed):
        feed.shows_tab.toggle_tcp()
        feed.shows_tab.toggle_tcp()
        open_config(feed, self._other(songs=False))
        feed.shows_tab.toggle_tcp()
        assert feed.connect_viewer().shows({"X1": (51, 0)})


class _NoSender:
    def __init__(self, target_ip="", target_port=6454):
        self.target_ip = target_ip

    def send_dmx(self, *args, **kwargs):
        return True

    def close(self):
        pass
