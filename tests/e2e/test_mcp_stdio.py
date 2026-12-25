"""The MCP server as a client gets it: the real process, over stdio
(docs/mcp-plan.md, stages 2 to 5). In all of these tests the server and its
children cannot reach the network."""

import base64
import io
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
import wave

import pytest

pytest.importorskip("mcp")
import anyio  # noqa: E402
from mcp import Client, StdioServerParameters  # noqa: E402
from mcp.client.stdio import stdio_client  # noqa: E402

from authoring.edits import OPERATIONS  # noqa: E402
from authoring.structure import PART_KEYS  # noqa: E402
from config.models import Configuration  # noqa: E402
from mcp_server.answers import LIMIT  # noqa: E402
from utils.project_file import (OpenMarker, content_hash,  # noqa: E402
                                process_started)

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))
SHOWS = os.path.join(ROOT, "demos", "shows")
LARGEST = "festival_mainstage.lms"
WRITERS = {"song_edit", "restore", "song_structure", "song_generate"}
#: Writes a new file and leaves the project alone.
EXPORT = "project_export"

#: Python runs this at the start of every process: it notes the process and
#: stops every use of the network. asyncio on Windows talks to itself over
#: 127.0.0.1.
SITE = r"""
import os, sys
def note(text):
    with open(os.environ["WATCH_LOG"], "a") as log:
        log.write(text + "\n")
note(f"process {os.getpid()} {' '.join(sys.orig_argv[1:])!r}")
def watch(event, arguments):
    if event == "open" and str(arguments[0]).endswith(".lms"):
        note(f"reads {os.getpid()}")
        if "-m" in sys.orig_argv and "SLOW_CHILD" in os.environ:
            import time
            time.sleep(100)
    if event in ("socket.connect", "socket.bind", "socket.sendto",
                 "socket.sendmsg", "socket.getaddrinfo",
                 "socket.gethostbyname", "socket.gethostbyaddr") \
            and "127.0.0.1" not in repr(arguments) \
            and "'::1'" not in repr(arguments):
        note(f"network {event} {arguments!r}")
        raise RuntimeError("no network in this test")
sys.addaudithook(watch)
"""

#: Runs main.py in a process in which loading a project prints in every way
#: there is.
NOISY = r"""
import os, runpy, sys
import config.models as models
load = models.Configuration.load.__func__
def noisy(cls, path):
    print("NOISE from python")
    os.write(1, b"NOISE from a library in C\n")
    os.system("echo NOISE from a child")
    os.environ.pop("PYGAME_HIDE_SUPPORT_PROMPT", None)
    import pygame
    return load(cls, path)
models.Configuration.load = classmethod(noisy)
sys.argv[0] = "main.py"
runpy.run_path("main.py", run_name="__main__")
"""

#: The first call does not wait, so that everything long is a job.
HASTY = r"""
import runpy, sys
from mcp_server import long_work
long_work.WAIT_S = 0
sys.argv[0] = "main.py"
runpy.run_path("main.py", run_name="__main__")
"""


@pytest.fixture
def folder(tmp_path):
    shows = tmp_path / "user" / "shows"
    shutil.copytree(SHOWS, shows)
    shutil.copy(os.path.join(SHOWS, "dj_edm.lms"), tmp_path / "secret.lms")
    return shows


@pytest.fixture(scope="session", autouse=True)
def _e2e_theme():
    """No window here, so nothing of what conftest.py prepares for one."""


@pytest.fixture(autouse=True)
def modals():
    """As above."""


@pytest.fixture(scope="session")
def gl():
    """Is there OpenGL? Asked in a child."""
    return not subprocess.run([sys.executable, "-c", """
import sys, moderngl
try:
    moderngl.create_context(standalone=True)
except Exception:
    if not sys.platform.startswith("linux"): raise
    moderngl.create_context(standalone=True, backend="egl")
"""], capture_output=True, timeout=60).returncode


def _environment(tmp_path):
    """The settings of whoever runs the tests stay out of it."""
    site = tmp_path / "site"
    site.mkdir(exist_ok=True)
    (site / "sitecustomize.py").write_text(SITE)
    return {"XDG_CONFIG_HOME": str(tmp_path / "config"),
            "XDG_DATA_HOME": str(tmp_path / "data"),
            "WATCH_LOG": str(tmp_path / "watch.log"),
            "APPDATA": str(tmp_path / "data"),
            "LOCALAPPDATA": str(tmp_path / "data"),
            "PYTHONPATH": os.pathsep.join((str(site), ROOT))}


def _noted(tmp_path, what):
    """[(the rest of the line)] of what the processes noted."""
    lines = (tmp_path / "watch.log").read_text().splitlines()
    return [line[len(what) + 1:] for line in lines if line.startswith(what)]


