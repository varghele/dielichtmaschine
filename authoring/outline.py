"""A song in words: a line for each part, lane and effect block.

A song of four minutes is about a hundred thousand tokens as raw data and
a few thousand like this. Whoever needs every value of a block asks for it
by its handle (:func:`block_details`)."""

from dataclasses import fields
from typing import List, Optional, Sequence

from authoring.errors import AuthoringError, unknown
from authoring.handles import (blocks_of, envelopes_of, lanes_of,
                               resolve)
from authoring.song_time import SAME_S, Place, SongClock

_CHANNELS = (("white", "W"), ("amber", "A"), ("uv", "UV"), ("lime", "L"),
             ("cyan", "Cy"), ("magenta", "Mg"), ("yellow", "Ye"))


def find_song(config, name: str):
    if name not in config.songs:
        raise unknown("song", name, config.songs)
    return config.songs[name]


def song_outline(config, song_name: str,
                 parts: Optional[Sequence[str]] = None,
                 lanes: Optional[Sequence[str]] = None) -> str:
    """The outline as text. ``parts`` (labels) and ``lanes`` (handles or
    names) narrow it down; what is left out is counted."""
    song = find_song(config, song_name)
    clock = SongClock(song)
    windows = None if parts is None else [clock.bounds(p) for p in parts]
    out = [f"Song '{song.name}', {clock.duration:.1f} s"
           + (", locked" if song.locked else "")
           + (f", audio {_audio(song)}" if _audio(song) else ", no audio")]
    if song.palette:
        out.append("Palette: " + ", ".join(
            f"{role} {_hex(rgb)}" for role, rgb in song.palette.items()))
    out.append("Parts:")
    for label, part in clock.parts.items():
        tempo = f"{part.bpm:g} BPM"
        if part.transition == "gradual":
            tempo = f"gliding to {tempo}"
        out.append(f"  {label}: {part.num_bars} bars {part.signature}, "
                   f"{tempo}, {part.start_time:.2f}-"
                   f"{part.start_time + part.duration:.2f} s")
    everything = list(lanes_of(song))
    wanted = _wanted(everything, lanes)
    out.append("Lanes (a lower one wins on shared channels):"
               if everything else "Lanes: none")
    for handle, lane in everything:
        if handle not in wanted:
            continue
        out.append(f"{handle} '{lane.name}' -> "
                   f"{', '.join(lane.fixture_targets) or 'no target'}"
                   f"{' [muted]' if lane.muted else ''}"
                   f"{' [solo]' if lane.solo else ''}")
        hidden = 0
        for name, envelope in envelopes_of(handle, lane):
            if windows is not None and not any(
                    envelope.start_time < end - SAME_S
                    and envelope.end_time > start + SAME_S
                    for start, end in windows):
                hidden += 1
                continue
            out.append("  " + envelope_line(name, envelope, clock))
        if hidden:
            out.append(f"  ({hidden} more in other parts)")
    if len(wanted) < len(everything):
        out.append(f"({len(everything) - len(wanted)} more lanes)")
    return "\n".join(out)


def block_details(config, song_name: str,
                  handles: Sequence[str]) -> List[dict]:
    """Every field of the named blocks, times as seconds and place."""
    song = find_song(config, song_name)
    clock = SongClock(song)
    details = []
    for handle in handles:
        found = resolve(song, handle)
        if found.envelope is None:
            raise AuthoringError(
                "not_a_block", f"{handle} is a lane; name blocks, such as "
                f"{handle}.B1")
        named = [(handle, found.kind, found.block)] if found.block \
            else list(blocks_of(handle, found.envelope))
        entry = {"handle": handle, "lane": found.lane.name}
        if found.block is None:
            entry.update(_span(found.envelope, clock))
            for key in ("name", "riff_source"):
                if getattr(found.envelope, key):
                    entry[key] = getattr(found.envelope, key)
        entry["blocks"] = [
            {"handle": name, "kind": kind, **_span(block, clock),
             **{f.name: plain_value(f.name, getattr(block, f.name))
                for f in fields(block)
                if f.name not in ("start_time", "end_time")}}
            for name, kind, block in named]
        details.append(entry)
    return details


def _span(block, clock) -> dict:
    return {"start_s": round(block.start_time, 3),
            "end_s": round(block.end_time, 3),
            "start": str(clock.place(block.start_time)),
            "end": str(clock.place(block.end_time))}


def plain_value(name, value):
    if name == "look_picture" and value:
        return f"<picture, {len(value)} characters>"
    return value


