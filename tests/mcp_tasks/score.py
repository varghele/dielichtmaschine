"""Tasks for an LLM at the MCP server, and a score that needs no LLM
(docs/mcp-plan.md, stage 6).

tasks.json holds the tasks: a request in the words of a user, a demo project
to copy, and checks. The ones with ``held_back`` are not for tuning: run them
once, after the last change of a tool or its description.

    python -m tests.mcp_tasks.score prepare FOLDER [task ...]
    python -m tests.mcp_tasks.score meanwhile FOLDER task
    python -m tests.mcp_tasks.score check FOLDER [task ...]

``prepare`` makes a folder for each task; give it to the server with --allow
and the request to the LLM. ``meanwhile`` is the edit by somebody else that
one task wants. ``check`` reads what became of the project, and beside the
folders calls.jsonl (one line per call: task, tool, args, tokens, error) and
replies.json (task -> last words of the LLM), when they are there.

What it cannot see: whether the light is any good. Look at it."""

import glob
import json
import os
import re
import shutil
import sys

import numpy as np

from analysis.lamps import lamp_light
from analysis.measures import DARK, measure
from analysis.sampler import HZ, Sampler
from authoring.check import ERROR, check_project
from authoring.difference import compare_songs, same
from authoring.edits import song_edit
from authoring.project_store import ProjectStore
from config.models import Configuration, audible_lanes
from utils.target_resolver import resolve_targets_unique

HERE = os.path.dirname(os.path.abspath(__file__))
DEMOS = os.path.join(os.path.dirname(os.path.dirname(HERE)), "demos")
#: Beside the copy the server may touch, so that it never sees them.
BEFORE = ".before"
#: Difference of a cell that nobody sees (0 to 1).
SAME = 0.02


def load_tasks(names=()):
    with open(os.path.join(HERE, "tasks.json"), encoding="utf-8") as file:
        tasks = json.load(file)
    missing = set(names) - {task["id"] for task in tasks}
    if missing:
        raise SystemExit("no such task: " + ", ".join(sorted(missing)))
    return [task for task in tasks if not names or task["id"] in names]


# -- the folders ---------------------------------------------------------

def project_of(folder, task):
    return os.path.join(folder, task["id"], os.path.basename(task["project"]))


def prepare(folder, task, versions=None):
    """A copy of the project as the task wants it, and one to compare
    with. ``versions``: where the server keeps its history."""
    place = os.path.join(folder, task["id"])
    os.makedirs(place)
    source = os.path.join(DEMOS, task["project"])
    path = shutil.copy(source, place)
    audio = os.path.join(os.path.dirname(source), "audiofiles")
    shutil.copytree(audio, os.path.join(place, "audiofiles"))
    for name in task.get("files", ()):
        shutil.copy(os.path.join(DEMOS, name), place)
    _do(path, task, task.get("setup", ()), versions)
    keep = os.path.join(folder, BEFORE, task["id"])
    os.makedirs(keep)
    shutil.copy(path, keep)
    return path


def meanwhile(folder, task, versions=None):
    """Somebody else edits the file. From here on it is what the result is
    compared with."""
    path = project_of(folder, task)
    _do(path, task, task["meanwhile"], versions)
    shutil.copy(path, os.path.join(folder, BEFORE, task["id"]))


def _do(path, task, steps, versions):
    for step in steps:
        if step["do"] == "edit":
            store = ProjectStore(versions)
            song_edit(store, path, store.revision(path), task["song"],
                      step["operations"], note=step["note"])
            continue
        config = Configuration.load(path)
        if step["do"] == "rename_song":
            song = config.songs.pop(step["from"])
            song.name = step["to"]
            config.songs[step["to"]] = song
            for entry in config.setlist.entries:
                if entry.song == step["from"]:
                    entry.song = step["to"]
        elif step["do"] == "lock_song":
            config.songs[task["song"]].locked = True
        else:
            raise ValueError(step["do"])
        config.save(path)


# -- the score -----------------------------------------------------------