def _children(tmp_path, package="analysis."):
    """The process ids of all pictures and music that were begun."""
    return [int(line.split()[0]) for line in _noted(tmp_path, "process")
            if package in line]


def _until(done, seconds=60):
    end = time.monotonic() + seconds
    while not done():
        assert time.monotonic() < end
        time.sleep(0.05)


def _run(tmp_path, folder, talk, code=None):
    """``talk(call, client)`` with the server; what it returns. ``call``
    gives the text, or the error as a mapping; with ``picture=True`` both
    text and picture."""
    parameters = StdioServerParameters(
        command=sys.executable, cwd=ROOT, env=_environment(tmp_path),
        args=[*(["-c", code] if code else ["main.py"]), "mcp"]
        + (["--allow", str(folder)] if folder else []))

    async def main(errors):
        async with Client(stdio_client(parameters, errlog=errors),
                          read_timeout_seconds=90) as client:
            async def call(tool, picture=False, **arguments):
                result = await client.call_tool(tool, arguments)
                text = result.content[0].text
                assert len(text) < LIMIT + 300, tool
                if result.is_error:
                    return json.loads(text)
                assert len(result.content) == 1 + picture, text
                return (text, result.content[1]) if picture else text
            return await talk(call, client)
    # pytest replaces sys.stderr by something without a descriptor.
    log = tmp_path / "stderr.txt"
    with open(log, "w", encoding="utf-8") as errors:
        try:
            done = anyio.run(main, errors)
        except BaseException:
            # Why the server went away; it has a faulthandler.
            print("The server said:", log.read_text("utf-8", "replace")[-8000:])
            raise
    assert _noted(tmp_path, "network") == []
    return done


def _revision(text):
    return re.match(r"project .*, revision (\w+)\n", text)[1]


async def _result(call, text, **arguments):
    """Of a job, however long it takes."""
    while isinstance(text, str) and (
            name := re.search(r"Ask the tool job for (J\d+)", text)):
        text = await call("job", job=name[1], **arguments)
    return text


def _with_music(path):
    """8 s of noise for the song."""
    config = Configuration.load(str(path))
    os.makedirs(path.parent / "audiofiles", exist_ok=True)
    with wave.open(str(path.parent / "audiofiles" / "a.wav"), "wb") as file:
        file.setparams((1, 2, 22050, 0, "NONE", ""))
        file.writeframes(os.urandom(2 * 22050 * 8))
    config.songs["Demo"].timeline_data.audio_file_path = "a.wav"
    config.save(str(path))


