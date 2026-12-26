# tests/unit/test_config_migrations.py
"""Project file ``schema_version`` and the ordered migration steps.

Pins:

- ``config/migrations.py`` STEPS are contiguous (one step per version,
  0 -> CURRENT), uniquely named, and ``migrate`` runs exactly the
  pending ones in order: all of them for a version 0 (unstamped) file,
  none for a current file.
- A newer-than-this-build stamp loads best effort and warns; a garbage
  stamp is treated as 0 and warns.
- Every save (YAML, .lms, autosave) stamps CURRENT, and the stamp gates
  the steps (a stamped file is not migrated again).
- The version 0 -> 1 step reproduces the pre-versioning load: legacy
  ``shows:`` -> ``songs``, fixture ``group:`` -> ``groups``, deprecated
  ``direction`` / ``rotation`` dropped.
- The version 1 -> 2 step drops the dead
  ``MovementBlock.interpolate_from_previous`` key from compact movement
  templates and inline movement blocks; a version 1 file re-saves with
  only the key lines dropped and the stamp bumped; block and riff
  ``from_dict`` ignore the key silently, and no save writes it.
- The version 3 -> 4 step gives every truss the height it hung at: that
  of its layer, else that of its lamps.
- Every legacy fixture and demo loads to the same model as its re-save.
"""

from __future__ import annotations

import os
import pickle
from dataclasses import asdict
from pathlib import Path

import pytest
import yaml

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from config import migrations
from config.migrations import (
    CURRENT_SCHEMA_VERSION, SCHEMA_VERSION_KEY, STEPS, MigrationStep,
    migrate, read_version, steps_between,
)
from config.models import (
    Configuration, Fixture, FixtureGroup, FixtureMode, MovementBlock, Riff,
    RiffMovementBlock, StageElement, StageLayer, Universe,
)
from riffs.riff_library import RiffLibrary
from utils import user_warnings
from utils.autosave import write_snapshot

REPO_ROOT = Path(__file__).resolve().parents[2]
LEGACY_FIXTURE = REPO_ROOT / "tests" / "fixtures" / "legacy_band_midsize.yaml"
# Stamped schema 1 and still carrying interpolate_from_previous: the
# version 1 coverage, keep it as written.
V1_FIXTURE = REPO_ROOT / "tests" / "fixtures" / "ramps_crossfade.lms"
DEAD_KEY = "interpolate_from_previous"
PROJECT_FILES = sorted(
    list((REPO_ROOT / "tests" / "fixtures").glob("*.yaml"))
    + list((REPO_ROOT / "demos" / "rigs").glob("*.lms"))
    + list((REPO_ROOT / "demos" / "shows").glob("*.lms"))
    + list((REPO_ROOT / "demos" / "reference").glob("*.yaml")))


def _config():
    mode = FixtureMode(name="Standard", channels=6)
    fixtures = [
        Fixture(universe=1, address=1, manufacturer="TestMfr",
                model="TestModel", name="Par 1", current_mode="Standard",
                available_modes=[mode], groups=["Front"]),
        Fixture(universe=1, address=7, manufacturer="TestMfr",
                model="TestModel", name="Par 2", current_mode="Standard",
                available_modes=[mode], groups=["Front", "Warm"]),
    ]
    return Configuration(
        fixtures=fixtures,
        groups={"Front": FixtureGroup("Front", list(fixtures)),
                "Warm": FixtureGroup("Warm", [fixtures[1]])},
        universes={1: Universe(id=1, name="Universe 1", output={})},
    )


def _load_messages(path):
    user_warnings.get_log().clear()
    config = Configuration.load(str(path))
    messages = [e.message for e in user_warnings.get_log().entries()
                if e.category == "config-load"]
    user_warnings.get_log().clear()
    return config, messages


def _raw(path):
    return yaml.safe_load(Path(path).read_text())


def _model(config):
    return asdict(config)


# ---------------------------------------------------------------------------
# The step table
# ---------------------------------------------------------------------------

