# tests/unit/test_output_arbiter.py
"""utils/artnet/arbiter.py - the single output arbiter (phase 1 of
docs/output-sync-plan.md).

Covers the pure merge core (compose: priority-LTP, dimmer-only HTP
between layers, floor fall-through without HTP, claim-to-zero,
grandmaster/DBO on the per-fixture intensity masks incl. the
no-dimmer RGB-par fallback), the channel-class mask builder, the
visible/blackout idle floors, and the OutputArbiter dispatch
(universe mapping, local callback, layer exception isolation, slot
precedence, loop start/stop smoke). Socket-free throughout.
"""

import time

import pytest

from config.models import Configuration, Fixture, FixtureMode, Universe
from utils.artnet.arbiter import (
    IDLE_BLACKOUT, IDLE_VISIBLE, OutputArbiter, build_channel_class_masks,
    compose, render_visible_floor,
)
from utils.artnet.dmx_manager import FixtureChannelMap


# ---------------------------------------------------------------------------
# Frame helpers
# ---------------------------------------------------------------------------

def frame(universe, **channels):
    """A single-universe layer frame claiming exactly **channels
    (ch<N>=value)."""
    values = bytearray(512)
    mask = bytearray(512)
    for key, value in channels.items():
        ch = int(key[2:])
        values[ch] = value
        mask[ch] = 1
    return {universe: (bytes(values), bytes(mask))}


def htp_on(universe, *chs):
    mask = bytearray(512)
    for ch in chs:
        mask[ch] = 1
    return {universe: mask}


# ---------------------------------------------------------------------------
# compose()
# ---------------------------------------------------------------------------

class TestCompose:
    def test_upper_layer_wins_ltp(self, ):
        out = compose([1], {}, [frame(1, ch5=100), frame(1, ch5=30)],
                      htp_masks={})
        assert out[1][5] == 30

    def test_unclaimed_falls_through_to_lower_layer(self):
        out = compose([1], {}, [frame(1, ch5=100), frame(1, ch6=40)],
                      htp_masks={})
        assert out[1][5] == 100
        assert out[1][6] == 40

    def test_floor_shows_only_where_nothing_claims(self):
        floor = frame(1, ch0=255, ch1=255)
        out = compose([1], floor, [frame(1, ch1=10)], htp_masks={})
        assert out[1][0] == 255   # floor falls through
        assert out[1][1] == 10    # layer overrides floor

    def test_floor_never_htps(self):
        # Visible floor has the dimmer at 255; a playing layer's dimmer
        # 10 must WIN, not max() - the floor is fall-through only.
        floor = frame(1, ch0=255)
        out = compose([1], floor, [frame(1, ch0=10)],
                      htp_masks=htp_on(1, 0))
        assert out[1][0] == 10

    def test_dimmer_htp_between_layers(self):
        out = compose([1], {}, [frame(1, ch0=200), frame(1, ch0=80)],
                      htp_masks=htp_on(1, 0))
        assert out[1][0] == 200   # max, not last

    def test_non_dimmer_channel_is_ltp_between_layers(self):
        out = compose([1], {}, [frame(1, ch1=200), frame(1, ch1=80)],
                      htp_masks=htp_on(1, 0))
        assert out[1][1] == 80    # colour: upper layer wins outright

    def test_claim_to_zero_beats_floor_and_lower_layers(self):
        floor = frame(1, ch1=255)
        out = compose([1], floor, [frame(1, ch1=200), frame(1, ch1=0)],
                      htp_masks={})
        assert out[1][1] == 0

    def test_grandmaster_scales_gm_channels_only(self):
        out = compose([1], {}, [frame(1, ch0=200, ch5=200)],
                      htp_masks={}, grandmaster=50, gm_masks=htp_on(1, 0))
        assert out[1][0] == 100   # intensity scaled
        assert out[1][5] == 200   # pan untouched

    def test_grandmaster_scales_the_floor_too(self):
        floor = frame(1, ch0=255)
        out = compose([1], floor, [], htp_masks={}, grandmaster=40,
                      gm_masks=htp_on(1, 0))
        assert out[1][0] == 102   # 255 * 40 // 100

    def test_dbo_zeroes_gm_channels(self):
        out = compose([1], {}, [frame(1, ch0=200, ch5=200)],
                      htp_masks={}, dbo=True, gm_masks=htp_on(1, 0))
        assert out[1][0] == 0
        assert out[1][5] == 200   # non-intensity survives DBO

    def test_dbo_beats_grandmaster(self):
        out = compose([1], {}, [frame(1, ch0=200)], htp_masks={},
                      grandmaster=80, dbo=True, gm_masks=htp_on(1, 0))
        assert out[1][0] == 0

    def test_universes_without_frames_still_output(self):
        out = compose([1, 2], {}, [frame(1, ch0=10)], htp_masks={})
        assert out[2] == bytearray(512)

    def test_layer_only_universe_is_included(self):
        out = compose([1], {}, [frame(7, ch0=10)], htp_masks={})
        assert out[7][0] == 10