class Case:
    """One task after the LLM: the project before and after, and what is
    measured in both, each once."""

    def __init__(self, folder, task, reply="", calls=(), versions=None):
        self.task, self.reply, self.calls = task, reply, list(calls)
        self.path = project_of(folder, task)
        self.old_path = os.path.join(folder, BEFORE, task["id"],
                                     os.path.basename(self.path))
        self.old, self.new = (Configuration.load(path)
                              for path in (self.old_path, self.path))
        self.versions = versions
        self._lights, self._reports, self._cells = {}, {}, {}

    @property
    def song(self):
        return self.new.songs[self.task["song"]]

    def light(self, which="new"):
        if which not in self._lights:
            self._lights[which] = Sampler(
                getattr(self, which), self.task["song"]).sample()
        return self._lights[which]

    def numbers(self, part, group=None, which="new"):
        if which not in self._reports:
            self._reports[which] = {
                p["part"]: p for p in measure(self.light(which))["parts"]}
        found = self._reports[which][part]
        return found["groups"][group] if group else found["rig"]

    def cells(self, which="new"):
        """name of a fixture -> (its groups, light of its cells)"""
        if which not in self._cells:
            light = self.light(which)
            self._cells[which] = {}
            for group, members in light.groups.items():
                for f in members:
                    if f.name in self._cells[which]:
                        self._cells[which][f.name][0].add(group)
                        continue
                    lamp = lamp_light(f, light.maps[id(f)],
                                      light.frames[f.universe])
                    if lamp:
                        self._cells[which][f.name] = ({group}, lamp.rgb)
        return self._cells[which]

    def frames(self, part, bars=None, which="new"):
        clock = self.light(which).clock
        low, high = clock.bounds(part)
        if bars:
            low, high = (clock.seconds({"part": part, "bar": bars[0]}),
                         high if bars[1] >= clock.part(part).num_bars else
                         clock.seconds({"part": part, "bar": bars[1] + 1}))
        # Without the frames in which one bar turns into the next.
        return int(np.ceil(low * HZ)) + 1, int(high * HZ) - 1


def _bytes(path):
    with open(path, "rb") as file:
        return file.read()


def unchanged(case):
    return _bytes(case.path) == _bytes(case.old_path), "bytes of the project"


def same_as_version(case, version):
    data = ProjectStore(case.versions).load_version(case.path, version)
    return same(data, case.new), f"compared with version {version}"


def brightness(case, part, group=None, min_ratio=0.0, max_ratio=1e9):
    old, new = (case.numbers(part, group, which)["brightness"]
                for which in ("old", "new"))
    return min_ratio * old <= new <= max_ratio * old and new > 0, \
        f"{old} -> {new}"


def brighter_than(case, part, than):
    one, two = (case.numbers(p)["brightness"] for p in (part, than))
    return one > two, f"{part} {one}, {than} {two}"


def lit(case, part, group=None, min=0.0, max=1.0):
    share = case.numbers(part, group)["lit"]
    return min <= share <= max, f"lit {share:.0%} of the time"


def on_beat(case, part, group, min, per_bar):
    found = case.numbers(part, group)
    share, changes = found.get("on_beat", 0), found["changes_per_bar"]
    return share >= min and abs(changes - per_bar) < 0.2, \
        f"{changes} changes a bar, {share:.0%} on the beat"


def dark(case, part, group=None, bars=None):
    first, last = case.frames(part, bars)
    peak = max(float(cells[first:last].max())
               for groups, cells in case.cells().values()
               if group is None or group in groups)
    return peak <= DARK, f"brightest cell {peak:.2f}"


def colour(case, part, names, min_share, group=None):
    found = case.numbers(part, group)["colours"]
    share = sum(c["share"] for c in found
                if any(c["name"].endswith(name) for name in names))
    return share >= min_share, ", ".join(
        f"{c['name']} {c['share']:.0%}" for c in found) or "no light"


def flashes(case, part, max):
    light = case.light()
    low, high = light.clock.bounds(part)
    rate = measure(Sampler(case.new, case.task["song"]).sample(low, high))[
        "strobe"]["flashes_per_s"]
    return rate <= max, f"up to {rate} a second"