class TestStepTable:

    def test_steps_are_contiguous_from_zero_to_current(self):
        assert [s.from_version for s in STEPS] == \
            list(range(CURRENT_SCHEMA_VERSION))

    def test_step_names_are_unique(self):
        names = [s.name for s in STEPS]
        assert len(names) == len(set(names))

    def test_v0_needs_every_step_and_current_needs_none(self):
        assert steps_between(0, CURRENT_SCHEMA_VERSION) == STEPS
        assert steps_between(CURRENT_SCHEMA_VERSION,
                             CURRENT_SCHEMA_VERSION) == []


class TestMigrateRunner:

    @pytest.fixture
    def recorded(self, monkeypatch):
        calls = []
        steps = [MigrationStep(n, f"s{n}",
                               lambda data, n=n: calls.append(n))
                 for n in range(3)]
        monkeypatch.setattr(migrations, "STEPS", steps)
        monkeypatch.setattr(migrations, "CURRENT_SCHEMA_VERSION", 3)
        return calls

    def test_unstamped_file_runs_all_steps_in_order(self, recorded):
        data = {"fixtures": []}
        assert migrations.migrate(data) == (0, [])
        assert recorded == [0, 1, 2]

    def test_partial_version_runs_only_the_pending_steps(self, recorded):
        migrations.migrate({SCHEMA_VERSION_KEY: 1})
        assert recorded == [1, 2]

    def test_current_file_runs_no_step(self, recorded):
        data = {SCHEMA_VERSION_KEY: 3}
        assert migrations.migrate(data) == (3, [])
        assert recorded == []
        assert SCHEMA_VERSION_KEY not in data

    def test_newer_file_runs_no_step_and_warns(self, recorded):
        version, warnings = migrations.migrate({SCHEMA_VERSION_KEY: 9})
        assert version == 9 and recorded == []
        assert len(warnings) == 1 and "newer version" in warnings[0]

    @pytest.mark.parametrize("garbage", ["abc", "1", 1.5, True, -1, None,
                                         [1]])
    def test_garbage_stamp_is_version_zero_with_a_warning(self, garbage,
                                                          recorded):
        version, warnings = migrations.migrate(
            {SCHEMA_VERSION_KEY: garbage})
        assert version == 0
        assert recorded == [0, 1, 2]
        assert len(warnings) == 1 and "unreadable schema_version" in \
            warnings[0]

    def test_missing_stamp_is_silent(self):
        assert read_version({}) == (0, None)


# ---------------------------------------------------------------------------
# Version 0 -> 1: the pre-versioning raw-key renames
# ---------------------------------------------------------------------------

class TestV0LegacyKeys:

    def test_shows_key_becomes_songs(self):
        data = {"shows": {"A": {}}}
        migrate(data)
        assert data == {"songs": {"A": {}}}

    def test_songs_wins_over_a_stray_shows_key(self):
        data = {"songs": {"A": {}}, "shows": {"B": {}}}
        migrate(data)
        assert data == {"songs": {"A": {}}, "shows": {"B": {}}}

    @pytest.mark.parametrize("fixture, groups", [
        ({"group": "Front"}, ["Front"]),
        ({"group": ""}, []),
        ({"group": "Front", "groups": None}, ["Front"]),
        ({"group": "Front", "groups": []}, ["Front"]),
        ({"group": "Front", "groups": ["Back", "Wash"]}, ["Back", "Wash"]),
        ({"groups": ["Back"]}, ["Back"]),
    ])
    def test_group_key_follows_the_constructor_rule(self, fixture, groups):
        data = {"fixtures": [dict(fixture)]}
        migrate(data)
        assert "group" not in data["fixtures"][0]
        assert data["fixtures"][0]["groups"] == groups
        # Same answer as the constructor keyword it replaces for files.
        via_init = Fixture(universe=1, address=1, manufacturer="M",
                           model="M", name="F", current_mode="m",
                           available_modes=[], **fixture)
        assert via_init.groups == groups

    def test_direction_and_rotation_are_dropped(self):
        data = {"fixtures": [{"name": "F", "direction": "down",
                              "rotation": 90}]}
        migrate(data)
        assert data["fixtures"] == [{"name": "F"}]

    def test_empty_and_null_sections_are_fine(self):
        for data in ({}, {"fixtures": None}, {"fixtures": []}):
            migrate(data)


