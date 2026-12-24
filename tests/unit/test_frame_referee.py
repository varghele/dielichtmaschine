"""The referee for faster ways to calculate the light
(scripts/frame_referee.py): it must notice every wrong channel, and say
nothing about one that is right."""

import json

import numpy as np
import pytest

from scripts import frame_referee as referee

CASE = "movement/circle/point"


class Off(referee.Today):
    """Today's light, with one channel off by ``by`` in one frame."""
    by, channel, number = 0, 7, 0

    def frame(self, position, now):
        node, viewer = super().frame(position, now)
        self.number += 1
        if self.number == 40 and self.by:
            values = bytearray(node[1])
            old = values[self.channel]
            values[self.channel] = old + self.by if old < 128 \
                else old - self.by
            node[1] = bytes(values)
        return node, viewer


class OffByOne(Off):
    by = 1


class OffByTwo(Off):
    by = 2


class Broken(referee.Today):
    def frame(self, position, now):
        raise RuntimeError("no light today")


class Missing(referee.Today):
    def frame(self, position, now):
        node, viewer = super().frame(position, now)
        return {u: v for u, v in node.items() if u != 2}, viewer


HERE = "tests.unit.test_frame_referee:"


@pytest.fixture(scope="module")
def folder(tmp_path_factory):
    folder = str(tmp_path_factory.mktemp("reference"))
    [result] = referee.record(folder, [CASE])
    assert result["lit"] and result["moves"]
    return folder


def _verdict(folder, engine, tolerance=1):
    return referee.check_case(folder, CASE, HERE + engine, tolerance)


def test_todays_output_is_correct_to_the_last_bit(folder):
    result = referee.check(folder, patterns=[CASE], tolerance=0)
    assert result == {"cases": 1, "wrong": 0, "exact": 1, "correct": True,
                      "first": None}


def test_several_at_once_give_the_same_verdict(folder):
    result = referee.check(folder, patterns=[CASE, "dimmer/static/line"],
                           jobs=2)
    assert (result["cases"], result["wrong"]) == (2, 1)
    assert result["first"]["case"] == "dimmer/static/line"
    assert "no reference" in result["first"]["first"]


def test_a_failing_worker_is_not_silent(folder):
    with pytest.raises(SystemExit, match="worker failed"):
        list(referee.in_parallel("check", ["no/such", "case"], 2))


def test_a_wrong_channel_is_found_and_named(folder):
    verdict = _verdict(folder, "OffByTwo")
    assert not verdict["correct"]
    assert verdict["frames"] == 1 and verdict["channels"] == 1
    assert verdict["where"]["frame"] == 39
    assert verdict["where"]["universe"] == 1
    assert verdict["where"]["channel"] == 8
    assert "its channel 8" in verdict["first"]


def test_rounding_is_allowed_unless_asked(folder):
    verdict = _verdict(folder, "OffByOne")
    assert verdict["correct"] and not verdict["exact"]
    assert not _verdict(folder, "OffByOne", tolerance=0)["correct"]


def test_a_crash_and_a_missing_universe_are_wrong(folder):
    assert "no light today" in _verdict(folder, "Broken")["first"]
    assert "universes" in _verdict(folder, "Missing")["first"]


def test_sixteen_bit_channels_count_as_one_number():
    def frame(coarse, fine):
        values = np.zeros((1, 1, 512), np.uint8)
        values[0, 0, :2] = coarse, fine
        return values
    pairs = [(0, 0, 1)]

    def off(one, other, tolerance=1):
        return referee.off_by(frame(*one), frame(*other), pairs, [0],
                              tolerance).max()
    assert off((10, 255), (11, 0)) == 0         # one step over the edge
    assert off((10, 0), (10, 2)) == 1
    assert off((10, 0), (11, 0)) == 1           # 256 steps are not rounding
    assert off((10, 255), (11, 0), tolerance=0) == 1


def test_every_effect_and_demo_has_a_case():
    names = set(referee.cases())
    assert {f"demo/{n}" for n in referee.DEMOS} <= names
    for effect in referee.DIMMER_REGISTRY:
        assert f"dimmer/{effect}/line" in names
    for effect in referee.MOVEMENT_REGISTRY:
        assert f"movement/{effect}/free" in names
    for look in referee.LOOK_REGISTRY:
        assert f"look/{look}" in names


def test_what_a_faster_calculation_forgets_has_a_case():
    names = set(referee.cases())
    for shape in referee.MOVEMENT_REGISTRY:
        assert f"crossfade/{shape}" in names
    for look in [*referee.LOOK_REGISTRY, "text", "picture"]:
        assert {f"look-block/{look}/one", f"look-block/{look}/two"} <= names
    assert {"pool/text", "live/scenes", "pause/looks", "preflight/items",
            "auto/loud", "speed/limit", "hold/paused", "edit/rig",
            "rig/many-groups", "rig/no-definition",
            "rig/two-on-one-address"} <= names


@pytest.mark.parametrize("name", [
    "auto/quiet", "pause/looks", "preflight/items", "live/scenes",
    "edit/tempo", "pool/text"])
def test_the_rare_layers_make_light(name):
    case = referee.cases()[name]
    config = case.build()
    engine = referee.Today(config, case.song)
    try:
        viewer = referee.play(engine, case, config)["viewer"]
    finally:
        engine.close()
    assert viewer.any() and (viewer != viewer[:1]).any()


def test_times_come_from_the_middle_run():
    def run(ms):
        return {"wall": [ms] * 5, "cpu": [ms] * 5, "built": 1.0}
    assert referee.middle_of([run(3), run(90), run(4)])["wall"]["median"] == 4


def test_how_the_time_grows():
    sizes = [1, 2, 5, 10, 20, 40]
    even = referee.growth(sizes, [0.5 * n for n in sizes])
    assert even["power"] == even["last"] == 1
    square = [0.5 * n + 0.1 * n * n for n in sizes]
    assert 1.4 < referee.growth(sizes, square)["last"] < 2
    low, high = referee.expected_at(400, sizes, [0.5 * n for n in sizes])
    assert low == pytest.approx(200, rel=0.02) == high


def test_the_results_list_puts_correct_and_fast_on_top(tmp_path):
    board = str(tmp_path / "lists" / "results.jsonl")

    def entry(name, correct, ms):
        times = {"all": {"now": {"cpu": {"median": ms, "p99": ms}},
                         "times faster": 1.0}}
        return {"name": name, "commit": "abc", "changed": False,
                "date": "today", "load": 1, "universes": 20, "mix": "mixed",
                "check": {"correct": correct, "wrong": 1, "cases": 2},
                "times": times if correct else None}
    for line in (entry("wrong", False, 1), entry("slow", True, 9),
                 entry("fast", True, 2)):
        referee.add_to_board(board, line)
    lines = referee.board_lines(board)
    assert [line.split()[0] for line in lines] == ["fast", "slow", "wrong"]
    assert "WRONG in 1 of 2" in lines[2]
    with open(board) as file:
        assert all(json.loads(line) for line in file)
