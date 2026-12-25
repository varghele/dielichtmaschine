"""What the MCP server is made of, without its SDK: which files it may
touch, loading, the size of answers, the words for the rig. The server
itself runs in tests/e2e/test_mcp_stdio.py."""

import os
import shutil
import subprocess
import sys
import threading
import time

import pytest

from authoring.errors import AuthoringError
from authoring.project_store import ProjectStore
from config.models import Configuration, Fixture, Spot
from mcp_server import projects as files
from mcp_server.answers import LIMIT, LINE_LIMIT, answer
from mcp_server.jobs import AT_ONCE, KEPT, MOST_OPEN, Jobs, Result
from mcp_server.projects import Projects
from mcp_server.rig import rig_text
from utils.project_file import content_hash

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(__file__)))
DEMO = os.path.join(ROOT, "demos", "shows", "club_band.lms")


@pytest.fixture
def folder(tmp_path):
    """allowed/ with a project, and one outside of it."""
    (tmp_path / "allowed" / "tour").mkdir(parents=True)
    shutil.copy(DEMO, tmp_path / "allowed" / "tour" / "a.lms")
    shutil.copy(DEMO, tmp_path / "secret.lms")
    return tmp_path / "allowed"


def _link(target, name):
    try:
        os.symlink(target, name)
    except OSError:
        pytest.skip("no right to make links here")


def _code(projects, name):
    with pytest.raises(AuthoringError) as error:
        with projects.open(name):
            pass
    return error.value.code


