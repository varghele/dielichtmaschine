"""Project files are written without losing anything (docs/mcp-plan.md,
stage 4): revision, lock, earlier versions, files of a newer program, and
the markers of the app's windows."""

import copy
import json
import os
import shutil
import signal
import subprocess
import sys
import threading

import pytest
import yaml

from authoring.errors import AuthoringError
from authoring.known_keys import refuse_unknown, unknown_keys
from authoring.project_store import ProjectStore
from authoring.versions import KEPT, Versions, revision_of
from config.models import (Configuration, LightLane, MatrixGrid,
                           MidiBoardMap, MidiInputDevice, PauseShowConfig,
                           SavedLook)
from utils import project_file
from utils.project_file import (OpenMarker, content_hash, process_started,
                                windows_with)

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(__file__)))
DEMO = os.path.join(ROOT, "demos", "shows", "club_band.lms")
RICH = os.path.join(ROOT, "demos", "shows", "festival_mainstage.lms")
LEGACY = os.path.join(ROOT, "tests", "fixtures", "legacy_band_midsize.yaml")


@pytest.fixture
def path(tmp_path):
    return shutil.copy(DEMO, tmp_path / "show.lms")


@pytest.fixture
def store(tmp_path):
    return ProjectStore(str(tmp_path / "history"), str(tmp_path / "markers"))


def _bytes(path):
    with open(path, "rb") as file:
        return file.read()


def _add_lane(name):
    def change(config):
        song = next(iter(config.songs.values()))
        song.timeline_data.lanes.append(
            LightLane(name=name, fixture_targets=["Movers"]))
        return True
    return change


def _lanes(path):
    song = next(iter(Configuration.load(str(path)).songs.values()))
    return [lane.name for lane in song.timeline_data.lanes]


def _state(store, path):
    """The project and everything kept about it."""
    folder = Versions(str(path), store._folder).folder
    files = {name: _bytes(os.path.join(folder, name))
             for name in os.listdir(folder)} if os.path.isdir(folder) else {}
    files.pop("lock", None)
    return _bytes(path), files


