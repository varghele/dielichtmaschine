"""The one lock between timeline edits and the playback frame.

Show playback renders on the output arbiter's thread (44 Hz) and reads
the live lane blocks, while the timeline UI edits the same blocks on the
UI thread. A drag shifts a block's start, its end and every sub-block in
separate statements; a frame rendered between two of them saw a torn
interval (start moved, end not yet; siblings half-shifted) and output
one wrong frame, often a block_ended + block_started restart.

Playback holds this lock while it schedules and computes a frame; every
UI path that changes blocks holds it for the mutation only (float math, a few
microseconds, so the UI waits at most one frame). Keep the critical
sections free of Qt calls and of the controller's own ``_render_lock``:
render takes ``_render_lock`` first, so taking them the other way round
here would deadlock.

The lock is also how playback hears of an edit (utils/frame_table keeps
what it calculated from the blocks):

    with TIMELINE_EDIT_LOCK.of(lane):       blocks of this runtime lane
    with TIMELINE_EDIT_LOCK:                blocks of any lane
    with TIMELINE_EDIT_LOCK.reading():      playback, no edit

Name the lane where it is known: otherwise all blocks are compared.
Reentrant, so a locked helper may call another; inside of ``of`` and
``reading`` a plain ``with`` adds nothing.
"""

import threading
from collections import deque
from contextlib import contextmanager


class TimelineEditLock:
    #: Edits that are remembered one by one.
    KEPT = 64

    def __init__(self):
        self._lock = threading.RLock()
        self._inside = []               # of the thread that holds the lock
        self._lanes = deque(maxlen=self.KEPT)
        #: How many edits there have been.
        self.edits = 0

    @contextmanager
    def _hold(self, tell: bool, lane=None):
        with self._lock:
            self._inside.append(tell)
            try:
                yield self
            finally:
                self._inside.pop()
                if tell:
                    self._lanes.append(lane)
                    self.edits += 1

    def of(self, lane):
        return self._hold(True, lane)

    def reading(self):
        return self._hold(False)

    def __enter__(self):
        self._lock.acquire()
        self._inside.append(not self._inside)
        return self

    def __exit__(self, *_error):
        if self._inside.pop():
            self._lanes.append(None)
            self.edits += 1
        self._lock.release()

    def edited_since(self, number: int):
        """The lanes edited after the edit ``number``, each once; None when
        it may be any."""
        count = self.edits - number
        if count <= 0:
            return []
        if count > len(self._lanes):
            return None
        lanes = {id(lane): lane for lane in list(self._lanes)[-count:]}
        return None if id(None) in lanes else list(lanes.values())


TIMELINE_EDIT_LOCK = TimelineEditLock()