# ---------------------------------------------------------------------------
# Channel-class masks + floors (real FixtureChannelMaps)
# ---------------------------------------------------------------------------

def _fixture(name, address, universe=1, model="TestModel"):
    return Fixture(
        universe=universe, address=address, manufacturer="TestMfr",
        model=model, name=name, group="G", current_mode="Standard",
        available_modes=[FixtureMode(name="Standard", channels=10)],
        type="MH",
    )


@pytest.fixture
def rgb_par_def():
    """A fixture definition with NO dimmer channel - colour is the
    only intensity (the grandmaster fallback case)."""
    return {
        "manufacturer": "TestMfr",
        "model": "ParModel",
        "channels": [
            {"name": "Red", "preset": "IntensityRed", "group": "Colour",
             "capabilities": []},
            {"name": "Green", "preset": "IntensityGreen", "group": "Colour",
             "capabilities": []},
            {"name": "Blue", "preset": "IntensityBlue", "group": "Colour",
             "capabilities": []},
        ],
        "modes": [
            {"name": "Standard", "channels": [
                {"number": 0, "name": "Red"},
                {"number": 1, "name": "Green"},
                {"number": 2, "name": "Blue"},
            ]},
        ],
    }


@pytest.fixture
def config_one_mover():
    fixture = _fixture("MH1", address=1)
    return Configuration(
        fixtures=[fixture],
        universes={1: Universe(id=1, name="U1", output={})},
    )


@pytest.fixture
def mover_maps(config_one_mover, mock_fixture_def):
    fixture = config_one_mover.fixtures[0]
    return {"MH1": FixtureChannelMap(fixture, mock_fixture_def,
                                     config_one_mover)}


class TestChannelClassMasks:
    def test_mover_dimmer_is_htp_and_gm(self, mover_maps):
        htp, gm = build_channel_class_masks(mover_maps)
        assert htp[1][0] == 1      # dimmer at abs channel 0
        assert gm[1][0] == 1
        assert htp[1][1] == 0      # red is neither HTP nor GM here
        assert gm[1][1] == 0

    def test_rgb_par_falls_back_to_colour_gm(self, rgb_par_def,
                                             config_one_mover):
        par = _fixture("PAR1", address=100, model="ParModel")
        maps = {"PAR1": FixtureChannelMap(par, rgb_par_def,
                                          config_one_mover)}
        htp, gm = build_channel_class_masks(maps)
        assert 1 not in htp or not any(htp[1])   # no dimmer -> no HTP class
        # GM scales the RGB channels (abs 99, 100, 101).
        assert gm[1][99] == 1 and gm[1][100] == 1 and gm[1][101] == 1

    def test_visible_floor_matches_fixtures_visible(self, mover_maps,
                                                    config_one_mover,
                                                    mock_fixture_def):
        floor = render_visible_floor(mover_maps)
        values, mask = floor[1]
        assert values[0] == 255 and mask[0]       # dimmer full
        assert values[5] == 127 and mask[5]       # pan centered
        assert mask[9] == 0                       # gobo unclaimed
        # The floor must be byte-for-byte what set_fixtures_visible
        # writes - including the group-"Colour" quirk where the RGBW
        # channels sit in the colour-wheel class, so the wheel-open 0
        # lands after the RGBW 255 and wins. Prove equivalence against
        # the real thing rather than encoding assumptions:
        from utils.artnet.dmx_manager import DMXManager
        mgr = DMXManager(config_one_mover,
                         {"TestMfr_TestModel": mock_fixture_def})
        mgr.set_fixtures_visible()
        reference_values, reference_mask = mgr.get_frame(1)
        assert values == reference_values
        assert mask == reference_mask


# ---------------------------------------------------------------------------
# OutputArbiter dispatch
# ---------------------------------------------------------------------------