# ---------------------------------------------------------------------------
# Version 1 -> 2: interpolate_from_previous is gone
# ---------------------------------------------------------------------------

def _movement(**extra):
    return dict({"start_time": 0.0, "end_time": 4.0, "pan": 10.0,
                 "effect_type": "static"}, **extra)


class TestV2DropInterpolateFromPrevious:

    def test_compact_movement_templates_lose_the_key(self):
        data = {SCHEMA_VERSION_KEY: 1, "block_defs": {
            "movement": {"m0": _movement(**{DEAD_KEY: True}),
                         "m1": _movement(**{DEAD_KEY: False})},
            "dimmer": {"d0": {"intensity": 255.0, DEAD_KEY: True}}}}
        migrate(data)
        assert data["block_defs"]["movement"] == {"m0": _movement(),
                                                  "m1": _movement()}
        # Only movement templates are touched.
        assert DEAD_KEY in data["block_defs"]["dimmer"]["d0"]

    def test_inline_movement_blocks_lose_the_key(self):
        lb = {"start_time": 0.0, "end_time": 4.0,
              "movement_blocks": [_movement(**{DEAD_KEY: True})],
              "movement_block": _movement(**{DEAD_KEY: True})}
        data = {SCHEMA_VERSION_KEY: 1, "songs": {"A": {"timeline_data": {
            "lanes": [{"light_blocks": [lb, {"ref": "lb0", "start": 0,
                                             "end": 1}]}]}}}}
        migrate(data)
        assert lb["movement_blocks"] == [_movement()]
        assert lb["movement_block"] == _movement()

    def test_a_version_0_file_gets_both_steps(self):
        data = {"shows": {"A": {"timeline_data": {"lanes": [{
            "light_blocks": [{"movement_blocks": [
                _movement(**{DEAD_KEY: True})]}]}]}}}}
        migrate(data)
        assert data["songs"]["A"]["timeline_data"]["lanes"][0][
            "light_blocks"][0]["movement_blocks"] == [_movement()]

    def test_idempotent_and_null_sections_are_fine(self):
        for data in ({}, {"block_defs": None}, {"block_defs": {}},
                     {"block_defs": {"movement": None}}, {"songs": None},
                     {"songs": {"A": None}},
                     {"songs": {"A": {"timeline_data": None}}},
                     {"songs": {"A": {"timeline_data": {"lanes": None}}}},
                     {"songs": {"A": {"timeline_data": {"lanes": [
                         {"light_blocks": [{"movement_blocks": None}]}]}}}}):
            step = STEPS[2]
            step.apply(data)
            step.apply(data)

    def test_the_version_1_fixture_resaves_minus_the_key_only(self,
                                                              tmp_path):
        original = V1_FIXTURE.read_text()
        assert _raw(V1_FIXTURE)[SCHEMA_VERSION_KEY] == 1
        assert original.count(DEAD_KEY) == 2
        config, messages = _load_messages(V1_FIXTURE)
        assert messages == []
        config.shows_directory = _raw(V1_FIXTURE)["shows_directory"]
        resaved = tmp_path / V1_FIXTURE.name
        config.save(str(resaved))
        expected = [line.replace(f"{SCHEMA_VERSION_KEY}: 1",
                                 f"{SCHEMA_VERSION_KEY}: {CURRENT_SCHEMA_VERSION}")
                    for line in original.splitlines()
                    if DEAD_KEY not in line]
        assert resaved.read_text().splitlines() == expected

    @pytest.mark.parametrize("path", PROJECT_FILES + [V1_FIXTURE],
                             ids=lambda p: f"{p.parent.name}/{p.name}")
    def test_no_resave_writes_the_key(self, path, tmp_path):
        config, _ = _load_messages(path)
        resaved = tmp_path / path.name
        config.save(str(resaved))
        assert DEAD_KEY not in resaved.read_text()

    def test_block_from_dict_ignores_the_key_and_to_dict_omits_it(self):
        block = MovementBlock.from_dict(_movement(**{DEAD_KEY: False}))
        assert not hasattr(block, DEAD_KEY)
        assert block == MovementBlock.from_dict(_movement())
        assert DEAD_KEY not in block.to_dict()
        riff_block = RiffMovementBlock.from_dict(
            {"start_beat": 0.0, "end_beat": 4.0, DEAD_KEY: True})
        assert not hasattr(riff_block, DEAD_KEY)
        assert DEAD_KEY not in riff_block.to_dict()

    def test_riff_files_with_the_key_load_and_resave_without_it(
            self, tmp_path):
        # Riff library files carry their own format and no schema stamp:
        # they keep loading with the key, and a re-save (to_dict) drops it.
        bundled = REPO_ROOT / "riffs" / "movement" / "pan_sweep_2bar.json"
        assert DEAD_KEY in bundled.read_text()
        riff = RiffLibrary(str(tmp_path)).load_riff(str(bundled))
        assert riff is not None and riff.movement_blocks
        assert not hasattr(riff.movement_blocks[0], DEAD_KEY)
        library = RiffLibrary(str(tmp_path))
        path = library.save_riff(riff, "movement")
        assert DEAD_KEY not in Path(path).read_text()
        assert Riff.from_dict(riff.to_dict()).movement_blocks == \
            riff.movement_blocks


