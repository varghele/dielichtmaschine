"""The light of a song in numbers, for each part and group, and what is
striking about it.

Brightness is 0 to 1, the mean over the lamps of a group; a lamp of ten
cells with one lit has 0.1. A CHANGE is light being added: a step up, a new
colour, the next lamp of a chase. Numbers cannot tell whether something is
meant that way, so the findings are hints."""

from dataclasses import asdict, dataclass
from typing import Callable, Dict, List, Optional, Sequence

import numpy as np

from analysis.cache import Cache, content_key
from analysis.lamps import lamp_light
from analysis.sampler import HZ, Light, Sampler

#: Below this a lamp counts as dark (0 to 1).
DARK = 0.02
#: Light added to a group in one frame that is a change.
STEP = 0.04
#: Rise and fall of a lamp that make a flash.
FLASH = 0.2
#: Steps per channel when colours are counted, and how close two of them
#: are for one entry of the list.
_COLOUR_STEPS, _SAME_COLOUR = 6, 0.35
#: Share of the light a colour needs to be a main colour.
_MAIN_COLOUR = 0.08
#: Pieces of a beat in which two parts are compared.
_PIECES = 2
#: Frames over which the speed of a head is taken: the steps of an 8 bit
#: channel would look like speed from one frame to the next.
_SPEED_FRAMES = 4
#: Looked at before the range, so that what happens at its first frame is
#: seen as in the whole song: a head needs that long for its longest way.
_LEAD_S = 2.0
#: Cells whose flashes are counted at once.
_CELLS = 256
#: Parts less alike than this get no line.
_ALIKE = 0.8
#: Places listed for one finding.
_SHOWN = 5


@dataclass(frozen=True)
class Limits:
    """What counts as striking. The strobe limit is a hint for the author,
    not a medical guarantee."""
    flashes_per_s: float = 3.0      # more than this ...
    flash_share: float = 0.25       # ... on this share of the lamps
    dark_gap_s: float = 1.0
    still_s: float = 15.0
    head_deg_per_s: float = 300.0   # what the heads can do
    head_late_deg: float = 10.0     # visibly not where it should be
    same_part: float = 0.95         # parts this alike are a repeat


@dataclass
class _Track:
    """One lamp over the frames of the range."""
    level: np.ndarray       # mean of its cells
    rgb: np.ndarray         # (frames, 3), mean of its cells
    lit: np.ndarray         # any cell is on
    added: np.ndarray       # light added since the last frame
    moved: np.ndarray       # anything visible changed since then
    colours: np.ndarray     # (parts, bins, 4): light and light * rgb
    pan: Optional[np.ndarray]
    tilt: Optional[np.ndarray]
    speed: Optional[np.ndarray]     # degrees per second while lit
    aims: Optional[np.ndarray]      # (lead + frames, 2): pan and tilt
    abilities: Dict[str, bool]
    #: (frames, cells): flashes of each cell in the second up to there. A
    #: sparkle flashes in every cell while the mean of the lamp is level.
    flashes: Optional[np.ndarray] = None


def analyze(config, song_name: str, start: float = 0.0,
            end: Optional[float] = None,
            groups: Optional[Sequence[str]] = None,
            limits: Limits = Limits(), cache: Optional[Cache] = None,
            progress: Optional[Callable[[int, int], None]] = None) -> dict:
    """Sample and measure. With ``groups`` the "rig" is these groups."""
    def work():
        sampler = Sampler(config, song_name, groups)
        return measure(sampler.sample(start, end, progress, _LEAD_S), limits)
    if cache is None:
        return work()
    from authoring.outline import find_song
    find_song(config, song_name)
    return cache.get(content_key(
        config, song_name, "light", start, end,
        None if groups is None else sorted(groups), asdict(limits)), work)


