"""A frame of the timeline depends on the position, not on the frames
before it (code review 2026-12 #26). Real bundled rig, real controller;
only the socket is a stub."""

import os

import pytest

from config.models import (
    ColourBlock, Configuration, DimmerBlock, LightBlock, LightLane,
)

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))


class _Sender:
    target_ip = ""

    def send_dmx(self, *a, **k):
        return True

    def close(self):
        pass


@pytest.fixture(scope="module")
def bar_rig():
    """dj_edm's LED BARs: RGB segments, no master dimmer."""
    config = Configuration.load(os.path.join(ROOT, "demos/rigs/dj_edm.lms"))
    bars = [f for f in config.fixtures if f.model == "LED BAR"]
    assert bars
    return config, bars


def _lane(name, bars, dimmer=None, colour=None):
    block = LightBlock(start_time=0.0, end_time=4.0, effect_name="")
    if dimmer:
        block.dimmer_blocks.append(DimmerBlock(
            0.0, 2.0, intensity=255.0, effect_type=dimmer))
    if colour:
        block.colour_blocks.append(ColourBlock(0.0, 4.0, red=255.0))
    return LightLane(name=name, light_blocks=[block], fixture_targets=[
        next(iter(bars[0].groups))])


def _player(config, lanes):
    from utils.artnet.arbiter import OutputArbiter
    from utils.artnet.shows_artnet_controller import ShowsArtNetController
    from utils.fixture_utils import load_fixture_definitions_from_qlc
    definitions = load_fixture_definitions_from_qlc(
        {(f.manufacturer, f.model) for f in config.fixtures})
    controller = ShowsArtNetController(
        config, definitions,
        arbiter=OutputArbiter(config=config, sender=_Sender()))
    controller.set_light_lanes(lanes)
    controller.output_enabled = True
    assert controller.start_playback()
    return controller


def _reds(controller, bars, t):
    controller.update_position(t)
    controller.render(0.0)
    maps = controller.dmx_manager.fixture_maps
    return [controller.dmx_manager.get_dmx_data(m.universe)[
                m.base_address + offset]
            for m in maps.values() if m.fixture in bars
            for offset in m.red_channels]


@pytest.mark.parametrize("effect", ["strobe", "waterfall"])
@pytest.mark.parametrize("lanes", ["one", "two"])
def test_colour_block_outlasts_its_dimmer_block(bar_rig, effect, lanes):
    config, bars = bar_rig
    timeline = [_lane("Both", bars, effect, True)] if lanes == "one" else [
        _lane("Colour", bars, None, True), _lane("Dimmer", bars, effect)]
    sought = _reds(_player(config, timeline), bars, 3.0)
    assert set(sought) == {255}
    player = _player(config, timeline)
    during = [_reds(player, bars, frame / 44.0) for frame in range(88)]
    # The effect still shapes the colour while it runs, also from
    # a lane below the colour's.
    assert any(min(frame) < 255 for frame in during[1:])
    assert _reds(player, bars, 3.0) == sought


def test_a_dimmer_block_ended_from_another_thread_mid_frame(bar_rig):
    """Auto's FILL NOW ends the blocks on the UI thread while the output
    thread renders: that frame must still come out."""
    config, bars = bar_rig
    player = _player(config, [_lane("Both", bars, "strobe", True)])
    _reds(player, bars, 1.0)
    manager = player.dmx_manager

    class EndedAfterTheFirstLook(dict):
        def get(self, key, default=None):
            value = super().get(key, default)
            self.pop(key, None)
            return value
    for key, active in list(manager.active_blocks.items()):
        manager.active_blocks[key] = EndedAfterTheFirstLook(active)
    manager.update_dmx(1.1)
    assert any(manager.dmx_touched[bars[0].universe])