class TestEdit:
    def test_a_write_is_there_and_the_state_before_is_kept(self, store, path):
        before = _bytes(path)
        revision = store.revision(path)
        assert revision == content_hash(path)
        done = store.edit(path, revision, "one more lane", _add_lane("New"))
        assert (done.written, done.version) == (True, 1)
        assert done.revision == store.revision(path) != revision
        assert _lanes(path)[-1] == "New"
        song = next(iter(done.config.songs.values()))
        assert song.timeline_data.lanes[-1].name == "New"
        assert done.config._loaded_from == os.path.abspath(path)
        version, = store.history(path)
        assert (version.description, version.revision, version.after,
                version.pending) == ("one more lane", revision,
                                     done.revision, False)
        assert Versions(str(path), store._folder).read(1, None) == before

    def test_the_bytes_are_those_of_a_save(self, store, path, tmp_path):
        config = Configuration.load(str(path))
        song = next(iter(config.songs.values()))
        config.save(str(path))
        normal = _bytes(path)

        def rename(config):
            next(iter(config.songs.values())).timeline_data.lanes[0].name \
                = "Other"
            return True
        store.edit(path, store.revision(path), "", rename)
        song.timeline_data.lanes[0].name = "Other"
        config.save(str(tmp_path / "expected.lms"))
        assert _bytes(path) == _bytes(tmp_path / "expected.lms") != normal

    def test_an_old_revision_is_refused(self, store, path):
        old = store.revision(path)
        store.edit(path, old, "", _add_lane("A"))
        state = _state(store, path)
        for revision in (old, old[:12], "", None, store.revision(path)[:5]):
            with pytest.raises(AuthoringError) as error:
                store.edit(path, revision, "", _add_lane("B"))
            assert error.value.code == "old_revision"
            # Or a client tries again at once, with handles that mean
            # other blocks by now.
            assert store.revision(path)[:8] not in str(error.value)
        assert _state(store, path) == state
        # A shortened one is enough.
        assert store.edit(path, store.revision(path)[:12], "",
                          _add_lane("B")).written

    def test_nothing_to_do_and_dry_run_write_nothing(self, store, path):
        state = _state(store, path)
        revision = store.revision(path)
        done = store.edit(path, revision, "", lambda config: False)
        assert not done.written
        done = store.edit(path, revision, "", _add_lane("A"), dry_run=True)
        assert not done.written and done.revision == revision
        song = next(iter(done.config.songs.values()))
        assert song.timeline_data.lanes[-1].name == "A"
        assert _state(store, path) == state

    def test_an_edit_that_fails_leaves_everything(self, store, path):
        store.edit(path, store.revision(path), "", _add_lane("A"))
        state = _state(store, path)

        def broken(config):
            _add_lane("B")(config)
            raise AuthoringError("no", "no")
        with pytest.raises(AuthoringError):
            store.edit(path, store.revision(path), "", broken)
        assert _state(store, path) == state

    @pytest.mark.parametrize("step", ["data", "note", "project"])
    def test_a_full_disk_leaves_everything(self, store, path, monkeypatch,
                                           step):
        store.edit(path, store.revision(path), "", _add_lane("A"))
        state = _state(store, path)
        from authoring import project_store, versions
        real = versions.atomic_write

        def write(filename, *args, **kwargs):
            kind = "project" if str(filename) == str(path) else \
                "note" if str(filename).endswith(".json") else "data"
            if kind == step:
                raise OSError(28, "No space left on device")
            real(filename, *args, **kwargs)
        monkeypatch.setattr(versions, "atomic_write", write)
        monkeypatch.setattr(project_store, "atomic_write", write)
        with pytest.raises(AuthoringError) as error:
            store.edit(path, store.revision(path), "", _add_lane("B"))
        assert error.value.code == "cannot_write"
        assert "No space left" in str(error.value)
        assert _state(store, path) == state

    def test_what_would_not_come_back_is_not_written(self, store, path):
        state = _state(store, path)

        def change(config):
            # A name the file cannot hold twice.
            song = next(iter(config.songs.values()))
            config.songs["Another key"] = song
            return True
        with pytest.raises(AuthoringError) as error:
            store.edit(path, store.revision(path), "", change)
        assert error.value.code == "not_kept"
        assert _state(store, path) == state

    def test_a_write_from_outside_in_the_last_moment_wins(
            self, store, path, monkeypatch):
        """The app saves without asking for the lock."""
        begin = Versions.begin

        def slow(self, *args):
            version = begin(self, *args)
            Configuration.load(str(path)).save(str(path))
            return version
        monkeypatch.setattr(Versions, "begin", slow)
        with open(path, "ab") as file:
            file.write(b"# touched\n")
        with pytest.raises(AuthoringError) as error:
            store.edit(path, store.revision(path), "", _add_lane("A"))
        assert error.value.code == "old_revision"
        assert "A" not in _lanes(path)

    @pytest.mark.parametrize("content, code", [
        (b"\x00\x01", "unreadable_project"), (b"just text",
                                              "unreadable_project"),
        (b"[1, 2]", "unreadable_project")])
    def test_files_that_are_no_projects(self, store, path, content, code):
        with open(path, "wb") as file:
            file.write(content)
        for call in (lambda: store.load(path),
                     lambda: store.edit(path, store.revision(path), "",
                                        _add_lane("A"))):
            with pytest.raises(AuthoringError) as error:
                call()
            assert error.value.code == code
        assert _bytes(path) == content
        os.remove(path)
        with pytest.raises(AuthoringError) as error:
            store.load(path)
        assert error.value.code == "no_project"

    @pytest.mark.skipif(sys.platform == "win32", reason="modes and links")
    def test_link_and_mode_survive(self, store, path, tmp_path):
        os.chmod(path, 0o640)
        link = tmp_path / "link.lms"
        link.symlink_to(path)
        store.edit(str(link), store.revision(str(link)), "", _add_lane("A"))
        assert link.is_symlink() and _lanes(path)[-1] == "A"
        assert os.stat(path).st_mode & 0o777 == 0o640
        # One project, one history.
        assert len(store.history(path)) == 1