def test_every_tool_and_nothing_else_happens(tmp_path, folder, gl):
    """All tools on the largest demo, without a network: sizes, revision,
    and only the two that say so change a file. A new tool has to be called
    here as well."""
    _with_music(folder / LARGEST)

    def state():
        return {f.name: (content_hash(str(f)), f.stat().st_mtime_ns)
                for f in folder.iterdir() if f.is_file()}
    (folder / "out").mkdir()
    before = state()
    original = (folder / LARGEST).read_bytes()

    async def talk(call, client):
        tools = (await client.list_tools()).tools
        called = set()
        revision = before[LARGEST][0][:12]

        async def use(tool, **arguments):
            called.add(tool)
            text = await call(tool, **arguments)
            assert isinstance(text, (str, tuple)), text
            first = text if isinstance(text, str) else text[0]
            if "project" in arguments and tool not in WRITERS:
                assert first.startswith(f"project {arguments['project']}, "
                                        f"revision {revision}\n")
            return text
        assert LARGEST in await use("project_info")
        assert "'Demo': 23.8 s" in await use("project_info", project=LARGEST)
        rig = await use("rig_info", project=LARGEST)
        assert "grid 5 rows x 20 columns" in rig and "Planes" in rig
        assert "cut:" not in rig
        outline = await use("song_outline", project=LARGEST, song="Demo")
        assert "prechorus1" in outline and "L9.B" in outline
        assert "cut:" not in outline
        assert "0 errors" in await use("project_check", project=LARGEST)
        for kind in (None, "effects", "shapes", "looks", "fields", "riffs",
                     "style"):
            assert "cut:" not in await use(
                "vocabulary", **({"kind": kind} if kind else {}))
        # All fields of all blocks are too much for one answer.
        handles = re.findall(r"^  (L\d+\.B\d+) ", outline, re.M)
        seen, line = set(), 1
        while line:
            text = await use("song_outline", project=LARGEST, song="Demo",
                             detail=handles, from_line=line)
            seen.update(re.findall(r'^\{"handle": "(L\d+\.B\d+)"', text, re.M))
            more = re.search(r"from_line=(\d+)", text)
            line = int(more[1]) if more else None
        assert len(handles) > 50 and seen == set(handles)

        called.add("job")
        light = await _result(call, await use(
            "show_analyze", project=LARGEST, song="Demo", audio_offset_s=0,
            limits={"flashes_per_s": 2}))
        assert "changes a bar" in light and "Light against the" in light
        music = await _result(call, await use(
            "audio_analyze", project=LARGEST, song="Demo", audio_offset_s=0,
            by="bar"))
        assert "onsets/s" in music and "a.wav" in music
        assert str(folder) not in music
        assert "J1 show_analyze 'Demo' in " in await use("job")
        called.add("show_look")
        look = {"project": LARGEST, "song": "Demo", "times": [
            1.5, {"part": "chorus1", "bar": 2}]}
        if gl:
            text, picture = await use("show_look", picture=True, **look)
            assert "1. prechorus1 " in text and "2. chorus1 2.1 (" in text
            assert picture.mime_type == "image/jpeg"
            from PIL import Image
            image = Image.open(io.BytesIO(base64.b64decode(picture.data)))
            assert image.size[0] == 1536
            assert image.getextrema() != ((0, 0),) * 3
        else:
            assert (await call("show_look", **look))["code"] \
                == "render_failed"
        assert "No earlier versions" in await use("history", project=LARGEST)
        assert state() == before and called == {
            tool.name for tool in tools} - WRITERS - {"show_compare", EXPORT}
        exported = await _result(call, await use(
            EXPORT, project=LARGEST, file="out/tour.qxw"))
        assert "Written: out/tour.qxw" in exported and "1 Show" in exported
        assert state() == before

        edited = await use(
            "song_edit", project=LARGEST, song="Demo", revision=revision,
            note="less", operations=[{"op": "clear_range",
                                      "part": "chorus1"}])
        assert "The state before is version 1." in edited
        revision = _revision(edited)
        assert content_hash(str(folder / LARGEST)).startswith(revision)
        assert "1  20" in await use("history", project=LARGEST)
        difference = await _result(call, await use(
            "show_compare", project=LARGEST, version=1, song="Demo"))
        assert "removed L1.B" in difference
        assert re.search(r"^chorus1: brightness 0\.\d+ -> 0", difference, re.M)
        revision = _revision(await use(
            "song_structure", project=LARGEST, song="New", create=True,
            revision=revision, parts=[{"name": "A", "bars": 8, "bpm": 120}],
            audio="audiofiles/a.wav", audio_offset_s=0))
        drafted = await _result(call, await use(
            "song_generate", project=LARGEST, song="New", revision=revision))
        assert "Lanes with new light" in drafted
        # The answer is about the project as the draft left it.
        revision = _revision(drafted)
        assert content_hash(str(folder / LARGEST)).startswith(revision)
        assert "Version 1 is back" in await use(
            "restore", project=LARGEST, version=1, revision=revision)
        assert called == {tool.name for tool in tools}
        return tools

    tools = _run(tmp_path, folder, talk)
    assert (folder / LARGEST).read_bytes() == original
    after = state()
    assert {**after, LARGEST: None} == {**before, LARGEST: None}
    for tool in tools:
        writes = tool.name in WRITERS
        assert tool.annotations.read_only_hint is not (
            writes or tool.name == EXPORT)
        assert bool(tool.annotations.destructive_hint) is writes
        assert tool.annotations.open_world_hint is False
        assert tool.description and len(tool.description) < 250
    # What the client is told about operations is what they are.
    schema = next(tool for tool in tools if tool.name == "song_edit"
                  ).input_schema["properties"]["operations"]["items"]["anyOf"]
    assert {one["properties"].pop("op")["const"]: (
        set(one["properties"]), set(one["required"]) - {"op"})
        for one in schema} == {
            name: ({*needed, *allowed}, set(needed))
            for name, (needed, allowed) in OPERATIONS.items()}
    assert all(what for one in schema for what in one["properties"].values())
    schema = next(tool for tool in tools if tool.name == "song_structure"
                  ).input_schema["properties"]["parts"]["items"]
    assert set(schema["properties"]) == set(PART_KEYS)
    # Every client pays for these in every conversation.
    assert sum(len(tool.model_dump_json(exclude_none=True))
               for tool in tools) < 19000
    # The network was watched in the children as well.
    assert len(_children(tmp_path)) >= 3


def test_descriptions_come_without_the_indentation_of_the_code():
    """Python strips it from docstrings only from 3.13 on."""
    from mcp_server.server import Server

    def tool():
        pass
    tool.__doc__ = "One line\n        and the next."
    server = Server("test")
    server.tool()(tool)
    found, = anyio.run(server.list_tools)
    assert found.description == "One line\nand the next."


