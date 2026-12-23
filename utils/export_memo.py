"""What one QLC+ export has already looked up.

An export asks the same things for every lamp in every step: which channels
a mode has, how its shutter opens, where a head has to aim. The answers
cannot change while it runs, so ``one_export`` opens a memo for its length
and ``kept`` answers from it. Without an open memo ``kept`` just calculates;
native playback, on its own thread, never sees one.
"""
from __future__ import annotations

import contextvars
import functools

_MEMO = contextvars.ContextVar("export_memo", default=None)


def one_export(export):
    """Decorator: everything ``export`` does shares one memo."""
    @functools.wraps(export)
    def wrapper(*args, **kwargs):
        token = _MEMO.set({})
        try:
            return export(*args, **kwargs)
        finally:
            _MEMO.reset(token)
    return wrapper


def kept(what: str, objects: tuple, values: tuple, make):
    """``make()``, once per export for the same ``objects`` (by identity,
    kept alive so an id cannot come back) and ``values`` (hashable). The
    result is shared: callers must not change it."""
    memo = _MEMO.get()
    if memo is None:
        return make()
    key = (what, *map(id, objects), values)
    found = memo.get(key)
    if found is None:
        found = memo[key] = (make(), objects)
    return found[0]