class StubSender:
    def __init__(self):
        self.sent = []
        self.closed = False
        self.target_ip = "255.255.255.255"

    def send_dmx(self, universe, dmx_data, force=False):
        self.sent.append((universe, bytes(dmx_data), force))
        return True

    def close(self):
        self.closed = True


class StaticLayer:
    def __init__(self, frames):
        self.frames = frames
        self.render_calls = 0

    def render(self, now):
        self.render_calls += 1
        return self.frames


class ExplodingLayer:
    def render(self, now):
        raise RuntimeError("boom")


@pytest.fixture
def arbiter_config():
    return Configuration(
        universes={1: Universe(id=1, name="U1", output={}),
                   2: Universe(id=2, name="U2", output={})},
    )


class TestOutputArbiter:
    def test_tick_sends_every_universe_mapped(self, arbiter_config):
        sender = StubSender()
        arbiter = OutputArbiter(config=arbiter_config, sender=sender)
        arbiter.set_idle_policy(IDLE_BLACKOUT)
        arbiter.tick_once(0.0)
        wire = sorted(u for u, _, _ in sender.sent)
        assert wire == [0, 1]                     # 1-based -> 0-based
        assert all(force for _, _, force in sender.sent)

    def test_custom_universe_mapping(self, arbiter_config):
        sender = StubSender()
        arbiter = OutputArbiter(config=arbiter_config, sender=sender)
        arbiter.set_universe_mapping({1: 4, 2: 7})
        arbiter.tick_once(0.0)
        assert sorted(u for u, _, _ in sender.sent) == [4, 7]

    def test_local_callback_gets_config_ids_and_merged_bytes(
            self, arbiter_config):
        sender = StubSender()
        arbiter = OutputArbiter(config=arbiter_config, sender=sender)
        arbiter.set_playback_layer(StaticLayer(frame(1, ch3=99)))
        received = []
        arbiter.set_local_dmx_callback(
            lambda u, data: received.append((u, data)))
        arbiter.tick_once(0.0)
        by_universe = dict(received)
        assert sorted(by_universe) == [1, 2]      # config ids, not wire
        assert by_universe[1][3] == 99

    def test_callback_exception_does_not_kill_the_tick(self,
                                                       arbiter_config):
        sender = StubSender()
        arbiter = OutputArbiter(config=arbiter_config, sender=sender)

        def bad_callback(universe, data):
            raise RuntimeError("visualizer unhappy")

        arbiter.set_local_dmx_callback(bad_callback)
        arbiter.tick_once(0.0)                    # must not raise
        assert len(sender.sent) == 2

    def test_layer_exception_loses_only_its_frame(self, arbiter_config):
        sender = StubSender()
        arbiter = OutputArbiter(config=arbiter_config, sender=sender)
        arbiter.set_playback_layer(ExplodingLayer())
        arbiter.set_live_layer(StaticLayer(frame(1, ch3=42)))
        merged = arbiter.tick_once(0.0)           # must not raise
        assert merged[1][3] == 42

    def test_live_overrides_playback(self, arbiter_config):
        arbiter = OutputArbiter(config=arbiter_config, sender=StubSender())
        arbiter.set_playback_layer(StaticLayer(frame(1, ch3=10)))
        arbiter.set_live_layer(StaticLayer(frame(1, ch3=200)))
        assert arbiter.tick_once(0.0)[1][3] == 200

    def test_pause_look_sits_under_playback(self, arbiter_config):
        arbiter = OutputArbiter(config=arbiter_config, sender=StubSender())
        arbiter.set_pause_look_layer(StaticLayer(frame(1, ch3=66, ch4=66)))
        arbiter.set_playback_layer(StaticLayer(frame(1, ch3=10)))
        merged = arbiter.tick_once(0.0)
        assert merged[1][3] == 10                 # playback wins
        assert merged[1][4] == 66                 # pause look falls through

    def test_grandmaster_and_dbo_apply(self, arbiter_config,
                                       config_one_mover, mock_fixture_def,
                                       mover_maps):
        sender = StubSender()
        arbiter = OutputArbiter(config=config_one_mover, sender=sender)
        arbiter.set_fixture_maps(mover_maps)
        arbiter.set_idle_policy(IDLE_BLACKOUT)
        arbiter.set_playback_layer(StaticLayer(frame(1, ch0=200)))
        arbiter.set_grandmaster(50)
        assert arbiter.tick_once(0.0)[1][0] == 100
        arbiter.set_dbo(True)
        assert arbiter.tick_once(0.0)[1][0] == 0

    def test_idle_policy_switches_floor(self, config_one_mover,
                                        mover_maps):
        arbiter = OutputArbiter(config=config_one_mover,
                                sender=StubSender())
        arbiter.set_fixture_maps(mover_maps)
        assert arbiter.tick_once(0.0)[1][0] == 255     # visible default
        arbiter.set_idle_policy(IDLE_BLACKOUT)
        assert arbiter.tick_once(0.0)[1][0] == 0
        arbiter.set_idle_policy(IDLE_VISIBLE)
        assert arbiter.tick_once(0.0)[1][0] == 255

    def test_loop_smoke(self, arbiter_config):
        sender = StubSender()
        arbiter = OutputArbiter(config=arbiter_config, sender=sender,
                                tick_hz=200)
        arbiter.start()
        assert arbiter.running
        deadline = time.time() + 2.0
        while not sender.sent and time.time() < deadline:
            time.sleep(0.01)
        arbiter.stop(blackout=True)
        assert not arbiter.running
        assert sender.sent, "loop never ticked"
        # The stop blackout is the last thing on the wire.
        assert sender.sent[-1][1] == bytes(512)

    def test_shutdown_closes_sender(self, arbiter_config):
        sender = StubSender()
        arbiter = OutputArbiter(config=arbiter_config, sender=sender)
        arbiter.shutdown()
        assert sender.closed

    def test_status_snapshot(self, arbiter_config):
        arbiter = OutputArbiter(config=arbiter_config, sender=StubSender())
        status = arbiter.status()
        assert status["running"] is False
        assert status["frames_sent"] == 0
        assert status["universe_mapping"] == {1: 0, 2: 1}
        arbiter.tick_once(0.0)
        arbiter.tick_once(1.0)
        assert arbiter.status()["frames_sent"] == 2


