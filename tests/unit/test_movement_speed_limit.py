"""Auto mode's movement speed limit in degrees per second, per axis of
the head and at any frame rate (code review 2026-12 #29)."""

import pytest

from auto.dmx_output import AutoDMXController
from auto.engine import AutoShowEngine
from config.models import (
    Configuration, Fixture, FixtureGroup, FixtureMode, MovementBlock,
)
from utils.artnet.arbiter import OutputArbiter

LIMIT = 90.0


class _Sender:
    target_ip = ""

    def send_dmx(self, *a, **k):
        return True

    def close(self):
        pass


@pytest.fixture(params=[(540, 190), (630, 270), (0, 0)])
def head(request):
    """A running Auto output with one mover and the limit set."""
    pan_max, tilt_max = request.param
    fixture = Fixture(
        universe=1, address=1, manufacturer="M", model="X", name="H",
        groups=["G"], current_mode="m", type="MH",
        available_modes=[FixtureMode("m", 2)])
    config = Configuration(
        fixtures=[fixture], groups={"G": FixtureGroup("G", [fixture])})
    definition = {
        "manufacturer": "M", "model": "X",
        "channels": [
            {"name": "Pan", "preset": "PositionPan", "group": "Pan",
             "capabilities": []},
            {"name": "Tilt", "preset": "PositionTilt", "group": "Tilt",
             "capabilities": []}],
        "modes": [{"name": "m", "channels": [
            {"number": 0, "name": "Pan"}, {"number": 1, "name": "Tilt"}]}],
        "physical": {"pan_max": pan_max, "tilt_max": tilt_max}}
    controller = AutoDMXController(
        config, {"M_X": definition},
        arbiter=OutputArbiter(config=config, sender=_Sender()))
    engine = AutoShowEngine(config, {})
    engine.tick = lambda now: None      # the blocks come from the test
    controller.set_engine(engine)
    engine.set_max_movement_speed(LIMIT)
    controller._running = True
    fixture_map = controller.dmx_manager.fixture_maps["H"]
    ranges = (fixture_map.pan_range, fixture_map.tilt_range)

    def frame(now):
        """(pan, tilt) in degrees."""
        values, _mask = controller.render(now)[1]
        return [v * r / 255.0 for v, r in zip(values, ranges)]

    def move(to):
        controller.dmx_manager.block_started(
            "lane", [fixture], MovementBlock(
                0.0, 1e6, effect_type="static", pan=to, tilt=to),
            "movement", 0.0)
    return controller, frame, move, [r / 255.0 for r in ranges]


@pytest.mark.parametrize("rate", [30.0, 44.0, 100.0])
def test_the_set_value_is_the_maximum(head, rate):
    _controller, frame, move, dmx_step = head
    move(0)
    start = frame(100.0)
    move(255)
    for i in range(1, int(rate) + 1):
        end = frame(100.0 + i / rate)
    for a, b, step in zip(start, end, dmx_step):
        assert b - a == pytest.approx(LIMIT, abs=2 * step)


def test_letting_go_and_starting_again_is_limited_too(head):
    """Without a block the head goes to its centre."""
    controller, frame, move, dmx_step = head
    move(0)
    last = frame(100.0)
    for i in range(1, 200):
        if i == 50:
            controller.dmx_manager.block_ended("lane", "movement")
        elif i == 100:
            move(255)
        now = frame(100.0 + i / 44.0)
        for a, b, step in zip(last, now, dmx_step):
            assert abs(b - a) <= LIMIT / 44.0 + step + 1e-6
        last = now


def test_a_stall_is_not_made_up_for(head):
    _controller, frame, move, dmx_step = head
    move(0)
    start = frame(100.0)
    move(255)
    end = frame(105.0)
    for a, b, step in zip(start, end, dmx_step):
        assert b - a <= LIMIT * 0.1 + step


def test_no_limit_moves_at_once(head):
    controller, frame, move, _step = head
    controller._engine.set_max_movement_speed(0.0)
    move(0)
    frame(100.0)
    move(255)
    pan, tilt = frame(100.01)
    fixture_map = controller.dmx_manager.fixture_maps["H"]
    assert (pan, tilt) == (fixture_map.pan_range, fixture_map.tilt_range)