# ---------------------------------------------------------------------------
# Version 3 -> 4: a truss has its own height
# ---------------------------------------------------------------------------

def _lamp(truss, z, **extra):
    return dict({"name": "L", "docked_to": truss, "z": z,
                 "z_uses_group_default": False, "groups": ["G"]}, **extra)


class TestV3TrussHeight:

    def _heights(self, elements, **data):
        data = {SCHEMA_VERSION_KEY: 3, "stage_elements": elements, **data}
        fixtures = [dict(f) for f in data.get("fixtures", [])]
        migrate(data)
        assert data.get("fixtures", []) == fixtures     # no lamp moves
        return [element.get("z_height") for element in elements]

    def test_from_the_layer(self):
        layers = [{"name": "Front", "z_height": 5.5}, {"name": "Floor",
                                                       "z_height": 0.0}]
        assert self._heights([
            {"kind": "truss-straight", "layer": "Front", "element_id": "a"},
            {"kind": "truss-straight", "layer": "Floor", "element_id": "b"},
            {"kind": "riser", "layer": "Front"},
            {"kind": "truss-circle", "layer": "Front", "z_height": 2.0},
        ], stage_layers=layers, fixtures=[_lamp("a", 3.0)]) == [
            5.5, 0.0, None, 2.0]

    def test_from_the_lamps_without_a_layer(self):
        assert self._heights([
            {"kind": "truss-straight", "layer": "", "element_id": "a"},
            {"kind": "truss-straight", "layer": "Gone", "element_id": "b"},
            {"kind": "truss-straight", "layer": "", "element_id": "c"},
            {"kind": "truss-straight", "layer": None, "element_id": ""},
        ], fixtures=[
            _lamp("a", 6.0), _lamp("a", 2.0), _lamp("a", 6.0),
            _lamp("b", 0.0, z_uses_group_default=True), _lamp("", 1.0)],
            groups={"G": {"default_z_height": 7.0}}) == [6.0, 7.0, None, None]

    def test_a_tower_reaches_up_to_its_lamps(self):
        """Its height is its top. On the layer Ground it would be 0 m."""
        tower = {"kind": "truss-tower"}
        assert self._heights([
            {**tower, "layer": "Ground", "element_id": "a"},
            {**tower, "layer": "Ground", "element_id": "b"},
            {**tower, "layer": "High", "element_id": "c"},
            {**tower, "layer": "", "element_id": "d"},
            {**tower, "layer": "", "element_id": "e"},
        ], stage_layers=[{"name": "Ground", "z_height": 0.0},
                         {"name": "High", "z_height": 5.0}],
            fixtures=[_lamp("a", 1.5), _lamp("a", 3.0), _lamp("c", 2.0),
                      _lamp("d", 1.0), _lamp("d", 1.0), _lamp("d", 2.0)]
        ) == [3.0, None, 5.0, 2.0, None]

    def test_a_tower_saved_with_0_m_gets_a_height(self, tmp_path):
        """Early builds of v1.6 wrote it, with schema 4."""
        config = _config()
        for lamp, z in zip(config.fixtures, (1.5, 3.0)):
            lamp.z, lamp.z_uses_group_default, lamp.docked_to = z, False, "a"
        config.stage_elements = [
            StageElement("truss-tower", element_id="a", z_height=0.0),
            StageElement("truss-tower", element_id="b", z_height=0.0),
            StageElement("truss-straight", element_id="c", z_height=0.0)]
        path = tmp_path / "early.lms"
        config.save(str(path))
        loaded, messages = _load_messages(path)
        assert messages == []
        assert [e.z_height for e in loaded.stage_elements] == [3.0, 4.0, 0.0]
        assert [f.z for f in loaded.fixtures] == [1.5, 3.0]

    def test_null_sections_are_fine(self):
        for data in ({}, {"stage_elements": None}, {
                "stage_elements": [{"kind": "truss-straight",
                                    "element_id": "a"}],
                "stage_layers": None, "fixtures": None, "groups": None}):
            STEPS[3].apply(data)
            STEPS[3].apply(data)

    def test_an_old_project_keeps_every_height(self, tmp_path):
        """Saved by this app, then put back to what version 3 wrote."""
        config = _config()
        front, wash = config.fixtures
        front.z, front.z_uses_group_default = 5.5, False
        front.docked_to, front.layer = "a", "Front"
        wash.z = 1.0
        config.stage_layers = [StageLayer("Front", 5.5)]
        config.stage_elements = [
            StageElement("truss-straight", layer="Front", element_id="a"),
            StageElement("truss-straight", element_id="b")]
        path = tmp_path / "old.lms"
        config.save(str(path))
        raw = _raw(path)
        raw[SCHEMA_VERSION_KEY] = 3
        for element in raw["stage_elements"]:
            del element["z_height"]
        path.write_text(yaml.safe_dump(raw))
        loaded, messages = _load_messages(path)
        assert messages == []
        assert [e.z_height for e in loaded.stage_elements] == [5.5, 4.0]
        assert [f.z for f in loaded.fixtures] == [5.5, 1.0]
        assert loaded.stage_layers == config.stage_layers
        resaved = tmp_path / "new.lms"
        loaded.save(str(resaved))
        assert _raw(resaved)["stage_elements"][0]["z_height"] == 5.5
        assert _raw(resaved)[SCHEMA_VERSION_KEY] == CURRENT_SCHEMA_VERSION