class TestPlaybackSlot:
    """The EXCLUSIVE playback slot: timeline XOR auto (locked
    decision 2026-07-11) - second producer is refused, not evicted."""

    def test_acquire_and_refusal(self, arbiter_config):
        arbiter = OutputArbiter(config=arbiter_config, sender=StubSender())
        timeline = StaticLayer(frame(1, ch0=10))
        auto = StaticLayer(frame(1, ch0=20))
        assert arbiter.acquire_playback_slot(timeline, "timeline") is True
        assert arbiter.playback_slot_owner() == "timeline"
        assert arbiter.acquire_playback_slot(auto, "auto") is False
        # The holder keeps rendering.
        assert arbiter.tick_once(0.0)[1][0] == 10

    def test_same_owner_reacquires(self, arbiter_config):
        arbiter = OutputArbiter(config=arbiter_config, sender=StubSender())
        layer_a = StaticLayer({})
        layer_b = StaticLayer({})
        assert arbiter.acquire_playback_slot(layer_a, "timeline")
        assert arbiter.acquire_playback_slot(layer_b, "timeline")

    def test_release_frees_the_slot(self, arbiter_config):
        arbiter = OutputArbiter(config=arbiter_config, sender=StubSender())
        arbiter.acquire_playback_slot(StaticLayer({}), "timeline")
        arbiter.release_playback_slot("timeline")
        assert arbiter.playback_slot_owner() is None
        assert arbiter.acquire_playback_slot(StaticLayer({}), "auto")

    def test_release_by_non_owner_is_a_no_op(self, arbiter_config):
        arbiter = OutputArbiter(config=arbiter_config, sender=StubSender())
        arbiter.acquire_playback_slot(StaticLayer({}), "timeline")
        arbiter.release_playback_slot("auto")
        assert arbiter.playback_slot_owner() == "timeline"


class TestSharedLoop:
    """The loop runs while anybody needs it, whoever started it."""

    def _arbiter(self, config):
        return OutputArbiter(config=config, sender=StubSender())

    @pytest.mark.parametrize("first, second",
                             [("timeline", "auto"), ("auto", "timeline")])
    def test_the_last_owner_stops_it(self, arbiter_config, first, second):
        arbiter = self._arbiter(arbiter_config)
        arbiter.start(first)
        arbiter.start(second)
        arbiter.release_loop(first)
        assert arbiter.running
        arbiter.release_loop(second)
        assert not arbiter.running
        assert arbiter._sender.sent[-1][1] == bytes(512)

    def test_releasing_what_was_never_started_does_nothing(
            self, arbiter_config):
        arbiter = self._arbiter(arbiter_config)
        arbiter.release_loop("auto")
        assert arbiter._sender.sent == []
        arbiter.start("timeline")
        arbiter.release_loop("auto")
        assert arbiter.running
        arbiter.stop(blackout=False)

    def test_a_universe_no_longer_sent_goes_dark(self, arbiter_config):
        """The node behind the old wire universe holds its last frame."""
        arbiter = self._arbiter(arbiter_config)
        arbiter.set_playback_layer(StaticLayer(frame(1, ch0=42)))
        arbiter.start()
        try:
            deadline = time.time() + 2.0
            while not arbiter._sender.sent and time.time() < deadline:
                time.sleep(0.005)
            arbiter.set_universe_mapping({1: 7, 2: 1})
            time.sleep(0.1)
        finally:
            arbiter.stop(blackout=False)
        last = {u: data for u, data, _ in arbiter._sender.sent}
        assert last[0] == bytes(512)
        assert last[7][0] == 42