def measure(light: Light, limits: Limits = Limits()) -> dict:
    windows = _windows(light)
    tracks: Dict[int, _Track] = {}
    unknown = []
    counter = _FlashCounter(light.lead)
    for members in light.groups.values():
        for fixture in members:
            if id(fixture) in tracks or fixture in unknown:
                continue
            lamp = lamp_light(fixture, light.maps[id(fixture)],
                              light.frames[fixture.universe])
            if lamp is None:
                unknown.append(fixture)
            else:
                track = tracks[id(fixture)] = _track(lamp, light.lead,
                                                     windows)
                counter.add(track, lamp.rgb)
    counter.count()
    rig = list(tracks.values())
    of_group = {name: [tracks[id(f)] for f in members if id(f) in tracks]
                for name, members in light.groups.items()}
    beats = _beats(light)
    findings = _Findings(light)
    report = {
        "song": light.song, "start_s": round(light.start, 2),
        "end_s": round(light.end, 2), "lamps": len(rig),
        "groups": {name: len(members)
                   for name, members in light.groups.items()},
        "parts": [_part(light, index, window, rig, of_group, beats, limits)
                  for index, window in enumerate(windows)]}
    _palette_changes(report["parts"])
    if rig:
        _find_gaps(light, rig, limits, report, findings)
        _find_unused(of_group, light, report, findings)
        _find_strobe(of_group, rig, limits, light, report, findings)
        _find_late_heads(tracks, limits, light, report, findings)
        _find_repeats(light, rig, windows, limits, report, findings)
    if unknown:
        findings.add("not_measured", "The light of these fixtures cannot be "
                     "told: " + _names(f.name for f in unknown),
                     of=[f.name for f in unknown])
    report["findings"] = findings.found
    return report


# -- from cells to lamps -------------------------------------------------

def _track(lamp, lead, windows) -> _Track:
    rgb = lamp.rgb
    peak = rgb.max(axis=2)
    lit = (peak > DARK).any(axis=1)
    # Before the song it is dark. In a lead the first step is cut off.
    step = np.diff(rgb, axis=0, prepend=np.zeros_like(rgb[:1]))
    moved = (step != 0).any(axis=(1, 2))
    aims = pan = tilt = speed = None
    if lamp.pan is not None:
        moved |= lit & (np.diff(lamp.pan, prepend=lamp.pan[:1]) != 0)
        moved |= lit & (np.diff(lamp.tilt, prepend=lamp.tilt[:1]) != 0)
        speed = _speed(lamp, lit)[lead:]
        aims = np.stack([lamp.pan, lamp.tilt], axis=1)
        pan, tilt = aims[lead:].T
    added = np.maximum(step, 0).max(axis=2).mean(axis=1)[lead:]
    rgb, peak = rgb[lead:], peak[lead:]
    return _Track(
        level=peak.mean(axis=1), rgb=rgb.mean(axis=1), lit=lit[lead:],
        added=added, moved=moved[lead:],
        colours=np.stack([_colours(rgb[a:b], peak[a:b])
                          for _label, a, b in windows]),
        pan=pan, tilt=tilt, speed=speed, aims=aims,
        abilities=lamp.abilities)


class _FlashCounter:
    """Many cells at once: the frames have to be gone through one by
    one."""

    def __init__(self, lead: int):
        self._lead = lead
        self._waiting: List[tuple] = []
        self._size = 0

    def add(self, track: _Track, rgb: np.ndarray) -> None:
        self._waiting.append((track, rgb))
        self._size += rgb.shape[1]
        if self._size >= _CELLS:
            self.count()

    def count(self) -> None:
        if not self._waiting:
            return
        begins = _flashes(np.concatenate(
            [rgb for _track, rgb in self._waiting], axis=1))
        total = np.concatenate([np.zeros((1, begins.shape[1]), int),
                                np.cumsum(begins, axis=0)])
        ends = np.arange(1, len(begins) + 1)
        rate = (total[ends] - total[np.maximum(ends - HZ, 0)]).astype(
            np.uint8)[self._lead:]
        for track, rgb in self._waiting:
            track.flashes, rate = np.split(rate, [rgb.shape[1]], axis=1)
        self._waiting, self._size = [], 0


