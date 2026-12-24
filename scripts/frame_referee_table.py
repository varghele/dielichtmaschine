"""utils/frame_table for the referee (scripts/frame_referee.py):
``--engine scripts.frame_referee_table:Table`` asks the table alone,
``...:Program`` the output of the program with the table in it,
``...:InProcess`` the output process (LM_OUTPUT_PROCESS)."""
from __future__ import annotations

import time

from scripts.frame_referee import Today
from utils.frame_table.busk import LazyManager
from utils.frame_table.table import FrameTable
from utils.timeline_edit_lock import TIMELINE_EDIT_LOCK


class Table(Today):
    #: Time to prepare what comes next, in each frame (seconds).
    AHEAD_S = 0.004
    #: False: edits are not told, it has to notice them itself.
    TELL = True
    def __init__(self, config, song: str):
        super().__init__(config, song)
        make = self.rig.engine._manager_factory
        self.rig.engine._manager_factory = \
            lambda *args: LazyManager(lambda: make(*args))
        self.table = None
        self._renew()

    def _renew(self):
        new = FrameTable(self.rig.config, self.rig.arbiter._fixture_maps,
                         self._layers())
        end = time.perf_counter() + self.AHEAD_S
        new.prepare(lambda: time.perf_counter() > end)
        new.follow(self.table)
        self.table = new

    def _layers(self):
        arbiter = self.rig.arbiter
        return (arbiter._pause_look_layer, arbiter._playback_layer
                or self.rig.player, arbiter._live_layer)

    def edited(self, what, lane=None) -> None:
        super().edited(what, lane)
        if what == "rig":
            self._renew()
        elif self.TELL and what == "blocks":
            with TIMELINE_EDIT_LOCK.of(lane):
                pass
        elif self.TELL and what == "stage":
            self.table.stage_changed()

    def frame(self, position, now):
        rig, arbiter = self.rig, self.rig.arbiter
        if position is None:
            rig.player.stop_playback()
        else:
            rig.position = position
            if arbiter.playback_slot_owner() is None:
                rig.player.output_enabled = True
                rig.player.start_playback()
        self.table.set_layers(self._layers())
        viewer, node = self.table.frame(
            now, floor=bool(arbiter._floor) and not getattr(
                arbiter._playback_layer, "hides_idle_look", False),
            grandmaster=arbiter._grandmaster, dbo=arbiter._dbo,
            blackout=arbiter._blackout, lit=arbiter._lit_fixtures,
            dark=arbiter._dark)
        found = []
        for frame in (node, viewer):
            found.append({
                wire: values for wire, values in (
                    (arbiter._wire_universe(u), v) for u, v in frame.items())
                if wire is not None})
        return tuple(found)

    def after(self) -> None:
        """What the output does between two frames."""
        end = time.perf_counter() + self.AHEAD_S
        self.table.prepare(lambda: time.perf_counter() > end)


class Silent(Table):
    TELL = False


class Program(Today):
    """The output as the program makes it: the table behind the arbiter, told
    of edits the way the window does, the packets taken where they leave."""
    ENGINE = "table"
    AHEAD_S = 0.004

    def edited(self, what, lane=None) -> None:
        if what == "blocks":
            with TIMELINE_EDIT_LOCK.of(lane):
                pass
        super().edited(what, lane)
        if what == "stage":
            self.rig.arbiter.stage_changed()

    def frame(self, position, now):
        found = super().frame(position, now)
        error = self.rig.arbiter._engine.error
        if error is not None:
            raise RuntimeError("the table had an error") from error
        return found

    def after(self) -> None:
        end = time.perf_counter() + self.AHEAD_S
        self.rig.arbiter._engine.prepare(lambda: time.perf_counter() > end)


class InProcess(Program):
    """The window's side and the real output process: project, song, edits and
    Live tab go through the same pipe and messages as in the program."""
    REMOTE = True

    def __init__(self, config, song: str):
        from utils.artnet.output_remote import RemoteOutputArbiter
        RemoteOutputArbiter.OPTIONS = {"by_hand": True}
        RemoteOutputArbiter._loop = lambda self, stop: stop.wait()
        super().__init__(config, song)
        del self.rig.arbiter.start
        self.rig.arbiter.start("referee")

    def after(self) -> None:
        """The process does it by itself."""