class TestBroadcastMirror:
    def test_mirror_repeats_frames_when_enabled(self, arbiter_config):
        sender = StubSender()
        mirror = StubSender()
        arbiter = OutputArbiter(config=arbiter_config, sender=sender)
        arbiter.set_broadcast_mirror(True, sender=mirror)
        arbiter.set_playback_layer(StaticLayer(frame(1, ch0=42)))
        arbiter.tick_once(0.0)
        assert len(mirror.sent) == len(sender.sent) == 2
        assert mirror.sent[0][1] == sender.sent[0][1]

    def test_mirror_silent_when_disabled(self, arbiter_config):
        mirror = StubSender()
        arbiter = OutputArbiter(config=arbiter_config, sender=StubSender())
        arbiter.set_broadcast_mirror(True, sender=mirror)
        arbiter.set_broadcast_mirror(False)
        arbiter.tick_once(0.0)
        assert mirror.sent == []

    def test_blackout_reaches_a_disabled_mirror(self, arbiter_config):
        # A viewer must not hold the last mirrored frame after stop,
        # even if mirroring was toggled off mid-show.
        mirror = StubSender()
        arbiter = OutputArbiter(config=arbiter_config, sender=StubSender())
        arbiter.set_broadcast_mirror(True, sender=mirror)
        arbiter.set_broadcast_mirror(False)
        arbiter.stop(blackout=True)
        assert mirror.sent
        assert all(data == bytes(512) for _, data, _ in mirror.sent)


def _patched(*outputs):
    """Universes 1, 2, ... as (address, ArtNet number); None: E1.31."""
    config = Configuration()
    config.universes = {
        uid: Universe(id=uid, name="", output={
            "plugin": "E1.31", "parameters": {"ip": "239.255.0.1"}}
            if out is None else {"plugin": "ArtNet", "parameters": {
                "ip": out[0], "subnet": "0", "universe": str(out[1])}})
        for uid, out in enumerate(outputs, start=1)}
    return config


class AddressSender(StubSender):
    """Keeps {(address, ArtNet universe): last first channel}."""

    def __init__(self):
        super().__init__()
        self.got = {}

    def send_dmx(self, universe, dmx_data, force=False):
        self.got[self.target_ip, universe] = dmx_data[0]
        return super().send_dmx(universe, dmx_data, force)


