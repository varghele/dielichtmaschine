# utils/fixture_names.py
"""The real maker, model and type of every fixture file, and the search in
them, for the fixture browser.

Folder and file names are only hints ("custom_fixtures", "Retro-Flat-Par").
The names stand at the top of a file, so reading a whole QLC+ library is
quick once its files are in memory, but the first time on a slow disk it is
not: ``read_names`` stops when its time is up, and the browser lets a thread
do the rest. What was read is kept until the files may have changed.

These names are to be shown and searched. The ones a project stores come
from the parse of the definition, with every space (utils/fixture_library).
"""

from __future__ import annotations

import html
import logging
import re
import time
import zipfile
from typing import Dict, Iterable, List, NamedTuple, Optional, Tuple

from utils import fixture_library

logger = logging.getLogger(__name__)


class FixtureNames(NamedTuple):
    manufacturer: str
    model: str
    type: str       # the <Type> of a .qxf, "Moving Head"
    #: Maker and model with every space, as a project stores them.
    stored: Tuple[str, str]


_HEAD_BYTES = 4096      # maker, model and type come before the channels
_FIELD = re.compile(rb"<(Manufacturer|Model|Type)>([^<]*)</")
_MOVES = re.compile(rb'\bAttribute="(?:Pan|Tilt)"')

# None: the file has no names that can be read.
_known: Dict[str, Optional[FixtureNames]] = {}
_known_generation = -1


def _cache() -> Dict[str, Optional[FixtureNames]]:
    """Empty again after the fixture files changed. A thread that still
    reads the old ones writes to the dict it began with."""
    global _known, _known_generation
    if _known_generation != fixture_library.generation():
        _known, _known_generation = {}, fixture_library.generation()
    return _known


def known_names(path: str) -> Optional[FixtureNames]:
    """The names in a file that was read already, else None."""
    return _cache().get(path)


def read_names(paths: Iterable[str], seconds: float = None) -> bool:
    """Read the names of these files, for at most ``seconds``. True when
    all are known now. May run in a thread."""
    known = _cache()
    end = None if seconds is None else time.monotonic() + seconds
    for path in paths:
        if path in known:
            continue
        if end is not None and time.monotonic() >= end:
            return False
        try:
            known[path] = _read(path)
        except Exception:
            # The browser shows the file name, and why when it is chosen.
            logger.debug("No names in %s", path, exc_info=True)
            known[path] = None
    return True


def _read(path: str) -> Optional[FixtureNames]:
    if path.lower().endswith(".gdtf"):
        maker, model = fixture_library.read_header(path)
        kind = ""
        if maker or model:
            # GDTF has no word for it; the loader calls it the same.
            with zipfile.ZipFile(path) as archive:
                if _MOVES.search(archive.read("description.xml")):
                    kind = "Moving Head"
        return _tidy(maker, model, kind)
    with open(path, "rb") as f:
        head = f.read(_HEAD_BYTES)
    fields: Dict[bytes, str] = {}
    for field, text in _FIELD.findall(head):
        fields.setdefault(
            field, html.unescape(text.decode("utf-8", "replace")))
    maker, model = fields.get(b"Manufacturer"), fields.get(b"Model")
    if maker is None or model is None:      # written in an unusual way
        maker, model = fixture_library.read_header(path)
    return _tidy(maker, model, fields.get(b"Type", ""))


def _tidy(maker, model, kind) -> Optional[FixtureNames]:
    names = FixtureNames(*(" ".join((text or "").split())
                           for text in (maker, model, kind)),
                         (maker or "", model or ""))
    return names if names.manufacturer or names.model else None


# -- search ----------------------------------------------------------------

_JOINTS = re.compile(r"[-_\u2010-\u2015]+")


class SearchText(NamedTuple):
    """What a fixture is searched in."""
    text: str       # "varghele led bar"
    joined: str     # a line for each word: it and all after it, "ledbar"


def search_text(*parts: str) -> SearchText:
    """"LED-Bar" is found as "led bar" and as "ledbar". Words are joined
    within a part only, and a joined word has to begin where one begins:
    otherwise "arc" would be found in "Par Colour"."""
    parts = [_JOINTS.sub(" ", part.casefold()).split()
             for part in parts if part]
    return SearchText(
        " ".join(" ".join(words) for words in parts),
        "".join("\n" + "".join(words[n:]) for words in parts
                for n in range(len(words) - 1)))


def search_words(typed: str) -> List[str]:
    return _JOINTS.sub(" ", typed.casefold()).split()


def matches(words: List[str], searched: SearchText) -> bool:
    """Every word is somewhere in it, in any order."""
    return all(word in searched.text or "\n" + word in searched.joined
               for word in words)
