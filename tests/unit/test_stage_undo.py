"""The undo list of the rig without a window (gui/stage_undo.py): what a step
keeps, and that it never writes half of one. The actions of the Stage tab are
in tests/e2e/test_stage_undo.py, those of the Fixtures tab in
tests/e2e/test_fixtures_undo.py."""
from __future__ import annotations

import copy
import gc
import pickle
import time
import weakref

import pytest

from config.models import (
    Configuration, Fixture, FixtureGroup, FixtureMode, MatrixGrid, Spot,
    StageElement, StageLayer, Universe)
from gui.stage_undo import RigUndo


def lamp(name, group="A", x=0.0, **more):
    return Fixture(universe=1, address=1, manufacturer="M", model="P",
                   name=name, groups=[group], current_mode="1", type="PAR",
                   available_modes=[FixtureMode("1", 1)], x=x, **more)


@pytest.fixture
def config():
    lamps = [lamp("1"), lamp("2", x=1.0), lamp("3", "B", x=2.0)]
    return Configuration(
        fixtures=lamps,
        groups={"A": FixtureGroup("A", lamps[:2], matrix=MatrixGrid()),
                "B": FixtureGroup("B", lamps[2:])},
        universes={1: Universe(id=1, name="U", output={})},
        stage_layers=[StageLayer("L", 1.0)],
        stage_elements=[StageElement("riser", element_id="r")],
        spots={"S": Spot("S")})


@pytest.fixture
def undo(qapp, config):
    undo = RigUndo(config)
    undo.said = []
    undo.notice.connect(undo.said.append)
    return undo


def state(config):
    return pickle.dumps(config, 5)


def delete_group(config, name):
    group = config.groups.pop(name)
    for thing in group.fixtures:
        thing.groups.remove(name)
    config.fixtures[:] = [f for f in config.fixtures if f.groups]


def there_and_back(undo, config, before):
    after = state(config)
    for _ in range(2):
        undo.undo()
        assert state(config) == before
        undo.redo()
        assert state(config) == after
    assert undo.said == []


def test_a_group_deleted_with_its_lamps(undo, config):
    before = state(config)
    group = config.groups["A"]
    with undo.step("delete", [group]):
        delete_group(config, "A")
    assert undo.stack.undoText() == "Delete A"
    there_and_back(undo, config, before)
    undo.undo()
    assert config.groups["A"] is group      # the very same objects
    assert config.fixtures[0] is group.fixtures[0]


def test_a_group_and_a_lamp_duplicated(undo, config):
    before = state(config)
    with undo.step("duplicate", [config.fixtures[0]]):
        twin = copy.deepcopy(config.fixtures[0])
        twin.name = "1b"
        config.fixtures.insert(1, twin)
        config.groups["A"].fixtures.insert(1, twin)
        config.groups["C"] = FixtureGroup("C", [twin])
        twin.groups.append("C")
    there_and_back(undo, config, before)


def test_the_grid_of_a_group(undo, config):
    before = state(config)
    with undo.step("edit", [config.groups["A"]]):
        config.groups["A"].matrix = None
    there_and_back(undo, config, before)


def test_a_deleted_lamp_comes_back_between_the_others(undo, config):
    first, second, third = config.fixtures
    with undo.step("delete", [second]):
        config.fixtures.remove(second)
        config.groups["A"].fixtures.remove(second)
    new = lamp("new")
    config.fixtures.append(new)             # elsewhere, no step
    config.groups["A"].fixtures.append(new)
    undo.undo()
    assert [f.name for f in config.fixtures] == ["1", "2", "3", "new"]
    assert config.groups["A"].fixtures == [first, second, new]
    undo.redo()
    assert config.fixtures == [first, third, new]


@pytest.mark.parametrize("before, now, after", [
    (["A", "B"], ["C"], ["C", "B"]),        # B was not the primary one
    (["A", "B", "C"], ["C"], ["C", "B"]),
    (["B", "A"], ["C"], ["B", "C"]),        # it was
    (["A", "B"], ["A", "C"], ["A", "B", "C"]),
])
def test_a_group_comes_back_behind_the_primary_one(
        undo, config, before, now, after):
    """The first group of a lamp decides colour, role and defaults."""
    thing = config.fixtures[0]
    config.groups["C"] = FixtureGroup("C", [])
    thing.groups[:] = before
    with undo.step("edit", [thing]):
        thing.groups.remove("B")
    thing.groups[:] = now                   # elsewhere, no step
    undo.undo()
    assert thing.groups == after


def test_a_lamp_comes_back_before_the_next_one_that_is_left(undo, config):
    first, second, third = config.fixtures
    with undo.step("delete", [second]):
        config.fixtures.remove(second)
        config.groups["A"].fixtures.remove(second)
    new = lamp("new")
    config.fixtures[:] = [new, third]       # elsewhere, no step
    config.groups["A"].fixtures[:] = [new]
    undo.undo()
    assert config.fixtures == [new, second, third]
    assert config.groups["A"].fixtures == [new, second]


