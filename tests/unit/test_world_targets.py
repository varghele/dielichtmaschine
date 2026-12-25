# tests/unit/test_world_targets.py
"""World-space movement targets (v1.5a phase 1 of
docs/focus-morphing-plan.md): the ad-hoc target_point on MovementBlock
resolves exactly like an equivalent named spot in BOTH resolution paths
(native DMX renderer and .qxw export sampler), the export gains the
world-plane path the native renderer already had, and the new field
round-trips through YAML. Resolution priority: plane > spot > point >
manual pan/tilt."""

import pytest

from config.models import (Configuration, Fixture, FixtureGroup,
                           FixtureMode, MovementBlock, Spot, Universe)


def _fixture(manufacturer="NoSuchMfr_worldtargets", name="MH1"):
    # No resolvable definition: convert_solver_dmx is identity, so the
    # tests compare solver-space values directly.
    return Fixture(
        universe=1, address=1, manufacturer=manufacturer, model="StepMover",
        name=name, group="Movers", current_mode="Standard",
        available_modes=[FixtureMode(name="Standard", channels=10)],
        type="MH", x=-1.0, y=0.0, z=4.0,
    )


def _config(fixture):
    config = Configuration(
        fixtures=[fixture],
        groups={"Movers": FixtureGroup(name="Movers", fixtures=[fixture])},
        universes={1: Universe(id=1, name="U1", output={})},
    )
    config.spots = {"Mark": Spot(name="Mark", x=1.0, y=-2.0, z=0.0)}
    return config


def _sample(config, fixture, block, time_s=0.0):
    from utils.to_xml.unified_sequence import sample_movement_at_time
    return sample_movement_at_time(
        time_s, [block], fixture_idx=0, total_fixtures=1,
        step_idx=0, total_steps=1, bpm=120.0, signature="4/4",
        config=config, fixture=fixture)


def _block(**overrides):
    params = dict(start_time=0.0, end_time=8.0, effect_type="static")
    params.update(overrides)
    return MovementBlock(**params)


class TestExportPointTargets:
    def test_point_aims_exactly_like_the_equivalent_spot(self):
        fixture = _fixture()
        config = _config(fixture)
        via_spot = _sample(config, fixture, _block(target_spot_name="Mark"))
        via_point = _sample(config, fixture,
                            _block(target_point=[1.0, -2.0, 0.0]))
        assert via_point == via_spot

    def test_point_beats_manual_pan_tilt(self):
        fixture = _fixture()
        config = _config(fixture)
        manual = _sample(config, fixture, _block(pan=10.0, tilt=10.0))
        pointed = _sample(config, fixture,
                          _block(pan=10.0, tilt=10.0,
                                 target_point=[1.0, -2.0, 0.0]))
        assert pointed != manual

    def test_spot_beats_point(self):
        fixture = _fixture()
        config = _config(fixture)
        both = _block(target_spot_name="Mark",
                      target_point=[-3.0, 2.0, 1.5])
        assert _sample(config, fixture, both) == _sample(
            config, fixture, _block(target_spot_name="Mark"))

    def test_shape_oscillates_around_the_point_aim(self):
        fixture = _fixture()
        config = _config(fixture)
        centre = _sample(config, fixture,
                         _block(target_point=[1.0, -2.0, 0.0]))
        circle = _block(target_point=[1.0, -2.0, 0.0],
                        effect_type="circle", pan_amplitude=30.0,
                        tilt_amplitude=20.0)
        # t=0 on a circle: pan = centre + amplitude, tilt = centre.
        pan, tilt = _sample(config, fixture, circle, time_s=0.0)
        assert abs(pan - (centre[0] + 30)) <= 1
        assert abs(tilt - centre[1]) <= 1


class TestExportPlaneTargets:
    def test_plane_target_exports_and_beats_everything(self):
        from autogen.spatial import compute_stage_planes
        fixture = _fixture()
        config = _config(fixture)
        planes = {p.name for p in compute_stage_planes(config)}
        assert planes, "config must yield stage planes"
        plane_name = sorted(planes)[0]
        block = _block(target_plane_name=plane_name,
                       target_spot_name="Mark", effect_type="circle",
                       pan_amplitude=20.0, tilt_amplitude=20.0)
        got = _sample(config, fixture, block)
        spot_only = _sample(config, fixture,
                            _block(target_spot_name="Mark",
                                   effect_type="circle",
                                   pan_amplitude=20.0,
                                   tilt_amplitude=20.0))
        assert got is not None
        assert 0 <= got[0] <= 255 and 0 <= got[1] <= 255
        assert got != spot_only  # the plane path won

    def test_plane_samples_move_over_time(self):
        from autogen.spatial import compute_stage_planes
        fixture = _fixture()
        config = _config(fixture)
        plane_name = sorted(p.name
                            for p in compute_stage_planes(config))[0]
        block = _block(target_plane_name=plane_name, effect_type="circle",
                       pan_amplitude=40.0, tilt_amplitude=40.0)
        a = _sample(config, fixture, block, time_s=0.0)
        b = _sample(config, fixture, block, time_s=1.0)
        assert a != b