def _speed(lamp, lit) -> np.ndarray:
    """Degrees per second of the faster axis. Steps in the dark do not
    count, nobody sees them."""
    seen = lit & np.concatenate([[False], lit[:-1]])
    way = np.maximum(*(np.convolve(
        np.where(seen, np.abs(np.diff(axis, prepend=axis[:1])), 0),
        np.ones(_SPEED_FRAMES))[:len(lit)] for axis in (lamp.pan, lamp.tilt)))
    return way * HZ / _SPEED_FRAMES


def _colours(rgb, peak) -> np.ndarray:
    """(bins, 4) of a stretch: light in each colour, and light times
    colour to find the mean of the bin."""
    on = peak > DARK
    weight = peak[on].astype(float)
    pure = rgb[on] / weight[:, None]
    steps = np.rint(pure * (_COLOUR_STEPS - 1)).astype(int)
    bins = steps @ [_COLOUR_STEPS ** 2, _COLOUR_STEPS, 1]
    size = _COLOUR_STEPS ** 3
    return np.stack([np.bincount(bins, w, size) for w in (
        weight, *(weight[:, None] * pure).T)], axis=1)


# -- parts and groups ----------------------------------------------------

def _windows(light: Light) -> List[tuple]:
    """[(label, first frame, frame after the last)] inside the sample."""
    windows = []
    for label in light.clock.labels:
        start, end = (min(max(int(np.ceil(t * HZ - 1e-6)) - light.first, 0),
                          light.count) for t in light.clock.bounds(label))
        if end > start:
            windows.append((label, start, end))
    return windows


def _part(light, index, window, rig, of_group, beats, limits) -> dict:
    label, first, last = window
    start, end = light.clock.bounds(label)
    part = light.clock.part(label)
    bars = part.num_bars * (last - first) / HZ / (end - start)
    result = {"part": label, "start_s": round(start, 2),
              "end_s": round(end, 2), "bars": round(bars, 1)}
    if bars < part.num_bars - 0.1:
        result["bars_of_part"] = part.num_bars
    result["rig"] = _numbers(rig, index, first, last, bars, beats)
    result["bar_brightness"] = _by_bar(light, label, part, rig)
    result["groups"] = {
        name: _numbers(tracks, index, first, last, bars, beats)
        for name, tracks in of_group.items() if tracks}
    for name, numbers in result["groups"].items():
        flashes = max(int(t.flashes[first:last].max())
                      for t in of_group[name])
        if flashes > limits.flashes_per_s:
            numbers["flashes_per_s"] = flashes
    return result


def _numbers(tracks, index, first, last, bars, beats) -> dict:
    if not tracks:
        return {}
    level = np.mean([t.level[first:last] for t in tracks], axis=0)
    lit = np.any([t.lit[first:last] for t in tracks], axis=0)
    result = {"brightness": round(float(level.mean()), 3),
              "peak": round(float(level.max()), 3),
              "lit": round(float(lit.mean()), 2)}
    changes = _changes(tracks, first, last)
    result["changes_per_bar"] = round(len(changes) / bars, 1)
    if len(changes):
        result["on_beat"] = round(float(beats[changes].mean()), 2)
    result["colours"] = _main_colours(
        sum(t.colours[index] for t in tracks))
    speeds = [t.speed[first:last].max() for t in tracks
              if t.speed is not None]
    if speeds:
        result["head_deg_per_s"] = int(round(float(max(speeds))))
    return result


def _changes(tracks, first, last) -> np.ndarray:
    """The frames in which light is added, the first of each run."""
    added = np.mean([t.added for t in tracks], axis=0) > STEP
    before = np.concatenate([[False], added[:-1]])
    starts = np.flatnonzero(added & ~before)
    return starts[(starts >= first) & (starts < last)]


def _by_bar(light, label, part, rig) -> list:
    """Brightness of every bar, None for bars outside the sample."""
    level = np.mean([t.level for t in rig], axis=0) if rig \
        else np.zeros(light.count)
    start = light.clock.bounds(label)[0]
    edges = [start + light.clock.structure.get_bars_duration(part, 0, bar)
             for bar in range(part.num_bars + 1)]
    frames = [int(np.ceil(t * HZ - 1e-6)) - light.first for t in edges]
    return [round(float(level[a:b].mean()), 2)
            if a >= 0 and a < b <= light.count else None
            for a, b in zip(frames, frames[1:])]


