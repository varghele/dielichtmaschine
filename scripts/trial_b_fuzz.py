"""Trial B: many made up shows (tests/unit/test_frame_table.py) through
today's output and the prepared table: ``trial_b_fuzz.py FIRST LAST``."""
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__),
                                                "..")))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication  # noqa: E402

from scripts.frame_referee import Case  # noqa: E402
from tests.unit.test_frame_table import (  # noqa: E402
    difference, random_live, random_show)

if __name__ == "__main__":
    app = QApplication([])
    wrong = 0
    first, last = map(int, sys.argv[1:3])
    for seed in range(first, last):
        config, _ = random_show(seed)
        found = {"song": difference(config, Case(
            None, [n / 17 for n in range(170)]))}
        config, draw = random_show(seed)
        found["live"] = difference(config, Case(
            None, [None if n % 90 > 70 else n / 17 for n in range(170)],
            live=random_live(draw, config)))
        for name, difference_ in found.items():
            if difference_:
                wrong += 1
                print(f"{seed} {name}: {difference_}", flush=True)
    print(f"{2 * (last - first)} made up shows, {wrong} wrong")