def test_stdout_carries_only_the_protocol(tmp_path, folder):
    """Without the client of the SDK, which skips what it cannot read."""
    messages = [
        {"id": 1, "method": "initialize", "params": {
            "protocolVersion": "2025-06-18", "capabilities": {},
            "clientInfo": {"name": "test", "version": "1"}}},
        {"method": "notifications/initialized"},
        {"id": 2, "method": "tools/call", "params": {
            "name": "project_info", "arguments": {"project": LARGEST}}}]
    process = subprocess.Popen(
        [sys.executable, "-c", NOISY, "mcp", "--allow", str(folder)],
        cwd=ROOT, env={**os.environ, **_environment(tmp_path)},
        stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        stderr=subprocess.PIPE)
    try:
        for message in messages:
            process.stdin.write(json.dumps(
                {"jsonrpc": "2.0", **message}).encode() + b"\n")
            process.stdin.flush()
        lines = [process.stdout.readline() for _answer in range(2)]
        # And nothing held back comes out at the end.
        rest, errors = process.communicate(timeout=60)
    finally:
        process.kill()
    answers = [json.loads(line) for line in lines]
    assert [a["id"] for a in answers] == [1, 2]
    assert answers[0]["result"]["serverInfo"]["name"] == "lichtmaschine"
    assert "60 fixtures" in answers[1]["result"]["content"][0]["text"]
    assert rest == b""
    for noise in (b"from python", b"from a library in C", b"from a child"):
        assert b"NOISE " + noise in errors


def test_what_is_refused(tmp_path, folder):
    secret = tmp_path / "secret.lms"
    links = {}
    try:
        os.symlink(secret, folder / "link.lms")
        os.symlink(tmp_path, folder / "up")
        links = {"link.lms": "not_allowed", "up/secret.lms": "not_allowed"}
    except OSError:
        pass                            # Windows without the right to it
    (folder / "bad.lms").write_text("songs: {a: [}\n")
    # A fault nobody thought of, deep in the model.
    (folder / "odd.lms").write_text(
        "fixtures: []\ngroups: {}\nsongs:\n  A:\n    parts:\n"
        "    - {name: V, color: '#fff', signature: '4/4', bpm: 120,\n"
        "       num_bars: many, transition: instant}\n")

    async def talk(call, _client):
        said = []

        async def refused(code, tool="project_info", **arguments):
            error = await call(tool, **arguments)
            assert isinstance(error, dict), (arguments, error)
            assert error["code"] == code, error
            said.append(error)
            return error
        assert "link.lms" not in await call("project_info")
        for name, code in {
                **links, "../../secret.lms": "not_allowed",
                str(secret): "not_allowed", "nix.lms": "unknown_project",
                "bad.lms": "unreadable_project"}.items():
            await refused(code, project=name)
        error = await refused("unknown_song", "song_outline",
                              project=LARGEST, song="Dem")
        assert error["candidates"] == ["Demo"]
        error = await refused("unknown_argument", "song_outline",
                              project=LARGEST, song="Demo", part="chorus1")
        assert "parts" in error["candidates"]
        await refused("bad_argument", "song_outline", project=LARGEST)
        await refused("bad_argument", "vocabulary", kind="colours")
        await refused("bad_argument", "song_outline", project=LARGEST,
                      song="Demo", lanes=["L1"], detail=["L1.B1"])
        await refused("unknown_tool", "song_delete")
        odd = await call("project_info", project="odd.lms")
        assert isinstance(odd, dict)
        assert odd["code"] in ("internal_error", "unreadable_project")
        said.append(odd)
        # After all that it still answers.
        assert isinstance(await call("project_info", project=LARGEST), str)
        return json.dumps(said)

    said = _run(tmp_path, folder, talk).replace(str(secret), "")
    assert str(tmp_path) not in said and ROOT not in said
    assert "Traceback" not in said and "Error" not in said


