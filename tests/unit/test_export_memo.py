"""The export looks each thing up once, and writes the file as before
(utils/export_memo.py, utils/to_xml/pretty_xml.py)."""

import io
import random
import xml.dom.minidom as minidom
import xml.etree.ElementTree as ET

import numpy as np
import pytest

from config.models import (ColourBlock, Configuration, DimmerBlock,
                           LightBlock, LightLane, MovementBlock)
from demos.generate_large_rig import build_large_show
from effects import DIMMER_REGISTRY, MOVEMENT_REGISTRY
from effects.content import CONTENT_LOOKS
from effects.looks import LOOK_REGISTRY
from effects.spread import SPREADS
from tests.unit.test_content_looks import _stored
from utils import effects_utils
from utils.create_workspace import create_qlc_workspace
from utils.export_memo import kept, one_export
from utils.to_xml.pretty_xml import write_pretty


def test_without_an_export_nothing_is_kept():
    calls = []
    for _ in range(2):
        kept("x", (), (), lambda: calls.append(1))
    assert len(calls) == 2


def test_an_export_asks_once_and_forgets_at_the_end():
    calls, one, other = [], object(), object()

    @one_export
    def export():
        for thing in (one, one, other):
            kept("x", (thing,), (1,), lambda: calls.append(thing))

    export()
    assert calls == [one, other]
    export()
    assert len(calls) == 4


def _random_tree(rng, depth=0):
    text = ["", "a", 'x & y < "z" > \u00e4', "line\r\nend\rlast\n", None]
    element = ET.Element(rng.choice("AB"))
    for name in rng.sample(["ID", "Name", "Caption"], rng.randint(0, 3)):
        # No tab or line end here: minidom lost them before Python 3.13.
        element.set(name, (rng.choice(text[:3]) or "") + "'")
    # Python 3.12 wrote " outside of attributes as &quot;, which reads the same.
    element.text = (rng.choice(text) or "").replace('"', "'")
    if depth < 3:
        for _ in range(rng.randint(0, 4)):
            element.append(_random_tree(rng, depth + 1))
    return element


def test_the_writer_writes_what_minidom_wrote():
    for seed in range(300):
        root = _random_tree(random.Random(seed))
        expected = minidom.parseString(
            ET.tostring(root, encoding="UTF-8")).toprettyxml(indent="  ")
        out = io.StringIO()
        write_pretty(root, out.write)
        assert out.getvalue() == expected.split("\n", 1)[1], seed


def test_tabs_and_line_ends_in_a_name_survive():
    name = "a\tb\nc\r\nd"
    out = io.StringIO()
    write_pretty(ET.Element("A", Name=name), out.write)
    assert ET.fromstring(out.getvalue()).get("Name") == name


def test_a_character_no_parser_reads_is_refused():
    root = ET.Element("A", Name="bad \x0b name")
    with pytest.raises(ValueError):
        write_pretty(root, io.StringIO().write)


def test_a_failed_export_leaves_the_last_file_alone(tmp_path):
    path = tmp_path / "a.qxw"
    path.write_text("the last export")
    config = build_large_show(1, bars=1)
    next(iter(config.fixtures)).name = "bad \x0b name"
    with pytest.raises(ValueError):
        create_qlc_workspace(config, {"generate_vc": False}, str(path))
    assert path.read_text() == "the last export"
    assert [p.name for p in tmp_path.iterdir()] == ["a.qxw"]


def test_an_export_reads_each_mode_only_a_few_times(tmp_path, monkeypatch):
    seen = []
    find = effects_utils._find_channels
    monkeypatch.setattr(effects_utils, "_find_channels", lambda d, m, p: (
        seen.append((id(d), m, tuple(p))), find(d, m, p))[1])
    config = build_large_show(1, bars=8)
    create_qlc_workspace(config, {"generate_vc": False},
                         str(tmp_path / "a.qxw"))
    # Was once per lamp and step: thousands. One per mode and list of names.
    assert len(seen) < 100