class TestNativePointTargets:
    def _pan_tilt_after(self, manager, fmap, block):
        manager.clear_all_dmx()
        manager._apply_movement_block(fmap, block, 0.0, 0, 1)
        state = manager.dmx_state[fmap.fixture.universe]
        pan_ch = fmap.pan_channels[0]
        tilt_ch = fmap.tilt_channels[0]
        return state[pan_ch], state[tilt_ch]

    def test_dmx_manager_point_matches_equivalent_spot(
            self, mock_fixture_def):
        from utils.artnet.dmx_manager import DMXManager
        fixture = _fixture(manufacturer="TestMfr")
        fixture.model = "TestModel"
        config = _config(fixture)
        manager = DMXManager(config,
                             {"TestMfr_TestModel": mock_fixture_def})
        fmap = manager.fixture_maps[fixture.name]
        via_spot = self._pan_tilt_after(
            manager, fmap, _block(target_spot_name="Mark"))
        via_point = self._pan_tilt_after(
            manager, fmap, _block(target_point=[1.0, -2.0, 0.0]))
        manual = self._pan_tilt_after(
            manager, fmap, _block(pan=10.0, tilt=10.0))
        assert via_point == via_spot
        assert via_point != manual


class TestShowsPlaybackPlaneTargets:
    """Timeline playback receives the stage planes (2026-07-17 fix):
    ShowsArtNetController never called set_stage_planes, so a
    plane-targeted block silently skipped the plane branch in native
    playback while export and Auto mode rendered it - the three
    consumers of target_plane_name must stay in parity."""

    class _StubSender:
        target_ip = ""

        def send_dmx(self, *a, **k):
            return True

        def set_target_ip(self, ip):
            pass

        def close(self):
            pass

    def _controller(self, config, defs):
        from utils.artnet.arbiter import OutputArbiter
        from utils.artnet.shows_artnet_controller import \
            ShowsArtNetController
        arbiter = OutputArbiter(config=config, sender=self._StubSender())
        return ShowsArtNetController(config, defs, arbiter=arbiter)

    def test_controller_feeds_planes_to_the_renderer(
            self, qapp, mock_fixture_def):
        from autogen.spatial import compute_stage_planes
        fixture = _fixture(manufacturer="TestMfr")
        fixture.model = "TestModel"
        config = _config(fixture)
        controller = self._controller(
            config, {"TestMfr_TestModel": mock_fixture_def})
        expected = {p.name for p in compute_stage_planes(config)}
        assert set(controller.dmx_manager._stage_planes) == expected

    def test_plane_block_renders_the_plane_path_in_playback(
            self, qapp, mock_fixture_def):
        """Through the controller's renderer, a plane-targeted block
        must aim like a manager that was HANDED the planes (the
        already-correct Auto-mode behaviour), not like the spot the
        block also carries."""
        from utils.artnet.dmx_manager import DMXManager
        fixture = _fixture(manufacturer="TestMfr")
        fixture.model = "TestModel"
        config = _config(fixture)
        defs = {"TestMfr_TestModel": mock_fixture_def}
        controller = self._controller(config, defs)
        manager = controller.dmx_manager
        fmap = manager.fixture_maps[fixture.name]
        helper = TestNativePointTargets()

        block = _block(target_plane_name="Floor",
                       target_spot_name="Mark", effect_type="circle",
                       pan_amplitude=20.0, tilt_amplitude=20.0)
        got = helper._pan_tilt_after(manager, fmap, block)

        reference = DMXManager(config, defs)
        from autogen.spatial import compute_stage_planes
        reference.set_stage_planes(
            {p.name: p for p in compute_stage_planes(config)})
        ref_map = reference.fixture_maps[fixture.name]
        assert got == helper._pan_tilt_after(reference, ref_map, block)

        spot_only = helper._pan_tilt_after(
            manager, fmap, _block(target_spot_name="Mark",
                                  effect_type="circle",
                                  pan_amplitude=20.0,
                                  tilt_amplitude=20.0))
        assert got != spot_only

    def test_planes_refresh_when_fixtures_change(
            self, qapp, mock_fixture_def):
        """The plane box tracks the rig: raising a fixture raises the
        Ceiling plane after update_fixtures(force=True)."""
        fixture = _fixture(manufacturer="TestMfr")
        fixture.model = "TestModel"
        fixture.z_uses_group_default = False   # plane height reads f.z
        config = _config(fixture)
        controller = self._controller(
            config, {"TestMfr_TestModel": mock_fixture_def})
        before = controller.dmx_manager._stage_planes["Ceiling"].point[2]
        fixture.z = 9.0
        controller.update_fixtures(force=True)
        after = controller.dmx_manager._stage_planes["Ceiling"].point[2]
        assert after == 9.0 and after != before


