"""What a show can be made of: effects, shapes, looks, riffs, and the
fields of each kind of block with their range and unit.

The names come from the registries that play them, so nothing here can be
offered that does not exist, and a test fails for an effect or a field
without a description. Fields that are stored but do nothing are listed in
NOT_OFFERED with the reason, never in the vocabulary.
"""

import os
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

from authoring.errors import unknown
from effects.content import CONTENT_LOOKS, TEXT_MAX_LENGTH
from effects.dimmer_effects import DIMMER_REGISTRY
from effects.looks import LOOK_REGISTRY
from effects.movement_effects import MOVEMENT_REGISTRY
from effects.spread import SPREADS, TRAVELLING
from rudiments.registry import INTENSITY_RUDIMENTS, MOVEMENT_RUDIMENTS

SPEEDS = ("1/16", "1/8", "1/4", "1/2", "1", "2", "4", "8", "16")
RATIOS = ("1:2", "2:3", "3:4", "3:2", "4:3", "1:3", "2:1", "3:1")
PLANES = ("Floor", "Ceiling", "Front", "Back", "Left", "Right")


@dataclass(frozen=True)
class Field:
    name: str
    text: str
    range: Optional[Tuple[float, float]] = None
    choices: Tuple[str, ...] = ()

    def line(self) -> str:
        limits = ""
        if self.range:
            limits = f" ({self.range[0]:g} to {self.range[1]:g})"
        elif self.choices:
            limits = f" ({' | '.join(self.choices)})"
        return f"{self.name}{limits}: {self.text}"


_LEVEL = (0, 255)
_FADES = (
    Field("ramp_in", "fade in, seconds", (0, 600)),
    Field("ramp_out", "fade out, seconds", (0, 600)))
_CROSSFADE = Field(
    "crossfade", "true: fades over the block it overlaps at its start")
_SPREAD = (
    Field("spread", "what the effect runs along: the fixtures of the lane, "
          "or the matrix grid of the group", choices=SPREADS),
    Field("spread_mirror", "true: both halves alike"),
    Field("spread_blocks", "so many neighbours act as one", (1, 16)))


def _colour_channels():
    yield from (Field(name, f"level of {name}", _LEVEL)
                for name in ("red", "green", "blue"))
    yield Field("white", "level of white; mixed from red, green and blue on "
                "fixtures without white", _LEVEL)
    yield from (Field(name, f"level of {name}, only on fixtures that have it",
                      _LEVEL)
                for name in ("amber", "uv", "lime", "cyan", "magenta",
                             "yellow"))


FIELDS: Dict[str, Tuple[Field, ...]] = {
    "dimmer": (
        Field("effect_type", "see effects", choices=tuple(DIMMER_REGISTRY)),
        Field("intensity", "peak brightness", _LEVEL),
        Field("effect_speed", "multiplies the tempo of the effect",
              choices=SPEEDS),
        Field("direction", "waterfall: down or up; fade: in or out",
              choices=("down", "up", "in", "out")),
        Field("chase_scope", "chase: each fixture by itself, or one chain "
              "through all", choices=("fixture", "global")),
        Field("phase_offset_per_fixture",
              "pulse, true: one fixture after the other"),
        Field("build_fraction", "cascade: share of the block that builds",
              (0.1, 0.95)),
        *_SPREAD, *_FADES, _CROSSFADE),
    "colour": (
        Field("color_mode", "Wheel only for fixtures with a colour wheel",
              choices=("RGB", "Wheel")),
        *_colour_channels(),
        Field("color_wheel_position", "raw value of the wheel channel in "
              "mode Wheel", _LEVEL),
        Field("palette_role", "name in the palette of the song that gives "
              "red, green and blue"),
        Field("look", "moving picture over the grid of the lane instead of "
              "one colour, see looks; empty for none",
              choices=tuple(LOOK_REGISTRY) + CONTENT_LOOKS),
        Field("effect_speed", "speed of the look", choices=SPEEDS),
        Field("second_color", "second colour of a look, [red, green, blue]; "
              "none: into dark"),
        Field("second_role", "name in the palette for the second colour"),
        Field("look_text", f"words of the look text, up to {TEXT_MAX_LENGTH} "
              "characters"),
        Field("look_fit", "look picture, true: show it whole, false: fill "
              "the grid"),
        Field("look_drift", "look picture, true: drifts across"),
        *_FADES, _CROSSFADE),
    "movement": (
        Field("effect_type", "see shapes",
              choices=tuple(MOVEMENT_REGISTRY)),
        Field("target_plane_name", "aim at a face of the stage; wins over "
              "all other aims", choices=PLANES),
        Field("target_spot_name", "aim at a mark of the project; wins over "
              "target_point"),
        Field("target_point", "aim at [x, y, z] in metres: x to stage right, "
              "y to the back (audience negative, 0 in the middle), z up"),
        Field("pan", "aim without a target, raw; prefer a target", _LEVEL),
        Field("tilt", "aim without a target, raw; prefer a target", _LEVEL),
        Field("effect_speed", "1 is one round in 16 beats, 2 in 8",
              choices=SPEEDS),
        Field("pan_amplitude", "size of the shape to the sides; at a plane "
              "20 is one metre", (0, 127.5)),
        Field("tilt_amplitude", "size of the shape up and down; not used at "
              "a plane", (0, 127.5)),
        Field("pan_min", "limit", _LEVEL), Field("pan_max", "limit", _LEVEL),
        Field("tilt_min", "limit", _LEVEL),
        Field("tilt_max", "limit", _LEVEL),
        Field("lissajous_ratio", "shape lissajous", choices=RATIOS),
        Field("phase_offset_enabled", "true: heads run one after the other"),
        Field("phase_offset_degrees", "from one head to the next", (0, 360)),
        *_SPREAD, _CROSSFADE),
    "special": (
        Field("gobo_index", "0 is open", (0, 10)),
        Field("focus", "raw value", _LEVEL),
        Field("zoom", "raw value", _LEVEL),
        Field("prism_enabled", "true or false")),
}

