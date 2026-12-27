"""What reaches the wire when the rig, the project or the other producer
changes while DMX output exists (code review 2026-12: #17, #18, #21,
#23, #58). Driven through the real MainWindow and its real 44 Hz loop;
only the socket is replaced, by one that remembers the last frame each
node holds, as a real node does.
"""
from __future__ import annotations

import time

import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

from config.models import (ColourBlock, Configuration, DimmerBlock, Fixture,
                           FixtureGroup, FixtureMode, LightBlock, LightLane,
                           MovementBlock, Setlist, SetlistEntry, Spot,
                           Universe)
from tests.e2e.conftest import (MH_MFR, MH_MODE_8CH, MH_MODEL, PAR_MFR,
                                PAR_MODE_6CH, PAR_MODEL, TAB_FIXTURES,
                                TAB_SHOWS, TAB_STAGE, goto_tab)
from tests.e2e.test_project_file_safety import make_song

TAB_LIVE = 6
MIRROR = "127.0.0.1"
LEVEL = 200      # the songs' dimmer level: neither off nor the idle floor


class Wire:
    """Every node's last frame, by (ip, ArtNet universe)."""

    def __init__(self):
        self.held = {}
        self.frames = 0
        self.seen = []

    def sender(self, target_ip="255.255.255.255", target_port=6454):
        return _Sender(self, target_ip)

    def lit(self):
        """(ip, universe, 1-based address) of every channel above 0."""
        return {(ip, u, ch + 1)
                for (ip, u), data in list(self.held.items())
                for ch, value in enumerate(data) if value and ip != MIRROR}

    def value(self, address, universe=0, ip="255.255.255.255"):
        return self.held.get((ip, universe), bytes(512))[address - 1]


class _Sender:
    def __init__(self, wire, target_ip):
        self.wire, self.target_ip = wire, target_ip

    def send_dmx(self, universe, data, force=False):
        self.wire.held[(self.target_ip, universe)] = bytes(data)
        self.wire.seen.append((self.target_ip, universe, bytes(data)))
        if self.target_ip != MIRROR:
            self.wire.frames += 1
        return True

    def close(self):
        pass


def wait_for(condition, timeout=3.0):
    deadline = time.monotonic() + timeout
    while not condition() and time.monotonic() < deadline:
        QApplication.processEvents()
        time.sleep(0.005)
    return condition()


def settle(wire, frames=6):
    """Let ``frames`` more packets go out (False: nothing is sent)."""
    target = wire.frames + frames
    return wait_for(lambda: wire.frames >= target, timeout=0.6)


def par(name, address, universe=1, group="Pars"):
    return Fixture(universe=universe, address=address, manufacturer=PAR_MFR,
                   model=PAR_MODEL, name=name, groups=[group],
                   current_mode=PAR_MODE_6CH, type="PAR",
                   available_modes=[FixtureMode(PAR_MODE_6CH, 6)])


def head(name, address, universe=1, group="Pars"):
    return Fixture(universe=universe, address=address, manufacturer=MH_MFR,
                   model=MH_MODEL, name=name, groups=[group],
                   current_mode=MH_MODE_8CH, type="MH",
                   available_modes=[FixtureMode(MH_MODE_8CH, 8)])


def make_config(fixtures, ip=""):
    """One song whose lane holds "Pars" at LEVEL red for 16 s."""
    config = Configuration(fixtures=list(fixtures), groups={}, universes={})
    for fixture in fixtures:
        for name in fixture.groups:
            config.groups.setdefault(
                name, FixtureGroup(name, [])).fixtures.append(fixture)
        config.universes[fixture.universe] = Universe(
            id=fixture.universe, name=f"U{fixture.universe}", output={
                "plugin": "ArtNet", "line": "0", "parameters": {
                    "ip": ip, "subnet": "0",
                    "universe": str(fixture.universe - 1)}})
    song = make_song("Song")
    block = LightBlock(start_time=0.0, end_time=16.0, effect_name="")
    block.dimmer_blocks.append(DimmerBlock(0.0, 16.0, intensity=LEVEL))
    block.colour_blocks.append(ColourBlock(0.0, 16.0, red=255.0))
    song.timeline_data.lanes = [LightLane(
        name="Lane", fixture_targets=["Pars"], light_blocks=[block])]
    config.songs = {"Song": song}
    config.setlist = Setlist(entries=[SetlistEntry(song="Song")])
    return config


def open_config(window, config):
    window.config = config
    window._rebind_tabs_to_config()
    QApplication.processEvents()


@pytest.fixture
def wire(monkeypatch):
    wire = Wire()
    monkeypatch.setattr("utils.artnet.arbiter.ArtNetSender", wire.sender)
    return wire


@pytest.fixture
def rig(main_window, wire):
    """One PAR on 1.1, on the Shows tab, OUTPUT at its default (on with
    the first PLAY)."""
    open_config(main_window, make_config([par("P1", 1)]))
    main_window.shows_tab.artnet_enabled = True
    goto_tab(main_window, TAB_SHOWS)
    yield main_window
    if getattr(main_window, "_output_arbiter", None) is not None:
        main_window._output_arbiter.shutdown()


def play(window):
    window.shows_tab.play_btn.click()
    assert window.shows_tab.is_playing


def output_readout(window):
    window._update_toolbar_status()
    return window.artnet_status_indicator.text()


@pytest.fixture
def audio_input(monkeypatch):
    fake_audio_input(monkeypatch)


def fake_audio_input(monkeypatch):
    """An input device that opens, so START runs the real Auto engine."""
    from audio.ring_buffer import AudioRingBuffer

    class Input:
        sample_rate, channels = 44100, 1

        def __init__(self, *a, **k):
            self.ring_buffer = AudioRingBuffer()

        def initialize(self, device_index=None): return True
        def start(self): return True
        def stop(self): pass
        def cleanup(self): pass
        def is_active(self): return True
        def raw_peak(self): return 0.0
        def gain(self): return 1.0
        def set_gain(self, gain): pass
    monkeypatch.setattr("gui.tabs.auto_tab.LiveAudioInput", Input)


def start_auto(window, ip="10.0.0.9"):
    tab = window.auto_tab
    tab.update_from_config()
    if tab._input_device_combo.count() == 0:
        tab._input_device_combo.addItem("Input", 0)
    tab._input_device_combo.setCurrentIndex(0)
    tab._ip_input.setText(ip)
    tab._start_btn.click()
    return tab._is_running