class TestFiles:
    def test_only_projects_are_listed(self, folder):
        (folder / "notes.txt").write_text("songs: none")
        (folder / "compose.yml").write_text("services: {}\n")
        (folder / ".hidden").mkdir()
        shutil.copy(DEMO, folder / ".hidden" / "b.lms")
        assert Projects([str(folder)]).names() == ["tour/a.lms"]

    def test_other_files_are_listed_too(self, folder):
        (folder / "tour" / "a.CSV").write_text("")
        (folder / "tour" / "a.wav").write_bytes(b"")
        (folder / "notes.txt").write_text("")
        assert Projects([str(folder)]).other_files((".csv", ".wav")) \
            == ["tour/a.CSV", "tour/a.wav"]

    def test_a_project_by_name_and_by_path(self, folder):
        projects = Projects([str(folder)])
        for given in ("tour/a.lms", str(folder / "tour" / "a.lms"),
                      "tour/../tour/a.lms"):
            with projects.open(given) as project:
                assert project.name == "tour/a.lms"
                assert project.revision == content_hash(DEMO)

    @pytest.mark.parametrize("given", [
        "../secret.lms", "tour/../../secret.lms", "/etc/passwd", "",
        ".", "~/x.lms/../../../secret.lms", "a\0.lms"])
    def test_outside_is_refused(self, folder, given):
        assert _code(Projects([str(folder)]), given) == "not_allowed"

    def test_whether_a_file_outside_exists_is_not_told(self, folder):
        projects = Projects([str(folder)])
        said = []
        for name in ("secret.lms", "nobody.lms"):
            with pytest.raises(AuthoringError) as error:
                projects.locate(str(folder.parent / name))
            said.append(str(error.value).replace(name, ""))
        assert said[0] == said[1]

    def test_a_folder_that_only_begins_alike(self, folder):
        other = folder.parent / "allowed2"
        other.mkdir()
        shutil.copy(DEMO, other / "b.lms")
        assert _code(Projects([str(folder)]),
                     "../allowed2/b.lms") == "not_allowed"

    def test_links_do_not_lead_outside(self, folder):
        _link(folder.parent / "secret.lms", folder / "link.lms")
        _link(folder.parent, folder / "up")
        projects = Projects([str(folder)])
        assert projects.names() == ["tour/a.lms"]
        assert _code(projects, "link.lms") == "not_allowed"
        assert _code(projects, "up/secret.lms") == "not_allowed"

    def test_a_link_to_another_kind_of_file(self, folder):
        (folder / "keys.txt").write_text("songs: secret")
        _link(folder / "keys.txt", folder / "keys.lms")
        assert _code(Projects([str(folder)]), "keys.lms") == "not_a_project"

    def test_the_allowed_folder_may_be_a_link(self, folder):
        _link(folder, folder.parent / "short")
        projects = Projects([str(folder.parent / "short")])
        for given in ("tour/a.lms",
                      str(folder.parent / "short" / "tour" / "a.lms"),
                      str(folder / "tour" / "a.lms")):
            assert projects.locate(given) == os.path.realpath(
                folder / "tour" / "a.lms")

    def test_no_project_and_no_file(self, folder):
        (folder / "compose.yml").write_text("services: {}\n")
        (folder / "d.lms").mkdir()
        projects = Projects([str(folder)])
        assert _code(projects, "compose.yml") == "not_a_project"
        assert _code(projects, "d.lms") == "unknown_project"
        with pytest.raises(AuthoringError) as error:
            projects.locate("tour/b.lms")
        assert error.value.candidates == ["tour/a.lms"]

    def test_the_same_name_in_two_folders(self, folder):
        second = folder.parent / "second"
        shutil.copytree(folder, second)
        projects = Projects([str(folder), str(second)])
        first, other = projects.names()
        assert first == "tour/a.lms"
        assert projects.locate(first) != projects.locate(other)


    def test_the_demos_are_only_read(self, folder):
        projects = Projects([str(folder)], writable=False)
        projects.locate("tour/a.lms")
        with pytest.raises(AuthoringError) as error:
            projects.locate("tour/a.lms", writing=True)
        assert error.value.code == "read_only"

    def test_other_files(self, folder):
        (folder / "in").mkdir()
        (folder / "in" / "a.csv").write_text("x")
        _link(folder.parent / "secret.lms", folder / "in" / "b.csv")
        projects = Projects([str(folder)])
        csv = ("csv", (".csv",))
        assert projects.locate_file("in/a.csv", *csv) \
            == os.path.realpath(folder / "in" / "a.csv")
        for name, code in (("in/b.csv", "not_allowed"),
                           ("../secret.lms", "not_allowed"),
                           ("tour/a.lms", "wrong_file"),
                           ("in/c.csv", "unknown_csv")):
            with pytest.raises(AuthoringError) as error:
                projects.locate_file(name, *csv)
            assert error.value.code == code
        assert error.value.candidates == ["in/a.csv"]

    def test_new_files(self, folder):
        projects = Projects([str(folder.parent / "x"), str(folder)])
        project = projects.locate(str(folder / "tour" / "a.lms"))
        base = os.path.realpath(folder)
        for given, path in ((None, "tour/a.qxw"), ("b.qxw", "b.qxw"),
                            ("tour/b.QXW", "tour/b.QXW")):
            assert projects.new_file(given, project, ".qxw") \
                == os.path.join(base, *path.split("/"))
        _link(folder.parent, folder / "up")
        _link(folder.parent / "gone.qxw", folder / "l.qxw")
        for given, code in (("../b.qxw", "not_allowed"),
                            ("up/b.qxw", "not_allowed"),
                            ("l.qxw", "not_allowed"),
                            ("b.lms", "wrong_file"),
                            ("no/b.qxw", "no_folder")):
            with pytest.raises(AuthoringError) as error:
                projects.new_file(given, project, ".qxw")
            assert error.value.code == code
        with pytest.raises(AuthoringError) as error:
            Projects([str(folder)], writable=False).new_file(
                None, project, ".qxw")
        assert error.value.code == "read_only"

    def test_a_folder_beside_the_project_that_is_a_link(self, folder):
        _link(folder.parent, folder / "tour" / "audiofiles")
        with pytest.raises(AuthoringError) as error:
            Projects([str(folder)]).refuse_folder_outside(
                str(folder / "tour" / "audiofiles"))
        assert error.value.code == "not_allowed"

    def test_audio_outside_is_not_listened_to(self, folder, monkeypatch):
        """The project can name any file of the computer."""
        from config.models import Song, TimelineData
        projects = Projects([str(folder)])
        (folder / "tour" / "audiofiles").mkdir()
        (folder / "tour" / "audiofiles" / "a.wav").write_bytes(b"a")
        memo = folder.parent / "memo.wav"
        memo.write_bytes(b"private")
        with projects.open("tour/a.lms") as opened:
            config = opened.config
        for name, audio in (("in", "a.wav"), ("out", str(memo))):
            config.songs[name] = Song(name, [], timeline_data=TimelineData(
                audio_file_path=audio))
        projects.refuse_audio_outside(config, "in")
        with pytest.raises(AuthoringError) as error:
            projects.refuse_audio_outside(config, "out")
        assert error.value.code == "not_allowed"
        assert str(folder.parent) not in str(error.value)

    def test_warnings_of_the_export_name_no_folder(self, folder):
        pytest.importorskip("mcp")
        from authoring.export import Exported
        from mcp_server.building import _exported
        projects = Projects([str(folder)])
        done = Exported(1, [], [f"no definition in "
                                f"{os.path.realpath(folder)}/tour/x.qxf"], [])
        said = "\n".join(_exported(done, projects, os.path.join(
            os.path.realpath(folder), "tour", "a.qxw"), "4.14.4"))
        assert "Written: tour/a.qxw" in said
        assert "Warning: no definition in tour/x.qxf" in said
        assert str(folder.parent) not in said

    def test_a_damaged_project_with_a_history_can_be_named(self, folder,
                                                           tmp_path):
        store = ProjectStore(str(tmp_path / "h"), str(tmp_path / "m"))
        projects = Projects([str(folder)], store=store)
        path = folder / "tour" / "a.lms"

        def change(config):
            config.stage_width += 1
            return True
        store.edit(str(path), store.revision(str(path)), "", change)
        path.write_text("oh no")
        (folder / "b.lms").write_text("oh no")
        assert projects.locate("tour/a.lms", damaged=True) \
            == os.path.realpath(path)
        for name, damaged in (("tour/a.lms", False), ("b.lms", True)):
            with pytest.raises(AuthoringError) as error:
                projects.locate(name, damaged=damaged)
            assert error.value.code == "not_a_project"