def _beats(light: Light) -> np.ndarray:
    """For each frame: is it one in which a hit on a beat would show?"""
    near = np.zeros(light.count, bool)
    clock = light.clock
    for label, part in clock.parts.items():
        at = clock.bounds(label)[0]
        per_bar = clock.beats_per_bar(label)
        for bar in range(part.num_bars):
            length = clock.structure.get_bars_duration(part, bar, 1)
            beat = length / per_bar
            slack = min(0.05, beat / 8)
            for number in range(int(np.ceil(per_bar))):
                time = at + number * beat
                first = int(np.ceil((time - slack) * HZ)) - light.first
                last = int(np.floor((time + slack) * HZ)) + 1 - light.first
                near[max(first, 0):max(last + 1, 0)] = True
            at += length
    return near


def _main_colours(bins) -> List[dict]:
    """The strongest colours with their share of the light."""
    total = bins[:, 0].sum()
    if total <= 0:
        return []
    order = np.argsort(-bins[:, 0])
    groups = []
    for number in order[bins[order, 0] > 0]:
        weight = bins[number, 0]
        colour = bins[number, 1:] / weight
        for group in groups:
            if np.linalg.norm(group[1] / group[1].max()
                              - colour) < _SAME_COLOUR:
                group[1] = (group[1] * group[0] + colour * weight) \
                    / (group[0] + weight)
                group[0] += weight
                break
        else:
            groups.append([weight, colour])
    groups.sort(key=lambda group: -group[0])
    return [{"colour": "#" + "".join(f"{int(round(float(v) * 255)):02x}"
                                     for v in colour / colour.max()),
             "name": colour_name(colour), "share": round(weight / total, 2)}
            for weight, colour in groups[:5] if weight / total >= _MAIN_COLOUR]


def colour_name(rgb) -> str:
    """A word for a colour of any brightness."""
    r, g, b = (float(v) / max(float(max(rgb)), 1e-9) for v in rgb)
    low = min(r, g, b)
    if low > 0.75:
        return "white"
    span = 1 - low
    if r == max(r, g, b):
        hue = (g - b) / span * 60 % 360
    elif g == max(r, g, b):
        hue = (b - r) / span * 60 + 120
    else:
        hue = (r - g) / span * 60 + 240
    name = next(name for limit, name in _HUES if hue < limit)
    return f"pale {name}" if low > 0.45 else name


_HUES = ((15, "red"), (45, "orange"), (70, "yellow"), (160, "green"),
         (200, "cyan"), (255, "blue"), (290, "violet"), (335, "magenta"),
         (361, "red"))


def _palette_changes(parts) -> None:
    for before, part in zip(parts, parts[1:]):
        old, new = ([c["name"] for c in p["rig"].get("colours", ())]
                    for p in (before, part))
        part["new_colours"] = [n for n in dict.fromkeys(new) if n not in old]
        part["gone_colours"] = [n for n in dict.fromkeys(old)
                                if n not in new]


# -- what is striking ----------------------------------------------------

class _Findings:
    def __init__(self, light):
        self._light = light
        self.found: List[dict] = []

    def add(self, code, text, frames=(), of=()) -> None:
        """``frames``: [(first, after the last)]. ``of``: the names it is
        about; with the code they tell whether it is the same finding in
        another version."""
        entry = {"code": code, "text": text, "of": list(of)}
        frames = list(frames)
        if frames:
            entry["at"] = [self.span(*span) for span in frames[:_SHOWN]]
            if len(frames) > _SHOWN:
                entry["more"] = len(frames) - _SHOWN
        self.found.append(entry)

    def span(self, first, last) -> dict:
        start, end = ((self._light.first + f) / HZ for f in (first, last))
        clock = self._light.clock
        return {"start_s": round(start, 2), "end_s": round(end, 2),
                "start": str(clock.place(start)),
                "end": str(clock.place(end))}


