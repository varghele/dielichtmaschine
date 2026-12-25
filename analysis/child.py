"""Work in a process of its own: what cannot be stopped in a thread, or
must not take the caller along when it crashes.

The order goes to the child as JSON over stdin, the answer comes back as
the last line of its stdout. A child ends when it is cancelled, when it
takes too long, and by itself when its parent is gone."""

import json
import logging
import os
import subprocess
import sys
import threading
import time
from typing import Callable, Optional

from authoring.errors import AuthoringError

logger = logging.getLogger(__name__)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
#: The child ended without an answer, or with an error nobody expected.
CRASHED = "crashed"


def run(module: str, order: dict, timeout_s: float,
        cancelled: Optional[Callable[[], bool]] = None) -> dict:
    """What ``serve`` answers in ``python -m module``. Errors of the child
    are raised here; one with the code CRASHED is for the caller to put
    into words."""
    child = subprocess.Popen(
        [sys.executable, "-m", module], cwd=ROOT, stdin=subprocess.PIPE,
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
        encoding="utf-8")
    data = json.dumps({"parent": os.getpid(), "order": order})
    end = time.monotonic() + timeout_s
    try:
        while True:
            try:
                said, _none = child.communicate(data, timeout=0.1)
                break
            except subprocess.TimeoutExpired:
                data = None         # it has been sent
            if cancelled and cancelled():
                raise AuthoringError("cancelled", "Cancelled, there is no "
                                     "result")
            if time.monotonic() > end:
                raise AuthoringError("too_slow", f"It was not done after "
                                     f"{timeout_s:g} s")
    finally:
        if child.poll() is None:
            child.kill()
            child.communicate()
    try:
        answer = json.loads(said.strip().splitlines()[-1])
    except (IndexError, ValueError):
        logger.warning("%s ended with code %s and no answer", module,
                       child.returncode)
        raise AuthoringError(CRASHED, f"code {child.returncode}") from None
    if "error" in answer:
        if answer["error"] == CRASHED:
            logger.warning("%s failed: %s", module, answer["log"])
        raise AuthoringError(answer["error"], answer["text"],
                             answer.get("candidates", ()))
    return answer


def serve(work: Callable[[dict], dict]) -> int:
    """The main program of a child."""
    given = json.loads(sys.stdin.read())
    threading.Thread(target=_end_with, args=(given["parent"],),
                     daemon=True).start()
    try:
        answer = work(given["order"])
    except AuthoringError as error:
        answer = {"error": error.code, "text": str(error),
                  "candidates": error.candidates}
    except Exception as error:
        import traceback
        # The text could name folders: only the kind of it is for answers.
        answer = {"error": CRASHED, "text": type(error).__name__,
                  "log": traceback.format_exc()}
    print("\n" + json.dumps(answer), flush=True)
    return 0


def _end_with(parent: int) -> None:
    """Nobody waits for the answer once the parent is gone, however it
    ended."""
    if sys.platform == "win32":
        import _winapi
        try:
            handle = _winapi.OpenProcess(_winapi.SYNCHRONIZE, False, parent)
        except OSError:
            os._exit(1)
        _winapi.WaitForSingleObject(handle, _winapi.INFINITE)
    else:
        while os.getppid() == parent:
            time.sleep(0.5)
    os._exit(1)
