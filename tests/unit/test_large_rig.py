"""The large rigs for measuring (demos/generate_large_rig.py) and the
benchmark that runs on them (scripts/benchmark_universes.py): the rig is
what it says, nothing can reach a network, and the figures are right."""

import time

import pytest

from config.models import Configuration
from demos.generate_large_rig import (
    KINDS, MIXES, SONG, build_large_rig, build_large_show, main,
)
from scripts import benchmark_universes as benchmark
from utils.artnet.arbiter import (
    artnet_targets_from_config, universe_mapping_from_config,
)


@pytest.mark.parametrize("mix", sorted(MIXES))
def test_every_universe_is_full_and_nothing_overlaps(mix):
    config = build_large_rig(4, mix)
    used = {}
    for fixture in config.fixtures:
        mode = next(m for m in fixture.available_modes
                    if m.name == fixture.current_mode)
        channels = used.setdefault(fixture.universe, [])
        channels.extend(range(fixture.address,
                              fixture.address + mode.channels))
    assert {u: sorted(c) for u, c in used.items()} == {
        u: list(range(1, 513)) for u in (1, 2, 3, 4)}


def test_the_kinds_have_as_many_lamps_as_the_docs_say():
    lamps = {kind: sum(group[4] for group in groups)
             for kind, groups in KINDS.items()}
    assert lamps == {"heads": 18, "pixels": 11, "washes": 51}


def test_universes_past_sixteen_get_numbers_of_their_own():
    config = build_large_rig(40)
    assert universe_mapping_from_config(config) == {
        u: u - 1 for u in range(1, 41)}
    assert config.universes[18].output["parameters"]["subnet"] == "1"
    assert config.universes[18].output["parameters"]["universe"] == "1"


def test_it_only_ever_addresses_this_computer():
    config = build_large_rig(20, nodes=4)
    targets = [config.universes[u].output["parameters"]["ip"]
               for u in range(1, 21)]
    assert sorted(set(targets)) == [f"127.0.0.{n}" for n in (2, 3, 4, 5)]
    assert all(targets.count(ip) == 5 for ip in set(targets))
    assert list(artnet_targets_from_config(config).values()) == targets


@pytest.mark.parametrize("ip", ["255.255.255.255", "2.0.0.1", "192.168.1.5"])
def test_the_sender_of_the_benchmark_refuses_a_network(ip):
    with pytest.raises(ValueError):
        benchmark.LoopbackSender(ip)
    sender = benchmark.LoopbackSender("127.0.0.2")
    with pytest.raises(ValueError):
        sender.target_ip = ip
    assert sender.target_ip == "127.0.0.2"


def test_the_same_file_every_time_and_it_loads(tmp_path):
    first, second = tmp_path / "a.lms", tmp_path / "b.lms"
    assert main(["3", "--bars", "16", "--out", str(first)]) == 0
    assert main(["3", "--bars", "16", "--out", str(second)]) == 0
    assert first.read_bytes() == second.read_bytes()
    loaded = Configuration.load(str(first))
    lanes = loaded.songs[SONG].timeline_data.lanes
    assert len(loaded.fixtures) == 80
    assert {t for lane in lanes for t in lane.fixture_targets} \
        == set(loaded.groups)
    assert len({lane.lane_id for lane in lanes}) == len(lanes)


@pytest.fixture(params=["table", "classic"])
def rig(monkeypatch, request):
    """Three universes whose packets are kept instead of sent."""
    sent = []
    monkeypatch.setattr(
        benchmark.LoopbackSender, "send_dmx",
        lambda self, universe, values, force=False:
        sent.append((self.target_ip, universe, bytes(values))))
    rig = benchmark.Rig(build_large_show(3, bars=16), engine=request.param)
    rig.sent = sent
    yield rig
    rig.close()


@pytest.mark.parametrize("scene, busy", [
    ("timeline", "playback"), ("look", "live"), ("effects-stagger", "live")])
def test_a_scene_lights_every_universe(rig, scene, busy):
    figures = benchmark.measure_ticks(rig, scene, ticks=6)
    assert figures["ticks"] == 6
    assert figures["parts"][
        "table" if rig.arbiter.uses_table else busy] > 0
    assert 0 < figures["median"] <= figures["p95"] <= figures["worst"]
    last = {u: values for ip, u, values in rig.sent if ip == benchmark.NODE}
    assert sorted(last) == [0, 1, 2]
    assert all(any(values) for values in last.values())
    # Nothing of the stopwatch stays behind.
    assert "render" not in vars(rig.player)
    assert "render" not in vars(rig.live)
    assert benchmark.arbiter_module.compose.__name__ == "compose"


def test_scenes_follow_one_another_clean(rig):
    benchmark.measure_ticks(rig, "all", ticks=2)
    benchmark.measure_ticks(rig, "idle", ticks=2)
    assert not rig.engine.active_slots()
    assert rig.arbiter.playback_slot_owner() is None


def test_the_wire_figures():
    # Two universes, 20 ms apart, the second one 2 ms behind the first.
    arrived = [packet for n in range(5) for packet in (
        (n * 0.020, 0, 2 * n), (n * 0.020 + 0.002, 1, 2 * n + 1))]
    figures = benchmark.wire_figures(arrived)
    assert figures["packets"] == 10 and figures["universes"] == 2
    assert figures["gap"]["median"] == pytest.approx(20)
    assert figures["burst"]["worst"] == pytest.approx(2)
    assert benchmark.wire_figures([]) == {"packets": 0}


def test_the_window_benchmark_samples_the_call_stack(tmp_path):
    from scripts.benchmark_window import StackSampler
    sampler = StackSampler()
    sampler.active = True
    sampler.start()
    deadline = time.monotonic() + 10
    while not sampler.counts and time.monotonic() < deadline:
        time.sleep(0.01)
    sampler.active = False
    sampler.write(str(tmp_path / "stacks"))
    line = (tmp_path / "stacks").read_text().splitlines()[0]
    assert line.startswith("MainThread;")
    assert "test_the_window_benchmark_samples_the_call_stack (tests/" in line
    assert int(line.rsplit(" ", 1)[1]) >= 1


def test_a_name_the_live_tab_does_not_know_is_refused(rig):
    """It would stay dark, and the measurement would look too good."""
    rig.set_scene("effects")
    slots = rig.engine.active_slots()
    assert any(slot.startswith("intensity:") for slot in slots)
    assert any(slot.startswith("movement:") for slot in slots)
    rig.state.intensities = {next(iter(rig.config.groups)): "intensity/none"}
    with pytest.raises(ValueError, match="intensity/none"):
        rig.sync_live()
