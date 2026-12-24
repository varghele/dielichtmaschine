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


#: Three searches in the output process: the song, Auto mode, timecode.
@pytest.mark.parametrize("kind", (Twin, AutoTwin, ChaseTwin))
@pytest.mark.parametrize("seed", range(int(FIRST), int(LAST or FIRST) + 1))
def test_the_same_light_from_the_output_process(
        output_in_the_window, qapp, modals, monkeypatch, seed, kind):
    compare(qapp, modals, monkeypatch, seed, kind=kind,
            engines=("table", "process"))


class Killed:
    """The output process dies now and then, and the next one goes on. Left
    out: Live effects and looks, which start over then, and edits during a
    pause, which the next process cannot tell from earlier ones."""
    paused = False

    def actions(self):
        return {name: action for name, action in super().actions().items()
                if name not in ("live_touch", "live_scene", "saved_look")}

    def step(self):
        said = super().step()
        if self.tab.is_playing:
            self.paused = False
        elif not said.startswith(("jump", "stay_paused")):
            self.paused = True
        if self.rng.random() < 0.5 and not self.paused:
            said += ", process killed"
            link = getattr(self.arbiter, "_link", None)
            if link is not None:
                self.arbiter.restarts.clear()
                link.process.kill()
                link.process.join()
                self.arbiter.pump()
                assert self.arbiter._link.alive()
        return said


class KilledTwin(Killed, Twin):
    pass


class KilledChase(Killed, ChaseTwin):
    pass


@pytest.mark.parametrize("kind", (KilledTwin, KilledChase))
@pytest.mark.parametrize("seed", range(int(FIRST), int(LAST or FIRST) + 1))
def test_the_same_light_after_the_process_died(
        output_in_the_window, qapp, modals, monkeypatch, seed, kind):
    compare(qapp, modals, monkeypatch, seed, kind=kind,
            engines=("table", "process"))


def test_the_preflight_with_the_output_process(
        output_in_the_window, qapp, modals, monkeypatch):
    compare(qapp, modals, monkeypatch, 1, only=["preflight"], steps=4,
            engines=("table", "process"))


def compare(*args, only=ONLY, engines=("classic", "table"), **more):
    classic, table = (light_of(engine, *args, only=only, **more)
                      for engine in engines)
    if os.environ.get("LM_TWIN_SHOW"):
        print("\n".join(said for said, _ in table))
    assert any(any(data) for _, frames in classic for f in frames
               for data in f.values())
    lines = differences(classic, table)
    assert not lines, "\n".join(lines[:12])