class TestEachUniverseToItsNode:
    A, B, ALL = "10.0.0.1", "10.0.0.2", "255.255.255.255"

    def _arbiter(self, config):
        from utils.artnet import arbiter as module
        sender = AddressSender()
        arbiter = OutputArbiter(config=config, sender=sender)
        arbiter.set_targets(module.artnet_targets_from_config(config))
        arbiter.set_playback_layer(StaticLayer(
            {u: pair for uid in config.universes
             for u, pair in frame(uid, ch0=10 + uid).items()}))
        return arbiter, sender

    def test_what_is_configured(self):
        from utils.artnet.arbiter import (
            artnet_targets_from_config, broadcast_universes, universe_list)
        config = _patched((self.A, 0), (" ", 1), None, (self.ALL, 3),
                          (self.B, 4))
        assert artnet_targets_from_config(config) == {
            1: self.A, 3: self.A, 4: self.ALL, 5: self.B}
        assert broadcast_universes(config) == [2, 4]
        assert universe_list([2, 3, 4, 7, 9, 10]) == "U2-U4, U7, U9-U10"
        assert artnet_targets_from_config(Configuration()) == {}

    def test_e131_universes_stay_with_the_only_node(self):
        """"Add universe" made E1.31 ones; they went to the node, too, and
        broadcast may leave through another network interface."""
        from utils.artnet.arbiter import (
            artnet_targets_from_config, broadcast_universes)
        config = _patched((self.A, 0), None, None)
        assert set(artnet_targets_from_config(config).values()) == {self.A}
        assert broadcast_universes(config) == []
        arbiter, sender = self._arbiter(config)
        arbiter.tick_once(0.0)
        assert sender.got == {
            (self.A, 0): 11, (self.A, 1): 12, (self.A, 2): 13}
        assert broadcast_universes(_patched(None, (self.ALL, 1))) == [1, 2]

    def test_the_packets(self):
        arbiter, sender = self._arbiter(
            _patched((self.A, 0), (self.B, 1), ("", 2)))
        arbiter.tick_once(0.0)
        assert sender.got == {
            (self.A, 0): 11, (self.B, 1): 12, (self.ALL, 2): 13}

    def test_two_nodes_may_use_the_same_numbers(self):
        """Each node counts from 0; the viewer still tells them apart."""
        from utils.artnet.arbiter import universe_mapping_from_config
        config = _patched((self.A, 0), (self.A, 1), (self.B, 0), (self.B, 1))
        assert universe_mapping_from_config(config) == {1: 0, 2: 1, 3: 0, 4: 1}
        viewer = universe_mapping_from_config(config, one_node=True)
        assert sorted(viewer.values()) == [0, 1, 2, 3]
        arbiter, sender = self._arbiter(config)
        mirror = StubSender()
        arbiter.set_viewer_mapping(viewer)
        arbiter.set_broadcast_mirror(True, mirror)
        arbiter.tick_once(0.0)
        assert sender.got == {(self.A, 0): 11, (self.A, 1): 12,
                              (self.B, 0): 13, (self.B, 1): 14}
        assert sorted((u, d[0]) for u, d, _ in mirror.sent) == sorted(
            (viewer[uid], 10 + uid) for uid in viewer)

    @pytest.mark.parametrize("other", ["", "255.255.255.255", "10.255.255.255",
                                       "10.0.0.1"])
    def test_a_number_that_reaches_one_node_twice_is_moved(self, other):
        from utils.artnet.arbiter import universe_mapping_from_config
        assert universe_mapping_from_config(
            _patched((self.A, 0), (other, 0))) == {1: 0, 2: 1}
        assert universe_mapping_from_config(
            _patched((other, 0), (self.A, 0))) == {1: 0, 2: 1}

    def test_only_what_a_node_loses_goes_dark(self, monkeypatch):
        arbiter, sender = self._arbiter(_patched((self.A, 0), (self.A, 1)))
        monkeypatch.setattr(OutputArbiter, "running", True)
        arbiter.tick_once(0.0)
        sender.sent.clear()
        arbiter.set_targets({1: self.A, 2: self.B})
        assert sender.got == {(self.A, 0): 11, (self.A, 1): 0}
        assert len(sender.sent) == 1
        arbiter.set_targets({1: self.A, 2: self.B})
        assert len(sender.sent) == 1
        arbiter.tick_once(0.0)
        assert sender.got[self.B, 1] == 12

    def test_the_last_blackout_reaches_every_node(self):
        arbiter, sender = self._arbiter(
            _patched((self.A, 0), (self.B, 0), ("", 5)))
        arbiter.tick_once(0.0)
        arbiter.stop()
        assert sender.got == {
            (self.A, 0): 0, (self.B, 0): 0, (self.ALL, 5): 0}


