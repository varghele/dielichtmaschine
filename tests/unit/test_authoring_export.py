"""The export for QLC+ from the server: the file of ``main.py export``,
never over another one."""

import os
import shutil
import subprocess
import sys

import pytest

from authoring import export
from authoring.errors import AuthoringError
from authoring.export import export_project
from utils.export_cli import QLC_VERSIONS
from utils.project_file import content_hash

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(__file__)))
SHOWS = os.path.join(ROOT, "demos", "shows")


def _refused(*args):
    with pytest.raises(AuthoringError) as error:
        export_project(*args)
    return error.value


@pytest.mark.parametrize("show", sorted(
    name for name in os.listdir(SHOWS) if name.endswith(".lms")))
def test_byte_for_byte_the_export_of_the_program(show, tmp_path):
    path = os.path.join(SHOWS, show)
    own = tmp_path / "own.qxw"
    subprocess.run([sys.executable, "main.py", "export", path, "--out",
                    str(own), "--qlc-version", "5.2.1"], cwd=ROOT, check=True,
                   capture_output=True, timeout=110)
    out = tmp_path / "out.qxw"
    done = export_project(path, content_hash(path), str(out), "5.2.1")
    assert out.read_bytes() == own.read_bytes()
    assert done.size == out.stat().st_size
    assert "1 Show" in done.counts[0] and "'Demo'" in done.counts[1]


def test_the_versions_are_those_of_the_program():
    assert export.QLC_VERSIONS == QLC_VERSIONS


def test_nothing_is_overwritten(tmp_path):
    path = os.path.join(SHOWS, "dj_edm.lms")
    out = tmp_path / "a.qxw"
    out.write_text("mine")
    (tmp_path / "a-2.qxw").write_text("mine too")
    error = _refused(path, content_hash(path), str(out))
    assert error.code == "file_exists" and error.candidates == ["a-3.qxw"]
    assert out.read_text() == "mine"


def test_a_file_that_appears_meanwhile(tmp_path, monkeypatch):
    out = str(tmp_path / "a.qxw")

    def run(_module, order, *_rest):
        with open(order["out"], "wb") as file:
            file.write(b"<a/>")
        with open(out, "w") as file:
            file.write("mine")
        return {"warnings": []}
    monkeypatch.setattr(export.child, "run", run)
    assert _refused("p", "r", out).code == "file_exists"
    assert open(out).read() == "mine"


def test_definitions_for_qlc_beside_it(tmp_path, monkeypatch):
    """QLC+ needs them. One that is there with other content stays."""
    there = tmp_path / "gdtf_companion_fixtures"
    there.mkdir()
    (there / "b.qxf").write_text("mine")
    (there / "c.qxf").write_text("c")

    def run(_module, order, *_rest):
        folder = os.path.join(os.path.dirname(order["out"]),
                              "gdtf_companion_fixtures")
        os.makedirs(folder)
        for name in "abc":
            with open(os.path.join(folder, f"{name}.qxf"), "w") as file:
                file.write(name)
        with open(order["out"], "w") as file:
            file.write('<Workspace xmlns="http://www.qlcplus.org/Workspace">'
                       '<Engine/></Workspace>')
        return {"warnings": ["files: " + os.path.join(folder, "a.qxf")]}
    monkeypatch.setattr(export.child, "run", run)
    done = export_project("p", "r", str(tmp_path / "o.qxw"))
    assert done.companions == ["gdtf_companion_fixtures/a.qxf"]
    assert (there / "b.qxf").read_text() == "mine"
    assert done.warnings == [
        "files: " + os.path.join("gdtf_companion_fixtures", "a.qxf"),
        "gdtf_companion_fixtures/b.qxf is there already with other content "
        "and was left as it is"]


def test_faults_leave_nothing(tmp_path):
    path = tmp_path / "p.lms"
    shutil.copy(os.path.join(SHOWS, "dj_edm.lms"), path)
    out = str(tmp_path / "a.qxw")
    assert _refused(str(path), "0" * 64, out).code == "old_revision"
    assert _refused(str(path), content_hash(str(path)), out, "6").code \
        == "bad_choice"
    path.write_text("songs: {a: [}\n")
    error = _refused(str(path), content_hash(str(path)), out)
    assert error.code == "export_failed"
    assert str(tmp_path) not in str(error)
    assert not os.path.exists(out)
