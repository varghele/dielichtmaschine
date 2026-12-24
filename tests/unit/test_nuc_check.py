"""scripts/nuc_check.py, the one command for the computer of the shows. It
has to run on Windows too, where only CI can try it: so this opens the real
window (offscreen, no 3D picture) with the output in its own process."""
import os
import socket
import subprocess
import sys

import pytest

from demos.generate_large_rig import NODE
from scripts import nuc_check
from scripts.benchmark_window import memory_mb


def test_the_memory_of_this_program_and_of_a_child():
    assert 20 < memory_mb()["rss"] < 20_000
    child = subprocess.Popen([sys.executable, "-c", "input()"],
                             stdin=subprocess.PIPE)
    try:
        assert 1 < memory_mb(child.pid)["rss"] < memory_mb()["rss"]
    finally:
        child.communicate(b"\n")


def test_a_project_is_never_opened_twice(monkeypatch):
    """The program would ask about the autosave of the first time and wait."""
    opened = []
    monkeypatch.setattr(nuc_check, "run", lambda arguments, *_: (
        opened.append(arguments[2]) or ("", "stopped")))
    for _ in range(2):
        assert nuc_check.one_window(1, "new", 1.0) == (["stopped"], None)
    assert len(set(opened)) == 2


@pytest.mark.timeout(300)
def test_the_whole_check_with_a_small_rig(tmp_path, monkeypatch, capsys):
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        try:
            probe.bind((NODE, 6454))
        except OSError:
            pytest.skip("something listens for Art-Net on this computer")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setenv("SDL_AUDIODRIVER", "dummy")
    monkeypatch.setattr(nuc_check, "WAYS", {
        name: nuc_check.WAYS[name] for name in ("classic", "new + process")})
    out = tmp_path / "check.txt"
    nuc_check.main(["--universes", "1", "--seconds", "1.5", "--out",
                    str(out)])
    said = capsys.readouterr().out
    lines = out.read_text(encoding="utf-8").splitlines()
    assert str(out) in said
    assert len([line for line in lines if " 3D  " in line
                and "view " not in line]) == 4, said
    for line in lines:
        if "new + process  " in line:
            rate, _p99, _gap, frame = map(float, line.split()[6:10])
            assert rate > 15 and frame > 0, said
            assert int(line.split()[-1]) > 20, said     # its memory
    assert "RESTARTED" not in said
    assert not [n for n in os.listdir(tmp_path) if n != "check.txt"]
