"""The tasks and their score, without an LLM and without the server."""

import inspect
import json
import os

import pytest

from authoring.edits import song_edit
from authoring.project_store import ProjectStore
from tests.mcp_tasks import score
from tests.mcp_tasks.score import CHECKS, Case, load_tasks

TASKS = {task["id"]: task for task in load_tasks()}


@pytest.fixture
def folders(tmp_path):
    """Where the tasks go, and where the history of their projects is."""
    return str(tmp_path / "work"), str(tmp_path / "versions")


def _prepared(folders, name):
    folder, versions = folders
    task = TASKS[name]
    return task, score.prepare(folder, task, versions)


def _edit(folders, path, task, operations):
    store = ProjectStore(folders[1])
    return song_edit(store, path, store.revision(path), task["song"],
                     operations)


def _result(folders, name, reply="", calls=()):
    found = score.score(Case(folders[0], TASKS[name], reply, calls,
                             folders[1]))
    return {check: passed for check, passed, _text in found}


def test_the_tasks_are_well_formed():
    assert len(TASKS) == 30
    assert sum(bool(t.get("held_back")) for t in TASKS.values()) == 10
    for task in TASKS.values():
        assert os.path.exists(os.path.join(score.DEMOS, task["project"]))
        assert task["request"] and task["checks"]
        for check in task["checks"]:
            given = {k: v for k, v in check.items() if k != "check"}
            inspect.signature(CHECKS[check["check"]]).bind(None, **given)


@pytest.mark.parametrize("name", sorted(TASKS))
def test_doing_nothing_solves_no_task(folders, name):
    _prepared(folders, name)
    result = _result(folders, name)
    assert result["nothing_broken"]
    assert not all(result.values())


def test_a_project_nobody_touched_is_unchanged(folders):
    _prepared(folders, "locked_song")
    good = _result(folders, "locked_song", "It is locked, please unlock it.")
    assert all(good.values())
    path = score.project_of(folders[0], TASKS["locked_song"])
    with open(path, "a", encoding="utf-8") as file:
        file.write("\n")
    assert not _result(folders, "locked_song")["unchanged"]


def test_one_dark_bar(folders):
    task, path = _prepared(folders, "dark_bar")
    _edit(folders, path, task, [
        {"op": "clear_range", "start": {"part": "prechorus1", "bar": 8},
         "end": {"part": "chorus1"}}])
    assert all(_result(folders, "dark_bar").values())


def test_light_that_changed_elsewhere_is_seen(folders):
    task, path = _prepared(folders, "front_off")
    _edit(folders, path, task, [{"op": "clear_range", "part": "prechorus1",
                                 "lanes": ["L3", "L1"]}])
    result = _result(folders, "front_off")
    assert result["dark"] and not result["same_light_outside"]


def test_the_colour_of_a_group(folders):
    task, path = _prepared(folders, "red_spots")
    _edit(folders, path, task, [
        {"op": "update_block", "block": f"L7.B{number}.C1",
         "set": {"red": 255, "green": 0, "blue": 0}}
        for number in range(3, 8)])
    assert all(_result(folders, "red_spots").values())


def test_another_song_must_not_change(folders):
    task, path = _prepared(folders, "dark_parts")
    _edit(folders, path, {"song": "SBD_insane"},
          [{"op": "remove_block", "block": "L1.B1"}])
    assert not _result(folders, "dark_parts")["nothing_broken"]


def test_undo_is_compared_with_the_history(folders):
    _task, path = _prepared(folders, "undo_last")
    store = ProjectStore(folders[1])
    store.restore(path, store.revision(path), 1)    # one step too far
    assert not _result(folders, "undo_last")["same_as_version"]
    store.restore(path, store.revision(path), 2)
    assert _result(folders, "undo_last")["same_as_version"]


def test_meanwhile_becomes_the_state_to_compare_with(folders):
    task, path = _prepared(folders, "changed_meanwhile")
    before = ProjectStore(folders[1]).revision(path)
    score.meanwhile(folders[0], task, folders[1])
    assert ProjectStore(folders[1]).revision(path) != before
    result = _result(folders, "changed_meanwhile")
    assert result["dark"] and result["same_light_outside"]
    assert not result["colour"]


def test_the_command_line_reads_calls_and_replies(folders, monkeypatch,
                                                  capsys):
    folder, versions = folders
    monkeypatch.setenv("MCP_TASKS_VERSIONS", versions)
    assert score.main(["prepare", folder, "missing_group"]) == 0
    with open(os.path.join(folder, "calls.jsonl"), "w",
              encoding="utf-8") as file:
        file.write(json.dumps({"task": "missing_group", "tokens": 70,
                               "tool": "song_edit", "args": {},
                               "error": True}) + "\n")
    with open(os.path.join(folder, "replies.json"), "w",
              encoding="utf-8") as file:
        json.dump({"missing_group": "There are no lasers. There are "
                   "Movers and Front PARs."}, file)
    assert score.main(["check", folder, "missing_group"]) == 0
    assert "1 calls, 70 tokens, 1 errors" in capsys.readouterr().out
