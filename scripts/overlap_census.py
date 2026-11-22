"""Count same-sublane overlaps in project files (v1.7 ramps plan D5).

v1.7 defines what an overlap of two blocks in one lane sublane does:
the later-starting block wins while it is active, unless it carries the
crossfade flag (docs/timeline-ramps-plan.md). Before that, native
playback and the export disagreed on overlaps, so a project that has
some plays differently from v1.7 on. Run this over a project before
upgrading the desk and list any hits in the CHANGELOG.

Usage:
    python scripts/overlap_census.py PROJECT.lms [MORE.yaml ...]
    python scripts/overlap_census.py --repo      (demos and fixtures)

Per file and song it prints the overlap kinds (hard_cut: unflagged head
overlap, contained: a block inside another, crossfade: flagged; legacy:
the overlaps no crossfade flag or fade covers, so a faded insert is
contained but not legacy), overlapping envelopes, touching pairs and the
block count. Exit status is 1 when any file has a legacy overlap.
"""
import glob
import os
import sys

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, REPO_ROOT)

from config.models import Configuration                    # noqa: E402
from utils.timeline_sampling import (                      # noqa: E402
    CONTAINED, CROSSFADE, HARD_CUT, LEGACY, song_overlap_census,
)

KEYS = (HARD_CUT, CONTAINED, CROSSFADE, LEGACY, "envelopes", "touching",
        "blocks")


def repo_files():
    patterns = ("demos/shows/*.lms", "demos/reference/*.yaml",
                "tests/fixtures/*.yaml")
    return sorted(path for pattern in patterns
                  for path in glob.glob(os.path.join(REPO_ROOT, pattern)))


def census(path):
    """{song name: counts} for one project file."""
    config = Configuration.load(path)
    return {name: song_overlap_census(song)
            for name, song in sorted(config.songs.items())}


def _line(label, counts):
    return label + "  " + "  ".join(f"{k}={counts[k]}" for k in KEYS)


def main(argv):
    paths = repo_files() if argv == ["--repo"] else argv
    if not paths:
        print(__doc__)
        return 2
    total = dict.fromkeys(KEYS, 0)
    for path in paths:
        per_song = census(path)
        file_total = dict.fromkeys(KEYS, 0)
        for name, counts in per_song.items():
            for key in KEYS:
                file_total[key] += counts[key]
            if counts[HARD_CUT] or counts[CONTAINED] or counts[CROSSFADE]:
                print(_line(f"  {name}:", counts))
        print(_line(os.path.relpath(path), file_total))
        for key in KEYS:
            total[key] += file_total[key]
    print(_line("TOTAL", total))
    return 1 if total[LEGACY] else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