def varied_show(seed, bars=16, transition="gradual"):
    """A rig of one of everything with looks, texts, pictures and movement
    directions, single and overlapping, before and after a tempo change."""
    rng = random.Random(seed)
    config = build_large_show(3, bars=bars)
    song, = config.songs.values()
    song.parts[1].bpm = 96.0
    song.parts[1].transition = transition
    pixels = np.random.default_rng(seed).integers(0, 255, (6, 9, 3))
    looks = [*LOOK_REGISTRY, *CONTENT_LOOKS]
    names = list(config.groups)

    def part(cls, start, end, **values):
        fade = rng.choice((0.0, 0.0, 0.7))
        if cls is not MovementBlock:
            values.update(ramp_in=fade, ramp_out=fade)
        return cls(start, end, crossfade=bool(fade), **values)

    def direction():
        return dict(spread=rng.choice(SPREADS),
                    spread_mirror=rng.random() < 0.3,
                    spread_blocks=rng.choice((1, 1, 2)),
                    effect_speed=rng.choice(("1/2", "1", "2")))

    lanes = []
    for number, targets in enumerate(
            [[n] for n in names] + [names[:4], names[3:]]):
        blocks = []
        for turn in range(4):
            start = turn * 6.0 + rng.choice((0.0, 0.37))
            end = start + rng.choice((3.0, 5.5))
            block = LightBlock(start, end, "")
            for a, b in ([(start, end)] if rng.random() < 0.5 else
                         [(start, start + 2.0), (start + 1.2, end)]):
                look = looks[(number * 5 + turn + len(blocks)) % len(looks)]
                block.dimmer_blocks.append(part(
                    DimmerBlock, a, b, intensity=220.0,
                    effect_type=rng.choice(sorted(DIMMER_REGISTRY)),
                    **direction()))
                block.colour_blocks.append(part(
                    ColourBlock, a, b, red=250.0, green=90.0,
                    blue=float(rng.randrange(255)),
                    look=look if rng.random() < 0.8 else "",
                    effect_speed=rng.choice(("1/2", "1", "2")),
                    second_color=rng.choice((None, [0.0, 60.0, 255.0])),
                    look_text="Hi 5",
                    look_picture=_stored(pixels),
                    look_fit=rng.random() < 0.5,
                    look_drift=rng.random() < 0.5))
                block.movement_blocks.append(part(
                    MovementBlock, a, b,
                    effect_type=rng.choice(sorted(MOVEMENT_REGISTRY)),
                    phase_offset_enabled=True, phase_offset_degrees=30.0,
                    target_plane_name=rng.choice((None, "Floor")),
                    target_point=rng.choice((None, [1.0, -6.0, 1.5])),
                    **direction()))
            blocks.append(block)
        lanes.append(LightLane(f"L{number}", targets, light_blocks=blocks,
                               lane_id=f"varied-{number}"))
    song.timeline_data.lanes = lanes
    return config


def test_the_memo_does_not_change_the_file(tmp_path):
    config = varied_show(1, transition="instant")
    with_memo, without = tmp_path / "a.qxw", tmp_path / "b.qxw"
    create_qlc_workspace(config, {"generate_vc": False}, str(with_memo))
    create_qlc_workspace.__wrapped__(config, {"generate_vc": False},
                                     str(without))
    assert with_memo.read_bytes() == without.read_bytes()
    assert with_memo.stat().st_size > 100_000


def test_the_universes_are_written_in_the_order_of_their_numbers(tmp_path):
    """After a gap QLC+ skips every universe with a lower number, with its
    outputs. A saved project holds them as text: 1, 10, 11, 2."""
    path = tmp_path / "big.lms"
    build_large_show(12, bars=1).save(str(path))
    config = Configuration.load(str(path))
    create_qlc_workspace(config, {"generate_vc": False},
                         str(tmp_path / "a.qxw"))
    written = [e.get("ID") for e in ET.parse(tmp_path / "a.qxw").iter()
               if e.tag.endswith("Universe") and e.get("ID")]
    assert written == [str(n) for n in range(12)]
