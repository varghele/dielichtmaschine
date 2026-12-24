"""Edits in the real window reach the lamps at once, whichever code
calculates the light (tests/e2e/twin.py).

A longer search: LM_TWIN_SEEDS=100-139 LM_TWIN_STEPS=60 LM_TWIN_UNIVERSES=5
pytest tests/e2e/test_same_light.py -n 4"""
from __future__ import annotations

import os

import pytest

from tests.e2e.conftest import open_main_window
from tests.e2e.twin import AutoTwin, ChaseTwin, Twin, differences

STEPS = int(os.environ.get("LM_TWIN_STEPS", 25))
UNIVERSES = int(os.environ.get("LM_TWIN_UNIVERSES", 3))
FIRST, _, LAST = os.environ.get("LM_TWIN_SEEDS", "1-3").partition("-")
OVERLAPS = bool(os.environ.get("LM_TWIN_OVERLAPS"))
ONLY = [n for n in os.environ.get("LM_TWIN_ONLY", "").split(",") if n]


def light_of(engine, qapp, modals, monkeypatch, seed, kind=Twin,
             steps=STEPS, **more):
    with monkeypatch.context() as patch, \
            open_main_window(qapp, patch) as window:
        twin = kind(window, modals, engine, patch, UNIVERSES, seed,
                    overlaps=OVERLAPS, **more)
        try:
            found = twin.run(steps)
            lights = twin.arbiter._engine
            if lights is not None:
                assert lights.error is None, repr(lights.error)
            return found
        finally:
            twin.arbiter.shutdown()
            # The boxes and dialogs that came up are the same in both.
            modals.violations.clear()
            modals.messages._expected.clear()


@pytest.mark.parametrize("seed", range(int(FIRST), int(LAST or FIRST) + 1))
def test_the_same_light_after_every_edit(qapp, modals, monkeypatch, seed):
    compare(qapp, modals, monkeypatch, seed)


@pytest.mark.parametrize("seed", range(int(FIRST), int(LAST or FIRST) + 1))
def test_the_same_light_in_auto(qapp, modals, monkeypatch, seed):
    compare(qapp, modals, monkeypatch, seed, kind=AutoTwin)


@pytest.mark.parametrize("seed", range(int(FIRST), int(LAST or FIRST) + 1))
def test_the_same_light_while_timecode_plays(qapp, modals, monkeypatch, seed):
    compare(qapp, modals, monkeypatch, seed, kind=ChaseTwin)


@pytest.mark.parametrize("seed", (1, 2))
def test_a_repair_in_the_preflight_counts_at_once(
        qapp, modals, monkeypatch, seed):
    """Whoever turns a head there stands in front of it."""
    compare(qapp, modals, monkeypatch, seed, only=["preflight"], steps=5)


def compare(*args, only=ONLY, **more):
    classic = light_of("classic", *args, only=only, **more)
    table = light_of("table", *args, only=only, **more)
    if os.environ.get("LM_TWIN_SHOW"):
        print("\n".join(said for said, _ in table))
    assert any(any(data) for _, frames in classic for f in frames
               for data in f.values())
    lines = differences(classic, table)
    assert not lines, "\n".join(lines[:12])
