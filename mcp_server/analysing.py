"""The tools that look at light and music. All of it can take long, so it
runs as a job (jobs.py)."""

import math
from dataclasses import asdict, fields, replace
from typing import Annotated, Any, Dict, List, Literal, Optional

import anyio
from mcp.server.mcpserver import Image
from pydantic import Field, WithJsonSchema

from analysis.cache import Cache
from analysis.compare import compare_light, light_text
from analysis.measures import Limits, analyze, as_text
from analysis.music import (BAR, PART, against_music, against_text,
                            analyze_music, music_text)
from analysis.sampler import clock_of
from analysis.stills import MAX_PICTURES, contact_sheet
from authoring.difference import compare_projects, compare_songs
from authoring.errors import AuthoringError, unknown
from authoring.outline import find_song
from mcp_server.answers import LIMIT, answer
from mcp_server.jobs import Result
from mcp_server.schemas import (READS, TIME, TIME_TEXT, FromLine,
                                ProjectName)
from utils.render.camera_presets import CAMERA_PRESETS

#: How long the first call waits for a result, and one that asks for it.
WAIT_S, ASK_WAIT_S = 5.0, 20.0

Part = Annotated[Optional[str], Field(description="only this part")]
Offset = Field(description="second of the audio file at which the song "
               "starts; 0 is what the app plays")


def register(server, projects) -> None:
    jobs, store, cache = server.jobs, projects.store, Cache()

    def tool(function):
        server.tool(annotations=READS, structured_output=False)(function)

    async def run(project, title, asked, prepare, from_line):
        """``prepare`` gets the opened project, says what is wrong with the
        question at once, and returns the work."""
        def start():
            with projects.open(project) as opened:
                heading = projects.heading(opened.path, opened.revision)
                started.append(jobs.start(
                    (opened.path, opened.revision, title, asked), title,
                    heading, prepare(opened)))
        started = []
        try:
            await anyio.to_thread.run_sync(start)
            (job, _new), = started
            await _wait(job, WAIT_S)
        except anyio.get_cancelled_exc_class():
            for job, new in started:
                if new:             # nobody knows its name
                    job.cancel()
            raise
        return _answer(job, from_line)

    @tool
    async def show_analyze(
            project: ProjectName, song: str, part: Part = None,
            groups: Annotated[Optional[List[str]], Field(
                description="only these groups")] = None,
            audio_offset_s: Annotated[Optional[float], Field(
                description="also compare with the music: second of the "
                "audio file at which the song starts, 0 in the app")] = None,
            limits: Annotated[Optional[Dict[str, float]], Field(
                description="what counts as striking; default "
                + ", ".join(f"{f.name} {f.default:g}"
                            for f in fields(Limits)))] = None,
            from_line: FromLine = 1) -> Any:
        """Measure the light: brightness, colours, changes per part and
        group; finds dark gaps, unused groups, strobe, heads that are too
        slow, parts that repeat."""
        def prepare(opened):
            config = opened.config
            clock = clock_of(find_song(config, song))
            start, end = clock.bounds(part) if part else (0.0, None)
            for name in groups or ():
                if name not in config.groups:
                    raise unknown("group", name, config.groups)
            _finite(audio_offset_s)
            limit = _limits(limits)

            def work(job):
                job.step("light")
                report = analyze(config, song, start, end, groups or None,
                                 limit, cache, job.progress)
                text = as_text(report)
                if not (part or groups) and len(text) > LIMIT * 0.9:
                    text = as_text(report, groups=False) + "\n(ask for a " \
                        "part or for groups to see each group)"
                if audio_offset_s is not None:
                    job.step("music")
                    music = analyze_music(config, song, audio_offset_s, PART,
                                          cache, job.cancelled)
                    text += "\n" + against_text(against_music(report, music))
                return Result(text)
            return work
        return await run(project, f"show_analyze '{song}'", repr(
            (part, groups, audio_offset_s, limits)), prepare, from_line)

    @tool
    async def audio_analyze(
            project: ProjectName, song: str,
            audio_offset_s: Annotated[float, Offset],
            by: Annotated[Literal[PART, BAR], Field(
                description="a line for each")] = PART,
            from_line: FromLine = 1) -> Any:
        """Measure the audio file of a song: energy, brightness, onsets and
        likelihood of vocals. The file stays on this computer."""
        def prepare(opened):
            find_song(opened.config, song)
            _finite(audio_offset_s)

            def work(job):
                job.step("music")
                return Result(music_text(analyze_music(
                    opened.config, song, audio_offset_s, by, cache,
                    job.cancelled)))
            return work
        return await run(project, f"audio_analyze '{song}'",
                         repr((audio_offset_s, by)), prepare, from_line)

    @tool
    async def show_compare(
            project: ProjectName,
            version: Annotated[int, Field(
                description="earlier version, from history")],
            to_version: Annotated[Optional[int], Field(
                description="leave out for the project as it is now")] = None,
            song: Annotated[Optional[str], Field(
                description="with it, the light is compared too")] = None,
            from_line: FromLine = 1) -> Any:
        """What differs between two versions of a project, in blocks and in
        the measures of show_analyze."""
        def prepare(opened):
            old = store.load_version(opened.path, version)
            new = opened.config if to_version is None \
                else store.load_version(opened.path, to_version)
            if song is None:
                return lambda job: Result("\n".join(
                    compare_projects(old, new, shown=None))
                    or "The versions are the same")
            find_song(new, song)
            find_song(old, song)

            def work(job):
                blocks = compare_songs(old.songs[song], new.songs[song],
                                       shown=None)
                out = ["Blocks:"] + (blocks or ["no difference"])
                reports = []
                try:
                    for config, which in ((old, "old light"),
                                          (new, "new light")):
                        job.step(which)
                        reports.append(analyze(config, song, cache=cache,
                                               progress=job.progress))
                    out += ["Light, old -> new:",
                            light_text(compare_light(*reports))]
                except AuthoringError as error:
                    if job.cancelled():
                        raise
                    out.append(f"The {which} cannot be measured: {error}")
                return Result("\n".join(out))
            return work
        return await run(project, "show_compare"
                         + (f" '{song}'" if song is not None else ""),
                         repr((version, to_version)), prepare, from_line)

    @tool
    async def show_look(
            project: ProjectName, song: str,
            times: Annotated[Optional[List[Any]], Field(
                description=f"up to {MAX_PICTURES}; leave out for the "
                f"brightest moment of each part. {TIME_TEXT}"),
                WithJsonSchema({"type": "array", "items": TIME})] = None,
            camera: Literal[tuple(CAMERA_PRESETS)] = "Front") -> Any:
        """Pictures of the 3D view on one sheet, from the project as saved.
        They show neither movement nor strobe, use show_analyze for that."""
        def prepare(opened):
            clock = clock_of(find_song(opened.config, song))
            for time in times or ():
                clock.seconds(time)

            def work(job):
                job.step("pictures")
                sheet = contact_sheet(
                    opened.path, song, times, camera,
                    revision=opened.revision, cancelled=job.cancelled)
                return Result(_captions(sheet, camera), sheet["picture"])
            return work
        return await run(project, f"show_look '{song}'",
                         repr((times, camera)), prepare, 1)

    @tool
    async def job(job: Annotated[Optional[str], Field(
                      description="its name, such as J1; leave out for a "
                      "list")] = None,
                  cancel: bool = False, from_line: FromLine = 1) -> Any:
        """Result or state of long work that another tool has begun. Waits up
        to 20 s for the result."""
        if job is None:
            return answer("\n".join(
                f"{one.name} {one.title} in {one.project.name}: "
                f"{one.state()}" for one in jobs.all()) or "No jobs yet",
                from_line=from_line)
        found = jobs.get(job)
        if cancel:
            found.cancel()
        await _wait(found, ASK_WAIT_S)
        return _answer(found, from_line)