class TestSerialization:
    def test_target_point_round_trips(self):
        block = _block(target_point=[1.0, -2.5, 0.25])
        loaded = MovementBlock.from_dict(block.to_dict())
        assert loaded.target_point == [1.0, -2.5, 0.25]

    def test_absent_point_stays_none(self):
        loaded = MovementBlock.from_dict(_block().to_dict())
        assert loaded.target_point is None
        legacy = MovementBlock.from_dict({"start_time": 0, "end_time": 1})
        assert legacy.target_point is None


class TestDanglingSpotFallThrough:
    def test_dangling_spot_name_falls_through_to_point(
            self, mock_fixture_def):
        """A spot name that does not resolve in THIS config (a morphed
        show on rig B carrying rig A's spot names) must continue down
        the documented priority chain to target_point - never jump to
        rig A's raw pan/tilt (2026-07-16 fix; raw values pointed the
        venue movers anywhere but the stage)."""
        from utils.artnet.dmx_manager import DMXManager
        fixture = _fixture(manufacturer="TestMfr")
        fixture.model = "TestModel"
        config = _config(fixture)
        manager = DMXManager(config,
                             {"TestMfr_TestModel": mock_fixture_def})
        fmap = manager.fixture_maps[fixture.name]
        helper = TestNativePointTargets()
        via_point = helper._pan_tilt_after(
            manager, fmap, _block(target_point=[1.0, -2.0, 0.0]))
        dangling = helper._pan_tilt_after(
            manager, fmap, _block(target_spot_name="NoSuchSpot",
                                  target_point=[1.0, -2.0, 0.0],
                                  pan=10.0, tilt=10.0))
        manual = helper._pan_tilt_after(
            manager, fmap, _block(pan=10.0, tilt=10.0))
        assert dangling == via_point
        assert dangling != manual


class TestLissajousFollowsTheAim:
    """Reported 2026-08-08 from the click-to-aim desktop check: a
    movement block running a LISSAJOUS pattern looked like it ignored a
    re-aim. Every shape orbits ``center_pan``/``center_tilt``, which the
    point target resolves - so this pins that lissajous is not special,
    on the playback path AND the export sampler."""

    A = [1.0, -2.0, 0.0]
    B = [-2.5, 1.5, 0.0]

    def _liss(self, point, **kw):
        params = dict(effect_type="lissajous", target_point=list(point),
                      lissajous_ratio="1:2", pan_amplitude=30.0,
                      tilt_amplitude=20.0)
        params.update(kw)
        return _block(**params)

    def test_export_centre_is_the_aim_at_t0(self):
        """sin(0) == 0 for both axes, so at t=0 a lissajous sits exactly
        on its centre - the cleanest read of where it is aimed."""
        fixture = _fixture()
        config = _config(fixture)
        centre = _sample(config, fixture, _block(target_point=self.A))
        pan, tilt = _sample(config, fixture, self._liss(self.A),
                            time_s=0.0)
        assert abs(pan - centre[0]) <= 1
        assert abs(tilt - centre[1]) <= 1

    def test_export_reaim_moves_the_whole_pattern(self):
        fixture = _fixture()
        config = _config(fixture)
        for t in (0.0, 1.0, 2.5, 4.0):
            at_a = _sample(config, fixture, self._liss(self.A), time_s=t)
            at_b = _sample(config, fixture, self._liss(self.B), time_s=t)
            assert at_a != at_b, f"lissajous ignored the re-aim at t={t}"

    def test_playback_reaim_moves_the_whole_pattern(self, mock_fixture_def):
        """The path the app actually renders through."""
        from utils.artnet.dmx_manager import DMXManager
        fixture = _fixture(manufacturer="TestMfr")
        fixture.model = "TestModel"
        config = _config(fixture)
        manager = DMXManager(config, {"TestMfr_TestModel": mock_fixture_def})
        fmap = manager.fixture_maps[fixture.name]

        def pan_tilt(block, time_s):
            manager.clear_all_dmx()
            manager._apply_movement_block(fmap, block, time_s, 0, 1)
            state = manager.dmx_state[fmap.fixture.universe]
            return state[fmap.pan_channels[0]], state[fmap.tilt_channels[0]]

        for t in (0.0, 1.0, 2.5, 4.0):
            assert pan_tilt(self._liss(self.A), t) != \
                pan_tilt(self._liss(self.B), t), \
                f"lissajous ignored the re-aim at t={t}"

    def test_playback_centre_matches_the_static_aim(self, mock_fixture_def):
        from utils.artnet.dmx_manager import DMXManager
        fixture = _fixture(manufacturer="TestMfr")
        fixture.model = "TestModel"
        config = _config(fixture)
        manager = DMXManager(config, {"TestMfr_TestModel": mock_fixture_def})
        fmap = manager.fixture_maps[fixture.name]

        def pan_tilt(block):
            manager.clear_all_dmx()
            manager._apply_movement_block(fmap, block, 0.0, 0, 1)
            state = manager.dmx_state[fmap.fixture.universe]
            return state[fmap.pan_channels[0]], state[fmap.tilt_channels[0]]

        static = pan_tilt(_block(target_point=self.A))
        liss = pan_tilt(self._liss(self.A))
        assert abs(liss[0] - static[0]) <= 1
        assert abs(liss[1] - static[1]) <= 1

    def test_a_narrow_clamp_can_swallow_the_reaim(self, mock_fixture_def):
        """The one way a re-aim REALLY does nothing: the block's own
        pan_min/pan_max window is narrower than the distance between the
        two aims, so both clamp to the same edge. Defaults are 0-255 and
        do not do this, but an authored block can."""
        from utils.artnet.dmx_manager import DMXManager
        fixture = _fixture(manufacturer="TestMfr")
        fixture.model = "TestModel"
        config = _config(fixture)
        manager = DMXManager(config, {"TestMfr_TestModel": mock_fixture_def})
        fmap = manager.fixture_maps[fixture.name]

        def pan_of(block):
            manager.clear_all_dmx()
            manager._apply_movement_block(fmap, block, 0.0, 0, 1)
            return manager.dmx_state[fmap.fixture.universe][
                fmap.pan_channels[0]]

        pinned = dict(pan_min=200.0, pan_max=201.0,
                      tilt_min=200.0, tilt_max=201.0)
        assert pan_of(self._liss(self.A, **pinned)) == \
            pan_of(self._liss(self.B, **pinned))