class TestAutoAndOutputShareTheLoop:
    """#18: a producer never stops a loop somebody else still needs."""

    def test_show_plays_after_auto_was_stopped(self, rig, wire, audio_input):
        play(rig)
        assert wait_for(lambda: wire.value(1) == LEVEL)
        rig.shows_tab.stop_btn.click()
        assert start_auto(rig)
        # The project's own node must not hold the last frame meanwhile.
        assert wait_for(lambda: wire.value(1) == 0)
        rig.auto_tab._stop_btn.click()

        assert output_readout(rig) == "ON"
        play(rig)
        assert wait_for(lambda: wire.value(1) == LEVEL)
        assert settle(wire)
        assert {ip for ip, _u, _a in wire.lit()} == {"255.255.255.255"}

    def test_live_busk_survives_auto_stop(self, rig, wire, audio_input):
        rig._toggle_artnet()
        goto_tab(rig, TAB_LIVE)
        assert start_auto(rig)
        rig.auto_tab._stop_btn.click()
        wire.held.clear()
        rig.live_tab.state.set_selection(["Pars"])
        rig.live_tab.state.stage_colour("red")
        assert wait_for(lambda: wire.value(2) == 255)

    def test_auto_alone_stops_the_output_it_started(
            self, rig, wire, audio_input):
        assert start_auto(rig)
        assert output_readout(rig) == "ON"
        rig.auto_tab._stop_btn.click()
        assert output_readout(rig) == "OFF"
        assert not settle(wire)
        assert not wire.lit()

    def test_output_switched_on_during_a_show_outlives_auto_start_order(
            self, rig, wire, audio_input):
        """Auto started the loop, PLAY then switched OUTPUT on."""
        assert start_auto(rig)
        rig.shows_tab.show_error = lambda *a: None   # "DMX output busy"
        play(rig)
        rig.shows_tab.stop_btn.click()
        rig.auto_tab._stop_btn.click()
        assert output_readout(rig) == "ON"
        assert settle(wire)

    def test_output_button_while_auto_streams(self, rig, wire, audio_input):
        """OUTPUT off leaves Auto running, says so, and is off once Auto
        stops; one press then switches it on again."""
        rig._toggle_artnet()
        assert start_auto(rig)
        rig._toggle_artnet()
        assert output_readout(rig) == "ON"           # Auto still sends
        assert settle(wire)
        assert "Auto" in rig.artnet_toggle_btn.toolTip()
        assert "Auto" in rig.statusBar().currentMessage()
        rig.auto_tab._stop_btn.click()
        assert output_readout(rig) == "OFF"
        assert not settle(wire)
        rig._toggle_artnet()
        assert output_readout(rig) == "ON"
        assert settle(wire)

    def test_refused_auto_start_leaves_the_show_alone(
            self, rig, wire, audio_input):
        play(rig)
        assert wait_for(lambda: wire.value(1) == LEVEL)
        rig.auto_tab.show_error = lambda *a: None
        wire.seen.clear()
        previews = len(rig.shows_tab.embedded_visualizer.fed)
        assert not start_auto(rig)
        assert settle(wire)
        sent = [f for f in wire.seen if f[0] != MIRROR]
        assert {(ip, data[0]) for ip, _u, data in sent} == {
            ("255.255.255.255", LEVEL)}
        assert len(rig.shows_tab.embedded_visualizer.fed) > previews

    def test_timeline_preview_is_fed_again_after_auto(
            self, rig, wire, audio_input):
        play(rig)
        rig.shows_tab.stop_btn.click()
        start_auto(rig)
        rig.auto_tab._stop_btn.click()
        play(rig)
        rig.shows_tab.embedded_visualizer.fed.clear()
        assert settle(wire)
        assert rig.shows_tab.embedded_visualizer.fed

    def test_auto_leaves_nothing_of_its_routing_behind(
            self, rig, wire, audio_input):
        """#25: node, universe number, mirror and preview, with nothing
        played afterwards."""
        rig._toggle_artnet()
        goto_tab(rig, 5)
        rig.auto_tab._mirror_checkbox.setChecked(False)
        rig.auto_tab._universe_table.item(0, 1).setText("5")
        assert start_auto(rig)
        wire.seen.clear()
        assert settle(wire)
        assert {f[:2] for f in wire.seen} == {("10.0.0.9", 5)}
        rig.auto_tab._stop_btn.click()
        goto_tab(rig, TAB_SHOWS)
        rig.shows_tab.embedded_visualizer.fed.clear()
        wire.seen.clear()
        assert settle(wire)
        assert {f[:2] for f in wire.seen} == {
            ("255.255.255.255", 0), (MIRROR, 0)}
        assert rig.shows_tab.embedded_visualizer.fed

    def test_refused_auto_start_leaves_the_mirror_on(
            self, rig, wire, audio_input, monkeypatch):
        play(rig)
        rig.auto_tab.show_error = lambda *a: None
        rig.auto_tab._mirror_checkbox.setChecked(False)
        switched = []
        arbiter = rig._output_arbiter
        real = arbiter.set_broadcast_mirror
        monkeypatch.setattr(arbiter, "set_broadcast_mirror",
                            lambda on, **k: (switched.append(on), real(on)))
        assert not start_auto(rig)
        assert False not in switched

    def test_song_refused_by_auto_joins_when_auto_stops(
            self, rig, wire, audio_input):
        """The "DMX output busy" message promises exactly this."""
        assert start_auto(rig)
        rig.shows_tab.show_error = lambda *a: None
        play(rig)
        rig.auto_tab._stop_btn.click()
        assert rig.shows_tab.is_playing
        assert wait_for(lambda: wire.value(1) == LEVEL)
        wire.seen.clear()
        assert settle(wire)
        assert {f[2][0] for f in wire.seen} == {LEVEL}

    def test_auto_stop_leaves_a_song_out_whose_output_is_off(
            self, rig, wire, audio_input):
        assert start_auto(rig)
        rig.shows_tab.show_error = lambda *a: None
        play(rig)
        rig._toggle_artnet()                         # OUTPUT off
        rig.auto_tab._stop_btn.click()
        assert output_readout(rig) == "OFF"
        assert not settle(wire)


class TestOutputOnMidSong:
    """#21: switching OUTPUT on joins the running song at once."""

    def test_off_and_on_again(self, rig, wire):
        play(rig)
        assert wait_for(lambda: wire.value(1) == LEVEL)
        rig._toggle_artnet()
        assert wait_for(lambda: wire.value(1) == 0)
        wire.seen.clear()
        rig._toggle_artnet()
        assert settle(wire)
        # Not even one frame of the full-white idle look.
        assert {f[2][0] for f in wire.seen} == {LEVEL}

    def test_on_after_the_song_started(self, rig, wire):
        rig.shows_tab.artnet_enabled = False
        play(rig)
        rig.shows_tab._seek_to(3.0)
        assert not settle(wire)
        rig._toggle_artnet()
        assert settle(wire)
        assert {f[2][0] for f in wire.seen} == {LEVEL}
        assert rig.shows_tab.artnet_controller.current_time >= 3.0

    def test_off_and_on_while_paused_holds_the_look(self, rig, wire):
        play(rig)
        assert wait_for(lambda: wire.value(1) == LEVEL)
        rig.shows_tab.play_btn.click()               # pause
        rig._toggle_artnet()
        assert wait_for(lambda: wire.value(1) == 0)
        rig._toggle_artnet()
        wire.seen.clear()
        assert settle(wire)
        assert {f[2][0] for f in wire.seen} == {LEVEL}
        rig._toggle_artnet()
        rig.shows_tab.stop_btn.click()
        rig._toggle_artnet()                         # stopped: idle look
        assert wait_for(lambda: wire.value(1) == 255)
        assert rig._output_arbiter.playback_slot_owner() is None

    @pytest.mark.parametrize("held_by", ["nobody", "auto"])
    def test_first_on_while_paused_holds_the_look(
            self, rig, wire, audio_input, held_by):
        """The song never played to the rig: OUTPUT was off, or Auto had
        it. It holds its look all the same, not the idle look."""
        tab = rig.shows_tab
        tab.show_error = lambda *a: None             # "DMX output busy"
        if held_by == "auto":
            assert start_auto(rig)
        else:
            tab.artnet_enabled = False
        play(rig)
        tab.play_btn.click()                         # pause
        wire.seen.clear()
        if held_by == "auto":
            rig.auto_tab._stop_btn.click()
        else:
            rig._toggle_artnet()
        assert wait_for(lambda: wire.value(1) == LEVEL)
        assert wire.value(2) == 255 and wire.value(3) == 0      # red
        if held_by == "nobody":
            assert {f[2][0] for f in wire.seen} == {LEVEL}
        tab.stop_btn.click()
        assert wait_for(lambda: wire.value(1) == 255)
        assert rig._output_arbiter.playback_slot_owner() is None

    def test_lane_removed_while_the_output_was_off(self, rig, wire):
        play(rig)
        assert wait_for(lambda: wire.value(1) == LEVEL)
        rig._toggle_artnet()
        tab = rig.shows_tab
        tab._remove_lane_widget(tab.lane_widgets[0])
        rig._toggle_artnet()
        assert settle(wire)
        assert not wire.lit()

    @pytest.mark.parametrize("silence", ["remove", "mute"])
    def test_lane_silenced_mid_block_lets_go(self, rig, wire, silence):
        play(rig)
        assert wait_for(lambda: wire.value(1) == LEVEL)
        tab = rig.shows_tab
        if silence == "remove":
            tab._remove_lane_widget(tab.lane_widgets[0])
        else:
            tab.lane_widgets[0].mute_button.click()
        assert wait_for(lambda: wire.value(1) == 0)

    def test_song_without_a_timeline_plays_no_other_songs_lanes(
            self, rig, wire):
        empty = make_song("Empty")
        empty.timeline_data = None
        rig.config.songs["Empty"] = empty
        play(rig)
        assert wait_for(lambda: wire.value(1) == LEVEL)
        rig.shows_tab._load_show("Empty")
        play(rig)
        wire.seen.clear()
        assert settle(wire)
        assert LEVEL not in {f[2][0] for f in wire.seen}

    def test_on_with_nothing_playing_shows_the_idle_look(self, rig, wire):
        rig._toggle_artnet()
        assert wait_for(lambda: wire.value(1) == 255)


