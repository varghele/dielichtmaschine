"""Which code calculates the light: the prepared table of the whole rig
(utils/frame_table), or the layers one lamp after another ("classic").

The arbiter asks ``frame()`` and calculates the classic way when there is no
table. An error in the table ends it until the
rig changes or the output starts again; the same frame is then made the
classic way. ``LM_LIGHT_ENGINE=classic`` switches the table off.

A changed rig gets a new table. It is made in a thread of its own while the
old one goes on, and takes over between two frames.
"""
import logging
import os
import sys
import threading
import time
from contextlib import contextmanager
from typing import Optional

from utils import user_warnings

logger = logging.getLogger(__name__)

TABLE, CLASSIC = "table", "classic"

#: A new table works ahead for so long before it takes over, in seconds.
WARM_UP_S = 0.1
#: The longest a busy thread keeps its turn while a frame is made, in seconds.
#: Python's own 5 ms are waited for many times in one frame.
SHORT_TURN_S = 20e-6


def light_engine() -> str:
    """The one the user wants."""
    wanted = os.environ.get("LM_LIGHT_ENGINE", "").strip().lower()
    return CLASSIC if wanted == CLASSIC else TABLE


class _ShortTurns:
    """Short turns for all threads, while any output makes a frame."""

    def __init__(self):
        self._lock = threading.Lock()
        self._users = 0
        self._usual = None

    @contextmanager
    def __call__(self):
        with self._lock:
            if not self._users:
                self._usual = sys.getswitchinterval()
                sys.setswitchinterval(SHORT_TURN_S)
            self._users += 1
        try:
            yield
        finally:
            with self._lock:
                self._users -= 1
                if not self._users:
                    sys.setswitchinterval(self._usual)


short_turns = _ShortTurns()


def _rig_of(config, maps, universes):
    """Everything a table is made from that does not change while it plays,
    to tell whether a new one is needed."""
    return (id(config), frozenset(universes),
            [(name, id(m.fixture), {
                k: v for k, v in vars(m).items() if k[0] != "_"
                and k not in ("fixture", "config")})
             for name, m in maps.items()],
            [(id(f), f.type, tuple(f.groups)) for f in config.fixtures],
            [(name, [*map(id, group.fixtures)])
             for name, group in config.groups.items()],
            [*config.universes])


