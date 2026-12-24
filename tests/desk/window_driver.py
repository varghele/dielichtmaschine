"""Runs the real app on a virtual screen, clicks through it and plays a song.

    window_driver.py <project> <result folder>

Runs inside the sandbox under xvfb-run, with real OpenGL (software rendered),
real widgets and the real ArtNet sender. Takes a picture of every tab, keeps
what arrives at the stand-in node and writes ``result.json``.
"""

import json
import os
import socket
import sys
import threading
import time
import traceback

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))))

NODE = "127.0.0.2"
TABS = ["universes", "fixtures", "stage", "structure", "timeline", "auto",
        "live", "midi"]


class Node(threading.Thread):
    """Keeps every ArtNet frame that arrives."""

    def __init__(self):
        super().__init__(daemon=True)
        self.socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.socket.bind((NODE, 6454))
        self.frames = []
        self.start()

    def run(self):
        while True:
            data = self.socket.recv(2048)
            if data[8:10] == b"\x00\x50":
                self.frames.append((time.monotonic(), data[18:]))


class Board:
    """An APC mini mk2 made of virtual MIDI ports, where there is MIDI.

    Every program sees the ports of all others, so the name carries the
    process number and this window looks at no other board: drivers run side
    by side under ``-n`` and would answer each other's keys."""

    NAME = f"APC mini mk2 APC mini mk2 Contr {os.getpid()}"

    def __init__(self):
        self.lights = []
        self.out = None
        try:
            import rtmidi
            from utils.midi.ports import RtMidiPorts
            useful = RtMidiPorts._useful
            RtMidiPorts._useful = staticmethod(
                lambda names: [n for n in useful(names) if self.NAME in n])
            self.back = rtmidi.MidiIn(name=self.NAME)
            self.back.open_virtual_port(self.NAME)
            self.back.ignore_types(sysex=False)
            self.back.set_callback(
                lambda event, _data: self.lights.append(bytes(event[0])))
            self.out = rtmidi.MidiOut(name=self.NAME)
            self.out.open_virtual_port(self.NAME)
        except Exception as error:
            print("no virtual MIDI:", error)

    def close(self):
        for port in (self.out, self.back):
            port.close_port()
            port.delete()