class TestRigEditsReachTheOutput:
    """#23, #58: the output follows every rig edit; addresses that are
    no longer patched go dark."""

    @pytest.fixture
    def playing(self, rig, wire):
        play(rig)
        assert wait_for(lambda: wire.value(1) == LEVEL)
        return rig

    def _select(self, window, row=0):
        goto_tab(window, TAB_FIXTURES)
        window.fixtures_tab.update_from_config(force=True)
        window.fixtures_tab.table.selectRow(row)
        QApplication.processEvents()
        return window.fixtures_tab

    def _replay(self, window):
        goto_tab(window, TAB_SHOWS)
        play(window)

    def test_address_typed_in_the_inspector(self, playing, wire):
        # Leaving the Shows tab pauses: the held frame must move too.
        tab = self._select(playing)
        for typed in (4, 40, 400):
            tab.insp_address.setValue(typed)
        assert wait_for(lambda: wire.value(400) == LEVEL)
        assert settle(wire)
        assert all(400 <= a <= 405 for _i, _u, a in wire.lit())
        self._replay(playing)
        assert settle(wire)
        assert wire.value(400) == LEVEL and wire.value(1) == 0

    def test_idle_look_follows_the_address(self, rig, wire):
        rig._toggle_artnet()
        assert wait_for(lambda: wire.value(1) == 255)
        self._select(rig).insp_address.setValue(100)
        assert wait_for(
            lambda: wire.value(100) == 255 and wire.value(1) == 0)

    def test_address_then_straight_back_to_play(self, playing, wire):
        self._select(playing).insp_address.setValue(50)
        self._replay(playing)
        assert wait_for(
            lambda: wire.value(50) == LEVEL and wire.value(1) == 0)

    def test_compact_addresses(self, main_window, wire):
        open_config(main_window, make_config([par("P1", 31)]))
        main_window.shows_tab.artnet_enabled = True
        goto_tab(main_window, TAB_SHOWS)
        play(main_window)
        assert wait_for(lambda: wire.value(31) == LEVEL)
        self._select(main_window)._compact_addresses()
        assert wait_for(
            lambda: wire.value(1) == LEVEL and wire.value(31) == 0)

    def test_universe(self, playing, wire):
        self._select(playing).insp_universe.setValue(3)
        assert wait_for(lambda: wire.value(1, universe=2) == LEVEL)
        assert settle(wire)
        assert {u for _i, u, _a in wire.lit()} == {2}

    @pytest.mark.parametrize("by", ["output", "play"])
    def test_target_ip_from_the_next_output_or_play(self, playing, wire, by):
        playing.shows_tab.stop_btn.click()
        playing.config_tab._selected_id = 1
        playing.config_tab._on_param_edited("ip", "10.2.2.2")
        if by == "output":
            playing._toggle_artnet()
            playing._toggle_artnet()
            level = 255
        else:
            play(playing)
            level = LEVEL
        assert wait_for(lambda: wire.value(1, ip="10.2.2.2") == level)
        assert settle(wire)
        assert {ip for ip, _u, _a in wire.lit()} == {"10.2.2.2"}

    def test_renamed_fixture_stays_lit(self, playing, wire):
        editor = self._select(playing).insp_name
        editor.selectAll()
        QTest.keyClicks(editor, "Renamed")
        QTest.keyClick(editor, Qt.Key.Key_Return)
        assert wait_for(lambda: "Renamed" in
                        playing._output_arbiter._fixture_maps)
        self._replay(playing)
        assert settle(wire)
        assert wire.value(1) == LEVEL

    def test_undo_of_a_name_lights_the_same_lamp_again(
            self, main_window, wire):
        """Two lamps on one place are in the order of their names, and the
        lane is on the first of the group."""
        config = make_config([par("P1", 1), par("P2", 11)])
        config.groups["Pars"].order_mode = "spatial"
        config.songs["Song"].timeline_data.lanes[0].fixture_targets = [
            "Pars:0"]
        open_config(main_window, config)
        main_window.shows_tab.artnet_enabled = True
        goto_tab(main_window, TAB_SHOWS)
        play(main_window)
        assert wait_for(
            lambda: wire.value(1) == LEVEL and wire.value(11) == 0)
        editor = self._select(main_window).insp_name
        editor.selectAll()
        QTest.keyClicks(editor, "Zed")
        QTest.keyClick(editor, Qt.Key.Key_Return)
        main_window._write_tabs_to_config()
        main_window.on_groups_changed()
        assert wait_for(
            lambda: wire.value(11) == LEVEL and wire.value(1) == 0)
        main_window.rig_undo.undo()
        assert wait_for(
            lambda: wire.value(1) == LEVEL and wire.value(11) == 0)

    def test_new_model_joins_the_running_lane(self, playing, wire):
        """The head's model was not in the project when the output
        controller was built (#23)."""
        config = playing.config
        spot = head("H1", 101)
        config.fixtures.append(spot)
        config.groups["Pars"].fixtures.append(spot)
        playing.on_groups_changed()
        assert wait_for(lambda: wire.value(104) == LEVEL)

    def test_removed_fixture_goes_dark(self, main_window, wire):
        open_config(main_window, make_config([par("P1", 1), par("P2", 11)]))
        main_window.shows_tab.artnet_enabled = True
        goto_tab(main_window, TAB_SHOWS)
        play(main_window)
        assert wait_for(lambda: wire.value(11) == LEVEL)
        self._select(main_window, row=1).delete_fixtures(
            [main_window.config.fixtures[1]])
        assert wait_for(lambda: wire.value(11) == 0)
        assert settle(wire)
        assert wire.value(1) == LEVEL
        assert all(a <= 6 for _i, _u, a in wire.lit())

    def test_live_pattern_follows_the_address_in_phase(
            self, output_in_the_window, rig, wire):
        rig._toggle_artnet()
        goto_tab(rig, TAB_LIVE)
        state = rig.live_tab.state
        state.set_selection(["Pars"])
        state.stage_intensity(_dimmer_riff(rig))
        slot = "intensity:Pars"
        assert wait_for(lambda: wire.lit())
        assert wait_for(
            lambda: rig._live_engine._slots[slot].beat_pos > 0.2)
        before = rig._live_engine._slots[slot].beat_pos
        rig.config.fixtures[0].address = 200
        rig.on_groups_changed()
        assert rig._live_engine._slots[slot].beat_pos >= before
        assert settle(wire)
        assert wait_for(lambda: wire.lit())
        assert all(200 <= a <= 205 for _i, _u, a in wire.lit())

    def test_auto_follows_the_address(self, rig, wire, audio_input):
        open_config(rig, make_config([head("H1", 1)]))
        goto_tab(rig, TAB_LIVE)      # no idle look: only Auto's channels
        assert start_auto(rig)
        ip = "10.0.0.9"
        assert wait_for(lambda: wire.value(5, ip=ip) == 255)   # shutter
        rig.config.fixtures[0].address = 200
        rig.on_groups_changed()
        assert wait_for(lambda: wire.value(204, ip=ip) == 255)
        assert settle(wire)
        assert all(a >= 200 for _i, _u, a in wire.lit())
        rig.auto_tab._stop_btn.click()

    def test_edits_that_leave_the_patch_alone_rebuild_nothing(
            self, playing, monkeypatch):
        from utils.artnet.dmx_manager import FixtureChannelMap
        built = []
        real = FixtureChannelMap.__init__
        monkeypatch.setattr(
            FixtureChannelMap, "__init__",
            lambda self, *a: (built.append(1), real(self, *a))[1])
        playing.on_groups_changed()
        built.clear()
        playing.on_groups_changed()
        assert not built


def _dimmer_riff(window):
    """The key of an intensity riff of the bundled library."""
    library = window.live_tab._resolve_effect_library()
    return next(key for key, riff in sorted(library.riffs.items())
                if key.startswith("intensity/") and riff.dimmer_blocks)


