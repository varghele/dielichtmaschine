"""The default layout of a MIDI board: what its controls do before the
user has changed anything, filled from the groups of the project."""

from typing import Dict, List, Sequence

from config.models import MIDI_PAGES, MidiBoardMap
from gui.midi.functions import LEVEL, Functions
from utils.midi.boards import Board, Control


def paged(control: Control) -> bool:
    """Pads have pages. All other controls do the same on every page."""
    return control.kind == "pad"


def _rows(items: Sequence[str], width: int) -> List[List[str]]:
    return [list(items[i:i + width]) for i in range(0, len(items), width)]


def _strips(controls) -> List[List[Control]]:
    """The blocks of the board, from top to bottom; a wide block of
    several lines is one strip per line."""
    blocks: Dict[str, List[Control]] = {}
    for control in controls:
        blocks.setdefault(control.id.split(".")[0], []).append(control)
    groups: Dict[tuple, List[Control]] = {}
    for name, block in blocks.items():
        wide = len({round(c.x, 1) for c in block}) >= 4
        for control in block:
            groups.setdefault((name, round(control.y, 1) if wide else 0),
                              []).append(control)
    return sorted(groups.values(), key=lambda g: (min(c.y for c in g),
                                                  min(c.x for c in g)))


def default_layout(board: Board, functions: Functions) -> MidiBoardMap:
    ids = {section.id: [f.id for f in section.functions]
           for section in functions.sections}

    def of(section, *kinds):
        return [i for i in ids.get(section, ())
                if not kinds or i.partition(":")[0] in kinds]

    layout = MidiBoardMap()
    usable = [c for c in board.controls if not c.fixed]
    pads = [c for c in usable if paged(c)]
    strips = _strips(c for c in usable if not c.is_level and not paged(c))
    selects = [*of("select", "select"), "select_all"]
    # Selecting comes first: without it nearly nothing else does a thing.
    wide = [s for s in strips if len({round(c.x, 1) for c in s}) >= 4]
    select_on_pads = bool(pads) and not wide
    if pads:
        _pads(layout, pads, of, selects if select_on_pads else [])
    commands = ["dbo", "strobe", "strobe_kill", "hold_look", "release_all",
                "tap", "go", "clear_selection",
                "blackout"]
    rest = [s for s in strips if s not in wide]
    if sum(map(len, rest)) < 4 and len(wide) > 1:
        rest.append(wide.pop())
    plans = [] if select_on_pads else [selects]
    if not pads:
        plans += [of("flash"), of("colour"), of("position"), of("effect"),
                  of("look"), of("intensity"), of("shape", "shape"), of("fade"),
                  of("look_pool")]
    for strip, plan in zip(wide, plans):
        layout.shared.update(zip((c.id for c in strip), plan))
        free = strip[len(plan):]
        if pads and plan is selects and len(free) >= MIDI_PAGES:
            layout.shared.update(zip(
                (c.id for c in free[-MIDI_PAGES:]),
                (f"page:{n + 1}" for n in range(MIDI_PAGES))))
    layout.shared.update(zip((c.id for s in rest for c in s), commands))
    _levels(layout, [c for c in usable if c.is_level],
            of("level", "submaster"))
    return layout


def _pads(layout, pads, of, selects) -> None:
    columns = sorted({round(c.x, 1) for c in pads})
    lines = sorted({round(c.y, 1) for c in pads})
    width = len(columns)
    colours, fades = of("colour"), of("fade")
    # (rank, functions), in the order of the page. With fewer lines than
    # the APC mini has, the lowest ranks stay on the first page.
    blocks = [(0, selects), (1, colours[:width]),
              (5, colours[width:] + fades), (3, of("position")),
              (6, of("shape", "shape")), (7, of("intensity")),
              (4, of("effect")), (8, of("look")), (2, of("flash"))]
    first, later = [], []
    for order, (rank, items) in enumerate(blocks):
        for number, row in enumerate(_rows(items, width)):
            # Of the long pools one line, of the dimmer patterns two.
            extra = number > (1 if items and rank == 7 else 0)
            (later if extra else first).append(
                (rank + number * 10, order, row))
    later += [(0, 90 + n, row) for n, row in enumerate(
        _rows(of("scene"), width) + _rows(of("shape", "size"), width)
        + _rows(of("look_pool"), width))]
    kept = sorted(sorted(first)[:len(lines)], key=lambda r: r[1])
    pushed = sorted((r for r in first if r not in kept), key=lambda r: r[1])
    rows = [r[2] for r in kept]
    rows += [[]] * (len(lines) - len(rows))
    rows += [r[2] for r in pushed + sorted(later, key=lambda r: r[1])]
    place = {(round(c.y, 1), round(c.x, 1)): c.id for c in pads}
    for number, row in enumerate(rows[:len(lines) * MIDI_PAGES]):
        page, line = divmod(number, len(lines))
        for x, function in zip(columns, row):
            control = place.get((lines[line], x))
            if control:
                layout.pages[page][control] = function


def _levels(layout, controls, submasters) -> None:
    """The last fader is the grand master, the others the groups, and the
    strobe rate and the stagger take what is left over."""
    faders = [c for c in controls if c.kind == "fader"]
    others = [c for c in controls if c.kind in ("knob", "encoder")]
    if not faders:
        faders, others = others, []
    faders.sort(key=lambda c: (round(c.y + c.h, 0), c.x))
    if not faders:
        return
    extras = ["strobe_rate", "stagger"]
    *groups, master = faders
    layout.shared[master.id] = "grand"
    layout.shared.update(zip((c.id for c in groups), submasters))
    free = groups[len(submasters):]
    if len(free) >= len(extras):
        layout.shared.update(zip((c.id for c in free[-len(extras):]), extras))
    else:
        layout.shared.update(zip((c.id for c in others), extras))


def fits(control: Control, function) -> bool:
    """A fader takes levels, a key everything else."""
    return control.is_level == (function.mode == LEVEL)
