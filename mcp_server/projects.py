"""The project files the server may touch, and the loaded ones.

Only files with the ending of a project, below an allowed folder, count;
links are followed first. Each project has one lock, held for the whole
call, and stays loaded until its file changes."""

import logging
import os
import re
import threading
from collections import OrderedDict
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Iterator, List, NamedTuple, Optional, Sequence

from authoring.errors import AuthoringError, unknown
from authoring.project_store import ProjectStore
from utils import user_warnings
from utils.app_identity import PROJECT_EXTENSIONS
from utils.project_file import content_hash

logger = logging.getLogger(__name__)

#: Loaded projects kept.
KEPT = 4
#: Where the search for project files ends, for a very large folder.
MAX_FOLDERS, MAX_FILES = 2000, 500
#: Every project file has one of these at the beginning of a line.
_PROJECT_KEY = re.compile(rb"^(fixtures|groups|songs|shows)\s*:", re.M)


@dataclass(frozen=True)
class Project:
    name: str                   # as names() lists it
    path: str                   # links resolved; never for an answer
    revision: str               # utils/project_file.content_hash
    config: object
    #: What loading had to say (utils/user_warnings), without folders.
    messages: Sequence[str] = ()


class Heading(NamedTuple):
    """What an answer says about its project."""
    name: str
    revision: str


class Projects:
    """``store`` writes, ``writable`` False refuses that."""

    def __init__(self, folders: Sequence[str], writable: bool = True,
                 store: Optional[ProjectStore] = None):
        self.store = store or ProjectStore()
        self._writable = writable
        # As given and resolved: a client may name a file either way.
        self._folders = [(os.path.abspath(f), os.path.realpath(f))
                         for f in folders]
        self._guard = threading.Lock()          # for the two below
        self._locks = {}
        self._loaded: "OrderedDict[str, Project]" = OrderedDict()

    # -- which files -------------------------------------------------------

    def names(self) -> List[str]:
        """Every project file, relative to its allowed folder; with the
        whole path when a file of an earlier folder has the same name."""
        return self._names_of(PROJECT_EXTENSIONS, _is_project)

    def other_files(self, endings: Sequence[str]) -> List[str]:
        """What :meth:`locate_file` finds: structure csv and audio."""
        return self._names_of(endings)

    def _names_of(self, endings, is_one=os.path.isfile) -> List[str]:
        names, visited = [], 0
        for _given, root in self._folders:
            for folder, below, files in os.walk(root):
                below[:] = sorted(d for d in below if not d.startswith("."))
                visited += 1
                for file in sorted(files):
                    path = os.path.join(folder, file)
                    if not file.lower().endswith(tuple(endings)) \
                            or self._inside(path) is None \
                            or not is_one(path):
                        continue
                    name = os.path.relpath(path, root).replace(os.sep, "/")
                    names.append(path if name in names else name)
                if visited >= MAX_FOLDERS or len(names) >= MAX_FILES:
                    return names
        return names

    def locate(self, given: str, writing: bool = False,
               damaged: bool = False) -> str:
        """The resolved path of a project named by a client. ``damaged``: a
        file that is no project any more will do, if it has a history."""
        path, real = self._find(given)
        if not os.path.isfile(real):
            raise unknown("project", given, self.names())
        if not _is_project(real) and not (
                damaged and _has_ending(path, real)
                and self.store.history(real)):
            raise AuthoringError(
                "not_a_project", f"'{given}' is no project file "
                f"({', '.join(PROJECT_EXTENSIONS)})")
        if writing:
            self._refuse_read_only()
        return real

    def locate_file(self, given: str, kind: str,
                    endings: Sequence[str]) -> str:
        """The resolved path of a file that is no project: a csv, audio."""
        _path, real = self._find(given)
        if not os.path.isfile(real):
            raise unknown(kind, given, self._names_of(endings))
        if not real.lower().endswith(tuple(endings)):
            raise AuthoringError("wrong_file", f"'{given}' is no {kind} "
                                 f"({', '.join(endings)})")
        return real

    def new_file(self, given: Optional[str], project: str,
                 ending: str) -> str:
        """The path for a file that a tool will write, in a folder that is
        there. Left out: beside the project, with its name. Whether the
        file exists is for the writer to look at."""
        self._refuse_read_only()
        if given is None:
            return os.path.splitext(project)[0] + ending
        # A plain name goes to the allowed folder the project is in.
        root = next(root for _given, root in self._folders
                    if _is_below(project, root))
        path, _real = self._find(given, [root])
        if not path.lower().endswith(ending):
            raise AuthoringError("wrong_file", f"The name has to end with "
                                 f"{ending}")
        folder = os.path.realpath(os.path.dirname(path))
        if not os.path.isdir(folder):
            raise AuthoringError("no_folder", f"There is no folder for "
                                 f"'{given}'")
        return os.path.join(folder, os.path.basename(path))

    def refuse_folder_outside(self, path: str) -> None:
        """For folders beside a project, which could be links."""
        if self._inside(path) is None:
            raise self._refused(os.path.basename(path))

    def refuse_audio_outside(self, config, song: str) -> None:
        """A project can name audio anywhere on the computer."""
        from analysis.music import audio_path
        path = audio_path(config, config.songs[song])
        if self._inside(path) is None:
            raise AuthoringError(
                "not_allowed", f"The audio file '{os.path.basename(path)}' "
                f"of the song lies outside of the folders this server may "
                f"use. The user can load it again in the app, which copies "
                f"it beside the project, or allow its folder with --allow")

    def _find(self, given: str, roots: Optional[Sequence[str]] = None):
        """(path, the same with links resolved) of what a client named, both
        in the allowed folders."""
        if "\0" in given:
            raise self._refused(given)
        path = None
        for root in roots or [root for _given, root in self._folders]:
            # First by the text alone. On Windows looking at a path such
            # as \\host\share already talks to that computer.
            path = os.path.abspath(os.path.join(root, given))
            if not any(_is_below(path, folder) for pair in self._folders
                       for folder in pair):
                raise self._refused(given)
            if os.path.lexists(path):
                break
        real = self._inside(path)
        if real is None:
            raise self._refused(given)
        return path, real

    def _refuse_read_only(self) -> None:
        if not self._writable:
            raise AuthoringError(
                "read_only", "The demos of the program are only read. The "
                "user allows a folder for editing with --allow at the start "
                "of the server")

    def heading(self, path: str, revision: str) -> Heading:
        return Heading(self.name_of(path), revision)

    def _inside(self, path: str) -> Optional[str]:
        """The path with links resolved, None when it leads outside."""
        real = os.path.realpath(path)
        return real if any(_is_below(real, root)
                           for _given, root in self._folders) else None

    def _refused(self, given: str) -> AuthoringError:
        return AuthoringError(
            "not_allowed", f"'{given}' is not in a folder this server may "
            f"use. The user allows folders with --allow at its start",
            self.names()[:10])

    def name_of(self, path: str) -> str:
        for _given, root in self._folders:
            if _is_below(path, root):
                return os.path.relpath(path, root).replace(os.sep, "/")
        return os.path.basename(path)

    # -- loading -----------------------------------------------------------

    @contextmanager
    def open(self, given: str) -> Iterator[Project]:
        """The project as its file is now, nobody else at it meanwhile."""
        path = self.locate(given)
        with self._guard:
            lock = self._locks.setdefault(path, threading.RLock())
        with lock:
            revision = content_hash(path)
            with self._guard:
                project = self._loaded.pop(path, None)
            if project is None or project.revision != revision:
                project = self._load(path, revision)
            with self._guard:
                self._loaded[path] = project
                while len(self._loaded) > KEPT:
                    self._loaded.popitem(last=False)
            yield project

    def _load(self, path: str, revision: Optional[str]) -> Project:
        from config.models import Configuration
        name = self.name_of(path)
        for _attempt in range(3):
            with _heard() as messages:
                try:
                    config = Configuration.load(path)
                except Exception as error:
                    logger.exception("%s cannot be loaded", name)
                    raise AuthoringError(
                        "unreadable_project",
                        f"'{name}' cannot be loaded, the file is damaged"
                        + _line_of(error)) from None
            after = content_hash(path)
            if after is not None and after == revision:
                return Project(name, path, revision, config,
                               [self.without_folders(m) for m in messages])
            revision = after            # written while it was read
        raise AuthoringError("project_busy", f"'{name}' is being written, "
                             f"try again")

    def without_folders(self, text: str) -> str:
        """A message about a file names the file, not where people keep
        their things."""
        from utils.fixture_library import fixture_search_dirs
        from utils.paths import get_project_root
        folders = {path for path, _source in fixture_search_dirs()}
        folders.update(root for _given, root in self._folders)
        folders.update((get_project_root(), os.path.expanduser("~")))
        for folder in sorted(folders, key=len, reverse=True):
            if len(folder) > 1:
                for written in (folder, folder.replace("\\", "\\\\")):
                    for sep in ("\\\\", "\\", "/"):
                        text = text.replace(written + sep, "")
        return text


