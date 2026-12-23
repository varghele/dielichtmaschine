"""The pixel font of the look Text (effects/content.py): capitals, digits,
German letters and the common signs, 7 pixels high and up to 5 wide.

Where a grid has only 5 or 6 rows the letters are 5 high. They come from the
same drawing: its second and its sixth row are drawn so that they can be left
out. ``_FIVE`` has the few signs that need a drawing of their own then.
Qt-free.
"""
from __future__ import annotations

import unicodedata
from typing import Dict, List

import numpy as np

HEIGHT, SMALL_HEIGHT = 7, 5
_LEFT_OUT = (1, 5)

_SEVEN: Dict[str, str] = {
    " ": "... ... ... ... ... ... ...",
    "A": ".###. #...# #...# ##### #...# #...# #...#",
    "B": "####. #...# #...# ####. #...# #...# ####.",
    "C": ".###. #...# #.... #.... #.... #...# .###.",
    "D": "####. #...# #...# #...# #...# #...# ####.",
    "E": "##### #.... #.... ####. #.... #.... #####",
    "F": "##### #.... #.... ####. #.... #.... #....",
    "G": ".###. #...# #.... #.### #...# #...# .###.",
    "H": "#...# #...# #...# ##### #...# #...# #...#",
    "I": "### .#. .#. .#. .#. .#. ###",
    "J": "..### ...#. ...#. ...#. #..#. #..#. .##..",
    "K": "#...# #..#. #.#.. ##... #.#.. #..#. #...#",
    "L": "#.... #.... #.... #.... #.... #.... #####",
    "M": "#...# ##.## #.#.# #.#.# #...# #...# #...#",
    "N": "#...# #...# ##..# #.#.# #..## #...# #...#",
    "O": ".###. #...# #...# #...# #...# #...# .###.",
    "P": "####. #...# #...# ####. #.... #.... #....",
    "Q": ".###. #...# #...# #...# #.#.# #..#. .##.#",
    "R": "####. #...# #...# ####. #.#.. #..#. #...#",
    "S": ".#### #.... #.... .###. ....# ....# ####.",
    "T": "##### ..#.. ..#.. ..#.. ..#.. ..#.. ..#..",
    "U": "#...# #...# #...# #...# #...# #...# .###.",
    "V": "#...# #...# #...# #...# .#.#. .#.#. ..#..",
    "W": "#...# #...# #...# #.#.# #.#.# #.#.# .#.#.",
    "X": "#...# #...# .#.#. ..#.. .#.#. #...# #...#",
    "Y": "#...# #...# .#.#. ..#.. ..#.. ..#.. ..#..",
    "Z": "##### ....# ...#. ..#.. .#... #.... #####",
    "Ä": ".#.#. ..... .###. #...# ##### #...# #...#",
    "Ö": ".#.#. ..... .###. #...# #...# #...# .###.",
    "Ü": ".#.#. ..... #...# #...# #...# #...# .###.",
    "ß": ".##. #..# #.#. #.#. #..# #..# #.#.",
    "0": ".###. #...# #..## #.#.# ##..# #...# .###.",
    "1": ".#. ##. .#. .#. .#. .#. ###",
    "2": ".###. #...# ....# ...#. ..#.. .#... #####",
    "3": "####. ....# ....# .###. ....# ....# ####.",
    "4": "...#. ..##. .#.#. #..#. ##### ...#. ...#.",
    "5": "##### #.... ####. ....# ....# #...# .###.",
    "6": ".###. #.... #.... ####. #...# #...# .###.",
    "7": "##### ....# ...#. ...#. ..#.. ..#.. ..#..",
    "8": ".###. #...# #...# .###. #...# #...# .###.",
    "9": ".###. #...# #...# .#### ....# ....# .###.",
    ".": ". . . . . . #",
    ",": ".. .. .. .. .. .# #.",
    ":": ". . # . # . .",
    ";": ".. .. .# .. .. .# #.",
    "!": "# # # # . . #",
    "?": ".###. #...# ....# ...#. ..#.. ..... ..#..",
    "'": "# # . . . . .",
    '"': "#.# #.# ... ... ... ... ...",
    "-": "... ... ... ### ... ... ...",
    "_": ".... .... .... .... .... .... ####",
    "+": "..... ..#.. ..#.. ##### ..#.. ..#.. .....",
    "*": "..... ..#.. #.#.# .###. #.#.# ..#.. .....",
    "/": "....# ....# ...#. ..#.. .#... #.... #....",
    "\\": "#.... #.... .#... ..#.. ...#. ....# ....#",
    "(": ".# #. #. #. #. #. .#",
    ")": "#. .# .# .# .# .# #.",
    "=": ".... .... #### .... #### .... ....",
    "<": "... ..# .#. #.. .#. ..# ...",
    ">": "... #.. .#. ..# .#. #.. ...",
    "%": "##..# ##..# ...#. ..#.. .#... #..## #..##",
    "&": ".##.. #..#. #.#.. .#... #.#.# #..#. .##.#",
    "#": ".#.#. .#.#. ##### .#.#. ##### .#.#. .#.#.",
    "@": ".###. #...# #.### #.#.# #.### #.... .###.",
    "$": "..#.. .#### #.#.. .###. ..#.# ####. ..#..",
    "€": "..### .#... ####. .#... ####. .#... ..###",
    "°": ".#. #.# .#. ... ... ... ...",
    "♥": "..... .#.#. ##### ##### .###. ..#.. .....",
}

