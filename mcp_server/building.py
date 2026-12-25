"""The tools that make a song and a file for QLC+ out of a rig: parts and
audio, a first draft, the export."""

import os
from typing import Annotated, Any, List, Literal, Optional

from pydantic import Field, WithJsonSchema

from analysis.cache import Cache, key_of
from authoring.check import ERROR, check_project, check_song
from analysis.measures import analyze, finding_text
from authoring.errors import AuthoringError
from authoring.export import (COMPANIONS, EXTENSION, QLC_VERSIONS,
                              export_project, refuse_existing)
from authoring.generate import add_draft, check_request, make_draft
from authoring.song_time import SongClock
from authoring.structure import (AUDIO_FILES, FOLLOW, LEAD_IN, STAY,
                                 song_structure as set_structure)
from mcp_server.answers import answer
from mcp_server.editing import DryRun, Note, Revision, open_in_app
from mcp_server.jobs import Result
from mcp_server.long_work import long_work
from mcp_server.schemas import CREATES, WRITES, ProjectName

_TEXT = {"type": "string"}
#: Only for the client, see Operations in editing.py.
Parts = Annotated[Optional[list], WithJsonSchema({
    "type": "array", "items": {
        "type": "object", "additionalProperties": False, "properties": {
            "name": _TEXT, "bars": {"type": "integer"},
            "bpm": {"type": "number"},
            "signature": {**_TEXT, "description": "4/4"},
            "transition": {"enum": ["instant", "gradual"], "description":
                           "gradual: the tempo glides from the part before"},
            "colour": {**_TEXT, "description": "#rrggbb, for the user"},
            "was": {**_TEXT, "description": "the old part, as Chorus#2, if "
                    "its name or number changes"}}}}), Field(
        description="all parts in order; what is left out is as before, else "
        "as in the previous part")]


def register(server, projects) -> None:
    store, drafts = projects.store, Cache()

    @server.tool(annotations=WRITES, structured_output=False)
    def song_structure(
            project: ProjectName, song: str, revision: Revision,
            create: Annotated[bool, Field(
                description="a new song")] = False,
            parts: Parts = None,
            csv: Annotated[Optional[str], Field(
                description="instead of parts: structure CSV")] = None,
            audio: Annotated[Optional[str], Field(
                description="audio file, is copied to the project")] = None,
            audio_offset_s: Annotated[Optional[float], Field(
                description="needed with new audio: second of the file at "
                f"which the first part starts. Above 0 a part '{LEAD_IN}' is put "
                "before it")] = None,
            blocks: Annotated[Optional[Literal[FOLLOW, STAY]], Field(
                description="effect blocks that are there: follow their "
                "parts, or stay at their seconds")] = None,
            delete_blocks: Annotated[bool, Field(
                description="follow may delete blocks whose part or bars are "
                "gone")] = False,
            dry_run: DryRun = False, note: Note = "") -> str:
        """Create a song, set its parts (names, bars, tempo) or attach its
        audio. Files are named as projects are."""
        path = projects.locate(project, writing=not dry_run)
        csv_path = None if csv is None \
            else projects.locate_file(csv, "csv", (".csv",))
        audio_path = None if audio is None \
            else projects.locate_file(audio, "audio file", AUDIO_FILES)
        if audio is not None:
            projects.refuse_folder_outside(
                os.path.join(os.path.dirname(path), "audiofiles"))
        done = set_structure(
            store, path, revision, song, create, parts, csv_path, audio_path,
            audio_offset_s, blocks, delete_blocks, dry_run, note)
        out = [_begin(done, dry_run, "The song is like this already")]
        out += [f"  {line}" for line in done.parts]
        return answer("\n".join(out + _end(done))
                      + open_in_app(store, path, done.written),
                      projects.heading(path, done.revision), None,
                      "read the song")

    @server.tool(annotations=WRITES, structured_output=False)
    async def song_generate(
            project: ProjectName, song: str, revision: Revision,
            parts: Annotated[Optional[List[str]], Field(
                description="only these parts, as Chorus#2")] = None,
            groups: Annotated[Optional[List[str]], Field(
                description="only these groups")] = None,
            replace: Annotated[bool, Field(
                description="delete what lights them there now")] = False,
            colours: Annotated[Optional[List[str]], Field(
                description="1 to 3 as #rrggbb; else from the music")] = None,
            dry_run: DryRun = False, note: Note = "") -> Any:
        """A first draft of the light from the audio of the song, with its
        reasons, to go on with in song_edit. Same input, same draft."""
        path = projects.locate(project, writing=not dry_run)

        def prepare(opened):
            store.refuse_early(path, revision, opened.revision, dry_run)
            check_request(opened.config, song, parts, groups, colours)
            projects.refuse_audio_outside(opened.config, song)
            audio_key = _audio_key(opened.config, song)

            def work(job):
                job.step("listening")
                draft = drafts.get(
                    key_of("draft", path, opened.revision, song, colours,
                           audio_key),
                    lambda: make_draft(path, opened.revision, song, colours,
                                       job.cancelled))
                job.step("writing")
                done = add_draft(store, path, opened.revision, song, draft,
                                 parts, groups, replace, dry_run, note)
                return Result(_drafted(done, dry_run)
                              + _seen(done, song, parts, job) + open_in_app(
                    store, path, done.written),
                    project=projects.heading(path, done.revision))
            return work
        return await long_work(
            server, projects, project, f"song_generate '{song}'",
            repr((parts, groups, replace, colours, dry_run, note)), prepare)

    @server.tool(annotations=CREATES, structured_output=False)
    async def project_export(
            project: ProjectName,
            file: Annotated[Optional[str], Field(
                description=f"new {EXTENSION} file; else beside the project "
                "with its name")] = None,
            qlc_version: Literal[QLC_VERSIONS] = QLC_VERSIONS[0]) -> Any:
        """Export all songs to a workspace for QLC+. Never overwrites a
        file."""
        def prepare(opened):
            out = projects.new_file(file, opened.path, EXTENSION)
            refuse_existing(out)
            projects.refuse_folder_outside(
                os.path.join(os.path.dirname(out), COMPANIONS))

            def work(job):
                job.step("export")
                done = export_project(opened.path, opened.revision, out,
                                      qlc_version, job.cancelled)
                return Result("\n".join(
                    _exported(done, projects, out, qlc_version)
                    + _errors(opened.config)))
            return work
        return await long_work(server, projects, project, "project_export",
                               repr((file, qlc_version)), prepare)


