"""Lets moderngl use the OpenGL context of a Qt widget on every Linux.

moderngl 5.12 opens ``libEGL.so`` and ``libGL.so``. Those names only exist
where the developer packages are installed; everybody else has
``libEGL.so.1`` and ``libGL.so.1``, and all 3D views stayed black there
(found by tests/desk in v1.5.6).
"""

import ctypes
import logging
import sys

import moderngl

logger = logging.getLogger(__name__)

#: (library, its "current context" call, its "find a function" call)
_APIS = [
    ("EGL", "eglGetCurrentContext", "eglGetProcAddress"),
    ("GL", "glXGetCurrentContext", "glXGetProcAddress"),
]


def _open(name):
    for suffix in (".so.1", ".so"):
        try:
            return ctypes.CDLL(f"lib{name}{suffix}")
        except OSError:
            continue
    return None


class _Loader:
    """What moderngl.init_context expects of a loader."""

    def __init__(self):
        for name, current, lookup in _APIS:
            library = _open(name)
            if library is None:
                continue
            get_current = getattr(library, current)
            get_current.restype = ctypes.c_void_p
            if not get_current():
                continue
            find = ctypes.cast(
                getattr(library, lookup),
                ctypes.CFUNCTYPE(ctypes.c_ulonglong, ctypes.c_char_p))

            def load(function, library=library, find=find):
                address = find(function.encode())
                if address:
                    return address
                symbol = getattr(library, function, None)
                return ctypes.cast(symbol, ctypes.c_void_p).value or 0 \
                    if symbol else 0

            self.load_opengl_function = load
            return
        raise RuntimeError("No current OpenGL context")

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def release(self):
        pass


def prepare_moderngl() -> None:
    """Call with the widget's context current, before
    ``moderngl.create_context(standalone=False)``. If it does not work out,
    moderngl tries its own way and reports the error."""
    if not sys.platform.startswith("linux") \
            or moderngl._store.default_context is not None:
        return
    try:
        moderngl.init_context(loader=_Loader())
    except Exception:
        logger.debug("OpenGL loader failed; leaving it to moderngl",
                     exc_info=True)