def _runs(mask) -> List[tuple]:
    edges = np.flatnonzero(np.diff(np.concatenate(
        [[0], np.asarray(mask, np.int8), [0]])))
    return list(zip(edges[::2].tolist(), edges[1::2].tolist()))


def _names(names) -> str:
    names = list(names)
    more = f" and {len(names) - 8} more" if len(names) > 8 else ""
    return ", ".join(names[:8]) + more


def _find_gaps(light, rig, limits, report, findings) -> None:
    lit = np.any([t.lit for t in rig], axis=0)
    gaps = [run for run in _runs(~lit)
            if run[1] - run[0] >= limits.dark_gap_s * HZ]
    still = [run for run in _runs(
        lit & ~np.any([t.moved for t in rig], axis=0))
        if run[1] - run[0] >= limits.still_s * HZ]
    report["dark_gaps"] = [findings.span(*run) for run in gaps]
    report["still"] = [findings.span(*run) for run in still]
    if gaps:
        findings.add("dark_gap", f"Everything is dark for "
                     f"{max(b - a for a, b in gaps) / HZ:.1f} s", gaps)
    if still:
        findings.add("still", f"Nothing changes for "
                     f"{max(b - a for a, b in still) / HZ:.1f} s", still)


def _find_unused(of_group, light, report, findings) -> None:
    unused = [name for name, tracks in of_group.items()
              if tracks and not any(t.lit.any() for t in tracks)]
    report["unused_groups"] = unused
    if unused:
        findings.add("unused_group", "Never lit: " + ", ".join(unused),
                     of=unused)
    left = {}
    for name, tracks in of_group.items():
        if name in unused:
            continue
        idle = [ability for ability in dict.fromkeys(
            a for t in tracks for a in t.abilities)
            if not any(t.abilities.get(ability) for t in tracks)]
        if idle:
            left[name] = idle
    report["unused_abilities"] = left
    if left:
        findings.add("unused_ability", "Never used: " + "; ".join(
            f"{name}: {', '.join(idle)}" for name, idle in left.items()),
            of=[f"{name} {one}" for name, idle in left.items()
                for one in idle])


def _find_strobe(of_group, rig, limits, light, report, findings) -> None:
    """Flashes in the last second, cell by cell; a cell is its share of the
    lamp."""
    def share_of(tracks):
        return np.mean([(t.flashes > limits.flashes_per_s).mean(axis=1)
                        for t in tracks], axis=0)
    least = max(limits.flash_share, 1e-9)
    share = share_of(rig)
    over = share >= least
    groups, small = {}, {}
    alone = np.zeros(light.count, bool)
    for name, tracks in of_group.items():
        own = share_of(tracks) if tracks else np.zeros(1)
        if not own.any():
            continue
        groups[name] = {
            "flashes_per_s": max(int(t.flashes.max()) for t in tracks),
            "share": round(float(own.max()), 2)}
        # A group that flashes as a whole is a strobe, however small.
        here = (own >= least) & ~over
        if here.any():
            small[name] = groups[name]
            alone |= here
    report["strobe"] = {
        "flashes_per_s": max(int(t.flashes.max()) for t in rig),
        "share": round(float(share.max()), 2),
        "seconds_over_limit": round(float(over.sum()) / HZ, 1),
        "limit": {"flashes_per_s": limits.flashes_per_s,
                  "share": limits.flash_share},
        "groups": groups}

    def places(mask):
        # The flashes of a stretch began up to a second before it.
        return _joined([(max(0, a - HZ), b) for a, b in _runs(mask)])

    def rates(which):
        return _names(f"{name} {found['flashes_per_s']}"
                      for name, found in which.items())
    if over.any():
        findings.add(
            "strobe", f"More than {limits.flashes_per_s:g} flashes a second "
            f"on up to {share.max():.0%} of the lamps. The most in a second: "
            f"{rates(groups)}", places(over))
    if small:
        findings.add(
            "strobe_small", f"More than {limits.flashes_per_s:g} flashes a "
            f"second in single groups, on less than {least:.0%} of all "
            f"lamps. The most in a second: {rates(small)}", places(alone),
            of=small)


