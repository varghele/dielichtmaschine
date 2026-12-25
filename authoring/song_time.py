"""Musical places in a song, to seconds and back.

Blocks are stored in seconds, music is thought of in bars. A place is a
part, a bar and a beat, bars and beats counted from 1. A beat is a quarter
note in every meter, as everywhere in the app: a bar of 6/8 has 3 of them.

Parts that share a name get a number: "Chorus#1", "Chorus#2".
"""

from dataclasses import dataclass, replace
from typing import Dict, List, Union

from authoring.errors import AuthoringError, unknown
from timeline.song_structure import SongStructure

#: Two times closer than this are the same place (float noise of a sum).
SAME_S = 1e-4


@dataclass(frozen=True)
class Place:
    part: str       # label, "" past the end of the song
    bar: int = 1
    beat: float = 1.0

    def __str__(self) -> str:
        if not self.part:
            return "end"
        beat = f"{self.beat:.2f}".rstrip("0").rstrip(".")
        return f"{self.part} {self.bar}.{beat}"


class SongClock:
    """The time grid of a song. Works on copies of the parts: SongStructure
    writes start and length into the ones it is given."""

    def __init__(self, song):
        self.structure = SongStructure()
        self.structure.load_from_show_parts(
            [replace(part) for part in song.parts])
        self.labels = _labels([part.name for part in song.parts])
        self.parts: Dict[str, object] = dict(
            zip(self.labels, self.structure.parts))

    @property
    def duration(self) -> float:
        return self.structure.get_total_duration()

    def beats_per_bar(self, label: str) -> float:
        return self.structure._get_beats_per_bar(self.part(label).signature)

    def part(self, label: str):
        if label in self.parts:
            return self.parts[label]
        same = [name for name in self.labels if name.startswith(f"{label}#")]
        if same:
            raise AuthoringError(
                "ambiguous_part", f"The song has {len(same)} parts named "
                f"'{label}'. Use one of: {', '.join(same)}", same)
        raise unknown("part", label, self.labels)

    def seconds(self, place: Union[float, int, dict, Place]) -> float:
        """Seconds of a place: a number (already seconds), a Place, or
        {"part": ..., "bar": 1, "beat": 1}. {"part": "end"} is the end of
        the song, unless a part has that name."""
        if isinstance(place, bool) or place is None:
            raise AuthoringError("bad_time", _HOW_TO_SAY)
        if isinstance(place, (int, float)):
            # NaN fails this too.
            if not 0 <= place <= self.duration + SAME_S:
                raise AuthoringError(
                    "outside_song", f"{place:g} s is outside the song "
                    f"(0 to {self.duration:.2f} s)")
            return float(place)
        if isinstance(place, dict):
            extra = set(place) - {"part", "bar", "beat"}
            if extra or "part" not in place:
                raise AuthoringError("bad_time", _HOW_TO_SAY)
            if place["part"] == "end" and "end" not in self.parts:
                return self.duration
            place = Place(place["part"], place.get("bar", 1),
                          place.get("beat", 1.0))
        if not isinstance(place, Place):
            raise AuthoringError("bad_time", _HOW_TO_SAY)
        if not place.part:
            return self.duration
        return self._of_place(place)

    def _of_place(self, place: Place) -> float:
        part = self.part(place.part)
        beats = self.beats_per_bar(place.part)
        # Bar "last + 1", beat 1 is the end of the part.
        if isinstance(place.bar, bool) or not isinstance(place.bar, int) \
                or not 1 <= place.bar <= part.num_bars + 1 \
                or (place.bar == part.num_bars + 1 and place.beat != 1):
            raise AuthoringError(
                "outside_part", f"'{place.part}' has the bars 1 to "
                f"{part.num_bars}, not {place.bar}")
        if isinstance(place.beat, bool) \
                or not isinstance(place.beat, (int, float)) \
                or not 1 <= place.beat < beats + 1:
            raise AuthoringError(
                "outside_bar", f"A bar of '{place.part}' has {beats:g} "
                f"beats, counted from 1, not {place.beat}")
        start = part.start_time + self.structure.get_bars_duration(
            part, 0, place.bar - 1)
        if place.beat == 1:
            return start
        bar = self.structure.get_bars_duration(part, place.bar - 1, 1)
        return start + bar * (place.beat - 1) / beats

    def place(self, seconds: float) -> Place:
        """Where a time is. A time on the border of two parts belongs to
        the later one, and one before the song to its beginning."""
        seconds = max(0.0, seconds)
        if seconds >= self.duration - SAME_S:
            return Place("")
        for label, part in self.parts.items():
            end = part.start_time + part.duration
            if seconds >= end - SAME_S:
                continue
            left = max(0.0, seconds - part.start_time)
            beats = self.beats_per_bar(label)
            for bar in range(part.num_bars):
                length = self.structure.get_bars_duration(part, bar, 1)
                if left < length - SAME_S:
                    beat = round(1 + max(0.0, left) / length * beats, 2)
                    if beat >= beats + 1:       # rounded into the next bar
                        beat = beats + 0.99
                    return Place(label, bar + 1, beat)
                left -= length
        return Place("")

    def bounds(self, label: str):
        """(start, end) of a part in seconds."""
        part = self.part(label)
        return part.start_time, part.start_time + part.duration

    # -- beats of a part, for what moves from one part to another ----------

    def beats_in(self, label: str) -> float:
        return self.part(label).num_bars * self.beats_per_bar(label)

    def beat_at(self, label: str, seconds: float) -> float:
        """Beats since the start of the part."""
        left = seconds - self.bounds(label)[0]
        per_bar = self.beats_per_bar(label)
        lengths = self._bar_lengths(label)
        for bar, length in enumerate(lengths):
            if left < length or bar == len(lengths) - 1:
                return (bar + left / length) * per_bar
            left -= length
        return 0.0

    def at_beat(self, label: str, beats: float) -> float:
        per_bar = self.beats_per_bar(label)
        lengths = self._bar_lengths(label)
        bar = min(int(beats / per_bar), len(lengths) - 1)
        return self.bounds(label)[0] + sum(lengths[:bar]) \
            + (beats / per_bar - bar) * lengths[bar]

    def _bar_lengths(self, label: str) -> List[float]:
        part = self.part(label)
        return [self.structure.get_bars_duration(part, bar, 1)
                for bar in range(part.num_bars)]


_HOW_TO_SAY = ('A time is a number of seconds or '
               '{"part": "Chorus", "bar": 1, "beat": 1}')


def _labels(names: List[str]) -> List[str]:
    """Each name once; repeated ones numbered, never onto a name that a
    part really has."""
    taken = {name for name in names if names.count(name) == 1}
    counters: Dict[str, int] = {}
    labels = []
    for name in names:
        if names.count(name) == 1:
            labels.append(name)
            continue
        while True:
            counters[name] = counters.get(name, 0) + 1
            label = f"{name}#{counters[name]}"
            if label not in taken:
                break
        taken.add(label)
        labels.append(label)
    return labels
