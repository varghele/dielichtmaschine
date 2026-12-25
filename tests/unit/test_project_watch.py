"""gui/project_watch.py: the thread that looks after the project file."""

import os
import threading
import time

import pytest

from gui import project_watch
from gui.project_watch import ProjectWatch
from utils.project_file import OpenMarker, content_hash, windows_with


def wait_for(condition, seconds=10):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if condition():
            return True
        time.sleep(0.005)
    return False


@pytest.fixture
def path(tmp_path):
    path = tmp_path / "show.lms"
    path.write_text("mine")
    return str(path)


@pytest.fixture
def markers(tmp_path):
    return str(tmp_path / "markers")


@pytest.fixture
def watch(markers):
    watch = ProjectWatch(OpenMarker(markers), every=0.01)
    yield watch
    watch.close()


def replace(path, text):
    """As the server and the app save: another file takes the name."""
    with open(path + ".tmp", "w") as file:
        file.write(text)
    os.replace(path + ".tmp", path)


def looked(watch):
    """Two more passes over what is there now."""
    seen = []
    look = watch._look

    def counted(*args):
        seen.append(1)
        return look(*args)
    watch._look = counted
    assert wait_for(lambda: len(seen) >= 3)
    watch._look = look


def test_an_unchanged_file_is_no_news(watch, path):
    watch.remember(path)
    looked(watch)
    assert watch.other_content(path) is None


def test_files_replaced_several_times_in_a_row(watch, path):
    watch.remember(path)
    for text in ("one", "two", "six"):      # same size, another file
        replace(path, text)
        assert wait_for(
            lambda: watch.other_content(path) == content_hash(path)), text


def test_a_file_written_in_place(watch, path):
    watch.remember(path)
    looked(watch)
    with open(path, "w") as file:
        file.write("ours")                  # same size, maybe same time
    assert wait_for(lambda: watch.other_content(path))


def test_the_same_bytes_or_a_new_time_are_no_news(watch, path):
    watch.remember(path)
    replace(path, "mine")
    os.utime(path, (1, 1))
    looked(watch)
    assert watch.other_content(path) is None


def test_the_old_content_back_ends_the_news(watch, path):
    watch.remember(path)
    replace(path, "other")
    assert wait_for(lambda: watch.other_content(path))
    replace(path, "mine")
    assert wait_for(lambda: not watch.other_content(path))


def test_what_was_read_before_a_save_does_not_count(watch, path, monkeypatch):
    """The thread read the old content, the window saved, and only then the
    thread reports: that is no change by somebody else."""
    reading, go_on = threading.Event(), threading.Event()

    def slow(name):
        found = content_hash(name)
        if threading.current_thread() is not threading.main_thread():
            reading.set()
            go_on.wait(10)
        return found
    monkeypatch.setattr(project_watch, "content_hash", slow)
    watch.remember(path)
    assert reading.wait(10)
    replace(path, "my own save")
    watch.remember(path)
    before = watch._found
    go_on.set()
    assert wait_for(lambda: watch._found is not before)
    assert watch.other_content(path) is None
    looked(watch)
    assert watch.other_content(path) is None


def test_a_change_while_the_project_was_loading(watch, path):
    seen = content_hash(path)
    replace(path, "other")
    watch.remember(path, seen)
    assert wait_for(lambda: watch.other_content(path))


def test_a_deleted_file_is_no_news(watch, path):
    watch.remember(path)
    os.remove(path)
    looked(watch)
    assert watch.other_content(path) is None
    replace(path, "back, but different")
    assert wait_for(lambda: watch.other_content(path))


def test_only_the_open_project_counts(watch, path, tmp_path):
    watch.remember(path)
    replace(path, "other")
    assert wait_for(lambda: watch.other_content(path))
    assert watch.other_content(None) is None
    assert watch.other_content(str(tmp_path / "else.lms")) is None
    watch.remember(None)
    assert watch.other_content(path) is None


def test_the_content_is_read_only_after_a_change(watch, path, monkeypatch):
    os.utime(path, (1000, 1000))
    reads = []
    monkeypatch.setattr(project_watch, "content_hash",
                        lambda name: reads.append(1) or content_hash(name))
    watch.remember(path)
    looked(watch)
    looked(watch)
    assert len(reads) == 1


def test_a_folder_that_hangs_does_not_hold_the_window(
        watch, path, monkeypatch):
    go_on = threading.Event()
    stat = os.stat

    def hanging(name, *args, **kwargs):
        if threading.current_thread().name == "project-watch" \
                and name == path:
            go_on.wait(20)
        return stat(name, *args, **kwargs)
    watch.remember(path)
    monkeypatch.setattr(project_watch.os, "stat", hanging)
    time.sleep(0.05)
    start = time.monotonic()
    watch.tell(path, True)
    watch.other_content(path)
    assert time.monotonic() - start < 0.5
    go_on.set()


def test_the_marker_follows(watch, path, markers):
    def said():
        return [w.unsaved for w in windows_with(path, markers)]
    watch.tell(path, False)
    assert wait_for(lambda: said() == [False])
    watch.tell(path, True)
    assert wait_for(lambda: said() == [True])
    other = path + "2"
    watch.tell(other, False)
    assert wait_for(lambda: windows_with(other, markers))
    assert said() == []
    watch.tell(None, True)                  # an import: no file yet
    assert wait_for(lambda: not os.listdir(markers))
    watch.tell(path, False)
    assert wait_for(lambda: said() == [False])
    watch.close()
    assert os.listdir(markers) == []
    watch.tell(path, True)                  # the last ticks of the window
    time.sleep(0.05)
    assert os.listdir(markers) == [] and not watch._thread.is_alive()


def test_without_a_place_for_the_marker(path, tmp_path, caplog):
    (tmp_path / "file").write_text("")
    watch = ProjectWatch(OpenMarker(str(tmp_path / "file" / "below")),
                         every=0.01)
    watch.remember(path)
    watch.tell(path, True)
    looked(watch)
    replace(path, "other")
    assert wait_for(lambda: watch.other_content(path))
    watch.close()
    assert len(caplog.records) == 1         # said once, not every look


def test_no_thread_without_a_project(watch):
    watch.remember(None)
    watch.tell(None, True)
    assert watch._thread is None