#: Stored, but not for authors, with the reason.
NOT_OFFERED: Dict[str, Dict[str, str]] = {
    "dimmer": {"strobe_speed": "nothing plays it, use the effect strobe",
               "iris": "nothing plays it",
               "modified": "bookkeeping of riffs"},
    "colour": {"hue": "nothing plays it", "saturation": "nothing plays it",
               "value": "nothing plays it",
               "look_picture": "a picture, chosen in the app",
               "modified": "bookkeeping of riffs"},
    "movement": {"pan_fine": "unused", "tilt_fine": "unused",
                 "speed": "nothing plays it, use effect_speed",
                 "modified": "bookkeeping of riffs"},
    "special": {"gobo_rotation": "only in the QLC+ export, not live",
                "prism_rotation": "only in the QLC+ export, not live",
                "modified": "bookkeeping of riffs"},
}

LOOKS = {
    "roll": "a soft bar runs from left to right, once a bar",
    "wave": "crests run across, each row a little behind",
    "ripple": "rings run from the centre outwards",
    "plasma": "slow clouds",
    "rain": "drops fall down the columns",
    "sparkle": "single cells flash up and fade",
    "checker": "a chessboard that swaps on every beat",
    "gradient": "one colour runs into the other, drifting slowly",
    "rainbow": "all colours, drifting across; ignores the colours set",
    "text": "words running across the grid, needs look_text",
    "picture": "a still picture, chosen in the app",
}

KINDS = ("effects", "shapes", "looks", "fields", "riffs", "style")
#: Rules of taste, to be edited by whoever has other ones.
STYLE_GUIDE = os.path.join(os.path.dirname(__file__), "style_guide.txt")


def vocabulary(kind: Optional[str] = None, query: str = "",
               riffs=None) -> str:
    """The words of one kind, or an overview without ``kind``. ``query``
    narrows it to entries that contain it. ``riffs``: a RiffLibrary, the
    one of the app when left out."""
    if kind is None:
        return "\n".join([
            "Ask for one kind:",
            f"  effects: {len(DIMMER_REGISTRY)} dimmer effects",
            f"  shapes: {len(MOVEMENT_REGISTRY)} movements for heads",
            f"  looks: {len(LOOKS)} moving pictures for matrix groups",
            f"  fields: the fields of {', '.join(FIELDS)} blocks",
            "  riffs: ready-made patterns, measured in beats",
            "  style: what makes a good show, read it before building one"])
    if kind not in KINDS:
        raise unknown("kind of vocabulary", kind, KINDS)
    entries = {"effects": _effects, "shapes": _shapes, "looks": _looks,
               "fields": _fields, "style": _style}.get(kind)
    lines = entries() if entries else _riffs(riffs)
    wanted = query.lower()
    lines = [line for line in lines if wanted in line.lower()]
    return "\n".join(lines) or f"Nothing in {kind} contains '{query}'."


def _effects() -> List[str]:
    return [f"{name}: {INTENSITY_RUDIMENTS[name].description}"
            + (" [spread]" if name in TRAVELLING else "")
            for name in DIMMER_REGISTRY]


def _shapes() -> List[str]:
    return [f"{name}: {MOVEMENT_RUDIMENTS[name].description}"
            for name in MOVEMENT_REGISTRY]


def _looks() -> List[str]:
    return [f"{name}: {text}" for name, text in LOOKS.items()]


def _fields() -> List[str]:
    return [f"{kind}.{field.line()}"
            for kind, block in FIELDS.items() for field in block]


def _style() -> List[str]:
    try:
        with open(STYLE_GUIDE, encoding="utf-8") as file:
            return file.read().strip().splitlines()
    except (OSError, UnicodeDecodeError):
        return ["The style guide cannot be read."]


def _riffs(library) -> List[str]:
    if library is None:
        from riffs.riff_library import RiffLibrary
        library = RiffLibrary()
    lines = []
    for key, riff in sorted(library.riffs.items()):
        only = f" [only {', '.join(riff.fixture_types)}]" \
            if riff.fixture_types else ""
        parts = [name for name in ("dimmer", "colour", "movement", "special")
                 if getattr(riff, f"{name}_blocks")]
        lines.append(f"{key}: {riff.length_beats:g} beats, "
                     f"{' + '.join(parts) or 'empty'}. "
                     f"{riff.description}{only}".rstrip())
    return lines