class TestUniverseMappingFromConfig:
    """The numbers of the Setup tab (review 2026-12 #24)."""

    @staticmethod
    def _mapping(*numbers, fixtures=()):
        """Universes 1, 2, ... with these ArtNet numbers (None: E1.31)."""
        from utils.artnet.arbiter import universe_mapping_from_config
        config = Configuration(fixtures=list(fixtures))
        config.universes = {
            uid: Universe(id=uid, name="", output={
                "plugin": "E1.31" if number is None else "ArtNet",
                "parameters": {"ip": "", "subnet": "0",
                               "universe": "1" if number is None
                               else number}})
            for uid, number in enumerate(numbers, start=1)}
        return universe_mapping_from_config(config)

    def test_configured_numbers(self):
        assert self._mapping("4", "0") == {1: 4, 2: 0}

    @pytest.mark.parametrize("number", ["", "abc", "-3", "40000"])
    def test_unusable_number_is_the_id_minus_one(self, number):
        assert self._mapping("0", number) == {1: 0, 2: 1}

    def test_other_protocols_are_the_id_minus_one(self):
        assert self._mapping(None, None) == {1: 0, 2: 1}

    def test_two_nodes_with_the_same_number_never_share_it(self):
        """Their frames would alternate on the wire."""
        from utils import user_warnings
        user_warnings.get_log().clear()
        assert self._mapping("0", "0") == {1: 0, 2: 1}
        assert len(user_warnings.get_log().entries()) == 1
        assert self._mapping("1", None) == {1: 1, 2: 2}
        assert self._mapping(None, "0") == {1: 1, 2: 0}

    def test_unmapped_universe_never_takes_anothers_number(
            self, arbiter_config):
        """A layer still renders universe 5, which was removed."""
        sender = StubSender()
        arbiter = OutputArbiter(config=arbiter_config, sender=sender)
        arbiter.set_universe_mapping({1: 4})
        arbiter.set_playback_layer(StaticLayer(
            {**frame(1, ch0=42), **frame(5, ch0=0)}))
        arbiter.tick_once(0.0)
        assert [(u, d[0]) for u, d, _ in sender.sent if u == 4] == [(4, 42)]


class TestBuildFixtureMapsStandalone:
    """DMXManager.build_fixture_maps: the arbiter gets channel maps from
    the config directly, so the visible idle floor lights the rig when
    OUTPUT is toggled with nothing playing (it used to stream an
    all-zero floor until a playback controller registered maps - found
    live against the NET-2, 2026-07-13)."""

    def test_builds_the_same_maps_playback_would(self, config_one_mover,
                                                 mock_fixture_def):
        from utils.artnet.dmx_manager import DMXManager
        maps = DMXManager.build_fixture_maps(
            config_one_mover,
            {"TestMfr_TestModel": mock_fixture_def})
        assert set(maps) == {"MH1"}
        assert maps["MH1"].pan_channels or maps["MH1"].dimmer_channels

    def test_visible_floor_lights_up_from_standalone_maps(
            self, config_one_mover, mock_fixture_def):
        from utils.artnet.dmx_manager import DMXManager
        maps = DMXManager.build_fixture_maps(
            config_one_mover,
            {"TestMfr_TestModel": mock_fixture_def})
        floor = render_visible_floor(maps)
        assert floor, "floor must not be empty with maps present"
        values, mask = floor[1]
        assert any(values), "visible floor must carry non-zero values"
        assert any(mask)

    def test_missing_definition_is_skipped_not_fatal(self,
                                                     config_one_mover):
        from utils.artnet.dmx_manager import DMXManager
        maps = DMXManager.build_fixture_maps(config_one_mover, {})
        assert maps == {}


