"""How bright some parts of a song are before and after an edit, from few
frames: quick enough for every edit. analysis/measures.py takes them all."""

import copy
from typing import Dict, List, Tuple

import numpy as np

from analysis.lamps import lamp_light
from analysis.sampler import Sampler
from authoring.errors import AuthoringError
from authoring.handles import lanes_of
from authoring.song_time import SAME_S, SongClock
from utils.artnet.dmx_manager import channel_map_of

#: Frames for all parts together, and for one of them.
_FRAMES, _MOST, _LEAST = 240, 32, 8
#: Spreads the frames so that they do not fall into step with the beat.
_GOLDEN = 0.6180339887


def brightness_moved(config, song_name: str, before
                     ) -> List[Tuple[str, float, float]]:
    """[(part, brightness then, now)] of the parts whose blocks are not
    those of the song ``before``; the mean of the rig as in measures.py.
    Empty when it cannot be told."""
    now = config.songs[song_name]
    if SongClock(before).labels != SongClock(now).labels:
        return []
    labels = [label for label in SongClock(now).labels
              if _light_in(before, label) != _light_in(now, label)]
    if not labels:
        return []
    old = copy.copy(config)
    old.songs = {song_name: before}
    try:
        was, is_ = (_brightness(one, song_name, labels)
                    for one in (old, config))
    except AuthoringError:
        return []
    return [(label, was[label], is_[label]) for label in labels]


def _light_in(song, label) -> list:
    low, high = SongClock(song).bounds(label)
    return [(lane.fixture_targets, lane.muted, lane.solo, [
        envelope.to_dict() for envelope in lane.light_blocks
        if envelope.start_time < high - SAME_S
        and envelope.end_time > low + SAME_S]) for _h, lane in lanes_of(song)]


def _brightness(config, song_name, labels) -> Dict[str, float]:
    sampler = Sampler(config, song_name)
    count = min(_MOST, max(_LEAST, _FRAMES // len(labels)))
    frames = {}
    for label in labels:
        low, high = sampler.clock.bounds(label)
        for number in range(count):
            at = sampler.at(low + (high - low) * (
                (number + 0.5) * _GOLDEN % 1))
            for universe, values in at.items():
                frames.setdefault(universe, []).append(
                    np.frombuffer(bytes(values), np.uint8))
    frames = {universe: np.stack(rows) for universe, rows in frames.items()}
    fixtures = {id(f): f for members in sampler.groups.values()
                for f in members}
    lamps = [lamp for f in fixtures.values() if (lamp := lamp_light(
        f, channel_map_of(sampler.manager.fixture_maps, f),
        frames[f.universe])) is not None]
    if not lamps:
        return dict.fromkeys(labels, 0.0)
    level = np.mean([lamp.rgb.max(axis=2).mean(axis=1) for lamp in lamps],
                    axis=0).reshape(len(labels), count).mean(axis=1)
    return dict(zip(labels, map(float, level)))