class TableEngine:
    """The tables of one arbiter. ``layers()``: its layers from the bottom to
    the top, and the one that may come next."""

    def __init__(self, layers):
        self._layers = layers
        self._lock = threading.Lock()
        self._built = threading.Condition(self._lock)
        self._rig = self._args = None
        self._number = 0            # of the rig
        self._table = None          # in use; only the output's thread
        self._next = None           # takes over with the next frame
        self._late_error = None     # of prepare(), for the next frame
        self._builder: Optional[threading.Thread] = None
        #: The error that ended the table, until the next try.
        self.error: Optional[Exception] = None

    # -- the rig, from any thread --------------------------------------------

    def set_rig(self, config, maps, universes) -> None:
        """Nothing happens when it is the same as before."""
        try:
            rig = _rig_of(config, maps, universes)
        except Exception as error:      # not a whole project
            self.forget()
            self._failed(error)
            return
        with self._lock:
            if rig == self._rig:
                return
            self._rig = rig
            self._args = config, dict(maps), set(universes)
            self._renew()

    def _renew(self) -> None:
        self._number += 1
        self._next = None
        # The first one is made by the first frame.
        if self._table is not None or self.error is not None:
            self._start_builder()

    def _start_builder(self) -> None:
        if self._builder is None:
            self._builder = threading.Thread(
                target=self._build_beside, name="LightTable", daemon=True)
            self._builder.start()

    def rebuild(self) -> None:
        with self._lock:
            if self._args is not None:
                self._renew()

    def retry(self) -> None:
        """The output starts: an old error no longer counts."""
        with self._lock:
            if self.error is not None and self._args is not None \
                    and self._builder is None:
                self.error = None

    def forget(self) -> None:
        """Another project follows."""
        with self._lock:
            self._rig = self._args = self._table = self._next = None
            self._number += 1
            self.error = self._late_error = None

    def put_away(self) -> None:
        """Nobody asks for frames for a while: free the table. The next
        frame makes a new one."""
        with self._lock:
            self._table = self._next = None
            self._number += 1
            self._late_error = None

    def stage_changed(self) -> None:
        with self._lock:
            tables = self._table, self._next
        for table in tables:
            if table is not None:
                table.stage_changed()

    # -- making tables -------------------------------------------------------

    def _build(self, args):
        from utils.frame_table.table import FrameTable
        config, maps, universes = args
        for attempt in range(3):
            try:
                layers, waiting = self._layers()
                return FrameTable(config, maps, layers, waiting, universes)
            except RuntimeError:        # the window changed a list meanwhile
                if attempt == 2:
                    raise

    def _build_beside(self) -> None:
        while True:
            with self._lock:
                number, args = self._number, self._args
            table = failure = None
            try:
                if args is not None:
                    table = self._build(args)
                    end = time.perf_counter() + WARM_UP_S
                    table.prepare(lambda: time.perf_counter() > end)
            except Exception as error:
                failure = error
            with self._lock:
                if number != self._number:
                    continue            # it changed again
                if failure is not None and self._table is None:
                    self._failed(failure)
                elif failure is not None:
                    # The old table has the old addresses. It ends with the
                    # next frame: its layers take back what they left to it.
                    self._late_error = failure
                self._next = table
                self._builder = None
                self._built.notify_all()
                return

    # -- frames, from the output's thread ------------------------------------

    def ready(self, wait: bool = False) -> bool:
        """Whether there is a table for the next frame; the first one is made
        here. ``wait``: for one that is being made."""
        with self._lock:
            while wait and self._builder is not None:
                self._built.wait()
            if self._table is not None or self._next is not None:
                return True
            if self._args is None or self.error is not None \
                    or self._builder is not None:
                return False
            args, number = self._args, self._number
        table = failure = None
        try:
            table = self._build(args)
        except Exception as error:
            failure = error
        with self._lock:
            if number != self._number:
                # The rig changed meanwhile, or the project is gone.
                if self._args is not None:
                    self._start_builder()
                return False
            self._next = table
        if failure is not None:
            self._failed(failure)
        return table is not None

    def failed(self, error: Exception) -> None:
        """The table made no frame: the classic way until the rig changes or
        the output starts."""
        with self._lock:
            table, self._table = self._table, None
        self._failed(error)
        if table is not None:
            try:
                table.give_back()
            except Exception:
                logger.exception("light table: could not hand over")

    def _failed(self, error: Exception) -> None:
        self.error = error
        logger.error("light table: the classic calculation goes on",
                     exc_info=error)
        user_warnings.warn(
            f"The fast calculation of the light had an error ({error}). The "
            f"output goes on with the older, slower one.",
            category="output", once_key="light-engine")

    def frame(self, now: float, **masters):
        """({universe: 512 bytes} for the 3D view, the same for the lamps),
        or None: calculate it the classic way."""
        error, self._late_error = self._late_error, None
        if error is not None:
            self.failed(error)
        with self._lock:
            new, self._next = self._next, None
        try:
            if new is not None:
                new.follow(self._table)
                self._table, self.error = new, None
            table = self._table
            if table is None:
                return None
            table.set_layers(*self._layers())
            frames = table.frame(now, **masters)
        except Exception as error:
            self.failed(error)
            return None
        if table.outdated:
            table.rig.outdated = False
            self.rebuild()
        return frames

    def prepare(self, until) -> None:
        """Work ahead between two frames."""
        table = self._table
        if table is not None:
            try:
                table.prepare(until)
            except Exception as error:
                self._late_error = error
