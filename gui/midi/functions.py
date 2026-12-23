"""What a control of a MIDI board can do on the Live tab.

A function has an id that is saved in the project ("colour:red",
"select:Movers", "grand"). Pressing one does what a click on the Live tab
does; its state is read from ``LiveState``, so the board shows the same as
the screen no matter where a change came from.
"""

from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

from PyQt6.QtCore import QCoreApplication

from effects.content import POOL_PREFIX
from gui.tabs.live_tab import (COLOUR_FX, COLOUR_SWATCHES, COMPOSITE_EFFECTS,
                               FADE_OPTIONS, MATRIX_LOOKS, MOVEMENT_SHAPES,
                               SHAPE_SIZES, look_label)
from utils.midi.lights import BLINK, DARK, DIM, ON, Look
from utils.position_presets import pool_positions

#: How a control works a function: each press, while held, or as a level.
PRESS, HOLD, LEVEL = "press", "hold", "level"

WHITE = "#ffffff"
#: Light colours of the functions that have none of their own.
KIND_COLOURS = {
    "colour_fx": "#ff40c0", "fade": WHITE, "position": "#00b0ff",
    "shape": "#8050ff", "size": "#8050ff", "intensity": "#ffb000",
    "effect": "#00e070", "look": "#c0ff00", "scene": "#ff40c0", "page": WHITE,
    "strobe": WHITE, "strobe_toggle": WHITE,
    "strobe_kill": "#ff6000", "dbo": "#ff0000", "blackout": "#ff0000", "hold_look": "#ffb000",
    "release_all": "#ff0000", "tap": "#00b0ff", "go": "#00e070",
    "select_all": WHITE, "clear_selection": WHITE,
}


@dataclass(frozen=True)
class Function:
    id: str
    label: str
    colour: str
    mode: str = PRESS

    @property
    def kind(self) -> str:
        return self.id.partition(":")[0]

    @property
    def key(self) -> str:
        return self.id.partition(":")[2]


@dataclass(frozen=True)
class Section:
    id: str
    title: str
    functions: Tuple[Function, ...]