async def _wait(job, seconds: float) -> None:
    # Not in a thread: that could not be interrupted when the client goes.
    with anyio.move_on_after(seconds):
        while not job.ended:
            await anyio.sleep(0.05)


def _answer(job, from_line: int):
    if not job.ended or job.was_cancelled:
        return answer(f"{job.name} {job.title}: {job.state()}" + (
            "" if job.ended else f". Ask the tool job for {job.name}, or go "
            f"on with something else"), job.project)
    if job.error:
        raise job.error
    text = answer(job.result.text, job.project, from_line, "ask for less")
    if job.result.picture is None:
        return text
    return [text, Image(data=job.result.picture, format="jpeg")]


def _limits(given: Optional[Dict[str, float]]) -> Limits:
    known = asdict(Limits())
    for name, value in (given or {}).items():
        if name not in known:
            raise unknown("limit", name, known, every=True)
        if not 0 < value < math.inf:
            raise AuthoringError("out_of_range", f"{name} is a number above "
                                 f"0")
    return replace(Limits(), **(given or {}))


def _finite(seconds: Optional[float]) -> None:
    if seconds is not None and not math.isfinite(seconds):
        raise AuthoringError("bad_value", "audio_offset_s is a number of "
                             "seconds")


def _captions(sheet: dict, camera: str) -> str:
    out = [f"Camera {camera}. Row by row, from the left:"]
    out += [f"{number}. {picture['at']} ({picture['seconds']:g} s)"
            for number, picture in enumerate(sheet["pictures"], 1)]
    if sheet["parts_left_out"]:
        out.append(f"({sheet['parts_left_out']} more parts are not shown, "
                   f"name times in them)")
    return "\n".join(out)