@contextmanager
def _heard():
    """The user warnings of this thread, as a list of texts."""
    messages: List[str] = []
    me = threading.get_ident()

    def listener(entry):
        if threading.get_ident() == me:
            messages.append(entry.message)
    log = user_warnings.get_log()
    log.add_listener(listener)
    try:
        # In an operation of its own, or a warning that was given once
        # already would only be counted.
        with log.operation("Load project"):
            yield messages
    finally:
        log.remove_listener(listener)


def _is_below(path: str, folder: str) -> bool:
    path, folder = os.path.normcase(path), os.path.normcase(folder)
    try:
        return path != folder and os.path.commonpath((path, folder)) == folder
    except ValueError:                  # another drive
        return False


def _has_ending(*paths: str) -> bool:
    return all(p.lower().endswith(PROJECT_EXTENSIONS) for p in paths)


def _is_project(path: str) -> bool:
    # Also where a link leads: settings.lms -> secrets.txt is none.
    if not _has_ending(path, os.path.realpath(path)) \
            or not os.path.isfile(path):
        return False
    try:
        with open(path, "rb") as file:
            return _PROJECT_KEY.search(file.read()) is not None
    except OSError:
        return False


def _line_of(error: Exception) -> str:
    mark = getattr(error, "problem_mark", None)
    return f" near line {mark.line + 1}" if mark else ""
