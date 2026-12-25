"""How the music of a song goes, part by part or bar by bar, and whether
the light goes with it.

The numbers come from audio/spectral_analysis.py and are relative to the
loudest place of the same file: good for "more than the verse", not for
comparing two songs. The vocal value is a guess from the sound."""

import os
from types import SimpleNamespace
from typing import Optional

import numpy as np

from analysis.cache import Cache, key_of
from analysis.sampler import clock_of
from authoring.errors import AuthoringError
from authoring.outline import find_song

PART, BAR = "part", "bar"


def analyze_music(config, song_name: str, offset_s: float, by: str = PART,
                  cache: Optional[Cache] = None) -> dict:
    """``offset_s`` is the place in the audio file at which the song
    starts: 2.0 skips a click of two seconds, a negative one means that
    the file starts later than the song. In the app it is always 0, so it
    has to be said here."""
    if by not in (PART, BAR):
        raise AuthoringError("bad_choice", f"'by' is '{PART}' or '{BAR}', "
                             f"not '{by}'", [PART, BAR])
    song = find_song(config, song_name)
    path = audio_path(config, song)
    clock = clock_of(song)

    def work():
        return _measure(path, song, clock, float(offset_s), by)
    if cache is None:
        return work()
    from utils.morph.analysis_cache import audio_content_hash
    try:
        content = audio_content_hash(path)
    except OSError:
        raise _unreadable(path) from None
    return cache.get(key_of("music", content, song.name, song.parts,
                            float(offset_s), by), work)


def audio_path(config, song) -> str:
    """For the inside only: answers never hold a folder."""
    from utils.audio_bundle import resolve_audio_file
    stored = song.timeline_data.audio_file_path if song.timeline_data else ""
    if not stored:
        raise AuthoringError("no_audio", f"The song '{song.name}' has no "
                             f"audio file")
    path = resolve_audio_file(stored, config.audio_bundle_dir())
    if path is None or not os.path.isfile(path):
        raise AuthoringError(
            "audio_missing", f"The audio file '{_base(stored)}' of the song "
            f"'{song.name}' is not there. It belongs into the folder "
            f"'audiofiles' next to the project")
    return path


def _measure(path, song, clock, offset, by) -> dict:
    places = _places(clock, by)
    # Seconds of the file. The analysis takes anything with these names
    # for a part of a song.
    windows = [SimpleNamespace(name="", start_time=start + offset,
                               duration=end - start)
               for _label, _bar, start, end in places]
    try:
        from audio.spectral_analysis import analyze_song
        found = analyze_song(path, SimpleNamespace(parts=windows))
    except ImportError:
        raise AuthoringError("no_librosa", "Audio cannot be measured: the "
                             "package librosa is not installed") from None
    except Exception:       # its text would name the folder
        raise _unreadable(path) from None
    rows = []
    for (label, bar, start, end), section in zip(places, found.sections):
        row = {"part": label}
        if bar:
            row["bar"] = bar
        row.update(start_s=round(start, 2), end_s=round(end, 2))
        if start + offset < -0.05 or end + offset > found.duration + 0.05:
            row["beyond_file"] = True
        if section.end_time > 0 and section.start_time < found.duration:
            row.update(
                energy=round(section.rms_energy, 3),
                brightness_hz=int(round(section.spectral_centroid_avg)),
                onsets_per_s=round(section.transient_sharpness * 10, 1),
                vocal=round(section.vocal_presence, 3))
        rows.append(row)
    return {"song": song.name, "audio": os.path.basename(path),
            "audio_s": round(found.duration, 2), "offset_s": offset,
            "by": by, "rows": rows}


def _places(clock, by) -> list:
    """[(part, bar or None, start, end)] in seconds of the song."""
    if by == PART:
        return [(label, None, *clock.bounds(label)) for label in clock.labels]
    places = []
    for label, part in clock.parts.items():
        at = clock.bounds(label)[0]
        for bar in range(part.num_bars):
            end = at + clock.structure.get_bars_duration(part, bar, 1)
            places.append((label, bar + 1, at, end))
            at = end
    return places


def _unreadable(path) -> AuthoringError:
    return AuthoringError("audio_unreadable", f"The audio file "
                          f"'{os.path.basename(path)}' cannot be read")


def _base(path) -> str:
    return path.replace("\\", "/").rsplit("/", 1)[-1]


def music_text(music: dict) -> str:
    out = [f"Music of '{music['song']}' ({music['audio']}, "
           f"{music['audio_s']:g} s, the song starts at "
           f"{music['offset_s']:g} s of it; energy and vocals 0 to 1)"]
    for row in music["rows"]:
        place = row["part"] + (f" {row['bar']}" if "bar" in row else "")
        out.append(f"{place}: " + (
            f"energy {row['energy']:.2f}, brightness "
            f"{row['brightness_hz']} Hz, {row['onsets_per_s']:g} onsets/s, "
            f"vocals {row['vocal']:.2f}" if "energy" in row
            else "outside of the file")
            + (" (partly outside of the file)" if row.get("beyond_file")
               and "energy" in row else ""))
    return "\n".join(out)


def against_music(light: dict, music: dict) -> dict:
    """The light of :func:`analysis.measures.analyze` next to the energy
    of the music. ``follows`` is a rank correlation from -1 to 1, None
    with fewer than four places; ``against`` are the steps where one goes
    clearly up and the other clearly down."""
    rows = []
    parts = {part["part"]: part for part in light["parts"]}
    for row in music["rows"]:
        part = parts.get(row["part"])
        if part is None or "energy" not in row:
            continue
        if "bar" in row:
            value = part["bar_brightness"][row["bar"] - 1]
        else:
            value = part["rig"].get("brightness")
        if value is not None:
            place = row["part"] + (f" {row['bar']}" if "bar" in row else "")
            rows.append({"place": place, "light": value,
                         "energy": row["energy"]})
    against = [
        {"from": one["place"], "to": two["place"],
         "light": round(two["light"] - one["light"], 3),
         "energy": round(two["energy"] - one["energy"], 3)}
        for one, two in zip(rows, rows[1:])
        if (two["light"] - one["light"]) * (two["energy"] - one["energy"]) < 0
        and min(abs(two["light"] - one["light"]),
                abs(two["energy"] - one["energy"])) >= 0.05]
    return {"rows": rows, "against": against,
            "follows": _rank_correlation([r["light"] for r in rows],
                                         [r["energy"] for r in rows])}


def _rank_correlation(one, two) -> Optional[float]:
    if len(one) < 4 or len(set(one)) < 2 or len(set(two)) < 2:
        return None

    def ranks(values):      # equal values share their mean rank
        values = np.asarray(values)
        return np.array([(values < v).sum() + (values == v).sum() / 2
                         for v in values])
    return round(float(np.corrcoef(ranks(one), ranks(two))[0, 1]), 2)
