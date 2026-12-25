"""Project files, read and written without losing anything.

A write names the revision it is based on. It takes the lock of the
project, compares the revision, applies the change to the project it
loads, writes the result beside, loads that again, and only when it holds
what it should does it take the place of the file, in one step. The bytes
from before go into the history (authoring/versions.py). Whatever goes
wrong on the way, file and history are as they were.

The app saves through :func:`save_of_window`, which takes the same lock.
"""

import logging
import os
import re
import tempfile
import time
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Callable, List, NamedTuple, Optional

from authoring.difference import same
from authoring.errors import AuthoringError
from authoring.known_keys import refuse_unknown
from authoring.versions import Version, Versions, revision_of
from config.migrations import CURRENT_SCHEMA_VERSION
from config.models import Configuration, atomic_write
from utils.project_file import SeenFile, content_hash, windows_with

logger = logging.getLogger(__name__)

#: A revision may be shortened to this many characters.
SHORTEST_REVISION = 12
#: Longest wait of the app for an edit that is being written.
_APP_WAITS_S = 3.0
#: A temporary file beside the project this old belongs to nobody.
_LEFT_BEHIND_S = 600.0


class Opened(NamedTuple):
    config: Configuration
    revision: str


@dataclass
class Written:
    config: Configuration       # as it was loaded again
    revision: str               # of the project file now
    written: bool               # False: a dry run, or nothing to change
    version: Optional[int] = None       # number of the state before
    #: The format the file had, when writing brings it to the current one.
    old_format: Optional[int] = None

    def format_note(self) -> List[str]:
        """What the user should know about the format, if anything."""
        if self.old_format is None:
            return []
        return [f"the project file {'is' if self.written else 'would be'} "
                f"saved in the current format, it was in format "
                f"{self.old_format}. An older version of the app may not "
                f"read it any more"]


class ProjectStore:
    """``folder``: where histories are kept, the user data folder when left
    out. ``markers``: where the windows of the app say what they have open.
    Safe to use from several threads and processes."""

    def __init__(self, folder: Optional[str] = None,
                 markers: Optional[str] = None):
        self._folder = folder
        self._markers = markers

    # -- reading ----------------------------------------------------------

    def revision(self, path: str) -> str:
        return revision_of(_read(path))

    def load(self, path: str) -> Opened:
        """The project and the revision it was read at."""
        for _attempt in range(5):
            revision = self.revision(path)
            config = _load(path)
            if self.revision(path) == revision:
                return Opened(config, revision)
        raise AuthoringError("busy", "The file keeps changing while it is "
                             "read. Try again in a moment")

    def open_windows(self, path: str) -> List:
        """Windows of the app that have the project open."""
        return windows_with(path, self._markers)

    def history(self, path: str) -> List[Version]:
        """The earlier versions, newest first."""
        return self._versions(path).list(self.revision(path))

    def load_version(self, path: str, number: int) -> Configuration:
        """An earlier version, to look at."""
        data = self._versions(path).read(number, self.revision(path))
        return _load_bytes(data, path)

    # -- writing ----------------------------------------------------------

    def edit(self, path: str, revision: str, description: str,
             change: Callable[[Configuration], bool],
             dry_run: bool = False) -> Written:
        """Apply ``change`` to the project and write it. It gets the loaded
        project, changes it, and returns False when there was nothing to
        do. What it raises stops the edit and nothing is written."""
        versions = self._versions(path)
        with versions.lock():
            before = self._begin(path, revision, versions, dry_run)
            refuse_unknown(before)
            config = _load(path)
            if not change(config):
                return Written(config, revision_of(before), False)
            after = _bytes_of(config)
            loaded = _load_bytes(after, path)
            _refuse_other_content(config, loaded)
            old_format = _format_of(before)
            if old_format == CURRENT_SCHEMA_VERSION:
                old_format = None
            if dry_run or after == before:
                return Written(loaded, revision_of(before), False,
                               old_format=old_format)
            number = self._publish(path, versions, before, after,
                                   description)
            return Written(loaded, revision_of(after), True, number,
                           old_format)

    def restore(self, path: str, revision: str, number: int) -> Written:
        """Bring back an earlier version, byte by byte, as a new one."""
        versions = self._versions(path)
        with versions.lock():
            before = self._begin(path, revision, versions, False)
            after = versions.read(number, revision_of(before))
            loaded = _load_bytes(after, path)
            _refuse_locked_songs(before, loaded, path)
            if after == before:
                return Written(loaded, revision_of(before), False)
            kept = self._publish(path, versions, before, after,
                                 f"restore version {number}")
            return Written(loaded, revision_of(after), True, kept)

    def _versions(self, path: str) -> Versions:
        return Versions(path, self._folder)

    def _begin(self, path, revision, versions, dry_run) -> bytes:
        """The bytes of the project, when it may be written."""
        data = _read(path)
        now = revision_of(data)
        versions.settle(now)
        self.refuse_early(path, revision, now, dry_run)
        return data

    def refuse_early(self, path: str, revision: str, now: str,
                     dry_run: bool = False) -> None:
        """What is known before any work. ``now``: the revision the file
        has. A write asks again."""
        if not isinstance(revision, str) \
                or len(revision) < SHORTEST_REVISION \
                or not now.startswith(revision):
            raise AuthoringError(
                "old_revision", f"The project has changed since the "
                f"revision '{revision}'. Handles may mean other blocks "
                f"now. Read the song again, that answer has the revision "
                f"to edit with")
        if not dry_run:
            self._refuse_unsaved(path)

    def _refuse_unsaved(self, path: str) -> None:
        if any(window.unsaved for window in self.open_windows(path)):
            raise AuthoringError(
                "unsaved_in_app", "The project is open in Die Lichtmaschine "
                "with unsaved changes. Ask the user to save or discard "
                "them, then read the project again")

    def _publish(self, path, versions, before, after, description) -> int:
        """Keep ``before``, then write ``after``."""
        if not os.access(path, os.W_OK):
            raise AuthoringError("read_only", "The project file is write "
                                 "protected")
        _clear_left_behind(path)
        try:
            version = versions.begin(before, revision_of(after), description)
            # Not every program takes the lock: a last look.
            self._refuse_unsaved(path)
            if _read(path) != before:
                raise AuthoringError(
                    "old_revision", "Another program wrote the project "
                    "just now. Read it again")
            atomic_write(path, lambda file: file.write(after), binary=True)
        except BaseException as error:
            self._settle(path, versions)
            if isinstance(error, OSError):
                raise AuthoringError(
                    "cannot_write", f"The project could not be written "
                    f"({error.strerror or error}). It is as it was"
                    ) from error
            raise
        self._settle(path, versions)
        return version.number

    def _settle(self, path: str, versions: Versions) -> None:
        """The project is written or not, whatever this does: the next
        writer settles what is left."""
        try:
            versions.settle(self.revision(path))
        except (OSError, AuthoringError):
            logger.warning("The history is not settled", exc_info=True)


