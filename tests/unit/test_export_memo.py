"""The export looks each thing up once, and writes the file as before
(utils/export_memo.py, utils/to_xml/pretty_xml.py)."""

import io
import random
import xml.dom.minidom as minidom
import xml.etree.ElementTree as ET

import pytest

from demos.generate_large_rig import build_large_show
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
        element.set(name, (rng.choice(text) or "") + "\t'")
    element.text = rng.choice(text)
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


def test_a_character_no_parser_reads_is_refused():
    root = ET.Element("A", Name="bad \x0b name")
    with pytest.raises(ValueError):
        write_pretty(root, io.StringIO().write)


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
