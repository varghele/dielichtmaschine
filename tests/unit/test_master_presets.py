# tests/unit/test_master_presets.py
"""Unit tests for master preset generation and virtual console export."""

import os
import pytest
import xml.etree.ElementTree as ET
from config.models import (
    Configuration, Fixture, FixtureMode, FixtureGroup, Universe, Song, ShowPart
)

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))


@pytest.fixture
def rgb_fixture():
    return Fixture(
        universe=1, address=1, manufacturer="Generic", model="RGBW",
        name="F1", group="Wash", current_mode="4ch",
        available_modes=[FixtureMode("4ch", 4)]
    )


@pytest.fixture
def simple_config(rgb_fixture):
    return Configuration(
        fixtures=[rgb_fixture],
        groups={"Wash": FixtureGroup("Wash", [rgb_fixture])},
        universes={1: Universe(id=1, name="Uni 1", output={"plugin": "ArtNet"})},
        songs={"S1": Song(name="S1", parts=[
            ShowPart(name="P1", color="#fff", signature="4/4", bpm=120, num_bars=4, transition="instant")
        ])}
    )


class TestMasterPresetsStructure:

    def test_returns_flat_dict(self):
        """create_master_presets should return a flat Dict[str, int]."""
        from utils.to_xml.preset_scenes_to_xml import create_master_presets

        engine = ET.Element("Engine")
        config = Configuration(
            groups={"G": FixtureGroup("G", [])},
        )
        result, next_id = create_master_presets(engine, 100, config, {}, {})
        assert isinstance(result, dict)
        # All values should be ints (function IDs)
        for k, v in result.items():
            assert isinstance(k, str)
            assert isinstance(v, int)

    def test_key_prefixes(self):
        """Keys should have Scene_, Color_, or Effect_ prefixes."""
        from utils.to_xml.preset_scenes_to_xml import create_master_presets

        engine = ET.Element("Engine")
        config = Configuration(
            groups={"G": FixtureGroup("G", [])},
        )
        result, _ = create_master_presets(engine, 100, config, {}, {})
        valid_prefixes = ("Scene_", "Color_", "Effect_")
        for k in result:
            assert any(k.startswith(p) for p in valid_prefixes), \
                f"Key '{k}' doesn't start with a valid prefix"

    def test_no_movement_keys(self):
        """Movement_ keys should not be generated (removed feature)."""
        from utils.to_xml.preset_scenes_to_xml import create_master_presets

        engine = ET.Element("Engine")
        config = Configuration(
            groups={"G": FixtureGroup("G", [])},
        )
        result, _ = create_master_presets(engine, 100, config, {}, {})
        for k in result:
            assert not k.startswith("Movement_"), f"Unexpected movement key: {k}"


def _export_functions(config, tmp_path):
    """Name -> function of a full workspace export, scene and step
    values as {fixture id: {channel: value}}."""
    from utils.create_workspace import create_qlc_workspace
    from utils.export_cli import DEFAULT_VC_OPTIONS
    out = tmp_path / "out.qxw"
    create_qlc_workspace(config, DEFAULT_VC_OPTIONS, output_path=str(out))
    ns = "{http://www.qlcplus.org/Workspace}"
    scenes, chasers, names = {}, {}, {}
    engine = ET.parse(out).getroot().find(ns + "Engine")
    for function in engine.iter(ns + "Function"):
        names[function.get("ID")] = function.get("Name")
        if function.get("Type") == "Scene":
            entries = [(int(v.get("ID")), v.text or "")
                       for v in function.iter(ns + "FixtureVal")]
            ids = [fixture_id for fixture_id, _ in entries]
            assert len(ids) == len(set(ids)), function.get("Name")
            scenes[function.get("ID")] = {
                fixture_id: dict(zip(*[iter(map(int, text.split(",")))] * 2))
                for fixture_id, text in entries}
        elif function.get("Type") == "Chaser":
            chasers[function.get("Name")] = [
                step.text for step in function.iter(ns + "Step")]
    looks = {names[i]: values for i, values in scenes.items()}
    chases = {name: [scenes[i] for i in steps]
              for name, steps in chasers.items()}
    return looks, chases


def _demo_rig(name):
    return Configuration.load(os.path.join(
        REPO_ROOT, "demos", "rigs", f"{name}.lms"))


class TestFixtureInTwoGroups:
    """Master looks and effects treat a fixture once, as a member of its
    primary group (code review 2026-12, #35)."""

    def _with_group_all(self, first):
        config = _demo_rig("club_band")
        everyone = FixtureGroup("All", list(config.fixtures))
        for fixture in config.fixtures:
            fixture.groups.append("All")
        config.groups = ({"All": everyone, **config.groups} if first
                         else {**config.groups, "All": everyone})
        return config

    def test_master_functions_are_those_of_the_plain_rig(self, tmp_path):
        looks, chases = _export_functions(_demo_rig("club_band"), tmp_path)
        shared, shared_chases = _export_functions(
            self._with_group_all(first=False), tmp_path)
        masters = [name for name in looks if name.startswith(
            ("Scene - ", "Color - "))]
        assert len(masters) == 12
        for name in masters:
            assert shared[name] == looks[name], name
        assert len(chases) == 8
        assert shared_chases == chases

    def test_every_fixture_has_its_own_ping_pong_step(self, tmp_path):
        config = self._with_group_all(first=True)
        _, chases = _export_functions(config, tmp_path)
        steps = chases["Effect - Ping Pong"]
        assert len(steps) == len(config.fixtures)
        full = [[fixture for fixture, values in step.items()
                 if set(values.values()) == {255}] for step in steps]
        assert sorted(full) == [[i] for i in range(len(config.fixtures))]

    def test_scene_colour_comes_from_the_primary_group(self, tmp_path):
        config = self._with_group_all(first=True)
        looks, _ = _export_functions(config, tmp_path)
        # Fire goes red, orange, yellow, red-orange over the groups:
        # All, Back Wash, Blinder, Front PARs
        par = next(i for i, f in enumerate(config.fixtures)
                   if f.groups[0] == "Front PARs")
        fire = looks["Scene - Fire"][par]
        assert [fire[ch] for ch in (0, 1, 2, 3)] == [255, 255, 60, 0]