# ---------------------------------------------------------------------------
# Save stamps CURRENT; load honours the stamp
# ---------------------------------------------------------------------------

class TestV1ArtnetUniverseNumbers:
    """Projects keep sending what they sent while the number was ignored:
    the id minus one, unless the user typed a number."""

    @staticmethod
    def _step(uid, plugin="ArtNet", **params):
        data = {SCHEMA_VERSION_KEY: 1, "universes": {
            uid: {"output": {"plugin": plugin, "parameters": params}}}}
        migrations.migrate(data)
        return params["universe"]

    def test_auto_created_universe(self):
        assert self._step("2", port="6454", universe="2") == "1"

    def test_the_default_of_picking_artnet(self):
        assert self._step("3", ip="10.0.0.5", universe="0") == "2"

    def test_typed_numbers_stay(self):
        assert self._step("1", ip="10.0.0.5", universe="4") == "4"
        assert self._step("1", ip="10.0.0.5", universe="1") == "1"
        assert self._step("2", port="6454", universe="0") == "0"

    def test_other_protocols_stay(self):
        assert self._step("2", "E1.31", port="6454", universe="2") == "2"

    def test_runs_once(self, tmp_path):
        config = Configuration()
        config.universes[2] = Universe(2, "U2", {
            "plugin": "ArtNet",
            "parameters": {"ip": "", "universe": "0"}})
        path = str(tmp_path / "p.lms")
        config.save(path)
        assert Configuration.load(path).universes[2].output[
            "parameters"]["universe"] == "0"