class TestRestore:
    def test_the_same_bytes_as_a_new_version(self, store, path):
        # A comment: no save would ever write these bytes.
        with open(path, "ab") as file:
            file.write(b"# by hand\n")
        first = _bytes(path)
        store.edit(path, store.revision(path), "a", _add_lane("A"))
        second = _bytes(path)
        store.edit(path, store.revision(path), "b", _add_lane("B"))
        done = store.restore(path, store.revision(path), 1)
        assert _bytes(path) == first and done.version == 3
        assert store.revision(path) == done.revision == revision_of(first)
        assert [v.description for v in store.history(path)] == [
            "restore version 1", "b", "a"]
        # And back again.
        store.restore(path, done.revision, 2)
        assert _bytes(path) == second

    def test_what_cannot_be_restored(self, store, path):
        store.edit(path, store.revision(path), "", _add_lane("A"))
        state = _state(store, path)
        with pytest.raises(AuthoringError) as error:
            store.restore(path, store.revision(path), 7)
        assert (error.value.code, error.value.candidates) == (
            "unknown_version", ["1"])
        with pytest.raises(AuthoringError) as error:
            store.restore(path, "0" * 64, 1)
        assert error.value.code == "old_revision"
        assert _state(store, path) == state
        kept = Versions(str(path), store._folder)._data_path(1)
        with open(kept, "ab") as file:
            file.write(b"x")
        with pytest.raises(AuthoringError) as error:
            store.restore(path, store.revision(path), 1)
        assert error.value.code == "damaged_version"

    def test_a_song_locked_since_is_safe(self, store, path):
        store.edit(path, store.revision(path), "", _add_lane("A"))

        def lock(config):
            next(iter(config.songs.values())).locked = True
            return True
        store.edit(path, store.revision(path), "", lock)
        state = _state(store, path)
        with pytest.raises(AuthoringError) as error:
            store.restore(path, store.revision(path), 1)
        assert error.value.code == "song_locked"
        assert _state(store, path) == state

    def test_a_damaged_project_can_be_brought_back(self, store, path):
        before = _bytes(path)
        store.edit(path, store.revision(path), "", _add_lane("A"))
        with open(path, "wb") as file:
            file.write(b"half a fi")
        store.restore(path, store.revision(path), 1)
        assert _bytes(path) == before

    def test_only_the_newest_are_kept(self, tmp_path):
        project = tmp_path / "x.lms"
        versions = Versions(str(project), str(tmp_path / "history"))
        with versions.lock():
            for number in range(KEPT + 5):
                before, after = (b"%d" % n for n in (number, number + 1))
                versions.begin(before, revision_of(after), "")
                versions.settle(revision_of(after))
        numbers = [v.number for v in versions.list(None)]
        assert numbers == list(range(KEPT + 5, 5, -1))
        # Two files each, and the lock.
        assert len(os.listdir(versions.folder)) == 2 * KEPT + 1
        assert versions.read(6, None) == b"5"


# -- several processes --------------------------------------------------------

_WRITER = """
import sys
from authoring.edits import song_edit
from authoring.errors import AuthoringError
from authoring.project_store import ProjectStore
path, history, markers, name, count = sys.argv[1:]
store = ProjectStore(history, markers)
print("ready", flush=True)
sys.stdin.readline()
for number in range(int(count)):
    while True:
        opened = store.load(path)
        try:
            song_edit(store, path, opened.revision, next(iter(
                opened.config.songs)), [{"op": "add_lane", "name":
                f"{name}{number}", "targets": ["Movers"]}])
            break
        except AuthoringError as error:
            assert error.code == "old_revision", error
"""

#: A window of the app that saves; what it did not see it loads first.
_WINDOW = """
import sys
from authoring import versions
from authoring.project_store import save_of_window
from config.models import Configuration, LightLane
from utils.project_file import SeenFile, content_hash
path, versions_folder, _markers, name, count = sys.argv[1:]
versions.histories_folder = lambda: versions_folder
print("ready", flush=True)
sys.stdin.readline()
for number in range(int(count)):
    saved = False
    while not saved:
        seen, content = SeenFile(), content_hash(path)
        config = Configuration.load(path)
        seen.remember(path, content)
        next(iter(config.songs.values())).timeline_data.lanes.append(
            LightLane(name=f"{name}{number}", fixture_targets=["Movers"]))
        saved = save_of_window(config, path, seen)
"""

_KILLED = """
import os, sys
from authoring import project_store, versions
from authoring.edits import song_edit
from authoring.project_store import ProjectStore
from config import models
path, history, markers, step = sys.argv[1:]
die = lambda *args, **kwargs: os.kill(os.getpid(), 9)
write, settle, replace = (versions.atomic_write, versions.Versions.settle,
                          models._replace_with_retry)
store = ProjectStore(history, markers)
opened = store.load(path)
def writes(which, inside):
    def patched(filename, *args, **kwargs):
        kind = "project" if filename == path else \\
            "note" if filename.endswith(".json") else "data"
        if kind == which:
            if not inside:
                die()
            # Everything is written, only the last step is missing.
            models._replace_with_retry = die
        write(filename, *args, **kwargs)
    versions.atomic_write = project_store.atomic_write = patched
if step == "settle":
    calls = []
    def last(self, current):
        calls.append(1)
        die() if len(calls) == 2 else settle(self, current)
    versions.Versions.settle = last
else:
    writes(*(step.split()[0], step.endswith("inside")))
song_edit(store, path, opened.revision, next(iter(opened.config.songs)),
          [{"op": "add_lane", "name": "Killed", "targets": ["Movers"]}])
print("still alive")
"""