def _begin(done, dry_run: bool, nothing: str) -> str:
    if done.written:
        return f"Written. The state before is version {done.version}. The " \
            f"parts now:"
    return "Dry run, nothing is written. The parts would be:" if dry_run \
        else f"{nothing}, nothing is written. The parts:"


def _end(done) -> List[str]:
    out = [f"Note: {note}" for note in done.notes]
    if done.new_problems:
        return out + ["New problems:"] + [f"  {problem}" for problem
                                          in done.new_problems]
    return out + ["No new problems"]


def _drafted(done, dry_run: bool) -> str:
    if done.written:
        out = [f"Written. The state before is version {done.version}. Lanes "
               f"with new light:"]
    elif done.lanes:
        out = ["Dry run, nothing is written. Lanes that would get light:"]
    else:
        out = ["Nothing is written"]
    out += [f"  {lane}" for lane in done.lanes]
    if done.marks:
        out.append("New marks in the project, the heads aim at them: "
                   + "; ".join(done.marks))
    out.append("The music and what came of it:")
    out += [f"  {reason}" for reason in done.reasons]
    return "\n".join(out + _end(done))


def _seen(done, song: str, parts, job) -> str:
    """What the analysis finds in the draft, which autogen does not look
    at. The light is saved by now, so a cancelled look is only left out."""
    if not done.lanes:
        return ""
    job.step("light")
    clock = SongClock(done.config.songs[song])
    spans = [clock.bounds(label) for label in parts or clock.labels]
    try:
        found = analyze(done.config, song, min(low for low, _ in spans),
                        max(high for _, high in spans),
                        progress=job.progress)["findings"]
    except AuthoringError:
        return "\nThe light was not analysed, use show_analyze"
    return "\nWhat show_analyze finds there:" + "".join(
        f"\n  {finding_text(one)}" for one in found) if found else ""


def _exported(done, projects, out: str, qlc_version: str) -> List[str]:
    return [f"Written: {projects.name_of(out)}, {done.size} bytes, "
            f"for QLC+ {qlc_version}", *done.counts,
            *(f"also written: {name}" for name in done.companions),
            *(f"Warning: {projects.without_folders(line)}"
              for line in done.warnings or ()),
            *([] if done.warnings else ["No warnings"])]


def _errors(config) -> List[str]:
    """What is exported all the same, but is not what somebody meant."""
    found = check_project(config)
    for name in config.songs:
        found += check_song(config, name)
    errors = sum(problem.level == ERROR for problem in found)
    return [f"project_check finds {errors} errors in the project"] \
        if errors else []


def _audio_key(config, song: str) -> str:
    from analysis.music import audio_path
    from utils.project_file import content_hash
    return content_hash(audio_path(config, config.songs[song]))
