# utils/timecode/runner.py
"""The setlist obeys the timecode (docs/ltc-plan.md phase 3, policy
layer).

`SetlistTimecodeRunner` maps a chase position onto the setlist's SMPTE
windows and issues transport commands. It is pure policy: the
transport is a small adapter the shell implements (`load_song`,
`play_at`, `seek`, `stop`, `position`, `playing_song`), durations come
from an injected callable, and `update(t)` is driven by the shell's
tick - so the whole thing tests against fakes, no Qt anywhere.

Policy (settled in the plan):
- Entries with ``trigger.mode == "smpte"`` and a parseable timecode
  make windows ``[start, start + duration)``; everything else is
  invisible here. Overlaps resolve latest-start-wins (warned once).
- T inside a window: fire that song at ``T - start`` (mid-song joins
  are normal); once playing, drift within the threshold is left
  alone, larger drift is ONE seek per update. If the song is not
  playing (another song was picked or started, or it ran out on its
  own clock and the desk rolls it again) it is loaded and started
  again, except in its last moments: there it finished a little ahead
  of the timecode.
- T outside every window: stop (the arbiter idle floor shows; pause
  looks are v1.8).
- Setlist edits (``rebuild()``) apply from the next song on: the
  running one keeps the window it was started in, wherever its entry
  went, and is followed under a new name. Its new start time counts once
  the timecode has left both windows.
- T is None (no signal beyond freewheel): DO NOTHING - a dropped
  cable must never black out a gig. The show keeps running on its own
  clock until timecode returns.
"""

import logging
from typing import Callable, List, Optional, Tuple

from .tc import FrameRate, Timecode

logger = logging.getLogger(__name__)

# Two 25 fps frames: drift below this is jitter, not error.
DEFAULT_RESYNC_THRESHOLD_S = 0.08

# A song may finish ahead of its window by the drift left alone plus one
# tick; with less than this to go it is not started again.
MIN_RESUME_S = 0.25


Window = Tuple[float, float, str, object]


class SetlistTimecodeRunner:
    """Chase position in, transport commands out."""

    def __init__(self, setlist, transport,
                 duration_of: Callable[[str], float],
                 rate: FrameRate,
                 resync_threshold_s: float = DEFAULT_RESYNC_THRESHOLD_S):
        """
        Args:
            setlist: config.models.Setlist (entries are read live on
                rebuild(), so edits during a session can be picked up).
            transport: adapter with load_song(name) / play_at(s) /
                seek(s) / stop() / position() -> float /
                playing_song() -> name or None.
            duration_of: song name -> duration in seconds (the shell
                answers from the song's structure).
            rate: the FrameRate the entry timecodes are written in
                (from the detected incoming rate).
        """
        self.setlist = setlist
        self.transport = transport
        self.duration_of = duration_of
        self.rate = rate
        self.resync_threshold_s = resync_threshold_s

        # (start, end, song, setlist entry)
        self.windows: List[Window] = []
        self.skipped: List[str] = []       # entries with broken timecodes
        self._current: Optional[str] = None
        self._playing: Optional[Window] = None    # what _current runs in
        self._held: Optional[Window] = None       # the same, after an edit
        self._initialized = False
        self.rebuild()

    # -- window table ------------------------------------------------------

    def rebuild(self) -> None:
        """Recompute the window table from the setlist, around the song
        that runs."""
        windows: List[Window] = []
        self.skipped = []
        for entry in self.setlist.entries:
            if entry.trigger.mode != "smpte":
                continue
            try:
                start = Timecode.parse(entry.trigger.timecode,
                                       self.rate).to_seconds()
            except ValueError:
                self.skipped.append(entry.song)
                logger.warning(
                    "Setlist entry %r has an unparseable SMPTE start "
                    "%r; it will not fire", entry.song,
                    entry.trigger.timecode)
                continue
            duration = max(0.0, float(self.duration_of(entry.song)))
            windows.append((start, start + duration, entry.song, entry))
        windows.sort(key=lambda w: w[0])
        for (s0, e0, n0, _), (s1, _, n1, _) in zip(windows, windows[1:]):
            if s1 < e0:
                logger.warning(
                    "SMPTE windows overlap: %r (until %.2fs) and %r "
                    "(from %.2fs) - the later start wins while both "
                    "are open", n0, e0, n1, s1)
        self.windows = windows
        if self._playing is not None:
            self._hold_playing()

    def _hold_playing(self) -> None:
        start, end, _, entry = self._playing
        duration = float(self.duration_of(entry.song))
        if duration <= 0.0:
            self._playing = self._held = None     # the song is gone
            return
        self._current = entry.song                # follows a rename
        self._playing = self._held = (
            start, max(end, start + duration), entry.song, entry)

    def _release_held(self, t: float) -> None:
        """Back to the table once ``t`` left the running song's window,
        and the new one of its entry: that would play its end again."""
        start, end, _, entry = self._held
        if not start <= t < end and not any(
                s <= t < e for s, e, _, other in self.windows
                if other is entry):
            self._held = None

    def _window_at(self, t: float) -> Optional[Window]:
        """The window ``t`` is in. Overlaps: latest start wins."""
        windows = self.windows
        if self._held is not None:
            windows = sorted(
                [w for w in windows if w[3] is not self._held[3]]
                + [self._held], key=lambda w: w[0])
        hit = None
        for window in windows:
            if window[0] <= t < window[1]:
                hit = window              # later windows overwrite
        return hit

    def resolve(self, t: float) -> Optional[Tuple[str, float]]:
        """The (song, position-in-song) for chase position ``t``, or
        None between windows."""
        window = self._window_at(t)
        return None if window is None else (window[2], t - window[0])

    # -- the tick -----------------------------------------------------------

    @property
    def current_song(self) -> Optional[str]:
        return self._current

    def update(self, t: Optional[float]) -> None:
        """Called by the shell's tick with the chase position (None =
        no signal)."""
        if t is None:
            return  # hold the show on its own clock; never go dark

        if self._held is not None:
            self._release_held(t)
        window = self._playing = self._window_at(t)
        if window is None:
            if self._current is not None or not self._initialized:
                # Outside every window: nothing should play. The
                # first-update stop also silences whatever manual
                # playback was running when the chase was armed.
                self.transport.stop()
                self._current = None
            self._initialized = True
            return
        self._initialized = True

        name, song_pos = window[2], t - window[0]
        if name != self._current:
            self.transport.load_song(name)
            self.transport.play_at(song_pos)
            self._current = name
            return

        if self.transport.playing_song() != name:
            if self.duration_of(name) - song_pos >= MIN_RESUME_S:
                logger.info("LTC chase resumes %r at %.3fs", name, song_pos)
                self.transport.load_song(name)
                self.transport.play_at(song_pos)
            return

        drift = self.transport.position() - song_pos
        if abs(drift) > self.resync_threshold_s:
            logger.info("LTC chase resync: drift %+.3fs on %r",
                        drift, name)
            self.transport.seek(song_pos)