def _joined(runs) -> List[tuple]:
    joined = []
    for first, last in runs:
        if joined and first <= joined[-1][1]:
            joined[-1] = (joined[-1][0], last)
        else:
            joined.append((first, last))
    return joined


def _flashes(rgb) -> np.ndarray:
    """(frames, lamps): 1 where a flash begins, which is a rise by FLASH
    after a fall by FLASH, in any of the three colours."""
    count, lamps, _three = rgb.shape
    begins = np.zeros((count, lamps), int)
    high = np.zeros(rgb.shape[1:], bool)
    turn = rgb[0].copy()        # the lowest since the fall, or highest
    for index in range(count):
        now = rgb[index]
        turn = np.where(high, np.maximum(turn, now), np.minimum(turn, now))
        rise = ~high & (now - turn >= FLASH)
        fall = high & (turn - now >= FLASH)
        if rise.any() or fall.any():
            begins[index] = rise.any(axis=1)
            switched = rise | fall
            high = high ^ switched
            turn = np.where(switched, now, turn)
    return begins


def _find_late_heads(tracks, limits, light, report, findings) -> None:
    """Follow the heads at the speed they can do. A jump in the dark is
    fine when there is time for it before the light comes back."""
    movers = {key: t for key, t in tracks.items() if t.pan is not None}
    report["heads"] = {}
    if not movers:
        return
    aims = np.stack([t.aims for t in movers.values()], axis=1)
    reach = limits.head_deg_per_s / HZ
    late = np.zeros(aims.shape[:2])
    at = aims[0].copy()
    for index, aim in enumerate(aims):
        at += np.clip(aim - at, -reach, reach)
        late[index] = np.abs(aim - at).max(axis=1)
    late = late[light.lead:] * np.stack(
        [t.lit for t in movers.values()], axis=1)
    place = {key: number for number, key in enumerate(movers)}
    for name, members in light.groups.items():
        own = [place[id(f)] for f in members if id(f) in place]
        if not own:
            continue
        behind = late[:, own].max(axis=1)
        runs = _runs(behind > limits.head_late_deg)
        report["heads"][name] = {
            "max_deg_per_s": int(round(max(float(
                tracks[id(f)].speed.max()) for f in members
                if id(f) in place))),
            "late": len(runs)}
        if runs:
            findings.add(
                "late_heads", f"{name}: at {limits.head_deg_per_s:g} degrees "
                f"a second the heads are up to {behind.max():.0f} degrees "
                f"behind while lit", runs, of=[name])


def _find_repeats(light, rig, windows, limits, report, findings) -> None:
    """Each part against the ones before it, over the bars both have."""
    whole = [(label, first, last) for label, first, last in windows
             if light.clock.bounds(label)[0] >= light.start - 1 / HZ
             and light.clock.bounds(label)[1] <= light.end + 1 / HZ]
    pieces = {label: _in_pieces(light, label, rig) for label, *_ in whole}
    report["similar_parts"] = []
    for number, (label, *_frames) in enumerate(whole):
        best = None
        for other, *_frames in whole[:number]:
            if light.clock.beats_per_bar(label) \
                    != light.clock.beats_per_bar(other):
                continue
            alike = _alike(pieces[other], pieces[label])
            if alike is not None and (best is None or alike[0] > best[0]):
                best = (*alike, other)
        if best is None:
            continue
        same, degrees, other = best
        entry = {"part": label, "most_like": other,
                 "same_light": round(same, 2)}
        if degrees is not None:
            entry["heads_differ_deg"] = round(degrees, 1)
        report["similar_parts"].append(entry)
        if same >= limits.same_part and (degrees or 0) < 5:
            findings.add("repeated_part", f"{label} has the same light as "
                         f"{other}", of=[label, other])