class TestMastersOpenEveryDimmer:
    """A definition calls its dimmer IntensityDimmer or
    IntensityMasterDimmer; the masters knew only the first (#36)."""

    # club_band: wheel spot (dimmer 5, wheel 7), RGB wash (dimmer 0)
    SPOT_DIMMER, SPOT_WHEEL, WASH_DIMMER = 5, 7, 0

    @pytest.fixture
    def club(self, tmp_path):
        config = _demo_rig("club_band")
        looks, chases = _export_functions(config, tmp_path)
        spots, washes = ([i for i, f in enumerate(config.fixtures)
                          if f.groups == [group]]
                         for group in ("Movers", "Back Wash"))
        assert spots and washes
        return looks, chases, spots, washes

    @pytest.mark.parametrize("colour", ["Red", "Blue", "Green", "White",
                                        "Amber"])
    def test_colours_match_the_group_buttons(self, club, colour):
        looks, _, spots, washes = club
        for group, members in (("Movers", spots), ("Back Wash", washes)):
            for i in members:
                assert (looks[f"Color - {colour}"][i]
                        == looks[f"{group} - {colour}"][i])

    def test_scenes_and_party_light_them(self, club):
        looks, chases, spots, washes = club
        shown = [v for name, v in looks.items() if name.startswith("Scene - ")]
        shown += chases["Master - Party"]
        assert len(shown) == 7 + 7
        for look in shown:
            assert all(look[i][self.SPOT_DIMMER] == 255 for i in spots)
            assert all(look[i][self.WASH_DIMMER] == 255 for i in washes)

    def test_wheel_shows_the_nearest_colour(self, club):
        looks, chases, spots, _ = club
        wheel = {"white": 12, "red": 37, "yellow": 63, "light blue": 88,
                 "green": 113, "amber": 138, "violet": 163, "blue": 188}
        assert [step[spots[0]][self.SPOT_WHEEL]
                for step in chases["Master - Party"]] == [
            wheel[c] for c in ("red", "amber", "yellow", "green",
                               "light blue", "blue", "violet")]
        assert (looks["Scene - Warm White"][spots[0]][self.SPOT_WHEEL]
                == wheel["white"])

    @pytest.mark.parametrize("name", ["Master - Pulse", "Master - Sparkle"])
    def test_dimmer_effects_reach_them(self, club, name):
        _, chases, spots, washes = club
        for step in chases[name]:
            assert all(set(step[i]) == {self.SPOT_DIMMER} for i in spots)
            assert all(set(step[i]) == {self.WASH_DIMMER} for i in washes)

    def test_a_fixture_without_dimmer_gets_colour_only(self, tmp_path):
        config = _demo_rig("dj_edm")
        looks, chases = _export_functions(config, tmp_path)
        bar = next(i for i, f in enumerate(config.fixtures)
                   if f.groups == ["Pixel Bars"])
        assert looks["Color - Red"][bar] == {
            ch: 255 if ch % 4 == 0 else 0
            for ch in range(40) if ch % 4 != 3}
        assert all(bar not in step for step in chases["Master - Pulse"])


class TestVirtualConsoleConstants:

    def test_button_size(self):
        from utils.to_xml.virtual_console_to_xml import BUTTON_SIZE
        assert BUTTON_SIZE == 40

    def test_show_button_size(self):
        from utils.to_xml.virtual_console_to_xml import SHOW_BUTTON_SIZE
        assert SHOW_BUTTON_SIZE == 75


class TestProgressDialogWithLog:

    def test_import(self):
        from gui.progress_manager import ProgressDialogWithLog, _LogWriter
        assert ProgressDialogWithLog is not None
        assert _LogWriter is not None

    def test_log_writer_buffers_lines(self):
        """LogWriter should buffer until newline."""
        from gui.progress_manager import _LogWriter

        mock_dialog = type('MockDialog', (), {
            'append_log': lambda self, text: collected.append(text)
        })()
        collected = []

        writer = _LogWriter(mock_dialog)
        writer.write("hello ")
        assert len(collected) == 0  # No newline yet

        writer.write("world\n")
        assert len(collected) == 1
        assert collected[0] == "hello world"

    def test_log_writer_flush(self):
        from gui.progress_manager import _LogWriter

        collected = []
        mock_dialog = type('MockDialog', (), {
            'append_log': lambda self, text: collected.append(text)
        })()

        writer = _LogWriter(mock_dialog)
        writer.write("partial")
        writer.flush()
        assert len(collected) == 1
        assert collected[0] == "partial"
