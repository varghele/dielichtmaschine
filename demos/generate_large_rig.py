#!/usr/bin/env python3
"""Deterministic generator for LARGE rigs and shows, for measuring.

The demo rigs stop at three universes. This one fills as many as asked,
every one to its last channel, out of the same bundled fixtures and through
the same ``build_rig`` (demos/generate_rigs.py). Nothing it makes is kept in
the repo: a 20 universe show is about a megabyte and is built in a second.

Three kinds of universe, 512 channels each:

    heads   8 MagicBlade R (44 ch, 16 bit), 4 MAC Aura (25 ch, 16 bit),
            6 Sunstrips (10 ch)                             18 fixtures
    pixels  9 Giga Bars (48 ch, 12 pixels), 2 LED bars
            (40 ch, 10 pixels)                              11 fixtures
    washes  8 Hero Spots (14 ch, 16 bit), 4 blinders 5x5 (26 ch),
            8 Wild Washes (6 ch), 31 PARs (8 ch)            51 fixtures

``mixed`` goes through them in turn. The show puts one lane on every group,
with a dimmer, a colour, and for heads a movement and a special block on
each, plus lanes over the whole rig; some blocks fade and some overlap.

All universes are sent to 127.x addresses, whatever is asked for: a made up
rig of this size must never reach a real network.

Run:
    python -m demos.generate_large_rig 20 --out /some/folder/big.lms
"""

from __future__ import annotations

import argparse
import os
import sys

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from config.models import (  # noqa: E402
    ColourBlock, Configuration, DimmerBlock, LightBlock, LightLane,
    MatrixGrid, MovementBlock, Setlist, ShowPart, Song, SpecialBlock,
    TimelineData,
)
from demos.generate_rigs import CATALOG, build_rig  # noqa: E402

STAGE = (40.0, 24.0)            # metres, wide and deep
NODE = "127.0.0.2"
SONG = "Large"
BPM = 120.0
BAR_S = 4 * 60.0 / BPM

CATALOG.update({
    "BLADE44": ("Ayrton", "MagicBlade R", "Ex (44ch)"),
    "AURA25": ("Martin", "MAC Aura", "Extended"),
    "GBAR48": ("Varytec", "Giga Bar 5 LED RGBW", "48 Channels"),
})

# (group, catalogue id, role, colour, how many, height, mounting)
KINDS = {
    "heads": [
        ("Blades", "BLADE44", "movement", "#3366bb", 8, 8.0, "hanging"),
        ("Auras", "AURA25", "movement", "#cc44aa", 4, 7.5, "hanging"),
        ("Strips", "SUN", "effect", "#ccaa33", 6, 5.0, "hanging"),
    ],
    "pixels": [
        ("Pixel Bars", "GBAR48", "accent", "#44cccc", 9, 4.0, "hanging"),
        ("Floor Bars", "LBAR", "accent", "#55bbaa", 2, 0.2, "standing"),
    ],
    "washes": [
        ("Spots", "SPOT", "movement", "#44cc77", 8, 7.0, "hanging"),
        ("Blinders", "MATRIX", "effect", "#cc4444", 4, 6.0, "hanging"),
        ("Washes", "WASH", "ambient", "#cc7744", 8, 6.5, "hanging"),
        ("PARs", "PAR", "backbone", "#4477cc", 31, 6.0, "hanging"),
    ],
}
MIXES = {"mixed": ("heads", "pixels", "washes"),
         **{kind: (kind,) for kind in KINDS}}

_COLOURS = ((255, 40, 0), (0, 90, 255), (255, 255, 255), (0, 220, 120),
            (200, 0, 255))
_DIMMERS = ("static", "pulse", "wave", "chase", "sparkle", "waterfall",
            "ping_pong", "strobe")
_SHAPES = ("circle", "figure_8", "static", "lissajous", "bounce")
_SPREADS = ("line", "column", "line", "centre")