def test_edit_stale_revision_and_undo(tmp_path, folder):
    path = folder / "club_band.lms"
    before = path.read_bytes()
    song = {"project": "club_band.lms", "song": "Demo"}
    batch = [
        {"op": "add_lane", "targets": ["Movers"], "name": "Hits",
         "ref": "hits"},
        {"op": "add_block", "lane": "hits",
         "start": {"part": "chorus1"}, "end": {"part": "chorus1", "bar": 3},
         "dimmer": {"effect_type": "pulse", "intensity": 200},
         "colour": {"red": 255}}]

    async def talk(call, _client):
        first = _revision(await call("song_outline", **song))

        async def edit(revision, operations, **more):
            return await call("song_edit", revision=revision,
                              operations=operations, **song, **more)
        dry = await edit(first, batch, dry_run=True)
        assert "Dry run" in dry and _revision(dry) == first
        assert path.read_bytes() == before
        done = await edit(first, batch)
        second = _revision(done)
        handle = re.search(r"hits = (L\d+)", done)[1]
        assert f"added {handle}.B1 chorus1 1.1-3.1: D1 pulse 200" in done
        # What it says is what is there.
        assert f"{handle}.B1 chorus1 1.1-3.1: D1 pulse 200" \
            in await call("song_outline", **song)
        # The same words, but for the format of the file, which only
        # writing changes.
        assert dry.split("\n")[2:] == [
            line for line in done.split("\n")[2:]
            if "in the older format" not in line]
        assert "Brightness of the rig" in done

        state = path.read_bytes()
        assert (await edit(first, batch))["code"] == "old_revision"
        # Faults name the operation, and the words there are.
        error = await edit(second, [
            {"op": "remove_lane", "lane": handle},
            {"op": "add_block", "lane": handle, "begin": 1, "end": 2}])
        assert error["code"] == "unknown_key"
        assert "Operation 2 (add_block)" in error["message"]
        assert "start" in error["candidates"]
        error = await edit(second, [{"op": "update_block", "block":
                                     f"{handle}.B1.D1",
                                     "set": {"effect_type": "pulze"}}])
        assert "pulse" in error["candidates"]
        assert (await edit(second, "all"))["code"] == "bad_argument"
        assert (await edit(second, ["x"]))["code"] == "bad_operation"
        assert path.read_bytes() == state

        # Some clients send a list as a text.
        third = _revision(await edit(second, json.dumps(
            [{"op": "remove_block", "block": f"{handle}.B1"}])))
        assert (await call("restore", project="club_band.lms", version=1,
                           revision=second))["code"] == "old_revision"
        back = await call("restore", project="club_band.lms", version=1,
                          revision=third)
        assert "Version 1 is back" in back and "removed lane" in back
        assert path.read_bytes() == before
        # And the undo can be undone.
        history = await call("history", project="club_band.lms")
        assert "\n3  20" in history and "restore version 1" in history
        assert "same as version" in await call(
            "restore", project="club_band.lms", version=1,
            revision=_revision(back))

        # A file that is damaged beyond recognition comes back, too.
        path.write_text("oh no")
        assert (await call("project_info", project="club_band.lms")
                )["code"] == "not_a_project"
        now = _revision(await call("history", project="club_band.lms"))
        await call("restore", project="club_band.lms", version=1,
                   revision=now)
        assert path.read_bytes() == before
    _run(tmp_path, folder, talk)


def test_a_project_that_is_open_in_the_app(tmp_path, folder, monkeypatch):
    for key, value in _environment(tmp_path).items():
        monkeypatch.setenv(key, value)
    from utils.app_identity import user_data_dir
    assert str(tmp_path) in user_data_dir()
    window = OpenMarker(os.path.join(user_data_dir(), "open_projects"))

    async def talk(call, _client):
        async def edit():
            text = await call("project_info", project="club_band.lms")
            return text, await call(
                "song_edit", project="club_band.lms", song="Demo",
                revision=_revision(text), operations=[
                    {"op": "add_lane", "targets": ["Movers"]}])
        window.show(str(folder / "club_band.lms"), True)
        info, answer = await edit()
        assert "unsaved changes" in info
        assert answer["code"] == "unsaved_in_app"
        window.show(str(folder / "club_band.lms"), False)
        info, answer = await edit()
        assert "everything is saved" in info
        assert "after loading it again" in answer
        window.close()
        info, answer = await edit()
        assert "pen in the app" not in info + answer
    try:
        _run(tmp_path, folder, talk)
    finally:
        window.close()


def test_long_work_is_a_job_that_can_be_cancelled(tmp_path, folder):
    look = {"project": LARGEST, "song": "Demo",
            "times": [n / 2 for n in range(24)]}

    async def talk(call, client):
        begun = await call("show_look", **look)
        assert "J1 show_look 'Demo': " in begun and "Ask the tool" in begun
        # Asked again it is the same one.
        assert "J1 " in await call("show_look", **look)
        await anyio.to_thread.run_sync(
            _until, lambda: _children(tmp_path))
        # Others go on meanwhile.
        assert "60 fixtures" in await call("project_info", project=LARGEST)
        assert "running for" in await call("job")
        assert await call("job", job="J1", cancel=True) \
            == begun.split("\n")[0] + "\nJ1 show_look 'Demo': cancelled"
        child, = _children(tmp_path)
        assert process_started(child) is None

        text = await call("show_analyze", project=LARGEST, song="Demo")
        assert "J2 " in text
        assert "changes a bar" in await _result(call, text)
        assert "changes a bar" in await call("job", job="J2")
        assert (await call("job", job="J9"))["code"] == "unknown_job"
        # Wrong questions are answered at once, not by a job.
        for tool, code, wrong in (
                ("show_analyze", "unknown_limit", {"limits": {"strobe": 1}}),
                ("show_analyze", "unknown_part", {"part": "chorus"}),
                ("show_analyze", "unknown_group", {"groups": ["Blinder"]}),
                ("show_look", "outside_song", {"times": [99]}),
                ("show_look", "bad_argument", {"camera": "Back"}),
                ("audio_analyze", "bad_argument", {}),
                ("show_compare", "unknown_version", {"version": 4})):
            assert (await call(tool, project=LARGEST, song="Demo", **wrong)
                    )["code"] == code
        assert "J3" not in await call("job")
    _run(tmp_path, folder, talk, HASTY)


