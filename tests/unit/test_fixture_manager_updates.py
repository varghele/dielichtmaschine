"""FixtureManager rebuilds a renderer when what it was built from changed,
and leaves it alone otherwise (code review 2026-12 #64)."""
import copy
from types import SimpleNamespace

import pytest

from config.models import Configuration, Fixture
from utils.tcp.protocol import VisualizerProtocol
from visualizer.renderer.fixtures import FixtureManager


@pytest.fixture
def manager(monkeypatch):
    manager = FixtureManager(None)
    monkeypatch.setattr(manager, "_create_fixture", lambda data:
                        SimpleNamespace(
                            data=data, universe=data["universe"],
                            address=data["address"], position=data["position"],
                            release=lambda: None, **data["orientation"]))
    return manager


def _payload(**changes):
    """Two fixtures, the changes on the first."""
    base = dict(universe=1, address=1, manufacturer="M", model="X",
                current_mode="A", x=0.0, yaw=0.0,
                orientation_uses_group_default=False)
    config = Configuration(fixtures=[
        Fixture(name=name, groups=[], type="PAR", available_modes=[],
                **{**base, **extra})
        for name, extra in (("P", changes), ("Q", {}))])
    return VisualizerProtocol.build_fixtures_payload(config)


@pytest.mark.parametrize("change", [
    {"address": 400}, {"universe": 2}, {"current_mode": "B"},
    {"model": "Y"}, {"manufacturer": "N"}, {"yaw": 90.0},
], ids=lambda change: next(iter(change)))
def test_a_changed_fixture_is_rebuilt_and_only_that_one(manager, change):
    manager.update_fixtures(_payload())
    before = dict(manager.fixtures)
    manager.update_fixtures(_payload(**change))
    assert manager.fixtures["P"] is not before["P"]
    assert manager.fixtures["P"].data == _payload(**change)[0]
    assert manager.fixtures["Q"] is before["Q"]


def test_a_moved_fixture_is_the_same_at_another_place(manager):
    """100 lamps dragged together were built anew at every step."""
    manager.update_fixtures(_payload())
    before = dict(manager.fixtures)
    for x in (1.0, 2.0):
        manager.update_fixtures(_payload(x=x))
        assert manager.fixtures == before
        assert manager.fixtures["P"].position["x"] == x
    manager.update_fixtures(_payload(x=2.0, yaw=90.0))
    assert manager.fixtures["P"] is not before["P"]
    assert manager.fixtures["P"].data == _payload(x=2.0, yaw=90.0)[0]


def test_the_same_rig_again_rebuilds_nothing(manager):
    payload = _payload()
    manager.update_fixtures(payload)
    before = dict(manager.fixtures)
    again = copy.deepcopy(payload)
    again[0]["capabilities"] = object()      # detected anew, same model
    again[0]["artnet_universe"] = 7
    manager.update_fixtures(again)
    assert manager.fixtures == before