class TestPlanesLieWhereTheyAreDrawn:
    """The planes were in a 0..D depth, everything that aims at them is
    in the centred stage frame."""

    NAMES = ("Floor", "Ceiling", "Front", "Back", "Left", "Right")

    @pytest.mark.parametrize("name", NAMES)
    def test_same_middle_as_the_face_of_the_3d_view(self, name):
        from autogen.spatial import compute_stage_planes
        from visualizer.renderer.stage_planes import plane_corners
        config = _config(_fixture())
        config.stage_width, config.stage_height = 10.0, 6.0
        planes = {p.name: p for p in compute_stage_planes(config)}
        corners = plane_corners(name, 10.0, 6.0,
                                planes["Ceiling"].point[2])
        # Scene (x, height, depth) -> stage (x, depth, height).
        x, z, y = (sum(axis) / 4 for axis in zip(*corners))
        assert planes[name].point == pytest.approx((x, y, z), abs=0.02)

    @pytest.mark.parametrize("name", ("Floor", "Front", "Back"))
    def test_a_beam_passes_through_the_middle_of_the_plane(self, name):
        """End to end: the exported pan and tilt, sent back through the
        forward pass of the solver."""
        import numpy as np
        from config.models import primary_group
        from utils.movement_migration import (beam_direction,
                                              solver_dmx_to_degrees)
        fixture = _fixture()
        config = _config(fixture)
        config.stage_width, config.stage_height = 10.0, 6.0
        middle = {"Floor": (0.0, 0.0), "Front": (0.0, -3.0),
                  "Back": (0.0, 3.0)}[name]
        pan, tilt = _sample(config, fixture, _block(
            target_plane_name=name, effect_type="static",
            pan_amplitude=0.0, tilt_amplitude=0.0))[:2]
        group = primary_group(config, fixture)
        _mounting, yaw, pitch, roll = fixture.get_effective_orientation(group)
        direction = beam_direction(
            yaw, pitch, roll, *solver_dmx_to_degrees(pan, tilt, 540, 270))
        height = fixture.get_effective_z(group)
        from autogen.spatial import compute_stage_planes
        target = {p.name: p for p in compute_stage_planes(config)}[name].point
        assert target[:2] == pytest.approx(middle)
        wanted = np.array(target) - (fixture.x, fixture.y, height)
        wanted = wanted / np.linalg.norm(wanted)
        assert float(direction @ wanted) > 0.999
