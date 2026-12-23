"""Generate the small marks the theme draws in standard controls.

Combo box and spin box arrows, the check box tick and dash, and the
radio button ring. QSS can only load them from files, so there is one SVG
per mark and theme with the token colour written into it:
resources/themes/marks/<theme>-<mark>.svg. The files are checked in;
tests/unit/test_theme_tokens.py compares them with the tokens.

Usage: python scripts/generate_theme_marks.py  (re-run + commit after a
token in MARKS changes.)
"""

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from gui.theme_tokens import THEMES  # noqa: E402

OUT_DIR = os.path.join(ROOT, "resources", "themes", "marks")

_SVG = ('<svg width="{size}" height="{size}" viewBox="0 0 {size} {size}" '
        'xmlns="http://www.w3.org/2000/svg">{body}</svg>\n')
_LINE = ('<path d="{path}" fill="none" stroke="{{0}}" stroke-width="{width}" '
         'stroke-linecap="square"/>')
_DOWN = _LINE.format(path="M2.5 4L5 6.5L7.5 4", width=1.5)
_UP = _LINE.format(path="M2.5 6L5 3.5L7.5 6", width=1.5)
_CHECK = _LINE.format(path="M4 8.5L7 11.5L12 5.5", width=2)
_DASH = _LINE.format(path="M5 8H11", width=2)
_RING = ('<circle cx="9" cy="9" r="8.5" fill="{0}" stroke="{1}"/>')
_DOT = _RING + '<circle cx="9" cy="9" r="4" fill="{2}"/>'

#: mark name -> (size, body, token per placeholder)
MARKS = {
    "down": (10, _DOWN, ("text_secondary",)),
    "down-disabled": (10, _DOWN, ("border",)),
    "up": (10, _UP, ("text_secondary",)),
    "up-disabled": (10, _UP, ("border",)),
    "check": (16, _CHECK, ("on_accent",)),
    "check-disabled": (16, _CHECK, ("text_disabled",)),
    "dash": (16, _DASH, ("accent_line",)),
    "dash-disabled": (16, _DASH, ("text_disabled",)),
    "radio": (18, _RING, ("raised", "border")),
    "radio-disabled": (18, _RING, ("panel", "border")),
    "radio-on": (18, _DOT, ("raised", "accent_line", "accent")),
    "radio-on-disabled": (18, _DOT, ("panel", "border", "text_disabled")),
}


def render(theme: str) -> dict:
    """File name -> SVG text of every mark of one theme."""
    tokens = THEMES[theme]
    return {f"{theme}-{name}.svg": _SVG.format(
                size=size, body=body.format(*(tokens[key] for key in keys)))
            for name, (size, body, keys) in MARKS.items()}


def main() -> None:
    os.makedirs(OUT_DIR, exist_ok=True)
    for theme in THEMES:
        for name, svg in render(theme).items():
            with open(os.path.join(OUT_DIR, name), "w", encoding="utf-8",
                      newline="\n") as f:
                f.write(svg)
            print("wrote", name)


if __name__ == "__main__":
    main()