class TestOpeningAnotherProject:
    """#17: the show stops, the old rig goes dark, the output belongs to
    the new project. OUTPUT is off until the user switches it on."""

    NEW_IP = "10.1.1.1"

    def _other(self):
        return make_config([head("H1", 101, universe=2)], ip=self.NEW_IP)

    def test_while_stopped_then_play(self, rig, wire):
        play(rig)
        rig.shows_tab.stop_btn.click()
        open_config(rig, self._other())
        rig._toggle_artnet()
        play(rig)
        assert wait_for(
            lambda: wire.value(104, universe=1, ip=self.NEW_IP) == LEVEL)
        assert settle(wire)
        assert {(ip, u) for ip, u, _a in wire.lit()} == {(self.NEW_IP, 1)}

    def test_while_playing(self, rig, wire):
        play(rig)
        assert wait_for(lambda: wire.value(1) == LEVEL)
        open_config(rig, self._other())
        assert not rig.shows_tab.is_playing
        assert rig._output_arbiter.playback_slot_owner() is None
        self._assert_off_and_said(rig, wire)
        # PLAY alone does not light the new rig, as after OUTPUT off.
        play(rig)
        assert not settle(wire)
        assert output_readout(rig) == "OFF"
        rig.shows_tab.stop_btn.click()
        rig.artnet_toggle_btn.click()
        assert output_readout(rig) == "ON"
        assert "OUTPUT is off" not in rig.statusBar().currentMessage()
        assert wait_for(
            lambda: wire.value(104, universe=1, ip=self.NEW_IP) == 255)
        assert settle(wire)
        assert {(ip, u) for ip, u, _a in wire.lit()} == {(self.NEW_IP, 1)}

    def _assert_off_and_said(self, window, wire):
        """Switch, readout and arbiter agree, nothing is sent, the rig is
        dark and the status bar says why."""
        assert not window._output_arbiter.running
        assert not window.shows_tab.output_on()
        assert window.artnet_status_indicator.text() == "OFF"
        assert window.artnet_toggle_btn.property("status") == "off"
        assert "OUTPUT is off" in window.statusBar().currentMessage()
        assert not settle(wire)
        assert not wire.lit()

    @pytest.mark.parametrize("way", ["open", "recover", "import"])
    def test_every_way_in_switches_output_off(
            self, rig, wire, monkeypatch, tmp_path, way):
        from PyQt6.QtWidgets import QFileDialog, QMessageBox

        path = tmp_path / "other.lms"
        self._other().save(str(path))
        rig.artnet_toggle_btn.click()
        assert wait_for(lambda: wire.lit())
        if way == "open":
            rig._pending_config_path = str(path)
            rig._do_load_configuration()
        elif way == "recover":
            # Only an empty session is offered the recovery.
            rig.config_path, rig.config = None, Configuration(universes={})
            monkeypatch.setattr("utils.autosave.find_recoverable",
                                lambda *a: str(path))
            monkeypatch.setattr(QMessageBox, "question", lambda *a, **k:
                                QMessageBox.StandardButton.Yes)
            rig._offer_launch_recovery()
        else:
            monkeypatch.setattr(QFileDialog, "getOpenFileName",
                                lambda *a, **k: (str(path), ""))
            monkeypatch.setattr(rig, "_confirm_replace_project",
                                lambda *a: True)
            monkeypatch.setattr(Configuration, "from_workspace",
                                lambda *a: Configuration.load(str(path)))
            monkeypatch.setattr(QMessageBox, "information",
                                lambda *a, **k: None)
            rig.import_workspace()
        assert [f.name for f in rig.config.fixtures] == ["H1"]
        self._assert_off_and_said(rig, wire)

    def test_no_white_flash_on_the_old_rig(self, rig, wire, monkeypatch):
        """However long the teardown takes, the old rig goes from the
        show straight to dark."""
        play(rig)
        assert wait_for(lambda: wire.value(1) == LEVEL)
        real = rig.shows_tab._seek_to
        monkeypatch.setattr(rig.shows_tab, "_seek_to",
                            lambda t: (time.sleep(0.08), real(t)))
        wire.seen.clear()
        open_config(rig, self._other())
        old = {data[0] for ip, u, data in wire.seen
               if (ip, u) == ("255.255.255.255", 0)}
        assert old <= {LEVEL, 0} and 0 in old

    def test_output_off_stays_off(self, rig, wire):
        play(rig)
        rig.shows_tab.stop_btn.click()
        rig._toggle_artnet()
        open_config(rig, self._other())
        assert output_readout(rig) == "OFF"
        assert not rig.statusBar().currentMessage()
        assert not settle(wire)
        assert not wire.lit()

    def test_empty_project_leaves_nothing_lit(self, rig, wire):
        rig._toggle_artnet()
        assert wait_for(lambda: wire.lit())
        open_config(rig, Configuration(fixtures=[], groups={}, universes={}))
        settle(wire)
        assert not wire.lit()

    def test_running_auto_stops(self, rig, wire, audio_input):
        assert start_auto(rig)
        assert wait_for(lambda: wire.lit())
        open_config(rig, self._other())
        self._assert_off_and_said(rig, wire)
        assert not rig.auto_tab._is_running
        assert rig.auto_tab._start_btn.isEnabled()
        assert output_readout(rig) == "OFF"
        assert not settle(wire)
        assert not wire.lit()

    def test_live_pattern_moves_to_the_new_rig(self, rig, wire):
        rig._toggle_artnet()
        goto_tab(rig, TAB_LIVE)
        state = rig.live_tab.state
        state.set_selection(["Pars"])
        state.stage_intensity(_dimmer_riff(rig))
        assert wait_for(lambda: wire.lit())
        open_config(rig, self._other())
        rig._toggle_artnet()
        assert wait_for(
            lambda: wire.value(104, universe=1, ip=self.NEW_IP) > 0)
        assert settle(wire)
        assert {(ip, u) for ip, u, _a in wire.lit()} <= {(self.NEW_IP, 1)}

    def test_armed_chase_is_disarmed(self, rig, wire, monkeypatch):
        class Service:
            device_hint = ""
            def start(self): return True
            def stop(self): pass
            def detected_rate(self): return None
            def position(self): return None
            def state(self): return "no_signal"
        monkeypatch.setattr(rig, "ltc_service", Service)
        assert rig.arm_ltc_chase()
        open_config(rig, self._other())
        assert not rig.ltc_chase_armed()
        assert rig.shows_tab.play_btn.isEnabled()