def main(project, folder):
    from PyQt6.QtCore import QPoint, Qt
    from PyQt6.QtTest import QTest
    from PyQt6.QtWidgets import QApplication
    from gui import MainWindow
    from gui.fonts import register_brand_fonts
    from gui.theme_manager import ThemeManager
    from utils.app_logging import setup_logging

    app = QApplication([])
    setup_logging()
    errors = []
    sys.excepthook = lambda *error: errors.append(
        "".join(traceback.format_exception(*error)))
    register_brand_fonts()
    ThemeManager().apply(app, "dark")
    node = Node()
    board = Board()
    window = MainWindow()
    window.resize(1600, 1000)
    window.show()
    window.open_project_on_launch(project)
    result = {"errors": errors, "platform": app.platformName()}

    def wait_for(condition, seconds=20):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if condition():
                return True
            QTest.qWait(50)
        return False

    def click(widget):
        assert widget.isVisible() and widget.isEnabled(), widget
        QTest.mouseClick(widget, Qt.MouseButton.LeftButton,
                         pos=QPoint(widget.width() // 2, widget.height() // 2))

    def picture(name):
        app.primaryScreen().grabWindow(window.winId()).save(
            os.path.join(folder, name + ".png"))

    def three_d(name):
        """How many points of the 3D view are orange, as the light is in
        the demo song."""
        engine = window.shows_tab.embedded_visualizer._engine
        image = engine.grabFramebuffer()
        image.save(os.path.join(folder, name + ".png"))
        points = (image.pixelColor(x, y) for x in range(0, image.width(), 2)
                  for y in range(0, image.height(), 2))
        return sum(p.red() > p.blue() + 25 for p in points)

    result["loaded"] = wait_for(lambda: window.config.songs)
    for index, name in enumerate(TABS):
        window.tabWidget.setCurrentIndex(index)
        QTest.qWait(700)
        picture(name)

    if board.out is not None:
        midi = window.midi_tab.midi
        key = "akai-apc-mini-mk2"
        result["midi connected"] = wait_for(lambda: midi.connected(key), 5)
        window.tabWidget.setCurrentIndex(TABS.index("live"))
        dbo = next(c for c in midi.board(key).controls
                   if midi.function_of(key, c) == "dbo")
        state, number = window.live_tab.state, dbo.address[2]
        for name, value in (("on", 1), ("off", 0)):
            board.lights.clear()
            board.out.send_message([0x90, number, 127])
            board.out.send_message([0x80, number, 0])
            result["midi dbo " + name] = wait_for(
                lambda: state.dbo == bool(value)
                and bytes((0x90, number, value)) in board.lights, 5)
        board.lights.clear()

    window.tabWidget.setCurrentIndex(TABS.index("timeline"))
    QTest.qWait(300)
    shows = window.shows_tab
    result["gl"] = shows.embedded_visualizer._engine.isValid()
    result["frames before output"] = len(node.frames)
    click(window.artnet_toggle_btn)
    click(shows.play_btn)
    started = time.monotonic()
    QTest.qWait(2500)
    # The demo song is quiet up to 0:10 and loud after it.
    result["3d quiet"] = three_d("3d-quiet")
    QTest.qWait(8500)
    result["3d loud"] = max(three_d(f"3d-loud-{n}")
                            for n in range(4) if not QTest.qWait(150))
    picture("playing")
    result["playing"] = shows.is_playing
    result["position"] = shows._get_current_position()
    result["song time"] = time.monotonic() - started
    click(shows.stop_btn)
    QTest.qWait(300)
    result["stopped"] = not shows.is_playing
    played = [(at - started, data) for at, data in node.frames
              if at >= started + 0.5]

    # A look over all groups: it moves in the 3D view and on the wire.
    live = window.live_tab
    window.tabWidget.setCurrentIndex(TABS.index("live"))
    live.select_all()
    live.touch("colour", "red_cyan")
    live.touch("look", "wave")
    QTest.qWait(300)
    picture("live-look")
    window.tabWidget.setCurrentIndex(TABS.index("timeline"))
    QTest.qWait(500)
    begun = len(node.frames)
    looks = result["3d look"] = []
    # The colours change places once in two seconds, whatever the pace of
    # the pictures.
    wait_for(lambda: looks.append(three_d(f"3d-look-{len(looks) % 4}"))
             or max(looks) > min(looks) + 200, 8)
    QTest.qWait(1000)
    result["different look frames"] = len(
        {data for _, data in node.frames[begun:]})
    live.state.release_all()
    QTest.qWait(300)

    # Settings > Faster 3D view: same picture, there and back.
    live.select_all()
    live.touch("colour", "red")
    QTest.qWait(500)
    engine = shows.embedded_visualizer._engine
    switch = window.actionFasterLamps
    result["lamps drawn by"] = []
    for name in ("before", "faster", "back"):
        image = engine.grabFramebuffer()
        image.save(os.path.join(folder, f"3d-{name}.png"))
        result["lamps drawn by"].append(type(engine.fixture_manager).__name__)
        switch.trigger()
        QTest.qWait(500)
    if switch.isChecked():
        switch.trigger()
    live.state.release_all()
    QTest.qWait(300)
    result["frames"] = len(played)
    result["different frames"] = len({data for _, data in played})
    click(window.artnet_toggle_btn)
    QTest.qWait(500)
    count = len(node.frames)
    result["last frame is dark"] = not any(node.frames[-1][1])
    QTest.qWait(500)
    result["silent after output off"] = len(node.frames) == count
    from utils import user_warnings
    result["warnings"] = [str(w) for w in user_warnings.get_log().entries()]
    window.close()
    QTest.qWait(300)
    result["closed"] = not window.isVisible()
    if board.out is not None:
        result["midi dark"] = wait_for(lambda: len(board.lights) > 50, 5)
        board.close()
    with open(os.path.join(folder, "result.json"), "w") as f:
        json.dump(result, f, indent=1)


if __name__ == "__main__":
    main(*sys.argv[1:])