class TestJobs:
    """Work that waits for the test instead of taking long."""

    @pytest.fixture
    def jobs(self):
        jobs = Jobs()
        yield jobs
        jobs.close()

    @staticmethod
    def _until_cancelled(job):
        while True:
            job.progress(1, 4)
            time.sleep(0.01)

    @staticmethod
    def _wait(done):
        end = time.monotonic() + 30
        while not done():
            assert time.monotonic() < end
            time.sleep(0.01)

    def test_result_and_error(self, jobs):
        good, _new = jobs.start("a", "good", None, lambda job: Result("yes"))
        fault = ZeroDivisionError()

        def fail(_job):
            raise fault
        bad, _new = jobs.start("b", "bad", None, fail)
        self._wait(lambda: good.ended and bad.ended)
        assert good.result.text == "yes" and good.state() == "done"
        assert bad.error is fault and bad.state() == "failed"
        assert jobs.get("J1") is good
        with pytest.raises(AuthoringError) as error:
            jobs.get("J3")
        assert sorted(error.value.candidates) == ["J1", "J2"]

    def test_the_same_question_is_answered_once(self, jobs):
        job, new = jobs.start("a", "", None, self._until_cancelled)
        assert new
        assert jobs.start("a", "", None, self._until_cancelled) \
            == (job, False)
        job.cancel()
        other, new = jobs.start("a", "", None, lambda job: Result(""))
        assert new and other is not job
        self._wait(lambda: other.ended)
        assert jobs.start("a", "", None, lambda job: Result(""))[1]

    def test_turns_limit_and_cancel(self, jobs):
        many = [jobs.start(n, "", None, self._until_cancelled)[0]
                for n in range(MOST_OPEN)]
        self._wait(lambda: sum("25%" in j.state() for j in many) == AT_ONCE)
        waiting = [j for j in many if j.state() == "waiting for its turn"]
        assert len(waiting) == MOST_OPEN - AT_ONCE
        with pytest.raises(AuthoringError) as error:
            jobs.start("x", "", None, self._until_cancelled)
        assert error.value.code == "too_many_jobs"
        for job in many:            # also those that never began
            job.cancel()
        self._wait(lambda: all(j.was_cancelled for j in many))
        self._wait(lambda: jobs.start(
            "y", "", None, lambda job: Result(""))[0].ended)

    def test_few_ended_ones_are_kept(self, jobs):
        for number in range(KEPT + 5):
            job, _new = jobs.start(number, "", None, lambda job: Result(""))
            self._wait(lambda: job.ended)
        assert len(jobs.all()) <= KEPT + 1

    def test_close_leaves_nothing(self):
        jobs = Jobs()
        many = [jobs.start(n, "", None, self._until_cancelled)[0]
                for n in range(3)]
        jobs.close()
        assert all(job.was_cancelled for job in many)
        with pytest.raises(AuthoringError):
            jobs.start("late", "", None, lambda job: Result(""))