class TestConfiguredUniverseNumber:
    """#24: every producer sends the ArtNet universe number set in the
    Setup tab, to the node and to the loopback mirror."""

    BROADCAST = "255.255.255.255"

    def _set_number(self, window, text, universe=1):
        goto_tab(window, 0)
        tab = window.config_tab
        tab._on_card_clicked(universe)
        tab.artnet_universe.selectAll()
        QTest.keyClicks(tab.artnet_universe, text)

    @staticmethod
    def _sent(wire):
        """(ip, universe) of everything sent from here on."""
        wire.seen.clear()
        assert settle(wire)
        return {(ip, u) for ip, u, _data in wire.seen}

    def test_timeline_and_mirror(self, rig, wire):
        self._set_number(rig, "4")
        goto_tab(rig, TAB_SHOWS)
        play(rig)
        assert wait_for(lambda: wire.value(1, universe=4) == LEVEL)
        assert self._sent(wire) == {(self.BROADCAST, 4), (MIRROR, 4)}

    def test_subnet_counts_16(self, rig, wire):
        self._set_number(rig, "2")
        rig.config_tab.artnet_subnet.selectAll()
        QTest.keyClicks(rig.config_tab.artnet_subnet, "1")
        rig._toggle_artnet()
        assert self._sent(wire) == {(self.BROADCAST, 18), (MIRROR, 18)}

    def test_the_old_number_goes_dark(self, rig, wire):
        play(rig)
        assert wait_for(lambda: wire.value(1) == LEVEL)
        self._set_number(rig, "4")
        goto_tab(rig, TAB_SHOWS)
        play(rig)
        assert wait_for(lambda: wire.value(1, universe=4) == LEVEL)
        assert wire.value(1, universe=0) == 0

    def test_auto(self, rig, wire, audio_input):
        self._set_number(rig, "4")
        goto_tab(rig, 5)
        assert start_auto(rig)
        assert self._sent(wire) == {("10.0.0.9", 4), (MIRROR, 4)}
        rig.auto_tab._stop_btn.click()

    def test_auto_keeps_a_number_of_its_own(self, rig, wire, audio_input):
        self._set_number(rig, "4")
        goto_tab(rig, 5)
        rig.auto_tab._universe_table.item(0, 1).setText("7")
        rig.auto_tab.update_from_config()
        assert start_auto(rig)
        # The viewer still listens on the project's number.
        assert self._sent(wire) == {("10.0.0.9", 7), (MIRROR, 4)}
        rig.auto_tab._stop_btn.click()

    def test_preflight_of_the_open_project(self, rig, wire):
        self._set_number(rig, "4")
        self._drive(rig, rig.config)
        assert self._sent(wire) == {(self.BROADCAST, 4), (MIRROR, 4)}

    def test_preflight_of_a_venue_file(self, rig, wire):
        """It drives the venue's node and numbers, then hands back."""
        rig._toggle_artnet()
        venue = make_config([par("V1", 1)], ip="10.5.5.5")
        venue.universes[1].output["parameters"]["universe"] = "9"
        dialog = self._drive(rig, venue)
        assert self._sent(wire) == {("10.5.5.5", 9), (MIRROR, 0)}
        dialog.drive_btn.setChecked(False)      # the next item
        dialog.drive_btn.setChecked(True)
        assert self._sent(wire) == {("10.5.5.5", 9), (MIRROR, 0)}
        dialog.done(0)
        assert self._sent(wire) == {(self.BROADCAST, 0), (MIRROR, 0)}

    def test_a_number_typed_while_output_streams(self, rig, wire):
        """The viewer is told it on leaving the tab, and the mirror
        changes with it; the node follows with the next PLAY."""
        rig._toggle_artnet()
        self._set_number(rig, "4")
        assert self._sent(wire) == {(self.BROADCAST, 0), (MIRROR, 0)}
        goto_tab(rig, TAB_SHOWS)
        assert self._sent(wire) == {(self.BROADCAST, 0), (MIRROR, 4)}

    def _drive(self, window, config):
        from gui.dialogs.preflight_dialog import PreflightDialog
        dialog = PreflightDialog(config, parent=window,
                                 arbiter_provider=window.output_arbiter)
        dialog.drive_btn.setChecked(True)
        assert dialog.layer.attached
        return dialog

    def test_a_fixture_moved_to_another_universe(self, rig, wire):
        rig.config.universes[3] = Universe(id=3, name="U3", output={
            "plugin": "ArtNet", "line": "0", "parameters": {
                "ip": "", "subnet": "0", "universe": "11"}})
        play(rig)
        rig.config.fixtures[0].universe = 3
        rig.on_groups_changed()
        assert wait_for(lambda: wire.value(1, universe=11) == LEVEL)

    def test_picking_artnet_numbers_each_universe(self, rig, wire):
        rig.config_tab._add_universe()
        rig.config_tab._on_protocol_selected("ArtNet")
        assert rig.config_tab.artnet_universe.text() == "1"
        rig._toggle_artnet()
        assert {u for _ip, u in self._sent(wire)} == {0, 1}


class TestLiveEffectsFollow:
    """#28: a running Live pattern or shape drives the rig as it is."""

    @pytest.fixture
    def busking(self, rig, wire):
        """Two heads; a pattern and a shape on them, output on."""
        open_config(rig, make_config([head("H1", 1), head("H2", 21)]))
        rig._toggle_artnet()
        goto_tab(rig, TAB_LIVE)
        state = rig.live_tab.state
        state.set_selection(["Pars"])
        state.stage_intensity(_dimmer_riff(rig))
        state.stage_shape("circle")
        assert settle(wire)
        assert set(self._slots(rig)) == {"intensity:Pars", "movement:Pars"}
        return rig

    @staticmethod
    def _slots(window):
        engine = window._live_engine
        return {name: engine._slots[name] for name in engine._slots
                if engine.is_active(name)}

    def test_another_project_without_the_group(self, busking, wire):
        other = make_config([head("X1", 101, group="Other")])
        open_config(busking, other)
        busking._toggle_artnet()
        assert self._slots(busking) == {}
        assert busking._live_engine.render(time.monotonic()) == {}
        wire.held.clear()
        assert settle(wire)
        assert wire.value(104) == 0         # the head's dimmer

    def test_another_project_with_the_same_group(self, busking, wire):
        other = make_config([head("X1", 101)])
        open_config(busking, other)
        busking._toggle_artnet()
        for slot in self._slots(busking).values():
            assert _slot_fixtures(slot) <= {id(f) for f in other.fixtures}
        wire.held.clear()
        assert settle(wire)
        assert all(101 <= a <= 108 for _i, _u, a in wire.lit())

    def test_mode_change(self, busking, wire):
        for fixture in busking.config.fixtures:
            fixture.current_mode = "11 Channel"
        busking.on_groups_changed()
        assert len(self._slots(busking)) == 2
        for slot in self._slots(busking).values():
            assert {m.mode_name for m in slot.manager.fixture_maps.values()
                    } == {"11 Channel"}

    @pytest.mark.parametrize("moved", ["mark", "fixture"])
    def test_a_shape_follows_its_mark_and_its_head(
            self, busking, wire, moved):
        config = busking.config
        config.spots["M"] = Spot(name="M", x=0.0, y=0.0, z=0.0)
        busking.live_tab.on_tab_activated()
        busking.live_tab.state.stage_position("mark:M")
        assert settle(wire)
        if moved == "fixture":
            busking.live_tab.state.stage_position("preset:cross")

        def anchors():
            slot = self._slots(busking)["movement:Pars"]
            return [p.point[0] for p in slot.manager._stage_planes.values()]
        before = anchors()
        goto_tab(busking, 2)
        if moved == "mark":
            config.spots["M"].x = 3.0
        else:
            config.fixtures[1].x = 3.0
        goto_tab(busking, TAB_LIVE)
        assert anchors() != before


class TestTheHeightOfAMark:
    """Typed on the Stage tab, heads that aim at the mark follow: a song and
    the POSITION pool of the Live tab, compared with the solver."""

    @staticmethod
    def _aims(window):
        """What the solver says for each head, before the yoke."""
        from utils.artnet.live_layer import aim_point_dmx16
        from utils.yoke import physical_ranges
        mark = window.config.spots["M"]
        aims = []
        for fixture in window.config.fixtures:
            pan, _, tilt, _ = aim_point_dmx16(
                window.config, fixture, (mark.x, mark.y, mark.z),
                *physical_ranges(MH_MFR, MH_MODEL))
            aims.append((pan, tilt))
        return aims

    @staticmethod
    def _sent(wire):
        """Pan and tilt of both heads in the packets of the viewer."""
        return [(wire.value(first, ip=MIRROR), wire.value(first + 1, ip=MIRROR))
                for first in (1, 21)]

    def _arrived(self, window, wire):
        """A song rounds its byte, the pool cuts it into two."""
        return wait_for(lambda: all(
            abs(sent - aim) <= 1
            for lamp in zip(self._sent(wire), self._aims(window))
            for sent, aim in zip(*lamp)))

    @pytest.mark.parametrize("by", ["song", "live"])
    def test_heads_follow(self, rig, wire, by):
        heads = [head("H1", 1), head("H2", 21)]
        heads[0].x, heads[1].x = -3.0, 3.0
        config = make_config(heads)
        config.spots["M"] = Spot("M", x=0.5, y=-1.0, z=0.0)
        block, = config.songs["Song"].timeline_data.lanes[0].light_blocks
        if by == "song":
            block.movement_blocks.append(MovementBlock(
                0.0, 16.0, effect_type="static", target_spot_name="M"))
        open_config(rig, config)

        def look():
            if by == "song":        # it pauses when its tab is left
                goto_tab(rig, TAB_SHOWS)
                play(rig)
        look()
        if by == "live":
            rig._toggle_artnet()
            goto_tab(rig, TAB_LIVE)
            rig.live_tab.state.set_selection(["Pars"])
            rig.live_tab._position_cells["mark:M"].clicked.emit("mark:M")
        assert self._arrived(rig, wire)
        before = self._aims(rig)

        goto_tab(rig, TAB_STAGE)
        stage = rig.stage_tab
        stage.stage_view.spots["M"].setSelected(True)
        stage.mark_height.setValue(3.0)
        assert rig.config.spots["M"].z == 3.0
        assert all(max(map(abs, (old[0] - new[0], old[1] - new[1]))) > 5
                   for old, new in zip(before, self._aims(rig)))
        look()
        assert self._arrived(rig, wire)
        goto_tab(rig, TAB_STAGE)
        rig.undo_action.trigger()
        assert self._aims(rig) == before
        look()
        assert self._arrived(rig, wire)


