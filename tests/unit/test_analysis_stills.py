"""analysis/stills.py: the contact sheet, drawn in a child process."""

import io
import os
import shutil
import subprocess
import sys
import time

import numpy as np
import pytest
from PIL import Image

from analysis import stills
from analysis.stills import MAX_SIDE, contact_sheet
from authoring.errors import AuthoringError
from utils.project_file import content_hash, process_started

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(__file__)))
SHOW = os.path.join(ROOT, "demos", "shows", "club_band.lms")


@pytest.fixture(scope="session")
def gl():
    """Skip where there is no OpenGL at all, asked in a child as well."""
    done = subprocess.run([sys.executable, "-c", """
import sys, moderngl
try:
    moderngl.create_context(standalone=True)
except Exception:
    if not sys.platform.startswith("linux"): raise
    moderngl.create_context(standalone=True, backend="egl")
"""], capture_output=True, timeout=60)
    if done.returncode:
        pytest.skip("no OpenGL here")


def _light(picture) -> int:
    return int(np.asarray(picture.convert("RGB"), int).sum())


def _open(answer):
    return Image.open(io.BytesIO(answer["picture"]))


def test_one_picture_for_each_part(gl):
    answer = contact_sheet(SHOW, "Demo")
    assert [p["at"].split()[0] for p in answer["pictures"]] \
        == ["prechorus1", "chorus1"]
    assert answer["parts_left_out"] == 0
    sheet = _open(answer)
    assert sheet.format == "JPEG"
    assert list(sheet.size) == answer["size"]
    assert max(sheet.size) <= MAX_SIDE and len(answer["picture"]) < 500_000
    left, right = (sheet.crop((x, 24, x + 768, 456)) for x in (0, 768))
    assert _light(right) > _light(left)


def test_chosen_times_without_a_display(gl, monkeypatch):
    if not sys.platform.startswith("linux"):
        pytest.skip("only Linux goes through a display")
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    places = [0.5, {"part": "chorus1", "bar": 2, "beat": 3}, 23.75, 15,
              {"part": "end"}]
    answer = contact_sheet(SHOW, "Demo", places)
    assert [p["seconds"] for p in answer["pictures"]] \
        == [0.5, 11.88, 23.75, 15, 23.75]
    assert answer["size"] == [1536, 2 * (288 + 24)]


def test_pictures_are_those_of_the_renderer(gl, tmp_path):
    """Only the wanted frames are calculated here, capture_stills goes
    through all of them. In a child, for the OpenGL context."""
    sheet = _open(contact_sheet(
        SHOW, "Demo", [2.0, 12.0, 15.0, 20.0, 22.0], kind="png"))
    done = subprocess.run([sys.executable, "-c", """
import sys
from config.models import Configuration
from utils.fixture_utils import load_fixture_definitions_from_qlc as defs
from utils.render.offline_renderer import OfflineRenderer
c = Configuration.load(sys.argv[1])
OfflineRenderer(c, c.songs["Demo"], defs(
    {(f.manufacturer, f.model) for f in c.fixtures}), width=512, height=288,
    fps=1, show_gizmos=False).capture_stills([12.0, 20.0], sys.argv[2])
""", SHOW, str(tmp_path)], cwd=ROOT, capture_output=True, timeout=100)
    assert done.returncode == 0, done.stderr
    for name, x, y in (("0012.0", 1, 0), ("0020.0", 0, 1)):
        x, y = x * 512, y * 312 + 24
        assert sheet.crop((x, y, x + 512, y + 288)).tobytes() \
            == Image.open(tmp_path / f"still_{name}s.png").tobytes()


def test_errors_come_back_from_the_child(tmp_path):
    for code, change in {
            "unknown_song": {"song_name": "Dema"},
            "unknown_part": {"times": [{"part": "chorus"}]},
            "outside_song": {"times": [99]},
            "unknown_camera": {"camera": "Back"},
            "too_many_pictures": {"times": [1] * 25},
            "old_revision": {"revision": "0" * 64},
            "render_failed": {"project": str(tmp_path / "secret.lms")},
            "too_slow": {"timeout_s": 0},
            "cancelled": {"cancelled": lambda: True}}.items():
        with pytest.raises(AuthoringError) as error:
            contact_sheet(**{"project": SHOW, "song_name": "Demo",
                             **change})
        assert error.value.code == code
        assert "secret" not in str(error.value)
    assert os.listdir(tmp_path) == []


def test_many_parts_and_size(gl, tmp_path):
    from config.models import Configuration
    from dataclasses import replace
    config = Configuration.load(SHOW)
    song = config.songs["Demo"]
    song.parts = [replace(song.parts[0], num_bars=1) for _ in range(26)]
    project = str(tmp_path / "many.lms")
    config.save(project)
    answer = contact_sheet(project, "Demo")
    assert len(answer["pictures"]) == 24 and answer["parts_left_out"] == 2
    assert max(answer["size"]) <= MAX_SIDE
    assert answer["pictures"][-1]["at"].startswith("prechorus1#24")


def test_a_large_sheet_is_made_smaller(monkeypatch):
    noise = Image.effect_noise((400, 400), 90).convert("RGB")
    monkeypatch.setattr(stills, "MAX_BYTES", 60_000)
    for kind in ("jpeg", "png"):
        data, size = stills._packed(noise, kind)
        assert size[0] < 400 and len(data) <= 60_000


def test_the_project_is_only_read(gl, tmp_path):
    project = tmp_path / "copy.lms"
    shutil.copy(SHOW, project)
    before = project.read_bytes()
    contact_sheet(str(project), "Demo", [1.0],
                  revision=content_hash(str(project)))
    assert project.read_bytes() == before
    assert os.listdir(tmp_path) == ["copy.lms"]


@pytest.mark.skipif(sys.platform == "win32", reason="needs SIGKILL")
def test_a_child_ends_when_its_parent_is_killed(tmp_path):
    """Nobody is left to end it."""
    (tmp_path / "slow.py").write_text("""
import os, sys, time
from analysis import child
def work(order):
    open(order["file"], "w").write(str(os.getpid()))
    time.sleep(100)
child.serve(work)
""")
    file = tmp_path / "pid"
    parent = subprocess.Popen(
        [sys.executable, "-c", "from analysis import child; import sys; "
         "child.run('slow', {'file': sys.argv[1]}, 100)", str(file)],
        cwd=ROOT, env={**os.environ, "PYTHONPATH": str(tmp_path)})

    def until(done):
        end = time.monotonic() + 60
        while not done():
            assert time.monotonic() < end
            time.sleep(0.05)
    until(lambda: file.exists() and file.read_text())
    pid = int(file.read_text())
    assert process_started(pid)
    parent.kill()
    parent.wait()
    until(lambda: process_started(pid) is None)
