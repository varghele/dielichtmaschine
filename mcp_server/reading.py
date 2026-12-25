"""The tools that only read: project, rig, vocabulary, outline, check."""

import json
from typing import Annotated, List, Literal, Optional

from pydantic import Field

from authoring.check import ERROR, check_project, check_song
from authoring.errors import AuthoringError
from authoring.handles import lanes_of
from authoring.outline import block_details, find_song
from authoring.outline import song_outline as outline
from authoring.song_time import SongClock
from authoring.structure import AUDIO_FILES
from authoring.vocabulary import KINDS
from authoring.vocabulary import vocabulary as words
from mcp_server.answers import answer
from mcp_server.rig import rig_text
from mcp_server.schemas import READS, FromLine, ProjectName
from utils.timeline_sampling import legacy_overlap_count

def register(server, projects) -> None:
    def tool(function):
        # Text only: with an output schema everything is sent twice.
        server.tool(annotations=READS, structured_output=False)(function)

    @tool
    def project_info(project: Optional[ProjectName] = None,
                     from_line: FromLine = 1) -> str:
        """Songs, setlist and the rig in short. Without a project: the list
        of files."""
        if project is None:
            names = projects.names()
            others = projects.other_files((".csv", *AUDIO_FILES))
            return answer("\n".join(
                (["Project files:"] + names if names else
                 ["There is no project file in the allowed folders."])
                + (["For song_structure:"] + others if others else [])),
                from_line=from_line)
        with projects.open(project) as opened:
            return answer(_info(opened.config) + _windows(
                projects.store.open_windows(opened.path)), opened, from_line)

    @tool
    def rig_info(project: ProjectName,
                 groups: Annotated[Optional[List[str]], Field(
                     description="only these groups")] = None,
                 from_line: FromLine = 1) -> str:
        """Fixture groups with their abilities, order, places and grid; marks
        and stage planes that heads can aim at."""
        with projects.open(project) as opened:
            return answer(rig_text(opened.config, groups), opened, from_line,
                          "name the groups you need")

    @tool
    def vocabulary(kind: Annotated[Optional[Literal[KINDS]], Field(
                       description="leave out for an overview")] = None,
                   query: Annotated[str, Field(
                       description="only entries that contain this")] = "",
                   from_line: FromLine = 1) -> str:
        """What a show can be made of: dimmer effects, movement shapes,
        looks, riffs, the fields of blocks with range and unit; and a style
        guide."""
        return answer(words(kind, query), from_line=from_line,
                      narrow="use query")

    @tool
    def song_outline(project: ProjectName, song: str,
                     parts: Annotated[Optional[List[str]], Field(
                         description="only these parts, as Chorus#2")] = None,
                     lanes: Annotated[Optional[List[str]], Field(
                         description="only these lanes, handle or name")
                         ] = None,
                     detail: Annotated[Optional[List[str]], Field(
                         description="handles of blocks: all their fields "
                         "instead of the outline")] = None,
                     from_line: FromLine = 1) -> str:
        """A song with its parts and lanes, one line per effect block. Lists
        the handles."""
        if detail is not None and (parts is not None or lanes is not None):
            raise AuthoringError("bad_argument", "detail names its blocks "
                                 "itself, leave out parts and lanes")
        with projects.open(project) as opened:
            if detail is not None:
                return answer(_details(opened.config, song, detail), opened,
                              from_line, "name fewer blocks")
            return answer(outline(opened.config, song, parts, lanes), opened,
                          from_line, "ask for single parts or lanes")

    @tool
    def project_check(project: ProjectName,
                      song: Annotated[Optional[str], Field(
                          description="only this song")] = None,
                      from_line: FromLine = 1) -> str:
        """Errors and warnings: unknown names, values out of range, parts
        without light, lanes that fight, and what loading had to repair."""
        with projects.open(project) as opened:
            return answer(_check(opened, song), opened, from_line,
                          "ask for one song")


def _info(config) -> str:
    out = [f"Stage {config.stage_width:g} x {config.stage_height:g} m, "
           f"{len(config.fixtures)} fixtures in {len(config.groups)} groups"
           + (": " if config.groups else "")
           + ", ".join(f"{name} ({len(group.fixtures)})"
                       for name, group in config.groups.items())]
    entries = config.setlist.entries if config.setlist else []
    if entries:
        out.append("Setlist: "
                   + ", ".join(entry.song for entry in entries))
    out.append("Songs:" if config.songs else "Songs: none")
    for name, song in config.songs.items():
        clock = SongClock(song)
        lanes = [lane for _handle, lane in lanes_of(song)]
        out.append(
            f"  '{name}': {clock.duration:.1f} s, parts "
            f"{', '.join(clock.labels) or 'none'}; {len(lanes)} lanes, "
            f"{sum(len(lane.light_blocks) for lane in lanes)} blocks"
            + (", audio" if song.timeline_data
               and song.timeline_data.audio_file_path else "")
            + (", locked" if song.locked else ""))
    return "\n".join(out)


def _windows(windows) -> str:
    if not windows:
        return ""
    if any(window.unsaved for window in windows):
        return "\nOpen in the app with unsaved changes: it cannot be edited " \
            "here until the user saves or discards them"
    return "\nOpen in the app, everything is saved"


def _details(config, song, handles) -> str:
    """One line per block, so that a long answer can be cut."""
    out = []
    for entry in block_details(config, song, handles):
        blocks = entry.pop("blocks")
        for line in (entry, *blocks):
            out.append(json.dumps(line, ensure_ascii=False, default=str))
    return "\n".join(out)


def _check(opened, song) -> str:
    from utils.project_check import check_project as told_by_load
    config = opened.config
    if song is not None:
        find_song(config, song)
    found = [("", problem) for problem in check_project(config)]
    for name in [song] if song is not None else config.songs:
        found.extend((f"song '{name}': ", problem)
                     for problem in check_song(config, name))
    found.sort(key=lambda entry: entry[1].level != ERROR)
    errors = sum(problem.level == ERROR for _where, problem in found)
    out = [f"{errors} errors, {len(found) - errors} warnings in "
           + (f"song '{song}' and outside the songs" if song is not None
              else f"the project, {len(config.songs)} songs checked")]
    out.extend(where + str(problem) for where, problem in found)
    # Loading says the same without handles.
    known = set(told_by_load(config))
    overlaps = [f"Song '{name}': {legacy_overlap_count(one)} overlapping "
                for name, one in config.songs.items()]
    rest = [m for m in opened.messages if m not in known
            and not m.startswith(tuple(overlaps))]
    if rest:
        out.append("Said while loading (repairs are not in the file):")
        out.extend(f"  {message}" for message in rest)
    return "\n".join(out)
