"""Results kept by what they were made from, not by file name or time.

In memory only, and bounded. They are kept as JSON: every caller gets a
copy of its own, and the size is known."""

import dataclasses
import hashlib
import json
import threading
from collections import OrderedDict
from typing import Callable

#: About a hundred full reports.
MAX_BYTES = 16_000_000


class Cache:
    def __init__(self, max_bytes: int = MAX_BYTES):
        self.max_bytes = max_bytes
        self.size = 0
        self._kept: "OrderedDict[str, bytes]" = OrderedDict()
        self._lock = threading.Lock()

    def __contains__(self, key: str) -> bool:
        with self._lock:
            return key in self._kept

    def get(self, key: str, make: Callable[[], object]):
        """What is kept under ``key``, or what ``make`` returns now."""
        with self._lock:
            data = self._kept.get(key)
            if data is not None:
                self._kept.move_to_end(key)
        if data is None:
            data = json.dumps(make()).encode()
            self._keep(key, data)
        return json.loads(data)

    def _keep(self, key, data) -> None:
        with self._lock:
            self.size += len(data) - len(self._kept.pop(key, b""))
            self._kept[key] = data
            while self.size > self.max_bytes:
                _key, old = self._kept.popitem(last=False)
                self.size -= len(old)


def content_key(config, song_name: str, *more) -> str:
    """Of everything the light of a song depends on: rig, stage, song and
    the definitions of the fixtures."""
    from utils.fixture_utils import get_cached_fixture_definitions
    models = {(f.manufacturer, f.model) for f in config.fixtures}
    definitions = get_cached_fixture_definitions(models)
    song = config.songs[song_name]
    return key_of(
        config.fixtures, config.groups, config.universes, config.spots,
        config.look_pool, config.stage_width, config.stage_height,
        config.stage_layers, config.stage_elements, song.name, song.parts,
        song.timeline_data,
        [definitions.get(f"{maker}_{model}")
         for maker, model in sorted(models)], *more)


def key_of(*content) -> str:
    return hashlib.sha256(
        json.dumps(content, default=_plain).encode()).hexdigest()


def _plain(value):
    if dataclasses.is_dataclass(value):
        return {"": type(value).__name__,
                **{f.name: getattr(value, f.name)
                   for f in dataclasses.fields(value)}}
    if isinstance(value, (set, frozenset)):
        return sorted(value, key=repr)
    if isinstance(value, bytes):
        return value.hex()
    raise TypeError(f"no content key for {type(value).__name__}")
