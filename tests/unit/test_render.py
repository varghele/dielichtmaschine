# tests/unit/test_render.py
"""Unit tests for offline rendering components."""

import os
import pytest

from utils.render.camera_presets import CAMERA_PRESETS, _compute_distance


class TestCameraPresets:

    def test_all_presets_exist(self):
        expected = ["Front", "Front-Left 45", "Front-Right 45", "Top-Down", "Wide"]
        for name in expected:
            assert name in CAMERA_PRESETS, f"Missing preset: {name}"

    def test_preset_has_description(self):
        for name, preset in CAMERA_PRESETS.items():
            assert 'description' in preset
            assert isinstance(preset['description'], str)

    def test_preset_has_get_params(self):
        for name, preset in CAMERA_PRESETS.items():
            assert 'get_params' in preset
            assert callable(preset['get_params'])

    def test_preset_returns_required_keys(self):
        for name, preset in CAMERA_PRESETS.items():
            params = preset['get_params'](10.0, 6.0)
            assert 'azimuth' in params
            assert 'elevation' in params
            assert 'distance' in params
            assert 'target' in params
            assert len(params['target']) == 3

    def test_compute_distance_scales_with_stage(self):
        small = _compute_distance(5.0, 3.0)
        large = _compute_distance(20.0, 12.0)
        assert large > small

    def test_compute_distance_minimum(self):
        assert _compute_distance(0.1, 0.1) >= 5.0

    def test_front_camera_centered(self):
        params = CAMERA_PRESETS["Front"]["get_params"](10.0, 6.0)
        assert params['azimuth'] == 0.0  # Centered
        assert params['elevation'] > 0  # Looking slightly down

    def test_top_down_high_elevation(self):
        params = CAMERA_PRESETS["Top-Down"]["get_params"](10.0, 6.0)
        assert params['elevation'] >= 80.0


class TestOfflineRendererInit:
    """Test OfflineRenderer initialization without actually rendering."""

    def test_import(self):
        from utils.render.offline_renderer import OfflineRenderer
        assert OfflineRenderer is not None

    def test_cancel_flag(self):
        from utils.render.offline_renderer import OfflineRenderer
        renderer = OfflineRenderer.__new__(OfflineRenderer)
        renderer._cancelled = False
        renderer.cancel()
        assert renderer._cancelled is True


@pytest.mark.parametrize("muted, solo, heard", [
    ("", "", "AB"), ("A", "", "B"), ("", "A", "A"), ("", "AB", "AB"),
    ("A", "A", ""), ("B", "A", "A"),
])
def test_mute_and_solo_pick_the_lanes_of_the_video(muted, solo, heard):
    """#37, review 2026-12: one rule for playback, export and video."""
    from config.models import (
        Configuration, Fixture, FixtureGroup, LightLane, Song, TimelineData)
    from utils.render.offline_renderer import OfflineRenderer
    fixtures = [Fixture(universe=1, address=1 + i, manufacturer="M",
                        model="X", name=name, groups=[name],
                        current_mode="", type="PAR", available_modes=[])
                for i, name in enumerate("AB")]
    renderer = OfflineRenderer.__new__(OfflineRenderer)
    renderer.config = Configuration(
        fixtures=fixtures,
        groups={f.name: FixtureGroup(f.name, [f]) for f in fixtures})
    renderer.fixture_definitions = {}
    renderer.show = Song(name="S", timeline_data=TimelineData(lanes=[
        LightLane(name=n, fixture_targets=[n], muted=n in muted,
                  solo=n in solo) for n in "AB"]))
    renderer._init_dmx(None)
    assert "".join(lane.name for _k, lane, _f in renderer._light_lanes
                   ) == heard


class TestRenderModuleImports:
    """Verify all render module components can be imported."""

    def test_import_camera_presets(self):
        from utils.render.camera_presets import CAMERA_PRESETS
        assert len(CAMERA_PRESETS) >= 5

    def test_import_offline_renderer(self):
        from utils.render.offline_renderer import OfflineRenderer
        assert OfflineRenderer is not None

    def test_import_render_dialog(self):
        from gui.dialogs.render_dialog import RenderDialog, RenderWorker
        assert RenderDialog is not None
        assert RenderWorker is not None