class TestLiveTabFollowsTheGroups:
    """#66: groups made on the Fixtures tab can be busked at once."""

    @staticmethod
    def _tiles(window):
        return {name: tile.count_label.text()
                for name, tile in window.live_tab._select_tiles.items()}

    def _assign(self, window, group):
        goto_tab(window, TAB_FIXTURES)
        window.fixtures_tab.table.selectRow(1)
        QApplication.processEvents()
        if group not in window.config.groups:
            window.fixtures_tab._create_group(group)
        window.fixtures_tab._assign_selected_to_group(group)
        goto_tab(window, TAB_LIVE)

    def test_new_deleted_and_recounted(self, rig):
        open_config(rig, make_config([par("P1", 1), par("P2", 11)]))
        state = rig.live_tab.state
        state.set_submaster("Pars", 40)
        self._assign(rig, "New")
        assert list(rig.live_tab._select_tiles) == ["Pars", "New"]
        assert set(rig.live_tab._submaster_faders) == {"Pars", "New"}
        assert state.submasters == {"Pars": 40, "New": 100}
        one = self._tiles(rig)
        self._assign(rig, "Pars")            # P2 leaves Pars
        assert self._tiles(rig) != one
        rig.config.groups["New"].color = "#123456"
        rig.on_groups_changed()
        assert rig.live_tab._group_colors["New"] == "#123456"
        rig.fixtures_tab._delete_group("New")
        assert list(rig.live_tab._select_tiles) == ["Pars"]
        assert state.submasters == {"Pars": 40}

    def test_an_untouched_rig_keeps_the_widgets(self, rig):
        tile = rig.live_tab._select_tiles["Pars"]
        rig.on_groups_changed()
        assert rig.live_tab._select_tiles["Pars"] is tile

    def test_a_pattern_ends_with_its_group(self, rig, wire):
        rig._toggle_artnet()
        rig.live_tab.state.set_selection(["Pars"])
        rig.live_tab.state.stage_intensity(_dimmer_riff(rig))
        assert rig._live_engine.active_slots()
        goto_tab(rig, TAB_FIXTURES)
        rig.fixtures_tab._delete_group("Pars")
        assert rig._live_engine.active_slots() == []
        assert rig.live_tab.state.intensities == {}
        assert rig.live_tab.state.running == []


def _slot_fixtures(slot):
    return {id(f) for lane in slot.lanes for f in lane[0]}


def test_solo_silences_the_other_lanes_while_playing(rig, wire):
    """#37: S on a lane header, also while the song runs."""
    config = make_config([par("P1", 1), par("X1", 101, group="Other")])
    lanes = config.songs["Song"].timeline_data.lanes
    lanes.append(LightLane(name="Second", fixture_targets=["Other"],
                           light_blocks=lanes[0].light_blocks))
    open_config(rig, config)
    goto_tab(rig, TAB_SHOWS)
    first, second = rig.shows_tab.lane_widgets
    play(rig)

    def lit():
        """The lanes on the wire (the idle floor is not LEVEL)."""
        wire.held.clear()
        assert settle(wire)
        return {lane for lane, address in ((1, 1), (2, 101))
                if LEVEL in (wire.value(address + ch) for ch in range(6))}
    assert lit() == {1, 2}
    second.solo_button.click()
    assert lit() == {2}
    second.mute_button.click()
    assert lit() == set()
    second.mute_button.click()
    second.solo_button.click()
    assert lit() == {1, 2}


class TestUndrivenFixturesDuringASong:
    """While a song plays or is paused, what no active lane drives is
    dark in SETUP and SHOW; otherwise the full-white idle look stays."""

    IDLE = set(range(11, 17))       # P2, in no lane

    @pytest.fixture
    def rig(self, rig, wire):
        config = make_config([par("P1", 1), par("P2", 11, group="Other")])
        second = LightBlock(start_time=0.0, end_time=16.0, effect_name="")
        second.dimmer_blocks.append(DimmerBlock(0.0, 16.0, intensity=LEVEL))
        config.songs["Song"].timeline_data.lanes[0].light_blocks[0
            ].colour_blocks.clear()
        config.songs["Song"].timeline_data.lanes.append(LightLane(
            name="Second", fixture_targets=["Other"], light_blocks=[second]))
        open_config(rig, config)
        rig.artnet_toggle_btn.click()
        assert wait_for(lambda: wire.value(1) == 255 == wire.value(11))
        return rig

    @staticmethod
    def _lit(wire):
        assert settle(wire)
        return {a for _ip, _u, a in wire.lit()}

    @pytest.mark.parametrize("silence", ["mute", "solo", "remove", "no lane"])
    def test_dark_while_playing_and_paused_white_after_stop(
            self, rig, wire, silence):
        tab = rig.shows_tab
        if silence == "no lane":
            tab.lane_widgets[1].remove_button.click()
        play(rig)
        if silence != "no lane":
            assert wait_for(lambda: wire.value(11) == LEVEL)
        if silence == "mute":
            tab.lane_widgets[1].mute_button.click()
        elif silence == "solo":
            tab.lane_widgets[0].solo_button.click()
        elif silence == "remove":
            tab.lane_widgets[1].remove_button.click()
        assert self._lit(wire) == {1}
        # A paused song holds its look, also on the SETUP tabs.
        tab.play_btn.click()
        assert self._lit(wire) == {1}
        goto_tab(rig, TAB_FIXTURES)
        assert self._lit(wire) == {1} and wire.value(1) == LEVEL
        goto_tab(rig, TAB_SHOWS)
        tab.stop_btn.click()
        assert wait_for(lambda: wire.value(1) == 255 == wire.value(11))

    @pytest.mark.parametrize("off_by", ["button", "another project"])
    def test_no_white_flash_when_the_output_goes_off(
            self, rig, wire, monkeypatch, off_by):
        """The song goes straight to dark, however long the steps of
        switching off take."""
        play(rig)
        assert wait_for(lambda: wire.value(1) == LEVEL)
        arbiter = rig._output_arbiter
        real = arbiter.release_playback_slot
        monkeypatch.setattr(arbiter, "release_playback_slot",
                            lambda owner: (real(owner), time.sleep(0.06)))
        wire.seen.clear()
        if off_by == "button":
            rig.artnet_toggle_btn.click()
        else:
            open_config(rig, make_config([par("Q", 101)]))
        assert not wire.lit()
        assert 255 not in {data[10] for _ip, _u, data in wire.seen}

    def test_live_busking_still_lights_them(self, rig, wire):
        tab = rig.shows_tab
        tab.lane_widgets[1].mute_button.click()
        play(rig)
        assert self._lit(wire) == {1}
        rig.live_tab.state.set_selection(["Other"])
        rig.live_tab.state.stage_intensity(_dimmer_riff(rig))
        assert wait_for(lambda: wire.value(11) > 0)
        assert wire.value(1) == LEVEL

    def test_the_preflight_keeps_the_rig_visible(self, rig, wire):
        from gui.dialogs.preflight_dialog import PreflightDialog
        dialog = PreflightDialog(rig.config, parent=rig,
                                 arbiter_provider=rig.output_arbiter)
        dialog.drive_btn.setChecked(True)
        assert dialog.layer.attached
        assert self._lit(wire) > self.IDLE - {15, 16}
        dialog.done(0)


