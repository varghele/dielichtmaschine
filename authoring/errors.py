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


def unknown(kind: str, name, known: Iterable[str]) -> AuthoringError:
    """"There is no song 'X'", with what may have been meant."""
    known = [str(k) for k in known]
    lower = {}
    for item in known:
        lower.setdefault(item.lower(), item)
    close = [lower[m] for m in difflib.get_close_matches(
        str(name).lower(), lower, n=5, cutoff=0.5)]
    shown = close or known[:10]
    text = f"There is no {kind} '{name}'."
    if shown:
        text += (" Did you mean: " if close else " There are: ") \
            + ", ".join(shown) + ("" if close or len(known) <= 10
                                  else f" and {len(known) - 10} more")
    return AuthoringError(f"unknown_{kind.replace(' ', '_')}", text, shown)
