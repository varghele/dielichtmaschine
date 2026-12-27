"""The export of the stage plot in the real window: the title block typed, a
PDF with the patch list, saved, opened again, and the choices remembered.

Set ``DESK_PICTURES=<folder>`` to keep its pictures and the PDF."""

import json
import os
import re
import shutil
import subprocess
import sys

import pytest

from config.models import Configuration, Spot
from tests.desk import sandbox

_reason = sandbox.missing("xvfb-run")
pytestmark = [pytest.mark.desk,
              pytest.mark.skipif(_reason is not None, reason=str(_reason))]

TYPED = {"show": "Example Tour", "venue": "Club Example",
         "name": "A. Example", "contact": "030 5550100", "version": "3",
         "notes": "Haze is needed\nDoors at 19"}


@pytest.fixture(scope="module")
def result(tmp_path_factory):
    folder = tmp_path_factory.mktemp("plot")
    config = Configuration.load(os.path.join(
        sandbox.REPO_ROOT, "demos", "rigs", "club_band.lms"))
    config.spots["Singer"] = Spot("Singer", 0.0, 0.0)
    config.save(str(folder / "gig.lms"))
    done = sandbox.run(
        ["xvfb-run", "-a", "-s", "-screen 0 1280x720x24 +extension GLX",
         sys.executable, os.path.join(os.path.dirname(__file__),
                                      "plot_driver.py"),
         folder / "gig.lms", folder],
        folder / "home", timeout=110, QT_QPA_PLATFORM="xcb",
        LIBGL_ALWAYS_SOFTWARE="1", LD_LIBRARY_PATH=sandbox.TOOL_LIBRARIES)
    if os.environ.get("DESK_PICTURES"):
        for made in [*folder.glob("*.png"), *folder.glob("*.pdf")]:
            shutil.copy(made, os.environ["DESK_PICTURES"])
    path = folder / "plot.json"
    assert path.exists(), "the app died:\n" + done.stdout[-4000:]
    with open(path) as f:
        return json.load(f) | {"folder": str(folder)}


def test_nothing_went_wrong(result):
    assert result["errors"] == []
    assert result["fits"]


def test_a_name_without_an_ending_gives_a_pdf_beside_the_project(result):
    path = os.path.join(result["folder"], "for the venue.pdf")
    assert result["written"] == path
    dirty, files = result["before"]
    assert not dirty and not [name for name in files if name.endswith("pdf")]
    assert result["said"].startswith("Exported: for the venue.pdf, ")
    assert result["opened"] == [path]       # with one click


def test_the_pages(result):
    """Upright, as many as the window says."""
    with open(result["written"], "rb") as f:
        boxes = re.findall(rb"/MediaBox \[0 0 ([\d.]+) ([\d.]+)\]", f.read())
    assert len(boxes) == int(re.search(r"(\d+) pages", result["said"])[1])
    assert len(boxes) > 1
    assert all(float(wide) < float(high) for wide, high in boxes)


@pytest.mark.skipif(not shutil.which("pdftotext"), reason="no pdftotext")
def test_what_the_venue_reads(result):
    text = subprocess.run(["pdftotext", "-layout", result["written"], "-"],
                          capture_output=True, text=True, check=True).stdout
    plot, *patch = text.split("\f")[:-1]
    for words in TYPED.values():
        for line in words.split("\n"):
            assert line in plot
    assert all("Example Tour" in page for page in patch)
    lamps = Configuration.load(
        os.path.join(result["folder"], "gig.lms")).fixtures
    assert len(lamps) > 1
    for lamp in lamps:
        assert lamp.name in "".join(patch)


def test_the_project_has_it(result):
    assert result["undo"] == "Undo Change title block"
    assert result["dirty"] == [True, False]     # exported, saved
    assert result["loaded"] == TYPED


def test_the_window_knows_the_choices(result):
    assert result["again"] == {
        "format": "pdf", "paper": "A4", "portrait": True,
        "patch list": True, "marks": True, "title": TYPED}
