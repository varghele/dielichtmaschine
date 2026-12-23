"""auto/settings.py: the persisted Auto mode state."""

import json

from auto import settings


def test_saved_universe_table_keeps_only_own_numbers(tmp_path, monkeypatch):
    """The table used to be saved whole, defaults included: those must
    follow the Setup tab now (review 2026-12 #24)."""
    path = tmp_path / "auto.json"
    path.write_text(json.dumps({"universe_mapping": {"1": 0, "2": 5}}))
    monkeypatch.setattr(settings, "_SETTINGS_DIR", str(tmp_path))
    monkeypatch.setattr(settings, "_SETTINGS_PATH", str(path))
    loaded = settings.load()
    assert loaded.universe_overrides == {2: 5}
    settings.save(loaded)
    assert settings.load().universe_overrides == {2: 5}
