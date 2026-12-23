"""A computer with MIDI ports made of Python (utils/midi/ports.py)."""


class FakeBoard:
    """One plugged-in device: what it was sent, and keys to press."""

    def __init__(self, name):
        self.name = name
        self.received = None        # callback of the opened input
        self.sent = []              # messages the app sent

    def send_to_app(self, *data):
        if self.received is not None:
            self.received(bytes(data))

    def note(self, number, value=127, channel=1):
        self.send_to_app(0x90 | channel - 1, number, value)

    def cc(self, number, value, channel=1):
        self.send_to_app(0xB0 | channel - 1, number, value)

    def take(self):
        """The messages since the last call."""
        sent, self.sent = self.sent, []
        return sent


class FakePort:
    def __init__(self, board, is_input=False):
        self.board, self.is_input = board, is_input

    def send(self, data):
        self.board.sent.append(bytes(data))

    def close(self):
        if self.is_input:
            self.board.received = None


class FakePorts:
    def __init__(self, *names):
        self.boards = {name: FakeBoard(name) for name in names}
        self.busy = set()

    def plug(self, name):
        self.boards[name] = FakeBoard(name)
        return self.boards[name]

    def unplug(self, name):
        del self.boards[name]

    def inputs(self):
        return list(self.boards)

    outputs = inputs

    def open_input(self, name, received):
        if name in self.busy:
            raise RuntimeError("in use")
        self.boards[name].received = received
        return FakePort(self.boards[name], is_input=True)

    def open_output(self, name):
        return FakePort(self.boards[name])