def _in_pieces(light, label, rig) -> tuple:
    """Mean colour and position of every lamp in each half beat. Taken
    from the running sum, so that it does not matter where the frames lie
    in the bar."""
    part, clock = light.clock.part(label), light.clock
    edges = [clock.bounds(label)[0]]
    for bar in range(part.num_bars):
        length = clock.structure.get_bars_duration(part, bar, 1)
        count = max(1, round(clock.beats_per_bar(label) * _PIECES))
        edges += list(edges[-1] + length * np.arange(1, count + 1) / count)
    edges = np.array(edges) * HZ - light.first
    widths = np.diff(edges)

    def mean(track):
        total = np.concatenate([[0], np.cumsum(track, dtype=float)])
        return np.diff(np.interp(edges, np.arange(len(total)), total)) \
            / widths
    rgb = np.stack([np.stack([mean(t.rgb[:, c]) for c in range(3)], axis=1)
                    for t in rig], axis=1)
    heads = [np.stack([mean(t.pan), mean(t.tilt)], axis=1)
             for t in rig if t.pan is not None]
    lit = [mean(t.lit) > 0.5 for t in rig if t.pan is not None]
    return rgb, np.stack(heads, axis=1) if heads else None, \
        np.stack(lit, axis=1) if lit else None


def _alike(one, two) -> Optional[tuple]:
    """(0 to 1 for the light, degrees between lit heads or None); None
    when both are dark."""
    size = min(len(one[0]), len(two[0]))
    a, b = one[0][:size], two[0][:size]
    most = np.maximum(a, b).sum()
    if most <= DARK:
        return None
    degrees = None
    if one[1] is not None:
        both = one[2][:size] & two[2][:size]
        if both.any():
            degrees = float(np.abs(
                one[1][:size][both] - two[1][:size][both]).mean())
    return 1 - float(np.abs(a - b).sum() / most), degrees


# -- in words ------------------------------------------------------------

def as_text(report: dict, groups: bool = True) -> str:
    """Short enough to be read: a line for each part and group."""
    out = [f"Light of '{report['song']}', {report['start_s']:g} to "
           f"{report['end_s']:g} s, {report['lamps']} lamps (brightness "
           f"0 to 1, mean of the lamps)"]
    for part in report["parts"]:
        out.append(f"{part['part']} ({part['bars']:g} bars): "
                   + _in_words(part["rig"]))
        if groups:
            out += [f"  {name}: {_in_words(numbers)}"
                    for name, numbers in part["groups"].items()]
    for entry in report.get("similar_parts", ()):
        if entry["same_light"] < _ALIKE:
            continue
        heads = entry.get("heads_differ_deg")
        out.append(f"{entry['part']} is {entry['same_light']:.0%} like "
                   f"{entry['most_like']}"
                   + (f", heads differ by {heads:g} degrees"
                      if heads is not None else ""))
    out.append("Striking:" if report["findings"] else "Nothing striking")
    out += [f"  {finding_text(f)}" for f in report["findings"]]
    return "\n".join(out)


def finding_text(finding: dict) -> str:
    places = [f"{p['start']} to {p['end']}" for p in finding.get("at", ())]
    if finding.get("more"):
        places.append(f"{finding['more']} more, ask for one part to see "
                      f"those in it")
    return f"{finding['code']}: {finding['text']}" \
        + (f" [{', '.join(places)}]" if places else "")


def _in_words(numbers: dict) -> str:
    if not numbers.get("peak"):
        return "dark"
    text = f"{numbers['brightness']:.2f}, peak {numbers['peak']:.2f}"
    if numbers["lit"] < 0.995:
        text += f", lit {numbers['lit']:.0%}"
    text += f", {numbers['changes_per_bar']:g} changes a bar"
    if "on_beat" in numbers:
        text += f" ({numbers['on_beat']:.0%} on the beat)"
    if numbers["colours"]:
        names = [c["name"] for c in numbers["colours"]]
        text += ", " + ", ".join(
            c["name"] + (f" {c['colour']}" if names.count(c["name"]) > 1
                         else "") + f" {c['share']:.0%}"
            for c in numbers["colours"])
    if numbers.get("head_deg_per_s"):
        text += f", heads {numbers['head_deg_per_s']} deg/s"
    if numbers.get("flashes_per_s"):
        text += f", up to {numbers['flashes_per_s']} flashes a second"
    return text