class TestLoading:
    def test_loaded_once_until_the_file_changes(self, folder, monkeypatch):
        loads = []
        load = Configuration.load.__func__
        monkeypatch.setattr(Configuration, "load", classmethod(
            lambda cls, path: loads.append(path) or load(cls, path)))
        projects = Projects([str(folder)])
        path = folder / "tour" / "a.lms"
        with projects.open("tour/a.lms") as first:
            pass
        os.utime(path)                  # touched is not changed
        with projects.open("tour/a.lms") as again:
            assert again is first
        path.write_text(path.read_text(encoding="utf-8")
                        + "\n# changed\n", encoding="utf-8")
        with projects.open("tour/a.lms") as changed:
            assert changed.revision == content_hash(str(path))
            assert changed.revision != first.revision
        assert len(loads) == 2

    def test_few_projects_stay_loaded(self, folder):
        projects = Projects([str(folder)])
        for number in range(files.KEPT + 2):
            shutil.copy(DEMO, folder / f"{number}.lms")
            with projects.open(f"{number}.lms"):
                pass
        assert len(projects._loaded) == files.KEPT

    def test_one_at_a_time_in_a_project(self, folder):
        projects = Projects([str(folder)])
        inside = threading.Event()

        def second():
            with projects.open("tour/a.lms"):
                inside.set()
        thread = threading.Thread(target=second)
        with projects.open("tour/a.lms"):
            thread.start()
            assert not inside.wait(0.3)
        assert inside.wait(20)
        thread.join()

    def test_a_write_while_loading_counts(self, folder, monkeypatch):
        path = folder / "tour" / "a.lms"
        load = Configuration.load.__func__
        left = [1]

        def slow(cls, name):
            config = load(cls, name)
            if left:
                left.pop()
                path.write_bytes(path.read_bytes() + b"\n# late\n")
            return config
        monkeypatch.setattr(Configuration, "load", classmethod(slow))
        with Projects([str(folder)]).open("tour/a.lms") as project:
            assert project.revision == content_hash(str(path))

    def test_messages_are_kept_without_folders(self, folder, monkeypatch):
        from utils import user_warnings
        home = os.path.expanduser("~")
        load = Configuration.load.__func__

        def telling(cls, name):
            user_warnings.warn(f"unreadable: {os.path.join(home, 'x.qxf')}",
                               once_key="x")
            return load(cls, name)
        monkeypatch.setattr(Configuration, "load", classmethod(telling))
        for _again in range(2):         # once_key must not swallow it
            with Projects([str(folder)]).open("tour/a.lms") as project:
                assert "unreadable: x.qxf" in project.messages

    def test_a_damaged_file(self, folder):
        (folder / "bad.lms").write_text("songs:\n  a: [1,\nfixtures: }\n")
        with pytest.raises(AuthoringError) as error:
            with Projects([str(folder)]).open("bad.lms"):
                pass
        assert error.value.code == "unreadable_project"
        assert "near line" in str(error.value)
        assert str(folder) not in str(error.value)