def _audio(song) -> str:
    """The name only: a path says where somebody keeps their files."""
    path = song.timeline_data.audio_file_path if song.timeline_data else None
    return (path or "").replace("\\", "/").rsplit("/", 1)[-1]


def _wanted(everything, lanes) -> set:
    if lanes is None:
        return {handle for handle, _lane in everything}
    wanted = set()
    for asked in lanes:
        hits = [h for h, lane in everything if asked in (h, lane.name)]
        if not hits:
            raise unknown("lane", asked,
                          [name for h, lane in everything
                           for name in (h, lane.name)])
        wanted.update(hits)
    return wanted


def envelope_line(handle, envelope, clock) -> str:
    """The line of an effect block in the outline."""
    texts = []
    for name, kind, block in blocks_of(handle, envelope):
        text = BLOCK_TEXTS[kind](block)
        if abs(block.start_time - envelope.start_time) > SAME_S \
                or abs(block.end_time - envelope.end_time) > SAME_S:
            text += f" @{time_range(block, clock)}"
        texts.append(f"{name.rsplit('.', 1)[-1]} {text}")
    line = f"{handle} {time_range(envelope, clock)}: " \
        + ("; ".join(texts) or "empty")
    if envelope.name:
        line += f" '{envelope.name}'"
    if envelope.riff_source:
        line += f" (riff {envelope.riff_source})"
    return line


def time_range(block, clock) -> str:
    """"Verse 1.1-3.1": the part is named once when both ends are in it,
    and the end of a part as its last bar + 1."""
    start, end = clock.place(block.start_time), clock.place(block.end_time)
    if start.part and end.part != start.part:
        last = clock.part(start.part)
        if abs(last.start_time + last.duration - block.end_time) <= SAME_S:
            end = Place(start.part, last.num_bars + 1)
    if start.part and start.part == end.part:
        return f"{start}-{str(end)[len(end.part) + 1:]}"
    return f"{start} to {end}"


def _fades(block) -> str:
    text = ""
    if getattr(block, "ramp_in", 0):
        text += f" in {block.ramp_in:.2g}s"
    if getattr(block, "ramp_out", 0):
        text += f" out {block.ramp_out:.2g}s"
    return text + (" xfade" if block.crossfade else "")


def _speed(block) -> str:
    return "" if str(block.effect_speed) == "1" else f" x{block.effect_speed}"


def _spread(block) -> str:
    return "" if block.spread == "line" else f" by {block.spread}"


def _dimmer(block) -> str:
    return (f"{block.effect_type} {block.intensity:.0f}{_speed(block)}"
            f"{_spread(block)}{_fades(block)}")


def _hex(rgb) -> str:
    return "#" + "".join(
        f"{max(0, min(255, int(value))):02x}" for value in list(rgb)[:3])


def _colour(block) -> str:
    if block.color_mode == "Wheel":
        text = f"wheel {block.color_wheel_position}"
    else:
        text = _hex((block.red, block.green, block.blue))
        for name, short in _CHANNELS:
            if getattr(block, name) > 0:
                text += f"+{short}{getattr(block, name):.0f}"
    if block.palette_role:
        text += f" ({block.palette_role})"
    if block.second_color:
        text += f"/{_hex(block.second_color)}"
    if block.look:
        words = f" '{block.look_text}'" if block.look_text else ""
        text = f"{block.look}{words} {text}{_speed(block)}"
    return text + _fades(block)


def _movement(block) -> str:
    if block.target_plane_name:
        aim = f"at plane {block.target_plane_name}"
    elif block.target_spot_name:
        aim = f"at {block.target_spot_name}"
    elif block.target_point:
        aim = "at (" + ", ".join(f"{v:.1f}" for v in block.target_point) + ")"
    else:
        aim = f"pan {block.pan:.0f} tilt {block.tilt:.0f}"
    if block.effect_type == "static":
        return f"static {aim}{_fades(block)}"
    size = f"{block.pan_amplitude:.0f}"
    if block.tilt_amplitude != block.pan_amplitude:
        size += f"x{block.tilt_amplitude:.0f}"
    return (f"{block.effect_type} {aim} size {size}{_speed(block)}"
            f"{_spread(block)}{_fades(block)}")


def _special(block) -> str:
    return (f"gobo {block.gobo_index} focus {block.focus:.0f} "
            f"zoom {block.zoom:.0f}{' prism' if block.prism_enabled else ''}")


#: Kind of a block -> it in a few words.
BLOCK_TEXTS = {"dimmer": _dimmer, "colour": _colour, "movement": _movement,
          "special": _special}