def test_a_cancelled_call_ends_its_job(tmp_path, folder):
    """Nobody knows the name of that job."""
    async def talk(call, _client):
        async with anyio.create_task_group() as group:
            group.start_soon(lambda: call(
                "show_look", project=LARGEST, song="Demo",
                times=[n / 2 for n in range(24)]))
            await anyio.to_thread.run_sync(_until,
                                           lambda: _children(tmp_path))
            group.cancel_scope.cancel()
        while ": cancelled" not in await call("job"):
            await anyio.sleep(0.1)
        child, = _children(tmp_path)
        assert process_started(child) is None
    _run(tmp_path, folder, talk, HASTY.replace("WAIT_S = 0", "WAIT_S = 60"))


def _begin(tmp_path, folder):
    """A server that draws pictures, and its first child, which has begun
    to work and takes long."""
    process = subprocess.Popen(
        [sys.executable, "main.py", "mcp", "--allow", str(folder)],
        cwd=ROOT, env={**os.environ, **_environment(tmp_path),
                       "SLOW_CHILD": "1"},
        stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE)
    for message in [
            {"id": 1, "method": "initialize", "params": {
                "protocolVersion": "2025-06-18", "capabilities": {},
                "clientInfo": {"name": "test", "version": "1"}}},
            {"method": "notifications/initialized"},
            {"id": 2, "method": "tools/call", "params": {
                "name": "show_look", "arguments": {
                    "project": LARGEST, "song": "Demo",
                    "times": [n / 2 for n in range(24)]}}}]:
        process.stdin.write(json.dumps(
            {"jsonrpc": "2.0", **message}).encode() + b"\n")
    process.stdin.flush()
    _until(lambda: (tmp_path / "watch.log").exists()
           and _children(tmp_path))
    child = _children(tmp_path)[0]
    _until(lambda: str(child) in _noted(tmp_path, "reads"))
    return process, child


def test_the_client_goes_in_the_middle_of_the_work(tmp_path, folder):
    process, child = _begin(tmp_path, folder)
    try:
        begun = time.monotonic()
        _out, errors = process.communicate(timeout=30)      # closes stdin
        assert time.monotonic() - begun < 10
    finally:
        process.kill()
    assert process.returncode == 0, errors
    assert b"Traceback" not in errors
    assert process_started(child) is None


def test_the_server_is_killed_in_the_middle_of_the_work(tmp_path, folder):
    process, child = _begin(tmp_path, folder)
    process.send_signal(getattr(signal, "SIGKILL", signal.SIGTERM))
    process.communicate()
    # Not only when it is done: it looks after the server.
    _until(lambda: process_started(child) is None, 3)


@pytest.mark.skipif(sys.platform == "win32", reason="signals")
@pytest.mark.parametrize("number", [signal.SIGINT, signal.SIGTERM])
def test_the_server_is_told_to_end(tmp_path, folder, number):
    """With stdin still open, as when somebody presses Ctrl+C."""
    process, child = _begin(tmp_path, folder)
    try:
        process.send_signal(number)
        assert process.wait(10) == 0
        assert process_started(child) is None
    finally:
        process.kill()
        process.communicate()


def test_what_the_export_writes_beside_stays_in_the_folder(
        tmp_path, folder):
    outside = tmp_path / "outside"
    outside.mkdir()
    try:
        os.symlink(outside, folder / "gdtf_companion_fixtures")
    except OSError:
        pytest.skip("no right to make links here")

    async def talk(call, _client):
        return await call("project_export", project="club_band.lms")
    assert _run(tmp_path, folder, talk)["code"] == "not_allowed"
    assert not (folder / "club_band.qxw").exists()