def build_large_rig(universes: int, mix: str = "mixed",
                    nodes: int = 1) -> Configuration:
    """A rig of ``universes`` full universes, spread over ``nodes``
    ArtNet nodes at 127.0.0.2 and up."""
    if universes < 1 or not 1 <= nodes <= 250:
        raise ValueError("at least one universe and 1 to 250 nodes")
    width, depth = STAGE
    specs = []
    for index in range(universes):
        kind = MIXES[mix][index % len(MIXES[mix])]
        y = -depth / 2 + 1 + (depth - 2) * index / max(1, universes - 1)
        for name, cat, role, colour, count, z, mounting in KINDS[kind]:
            specs.append({
                "name": f"U{index + 1:02d} {name}", "cat": cat, "role": role,
                "color": colour, "mounting": mounting, "layout": "row",
                "n": count, "y": y, "z": z})
    config = build_rig("large", width, depth, specs)
    for group in config.groups.values():
        if group.name.endswith("Pixel Bars"):
            # A wall, three high, instead of a line.
            group.matrix = MatrixGrid(rows={
                f.name: i % 3 for i, f in enumerate(group.fixtures)})
    for uid, universe in config.universes.items():
        wire = uid - 1
        universe.output = {"plugin": "ArtNet", "line": "0", "parameters": {
            "ip": f"127.0.0.{2 + wire * nodes // universes}",
            "port": "6454", "subnet": str(wire // 16),
            "universe": str(wire % 16)}}
    return config


def _has_heads(group) -> bool:
    return any(f.type == "MH" for f in group.fixtures)


def _block(start: float, end: float, turn: int, heads: bool,
           busy: bool = True) -> LightBlock:
    """One envelope; ``turn`` picks what is in it."""
    red, green, blue = _COLOURS[turn % len(_COLOURS)]
    fade = 0.5 if busy and turn % 3 == 0 else 0.0
    block = LightBlock(start_time=start, end_time=end,
                       effect_name="", name=f"B{turn}")
    block.dimmer_blocks.append(DimmerBlock(
        start_time=start, end_time=end, intensity=230.0,
        effect_type=_DIMMERS[turn % len(_DIMMERS)],
        effect_speed=("1", "2", "1/2")[turn % 3],
        spread=_SPREADS[turn % len(_SPREADS)],
        ramp_in=fade, ramp_out=fade))
    # The first colour runs into the second: two layers at once.
    middle = (start + end) / 2
    block.colour_blocks.append(ColourBlock(
        start_time=start, end_time=middle + (0.5 if busy else 0.0),
        red=red, green=green, blue=blue))
    block.colour_blocks.append(ColourBlock(
        start_time=middle, end_time=end, crossfade=busy,
        red=blue, green=red, blue=green, white=40.0))
    if heads:
        plane = "Floor" if turn % 2 else None
        block.movement_blocks.append(MovementBlock(
            start_time=start, end_time=end,
            effect_type=_SHAPES[turn % len(_SHAPES)],
            effect_speed="2" if turn % 2 else "1",
            pan_amplitude=40.0, tilt_amplitude=30.0,
            phase_offset_enabled=True, phase_offset_degrees=30.0,
            target_plane_name=plane,
            target_point=None if plane else [float(turn % 9 - 4), -6.0, 1.5]))
        block.special_blocks.append(SpecialBlock(
            start_time=start, end_time=end, gobo_index=turn % 6,
            zoom=float(40 + turn % 5 * 40)))
    return block


def add_large_song(config: Configuration, bars: int = 96,
                   bars_per_block: int = 4, name: str = SONG) -> Song:
    """A song that keeps the whole rig busy from the first second."""
    groups = list(config.groups.values())
    length = bars_per_block * BAR_S
    count = bars // bars_per_block
    lanes = []
    song_id = name.lower().replace(" ", "-")

    def lane(number, title, targets, heads, step=1, busy=True):
        blocks = [_block(i * length, min(count, i + step) * length,
                         number + i, heads, busy)
                  for i in range(0, count, step)]
        lanes.append(LightLane(name=title, fixture_targets=targets,
                               light_blocks=blocks,
                               lane_id=f"{song_id}-{number:03d}"))

    for number, group in enumerate(groups):
        lane(number, group.name, [group.name], _has_heads(group))
    # Accents over many groups at once, above the lanes of the groups.
    number = len(lanes)
    for title, chosen, heads in (
            ("All Heads", [g.name for g in groups if _has_heads(g)], True),
            ("All Others", [g.name for g in groups if not _has_heads(g)],
             False)):
        if chosen:
            lane(number, title, chosen, heads, step=4, busy=False)
            for block in lanes[-1].light_blocks:    # two bars of eight
                end = block.start_time + length / 2
                for part in (*block.dimmer_blocks, *block.movement_blocks,
                             *block.special_blocks, *block.colour_blocks[:1]):
                    part.end_time = end
                block.colour_blocks = block.colour_blocks[:1]
                block.update_envelope_bounds()
            number += 1

    half = bars // 2
    song = Song(name=name, parts=[
        ShowPart("Verse", "#4477cc", "4/4", BPM, half, "instant"),
        ShowPart("Chorus", "#cc7744", "4/4", BPM, bars - half, "instant")],
        timeline_data=TimelineData(lanes=lanes))
    config.songs[song.name] = song
    config.setlist = Setlist.from_song_names(config.songs)
    return song


def build_large_show(universes: int, mix: str = "mixed", nodes: int = 1,
                     bars: int = 96, songs: int = 1) -> Configuration:
    config = build_large_rig(universes, mix, nodes)
    for number in range(1, songs + 1):
        add_large_song(config, bars,
                       name=SONG if number == 1 else f"{SONG} {number}")
    return config


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="Write one large project file for measuring.")
    parser.add_argument("universes", type=int)
    parser.add_argument("--mix", choices=sorted(MIXES), default="mixed")
    parser.add_argument("--nodes", type=int, default=1)
    parser.add_argument("--bars", type=int, default=96)
    parser.add_argument("--songs", type=int, default=1)
    parser.add_argument("--out", required=True, help="the .lms to write")
    args = parser.parse_args(argv)
    config = build_large_show(args.universes, args.mix, args.nodes, args.bars,
                              args.songs)
    config.save(args.out)
    lanes = config.songs[SONG].timeline_data.lanes
    print(f"{args.out}: {len(config.universes)} universes, "
          f"{len(config.fixtures)} fixtures, {len(config.groups)} groups, "
          f"{len(lanes)} lanes, "
          f"{sum(len(lane.light_blocks) for lane in lanes)} blocks")
    return 0


if __name__ == "__main__":
    sys.exit(main())