class TestHardwareYokeConversion:
    """The physical node gets the real-yoke conversion (utils/yoke); the
    mirror and local callback keep the solver-convention frame, because
    the visualizer converts in its own renderer - so the rig matches the
    3D view (found on hardware 2026-07-13). Only GDTF-chain movers are
    touched."""

    def test_hardware_converted_mirror_and_callback_untouched(
            self, config_one_mover, mock_fixture_def, monkeypatch):
        import utils.yoke as yoke
        # Treat MH1 as a GDTF-chain mover and make the conversion a
        # visible sentinel (pan coarse -> 222) so the test sees WHICH
        # frame it touched, independent of the real math.
        monkeypatch.setattr(yoke, "fixture_yoke", lambda *a: (True, True))

        def fake_convert(buf, fmap, flipped, convert=True,
                         invert_pan=False, invert_tilt=False,
                         pan_reference=None):
            _, ch = fmap.get_absolute_address(fmap.pan_channels[0])
            buf[ch] = 222
        monkeypatch.setattr(yoke, "apply_yoke_to_universe", fake_convert)

        maps = {"MH1": FixtureChannelMap(config_one_mover.fixtures[0],
                                         mock_fixture_def, config_one_mover)}
        hw, mirror = StubSender(), StubSender()
        seen = []
        arbiter = OutputArbiter(config=config_one_mover, sender=hw,
                                engine="classic")
        arbiter.set_broadcast_mirror(True, sender=mirror)
        arbiter.set_local_dmx_callback(lambda u, d: seen.append((u, d)))
        arbiter.set_fixture_maps(maps)
        arbiter.set_playback_layer(StaticLayer(frame(1, ch5=90)))  # pan
        arbiter.tick_once(0.0)

        hw_buf = {u: d for u, d, _ in hw.sent}[0]       # wire universe 0
        mir_buf = {u: d for u, d, _ in mirror.sent}[0]
        cb_buf = {u: d for u, d in seen}[1]             # callback keyed by config id
        assert hw_buf[5] == 222, "hardware pan converted"
        assert mir_buf[5] == 90, "mirror keeps solver-convention pan"
        assert cb_buf[5] == 90, "local callback keeps solver-convention pan"

    @pytest.mark.parametrize("invert", [False, True])
    def test_heads_on_one_address_are_converted_once(
            self, config_one_mover, mock_fixture_def, monkeypatch, invert):
        """Two heads that follow each other get the bytes one would get."""
        import copy
        import utils.yoke as yoke
        monkeypatch.setattr(yoke, "fixture_yoke", lambda *a: (True, True))
        first = config_one_mover.fixtures[0]
        first.invert_pan = invert
        second = copy.deepcopy(first)
        second.name = "MH2"

        class Aim(StaticLayer):
            def pan_references(self):
                return {"MH1": (200.0, 40.0)}

        def sent(*heads):
            hw = StubSender()
            arbiter = OutputArbiter(config=config_one_mover, sender=hw)
            arbiter.set_fixture_maps({f.name: FixtureChannelMap(
                f, mock_fixture_def, config_one_mover) for f in heads})
            arbiter.set_playback_layer(Aim(frame(1, ch5=90, ch6=11, ch7=60)))
            arbiter.tick_once(0.0)
            return {u: d for u, d, _ in hw.sent}[0]

        alone = sent(first)
        assert alone[5] != 90
        assert sent(first, second) == sent(second, first) == alone

    def test_non_gdtf_mover_is_not_converted(self, config_one_mover,
                                             mock_fixture_def, monkeypatch):
        import utils.yoke as yoke
        monkeypatch.setattr(yoke, "fixture_yoke", lambda *a: (False, False))
        called = []
        monkeypatch.setattr(yoke, "apply_yoke_to_universe",
                            lambda *a: called.append(1))
        maps = {"MH1": FixtureChannelMap(config_one_mover.fixtures[0],
                                         mock_fixture_def, config_one_mover)}
        hw = StubSender()
        arbiter = OutputArbiter(config=config_one_mover, sender=hw)
        arbiter.set_fixture_maps(maps)
        arbiter.set_playback_layer(StaticLayer(frame(1, ch5=90)))
        arbiter.tick_once(0.0)
        assert called == [], "procedural mover must not be yoke-converted"
        assert {u: d for u, d, _ in hw.sent}[0][5] == 90


class TestPace:
    def test_the_loop_keeps_44_a_second_and_never_catches_up(
            self, monkeypatch):
        import threading
        from types import SimpleNamespace
        from utils.artnet import arbiter as module
        clock, stop, starts = [100.0], threading.Event(), []

        def sleep(seconds):
            assert seconds >= 0
            clock[0] += seconds + 0.001         # always a little late

        monkeypatch.setattr(module, "time", SimpleNamespace(
            perf_counter=lambda: clock[0], monotonic=lambda: clock[0],
            sleep=sleep))
        arbiter = OutputArbiter(sender=StubSender())

        def tick(now, stop_event):
            starts.append(clock[0])
            clock[0] += 0.200 if len(starts) == 45 else 0.005
            if len(starts) == 90:
                stop.set()

        monkeypatch.setattr(arbiter, "_tick", tick)
        arbiter._loop(stop)
        assert starts[44] - starts[0] == pytest.approx(1.0, abs=0.002)
        gaps = [b - a for a, b in zip(starts[45:], starts[46:])]
        assert min(gaps) > 0.021


class TestLocalMirrorTarget:
    def test_default_mirror_goes_to_loopback(self, arbiter_config,
                                             monkeypatch):
        """The local visualizer must ALWAYS hear output: the default
        mirror unicasts to 127.0.0.1 (limited broadcast leaves via one
        interface on a multi-homed machine and is not reliably heard
        locally - the viewer went dark when output learned unicast)."""
        import utils.artnet.arbiter as arb_mod
        created = []

        class _Recorder(StubSender):
            def __init__(self, target_ip="255.255.255.255",
                         target_port=6454):
                super().__init__()
                created.append(target_ip)
        monkeypatch.setattr(arb_mod, "ArtNetSender", _Recorder)
        arbiter = OutputArbiter(config=arbiter_config, sender=StubSender())
        arbiter.set_broadcast_mirror(True)   # no injected sender
        assert created == ["127.0.0.1"]