# -- for the app --------------------------------------------------------------

def save_of_window(config: Configuration, path: str, seen: SeenFile,
                   over: Optional[str] = None, check: bool = True) -> bool:
    """Save the project of a window of the app. False: somebody else wrote
    the file since the window saw it, and nothing was written; ``over`` is
    the hash of a content the user agreed to lose. ``check`` False: the
    user chose the file in a dialog, which has asked."""
    try:
        data = _bytes_of(config)        # can take long, so before the lock
    except OSError:
        data = None                     # the temporary folder is full
    with _lock_if_possible(path):
        if check and seen.changed_outside(path) \
                and content_hash(path) != over:
            return False
        if data is None:
            config.write_copy(path)
            seen.remember(path)
        else:
            atomic_write(path, lambda file: file.write(data), binary=True)
            # What was written, not what the file holds by now.
            seen.remember(path, revision_of(data))
    config._loaded_from = os.path.abspath(path)     # Configuration.save
    return True


@contextmanager
def _lock_if_possible(path: str):
    """Saving in the app has to work without a history folder too."""
    lock = Versions(path).lock(_APP_WAITS_S)
    try:
        lock.__enter__()
    except AuthoringError:
        logger.warning("Saving without the lock", exc_info=True)
        yield
        return
    try:
        yield
    finally:
        lock.__exit__(None, None, None)


# -- files --------------------------------------------------------------------

def _clear_left_behind(path: str) -> None:
    """What atomic_write left of a writer that was killed."""
    folder, name = os.path.split(os.path.realpath(path))
    pattern = re.compile(re.escape(f".{name}.") + r"\w{8}\.tmp")
    try:
        for entry in os.listdir(folder):
            file = os.path.join(folder, entry)
            if pattern.fullmatch(entry) and time.time() \
                    - os.path.getmtime(file) > _LEFT_BEHIND_S:
                os.remove(file)
    except OSError:
        logger.debug("Cannot clear up beside the project", exc_info=True)


def _read(path: str) -> bytes:
    try:
        with open(path, "rb") as file:
            return file.read()
    except OSError as error:
        raise AuthoringError(
            "no_project", f"Cannot read '{os.path.basename(path)}': "
            f"{error.strerror or error}") from error


def _load(path: str) -> Configuration:
    try:
        return Configuration.load(path)
    except Exception as error:
        # Damaged files fail in any way there is.
        logger.info("Cannot load %s", path, exc_info=True)
        raise AuthoringError(
            "unreadable_project", f"'{os.path.basename(path)}' is no "
            f"project, or it is damaged ({type(error).__name__})"
            ) from error


def _format_of(data: bytes) -> int:
    """The number of the file format, 0 before there was one."""
    found = re.search(rb"^schema_version:\s*(\d+)", data, re.M)
    return int(found[1]) if found else 0


def _bytes_of(config: Configuration) -> bytes:
    """What Configuration.save writes."""
    with tempfile.TemporaryDirectory(prefix="lichtmaschine-") as folder:
        beside = os.path.join(folder, "project")
        config.write_copy(beside)
        return _read(beside)


def _load_bytes(data: bytes, path: str) -> Configuration:
    """The project with these bytes, as if it were the file ``path``."""
    with tempfile.TemporaryDirectory(prefix="lichtmaschine-") as folder:
        beside = os.path.join(folder, os.path.basename(path))
        with open(beside, "wb") as file:
            file.write(data)
        config = _load(beside)
    # Loading names the folder of the file where the project names one that
    # is not there.
    if config.shows_directory == os.path.abspath(folder):
        config.shows_directory = os.path.dirname(os.path.abspath(path))
    config._loaded_from = os.path.abspath(path)
    return config


def _refuse_other_content(wanted, loaded) -> None:
    """Success is only reported for what a load brings back."""
    if not all(same(getattr(wanted, name), getattr(loaded, name))
               for name in ("songs", "spots", "setlist")):
        raise AuthoringError(
            "not_kept", "The project would not come back from the file as "
            "it was edited. Nothing was written. This is a fault of the "
            "program, please report it")


def _refuse_locked_songs(before: bytes, restored, path: str) -> None:
    try:
        now = _load_bytes(before, path)
    except AuthoringError:
        return                  # damaged: the best reason to restore
    for name, song in now.songs.items():
        if song.locked and not same(song, restored.songs.get(name)):
            raise AuthoringError(
                "song_locked", f"The song '{name}' is locked and this "
                f"version has it differently. The user can unlock it in "
                f"the app")
