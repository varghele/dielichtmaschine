"""Picking the language, the standalone viewer, and the review table."""

import csv
import inspect
import os
import shutil
import sys

import pytest

from utils import translations
from utils.paths import get_project_root

SCRIPTS = os.path.join(get_project_root(), "scripts")


@pytest.fixture
def catalogs(tmp_path, monkeypatch):
    monkeypatch.setattr(translations, "translations_dir",
                        lambda: str(tmp_path))
    return tmp_path


def test_only_compiled_catalogs_are_offered(catalogs):
    assert translations.available_languages() == {"en": "English"}
    (catalogs / "lichtmaschine_de.qm").write_bytes(b"x")
    (catalogs / "lichtmaschine_fr.ts").write_text("")
    assert translations.available_languages() == {
        "en": "English", "de": "Deutsch"}


def test_a_language_without_a_catalog_counts_as_english(
        catalogs, monkeypatch):
    class Settings:
        def value(self, *a, **k):
            return "de"
    monkeypatch.setattr("utils.app_settings.app_settings", Settings)
    assert translations.chosen_language() == "en"
    (catalogs / "lichtmaschine_de.qm").write_bytes(b"x")
    assert translations.chosen_language() == "de"


def test_the_viewer_loads_the_language_before_its_window():
    from visualizer import main as viewer
    source = inspect.getsource(viewer.main)
    assert source.index("install_translator(app)") \
        < source.index("VisualizerWindow()")


@pytest.fixture
def review(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(SCRIPTS)
    import review_translations
    catalog = tmp_path / "lichtmaschine_de.ts"
    shutil.copy(os.path.join(get_project_root(), "translations",
                             "lichtmaschine_de.ts"), catalog)
    yield review_translations, str(catalog), str(tmp_path / "german.csv")
    sys.modules.pop("review_translations", None)


def _edit(table, change, delimiter=";"):
    with open(table, encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f, delimiter=";"))
    change(rows)
    with open(table, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, rows[0].keys(), delimiter=delimiter)
        writer.writeheader()
        writer.writerows(rows)


def test_an_unchanged_table_changes_nothing(review):
    module, catalog, table = review
    with open(catalog, "rb") as f:
        before = f.read()
    assert module.export_table(catalog, table) > 1500
    assert module.apply_table(catalog, table) == (0, [])
    with open(catalog, "rb") as f:
        assert f.read() == before


@pytest.mark.parametrize("delimiter", [";", ","])
def test_corrections_go_into_the_catalog(review, delimiter):
    module, catalog, table = review
    module.export_table(catalog, table)
    picked = []

    def change(rows):
        plain = next(r for r in rows if "{" not in r["english"])
        filled = next(r for r in rows if "{0}" in r["english"])
        plain["correction"] = "Größer"
        filled["correction"] = "ohne Platzhalter"
        picked.append((plain["screen"], plain["english"]))
    _edit(table, change, delimiter)
    changed, problems = module.apply_table(catalog, table)
    assert changed == 1
    assert len(problems) == 1 and "placeholders" in problems[0]
    module.export_table(catalog, table)
    with open(table, encoding="utf-8-sig", newline="") as f:
        texts = {(r["screen"], r["english"]): r["translation"]
                 for r in csv.DictReader(f, delimiter=";")}
    assert texts[picked[0]] == "Größer"
