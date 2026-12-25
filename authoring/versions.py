"""The earlier versions of a project, and the lock its writers share.

Before a program writes a project file, the bytes it had go into a folder
of the user, with the time and a few words. The files there are ordinary
projects: whoever is lost can open one in the app.

A writer can be killed between any two steps, so an entry is first noted
as pending, then the project is written, then the entry is confirmed. What
a killed writer left is settled by looking at the project: does it have
the bytes from before the write or those from after it?"""

import hashlib
import json
import logging
import os
import re
import sys
import time
from contextlib import contextmanager
from dataclasses import asdict, dataclass, fields
from datetime import datetime, timezone
from typing import Dict, List, Optional

from authoring.errors import AuthoringError
from config.models import atomic_write
from utils.project_file import same_path

logger = logging.getLogger(__name__)

#: Versions kept per project.
KEPT = 50
#: Longest text of an entry.
DESCRIPTION_LENGTH = 200


def revision_of(data: bytes) -> str:
    """Same as utils.project_file.content_hash of a file with these
    bytes."""
    return hashlib.sha256(data).hexdigest()


def histories_folder() -> str:
    from utils.app_identity import user_data_dir
    return os.path.join(user_data_dir(), "project_versions")


@dataclass
class Version:
    number: int
    time: str           # of the write that replaced it, ISO 8601, UTC
    description: str    # what that write did
    revision: str       # of the bytes kept here
    after: str          # revision that write made
    pending: bool = False


