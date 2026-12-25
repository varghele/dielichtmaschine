"""Long work: it runs in a thread while the client asks how far it is.

Every piece of long work is a job. The tool that starts it waits a little
and answers directly when that was enough, otherwise with the name of the
job (docs/mcp-plan.md, "Long work")."""

import logging
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import Callable, List, Optional, Tuple

from authoring.errors import AuthoringError, unknown

logger = logging.getLogger(__name__)

#: Jobs that work at the same time, that may be open, and ended ones kept.
AT_ONCE, MOST_OPEN, KEPT = 2, 8, 20
#: Longest wait for the jobs at the end of the server.
CLOSE_S = 5.0


@dataclass
class Result:
    text: str
    picture: Optional[bytes] = None     # a JPEG
    #: Name and revision, when the work has changed the project.
    project: Optional[object] = None


class Job:
    """What the work gets: it asks ``cancelled``, or calls ``progress``,
    which ends it."""

    def __init__(self, name: str, title: str, project):
        self.name, self.title, self.project = name, title, project
        self.result: Optional[Result] = None
        self.error: Optional[Exception] = None
        self._cancel, self._ended = threading.Event(), threading.Event()
        self._share: Optional[float] = None
        self._begun: Optional[float] = None
        self._step = ""

    def cancelled(self) -> bool:
        return self._cancel.is_set()

    def step(self, text: str) -> None:
        """What it does now, for whoever asks."""
        self._step, self._share = text, None
        self._stop_here()

    def progress(self, done: int, all_: int) -> None:
        self._share = done / all_
        self._stop_here()

    def _stop_here(self) -> None:
        if self.cancelled():
            raise AuthoringError("cancelled", "Cancelled")

    # -- for the server ---------------------------------------------------

    def cancel(self) -> None:
        self._cancel.set()

    @property
    def ended(self) -> bool:
        return self._ended.is_set()

    @property
    def was_cancelled(self) -> bool:
        return self.ended and isinstance(self.error, AuthoringError) \
            and self.error.code == "cancelled"

    def state(self) -> str:
        if self.was_cancelled:
            return "cancelled"
        if self.ended:
            return "failed" if self.error else "done"
        if self.cancelled():
            return "being cancelled"
        begun, share = self._begun, self._share
        if begun is None:
            return "waiting for its turn"
        return f"running for {time.monotonic() - begun:.0f} s" \
            + (f", {self._step}" if self._step else "") \
            + (f" {share:.0%}" if share is not None else "")

    def run(self, work: Callable[["Job"], Result],
            turn: threading.Semaphore) -> None:
        mine = False
        try:
            while not mine:
                self._stop_here()
                mine = turn.acquire(timeout=0.1)
            self._begun = time.monotonic()
            self.result = work(self)
        except Exception as error:
            self.error = error
        finally:
            if mine:
                turn.release()
            self._ended.set()


class Jobs:
    def __init__(self):
        self._jobs: "OrderedDict[str, Job]" = OrderedDict()
        self._open = {}                 # what was asked for -> its job
        self._threads: List[threading.Thread] = []
        self._turn = threading.Semaphore(AT_ONCE)
        self._guard = threading.Lock()
        self._count = 0
        self._closed = False

    def start(self, asked, title: str, project,
              work: Callable[[Job], Result]) -> Tuple[Job, bool]:
        """The job, and whether it is a new one: who asks again for what is
        being done gets the same. ``project``: name and revision of what it
        works on, for the answer."""
        with self._guard:
            open_ = {key: job for key, job in self._open.items()
                     if not (job.ended or job.cancelled())}
            self._open = open_
            if asked in open_:
                return open_[asked], False
            if self._closed or sum(not job.ended for job
                                   in self._jobs.values()) >= MOST_OPEN:
                raise AuthoringError(
                    "too_many_jobs", f"{MOST_OPEN} jobs are open. Wait for "
                    f"one, or cancel one with the tool job")
            self._count += 1
            job = Job(f"J{self._count}", title, project)
            self._jobs[job.name] = open_[asked] = job
            for name in [n for n, j in self._jobs.items() if j.ended][:-KEPT]:
                del self._jobs[name]
            # A daemon: the end of the server waits in close(), not for ever.
            thread = threading.Thread(target=job.run, args=(work, self._turn),
                                      name=job.name, daemon=True)
            self._threads = [t for t in self._threads if t.is_alive()]
            self._threads.append(thread)
            thread.start()
        return job, True

    def get(self, name: str) -> Job:
        with self._guard:
            if name in self._jobs:
                return self._jobs[name]
            raise unknown("job", name, self._jobs)

    def all(self) -> List[Job]:
        with self._guard:
            return list(self._jobs.values())

    def close(self) -> None:
        """Cancel everything and wait until nothing of it is left."""
        with self._guard:
            self._closed = True
            threads = list(self._threads)
            for job in self._jobs.values():
                job.cancel()
        end = time.monotonic() + CLOSE_S
        for thread in threads:
            thread.join(max(0.0, end - time.monotonic()))
            if thread.is_alive():
                logger.warning("The job %s did not end", thread.name)
