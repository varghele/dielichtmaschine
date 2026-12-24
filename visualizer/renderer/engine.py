# visualizer/renderer/engine.py
# ModernGL render engine with PyQt6 integration

import logging
import time
import moderngl
from typing import Any, Optional

logger = logging.getLogger("visualizer.engine")

from PyQt6.QtWidgets import QWidget
from PyQt6.QtOpenGLWidgets import QOpenGLWidget
from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QSurfaceFormat

from .camera import OrbitCamera
from .stage import StageRenderer
from .stage_planes import StagePlaneHighlight
from .gizmo import CoordinateGizmo
from visualizer.lamp_drawing import create_fixture_manager
from .hdr import HDRPipeline


class RenderEngine(QOpenGLWidget):
    """
    ModernGL-based 3D render engine for PyQt6.

    Provides:
    - OpenGL context management
    - Orbit camera with mouse controls
    - Stage floor with grid
    - FPS counter
    - Window resize handling
    """

    def __init__(self, parent: Optional[QWidget] = None):
        """Initialize render engine."""
        # Set OpenGL format before creating widget
        fmt = QSurfaceFormat()
        fmt.setVersion(3, 3)
        fmt.setProfile(QSurfaceFormat.OpenGLContextProfile.CoreProfile)
        fmt.setDepthBufferSize(24)
        fmt.setSamples(4)  # MSAA
        QSurfaceFormat.setDefaultFormat(fmt)

        super().__init__(parent)

        # ModernGL context (created in initializeGL)
        self.ctx: Optional[moderngl.Context] = None

        # Camera
        self.camera = OrbitCamera()

        # Renderers (created in initializeGL)
        self.stage_renderer: Optional[StageRenderer] = None
        self.stage_planes: Optional[StagePlaneHighlight] = None
        self.gizmo_renderer: Optional[CoordinateGizmo] = None
        self.fixture_manager: Optional[Any] = None
        self.hdr: Optional[HDRPipeline] = None

        # Stage dimensions
        self.stage_width = 10.0
        self.stage_height = 6.0  # depth

        # Pending state captured before initializeGL fires. QOpenGLWidget
        # only initialises GL the first time it is shown, so an embedded
        # visualizer hosted on an inactive tab silently drops fixture /
        # grid / DMX updates pushed at config-load time. We buffer them
        # here and flush in initializeGL so the preview is correct the
        # moment the user first activates the tab.
        # The last state pushed into the engine, kept (not cleared) so
        # every initializeGL replays it: before the first one, and after
        # a context teardown + recreation, whose fresh renderers would
        # otherwise start with no fixtures, grid, plane or DMX.
        self._last_grid_size: Optional[float] = None
        self._last_fixtures: Optional[list] = None
        self._last_dmx: dict[int, bytes] = {}
        self._last_plane_highlight: Optional[tuple] = None  # (name, rig_height)

        # Mouse tracking
        self.setMouseTracking(True)
        self.last_mouse_pos = None
        self.mouse_button = None

        # FPS counter
        self.fps = 0.0
        self.frame_count = 0
        self.fps_time = time.time()
        self.last_frame_time = time.time()
        self._first_frame = True  # Debug flag

        # Render timer (60 FPS target). Parented so it dies with the
        # widget, and only running while the widget is shown (showEvent /
        # hideEvent): three embedded engines are built at startup on tabs
        # nobody is looking at, and each ticked at 60 Hz regardless.
        self.render_timer = QTimer(self)
        self.render_timer.setInterval(16)  # ~60 FPS
        self.render_timer.timeout.connect(self.update)

        # Enable keyboard focus
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def initializeGL(self):
        """Initialize OpenGL context and resources."""
        # Hook teardown first, so it is in place even when the moderngl
        # setup below fails. An embedded engine never receives a
        # closeEvent; the context's aboutToBeDestroyed is the one signal
        # guaranteed to fire while the GL objects can still be deleted
        # (Qt's documented QOpenGLWidget cleanup pattern).
        self._hook_context_teardown()
        try:
            # Create ModernGL context from existing OpenGL context
            # standalone=False tells ModernGL to use the existing Qt context
            from visualizer.renderer.gl_loader import prepare_moderngl
            prepare_moderngl()
            self.ctx = moderngl.create_context(standalone=False)

            # Get Qt's framebuffer object ID for rendering
            # QOpenGLWidget uses an FBO, not the default framebuffer
            self.qt_fbo_id = self.defaultFramebufferObject()
            logger.debug(f"Qt FBO ID: {self.qt_fbo_id}")

            # Enable depth testing
            self.ctx.enable(moderngl.DEPTH_TEST)

            # Enable blending for transparency
            self.ctx.enable(moderngl.BLEND)
            self.ctx.blend_func = moderngl.SRC_ALPHA, moderngl.ONE_MINUS_SRC_ALPHA

            # Create stage renderer
            self.stage_renderer = StageRenderer(
                self.ctx,
                self.stage_width,
                self.stage_height
            )

            # Highlighted stage-plane overlay (driven by the Stage tab's
            # plane picker).
            self.stage_planes = StagePlaneHighlight(
                self.ctx,
                self.stage_width,
                self.stage_height
            )

            # Create coordinate gizmo
            self.gizmo_renderer = CoordinateGizmo(self.ctx)

            # Create fixture manager
            self.fixture_manager = create_fixture_manager(self.ctx)

            # HDR offscreen + tonemap pass so additive beam contributions
            # don't clip the framebuffer to flat white. Sized lazily in
            # paintGL from the current widget dimensions.
            self.hdr = HDRPipeline(self.ctx)

            # Set camera to fit stage
            self.camera.set_stage_size(self.stage_width, self.stage_height)

            # Replay the last pushed state: updates that arrived before
            # this widget was first shown, or everything the previous
            # context held when Qt recreated it (reparenting).
            self._replay_state()

            logger.info(f"OpenGL initialized: {self.ctx.info['GL_RENDERER']}")
            logger.debug(f"  Stage size: {self.stage_width}m x {self.stage_height}m")
            logger.debug(f"  Camera distance: {self.camera.distance}")
            logger.debug(f"  Camera position: {self.camera.get_position()}")

        except Exception as e:
            logger.exception(f"Failed to initialize OpenGL: {e}")

    def resizeGL(self, width: int, height: int):
        """Handle window resize."""
        # Update camera aspect ratio
        if height > 0:
            self.camera.set_aspect(width / height)

        # Note: Viewport is set per-frame when binding the FBO

    def paintGL(self):
        """Render frame."""
        if not self.ctx:
            return

        # Debug: first frame info
        if self._first_frame:
            logger.debug(f"First frame rendering...")
            logger.debug(f"  Viewport: {self.ctx.viewport}")
            logger.debug(f"  Stage renderer: {self.stage_renderer is not None}")
            # Check for OpenGL errors
            try:
                error = self.ctx.error
                if error != "GL_NO_ERROR":
                    logger.warning(f"  OpenGL error: {error}")
            except Exception:
                pass
            self._first_frame = False

        # Calculate FPS
        self._update_fps()

        # Resolve the Qt LDR FBO once so we can target it for the tonemap
        # and for LDR-only overlays (gizmo). Qt's FBO ID can change on
        # resize.
        qt_fbo_id = self.defaultFramebufferObject()
        qt_fbo = self.ctx.detect_framebuffer(qt_fbo_id)
        self.ctx.fbo = qt_fbo

        # Framebuffer pixels: Qt sizes the widget in logical ones, which
        # are fewer on a scaled display (docs/gl-gotchas.md #5).
        size = self.size() * self.devicePixelRatioF()
        w, h = size.width(), size.height()
        self.ctx.viewport = (0, 0, w, h)

        # Get view-projection matrix
        mvp = self.camera.get_view_projection_matrix()

        # --- Scene pass: render to HDR offscreen ---
        if self.hdr is not None:
            self.hdr.resize(w, h)
            self.hdr.bind()
            self.ctx.viewport = (0, 0, w, h)
            self.hdr.clear(0.05, 0.05, 0.08, 1.0)

            if self.stage_renderer:
                self.stage_renderer.render(mvp)
            if self.fixture_manager:
                self.fixture_manager.render(mvp)
            # Plane highlight after fixtures: alpha-blends over the scene
            # while the depth test still lets chassis in front occlude it.
            if self.stage_planes:
                self.stage_planes.render(mvp)

            # --- Tonemap pass: HDR → Qt LDR FBO ---
            self.hdr.tonemap_to(qt_fbo)
            self.ctx.viewport = (0, 0, w, h)
        else:
            # Fallback path if HDR init failed: render direct to Qt FBO.
            qt_fbo.use()
            qt_fbo.clear(0.05, 0.05, 0.08, 1.0)
            if self.stage_renderer:
                self.stage_renderer.render(mvp)
            if self.fixture_manager:
                self.fixture_manager.render(mvp)
            if self.stage_planes:
                self.stage_planes.render(mvp)

        # Render coordinate gizmo last to the LDR FBO so the UI overlay
        # isn't affected by the tonemap curve.
        if self.gizmo_renderer:
            view_matrix = self.camera.get_view_matrix()
            self.gizmo_renderer.render(view_matrix, w, h)

    def _update_fps(self):
        """Update FPS counter."""
        self.frame_count += 1
        current_time = time.time()

        # Update FPS every second
        elapsed = current_time - self.fps_time
        if elapsed >= 1.0:
            self.fps = self.frame_count / elapsed
            self.frame_count = 0
            self.fps_time = current_time

        self.last_frame_time = current_time

    def get_fps(self) -> float:
        """Get current FPS."""
        return self.fps

    def set_stage_size(self, width: float, height: float):
        """
        Update stage dimensions.

        Unchanged sizes return without touching anything: set_config's
        contract is "call me liberally" (three embedded engines each
        receive it on construction, on every config rebind and on song
        load), so the redundant-call half of that contract lives HERE.
        Safe because every init path re-applies the current size
        independently - initializeGL constructs stage_renderer and
        stage_planes WITH self.stage_width/height and re-syncs the
        camera (2026-07-21; the old unconditional print pair flooded
        the startup log six-plus times).

        Args:
            width: Stage width in meters
            height: Stage depth in meters
        """
        if width == self.stage_width and height == self.stage_height:
            return
        logger.debug("stage size %sx%sm", width, height)
        self.stage_width = width
        self.stage_height = height

        if self.stage_renderer:
            # Make sure we're in the right OpenGL context
            self.makeCurrent()
            self.stage_renderer.set_size(width, height)
            self.doneCurrent()

        if self.stage_planes:
            # GL-free: only marks geometry dirty for the next render.
            self.stage_planes.set_stage_size(width, height)

        self.camera.set_stage_size(width, height)

    def set_highlighted_plane(self, name: Optional[str], rig_height: float = 3.0):
        """Highlight one face of the stage bounding cuboid (None clears).

        Args:
            name: One of Floor / Ceiling / Front / Back / Left / Right, or None
            rig_height: Cuboid ceiling height in meters (typically the
                tallest fixture's Z, min 3.0 — same rule as autogen's
                compute_stage_planes)
        """
        self._last_plane_highlight = (name, rig_height)
        if self.stage_planes:
            # Setters are GL-free; the VBO rebuild happens inside render.
            self.stage_planes.set_rig_height(rig_height)
            self.stage_planes.set_highlight(name)
            self.update()

    def set_grid_size(self, grid_size: float):
        """
        Update grid spacing.

        Args:
            grid_size: Grid spacing in meters
        """
        self._last_grid_size = grid_size
        if self.stage_renderer:
            # Make sure we're in the right OpenGL context
            self.makeCurrent()
            self.stage_renderer.set_grid_size(grid_size)
            self.doneCurrent()
            logger.debug(f"RenderEngine: Grid size updated to {grid_size}m")

    def update_fixtures(self, fixtures_data: list):
        """
        Update fixtures from TCP data.

        Args:
            fixtures_data: List of fixture dictionaries from TCP message
        """
        self._last_fixtures = fixtures_data
        if self.fixture_manager:
            self.makeCurrent()
            self.fixture_manager.update_fixtures(fixtures_data)
            self.doneCurrent()

    def update_dmx(self, universe: int, dmx_data: bytes):
        """
        Update fixture DMX values from ArtNet data.

        Args:
            universe: Universe number
            dmx_data: 512 bytes of DMX data
        """
        self._last_dmx[universe] = dmx_data
        if self.fixture_manager:
            self.fixture_manager.update_dmx(universe, dmx_data)

    def rebuild_lamps(self):
        """Draw the lamps in the way that is chosen now
        (visualizer/lamp_drawing.py)."""
        if self.fixture_manager is None:
            return      # initializeGL asks for the way itself
        self.makeCurrent()
        self.fixture_manager.release()
        self.fixture_manager = create_fixture_manager(self.ctx)
        self._replay_state()
        self.doneCurrent()
        self.update()

    def _replay_state(self):
        """Push the last state the engine was given into freshly built
        renderers (called by initializeGL, so after a context recreation
        too). The state is kept, never cleared: the next recreation
        replays it again.

        Split out so unit tests can exercise the replay against mock
        renderers without needing a real OpenGL context.
        """
        if self._last_grid_size is not None and self.stage_renderer:
            self.stage_renderer.set_grid_size(self._last_grid_size)
        if self._last_fixtures is not None and self.fixture_manager:
            self.fixture_manager.update_fixtures(self._last_fixtures)
        if self.fixture_manager:
            for uni, dmx in self._last_dmx.items():
                self.fixture_manager.update_dmx(uni, dmx)
        if self._last_plane_highlight is not None and self.stage_planes:
            name, rig_height = self._last_plane_highlight
            self.stage_planes.set_rig_height(rig_height)
            self.stage_planes.set_highlight(name)

    def reset_camera(self):
        """Reset camera to default position."""
        self.camera.reset()

    # --- Mouse Event Handlers ---

    def mousePressEvent(self, event):
        """Handle mouse button press."""
        self.last_mouse_pos = event.position()
        self.mouse_button = event.button()

    def mouseReleaseEvent(self, event):
        """Handle mouse button release."""
        self.last_mouse_pos = None
        self.mouse_button = None

    def mouseMoveEvent(self, event):
        """Handle mouse movement."""
        if self.last_mouse_pos is None:
            return

        pos = event.position()
        delta_x = pos.x() - self.last_mouse_pos.x()
        delta_y = pos.y() - self.last_mouse_pos.y()

        if self.mouse_button == Qt.MouseButton.LeftButton:
            # Orbit camera
            self.camera.orbit(delta_x, delta_y)

        elif self.mouse_button == Qt.MouseButton.RightButton:
            # Pan camera
            self.camera.pan(delta_x, delta_y)

        elif self.mouse_button == Qt.MouseButton.MiddleButton:
            # Also pan with middle button
            self.camera.pan(delta_x, delta_y)

        self.last_mouse_pos = pos

    def wheelEvent(self, event):
        """Handle mouse wheel scroll."""
        delta = event.angleDelta().y() / 120.0  # Normalize to +/- 1
        self.camera.zoom(delta)

    def keyPressEvent(self, event):
        """Handle key press."""
        if event.key() == Qt.Key.Key_Home:
            self.reset_camera()
        elif event.key() == Qt.Key.Key_R:
            self.reset_camera()

    # --- Visibility ---

    def showEvent(self, event):
        """Resume the render tick when the widget becomes visible."""
        super().showEvent(event)
        if not self.render_timer.isActive():
            self.render_timer.start()

    def hideEvent(self, event):
        """Pause the render tick while hidden (inactive tab, closed
        window). DMX and fixture updates keep landing in renderer state
        and show on the first frame after the next showEvent."""
        self.render_timer.stop()
        super().hideEvent(event)

    # --- Cleanup ---

    def _hook_context_teardown(self):
        """Connect the current Qt GL context's aboutToBeDestroyed to the
        GL release. Qt calls initializeGL once per context (again only
        after recreating it), so every context is connected exactly once
        and its connections die with it. No identity bookkeeping: a
        recreated context can reuse the old one's address, and PyQt can
        then hand back the stale wrapper."""
        context = self.context()
        if context is not None:
            context.aboutToBeDestroyed.connect(self._release_gl)

    def _release_gl(self):
        """Release every GPU resource with this widget's context current.

        moderngl deletes GL names in whatever context is current; without
        makeCurrent() they would land in another engine's context (or in
        none). Idempotent, and a no-op for an engine that never
        initialised, so it never pokes a context it did not touch.
        """
        owned = [
            "fixture_manager", "stage_renderer", "stage_planes",
            "gizmo_renderer", "hdr",
        ]
        if self.ctx is None and all(getattr(self, a) is None for a in owned):
            return
        try:
            self.makeCurrent()
            current = True
        except RuntimeError:
            # The C++ widget is already gone (aboutToBeDestroyed from the
            # QOpenGLWidget destructor), so nothing can be made current.
            # Only drop the references then: a release would issue GL
            # deletes with no context or a foreign one current, and the
            # dying context frees its objects anyway.
            current = False
        try:
            for attr in owned:
                obj = getattr(self, attr)
                setattr(self, attr, None)
                if obj is not None and current:
                    try:
                        obj.release()
                    except Exception as e:
                        logger.debug("releasing %s failed: %s", attr, e)
            # The context last, after every object that lives in it.
            ctx, self.ctx = self.ctx, None
            if ctx is not None and current:
                try:
                    ctx.release()
                except Exception as e:
                    logger.debug("releasing the moderngl context failed: %s", e)
        finally:
            if current:
                try:
                    self.doneCurrent()
                except RuntimeError:
                    pass

    def cleanup(self):
        """Stop rendering and release GPU resources."""
        if self.render_timer:
            self.render_timer.stop()
        self._release_gl()

    def closeEvent(self, event):
        """Handle widget close."""
        self.cleanup()
        super().closeEvent(event)