def _python(code, *args, **kwargs):
    return subprocess.Popen(
        [sys.executable, "-c", code, *map(str, args)], cwd=ROOT, text=True,
        stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, **kwargs)


class TestProcesses:
    def test_two_at_once_lose_no_edit(self, store, path, tmp_path):
        before = _lanes(path)
        count = 6
        writers = [_python(_WRITER, path, store._folder, store._markers,
                           name, count) for name in "AB"]
        for writer in writers:
            assert writer.stdout.readline() == "ready\n"
        for writer in writers:
            writer.stdin.write("\n")
            writer.stdin.flush()
        for writer in writers:
            _out, error = writer.communicate(timeout=100)
            assert writer.returncode == 0, error
        after = _lanes(path)
        assert after[:len(before)] == before
        assert sorted(after[len(before):]) == sorted(
            f"{name}{n}" for name in "AB" for n in range(count))
        history = store.history(path)
        assert [v.number for v in history] == list(range(2 * count, 0, -1))
        # Each write began where the one before it ended.
        assert all(newer.revision == older.after
                   for newer, older in zip(history, history[1:]))

    def test_the_server_and_the_app_lose_nothing_of_each_other(
            self, store, path):
        before, count = _lanes(path), 15
        writers = [_python(code, path, store._folder, store._markers, name,
                           count) for code, name in ((_WRITER, "server"),
                                                     (_WINDOW, "app"))]
        for writer in writers:
            assert writer.stdout.readline() == "ready\n"
        for writer in writers:
            writer.stdin.write("\n")
            writer.stdin.flush()
        for writer in writers:
            _out, error = writer.communicate(timeout=100)
            assert writer.returncode == 0, error
        assert sorted(_lanes(path)[len(before):]) == sorted(
            f"{name}{n}" for name in ("app", "server") for n in range(count))

    def test_what_a_killed_writer_left_is_cleared_later(self, store, path):
        folder = os.path.dirname(path)
        old, new, other = (os.path.join(folder, name) for name in (
            ".show.lms.abcd_123.tmp", ".show.lms.abcd_124.tmp",
            ".other.lms.abcd_123.tmp"))
        for file in (old, new, other):
            open(file, "w").close()
        for file in (old, other):
            os.utime(file, (1000, 1000))
        store.edit(path, store.revision(path), "", _add_lane("A"))
        assert [os.path.exists(f) for f in (old, new, other)] \
            == [False, True, True]

    def test_threads_of_one_process(self, store, path):
        done = []

        def write(name):
            while True:
                try:
                    store.edit(path, store.revision(path), "",
                               _add_lane(name))
                    return done.append(name)
                except AuthoringError as error:
                    assert error.code == "old_revision"
        threads = [threading.Thread(target=write, args=(name,))
                   for name in "ABCD"]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(60)
        assert sorted(done) == sorted(_lanes(path)[-4:]) == list("ABCD")

    @pytest.mark.skipif(not hasattr(signal, "SIGKILL"),
                        reason="kills with a signal")
    @pytest.mark.parametrize("step, written", [
        ("data before", False), ("data inside", False),
        ("note before", False), ("note inside", False),
        ("project before", False), ("project inside", False),
        ("settle", True)])
    def test_a_kill_between_two_steps(self, store, path, step, written):
        store.edit(path, store.revision(path), "first", _add_lane("First"))
        before, history = _bytes(path), store.history(path)
        victim = _python(_KILLED, path, store._folder, store._markers, step)
        out, error = victim.communicate(timeout=60)
        assert victim.returncode == -signal.SIGKILL, out + error
        # The project is whole, and the history tells the truth at once.
        assert ("Killed" in _lanes(path)) == written
        assert (_bytes(path) == before) != written
        now = store.history(path)
        assert len(now) == len(history) + written
        if written:
            assert Versions(path, store._folder).read(2, None) == before
        # The lock is free, and the next write puts all in order.
        store.edit(path, store.revision(path), "next", _add_lane("Next"))
        assert [v.pending for v in store.history(path)] \
            == [False] * (len(now) + 1)
        folder = Versions(path, store._folder).folder
        assert len(os.listdir(folder)) == 2 * (len(now) + 1) + 1
        store.restore(path, store.revision(path), 2)
        assert _bytes(path) == before

    def test_one_that_waits_too_long_says_so(self, store, path):
        versions = Versions(path, store._folder)
        with versions.lock():
            with pytest.raises(AuthoringError) as error:
                with versions.lock(timeout=0.1):
                    pass
        assert error.value.code == "busy"
        with versions.lock(timeout=0.1):
            pass


