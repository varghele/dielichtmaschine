"""Looks after the project file while it is open, on a thread of its own.

Other programs (the MCP server, a sync folder, a second window) may write the
file, and they need to know that it is open here. So one thread, for as long
as the window lives,

- looks every two seconds whether the file holds something else than this
  window last read or wrote, and
- writes the marker file that says what is open and whether it has unsaved
  changes (:class:`utils.project_file.OpenMarker`).

It asks for the state of the file instead of using QFileSystemWatcher, which
loses a file that is replaced by a rename and hears nothing of changes on
network folders. A look is one ``stat``; the content is read only when that
differs. Free of Qt: nothing here can touch a widget, and a network folder
that hangs keeps only this thread waiting."""

import logging
import os
import threading
import time
from typing import Optional

from utils.project_file import OpenMarker, SeenFile, content_hash

logger = logging.getLogger(__name__)

LOOK_EVERY = 2.0        # seconds
#: Some file systems count time in steps of 2 s. A file written this recently
#: is read again, it may have changed without a new time.
_STILL_FRESH = 3.0


class ProjectWatch(SeenFile):

    def __init__(self, marker: Optional[OpenMarker] = None,
                 every: float = LOOK_EVERY):
        super().__init__()
        self._marker = marker or OpenMarker()
        self._every = every
        self._wake = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._ended = False
        # Both are replaced as a whole, never changed: the window and the
        # thread read them without a lock.
        self._target = (None,)          # what to look at
        self._found = (None, None)      # (target, hash of its content)
        self._open = (None, False)      # what the marker should say

    # -- called by the window ---------------------------------------------

    def remember(self, path: Optional[str], seen: Optional[str] = None):
        super().remember(path, seen)
        # A new target: what the thread read before this save is old.
        self._target = (self._path,)
        self._start()

    def tell(self, path: Optional[str], unsaved: bool) -> None:
        """What the marker should say. Cheap, for every tick."""
        if self._open != (path, unsaved):
            self._open = (path, unsaved)
            self._start()

    def other_content(self, path: Optional[str]) -> Optional[str]:
        """The hash of the content somebody else gave the file, None when it
        is as this window knows it. Only what the thread saw last."""
        target, found = self._found
        if not path or self._hash is None or target is not self._target \
                or os.path.abspath(path) != self._path:
            return None
        return found if found != self._hash else None

    def close(self) -> None:
        """The window closes: no more looks, the marker goes."""
        self._ended = True
        self._wake.set()
        if self._thread is not None:
            self._thread.join(1.0)      # not for a network that hangs
        self._marker.close()

    # -- the thread -------------------------------------------------------

    def _start(self) -> None:
        if self._ended:
            return
        self._wake.set()
        if self._thread is None and (self._path or self._open[0]):
            self._thread = threading.Thread(
                target=self._run, name="project-watch", daemon=True)
            self._thread.start()

    def _run(self) -> None:
        shown = state = target = None
        while not self._ended:
            self._wake.clear()
            try:
                if self._open is not shown:
                    # Once per change: on a read-only disk there is no
                    # marker, and no complaint every two seconds.
                    shown = self._open
                    self._marker.show(*shown)
                if self._target is not target:
                    target, state = self._target, None
                state = self._look(target, state)
            except Exception:
                logger.exception("Watching the project file")
            self._wake.wait(self._every)

    def _look(self, target, state):
        """Read the file if it is not in ``state`` any more; returns the
        state to compare with next time."""
        path = target[0]
        if path is None:
            return None
        try:
            stat = os.stat(path)
        except OSError:
            return state        # deleted or out of reach: nothing to report
        now = (stat.st_mtime_ns, stat.st_size, stat.st_ino)
        if now == state:
            return state
        content = content_hash(path)
        if content is None:
            return None
        self._found = (target, content)
        fresh = abs(time.time() - stat.st_mtime) < _STILL_FRESH
        return None if fresh else now
