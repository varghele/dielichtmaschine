"""The tools that change a project, and its earlier versions."""

from typing import Annotated

from pydantic import Field, WithJsonSchema

from analysis.glance import brightness_moved
from authoring.difference import SHOWN, compare_projects
from authoring.edits import MOST_OPERATIONS, OPERATIONS
from authoring.edits import song_edit as edit
from authoring.errors import AuthoringError
from authoring.vocabulary import FIELDS
from mcp_server.answers import answer
from mcp_server.schemas import (READS, TIME, TIME_TEXT, WRITES, FromLine,
                                ProjectName)

_TEXT, _FLAG = {"type": "string"}, {"type": "boolean"}
_LIST = {"type": "array", "items": _TEXT}


#: Parts whose brightness is told after an edit.
_PARTS = 12


def _says(schema: dict, text: str) -> dict:
    return {**schema, "description": text}


def _fields_of(kind: str) -> dict:
    return {"type": ["object", "array"], "description":
            f"fields of a {kind} block, or a list of such blocks"}


#: Key of an operation -> what it takes; (operation, key) where it differs.
_KEYS = {
    "targets": _says(_LIST, "groups, or single fixtures as Movers:0"),
    "name": _TEXT, "muted": _FLAG, "solo": _FLAG,
    "ref": _says(_TEXT, "a word of yours that later operations use as lane"),
    "before": _says(_TEXT, "lane to put it above; else it goes last, where "
                    "it wins on shared channels"),
    "lane": _says(_TEXT, "handle, name or ref"),
    "lanes": _says(_LIST, "only these; else all"),
    "block": _says(_TEXT, "handle"),
    "start": TIME, "end": TIME, "at": TIME,
    "dimmer": _fields_of("dimmer"), "colour": _fields_of("colour"),
    "movement": _fields_of("movement"), "special": _fields_of("special"),
    "how": {"enum": ["move", "trim", "stretch"], "description":
            "effect blocks: move to start, or give new edges by cutting or "
            "scaling"},
    "set": _says({"type": "object"}, "fields to change, on a block such as "
                 "L1.B2.D1"),
    "kind": {"enum": list(FIELDS)},
    "scale": _says({"type": "object"}, 'numbers times a factor, as '
                   '{"intensity": 0.75}'),
    "riff": _says(_TEXT, "name from vocabulary riffs"),
    "replace": _says(_FLAG, "true: delete what is in the way"),
    "from": _says(_TEXT, "part"), "to": _says(_TEXT, "part"),
    "part": _says(_TEXT, "instead of start and end"),
    ("add_block", "block"): _says(
        _TEXT, "instead of lane: effect block such as L1.B2 to add into"),
}
_WHAT = {
    "add_lane": "new lane for fixtures",
    "update_lane": "change a lane",
    "remove_lane": "delete a lane with its blocks",
    "add_block": "new effect block with at least one of dimmer, colour, "
                 "movement, special. Most lamps need dimmer and colour",
    "update_block": "move, resize or change a block",
    "update_blocks": "change all blocks of one kind that begin in a part or "
                     "time, else in the song",
    "remove_block": "delete an effect block, or one block inside of it",
    "insert_riff": "ready-made pattern",
    "copy_part": "copy the light of a part to another, beat by beat",
    "clear_range": "remove the light in a part or between two times",
}


def _operation(name: str) -> dict:
    needed, allowed = OPERATIONS[name]
    return {"type": "object", "description": _WHAT[name], "properties": {
        "op": {"const": name},
        **{key: _KEYS.get((name, key), _KEYS.get(key))
           for key in needed + allowed}},
        "required": ["op", *needed], "additionalProperties": False}


#: Only for the client. What arrives is checked by authoring/edits.py,
#: whose errors name the operation and the keys and names there are.
Operations = Annotated[list, WithJsonSchema({
    "type": "array", "minItems": 1, "maxItems": MOST_OPERATIONS,
    "items": {"anyOf": [_operation(name) for name in OPERATIONS]}}), Field(
        description=f"All or none are applied, in this order. Handles mean "
        f"the song before the batch. {TIME_TEXT}. Fields of blocks: "
        f"vocabulary fields")]

