"""The MCP server as a client gets it: the real process, over stdio
(docs/mcp-plan.md, stage 2)."""

import json
import os
import re
import shutil
import subprocess
import sys

import pytest

pytest.importorskip("mcp")
import anyio  # noqa: E402
from mcp import Client, StdioServerParameters  # noqa: E402
from mcp.client.stdio import stdio_client  # noqa: E402

from mcp_server.answers import LIMIT  # noqa: E402
from utils.project_file import content_hash  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))
SHOWS = os.path.join(ROOT, "demos", "shows")
LARGEST = "festival_mainstage.lms"

#: Runs main.py in a process that notes every use of the network, and in
#: which loading a project prints in every way there is.
WATCHED = r"""
import os, runpy, sys
log = open(os.environ["WATCH_LOG"], "a", buffering=1)
def watch(event, arguments):
    if event in ("socket.connect", "socket.bind", "socket.sendto",
                 "socket.sendmsg", "socket.getaddrinfo",
                 "socket.gethostbyname", "socket.gethostbyaddr"):
        log.write(f"{event} {arguments!r}\n")
sys.addaudithook(watch)
log.write("watching\n")
import config.models as models
load = models.Configuration.load.__func__
def noisy(cls, path):
    print("NOISE from python")
    os.write(1, b"NOISE from a library in C\n")
    os.system("echo NOISE from a child")
    os.environ.pop("PYGAME_HIDE_SUPPORT_PROMPT", None)
    import pygame
    log.write("loaded\n")
    return load(cls, path)
models.Configuration.load = classmethod(noisy)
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


def _environment(tmp_path):
    """The settings of whoever runs the tests stay out of it."""
    return {"XDG_CONFIG_HOME": str(tmp_path / "config"),
            "XDG_DATA_HOME": str(tmp_path / "data"),
            "WATCH_LOG": str(tmp_path / "watch.log"),
            "PYTHONPATH": ROOT}


def _run(tmp_path, folder, talk, watched=False):
    """``talk(call, client)`` with the server; what it returns."""
    start = ["-c", WATCHED] if watched else ["main.py"]
    parameters = StdioServerParameters(
        command=sys.executable, cwd=ROOT, env=_environment(tmp_path),
        args=[*start, "mcp"] + (["--allow", str(folder)] if folder else []))

    async def main(errors):
        async with Client(stdio_client(parameters, errlog=errors),
                          read_timeout_seconds=90) as client:
            async def call(tool, **arguments):
                result = await client.call_tool(tool, arguments)
                assert len(result.content) == 1
                text = result.content[0].text
                assert len(text) < LIMIT + 300, tool
                return json.loads(text) if result.is_error else text
            return await talk(call, client)
    # pytest replaces sys.stderr by something without a descriptor.
    with open(tmp_path / "stderr.txt", "w", encoding="utf-8") as errors:
        return anyio.run(main, errors)


def test_every_tool_reads_and_nothing_else_happens(tmp_path, folder):
    """All tools on the largest demo: sizes, revision, no packet to anybody,
    no file changed. A new tool has to be called here as well."""
    before = {f.name: (content_hash(str(f)), f.stat().st_mtime_ns)
              for f in folder.iterdir() if f.is_file()}
    revision = before[LARGEST][0]

    async def talk(call, client):
        tools = (await client.list_tools()).tools
        called = set()

        async def read(tool, **arguments):
            called.add(tool)
            text = await call(tool, **arguments)
            assert isinstance(text, str), text
            if "project" in arguments:
                assert text.startswith(f"project {arguments['project']}, "
                                       f"revision {revision}\n")
            return text
        assert LARGEST in await read("project_info")
        assert "'Demo': 23.8 s" in await read("project_info", project=LARGEST)
        rig = await read("rig_info", project=LARGEST)
        assert "grid 5 rows x 20 columns" in rig and "Planes" in rig
        assert "cut:" not in rig
        outline = await read("song_outline", project=LARGEST, song="Demo")
        assert "prechorus1" in outline and "L9.B" in outline
        assert "cut:" not in outline
        assert "0 errors" in await read("project_check", project=LARGEST)
        for kind in (None, "effects", "shapes", "looks", "fields", "riffs"):
            assert "cut:" not in await read(
                "vocabulary", **({"kind": kind} if kind else {}))
        # All fields of all blocks are too much for one answer.
        handles = re.findall(r"^  (L\d+\.B\d+) ", outline, re.M)
        seen, line = set(), 1
        while line:
            text = await read("song_outline", project=LARGEST, song="Demo",
                              detail=handles, from_line=line)
            seen.update(re.findall(r'^\{"handle": "(L\d+\.B\d+)"', text, re.M))
            more = re.search(r"from_line=(\d+)", text)
            line = int(more[1]) if more else None
        assert len(handles) > 50 and seen == set(handles)
        assert called == {tool.name for tool in tools}
        return tools

    tools = _run(tmp_path, folder, talk, watched=True)
    for tool in tools:
        assert tool.annotations.read_only_hint is True
        assert tool.annotations.open_world_hint is False
        assert tool.description and len(tool.description) < 250
    # Every client pays for these in every conversation.
    assert sum(len(tool.model_dump_json(exclude_none=True))
               for tool in tools) < 5000

    log = (tmp_path / "watch.log").read_text().splitlines()
    assert log[0] == "watching" and "loaded" in log
    # asyncio on Windows talks to itself over 127.0.0.1.
    assert [line for line in log[1:] if line != "loaded"
            and "127.0.0.1" not in line and "'::1'" not in line] == []
    assert before == {f.name: (content_hash(str(f)), f.stat().st_mtime_ns)
                      for f in folder.iterdir() if f.is_file()}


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
        [sys.executable, "-c", WATCHED, "mcp", "--allow", str(folder)],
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
        await refused("unknown_tool", "song_edit")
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
            assert content_hash(str(folder / name)) in got[name, 0]
        path = folder / names[0]
        path.write_bytes(path.read_bytes() + b"\n# saved by the app\n")
        assert content_hash(str(path)) \
            in await call("project_info", project=names[0])
    _run(tmp_path, folder, talk)


def test_without_a_folder_only_the_demos(tmp_path):
    async def talk(call, _client):
        names = (await call("project_info")).splitlines()[1:]
        error = await call("project_info", project=os.path.join(
            ROOT, "tests", "fixtures", "legacy_band_midsize.yaml"))
        return names, error["code"]
    names, code = _run(tmp_path, None, talk)
    assert "shows/club_band.lms" in names
    assert code == "not_allowed"
