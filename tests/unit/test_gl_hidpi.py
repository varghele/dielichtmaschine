"""On a scaled display the 3D views draw at the framebuffer's size.

QOpenGLWidget sizes itself in logical pixels and its framebuffer in
device pixels. Both views passed the logical size to GL: at 200 percent
the orientation preview filled the lower-left quarter, and the main view
rendered at half resolution with its gizmo in mid-stage.
"""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest


def _scaled(cls, ratio):
    class Scaled(cls):
        def devicePixelRatioF(self):  # noqa: N802 (Qt API)
            return ratio

        def defaultFramebufferObject(self):  # noqa: N802 (Qt API)
            return 1
    return Scaled


@pytest.mark.parametrize("ratio, pixels", [
    (1.0, (401, 300)), (1.5, (602, 450)), (2.0, (802, 600))])
def test_the_main_view_renders_in_device_pixels(qapp, ratio, pixels):
    from visualizer.renderer.engine import RenderEngine
    engine = _scaled(RenderEngine, ratio)()
    engine.resize(401, 300)
    engine.ctx = SimpleNamespace(
        viewport=None, error=None, detect_framebuffer=lambda _id: MagicMock())
    engine.hdr = MagicMock()
    engine.gizmo_renderer = MagicMock()
    try:
        engine.paintGL()
        assert engine.ctx.viewport == (0, 0, *pixels)
        engine.hdr.resize.assert_called_once_with(*pixels)
        assert engine.gizmo_renderer.render.call_args.args[1:] == pixels
    finally:
        engine.ctx = engine.hdr = engine.gizmo_renderer = None
        engine.deleteLater()


@pytest.mark.parametrize("ratio, pixels", [
    (1.0, (400, 300)), (1.5, (600, 450)), (2.0, (800, 600))])
def test_the_orientation_preview_fills_its_framebuffer(qapp, ratio, pixels):
    from gui.dialogs.orientation_dialog import OrientationPreviewWidget
    preview = _scaled(OrientationPreviewWidget, ratio)()
    preview.resize(400, 300)
    viewports = []

    class Context:
        def __setattr__(self, name, value):
            if name == "viewport":
                viewports.append(value)
            object.__setattr__(self, name, value)

        def detect_framebuffer(self, _id):
            return MagicMock()
    preview.ctx = Context()
    preview.get_view_projection = MagicMock(side_effect=StopIteration)
    try:
        with pytest.raises(StopIteration):  # the viewport is set by then
            preview.paintGL()
        assert viewports == [(0, 0, *pixels)]
    finally:
        preview.ctx = None
        preview.deleteLater()