class TestStampOnSave:

    @pytest.mark.parametrize("name", ["project.yaml", "project.lms"])
    def test_save_stamps_current_and_round_trips(self, tmp_path, name):
        path = tmp_path / name
        _config().save(str(path))
        assert _raw(path)[SCHEMA_VERSION_KEY] == CURRENT_SCHEMA_VERSION
        loaded, messages = _load_messages(path)
        assert messages == []
        assert [f.groups for f in loaded.fixtures] == \
            [["Front"], ["Front", "Warm"]]

    def test_autosave_snapshot_is_stamped(self, tmp_path):
        path = tmp_path / "project.lms.autosave"
        write_snapshot(pickle.dumps(_config()), str(path))
        assert _raw(path)[SCHEMA_VERSION_KEY] == CURRENT_SCHEMA_VERSION

    def test_the_stamp_is_not_a_model_attribute(self, tmp_path):
        path = tmp_path / "project.yaml"
        _config().save(str(path))
        loaded = Configuration.load(str(path))
        assert not hasattr(loaded, SCHEMA_VERSION_KEY)

    def test_newer_file_loads_best_effort_and_warns(self, tmp_path):
        path = tmp_path / "newer.yaml"
        _config().save(str(path))
        data = _raw(path)
        data[SCHEMA_VERSION_KEY] = CURRENT_SCHEMA_VERSION + 5
        path.write_text(yaml.safe_dump(data))
        loaded, messages = _load_messages(path)
        assert [f.name for f in loaded.fixtures] == ["Par 1", "Par 2"]
        assert len([m for m in messages if "newer version" in m]) == 1

    def test_garbage_stamp_runs_the_legacy_steps_and_warns(self, tmp_path):
        data = _raw(LEGACY_FIXTURE)
        data[SCHEMA_VERSION_KEY] = "one"
        path = tmp_path / "garbage.yaml"
        path.write_text(yaml.safe_dump(data))
        loaded, messages = _load_messages(path)
        assert loaded.songs, "legacy shows: must still migrate to songs"
        assert any("unreadable schema_version" in m for m in messages)

    def test_the_stamp_gates_the_v0_step(self, tmp_path):
        # A legacy file falsely stamped CURRENT skips the renames: proof
        # the steps key off the stamp and not off key sniffing.
        data = _raw(LEGACY_FIXTURE)
        assert "shows" in data and "songs" not in data
        data[SCHEMA_VERSION_KEY] = CURRENT_SCHEMA_VERSION
        path = tmp_path / "stamped.yaml"
        path.write_text(yaml.safe_dump(data))
        loaded, _ = _load_messages(path)
        assert loaded.songs == {}


# ---------------------------------------------------------------------------
# Legacy fixtures and demos load to the same model as their re-save
# ---------------------------------------------------------------------------

class TestLegacyFilesLoadIdentically:

    def test_the_corpus_is_found(self):
        assert LEGACY_FIXTURE in PROJECT_FILES
        assert len(PROJECT_FILES) >= 11
        # The legacy fixture is the version 0 coverage: keep it unstamped.
        # (Regenerated demos get stamped, which is fine.)
        assert SCHEMA_VERSION_KEY not in _raw(LEGACY_FIXTURE)

    @pytest.mark.parametrize("path", PROJECT_FILES,
                             ids=lambda p: f"{p.parent.name}/{p.name}")
    def test_loads_like_its_stamped_resave(self, path, tmp_path):
        first, messages = _load_messages(path)
        assert messages == []
        resaved = tmp_path / path.name
        first.save(str(resaved))
        assert _raw(resaved)[SCHEMA_VERSION_KEY] == CURRENT_SCHEMA_VERSION
        second, messages = _load_messages(resaved)
        assert messages == []
        a, b = _model(first), _model(second)
        # shows_directory heals to the file's own directory when the
        # stored one does not exist; the copy lives elsewhere.
        a.pop("shows_directory"), b.pop("shows_directory")
        assert a == b

    def test_legacy_band_midsize_pins(self):
        config, _ = _load_messages(LEGACY_FIXTURE)
        assert config.songs
        assert all(f.groups for f in config.fixtures)
        assert config.setlist.entries