def test_the_check_tells_what_loading_repaired(tmp_path, folder):
    path = folder / "club_band.lms"
    text = path.read_text(encoding="utf-8")
    broken, count = re.subn(r"bpm: [\d.]+", "bpm: 0", text, count=1)
    assert count
    path.write_text(broken + "\nstage_layers:\n- {name: Top, glow: 1}\n",
                    encoding="utf-8")

    async def talk(call, _client):
        first = await call("project_check", project="club_band.lms")
        return first, await call("project_check", project="club_band.lms")
    first, again = _run(tmp_path, folder, talk)
    assert "has the tempo 0; 120 BPM is used instead" in first
    assert "glow" in first
    assert again == first               # kept with the loaded project
    assert "bpm: 0" in path.read_text(encoding="utf-8")


def test_calls_at_the_same_time_and_a_changed_file(tmp_path, folder):
    names = [name for name in os.listdir(folder) if name.endswith(".lms")]

    async def talk(call, _client):
        got = {}

        async def one(name, turn):
            got[name, turn] = await call("project_check", project=name)
        async with anyio.create_task_group() as group:
            for turn in range(4):
                for name in names:
                    group.start_soon(one, name, turn)
        for name in names:
            assert len({got[name, turn] for turn in range(4)}) == 1
            assert _revision(got[name, 0]) \
                == content_hash(str(folder / name))[:12]
        path = folder / names[0]
        path.write_bytes(path.read_bytes() + b"\n# saved by the app\n")
        assert _revision(await call("project_info", project=names[0])) \
            == content_hash(str(path))[:12]
    _run(tmp_path, folder, talk)


def test_without_a_folder_only_the_demos(tmp_path):
    async def talk(call, _client):
        names = (await call("project_info")).splitlines()[1:]
        error = await call("project_info", project=os.path.join(
            ROOT, "tests", "fixtures", "legacy_band_midsize.yaml"))
        demo = {"project": "shows/club_band.lms", "song": "Demo"}
        revision = _revision(await call("song_outline", **demo))
        demo.update(revision=revision,
                    operations=[{"op": "remove_lane", "lane": "L1"}])
        assert "Dry run" in await call("song_edit", dry_run=True, **demo)
        assert (await call("song_edit", **demo))["code"] == "read_only"
        return names, error["code"]
    before = content_hash(os.path.join(SHOWS, "club_band.lms"))
    names, code = _run(tmp_path, None, talk)
    assert content_hash(os.path.join(SHOWS, "club_band.lms")) == before
    assert "shows/club_band.lms" in names
    assert code == "not_allowed"


def _song(path):
    """24 s of music after 1.5 s of click: quiet, loud, quiet."""
    np = pytest.importorskip("numpy")
    rate = 22050
    t = np.arange(int(25.5 * rate)) / rate - 1.5
    level = np.where(t < 0, 0.05, np.where((t >= 8) & (t < 16), 0.8, 0.1))
    sound = level * np.sign(np.sin(2 * np.pi * 220 * t)) * np.exp(
        -(t % 0.5) * 6)
    with wave.open(str(path), "wb") as file:
        file.setparams((1, 2, rate, 0, "NONE", ""))
        file.writeframes((sound * 30000).astype("<i2").tobytes())


CSV = """showpart,signature,bpm,num_bars,transition,color
Verse,4/4,120,4,instant,#2e6fb0
Chorus,4/4,120,4,instant,#c0522a
Verse,4/4,120,4,instant,#2e6fb0
"""