_FIVE: Dict[str, str] = {
    "M": "#...# ##.## #.#.# #...# #...#",
    "1": ".#. ##. .#. .#. ###",
    "5": "##### #.... ####. ....# ####.",
    ",": ".. .. .. .# #.",
    "?": ".###. ....# ..##. ..... ..#..",
    "$": ".#### #.#.. .###. ..#.# ####.",
    "°": ".#. #.# .#. ... ...",
    "♥": ".#.#. ##### ##### .###. ..#..",
}

#: What is written in another way often enough.
_SAME = {"ẞ": "ß", "’": "'", "‘": "'", "´": "'", "`": "'", "“": '"',
         "”": '"', "„": '"', "–": "-", "\N{EM DASH}": "-", "…": "...",
         "×": "X", "[": "(", "]": ")"}


def _letters(text: str) -> List[str]:
    """``text`` in what the font has: capitals, an accent it lacks left
    out, a question mark for the rest. Signs without a width of their own
    (joiners, variation selectors, loose accents) are left out."""
    found: List[str] = []
    for char in unicodedata.normalize("NFC", text):
        char = _SAME.get(char, char)
        if char not in _SEVEN:
            char = " " if char.isspace() else char.upper()
        for part in char:
            if part not in _SEVEN:
                part = unicodedata.normalize("NFD", part)[0]
            if part in _SEVEN:
                found.append(part)
            elif unicodedata.category(part) not in ("Cf", "Mn", "Me"):
                found.append("?")
    return found


def _glyph(char: str, small: bool) -> np.ndarray:
    rows = _SEVEN[char].split()
    if small:
        rows = _FIVE[char].split() if char in _FIVE else [
            row for n, row in enumerate(rows) if n not in _LEFT_OUT]
    return np.array([[pixel == "#" for pixel in row] for row in rows])


def text_pixels(text: str, small: bool = False) -> np.ndarray:
    """The text as rows of pixels, True where it is lit: 7 rows, or 5 when
    ``small``, and as many columns as it takes (0 for no text)."""
    height = SMALL_HEIGHT if small else HEIGHT
    gap = np.zeros((height, 1), dtype=bool)
    parts: List[np.ndarray] = []
    for char in _letters(text.strip()):
        parts += [_glyph(char, small), gap]
    return np.hstack(parts[:-1]) if parts \
        else np.zeros((height, 0), dtype=bool)