# -- files of a newer program -------------------------------------------------

def _raw(path):
    with open(path, encoding="utf-8") as file:
        return yaml.safe_load(file)


@pytest.fixture(scope="module")
def rich(tmp_path_factory):
    """A project with something in every corner of the file."""
    config = Configuration.load(RICH)
    config.midi_input_devices = [MidiInputDevice("a", "b", "c", 1)]
    config.midi_boards = {"board": MidiBoardMap()}
    config.look_pool = {"hello": SavedLook(look="text", look_text="Hi")}
    config.pause_show = PauseShowConfig(enabled=True)
    group = next(iter(config.groups.values()))
    group.matrix = MatrixGrid(rows={group.fixtures[0].name: 0})
    path = tmp_path_factory.mktemp("rich") / "rich.lms"
    config.save(str(path))
    return _raw(path)


def _places(value, where=()):
    """One path to each kind of mapping in the file."""
    if isinstance(value, dict):
        yield where, value
        for key, item in value.items():
            yield from _places(item, (*where, key))
    elif isinstance(value, list):
        for index, item in enumerate(value[:1]):
            yield from _places(item, (*where, index))


class TestNewerFiles:
    @pytest.mark.parametrize("path", [
        DEMO, RICH, LEGACY,
        os.path.join(ROOT, "tests", "fixtures", "ramps_crossfade.lms"),
        os.path.join(ROOT, "demos", "reference", "SBD_touring.yaml")],
        ids=os.path.basename)
    def test_files_of_this_and_older_versions_are_fine(self, path):
        refuse_unknown(_bytes(path))

    def test_every_new_key_is_kept_or_found(self, rich, tmp_path):
        """Plants a key into every mapping of the file. What a save would
        lose has to be reported, and what is kept must not be."""
        kinds = {}
        for where, value in _places(rich):
            # Names of the user do not make another kind of place.
            shape = tuple("*" if i and where[i - 1] in (
                "songs", "groups", "universes", "spots", "midi_boards",
                "look_pool", "dimmer", "colour", "movement", "special",
                "light_block_defs") else part
                for i, part in enumerate(where))
            kinds.setdefault(shape, where)
        assert len(kinds) > 35
        for where in kinds.values():
            data = copy.deepcopy(rich)
            place = data
            for part in where:
                place = place[part]
            named = where and (where[-1] in (
                "songs", "groups", "universes", "spots", "midi_boards",
                "look_pool", "block_defs", "light_block_defs")
                or where[-2:-1] == ("block_defs",))
            if named:
                continue                # its keys are names, not fields
            if where[:1] == ("groups",) and where[-1] == "calibration":
                continue                # a copy, the fixture list counts
            place["from_the_future"] = 1
            file = tmp_path / "planted.lms"
            file.write_text(yaml.safe_dump(data), encoding="utf-8")
            found = unknown_keys(copy.deepcopy(data))
            try:
                config = Configuration.load(str(file))
                config.save(str(file))
                kept = "from_the_future" in file.read_text(encoding="utf-8")
            except Exception:
                kept = False            # not even loaded
            assert bool(found) != kept, (where, found, kept)

    @pytest.mark.parametrize("change", [
        lambda raw: raw.update(schema_version=99),
        lambda raw: raw.update(lasers=[1]),
        lambda raw: next(iter(raw["songs"].values())).update(mood="dark"),
    ], ids=["schema", "project", "song"])
    def test_writing_is_refused_and_reading_is_not(self, store, path, change):
        raw = _raw(path)
        change(raw)
        with open(path, "w", encoding="utf-8") as file:
            yaml.safe_dump(raw, file)
        state = _state(store, path)
        opened = store.load(path)
        with pytest.raises(AuthoringError) as error:
            store.edit(path, opened.revision, "", _add_lane("A"))
        assert error.value.code == "newer_file"
        assert _state(store, path) == state


# -- windows of the app -------------------------------------------------------

