"""TIMELINE_EDIT_LOCK tells playback which lanes were edited. That the window
uses it everywhere: tests/e2e/edit_watch.py."""
import threading

import pytest

from utils.timeline_edit_lock import TimelineEditLock


@pytest.fixture
def lock():
    return TimelineEditLock()


def test_nothing_happened(lock):
    with lock.reading():
        with lock:                      # a helper that locks for itself
            pass
    assert lock.edited_since(lock.edits) == [] and lock.edits == 0


def test_the_lanes_each_once(lock):
    first, second = object(), object()
    for lane in (first, second, first):
        with lock.of(lane):
            with lock:
                pass
    assert lock.edits == 3
    assert lock.edited_since(0) == [first, second]
    assert lock.edited_since(2) == [first]


@pytest.mark.parametrize("unnamed", ["plain", "none"])
def test_an_edit_of_any_lane(lock, unnamed):
    with lock.of(object()):
        pass
    with lock if unnamed == "plain" else lock.of(None):
        pass
    assert lock.edited_since(0) is None
    assert lock.edited_since(2) == []


def test_after_too_many_it_may_be_any(lock):
    lane = object()
    for _ in range(lock.KEPT + 1):
        with lock.of(lane):
            pass
    assert lock.edited_since(1) == [lane]
    assert lock.edited_since(0) is None


def test_an_error_inside_still_counts_and_lets_go(lock):
    with pytest.raises(ValueError):
        with lock.of("lane"):
            raise ValueError
    assert lock.edited_since(0) == ["lane"]
    free = []
    thread = threading.Thread(
        target=lambda: free.append(lock._lock.acquire(timeout=5)))
    thread.start()
    thread.join()
    assert free == [True]
