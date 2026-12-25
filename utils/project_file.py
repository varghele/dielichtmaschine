"""Has a project file changed since this window read or wrote it?

Another window, a sync folder or a script can write the file while it is
open here. Saving over that would lose the other change without a word,
so the shell remembers what it last saw and asks before it overwrites
something else (MainWindow.save_configuration)."""

import hashlib
import os
from typing import Optional


def content_hash(path: str) -> Optional[str]:
    """Hash of the bytes of a file, None when it cannot be read. The
    content counts, not the time: a file that was only touched or copied
    back is the same one."""
    try:
        with open(path, "rb") as file:
            return hashlib.sha256(file.read()).hexdigest()
    except OSError:
        return None


class SeenFile:
    """The project file as this window last read or wrote it."""

    def __init__(self):
        self._path: Optional[str] = None
        self._hash: Optional[str] = None

    def remember(self, path: Optional[str], seen: Optional[str] = None):
        """``seen``: a hash taken before the file was read, so that a
        change during a slow load still counts as one."""
        self._path = os.path.abspath(path) if path else None
        self._hash = (seen or content_hash(path)) if path else None

    def changed_outside(self, path: str) -> bool:
        """True when the file at ``path`` is there, is the one remembered
        and holds something else now. A deleted file is no conflict:
        saving puts it back."""
        if self._path is None or self._hash is None \
                or os.path.abspath(path) != self._path:
            return False
        now = content_hash(path)
        return now is not None and now != self._hash