class TestMarkers:
    def test_what_a_window_has_open(self, tmp_path):
        folder = str(tmp_path / "markers")
        project = str(tmp_path / "show.lms")
        first, second = OpenMarker(folder), OpenMarker(folder)
        assert windows_with(project, folder) == []
        first.show(project, False)
        second.show(project, True)
        assert sorted(w.unsaved for w in windows_with(project, folder)) \
            == [False, True]
        assert {w.pid for w in windows_with(project, folder)} \
            == {os.getpid()}
        assert windows_with(str(tmp_path / "other.lms"), folder) == []
        second.show(str(tmp_path / "other.lms"), True)
        assert len(windows_with(project, folder)) == 1
        second.show(None, False)
        first.close()
        first.close()
        assert os.listdir(folder) == []

    def test_unsaved_changes_stop_a_write(self, store, path):
        store.edit(path, store.revision(path), "", _add_lane("A"))
        marker = OpenMarker(store._markers)
        marker.show(path, True)
        state, revision = _state(store, path), store.revision(path)
        for call in (
                lambda: store.edit(path, revision, "", _add_lane("B")),
                lambda: store.restore(path, revision, 1)):
            with pytest.raises(AuthoringError) as error:
                call()
            assert error.value.code == "unsaved_in_app"
        assert _state(store, path) == state
        # To look is allowed, and to write once it is saved.
        assert store.edit(path, revision, "", _add_lane("B"),
                          dry_run=True).revision == revision
        marker.show(path, False)
        assert store.edit(path, revision, "", _add_lane("B")).written

    def test_a_change_in_the_last_moment(self, store, path, monkeypatch):
        marker = OpenMarker(store._markers)
        begin = Versions.begin

        def slow(self, *args):
            marker.show(path, True)
            return begin(self, *args)
        monkeypatch.setattr(Versions, "begin", slow)
        before = _bytes(path)
        with pytest.raises(AuthoringError) as error:
            store.edit(path, store.revision(path), "", _add_lane("A"))
        assert error.value.code == "unsaved_in_app"
        assert _bytes(path) == before and store.history(path) == []

    def test_a_crashed_window_is_none(self, tmp_path):
        folder, project = str(tmp_path / "m"), str(tmp_path / "show.lms")
        window = _python(
            "import sys; from utils.project_file import OpenMarker\n"
            "OpenMarker(sys.argv[1]).show(sys.argv[2], True)\n"
            "print('open', flush=True); sys.stdin.readline()",
            folder, project)
        assert window.stdout.readline() == "open\n"
        found, = windows_with(project, folder)
        assert (found.pid, found.unsaved) == (window.pid, True)
        window.kill()
        # Not waited for yet: on Linux its id is still taken.
        window.stdout.read()
        window.wait()
        assert windows_with(project, folder) == []
        # The next window clears it away.
        assert len(os.listdir(folder)) == 1
        marker = OpenMarker(folder)
        marker.show(project, False)
        assert len(os.listdir(folder)) == 1

    def test_the_id_of_a_dead_window_is_used_again(self, tmp_path):
        folder, project = str(tmp_path / "m"), str(tmp_path / "show.lms")
        OpenMarker(folder).show(project, True)
        name, = os.listdir(folder)
        file = tmp_path / "m" / name
        data = json.loads(file.read_text())
        assert set(data) == {"format", "pid", "started", "project",
                             "unsaved", "updated"}
        assert data["started"] == process_started(os.getpid())
        data["started"] = "another time"
        file.write_text(json.dumps(data))
        assert windows_with(project, folder) == []

    def test_damaged_markers_are_no_trouble(self, tmp_path):
        (tmp_path / "1-x.json").write_text("{")
        (tmp_path / "2-x.json").write_text("[]")
        (tmp_path / "3-x.json").write_text('{"pid": "?"}')
        assert windows_with("x", str(tmp_path)) == []

    def test_processes(self):
        assert process_started(os.getpid()) == process_started(os.getpid())
        assert process_started(0) is None
        child = _python("import sys; sys.stdin.readline()")
        started = process_started(child.pid)
        assert started not in (None, project_file._UNKNOWN_START)
        child.communicate("\n", timeout=60)
        assert process_started(child.pid) is None

    def test_a_disk_that_is_full_does_not_stop_the_app(self, tmp_path):
        (tmp_path / "file").write_text("")
        marker = OpenMarker(str(tmp_path / "file" / "below"))
        marker.show("x.lms", True)
        marker.close()