Revision = Annotated[str, Field(
    description="revision from the answer you base this on")]
DryRun = Annotated[bool, Field(description="only say what would change")]
Note = Annotated[str, Field(description="a few words for the history")]


def register(server, projects) -> None:
    store = projects.store

    @server.tool(annotations=WRITES, structured_output=False)
    def song_edit(project: ProjectName, song: str, revision: Revision,
                  operations: Operations,
                  dry_run: DryRun = False, note: Note = "") -> str:
        """Edit the lanes and blocks of a song in the project file. Answers
        with what changed, read back from the file, and new problems."""
        path = projects.locate(project, writing=not dry_run)
        done = edit(store, path, revision, song, operations, dry_run, note)
        return answer(_edited(done, dry_run) + _brightness(done, song)
                      + open_in_app(store, path, done.written),
                      projects.heading(path, done.revision), None,
                      "read the song, or use show_compare")

    @server.tool(annotations=READS, structured_output=False)
    def history(project: ProjectName, from_line: FromLine = 1) -> str:
        """Earlier versions of a project with the edit that replaced each,
        newest first. For restore and show_compare."""
        path = projects.locate(project, damaged=True)
        versions = store.history(path)
        return answer("\n".join(
            ["Version, time (UTC), the edit made after it:"
             if versions else "No earlier versions yet"]
            + [f"{v.number}  {v.time[:19].replace('T', ' ')}  "
               f"{v.description}" for v in versions]),
            projects.heading(path, store.revision(path)), from_line)

    @server.tool(annotations=WRITES, structured_output=False)
    def restore(project: ProjectName, version: Annotated[int, Field(
                    description="number from history")],
                revision: Revision) -> str:
        """Bring back an earlier version of the whole project, all songs. The
        state now becomes a version too."""
        path = projects.locate(project, writing=True, damaged=True)
        done = store.restore(path, revision, version)
        if not done.written:
            text = f"The project is the same as version {version} already"
        else:
            text = f"Version {version} is back. The state before is " \
                f"version {done.version}." + _restored(store, path, done)
        return answer(text + open_in_app(store, path, done.written),
                      projects.heading(path, done.revision), None,
                      "use show_compare")


def _edited(done, dry_run: bool) -> str:
    if done.written:
        out = [f"Written. The state before is version {done.version}. "
               f"Changes, with the handles of the new revision:"]
    elif done.changes:
        out = ["Dry run, nothing is written. It would change, with the "
               "handles it would have:"]
    else:
        out = ["The song is like this already, nothing is written"]
    out += [f"  {line}" for line in done.changes]
    if done.written and len(done.changes) > SHOWN:
        out.append(f"  (show_compare with version {done.version} lists all)")
    if done.lanes:
        out.append("New lanes: " + ", ".join(
            f"{ref} = {handle}" for ref, handle in done.lanes.items()))
    out += [f"Note: {note}" for note in done.notes]
    if done.new_problems:
        out.append("New problems:")
        out += [f"  {problem}" for problem in done.new_problems]
    elif done.changes:
        out.append("No new problems")
    return "\n".join(out)


def _brightness(done, song: str) -> str:
    """So that nobody has to ask whether "darker" became darker."""
    moved = brightness_moved(done.config, song, done.before) \
        if done.changes else []
    if not moved:
        return ""
    return "\nBrightness of the rig, about, 0 to 1: " + ", ".join(
        f"{part} {before:.2f} -> {now:.2f}"
        for part, before, now in moved[:_PARTS]) + (
        f" and {len(moved) - _PARTS} more parts" if len(moved) > _PARTS
        else "")


def _restored(store, path, done) -> str:
    try:
        before = store.load_version(path, done.version)
    except AuthoringError:
        return " It could not be read."         # why it was restored
    return " Changes:\n" + "\n".join(
        f"  {line}" for line in compare_projects(before, done.config))


def open_in_app(store, path: str, written: bool) -> str:
    if not written or not store.open_windows(path):
        return ""
    return "\nThe project is open in the app. The user sees this after " \
        "loading it again there"
