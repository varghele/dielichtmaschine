"""The light of a song, frame by frame, as DMX values.

The same way OfflineRenderer gets the light for stills and videos: the
program's own DMXManager, with the stage planes set. So it is what the
timeline plays, without grandmaster, Live tab and the axis conversion that
real heads get on the wire."""

import math
import time
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Sequence

import numpy as np

from authoring.errors import AuthoringError, unknown
from authoring.outline import find_song
from authoring.song_time import SongClock
from config.models import audible_lanes
from utils.artnet.dmx_manager import DMXManager, channel_map_of
from utils.project_check import usable_tempo
from utils.target_resolver import resolve_targets_unique, validate_targets

#: The rate of the real output. Strobes need every frame of it.
HZ = 44


@dataclass
class Light:
    song: str
    clock: SongClock
    first: int                      # number of the first frame
    count: int
    frames: Dict[int, np.ndarray]   # universe -> (lead + count, 512) bytes
    groups: Dict[str, list]         # the groups asked for -> their fixtures
    maps: Dict[int, object]         # id of a fixture -> its channel map
    lead: int = 0                   # frames in front of the first one

    @property
    def start(self) -> float:
        return self.first / HZ

    @property
    def end(self) -> float:
        return (self.first + self.count) / HZ


def clock_of(song) -> SongClock:
    """The time grid, or an error that says what the song lacks."""
    if not song.parts:
        raise AuthoringError("no_parts", f"The song '{song.name}' has no "
                             f"parts, so no length. Set its parts first")
    bad = [part.name for part in song.parts if not usable_tempo(part.bpm)]
    if bad:
        raise AuthoringError("bad_tempo", "No usable tempo in the parts: "
                             + ", ".join(bad))
    return SongClock(song)


class Sampler:
    """The light of one song at any time. Frames do not depend on each
    other, so a time can be asked for alone."""

    def __init__(self, config, song_name: str,
                 groups: Optional[Sequence[str]] = None):
        from autogen.spatial import compute_stage_planes
        from utils.fixture_utils import get_cached_fixture_definitions
        self.config = config
        self.song = find_song(config, song_name)
        self.clock = clock_of(self.song)
        for name in groups or ():
            if name not in config.groups:
                raise unknown("group", name, config.groups)
        self.groups = {name: list(group.fixtures)
                       for name, group in config.groups.items()
                       if groups is None or name in groups}
        self.manager = DMXManager(
            config, get_cached_fixture_definitions(
                {(f.manufacturer, f.model) for f in config.fixtures}),
            self.clock.structure)
        self.manager.set_stage_planes(
            {plane.name: plane for plane in compute_stage_planes(config)})
        self._lanes = self._lanes_on(
            None if groups is None else
            {id(f) for members in self.groups.values() for f in members})

    def _lanes_on(self, wanted) -> List[tuple]:
        """Every lane that lights one of the wanted fixtures, with all of
        its own: an effect counts them."""
        data = self.song.timeline_data
        found = []
        for number, lane in enumerate(audible_lanes(data.lanes) if data
                                      else ()):
            # Unknown targets are the business of the check of the song.
            fixtures = resolve_targets_unique(
                [t for t in lane.fixture_targets
                 if not validate_targets([t], self.config)], self.config)
            if fixtures and (wanted is None or any(
                    id(f) in wanted for f in fixtures)):
                found.append((f"{number}", fixtures, lane.light_blocks))
        return found

    def at(self, seconds: float) -> Dict[int, bytearray]:
        """{universe: 512 values}, good until the next call."""
        self.manager.clear_active_blocks()
        for key, fixtures, blocks in self._lanes:
            self.manager.schedule_lane(key, fixtures, blocks, seconds)
        self.manager.update_dmx(seconds)
        return self.manager.dmx_state

    def sample(self, start: float = 0.0, end: Optional[float] = None,
               progress: Optional[Callable[[int, int], None]] = None,
               lead_s: float = 0.0) -> Light:
        """Every frame from ``start`` up to ``end``. The frames of a part
        of the song are the same ones as in the whole song. ``progress``
        is called with (done, all) once per second of the song; to cancel,
        raise an exception in it. ``lead_s``: so much from before the
        start, as far as the song goes back."""
        duration = self.clock.duration
        end = duration if end is None else min(end, duration)
        first = math.ceil(max(0.0, start) * HZ - 1e-6)
        count = math.floor(end * HZ + 1e-6) - first
        if count <= 0:
            raise AuthoringError(
                "empty_range", f"Nothing to look at between {start:.2f} s "
                f"and {end:.2f} s")
        lead = min(first, round(lead_s * HZ))
        frames = {universe: np.zeros((lead + count, 512), np.uint8)
                  for universe in self.manager.dmx_state}
        for index in range(lead + count):
            if progress and index % HZ == 0:
                progress(index, lead + count)
            for universe, values in self.at(
                    (first - lead + index) / HZ).items():
                frames[universe][index] = np.frombuffer(values, np.uint8)
        maps = {id(f): channel_map_of(self.manager.fixture_maps, f)
                for members in self.groups.values() for f in members}
        return Light(self.song.name, self.clock, first, count, frames,
                     self.groups, maps, lead)

    def estimate_seconds(self, start: float = 0.0,
                         end: Optional[float] = None) -> float:
        """About how long :meth:`sample` will take here, from a few
        frames spread over the range. The first look at a block fills
        caches, so each is asked twice and only the second one counts for
        all frames."""
        end = self.clock.duration if end is None else end
        times = [start + (end - start) * step / 16 for step in range(16)]
        spent = []
        for _round in range(2):
            begun = time.perf_counter()
            for seconds in times:
                self.at(seconds)
            spent.append(time.perf_counter() - begun)
        return spent[0] + spent[1] / len(times) * (end - start) * HZ