def rename_group(config, old, new):
    config.groups = {new if key == old else key: group
                     for key, group in config.groups.items()}
    config.groups[new].name = new
    for thing in config.groups[new].fixtures:
        thing.groups = [new if name == old else name for name in thing.groups]


def test_a_group_renamed_elsewhere_keeps_its_name(undo, config):
    with undo.step("delete", [config.groups["B"]]):
        delete_group(config, "B")
    rename_group(config, "A", "Front")
    undo.undo()
    assert [(key, group.name) for key, group in config.groups.items()] \
        == [("Front", "Front"), ("B", "B")]
    assert undo.said == []


@pytest.mark.parametrize("elsewhere", ["renamed", "same name"])
def test_a_lamp_whose_group_is_another_one_now(undo, config, elsewhere):
    """Nothing is written, the list ends, the user is told."""
    if elsewhere == "renamed":
        gone = config.fixtures[1]
        with undo.step("delete", [gone]):
            config.fixtures.remove(gone)
            config.groups["A"].fixtures.remove(gone)
        rename_group(config, "A", "Front")
    else:
        with undo.step("delete", [config.groups["A"]]):
            delete_group(config, "A")
        other = lamp("other")
        config.fixtures.append(other)
        config.groups["A"] = FixtureGroup("A", [other])
    before = state(config)
    undo.undo()
    assert state(config) == before
    assert undo.stack.count() == 0
    assert len(undo.said) == 1 and "Nothing was changed" in undo.said[0]


@pytest.mark.parametrize("held", ["layer", "group", "lamp"])
def test_what_is_in_use_does_not_go(undo, config, held):
    """A layer or group that a lamp got meanwhile by something that is no
    step: taking its creation back would leave the lamp hanging in the air.
    And a new lamp that another group got."""
    if held == "lamp":
        with undo.step("duplicate"):
            twin = lamp("twin")
            config.fixtures.append(twin)
            config.groups["A"].fixtures.append(twin)
        twin.groups.append("B")
        config.groups["B"].fixtures.append(twin)
    elif held == "layer":
        with undo.step("add"):
            config.stage_layers.append(StageLayer("New", 2.0))
        config.fixtures[0].layer = "New"
    else:
        with undo.step("add"):
            config.groups["New"] = FixtureGroup("New", [])
        config.fixtures[0].groups.append("New")
        config.groups["New"].fixtures.append(config.fixtures[0])
    before = state(config)
    undo.undo()
    assert state(config) == before and undo.stack.count() == 0


def test_a_step_that_changed_nothing_is_none(undo, config):
    before = state(config)
    with undo.step("move", config.fixtures[:1]):
        config.fixtures[0].x = 5.0
        config.fixtures[0].x = 1e-13                    # through the pixels
        config.fixtures[1].name = "".join(["2"])        # equal, not the same
    assert undo.stack.count() == 0
    assert state(config) == before


def test_a_step_inside_a_step(undo, config):
    with undo.step():
        with undo.step("turn", config.stage_elements):
            config.stage_elements[0].rotation = 45.0
        config.fixtures[0].x = 3.0
    assert undo.stack.count() == 1
    assert undo.stack.undoText() == "Turn Riser"


def test_an_action_that_fails_leaves_the_list_usable(undo, config):
    with pytest.raises(ValueError):
        with undo.step("move", config.fixtures[:1]):
            config.fixtures[0].x = 3.0
            raise ValueError
    assert not undo.busy() and undo.stack.count() == 1


def test_only_what_changed_is_kept(undo, config):
    with undo.step("move", config.fixtures[:1]):
        config.fixtures[0].x = 3.0
    change = undo.stack.command(0).change
    assert [(thing, name, was, now) for thing, name, was, now
            in change.fields.values()] == [
        (config.fixtures[0], "x", 0.0, 3.0)]
    assert change.members == {}


def test_the_rig_before_is_let_go(undo, config):
    """The whole of it is only needed to find the change. A list of many
    steps would hold it once for each."""
    with undo.step("move", config.fixtures[:1]) as step:
        before = weakref.ref(step.state)
        config.fixtures[0].x = 3.0
    del step
    gc.collect()
    assert undo.stack.count() == 1 and before() is None


def test_every_press_is_quick_with_480_lamps(qapp):
    """Taken for every mouse press and every notch of the wheel."""
    lamps = [lamp(str(n), x=n * 0.1) for n in range(480)]
    config = Configuration(fixtures=lamps,
                           groups={"A": FixtureGroup("A", lamps)})
    undo = RigUndo(config)
    took = []
    for n in range(5):
        start = time.perf_counter()
        with undo.step("move", lamps[:1]):
            lamps[0].x = n + 1.0
        took.append(time.perf_counter() - start)
    assert min(took) < 0.05
