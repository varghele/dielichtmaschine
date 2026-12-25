"""Who else has to do with a project file?

Another window, a sync folder or a script can write the file while it is
open here. Saving over that would lose the other change without a word,
so the shell remembers what it last saw and asks before it overwrites
something else (:class:`SeenFile`, MainWindow.save_configuration).

The other way round, a program that writes project files has to know which
of them are open in a window with unsaved changes. Each window says so in
a small file of its own (:class:`OpenMarker`), and :func:`windows_with`
reads them. A window that crashed leaves its file behind; it is told from
a living one by its process, start time included, because a process id is
used again."""

import hashlib
import json
import logging
import os
import subprocess
import sys
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import List, Optional

logger = logging.getLogger(__name__)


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


# -- which projects are open --------------------------------------------------

#: Written into every marker. A reader takes the fields it knows, so this
#: only changes when one of them gets another meaning.
MARKER_FORMAT = 1

#: The process is there, but nobody says since when.
_UNKNOWN_START = "?"


def same_path(path: str) -> str:
    """One spelling for all ways to name a file: absolute, links resolved,
    and on Windows without regard to case."""
    return os.path.normcase(os.path.realpath(path))


def markers_folder() -> str:
    from utils.app_identity import user_data_dir
    return os.path.join(user_data_dir(), "open_projects")


@dataclass(frozen=True)
class OpenWindow:
    pid: int
    project: str
    unsaved: bool
    since: str          # when the window last said so, ISO 8601, UTC


class OpenMarker:
    """What one window has open. The file is JSON::

        {"format": 1, "pid": 4711, "started": "<see process_started>",
         "project": "/shows/tour.lms", "unsaved": true,
         "updated": "2026-12-25T20:15:00+00:00"}

    A window calls :meth:`show` when it opens or saves a project and when
    the project gets its first unsaved change (cheap to call often: it
    writes only what is new), and :meth:`close` at the end. A project that
    was never saved has no path and no marker. Nothing here raises: a full
    disk must not keep the app from working."""

    def __init__(self, folder: Optional[str] = None):
        self._folder = folder or markers_folder()
        self._path = os.path.join(
            self._folder, f"{os.getpid()}-{uuid.uuid4().hex[:8]}.json")
        self._shown = None

    def show(self, project: Optional[str], unsaved: bool) -> None:
        if not project:
            return self.close()
        now = (same_path(project), bool(unsaved))
        if now == self._shown:
            return
        data = {"format": MARKER_FORMAT, "pid": os.getpid(),
                "started": process_started(os.getpid()),
                "project": now[0], "unsaved": now[1],
                "updated": datetime.now(timezone.utc).isoformat(
                    timespec="seconds")}
        from config.models import atomic_write
        try:
            os.makedirs(self._folder, exist_ok=True)
            if self._shown is None:
                remove_stale_markers(self._folder)
            # Never half written, and patient with a reader on Windows.
            atomic_write(self._path, lambda file: json.dump(data, file),
                         encoding="utf-8")
            self._shown = now
        except OSError:
            logger.warning("Cannot write %s", self._path, exc_info=True)

    def close(self) -> None:
        self._shown = None
        try:
            os.remove(self._path)
        except OSError:
            pass                        # there was none


def windows_with(project: str, folder: Optional[str] = None
                 ) -> List[OpenWindow]:
    """The living windows that have ``project`` open."""
    wanted = same_path(project)
    return [window for _path, window in _markers(folder or markers_folder())
            if window is not None and window.project == wanted]


def remove_stale_markers(folder: str) -> None:
    """Delete what crashed windows left behind."""
    for path, window in list(_markers(folder)):
        if window is None:
            try:
                os.remove(path)
            except OSError:
                pass


def _markers(folder: str):
    """(path, window) of every marker, None for one whose process is
    gone. One that cannot be read says nothing and is left out."""
    try:
        names = sorted(os.listdir(folder))
    except OSError:
        return
    for name in names:
        if not name.endswith(".json"):
            continue
        path = os.path.join(folder, name)
        try:
            with open(path, encoding="utf-8") as file:
                data = json.load(file)
            window = OpenWindow(int(data["pid"]), str(data["project"]),
                                bool(data["unsaved"]),
                                str(data.get("updated", "")))
            started = data["started"]
        except (OSError, ValueError, KeyError, TypeError):
            continue
        now = process_started(window.pid)
        gone = now is None or (
            now != started and _UNKNOWN_START not in (now, started))
        yield path, None if gone else window


def process_started(pid: int) -> Optional[str]:
    """When the process started, as a text to compare, None when there is
    no such process. Together with the id it names one process for good."""
    if pid <= 0:
        return None
    if sys.platform == "win32":
        return _started_windows(pid)
    if sys.platform.startswith("linux"):
        return _started_linux(pid)
    done = subprocess.run(["ps", "-o", "lstart=", "-p", str(pid)],
                          capture_output=True, text=True)
    return done.stdout.strip() or None


def _started_linux(pid: int) -> Optional[str]:
    try:
        with open(f"/proc/{pid}/stat", encoding="utf-8",
                  errors="replace") as file:
            # The name of the program can hold spaces and brackets.
            fields = file.read().rsplit(")", 1)[1].split()
    except FileNotFoundError:
        return None
    except (OSError, IndexError):
        return _UNKNOWN_START
    if fields[0] in "ZX":               # ended, its parent has not looked
        return None
    try:
        with open("/proc/sys/kernel/random/boot_id") as file:
            boot = file.read().strip()
    except OSError:
        boot = ""
    return f"{boot} {fields[19]}"       # clock ticks since the boot


def _started_windows(pid: int) -> Optional[str]:
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL,
                                   wintypes.DWORD)
    kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.GetProcessTimes.argtypes = (
        wintypes.HANDLE,) + (ctypes.POINTER(wintypes.FILETIME),) * 4
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    query, synchronize, no_such_process, timeout = 0x1000, 0x100000, 87, 0x102
    handle = kernel.OpenProcess(query | synchronize, False, pid)
    if not handle:
        # Refused: it is there and belongs to somebody else.
        return None if ctypes.get_last_error() == no_such_process \
            else _UNKNOWN_START
    try:
        # An ended process stays known while somebody holds a handle.
        if kernel.WaitForSingleObject(handle, 0) != timeout:
            return None
        times = [wintypes.FILETIME() for _ in range(4)]
        if not kernel.GetProcessTimes(handle, *map(ctypes.byref, times)):
            return _UNKNOWN_START
        return str((times[0].dwHighDateTime << 32) | times[0].dwLowDateTime)
    finally:
        kernel.CloseHandle(handle)