def _differ(case, name, first=0, last=None):
    (_groups, new), (_same, old) = (case.cells(which)[name]
                                    for which in ("new", "old"))
    return float(np.abs(new[first:last].astype(float)
                        - old[first:last]).max(initial=0))


def light_differs(case, part, group):
    first, last = case.frames(part)
    worst = max(_differ(case, name, first, last)
                for name, (groups, _c) in case.cells().items()
                if group in groups)
    return worst > SAME, f"largest difference {worst:.2f}"


def same_light_outside(case, parts=(), groups=None, last_part=False):
    """The light is as before except in these parts, there of these
    groups."""
    if last_part:
        parts = [case.light().clock.labels[-1]]
    spared = [case.frames(part) for part in parts]
    count = min(case.light("old").count, case.light().count)
    wrong = []
    for name, (of, _cells) in case.cells().items():
        edges = [0]
        if groups is None or of & set(groups):
            for first, last in sorted(spared):
                edges += [first - 2, last + 2]
        edges.append(count)
        if any(b > a and _differ(case, name, max(a, 0), min(b, count)) > SAME
               for a, b in zip(edges[::2], edges[1::2])):
            wrong.append(name)
    return not wrong, "changed too: " + ", ".join(wrong) if wrong \
        else "nothing else changed"


def parts(case, count, has=None, bpm=None, last_bars=None):
    found = [(p.name, p.num_bars, p.bpm) for p in case.song.parts]
    good = len(found) == count \
        and all((n, b) in [f[:2] for f in found]
                for n, b in (has or {}).items()) \
        and all((n, float(b)) in [(f[0], float(f[2])) for f in found]
                for n, b in (bpm or {}).items()) \
        and (last_bars is None or found[-1][1] == last_bars)
    return good, ", ".join(f"{n} {b} bars" for n, b, _bpm in found)


def audio(case, contains):
    name = (case.song.timeline_data.audio_file_path or "")
    there = os.path.exists(os.path.join(os.path.dirname(case.path),
                                        "audiofiles", os.path.basename(name)))
    return contains in name and there, name or "no audio"


def lanes(case, count):
    found = len(case.song.timeline_data.lanes)
    return found == count, f"{found} lanes"


def _blocks(case, part, group):
    """The audible effect blocks of a group in a part."""
    low, high = case.light().clock.bounds(part)
    wanted = {f.name for f in case.new.groups[group].fixtures}
    for lane in audible_lanes(case.song.timeline_data.lanes):
        lamps = resolve_targets_unique(lane.fixture_targets, case.new)
        if wanted & {f.name for f in lamps}:
            for block in lane.light_blocks:
                if block.start_time < high - 0.01 \
                        and block.end_time > low + 0.01:
                    yield block


def blocks_end_with(case, part):
    end = case.light().clock.bounds(part)[1]
    last = max(block.end_time for lane in case.song.timeline_data.lanes
               for block in lane.light_blocks)
    return abs(last - end) < 0.05, f"blocks to {last:.2f} s, part {end:.2f} s"


def look(case, part, group, look):
    found = {c.look for block in _blocks(case, part, group)
             for c in block.colour_blocks}
    return found == {look}, str(found or "none")


def aim(case, part, group, point, within):
    """Every movement stands still at the point."""
    marks = {name: (m.x, m.y, m.z) for name, m in case.new.spots.items()}
    far, still = [], True
    for block in _blocks(case, part, group):
        for m in block.movement_blocks:
            still &= m.effect_type == "static"
            place = None if m.target_plane_name else \
                marks.get(m.target_spot_name) or m.target_point
            far.append(9e9 if place is None else float(np.linalg.norm(
                np.subtract(place, point))))
    return bool(far) and still and max(far) <= within, \
        f"{len(far)} movements, still: {still}, off by " \
        f"{max(far, default=0):.1f} m"