class Functions:
    """The functions the open project offers, and working them."""

    def __init__(self, live_tab):
        self._live = live_tab
        self.sections: List[Section] = []
        self.by_id: Dict[str, Function] = {}
        self.rebuild()

    @property
    def state(self):
        return self._live.state

    def rebuild(self) -> bool:
        """Read the groups, marks and scenes again. True when anything
        is different."""
        sections = self._build()
        changed = sections != self.sections
        self.sections = sections
        self.by_id = {f.id: f for s in sections for f in s.functions}
        return changed

    def _build(self) -> List[Section]:
        groups = list(self._live.config.groups)
        intensities, scenes = self._live.library_keys()

        def pool(kind, entries, mode=PRESS):
            return tuple(Function(f"{kind}:{key}", str(label),
                                  KIND_COLOURS[kind], mode)
                         for key, label in entries)

        def one(name, label, mode=PRESS):
            return Function(name, label, KIND_COLOURS.get(name, WHITE),
                            mode)

        def per_group(kind, text, mode=PRESS):
            return tuple(Function(f"{kind}:{g}", text.format(g),
                                  self._live.group_colour(g) or WHITE,
                                  mode) for g in groups)

        return [s for s in (
            Section("select", QCoreApplication.translate("MidiTab", "Select groups"), (
                *per_group("select", "{0}"),
                one("select_all", QCoreApplication.translate("LiveTab", "ALL")),
                one("clear_selection", QCoreApplication.translate("LiveTab", "CLEAR SEL")))),
            Section("colour", QCoreApplication.translate("MidiTab", "Colours"), (
                *(Function(f"colour:{key}", QCoreApplication.translate("LiveTab", label),
                           primary.lower())
                  for key, label, primary, _second in COLOUR_SWATCHES),
                *pool("colour_fx", COLOUR_FX))),
            Section("position", QCoreApplication.translate("MidiTab", "Positions"),
                    pool("position", pool_positions(self._live.config))),
            Section("shape", QCoreApplication.translate("MidiTab", "Movement shapes"), (
                *pool("shape", MOVEMENT_SHAPES),
                *pool("size", [(f"{meters:g}", QCoreApplication.translate(
                    "MidiTab", "Size {0}").format(label))
                    for label, meters in SHAPE_SIZES]))),
            Section("intensity", QCoreApplication.translate("MidiTab", "Intensity FX"),
                    pool("intensity", intensities)),
            Section("effect", QCoreApplication.translate("MidiTab", "Effects"),
                    pool("effect", [(c[0], c[1]) for c in COMPOSITE_EFFECTS])),
            Section("look", QCoreApplication.translate("MidiTab", "Matrix looks"),
                    pool("look", [(k[0], look_label(k[0]))
                                  for k in MATRIX_LOOKS])),
            Section("look_pool", QCoreApplication.translate("MidiTab", "Texts and pictures"),
                    pool("look", [(POOL_PREFIX + name, name)
                                  for name in self._live.config.look_pool])),
            Section("scene", QCoreApplication.translate("MidiTab", "Scenes"), pool("scene", scenes)),
            Section("fade", QCoreApplication.translate("MidiTab", "Fade time"), pool("fade", [
                (key, QCoreApplication.translate("LiveTab", label))
                for key, label, _seconds in FADE_OPTIONS])),
            Section("flash", QCoreApplication.translate("MidiTab", "Flash groups"), per_group(
                "flash", QCoreApplication.translate("MidiTab", "FLASH {0}"), HOLD)),
            Section("command", QCoreApplication.translate("MidiTab", "Commands"), (
                one("dbo", QCoreApplication.translate("LiveTab", "DBO")),
                one("blackout", QCoreApplication.translate("MidiTab", "BLACKOUT")),
                one("strobe", QCoreApplication.translate("MidiTab", "STROBE (hold)"), HOLD),
                one("strobe_toggle", QCoreApplication.translate("MidiTab", "STROBE (on / off)")),
                one("strobe_kill", QCoreApplication.translate("LiveTab", "STROBE KILL")),
                one("hold_look", QCoreApplication.translate("LiveTab", "HOLD LOOK")),
                one("release_all", QCoreApplication.translate("LiveTab", "RELEASE ALL")),
                one("tap", QCoreApplication.translate("LiveTab", "TAP")),
                one("go", QCoreApplication.translate("LiveTab", "GO")),
                *(Function(f"page:{n}", QCoreApplication.translate("MidiTab", "PAGE {0}").format(n),
                           KIND_COLOURS["page"]) for n in (1, 2, 3)))),
            Section("level", QCoreApplication.translate("MidiTab", "Levels"), (
                *per_group("submaster", "{0}", LEVEL),
                one("grand", QCoreApplication.translate("LiveTab", "GRAND"), LEVEL),
                one("strobe_rate", QCoreApplication.translate("MidiTab", "STROBE RATE"), LEVEL),
                one("stagger", QCoreApplication.translate("MidiTab", "SHAPE STAGGER"), LEVEL))),
        ) if s.functions]

    def label(self, function_id: str) -> str:
        """The name of a function, also of one that is gone."""
        function = self.by_id.get(function_id)
        if function is not None:
            return function.label
        key = function_id.partition(":")[2] or function_id
        return key.rpartition(":")[2].rpartition("/")[2]

    # -- state ----------------------------------------------------------
    def look(self, function_id: str, page: int) -> Look:
        """What a light with this function shows."""
        function = self.by_id.get(function_id)
        if function is None:
            return DARK
        if function.mode == LEVEL:      # a knob with a light: it is in use
            return Look(ON, function.colour)
        state = self.state
        kind, key = function.kind, function.key
        queued = kind in ("effect", "look", "scene") and any(
            record["key"] == key
            and record["kind"] == ("composite" if kind == "effect"
                                   else kind)
            for record in state.next_up)
        if queued:
            return Look(BLINK, function.colour)
        active = {
            "select": lambda: key in state.selected,
            "select_all": lambda: bool(self._live.config.groups) and (
                state.selected >= set(self._live.config.groups)),
            "colour": lambda: key in state.active_colour_ids(),
            "colour_fx": lambda: key in state.active_colour_fx_ids(),
            "position": lambda: key in state.active_position_ids(),
            "shape": lambda: key in state.active_shape_keys(),
            "size": lambda: abs(state.shape_size - float(key)) < 1e-9,
            "intensity": lambda: key in state.active_intensity_keys(),
            "effect": lambda: key in state.active_composite_ids(),
            "look": lambda: key in state.active_look_ids(),
            "scene": lambda: key == state.scene,
            "fade": lambda: key == state.fade_key,
            "flash": lambda: key in state.flash,
            "dbo": lambda: state.dbo,
            "blackout": lambda: state.blackout,
            "strobe": lambda: state.strobe_on,
            "strobe_toggle": lambda: state.strobe_on,
            "hold_look": lambda: state.held_look,
            "go": lambda: bool(state.next_up),
            "page": lambda: key == str(page + 1),
        }.get(kind, lambda: False)()
        return Look(ON if active else DIM, function.colour)

    def level(self, function_id: str) -> Optional[float]:
        """0 to 100, None for a function without a level or one that is
        gone."""
        function = self.by_id.get(function_id)
        if function is None or function.mode != LEVEL:
            return None
        state = self.state
        return {"submaster": lambda: state.submasters.get(function.key, 100),
                "grand": lambda: state.grandmaster,
                "strobe_rate": lambda: state.strobe_rate,
                "stagger": lambda: state.shape_stagger}[function.kind]()

    # -- working them -----------------------------------------------------
    def press(self, function_id: str) -> None:
        """A key went down. ``page`` is not done here: the page belongs
        to the board."""
        function = self.by_id.get(function_id)
        if function is None:
            return
        state, kind, key = self.state, function.kind, function.key
        if kind == "fade":
            state.set_fade(key, {k: s for k, _label, s in FADE_OPTIONS}[key])
        elif kind == "size":
            state.set_shape_size(float(key))
        elif kind == "select":
            state.toggle_group(key)
        elif kind == "flash":
            state.set_flash(key, True)
        elif key and kind != "page":
            self._live.touch(kind, key)
        else:
            action = {
                "select_all": self._live.select_all,
                "clear_selection": state.clear_selection,
                "dbo": lambda: state.set_dbo(not state.dbo),
                "blackout": lambda: state.set_blackout(not state.blackout),
                "strobe": lambda: state.set_strobe_on(True),
                "strobe_toggle": lambda: state.set_strobe_on(
                    not state.strobe_on),
                "strobe_kill": state.strobe_kill,
                "hold_look": lambda: state.set_hold_look(
                    not state.held_look),
                "release_all": state.release_all,
                "tap": self._live.tap_tempo,
                "go": state.fire_next,
            }.get(kind)
            if action is not None:
                action()

    def release(self, function_id: str) -> None:
        """The key of a held function went up. The group may be gone."""
        kind, _colon, key = function_id.partition(":")
        if kind == "flash":
            self.state.set_flash(key, False)
        elif kind == "strobe":
            self.state.set_strobe_on(False)

    def set_level(self, function_id: str, level: float) -> None:
        if self.level(function_id) is None:
            return
        function = self.by_id[function_id]
        if function.kind == "submaster":
            self.state.set_submaster(function.key, round(level))
        else:
            {"grand": self.state.set_grandmaster,
             "strobe_rate": self.state.set_strobe_rate,
             "stagger": self.state.set_shape_stagger,
             }[function.kind](round(level))