def test_what_auto_mode_leaves_dark_is_dark_in_setup_and_show(
        rig, wire, audio_input, monkeypatch):
    """A group Auto mode gives no light (an accent in quiet music)
    does not shine white when another tab is opened; STOP brings the idle
    look back."""
    from autogen.spatial import ActivationRole
    monkeypatch.setattr("auto.engine.assign_group_roles",
                        lambda riffs, *_: dict.fromkeys(
                            riffs, ActivationRole.FILL_ONLY))
    monkeypatch.setattr("auto.engine.compute_richness_weights",
                        lambda groups, *_: dict.fromkeys(groups, 0.0))
    open_config(rig, make_config([par("P1", 1)]))
    rig._toggle_artnet()
    assert wait_for(lambda: wire.value(1) == 255)
    goto_tab(rig, TAB_LIVE)
    assert start_auto(rig)
    assert settle(wire)
    for tab in (TAB_LIVE, TAB_FIXTURES, TAB_SHOWS):
        goto_tab(rig, tab)
        assert settle(wire)
        assert not {a for ip, _u, a in wire.lit() if ip == "10.0.0.9"}
    rig.auto_tab._stop_btn.click()
    assert wait_for(lambda: wire.value(1) == 255)


@pytest.mark.parametrize("removed_while", ["playing", "stopped"])
def test_a_restored_lane_loses_to_the_lower_one_again(
        rig, wire, removed_while):
    """Two lanes dim the same lamp; the lower one wins, also after the
    upper one was removed and brought back in the running song."""
    config = make_config([par("P1", 1)])
    lower = LightBlock(start_time=0.0, end_time=16.0, effect_name="")
    lower.dimmer_blocks.append(DimmerBlock(0.0, 16.0, intensity=90))
    config.songs["Song"].timeline_data.lanes.append(LightLane(
        name="Lower", fixture_targets=["Pars"], light_blocks=[lower]))
    open_config(rig, config)
    goto_tab(rig, TAB_SHOWS)
    if removed_while == "stopped":
        rig.shows_tab.lane_widgets[0].remove_button.click()
    play(rig)
    assert wait_for(lambda: wire.value(1) == 90)
    if removed_while == "playing":
        rig.shows_tab.lane_widgets[0].remove_button.click()
    assert settle(wire) and wire.value(1) == 90
    rig.undo_action.trigger()
    assert [w.lane.name for w in rig.shows_tab.lane_widgets] \
        == ["Lane", "Lower"]
    wire.seen.clear()
    assert settle(wire, 20)
    assert {data[0] for _ip, _u, data in wire.seen} == {90}


class TestDeletedUniverse:
    """A universe deleted with fixtures on it goes dark at once and stays
    so until it is added again; the fixtures keep their addresses."""

    @pytest.fixture
    def rig(self, rig, monkeypatch):
        """P1 on universe 1, P2 on universe 2, sent as ArtNet 6."""
        config = make_config([par("P1", 1), par("P2", 11, universe=2)])
        config.universes[2].output["parameters"]["universe"] = "6"
        open_config(rig, config)
        monkeypatch.setattr(rig.config_tab, "_confirm_remove_with_fixtures",
                            lambda *a: True)
        return rig

    @staticmethod
    def _delete(window):
        goto_tab(window, 0)
        window.config_tab._on_card_clicked(2)
        window.config_tab.remove_universe_btn.click()

    @staticmethod
    def _only_the_first_is_sent(window, wire):
        """Nothing for P2 reaches any ArtNet universe or the preview."""
        assert not any(wire.held[key].strip(b"\0") for key in wire.held
                       if key[1] == 6)
        wire.seen.clear()
        assert settle(wire)
        assert {u for _ip, u, _data in wire.seen} == {0}
        assert 2 not in window.config.universes
        assert [(f.universe, f.address) for f in window.config.fixtures] \
            == [(1, 1), (2, 11)]
        return True

    @pytest.mark.parametrize("sending", ["idle look", "song", "live", "auto"])
    def test_dark_at_once_whoever_sends(
            self, rig, wire, audio_input, sending):
        if sending == "song":
            goto_tab(rig, TAB_SHOWS)
            play(rig)
        elif sending == "auto":
            assert start_auto(rig)
        else:
            rig.artnet_toggle_btn.click()
        if sending == "live":
            rig.live_tab.state.set_selection(["Pars"])
            rig.live_tab.state.stage_intensity(_dimmer_riff(rig))
        ip = "10.0.0.9" if sending == "auto" else "255.255.255.255"
        assert wait_for(lambda: wire.value(11, universe=6, ip=ip) > 0)
        frames = {}
        previewing = rig.auto_tab._dmx_controller if sending == "auto" \
            else rig._output_arbiter
        previewing.set_local_dmx_callback(frames.__setitem__)
        assert settle(wire) and frames[2].strip(b"\0")
        self._delete(rig)
        assert not wire.value(11, universe=6, ip=ip)
        assert self._only_the_first_is_sent(rig, wire)
        assert frames[1].strip(b"\0") and not frames[2].strip(b"\0")

    def test_no_way_through_the_app_brings_it_back(
            self, rig, wire, tmp_path, monkeypatch):
        from PyQt6.QtWidgets import QMessageBox
        monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)
        rig.artnet_toggle_btn.click()
        assert wait_for(lambda: wire.value(11, universe=6) == 255)
        self._delete(rig)
        for tab in range(7):
            goto_tab(rig, tab)
            assert self._only_the_first_is_sent(rig, wire)
        for _ in range(2):
            rig.artnet_toggle_btn.click()
        goto_tab(rig, TAB_SHOWS)
        play(rig)
        assert wait_for(lambda: wire.value(1) == LEVEL)
        assert self._only_the_first_is_sent(rig, wire)

        # Saved and opened again.
        rig.config_path = str(tmp_path / "p.lms")
        rig.save_configuration()
        wire.held.clear()
        rig._pending_config_path = rig.config_path
        rig._do_load_configuration()
        assert not rig.is_config_dirty()
        rig.artnet_toggle_btn.click()
        assert wait_for(lambda: wire.value(1) == 255)
        assert self._only_the_first_is_sent(rig, wire)

    def test_add_universe_brings_it_back(self, rig, wire):
        rig.artnet_toggle_btn.click()
        assert wait_for(lambda: wire.value(11, universe=6) == 255)
        self._delete(rig)
        assert "U2 DELETED" in rig.config_tab.status_line.text()
        goto_tab(rig, TAB_FIXTURES)
        assert "U2 (DELETED" in \
            rig.fixtures_tab.universe_usage_label.text()
        goto_tab(rig, 0)
        rig.config_tab.add_universe_btn.click()
        assert set(rig.config.universes) == {1, 2}
        # A new universe with the numbers new ones get.
        assert wait_for(lambda: wire.value(11, universe=1) == 255)
        assert "DELETED" not in rig.config_tab.status_line.text()
        goto_tab(rig, TAB_FIXTURES)
        assert "DELETED" not in rig.fixtures_tab.universe_usage_label.text()

    def test_patching_onto_it_does_not_bring_it_back(self, rig, wire):
        rig.artnet_toggle_btn.click()
        self._delete(rig)
        goto_tab(rig, TAB_FIXTURES)
        tab = rig.fixtures_tab
        # New fixtures are patched where there is output.
        assert tab._find_next_available_address(512)[0] == 3
        tab.table.selectRow(0)
        tab.insp_universe.setValue(2)
        assert wait_for(lambda: not wire.lit())
        assert set(rig.config.universes) == {1}
        assert not rig._output_arbiter._routes() - {
            ("255.255.255.255", 0)}
        # Everything moved off it: a universe like any other again.
        for row in (0, 1):
            tab.table.selectRow(row)
            tab.insp_universe.setValue(1)
        tab.insp_universe.setValue(2)
        assert set(rig.config.universes) == {1, 2}
        assert wait_for(lambda: wire.value(11, universe=1) == 255)

    @pytest.mark.parametrize("emptied_by", ["delete", "import"])
    def test_without_its_fixtures_it_is_a_number_like_any_other(
            self, rig, wire, monkeypatch, tmp_path, emptied_by):
        from PyQt6.QtWidgets import QFileDialog, QMessageBox

        from utils.fixture_io import write_fixture_list_json
        rig.artnet_toggle_btn.click()
        self._delete(rig)
        goto_tab(rig, TAB_FIXTURES)
        tab = rig.fixtures_tab
        if emptied_by == "delete":
            tab.delete_fixtures([rig.config.fixtures[1]])
            tab.table.selectRow(0)
            tab.insp_universe.setValue(2)
            address = 1
        else:
            # Another rig that uses the number replaces this one.
            path = str(tmp_path / "rig.json")
            write_fixture_list_json(
                path, make_config([par("New", 21, universe=2)]))
            monkeypatch.setattr(QFileDialog, "getOpenFileName",
                                lambda *a, **k: (path, ""))
            monkeypatch.setattr(QMessageBox, "information",
                                lambda *a, **k: None)
            monkeypatch.setattr(QMessageBox, "exec", lambda *a: 0)
            monkeypatch.setattr(QMessageBox, "clickedButton", lambda box: next(
                b for b in box.buttons() if b.text() == "Replace"))
            rig.import_fixture_list_file()
            address = 21
        assert 2 in rig.config.universes
        assert wait_for(lambda: wire.value(address, universe=1) == 255)

    @pytest.mark.parametrize("row", [0, 85])
    def test_a_duplicate_is_patched_past_it(self, rig, wire, row):
        """Of a fixture on a full universe before it, or of one on it."""
        open_config(rig, make_config(
            [par(f"P{i}", 1 + 6 * i) for i in range(85)]
            + [par("X", 11, universe=2)]))
        self._delete(rig)
        goto_tab(rig, TAB_FIXTURES)
        rig.fixtures_tab.table.selectRow(row)
        rig.fixtures_tab.duplicate_btn.click()
        assert rig.config.fixtures[-1].universe == 3
        goto_tab(rig, 0)
        assert 2 not in rig.config.universes