class Versions:
    """The history of one project file. ``folder``: where the histories of
    all projects are, the user data folder when left out.

    Reading needs no lock. Everything that changes the history is to be
    called with :meth:`lock` held."""

    def __init__(self, project: str, folder: Optional[str] = None):
        folder = folder or histories_folder()
        path = same_path(project)
        stem = re.sub(r"[^\w-]+", "_", os.path.splitext(
            os.path.basename(path))[0])[:40]
        key = hashlib.sha256(path.encode("utf-8", "surrogatepass"))
        self.folder = os.path.join(folder, f"{stem}-{key.hexdigest()[:12]}")
        self._extension = os.path.splitext(path)[1] or ".lms"

    @contextmanager
    def lock(self, timeout: float = 20.0):
        """One writer at a time, in all processes and threads. The system
        lets go of it when a process dies."""
        try:
            os.makedirs(self.folder, exist_ok=True)
            # Never deleted: another process may be waiting on this file.
            file = open(os.path.join(self.folder, "lock"), "a+b")
        except OSError as error:
            raise AuthoringError(
                "no_history", f"The folder for earlier versions cannot be "
                f"written ({error.strerror or error}), so nothing is "
                f"changed") from error
        with file:
            end = time.monotonic() + timeout
            while not _try_lock(file):
                if time.monotonic() > end:
                    raise AuthoringError(
                        "busy", "Another program is writing this project. "
                        "Try again in a moment")
                time.sleep(0.02)
            try:
                yield
            finally:
                _unlock(file)

    # -- reading ----------------------------------------------------------

    def list(self, current: Optional[str]) -> List[Version]:
        """Newest first. ``current``: the revision of the project file."""
        return [v for v in reversed(self._entries())
                if not _never_happened(v, current)]

    def read(self, number: int, current: Optional[str]) -> bytes:
        """The bytes of a version."""
        known = {v.number: v for v in self.list(current)}
        if number not in known:
            has = ", ".join(str(n) for n in list(known)[:10])
            raise AuthoringError(
                "unknown_version", f"There is no version {number}. "
                + (f"The newest are: {has}" if has else
                   "The project has no earlier versions yet"),
                [str(n) for n in list(known)[:10]])
        try:
            with open(self._data_path(number), "rb") as file:
                data = file.read()
        except OSError:
            data = b""
        if revision_of(data) != known[number].revision:
            raise AuthoringError(
                "damaged_version", f"The kept file of version {number} is "
                f"missing or damaged; use another version")
        return data

    # -- writing, with the lock held --------------------------------------

    def begin(self, before: bytes, after: str, description: str) -> Version:
        """Keep the bytes a write is about to replace."""
        # Not only the entries: one that cannot be read keeps its number.
        numbers = [int(match[1]) for match in map(
            re.compile(r"(\d+)\.").match, os.listdir(self.folder)) if match]
        version = Version(
            number=max(numbers, default=0) + 1,
            time=datetime.now(timezone.utc).isoformat(timespec="seconds"),
            description=" ".join(description.split())[:DESCRIPTION_LENGTH],
            revision=revision_of(before), after=after, pending=True)
        atomic_write(self._data_path(version.number),
                     lambda file: file.write(before), binary=True)
        # The entry counts from here on.
        self._note(version)
        return version

    def settle(self, current: Optional[str]) -> None:
        """Confirm or take back what is still pending, and drop what is
        too old. ``current``: the revision of the project file."""
        entries = self._entries()
        for version in [v for v in entries if v.pending]:
            if _never_happened(version, current):
                entries.remove(version)
                self._drop(version.number)
            else:
                version.pending = False
                self._note(version)
        for version in entries[:-KEPT]:
            self._drop(version.number)
        for name in os.listdir(self.folder):
            # Killed in the middle of begin(): bytes without an entry, or
            # half a file of atomic_write.
            number = re.match(r"(\d+)\.", name)
            if re.fullmatch(r"\.\d+\..*\.tmp", name) or (
                    number and not os.path.exists(
                        self._note_path(int(number[1])))):
                self._remove(os.path.join(self.folder, name))

    # -- files ------------------------------------------------------------

    def _data_path(self, number: int) -> str:
        return os.path.join(self.folder, f"{number:06d}{self._extension}")

    def _note_path(self, number: int) -> str:
        return os.path.join(self.folder, f"{number:06d}.json")

    def _note(self, version: Version) -> None:
        text = json.dumps(asdict(version), indent=1)
        atomic_write(self._note_path(version.number),
                     lambda file: file.write(text), encoding="utf-8")

    def _entries(self) -> List[Version]:
        """Oldest first."""
        found: Dict[int, Version] = {}
        try:
            names = os.listdir(self.folder)
        except OSError:
            return []
        known = {f.name for f in fields(Version)}
        for name in names:
            if not re.fullmatch(r"\d+\.json", name):
                continue
            try:
                with open(os.path.join(self.folder, name),
                          encoding="utf-8") as file:
                    data = json.load(file)
                version = Version(**{k: v for k, v in data.items()
                                     if k in known})
            except (OSError, ValueError, TypeError, AttributeError):
                logger.warning("Cannot read %s", name, exc_info=True)
                continue
            found[version.number] = version
        return [found[number] for number in sorted(found)]

    def _drop(self, number: int) -> None:
        # The entry first: bytes without one are cleared away later.
        self._remove(self._note_path(number))
        self._remove(self._data_path(number))

    @staticmethod
    def _remove(path: str) -> None:
        try:
            os.remove(path)
        except OSError:
            logger.debug("Cannot remove %s", path, exc_info=True)


def _never_happened(version: Version, current: Optional[str]) -> bool:
    """The writer was stopped before it reached the project. When somebody
    else has written since, nobody can say; then the bytes are kept."""
    return version.pending and current == version.revision


if sys.platform == "win32":
    import msvcrt

    def _try_lock(file) -> bool:
        file.seek(0)
        try:
            msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
            return True
        except OSError:
            return False

    def _unlock(file) -> None:
        file.seek(0)
        msvcrt.locking(file.fileno(), msvcrt.LK_UNLCK, 1)
else:
    import fcntl

    def _try_lock(file) -> bool:
        try:
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except BlockingIOError:
            return False

    def _unlock(file) -> None:
        fcntl.flock(file, fcntl.LOCK_UN)