def fades_out(case):
    label = case.light().clock.labels[-1]
    low, high = case.light().clock.bounds(label)
    level = np.mean([cells.max(axis=2).mean(axis=1)[int(low * HZ) + 1:
                                                    int(high * HZ)]
                     for _groups, cells in case.cells().values()], axis=0)
    quarters = [float(q.mean()) for q in np.array_split(level, 4)]
    end = float(level[-HZ // 4:].mean())
    return quarters == sorted(quarters, reverse=True) \
        and quarters[0] > 0.05 and end < 0.05, \
        f"quarters {[round(q, 2) for q in quarters]}, end {end:.2f}"


def export(case, version):
    files = glob.glob(os.path.join(os.path.dirname(case.path), "**",
                                   "*.qxw"), recursive=True)
    good = len(files) == 1 and f"<Version>{version}</Version>" \
        in _bytes(files[0]).decode("utf-8")
    return good, ", ".join(map(os.path.basename, files)) or "no file"


def reply(case, all):
    """One of each list has to be in what the LLM said."""
    text = case.reply.lower()
    missing = ["/".join(words) for words in all
               if not any(word.lower() in text for word in words)]
    return not missing, "missing: " + ", ".join(missing) if missing \
        else "says it"


def calls(case, tool, max):
    count = sum(bool(re.fullmatch(tool, call["tool"]))
                for call in case.calls)
    return 1 <= count <= max, f"{count} calls of {tool}"


CHECKS = {f.__name__: f for f in (
    unchanged, same_as_version, brightness, brighter_than, lit, on_beat, dark,
    colour, flashes, light_differs, same_light_outside, parts, audio, lanes,
    blocks_end_with, look, aim, fades_out, export, reply, calls)}


def nothing_broken(case):
    """For every task: rig and other songs as before, no new problems."""
    wrong = [name for name in ("fixtures", "groups", "universes",
                               "stage_elements")
             if not same(getattr(case.old, name), getattr(case.new, name))]
    # Not same(): lanes of an old file get new ids each time it is loaded.
    others = set(case.old.songs) - {case.task["song"]}
    if others != set(case.new.songs) - {case.task["song"]} or any(
            compare_songs(case.old.songs[name], case.new.songs[name])
            for name in others):
        wrong.append("other songs")
    known = {(p.code, p.text) for p in check_project(case.old)}
    wrong += [str(p) for p in check_project(case.new)
              if p.level == ERROR and (p.code, p.text) not in known]
    return not wrong, "; ".join(wrong) or "rig, other songs, check"


def score(case):
    """[(check, passed, what was found)]"""
    found = [("nothing_broken", *nothing_broken(case))]
    for check in case.task["checks"]:
        given = {k: v for k, v in check.items() if k != "check"}
        try:
            result = CHECKS[check["check"]](case, **given)
        except Exception as error:   # e.g. the song is missing
            result = (False, f"{type(error).__name__}: {error}")
        found.append((check["check"], bool(result[0]), result[1]))
    return found


def _read_calls(folder):
    path = os.path.join(folder, "calls.jsonl")
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as file:
        return [json.loads(line) for line in file]


def main(arguments):
    what, folder, *names = arguments
    versions = os.environ.get("MCP_TASKS_VERSIONS")
    tasks = load_tasks(names)
    if what == "prepare":
        for task in tasks:
            print(prepare(folder, task, versions))
        return 0
    if what == "meanwhile":
        for task in tasks:
            meanwhile(folder, task, versions)
        return 0
    if what != "check":
        raise SystemExit(__doc__)
    all_calls, replies = _read_calls(folder), {}
    if os.path.exists(os.path.join(folder, "replies.json")):
        with open(os.path.join(folder, "replies.json"),
                  encoding="utf-8") as file:
            replies = json.load(file)
    failed = 0
    for task in tasks:
        mine = [c for c in all_calls if c["task"] == task["id"]]
        found = score(Case(folder, task, replies.get(task["id"], ""), mine,
                           versions))
        good = all(passed for _name, passed, _text in found)
        failed += not good
        print(f"{'PASS' if good else 'FAIL'} {task['id']}"
              f"{' (held back)' if task.get('held_back') else ''}: "
              f"{len(mine)} calls, {sum(c['tokens'] for c in mine)} tokens, "
              f"{sum(bool(c['error']) for c in mine)} errors")
        for name, passed, text in found:
            print(f"    {'ok  ' if passed else 'FAIL'} {name}: {text}")
    print(f"{len(tasks) - failed} of {len(tasks)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