class TestAnswers:
    def test_everything_can_be_read_in_pieces(self):
        lines = [f"line {number} " + "x" * (number % 90)
                 for number in range(3000)]
        seen, line = [], 1
        while line:
            text = answer("\n".join(lines), from_line=line, narrow="ask less")
            assert len(text) < LIMIT + 200
            body = text.split("\n")
            if line > 1:
                assert body.pop(0) == f"(from line {line} of 3000)"
            line = None
            if body[-1].startswith("(cut:"):
                note = body.pop()
                assert "or ask less" in note
                line = int(note.split("from_line=")[1].split(",")[0])
                assert f"{3000 - line + 1} of 3000" in note
            seen += body
        assert seen == lines

    def test_one_that_cannot_be_asked_for_again(self):
        """An edit is not repeated to read the rest."""
        text = answer("x" * 100 + ("\n" + "x" * 100) * 300, None, None,
                      "read the song")
        assert text.endswith("lines are missing; read the song)")
        assert "from_line" not in text

    def test_a_short_answer_is_whole(self):
        assert answer("a\nb") == "a\nb"

    def test_a_single_long_line(self):
        text = answer("y" * (LINE_LIMIT + 7))
        assert text.endswith("(line cut, 7 more characters)")

    def test_past_the_end(self):
        with pytest.raises(AuthoringError):
            answer("a\nb", from_line=3)


@pytest.fixture(scope="module")
def config():
    return Configuration.load(
        os.path.join(ROOT, "demos", "shows", "festival_mainstage.lms"))


class TestRig:
    def test_groups_order_places_and_grid(self, config):
        text = rig_text(config)
        assert "4 x Varghele LED BAR (40 Channels Mode): colour\n" in text
        assert "grid 5 rows x 20 columns, 100 cells" in text
        assert "colour by wheel (White 12, Red 37" in text
        for name, group in config.groups.items():
            assert f"'{name}': {len(group.fixtures)} fixtures" in text
            places = [text.index(f"{fixture.name} {fixture.x:.4g}"[:-1])
                      for fixture in group.fixtures[:3]]
            assert places == sorted(places)
        assert "  Crowd: 0,0,0" in text and "  Back: 0,6," in text

    def test_places_outside_the_stage(self):
        config = Configuration(stage_width=10, stage_height=6)
        config.spots = {name: Spot(name, *place) for name, place in (
            ("In", (5, 3, 0)), ("Beside", (6, 0, 0)), ("Pit", (0, -4, 0)))}
        text = rig_text(config)
        assert "  In: 5,3,0\n" in text
        assert "  Beside: 6,0,0 (outside the stage)\n" in text
        assert "  Pit: 0,-4,0 (outside the stage)\n" in text

    def test_one_group_only(self, config):
        text = rig_text(config, ["Blinders"])
        assert "'Blinders'" in text and "'Side Tower L'" not in text
        assert "(8 more groups)" in text
        with pytest.raises(AuthoringError) as error:
            rig_text(config, ["Blinder"])
        assert "Blinders" in error.value.candidates

    def test_unknown_definition_and_no_group(self):
        config = Configuration(fixtures=[Fixture(
            universe=1, address=1, manufacturer="No", model="Such",
            name="Lonely", current_mode="", available_modes=[])])
        assert "In no group, so no lane can use them: Lonely" \
            in rig_text(config)

    def test_no_addresses(self, config):
        """The nodes are nobody's business."""
        import copy
        config = copy.deepcopy(config)
        for universe in config.universes.values():
            universe.output = {"plugin": "ArtNet", "line": "0", "parameters":
                               {"ip": "10.9.8.7", "universe": "5"}}
        assert "10.9.8.7" not in rig_text(config)
        assert "ArtNet" not in rig_text(config)


def _start(*arguments, code=None):
    command = [sys.executable, "-c", code] if code \
        else [sys.executable, "main.py"]
    return subprocess.run([*command, *arguments], cwd=ROOT, text=True,
                          stdin=subprocess.DEVNULL, capture_output=True,
                          timeout=100)


class TestStart:
    def test_a_folder_that_is_not_there(self):
        done = _start("mcp", "--allow", "no/such/folder")
        assert done.returncode == 2 and "no folder" in done.stderr
        assert done.stdout == ""

    def test_without_the_sdk_it_says_what_to_install(self):
        done = _start("mcp", code=(
            "import sys, runpy; sys.modules['mcp'] = None; "
            "sys.argv[0] = 'main.py'; "
            "runpy.run_path('main.py', run_name='__main__')"))
        assert done.returncode == 1
        assert "requirements-mcp.txt" in done.stderr
        assert done.stdout == "" and "Traceback" not in done.stderr
