"""The one error of this package: something the caller can put right."""

import difflib
from typing import Iterable, List


class AuthoringError(ValueError):
    """``code`` is for programs, the text says what to do, and
    ``candidates`` are the closest names that do exist."""

    def __init__(self, code: str, message: str,
                 candidates: Iterable[str] = ()):
        super().__init__(message)
        self.code = code
        self.candidates: List[str] = list(candidates)


def unknown(kind: str, name, known: Iterable[str],
            every: bool = False) -> AuthoringError:
    """"There is no song 'X'", with what may have been meant. ``every``:
    all there are, for a fixed set of words of the program."""
    known = [str(k) for k in known]
    lower = {}
    for item in known:
        lower.setdefault(item.lower(), item)
    close = [lower[m] for m in difflib.get_close_matches(
        str(name).lower(), lower, n=5, cutoff=0.5)]
    shown = known if every else close or known[:10]
    text = f"There is no {kind} '{name}'."
    if every:
        text += (f" Did you mean {close[0]}?" if close else "") \
            + " There are: " + ", ".join(known)
    elif shown:
        text += (" Did you mean: " if close else " There are: ") \
            + ", ".join(shown) + ("" if close or len(known) <= 10
                                  else f" and {len(known) - 10} more")
    return AuthoringError(f"unknown_{kind.replace(' ', '_')}", text, shown)