class TestOfflineRendererGLContext:
    """Test that standalone GL context works (requires GPU)."""

    def test_standalone_context_creation(self):
        """Verify ModernGL standalone context can be created.

        Environment probe, not a code test: on a machine with no GL
        (a display-less CI runner - glcontext's Linux default is the
        X11 backend) it SKIPS, matching the visual tier's GL tests;
        offline rendering simply is not available there.
        """
        import moderngl
        try:
            ctx = moderngl.create_context(standalone=True)
        except Exception as e:
            pytest.skip(f"Could not create standalone GL context: {e}")
        assert ctx is not None

        # Create an FBO
        color = ctx.texture((64, 64), 3)
        depth = ctx.depth_renderbuffer((64, 64))
        fbo = ctx.framebuffer(color_attachments=[color], depth_attachment=depth)

        fbo.use()
        fbo.clear(0.0, 0.0, 0.0, 1.0)

        # Read pixels
        pixels = fbo.read(components=3)
        assert len(pixels) == 64 * 64 * 3

        fbo.release()
        color.release()
        depth.release()
        ctx.release()


class TestContextWithoutADisplay:
    """The X11 default needs a display; on Linux EGL takes over."""

    @staticmethod
    def _renderer():
        from utils.render.offline_renderer import OfflineRenderer
        renderer = OfflineRenderer.__new__(OfflineRenderer)
        renderer.width, renderer.height = 8, 8
        return renderer

    @staticmethod
    def _create(monkeypatch, asked):
        from unittest.mock import MagicMock
        from utils.render import offline_renderer

        def create(**kwargs):
            asked.append(kwargs.get("backend"))
            if "backend" not in kwargs:
                raise Exception("XOpenDisplay: cannot open display")
            return MagicMock()
        monkeypatch.setattr(offline_renderer.moderngl, "create_context",
                            create)
        return offline_renderer

    def test_linux_falls_back_to_egl(self, monkeypatch):
        asked = []
        module = self._create(monkeypatch, asked)
        monkeypatch.setattr(module.sys, "platform", "linux")
        self._renderer()._init_gl_context()
        assert asked == [None, "egl"]

    def test_windows_reports_the_first_error(self, monkeypatch):
        asked = []
        module = self._create(monkeypatch, asked)
        monkeypatch.setattr(module.sys, "platform", "win32")
        with pytest.raises(Exception, match="XOpenDisplay"):
            self._renderer()._init_gl_context()
        assert asked == [None]


def test_movement_at_a_stage_plane_aims_as_in_the_show():
    """Stills and videos never got the stage planes, so heads aimed at a
    plane used their raw pan and tilt there."""
    from autogen.spatial import compute_stage_planes
    from config.models import Configuration, audible_lanes
    from timeline.song_structure import SongStructure
    from utils.artnet.dmx_manager import DMXManager
    from utils.fixture_utils import load_fixture_definitions_from_qlc
    from utils.render.offline_renderer import OfflineRenderer
    from utils.target_resolver import resolve_targets_unique

    root = os.path.dirname(os.path.dirname(os.path.dirname(__file__)))
    config = Configuration.load(
        os.path.join(root, "demos", "shows", "festival_mainstage.lms"))
    song = next(iter(config.songs.values()))
    lanes = audible_lanes(song.timeline_data.lanes)
    moves = [block for lane in lanes for envelope in lane.light_blocks
             for block in envelope.movement_blocks]
    assert moves
    for block in moves:
        block.target_plane_name = "Floor"
    structure = SongStructure()
    structure.load_from_show_parts(song.parts)
    definitions = load_fixture_definitions_from_qlc(
        {(f.manufacturer, f.model) for f in config.fixtures})

    renderer = OfflineRenderer.__new__(OfflineRenderer)
    renderer.config, renderer.show = config, song
    renderer.fixture_definitions = definitions
    renderer._init_dmx(structure)

    def light(planes, t):
        manager = DMXManager(config, definitions, structure)
        manager.set_stage_planes(planes)
        for number, lane in enumerate(lanes):
            manager.schedule_lane(
                str(number), resolve_targets_unique(
                    lane.fixture_targets, config), lane.light_blocks, t)
        manager.update_dmx(t)
        return {u: bytes(d) for u, d in manager.dmx_state.items()}

    planes = {p.name: p for p in compute_stage_planes(config)}
    t = moves[0].start_time + 0.5
    renderer._update_dmx_at_time(t, structure)
    drawn = {u: bytes(d) for u, d in
             renderer._dmx_manager.dmx_state.items()}
    assert drawn == light(planes, t)
    assert drawn != light({}, t)


class TestFFmpegAvailability:
    """Test that FFmpeg is available via imageio-ffmpeg."""

    def test_ffmpeg_binary_exists(self):
        import imageio_ffmpeg
        ffmpeg_path = imageio_ffmpeg.get_ffmpeg_exe()
        assert os.path.exists(ffmpeg_path)
