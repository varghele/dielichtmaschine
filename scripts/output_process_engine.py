"""Trial D for the referee: every frame comes out of the output process.

    python scripts/frame_referee.py check FOLDER \\
        --engine scripts.output_process_engine:InProcess

Project, song, edits and Live state go through the same pipe and the same
messages as in the window; only the clock is replaced by the referee's."""
import copy
import pickle

from gui.tabs.live_tab import COLOUR_SWATCHES, LiveState
from riffs.riff_library import RiffLibrary
from timeline.song_structure import SongStructure
from utils.artnet.arbiter import (
    artnet_target_from_config, dark_universes_from_config,
    universe_mapping_from_config)
from utils.artnet.output_process import LIVE_FIELDS
from utils.artnet.output_remote import LaneFeed, OutputProcess


class InProcess:

    def __init__(self, config, song):
        self.output = OutputProcess(capture=True)
        self.riffs = RiffLibrary().riffs
        self.state = LiveState()
        self.state.update_from_config(config.groups)
        send, song = self.output.send, config.songs[song]
        rig = copy.copy(config)
        rig.songs = {}
        send("rig", pickle.dumps(rig, 5))
        for name, value in (
                ("set_target_ip", artnet_target_from_config(config)),
                ("set_dark_universes", dark_universes_from_config(config)),
                ("set_universe_mapping",
                 universe_mapping_from_config(config)),
                ("set_broadcast_mirror", True)):
            send("arbiter", name, value)
        send("surface", list(COLOUR_SWATCHES))
        structure = SongStructure()
        structure.load_from_show_parts(song.parts)
        send("structure", structure)
        self.feed = LaneFeed(send)
        self.feed.set_lanes(song.timeline_data.lanes)
        send("player", True)
        self.live()

    def live(self, **state):
        for name, value in state.items():
            if not hasattr(self.state, name):
                raise AttributeError(f"the Live tab has no {name!r}")
            setattr(self.state, name, value)
        self.output.send(
            "live", {name: getattr(self.state, name) for name in LIVE_FIELDS},
            {key: self.riffs[key]
             for key in set(self.state.intensities.values())}, None)

    def frame(self, position, now):
        self.feed.scan(self.feed.lanes)
        self.output.send("step", position, now)
        return self.output.wait_for("packets")

    def fine_pairs(self):
        self.output.send("fine_pairs")
        return self.output.wait_for("fine_pairs")[0]

    def close(self):
        self.output.close()