def _build(tmp_path, folder):
    """Rig, csv and audio become a show, with nothing but the tools."""
    rig = {"project": "tour.lms"}
    song = {**rig, "song": "Opener"}

    async def talk(call, _client):
        async def error(code, tool, **arguments):
            said = await call(tool, **arguments)
            assert isinstance(said, dict) and said["code"] == code, said
            return said
        revision = _revision(await call("project_info", **rig))
        new = {**song, "csv": "in/opener.csv", "audio": "in/opener.wav",
               "revision": revision}
        assert "create" in (await error(
            "unknown_song", "song_structure", **new))["message"]
        assert "click" in (await error(
            "missing_key", "song_structure", create=True, **new))["message"]
        dry = await call("song_structure", create=True, dry_run=True,
                         audio_offset_s=1.5, **new)
        assert "Dry run" in dry and _revision(dry) == revision
        assert not (folder / "audiofiles").exists()
        made = await call("song_structure", create=True, audio_offset_s=1.5,
                          **new)
        assert "Verse#1: 4 bars 4/4, 120 BPM, 1.50 to 9.50 s" in made
        assert "the parts last 25.50 s, the audio file 25.50 s" in made
        assert "No new problems" in made
        revision = _revision(made)

        await error("old_revision", "song_generate", **song,
                    revision=new["revision"])
        parts = ["Verse#1", "Chorus", "Verse#2"]
        draft = await _result(call, await call(
            "song_generate", **song, revision=revision, parts=parts))
        assert "New marks in the project" in draft and "Crowd at" in draft
        assert "energy" in draft and "No new problems" in draft
        assert "What show_analyze finds there:" in draft
        assert "late_heads" not in draft
        revision = _revision(draft)
        await _refused_job(call, "would_replace", "song_generate", **song,
                           revision=revision, parts=["Chorus"])

        # On with it by hand, then the last chorus gets longer.
        outline = await call("song_outline", **song)
        assert "Auto - Movers" in outline
        edited = await call("song_edit", **song, revision=revision,
                            operations=[{"op": "copy_part", "from":
                                         "Verse#1", "to": "Verse#2",
                                         "replace": True}])
        revision = _revision(edited)
        longer = {**song, "revision": revision, "audio_offset_s": 0,
                  "parts": [{"name": "Lead-in"}, {"name": "Verse"},
                            {"name": "Chorus", "bars": 6},
                            {"name": "Verse"}]}
        await error("blocks_need_a_decision", "song_structure", **longer)
        text = await call("song_structure", **longer, blocks="follow",
                          dry_run=True)
        assert "moved with their parts" in text

        check = await call("project_check", **rig)
        assert "0 errors, 1 warnings" in check or "0 errors, 0" in check, \
            check
        light = await _result(call, await call(
            "show_analyze", **song, audio_offset_s=0))
        assert "Light against the energy" in light
        exported = await _result(call, await call("project_export", **rig))
        assert "Written: tour.qxw" in exported
        assert "'Opener' (" in exported and "errors" not in exported
        await error("file_exists", "project_export", **rig)
        for name, code in (("../x.qxw", "not_allowed"),
                           ("x.lms", "wrong_file"),
                           ("no/x.qxw", "no_folder")):
            await error(code, "project_export", file=name, **rig)
        for wrong, code in (({"csv": "in/openr.csv"}, "unknown_csv"),
                            ({"csv": "in/opener.wav"}, "wrong_file"),
                            ({"csv": str(tmp_path / "secret.lms")},
                             "not_allowed"),
                            ({"audio": "../secret.lms"}, "not_allowed"),
                            ({"audio": "in/opener.csv"}, "wrong_file")):
            await error(code, "song_structure", **rig, song="B", create=True,
                        revision=revision, audio_offset_s=0, **wrong)
        said = made + draft + exported + check
        assert str(tmp_path) not in said and ROOT not in said
        return len(re.findall(r"^  \w.*->", draft, re.M))
    assert _run(tmp_path, folder, talk) == 3
    return (folder / "tour.lms").read_bytes(), folder / "tour.qxw"


async def _refused_job(call, code, tool, **arguments):
    """A job that ends with an error, however long it takes."""
    said = await _result(call, await call(tool, **arguments))
    assert isinstance(said, dict) and said["code"] == code, said


def test_rig_csv_and_audio_become_a_show(tmp_path):
    """Twice: the same steps give the same files, although every process
    orders its sets anew."""
    pytest.importorskip("librosa")
    made = []
    for turn in "ab":
        place = tmp_path / turn
        folder = place / "user"
        (folder / "in").mkdir(parents=True)
        shutil.copy(os.path.join(ROOT, "demos", "rigs", "club_band.lms"),
                    folder / "tour.lms")
        shutil.copy(folder / "tour.lms", place / "secret.lms")
        (folder / "in" / "opener.csv").write_text(CSV)
        _song(folder / "in" / "opener.wav")
        project, workspace = _build(place, folder)
        made.append(project)
        # What QLC+ gets is what the program itself exports.
        own = place / "own.qxw"
        subprocess.run([sys.executable, "main.py", "export", str(
            folder / "tour.lms"), "--out", str(own)], cwd=ROOT, check=True,
            capture_output=True, timeout=100)
        assert workspace.read_bytes() == own.read_bytes()
        assert os.listdir(folder / "audiofiles") == ["opener.wav"]
        config = Configuration.load(str(folder / "tour.lms"))
        assert config.setlist.entries[-1].song == "Opener"
    assert made[0] == made[1]


def test_a_draft_can_be_cancelled(tmp_path, folder):
    """Nothing is written then."""
    pytest.importorskip("librosa")
    _with_music(folder / LARGEST)
    before = (folder / LARGEST).read_bytes()

    async def talk(call, _client):
        revision = _revision(await call("project_info", project=LARGEST))
        assert "J1 " in await call("song_generate", project=LARGEST,
                                   song="Demo", revision=revision,
                                   replace=True)
        await anyio.to_thread.run_sync(_until, lambda: _children(
            tmp_path, "authoring."))
        assert "cancelled" in await call("job", job="J1", cancel=True)
        child, = _children(tmp_path, "authoring.")
        assert process_started(child) is None
    _run(tmp_path, folder, talk, HASTY)
    assert (folder / LARGEST).read_bytes() == before