class TestSeveralNodes:
    """Each universe has a node; the running output follows the Setup tab."""

    A, B = "10.0.0.1", "10.0.0.2"

    @pytest.fixture
    def nodes(self, rig, wire):
        config = make_config([par("P1", 1), par("P2", 1, universe=2)], self.A)
        config.universes[2].output["parameters"]["ip"] = self.B
        open_config(rig, config)
        rig.shows_tab.artnet_enabled = True
        goto_tab(rig, TAB_SHOWS)
        play(rig)
        assert wait_for(lambda: wire.value(1, 0, self.A) == LEVEL
                        and wire.value(1, 1, self.B) == LEVEL)
        return rig

    def test_a_universe_added_during_a_song_goes_to_its_node(
            self, nodes, wire):
        nodes.config_tab._add_universe()
        assert wait_for(lambda: (self.B, 2) in wire.held)
        assert settle(wire)
        assert {f[0] for f in wire.seen} == {self.A, self.B, MIRROR}

    def test_an_address_changed_during_a_song(self, nodes, wire):
        """The old node goes dark, the new one gets the light, once the
        address is typed completely."""
        tab = nodes.config_tab
        tab._on_card_clicked(2)
        wire.seen.clear()
        tab.artnet_ip.clear()
        QTest.keyClicks(tab.artnet_ip, "10.0.0.33")
        assert settle(wire)
        assert {f[0] for f in wire.seen} == {self.A, self.B, MIRROR}
        QTest.keyClick(tab.artnet_ip, Qt.Key.Key_Return)
        assert wait_for(lambda: wire.value(1, 1, "10.0.0.33") == LEVEL)
        assert wait_for(lambda: wire.value(1, 1, self.B) == 0)
        assert wire.value(1, 0, self.A) == LEVEL
        assert nodes.shows_tab.is_playing

        QTest.keyClick(tab.artnet_universe, Qt.Key.Key_A,
                       Qt.KeyboardModifier.ControlModifier)
        QTest.keyClicks(tab.artnet_universe, "7")
        QTest.keyClick(tab.artnet_universe, Qt.Key.Key_Return)
        assert wait_for(lambda: wire.value(1, 7, "10.0.0.33") == LEVEL)
        assert wait_for(lambda: wire.value(1, 1, "10.0.0.33") == 0)
        assert wait_for(lambda: wire.value(1, 7, MIRROR) == LEVEL)

    def test_auto_without_an_address_follows_too(
            self, nodes, wire, audio_input):
        nodes.shows_tab.stop_btn.click()
        assert start_auto(nodes, ip="")
        tab = nodes.config_tab
        tab._on_card_clicked(2)
        tab.artnet_ip.clear()
        QTest.keyClicks(tab.artnet_ip, "10.0.0.33")
        QTest.keyClick(tab.artnet_ip, Qt.Key.Key_Return)
        assert wait_for(lambda: ("10.0.0.33", 1) in wire.held)
        nodes.auto_tab._stop_btn.click()


class TestTheFastCalculation:
    """The table of the whole rig (utils/artnet/light_engine.py) in the
    running window."""

    @pytest.fixture
    def playing(self, output_in_the_window, rig, wire, monkeypatch):
        monkeypatch.setenv("LM_LIGHT_ENGINE", "table")
        play(rig)
        assert wait_for(lambda: wire.value(1) == LEVEL)
        assert self.table(rig) is not None
        return rig

    @staticmethod
    def table(window):
        return window._output_arbiter._engine._table

    def test_an_error_never_stops_the_output(
            self, playing, wire, monkeypatch):
        from utils import user_warnings
        from utils.frame_table.table import FrameTable
        user_warnings.get_log().clear()

        def broken(*args, **kwargs):
            raise RuntimeError("on purpose")
        wire.seen.clear()
        monkeypatch.setattr(FrameTable, "frame", broken)
        assert settle(wire, 10)
        assert self.table(playing) is None
        assert all(frame[0] == LEVEL for ip, _u, frame in wire.seen
                   if ip != MIRROR)
        [entry] = user_warnings.get_log().entries()     # Help > Warnings
        assert "calculation of the light" in entry.message
        # Edits, STOP and PLAY work as before.
        block = playing.shows_tab.lane_widgets[0].lane.light_blocks[0]
        block.dimmer_blocks[0].intensity = 90
        assert wait_for(lambda: wire.value(1) == 90)
        user_warnings.get_log().clear()

    def test_another_project_while_it_plays(self, playing, wire):
        old = self.table(playing)
        open_config(playing, make_config([par("Q1", 41)]))
        assert self.table(playing) is not old
        playing.shows_tab.artnet_enabled = True
        play(playing)
        assert wait_for(lambda: wire.value(41) == LEVEL)
        assert wait_for(lambda: self.table(playing) is not None)
        assert self.table(playing).config is playing.config
        assert wire.lit() == {("255.255.255.255", 0, a) for a in (41, 42)}

    def test_the_old_light_goes_on_while_a_new_table_is_made(
            self, playing, wire, monkeypatch):
        import threading
        from utils.artnet.light_engine import TableEngine
        go, build = threading.Event(), TableEngine._build

        def slow(engine, args):
            assert go.wait(10)
            return build(engine, args)
        monkeypatch.setattr(TableEngine, "_build", slow)
        old = self.table(playing)
        extra = par("P2", 21)
        playing.config.fixtures.append(extra)
        playing.config.groups["Pars"].fixtures.append(extra)
        wire.seen.clear()
        playing.on_groups_changed()
        try:
            assert settle(wire)
            assert self.table(playing) is old
            assert wire.value(1) == LEVEL and wire.value(21) == 0
        finally:
            go.set()
        assert wait_for(lambda: wire.value(21) == LEVEL)
        assert self.table(playing) is not old
        assert all(frame[0] == LEVEL for ip, _u, frame in wire.seen
                   if ip != MIRROR)

    def test_the_classic_way(self, main_window, wire, monkeypatch):
        monkeypatch.setenv("LM_LIGHT_ENGINE", "classic")
        open_config(main_window, make_config([par("P1", 1)]))
        main_window.shows_tab.artnet_enabled = True
        goto_tab(main_window, TAB_SHOWS)
        play(main_window)
        try:
            assert wait_for(lambda: wire.value(1) == LEVEL)
            assert main_window._output_arbiter._engine is None
        finally:
            main_window._output_arbiter.shutdown()
