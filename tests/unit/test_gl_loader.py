"""The 3D views find OpenGL without the developer packages (v1.5.6)."""

import ctypes
import sys

import moderngl
import pytest

from visualizer.renderer import gl_loader


class _Function:
    """A C function of a stand-in library."""

    def __init__(self, result):
        self.result = result

    def __call__(self, *args):
        return self.result


class _Library:
    def __init__(self, context):
        for _, current, lookup in gl_loader._APIS:
            setattr(self, current, _Function(context))
            setattr(self, lookup, ctypes.CFUNCTYPE(
                ctypes.c_ulonglong, ctypes.c_char_p)(lambda name: 4711))


def test_the_names_every_linux_has_come_first(monkeypatch):
    opened = []

    def cdll(name):
        opened.append(name)
        if name.endswith(".so"):
            return "library"
        raise OSError(name)

    monkeypatch.setattr(gl_loader.ctypes, "CDLL", cdll)
    assert gl_loader._open("GL") == "library"
    assert opened == ["libGL.so.1", "libGL.so"]


def test_the_api_with_the_current_context_is_used(monkeypatch):
    libraries = {"EGL": _Library(None), "GL": _Library(1)}
    asked = []
    monkeypatch.setattr(gl_loader, "_open", lambda name: (
        asked.append(name), libraries[name])[1])
    assert gl_loader._Loader().load_opengl_function("glClear") == 4711
    assert asked == ["EGL", "GL"]


def test_without_a_context_it_says_so(monkeypatch):
    monkeypatch.setattr(gl_loader, "_open", lambda name: None)
    with pytest.raises(RuntimeError):
        gl_loader._Loader()


@pytest.mark.parametrize("platform, existing, calls", [
    ("linux", None, 1), ("linux", object(), 0), ("win32", None, 0)])
def test_only_the_first_context_on_linux_needs_it(
        monkeypatch, platform, existing, calls):
    made = []
    monkeypatch.setattr(sys, "platform", platform)
    monkeypatch.setattr(moderngl._store, "default_context", existing)
    monkeypatch.setattr(gl_loader, "_Loader", lambda: "loader")
    monkeypatch.setattr(moderngl, "init_context",
                        lambda loader: made.append(loader))
    gl_loader.prepare_moderngl()
    assert made == ["loader"] * calls
