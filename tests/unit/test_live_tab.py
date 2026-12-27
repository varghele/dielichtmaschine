"""LiveTab (North Star screen 09, layout 3b) - the busking palette shell.

A UI shell over an in-memory ``LiveState`` with no DMX/ArtNet output.
These tests pin the state contract and the tile/swatch/fader/control
wiring across the three 3b regions (SELECT + FADE rows, the five-pool
centre grid with a fully-built COLOUR pool, the spike-mark-backed
POSITION pool and marked MOVEMENT/INTENSITY placeholders, the right
column of playbacks/strobe/kills, and the submaster bank whose first
column is the GRAND master + DBO), plus that the tab refreshes when the
config's groups change. Round 2 adds the dual queue: the
running-playbacks stack (mirroring the single staged effect/scene,
PAUSE/RESUME + KILL per row, a pinned show row in SHOW mode) and the
NEXT UP list (QUEUE latch arms touch-to-enqueue, GO fires the head) -
all state-only, no output engine. Round 3 adds POSITION PALETTES,
movers-only gated with namespaced position ids: a PRESETS subsection
of targets computed from the stage setup (utils/position_presets.py -
geometry presets never pruned, element presets pruned with their
element) over a MARKS subsection with one cell per config.spots spike
mark (pruned when its mark leaves the config). They assert role
properties and LiveState, never widget.styleSheet() or font().family()
(per the brand-role convention).
"""

from __future__ import annotations

import os
from unittest.mock import Mock

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from config.models import (
    Configuration, Fixture, FixtureGroup, FixtureMode, Universe,
)


def _fixture(name, group, address, ftype="PAR"):
    return Fixture(
        universe=1, address=address, manufacturer="TestMfr",
        model="TestModel", name=name, group=group, current_mode="Standard",
        available_modes=[FixtureMode(name="Standard", channels=8)],
        type=ftype)


def _config(rows):
    """rows: iterable of (group_name, color, fixture_count) with an
    optional trailing fixture type (defaults to the static "PAR")."""
    fixtures = []
    groups = {}
    address = 1
    for name, color, count, *rest in rows:
        ftype = rest[0] if rest else "PAR"
        members = []
        for i in range(count):
            members.append(_fixture(f"{name} {i + 1}", name, address,
                                    ftype=ftype))
            address += 10
        fixtures.extend(members)
        groups[name] = FixtureGroup(name, members, color=color)
    return Configuration(
        fixtures=fixtures, groups=groups,
        universes={1: Universe(id=1, name="Universe 1", output={})},
        stage_width=8.0, stage_height=6.0,
    )


@pytest.fixture
def three_group_config():
    return _config((
        ("Front Pars", "#D9A441", 4),
        ("Rear Wash", "#4ECBD4", 2),
        ("Movers", "#C95FD0", 6),
    ))


@pytest.fixture
def live_tab(qapp, three_group_config):
    from gui.theme_manager import ThemeManager
    from gui.tabs.live_tab import LiveTab

    ThemeManager().apply(qapp, "dark")
    tab = LiveTab(three_group_config, parent=None)
    yield tab
    # Actually FREE the widget tree, do not just schedule it: the session
    # qapp never spins an event loop, so a bare deleteLater leaves every
    # LiveTab's 251 widgets alive for the rest of the worker's run - and
    # ThemeManager.apply re-polishes app.allWidgets() on every fixture
    # setup, so the accumulation eventually takes a native access
    # violation inside setStyleSheet.
    #
    # NOTE (2026-08-08): processEvents() alone does NOT deliver
    # DeferredDelete at this nesting level - an earlier version of this
    # comment claimed it did, and measurement showed the teardown freeing
    # exactly nothing (widget count grew 251 per cycle, never dropped),
    # which is why the CI Windows workers still crashed here. The explicit
    # flush lives in the suite-wide `_flush_deferred_deletes` autouse
    # fixture (tests/conftest.py); the deleteLater below is what feeds it.
    tab.deleteLater()
    qapp.processEvents()


class TestSelectTiles:
    def test_one_tile_per_group(self, live_tab, three_group_config):
        assert set(live_tab._select_tiles) == set(three_group_config.groups)

    def test_tile_shows_fixture_count(self, live_tab):
        assert "4" in live_tab._select_tiles["Front Pars"].count_label.text()
        assert "6" in live_tab._select_tiles["Movers"].count_label.text()

    def test_clicking_tile_toggles_selection(self, live_tab):
        tile = live_tab._select_tiles["Movers"]
        tile.clicked.emit("Movers")
        assert "Movers" in live_tab.state.selected
        assert tile.is_selected()
        tile.clicked.emit("Movers")
        assert "Movers" not in live_tab.state.selected
        assert not tile.is_selected()

    def test_multi_select(self, live_tab):
        live_tab._select_tiles["Front Pars"].clicked.emit("Front Pars")
        live_tab._select_tiles["Rear Wash"].clicked.emit("Rear Wash")
        assert live_tab.state.selected == {"Front Pars", "Rear Wash"}

    def test_clear_selection_button(self, live_tab):
        live_tab.state.toggle_group("Front Pars")
        live_tab._clear_sel_btn.click()
        assert live_tab.state.selected == set()

    def test_all_button_selects_every_group(self, live_tab,
                                            three_group_config):
        live_tab._all_btn.click()
        assert live_tab.state.selected == set(three_group_config.groups)

    def test_oddeven_is_placeholder(self, live_tab):
        # Fixture-level odd/even needs the fixture programmer; it is a
        # marked (disabled) placeholder this pass.
        assert live_tab._oddeven_btn.isEnabled() is False


class TestColourPool:
    def test_all_swatches_present(self, live_tab):
        from gui.tabs.live_tab import COLOUR_SWATCHES
        assert set(live_tab._colour_swatches) == {c[0] for c in COLOUR_SWATCHES}

    def test_swatches_are_square(self, live_tab):
        from gui.tabs.live_tab import SWATCH_SIZE
        for swatch in live_tab._colour_swatches.values():
            # Fixed square cell so the pool reads as a grid of squares.
            assert swatch.width() == swatch.height() == SWATCH_SIZE

    def test_touch_applies_colour_to_selection(self, live_tab):
        live_tab.state.toggle_group("Front Pars")
        live_tab.state.toggle_group("Movers")
        live_tab._colour_swatches["red"].clicked.emit("red")
        assert live_tab.state.colours["Front Pars"] == "red"
        assert live_tab.state.colours["Movers"] == "red"
        assert live_tab.state.staged_colour == "red"

    def test_active_swatch_outlined(self, live_tab):
        live_tab.state.toggle_group("Front Pars")
        live_tab._colour_swatches["cyan"].clicked.emit("cyan")
        assert live_tab._colour_swatches["cyan"].is_active()
        assert not live_tab._colour_swatches["red"].is_active()

    def test_mutual_exclusion_newest_wins(self, live_tab):
        live_tab.state.toggle_group("Movers")
        live_tab._colour_swatches["red"].clicked.emit("red")
        live_tab._colour_swatches["cyan"].clicked.emit("cyan")
        # A group holds at most one colour; the newest touch wins.
        assert live_tab.state.colours["Movers"] == "cyan"
        assert live_tab.state.active_colour_ids() == {"cyan"}
        assert live_tab._colour_swatches["cyan"].is_active()
        assert not live_tab._colour_swatches["red"].is_active()

    def test_second_touch_releases_the_colour(self, live_tab):
        # The same toggle contract as positions: touching the swatch
        # every selected group already holds releases it (fall-through
        # to the scene/show underneath).
        live_tab.state.toggle_group("Movers")
        live_tab._colour_swatches["red"].clicked.emit("red")
        assert live_tab.state.colours == {"Movers": "red"}
        live_tab._colour_swatches["red"].clicked.emit("red")
        assert live_tab.state.colours == {}
        assert not live_tab._colour_swatches["red"].is_active()

    def test_release_toggle_is_scoped_to_the_selection(self, live_tab):
        state = live_tab.state
        state.set_selection(["Front Pars", "Movers"])
        assert state.stage_colour("red") == 2
        # Narrow the selection: the second touch releases ONLY the
        # selected group; the other keeps its applied colour.
        state.set_selection(["Movers"])
        assert state.stage_colour("red") == 1
        assert state.colours == {"Front Pars": "red"}

    def test_mixed_holdings_apply_before_they_release(self, live_tab):
        state = live_tab.state
        state.set_selection(["Front Pars"])
        state.stage_colour("red")
        state.set_selection(["Front Pars", "Movers"])
        # Movers does not hold red yet: the touch applies to both...
        state.stage_colour("red")
        assert state.colours == {"Front Pars": "red", "Movers": "red"}
        # ...and only the NEXT touch releases both.
        state.stage_colour("red")
        assert state.colours == {}

    def test_touch_with_no_selection_records_nothing(self, live_tab):
        live_tab._colour_swatches["amber"].clicked.emit("amber")
        assert live_tab.state.colours == {}
        # Still staged so a future selection/apply can commit it.
        assert live_tab.state.staged_colour == "amber"

    def test_programmer_bar_names_groups_and_colour(self, live_tab):
        live_tab.state.toggle_group("Front Pars")
        live_tab.state.toggle_group("Movers")
        live_tab._colour_swatches["red"].clicked.emit("red")
        text = live_tab._programmer_label.text()
        assert "FRONT PARS" in text
        assert "MOVERS" in text
        assert "RED" in text

    def test_colour_placeholders_marked(self, live_tab):
        assert set(live_tab._colour_placeholders) == {
            "song_palette", "picker", "rec"}
        for cell in live_tab._colour_placeholders.values():
            assert cell.isEnabled() is False


class TestColourFXPool:
    """The COLOUR FX subsection under the colour pool (2026-07-24):
    procedural colour looks (Rainbow) applied per group, overriding the
    swatch. Same selection-scoped staging + toggle-release as the
    swatches; rendered in the busk layer, not the engine."""

    def test_cells_are_the_colour_fx(self, live_tab):
        from gui.tabs.live_tab import COLOUR_FX
        assert set(live_tab._colour_fx_cells) == {c[0] for c in COLOUR_FX}

    def test_touch_applies_fx_to_selection(self, live_tab):
        live_tab.state.set_selection(["Front Pars", "Movers"])
        live_tab._colour_fx_cells["rainbow"].clicked.emit("rainbow")
        assert live_tab.state.colour_fx == {
            "Front Pars": "rainbow", "Movers": "rainbow"}
        assert live_tab._colour_fx_cells["rainbow"].is_active()

    def test_second_touch_releases_the_fx(self, live_tab):
        live_tab.state.toggle_group("Movers")
        live_tab._colour_fx_cells["rainbow"].clicked.emit("rainbow")
        assert live_tab.state.colour_fx == {"Movers": "rainbow"}
        live_tab._colour_fx_cells["rainbow"].clicked.emit("rainbow")
        assert live_tab.state.colour_fx == {}
        assert not live_tab._colour_fx_cells["rainbow"].is_active()

    def test_release_toggle_is_scoped_to_the_selection(self, live_tab):
        state = live_tab.state
        state.set_selection(["Front Pars", "Movers"])
        assert state.stage_colour_fx("rainbow") == 2
        state.set_selection(["Movers"])
        assert state.stage_colour_fx("rainbow") == 1
        assert state.colour_fx == {"Front Pars": "rainbow"}

    def test_touch_with_no_selection_warns(self, live_tab):
        live_tab._colour_fx_cells["rainbow"].clicked.emit("rainbow")
        assert "NO GROUP SELECTED" in live_tab._programmer_label.text()
        assert live_tab.state.colour_fx == {}

    def test_active_outline_is_selection_scoped(self, live_tab):
        state = live_tab.state
        state.set_selection(["Movers"])
        state.stage_colour_fx("rainbow")
        state.set_selection(["Front Pars"])   # not holding the fx
        live_tab._sync_from_state()
        assert not live_tab._colour_fx_cells["rainbow"].is_active()

    def test_release_all_clears_the_fx(self, live_tab):
        state = live_tab.state
        state.toggle_group("Movers")
        state.stage_colour_fx("rainbow")
        state.release_all()
        assert state.colour_fx == {}

    def test_fx_pruned_when_group_leaves_config(self, live_tab):
        live_tab.state.toggle_group("Movers")
        live_tab.state.stage_colour_fx("rainbow")
        live_tab.config = _config((("Spots", "#5F86C9", 1),))
        live_tab.update_from_config()
        assert live_tab.state.colour_fx == {}


class TestNoSelectionFeedback:
    """A palette touch with nothing selected changes no output; the
    programmer bar must say so instead of staying silent (phase 0 of
    docs/archive/live-output-plan.md)."""

    def test_swatch_with_no_selection_flashes_a_warning(self, live_tab):
        live_tab._colour_swatches["red"].clicked.emit("red")
        assert "NO GROUP SELECTED" in live_tab._programmer_label.text()
        assert live_tab._programmer_warning_timer.isActive()

    def test_position_with_no_selection_flashes_a_warning(self, live_tab):
        live_tab._on_position_touched("preset:centre")
        assert "NO GROUP SELECTED" in live_tab._programmer_label.text()

    def test_warning_expires_back_to_programmer_text(self, live_tab):
        live_tab._colour_swatches["red"].clicked.emit("red")
        live_tab._clear_programmer_warning()      # the timer firing
        text = live_tab._programmer_label.text()
        assert "NO GROUP SELECTED" not in text
        assert "PROGRAMMER" in text

    def test_touch_with_selection_shows_no_warning(self, live_tab):
        live_tab.state.toggle_group("Front Pars")
        live_tab._colour_swatches["red"].clicked.emit("red")
        assert "NO GROUP SELECTED" not in live_tab._programmer_label.text()

    def test_state_mutators_report_the_applied_count(self, live_tab):
        state = live_tab.state
        assert state.stage_colour("red") == 0
        assert state.stage_position("preset:centre", "Centre") == 0
        state.toggle_group("Front Pars")
        state.toggle_group("Movers")
        assert state.stage_colour("red") == 2
        assert state.stage_position("preset:centre", "Centre") == 2
        # The release toggle (second touch on a fully-held id) still
        # counts as an action, not a no-op.
        assert state.stage_position("preset:centre", "Centre") == 2


class TestPools:
    def test_three_pools_exist(self, live_tab):
        assert live_tab._colour_pool is not None
        assert live_tab._position_pool is not None
        assert live_tab._intensity_pool is not None

    def test_movement_cells_are_the_registry_rudiments(self, live_tab):
        # MOVEMENT SHAPES is real (phase 4): one cell per registry
        # rudiment minus "static" (the position pool IS the static aim).
        from effects import MOVEMENT_REGISTRY
        assert set(live_tab._movement_cells) == \
            set(MOVEMENT_REGISTRY) - {"static"}

    @staticmethod
    def _with_bundled_riffs(live_tab):
        """Inject the real bundled RiffLibrary (the fixture tab
        resolves an empty one - no main window)."""
        from riffs.riff_library import RiffLibrary
        live_tab.set_effect_library(RiffLibrary())
        return live_tab

    def test_intensity_cells_are_the_bundled_dimmer_riffs(self,
                                                          live_tab):
        # INTENSITY FX is real (phase 5): the pool lists the bundled
        # riffs/intensity/ category (dimmer-only riffs by authoring).
        self._with_bundled_riffs(live_tab)
        assert live_tab._intensity_cells
        assert all(key.startswith("intensity/")
                   for key in live_tab._intensity_cells)
        expected = {"intensity/Pulse", "intensity/Wave",
                    "intensity/Chase", "intensity/Sparkle",
                    "intensity/Heartbeat", "intensity/Strobe Burst"}
        assert expected <= set(live_tab._intensity_cells)

    def test_bundled_intensity_riffs_are_dimmer_only(self):
        from riffs.riff_library import RiffLibrary
        lib = RiffLibrary()
        riffs = [r for r in lib.get_all_riffs()
                 if r.category == "intensity"]
        assert riffs
        for riff in riffs:
            assert riff.dimmer_blocks, riff.name
            assert not riff.colour_blocks, riff.name
            assert not riff.movement_blocks, riff.name
            assert not riff.special_blocks, riff.name

    def test_bundled_riffs_cover_every_dimmer_rudiment(self):
        # The pool carries EVERY registry rudiment except "static"
        # (a static level is the submaster, not an FX).
        from effects import DIMMER_REGISTRY
        from riffs.riff_library import RiffLibrary
        lib = RiffLibrary()
        covered = {block.effect_type
                   for riff in lib.get_all_riffs()
                   if riff.category == "intensity"
                   for block in riff.dimmer_blocks}
        assert covered == set(DIMMER_REGISTRY) - {"static"}

    def test_intensity_riffs_stay_out_of_the_effects_pool(self,
                                                          live_tab):
        self._with_bundled_riffs(live_tab)
        assert live_tab._effect_cells        # bundled loops etc. listed
        assert not any(key.startswith("intensity/")
                       for key in live_tab._effect_cells)

    def test_intensity_touch_stages_and_toggles(self, live_tab):
        self._with_bundled_riffs(live_tab)
        live_tab.state.toggle_group("Movers")
        cell = live_tab._intensity_cells["intensity/Pulse"]
        cell.clicked.emit("intensity/Pulse")
        assert live_tab.state.intensities == {
            "Movers": "intensity/Pulse"}
        assert cell.is_active()
        assert any(r["kind"] == "intensity"
                   for r in live_tab.state.running)
        cell.clicked.emit("intensity/Pulse")    # release
        assert live_tab.state.intensities == {}

    def test_groups_hold_intensities_independently(self, live_tab):
        self._with_bundled_riffs(live_tab)
        live_tab.state.set_selection(["Movers"])
        live_tab.state.stage_intensity("intensity/Pulse")
        live_tab.state.set_selection(["Front Pars"])
        live_tab.state.stage_intensity("intensity/Sparkle")
        assert live_tab.state.intensities == {
            "Movers": "intensity/Pulse",
            "Front Pars": "intensity/Sparkle"}

    def test_intensity_pool_gates_on_selection(self, live_tab):
        assert live_tab._intensity_pool.isEnabled() is False
        live_tab.state.toggle_group("Movers")
        assert live_tab._intensity_pool.isEnabled() is True

    def test_intensity_without_selection_warns(self, live_tab):
        self._with_bundled_riffs(live_tab)
        live_tab._intensity_cells["intensity/Pulse"].clicked.emit(
            "intensity/Pulse")
        assert "NO GROUP SELECTED" \
            in live_tab._programmer_label.text()

    def test_kill_row_clears_the_intensity(self, live_tab):
        state = live_tab.state
        state.toggle_group("Movers")
        state.stage_intensity("intensity/Pulse")
        index = next(i for i, r in enumerate(state.running)
                     if r["kind"] == "intensity")
        state.kill_playback(index)
        assert state.intensities == {}


class TestFade:
    def test_fade_chip_feeds_state(self, live_tab):
        for btn, key, _seconds in live_tab._fade_buttons:
            if key == "4s":
                btn.click()
        assert live_tab.state.fade_key == "4s"
        assert live_tab.state.fade_seconds == 4.0

    def test_default_fade_is_two_seconds(self, live_tab):
        assert live_tab.state.fade_seconds == 2.0
        checked = [k for btn, k, _s in live_tab._fade_buttons if btn.isChecked()]
        assert checked == ["2s"]

    def test_bar_fade_selects_chip_without_seconds(self, live_tab):
        for btn, key, _seconds in live_tab._fade_buttons:
            if key == "1bar":
                btn.click()
        assert live_tab.state.fade_key == "1bar"
        # Bar fades keep the last numeric seconds (no clock yet).
        assert live_tab.state.fade_seconds == 2.0


class TestSubmastersAndMasters:
    def test_submaster_per_group_updates_level(self, live_tab):
        live_tab._submaster_faders["Movers"].value_changed.emit(30)
        assert live_tab.state.submasters["Movers"] == 30

    def test_grandmaster_updates(self, live_tab):
        live_tab._grand_fader.value_changed.emit(60)
        assert live_tab.state.grandmaster == 60

    def test_grand_master_is_first_bank_column(self, live_tab):
        # The GRAND master is the first column of the submaster bank, and
        # its (accent) vertical fader drives the grandmaster.
        first = live_tab._bank_layout.itemAt(0).widget()
        assert first is live_tab._grand_column
        assert live_tab._grand_fader.parentWidget() is live_tab._grand_column
        live_tab._grand_fader.value_changed.emit(42)
        assert live_tab.state.grandmaster == 42

    def test_dbo_lives_in_master_column(self, live_tab):
        # DBO sits under the GRAND fader in the first bank column.
        assert live_tab._dbo_btn.parentWidget() is live_tab._grand_column
        live_tab._dbo_btn.setChecked(True)
        assert live_tab.state.dbo is True
        live_tab._dbo_btn.setChecked(False)
        assert live_tab.state.dbo is False

    def test_blackout_button_follows_the_state(self, live_tab):
        button = live_tab._blackout_btn
        assert button.parentWidget() is live_tab._grand_column
        button.click()
        assert live_tab.state.blackout and not live_tab.state.dbo
        live_tab.state.set_blackout(False)      # from a MIDI board
        assert not button.isChecked()

    def test_submaster_columns_have_bounded_width(self, live_tab):
        from gui.tabs.live_tab import SUBMASTER_COLUMN_WIDTH
        # Few groups must not stretch each fader column to a comical width.
        column = live_tab._submaster_faders["Movers"].parentWidget()
        assert column.maximumWidth() == SUBMASTER_COLUMN_WIDTH
        assert live_tab._grand_column.maximumWidth() == SUBMASTER_COLUMN_WIDTH

    def test_group_level_is_grand_times_submaster(self, live_tab):
        live_tab.state.set_grandmaster(80)
        live_tab.state.set_submaster("Movers", 50)
        assert live_tab.state.group_level("Movers") == pytest.approx(0.4)

    def test_group_level_zero_under_dbo(self, live_tab):
        live_tab.state.set_submaster("Movers", 100)
        live_tab.state.set_dbo(True)
        assert live_tab.state.group_level("Movers") == 0.0

    def test_group_level_zero_under_blackout(self, live_tab):
        live_tab.state.set_blackout(True)
        assert live_tab.state.group_level("Movers") == 0.0

    def test_group_level_full_under_flash(self, live_tab):
        live_tab.state.set_grandmaster(10)
        live_tab.state.set_submaster("Movers", 10)
        live_tab.state.set_flash("Movers", True)
        assert live_tab.state.group_level("Movers") == 1.0

    def test_flash_overrides_blackout_but_dbo_overrides_flash(self, live_tab):
        live_tab.state.set_flash("Movers", True)
        live_tab.state.set_blackout(True)
        assert live_tab.state.group_level("Movers") == 1.0
        live_tab.state.set_dbo(True)
        assert live_tab.state.group_level("Movers") == 0.0

    def test_flash_button_is_momentary(self, live_tab):
        btn = live_tab._flash_buttons["Front Pars"]
        btn.pressed.emit()
        assert "Front Pars" in live_tab.state.flash
        btn.released.emit()
        assert "Front Pars" not in live_tab.state.flash


class TestRightColumnActions:
    def test_hold_look_latches(self, live_tab):
        live_tab._hold_look_btn.setChecked(True)
        assert live_tab.state.held_look is True

    def test_strobe_kill_forces_off(self, live_tab):
        live_tab.state.set_strobe_on(True)
        live_tab._strobe_kill_btn.click()
        assert live_tab.state.strobe_on is False

    def test_strobe_toggle_and_rate_feed_state(self, live_tab):
        live_tab._strobe_btn.setChecked(True)
        assert live_tab.state.strobe_on is True
        live_tab._strobe_slider.value_changed.emit(75)
        assert live_tab.state.strobe_rate == 75

    def test_release_all_clears_programmer(self, live_tab):
        live_tab.state.toggle_group("Front Pars")
        live_tab._colour_swatches["red"].clicked.emit("red")
        assert live_tab.state.colours  # applied
        live_tab._release_all_btn.click()
        assert live_tab.state.colours == {}
        assert live_tab.state.staged_colour is None
        assert live_tab.state.selected == set()
        assert "EMPTY" in live_tab._programmer_label.text()

    def test_release_all_clears_running_and_staged_playbacks(self, live_tab):
        live_tab.state.toggle_group("Movers")
        live_tab.state.stage_composite("pulse_sweep")
        live_tab.state.set_scene("looks/Warm Wash")
        live_tab.state.enqueue("composite", "ballad", "Ballad")
        live_tab._release_all_btn.click()
        assert live_tab.state.intensities == {}
        assert live_tab.state.shapes == {}
        assert live_tab.state.scene is None
        assert live_tab.state.running == []
        # The preloaded queue is deliberately kept (it is not output).
        assert len(live_tab.state.next_up) == 1


class TestTempoCluster:
    def test_tap_sets_bpm_and_readout(self, live_tab):
        # Deterministic: patch the estimator so a tap yields a fixed BPM
        # (never rely on real tap timing).
        live_tab._tap_bpm.tap = Mock(return_value=140.0)
        live_tab._tap_btn.click()
        live_tab._tap_bpm.tap.assert_called_once()
        assert live_tab.state.bpm == 140.0
        assert "140.0 BPM" in live_tab._bpm_display.text()

    def test_tap_without_enough_taps_leaves_bpm(self, live_tab):
        # tap() returns None until it has 3 taps; the reference must hold.
        before = live_tab.state.bpm
        live_tab._tap_bpm.tap = Mock(return_value=None)
        live_tab._tap_btn.click()
        assert live_tab.state.bpm == before

    def test_reset_returns_to_default_and_clears_tap_history(
            self, live_tab):
        # The first pass kept the BPM on reset - which read as a dead
        # button on the bench (2026-07-13). RESET now snaps the tempo
        # back to the default AND clears the tap history.
        from gui.tabs.live_tab import DEFAULT_LIVE_BPM
        live_tab.state.set_bpm(150.0)
        live_tab._tap_bpm.reset = Mock()
        live_tab._tap_reset_btn.click()
        live_tab._tap_bpm.reset.assert_called_once()
        assert live_tab.state.bpm == DEFAULT_LIVE_BPM
        assert f"{DEFAULT_LIVE_BPM:.1f} BPM" \
            in live_tab._bpm_display.text()

    def test_set_bpm_clamps_to_range(self, live_tab):
        live_tab.state.set_bpm(9999)
        assert live_tab.state.bpm == 300.0
        live_tab.state.set_bpm(1)
        assert live_tab.state.bpm == 30.0

    def test_tempo_controls_use_output_select_role(self, live_tab):
        assert live_tab._tap_btn.property("role") == "output-select"
        assert live_tab._tap_reset_btn.property("role") == "output-select"


class TestModeToggle:
    def test_defaults_to_live(self, live_tab):
        assert live_tab.state.mode == "live"
        assert live_tab._live_mode_btn.isChecked()
        assert not live_tab._show_mode_btn.isChecked()

    def test_show_button_sets_show_mode(self, live_tab):
        live_tab._show_mode_btn.click()
        assert live_tab.state.mode == "show"
        assert live_tab._show_mode_btn.isChecked()
        assert not live_tab._live_mode_btn.isChecked()

    def test_live_button_returns_to_live_mode(self, live_tab):
        live_tab.state.set_mode("show")
        live_tab._live_mode_btn.click()
        assert live_tab.state.mode == "live"
        assert live_tab._live_mode_btn.isChecked()

    def test_live_mode_active_playbacks_text(self, live_tab):
        live_tab.state.set_mode("live")
        assert live_tab._active_playbacks_label.text() == "NOTHING ELSE RUNNING"
        assert not live_tab._active_playbacks_label.isHidden()
        assert live_tab._pinned_show_label is None

    def test_show_mode_pins_a_show_row(self, live_tab):
        live_tab.state.set_mode("show")
        # The single hint gives way to a pinned, non-killable show row
        # naming the show that would run (no shows configured -> "SHOW").
        assert live_tab._active_playbacks_label.isHidden()
        assert live_tab._pinned_show_label is not None
        assert live_tab._pinned_show_label.text() == "SHOW"
        marker = live_tab._pinned_show_marker.text()
        assert "SHOW MODE" in marker
        assert "ENGINE" not in marker  # the song does play
        # Pinned = not killable: no KILL button belongs to the show row.
        assert live_tab._kill_buttons == []

    def test_show_mode_pinned_row_names_first_show(self, live_tab):
        live_tab.config.songs = {"Opening Night": object(),
                                 "Encore": object()}
        live_tab.state.set_mode("show")
        assert live_tab._pinned_show_label.text() == "OPENING NIGHT"

    def test_show_mode_pinned_row_follows_the_show_strip(self, live_tab):
        live_tab.config.songs = {"Alpha": object(), "Zebra": object()}
        transport = FakeShowTransport()
        live_tab.set_show_transport(transport)
        live_tab.state.set_mode("show")
        assert live_tab._pinned_show_label.text() == "ALPHA"
        transport.select("Zebra")
        live_tab._refresh_show_transport()
        assert live_tab._pinned_show_label.text() == "ZEBRA"

    def test_mode_controls_use_output_select_role(self, live_tab):
        assert live_tab._show_mode_btn.property("role") == "output-select"
        assert live_tab._live_mode_btn.property("role") == "output-select"


class TestStateSignal:
    def test_state_changed_emits_on_interactions(self, live_tab):
        hits = []
        live_tab.state.state_changed.connect(lambda: hits.append(1))
        live_tab.state.toggle_group("Movers")
        live_tab.state.stage_colour("red")
        live_tab.state.set_grandmaster(30)
        live_tab.state.set_submaster("Movers", 40)
        live_tab.state.set_flash("Movers", True)
        live_tab.state.set_dbo(True)
        live_tab.state.set_fade("0.5s", 0.5)
        live_tab.state.set_strobe_on(True)
        live_tab.state.set_strobe_rate(20)
        live_tab.state.release_all()
        assert len(hits) == 10

    def test_state_changed_emits_on_tempo_and_mode(self, live_tab):
        hits = []
        live_tab.state.state_changed.connect(lambda: hits.append(1))
        live_tab.state.set_bpm(128)
        live_tab.state.set_mode("show")
        assert len(hits) == 2


class TestUpdateFromConfig:
    def test_refreshes_tiles_when_groups_change(self, live_tab):
        new_config = _config((
            ("Spots", "#5F86C9", 3),
            ("Blinders", "#C96A5F", 2),
        ))
        live_tab.config = new_config
        live_tab.update_from_config()
        assert set(live_tab._select_tiles) == {"Spots", "Blinders"}
        assert set(live_tab._submaster_faders) == {"Spots", "Blinders"}

    def test_seeds_submasters_for_new_groups(self, live_tab):
        new_config = _config((("Spots", "#5F86C9", 1),))
        live_tab.config = new_config
        live_tab.update_from_config()
        assert live_tab.state.submasters == {"Spots": 100}

    def test_stale_state_pruned_on_group_change(self, live_tab):
        live_tab.state.toggle_group("Movers")
        live_tab.state.stage_colour("red")
        live_tab.state.set_submaster("Movers", 40)
        new_config = _config((("Spots", "#5F86C9", 1),))
        live_tab.config = new_config
        live_tab.update_from_config()
        assert "Movers" not in live_tab.state.selected
        assert "Movers" not in live_tab.state.colours
        assert "Movers" not in live_tab.state.submasters

    def test_bpm_and_mode_survive_group_change(self, live_tab):
        live_tab.state.set_bpm(133)
        live_tab.state.set_mode("show")
        new_config = _config((("Spots", "#5F86C9", 1),))
        live_tab.config = new_config
        live_tab.update_from_config()
        assert live_tab.state.bpm == 133.0
        assert live_tab.state.mode == "show"


def _riff_library(tmp_path, riffs):
    """An empty RiffLibrary (no disk scan) populated with the given
    (category, name) riffs directly in .riffs."""
    from riffs.riff_library import RiffLibrary
    from config.models import Riff
    lib = RiffLibrary(riffs_directory=str(tmp_path))
    lib.riffs = {}
    lib.by_category = {}
    for category, name in riffs:
        lib.riffs[f"{category}/{name}"] = Riff(name=name, category=category)
    return lib


def _scene_library(tmp_path, scenes):
    """A SceneLibrary populated with the given Scene objects via add_scene."""
    from scenes.scene_library import SceneLibrary
    from config.models import Scene
    lib = SceneLibrary(scenes_directory=str(tmp_path))
    for name, category, color in scenes:
        lib.add_scene(Scene(name=name, category=category, color=color),
                      category=category)
    return lib


class TestMatrixLooks:
    def test_the_section_has_every_look(self, live_tab):
        from effects.looks import LOOK_REGISTRY
        assert set(live_tab._look_cells) == set(LOOK_REGISTRY)

    def test_touch_applies_and_releases(self, live_tab):
        state = live_tab.state
        state.toggle_group("Movers")
        live_tab._look_cells["wave"].clicked.emit("wave")
        assert state.looks == {"Movers": "wave"}
        assert live_tab._look_cells["wave"].is_active()
        assert "MATRIX: WAVE" in live_tab._programmer_label.text()
        assert live_tab._tile_readout("Movers") == "Wave"
        assert [(r["kind"], r["label"]) for r in state.running] == [
            ("look", "Wave")]
        live_tab._look_cells["wave"].clicked.emit("wave")
        assert state.looks == {} and state.running == []

    def test_no_selection_warns(self, live_tab):
        live_tab.touch("look", "roll")
        assert live_tab.state.looks == {}
        assert "NO GROUP SELECTED" in live_tab._programmer_label.text()

    def test_kill_release_all_and_a_deleted_group(self, live_tab):
        state = live_tab.state
        for end in (lambda: state.kill_playback(0), state.release_all,
                    lambda: state.update_from_config([])):
            state.update_from_config(["Movers"])
            state.set_selection(["Movers"])
            state.stage_look("rain")
            assert state.looks
            end()
            assert state.looks == {} and state.running == []

    def test_queue_and_go(self, live_tab):
        state = live_tab.state
        state.toggle_group("Movers")
        live_tab._queue_latch_btn.setChecked(True)
        live_tab.touch("look", "roll")
        assert state.looks == {}
        assert state.next_up == [
            {"kind": "look", "key": "roll", "label": "Roll"}]
        state.fire_next()
        assert state.looks == {"Movers": "roll"}


class TestSavedTextsAndPictures:
    """The pool of the project (Configuration.look_pool), in the EFFECTS
    pool under the matrix looks."""

    @pytest.fixture
    def tab(self, live_tab):
        from config.models import SavedLook
        live_tab.config.look_pool = {
            "Hello": SavedLook("text", look_text="HELLO"),
            "Photo": SavedLook("picture")}
        live_tab.on_tab_activated()
        live_tab.state.toggle_group("Movers")
        return live_tab

    def test_touch_shows_it_by_its_name(self, tab):
        cell = tab._look_cells["pool:Photo"]
        cell.clicked.emit("pool:Photo")
        assert tab.state.looks == {"Movers": "pool:Photo"}
        assert cell.is_active()
        assert "MATRIX: PHOTO" in tab._programmer_label.text()
        assert tab.state.running[0]["label"] == "Photo"

    def test_a_text_on_too_few_rows_is_said(self, tab):
        tab.touch("look", "pool:Hello")
        assert tab.state.looks == {"Movers": "pool:Hello"}
        assert "TEXT CANNOT BE READ ON MOVERS" in tab._programmer_label.text()
        tab.touch("look", "pool:Hello")
        assert tab.state.looks == {}
        assert "CANNOT" not in tab._programmer_label.text()

    def test_a_deleted_one_ends(self, tab):
        tab.touch("look", "pool:Photo")
        tab.state.enqueue("look", "pool:Hello", "Hello")
        tab.state.enqueue("look", "wave", "Wave")
        tab.config.look_pool = {}
        tab.on_tab_activated()
        assert tab.state.looks == {} and tab.state.running == []
        assert [r["key"] for r in tab.state.next_up] == ["wave"]
        assert not any(k.startswith("pool:") for k in tab._look_cells)


class TestCompositeEffectsPool:
    """The EFFECTS pool is COMPOSITE macros (2026-07-24): one grab
    fires a coordinated INTENSITY FX + MOVEMENT SHAPE onto the selected
    groups (colour stays with the swatch). Cells are the fixed
    COMPOSITE_EFFECTS, split into Loops/Hits, keyed by composite id -
    no riff library drives them."""

    def test_cells_are_the_composites(self, live_tab):
        from gui.tabs.live_tab import COMPOSITE_BY_ID
        assert set(live_tab._effect_cells) == set(COMPOSITE_BY_ID)

    def test_click_stages_intensity_and_shape_on_selected_groups(
            self, live_tab):
        live_tab.state.toggle_group("Movers")
        cell = live_tab._effect_cells["pulse_sweep"]
        cell.clicked.emit("pulse_sweep")
        # pulse_sweep = intensity/Pulse + circle.
        assert live_tab.state.intensities == {"Movers": "intensity/Pulse"}
        assert live_tab.state.shapes == {"Movers": "circle"}
        assert cell.is_active()

    def test_click_same_cell_releases_the_selection(self, live_tab):
        live_tab.state.toggle_group("Movers")
        cell = live_tab._effect_cells["pulse_sweep"]
        cell.clicked.emit("pulse_sweep")
        assert live_tab.state.intensities == {"Movers": "intensity/Pulse"}
        cell.clicked.emit("pulse_sweep")
        assert live_tab.state.intensities == {}
        assert live_tab.state.shapes == {}
        assert not cell.is_active()

    def test_groups_hold_composites_independently(self, live_tab):
        """Each group runs its own composite, and deselection does not
        stop it. Outlines are selection-scoped."""
        live_tab.state.set_selection(["Movers"])
        live_tab.state.stage_composite("pulse_sweep")
        live_tab.state.set_selection(["Front Pars"])
        live_tab.state.stage_composite("ballad")
        assert live_tab.state.intensities == {
            "Movers": "intensity/Pulse", "Front Pars": "intensity/Throb"}
        assert live_tab.state.shapes == {
            "Movers": "circle", "Front Pars": "figure_8"}
        assert live_tab._effect_cells["ballad"].is_active()
        assert not live_tab._effect_cells["pulse_sweep"].is_active()

    def test_tiles_show_the_running_composite_name(self, live_tab):
        live_tab.state.set_selection(["Movers"])
        live_tab.state.stage_composite("strobe_snap")
        tile = live_tab._select_tiles["Movers"]
        assert tile.effect_label.text() == "STROBE SNAP"   # caps
        other = live_tab._select_tiles["Front Pars"]
        assert other.effect_label.text() == "-"

    def test_pool_disabled_without_selection_enabled_with(self, live_tab):
        # Selection empty -> composites are selection-scoped -> greyed.
        assert live_tab._effects_pool.isEnabled() is False
        live_tab.state.toggle_group("Movers")
        assert live_tab._effects_pool.isEnabled() is True
        live_tab.state.clear_selection()
        assert live_tab._effects_pool.isEnabled() is False

    def test_cells_carry_card_role(self, live_tab):
        cell = live_tab._effect_cells["pulse_sweep"]
        assert cell.property("role") == "card"

    def test_stage_composite_emits_state_changed(self, live_tab):
        hits = []
        live_tab.state.toggle_group("Movers")
        live_tab.state.state_changed.connect(lambda: hits.append(1))
        live_tab.state.stage_composite("pulse_sweep")
        live_tab.state.stage_composite("pulse_sweep")  # release
        assert len(hits) == 2
        assert live_tab.state.intensities == {}

    def test_category_headers(self, live_tab):
        """The pool renders a header per COMPOSITE_CATEGORIES over its
        cells (the position pool's subsection precedent), then MATRIX."""
        from gui.typography import MicroLabel
        grid = live_tab._effects_grid
        headers = [grid.itemAt(i).widget() for i in range(grid.count())
                   if isinstance(grid.itemAt(i).widget(), MicroLabel)]
        assert [h.text() for h in headers] == ["LOOPS", "HITS", "MATRIX"]

    def test_no_selection_touch_warns(self, live_tab):
        live_tab._effect_cells["pulse_sweep"].clicked.emit("pulse_sweep")
        assert "NO GROUP SELECTED" in live_tab._programmer_label.text()

    def test_programmer_bar_shows_dim_and_shape(self, live_tab):
        live_tab.state.toggle_group("Movers")
        live_tab.state.stage_composite("pulse_sweep")
        text = live_tab._programmer_label.text()
        # Composites decompose into DIM + SHAPE, both shown; no FX line.
        assert "DIM: PULSE" in text
        assert "SHAPE: CIRCLE" in text
        assert "FX:" not in text


class TestPoolLabels:
    """Library names double as file keys ("intensity_crescendo_8bar"),
    so every operator-facing label reads underscores as spaces (which
    also lets the cell word-wrap long names). Keys stay raw - staging,
    resolution and the cell dicts all keep the exact library key."""

    def test_display_name_reads_underscores_as_spaces(self):
        from gui.tabs.live_tab import _display_name
        assert _display_name("intensity_crescendo_8bar") == \
            "intensity crescendo 8bar"
        assert _display_name("Pulse") == "Pulse"
        assert _display_name("__odd__name__") == "odd name"
        assert _display_name(None) == ""

    def test_intensity_cell_label_and_raw_key(self, live_tab, tmp_path):
        # The library-cell label behaviour now lives in the INTENSITY
        # pool (the EFFECTS pool is fixed composites). Key stays raw;
        # DisplayLabel renders caps with underscores read as spaces.
        lib = _riff_library(tmp_path,
                            [("intensity", "long_pattern_name_8bar")])
        live_tab.set_effect_library(lib)
        cell = live_tab._intensity_cells["intensity/long_pattern_name_8bar"]
        assert cell.item_key == "intensity/long_pattern_name_8bar"
        assert cell.name_label.text() == "LONG PATTERN NAME 8BAR"

    def test_scene_cell_label(self, live_tab, tmp_path):
        live_tab.set_scene_library(_scene_library(
            tmp_path, [("red_room_wash", "looks", "#F0562E")]))
        cell = live_tab._scene_cells["looks/red_room_wash"]
        assert cell.name_label.text() == "RED ROOM WASH"

    def test_running_row_label(self, live_tab, tmp_path):
        lib = _riff_library(tmp_path,
                            [("intensity", "long_pattern_name_8bar")])
        live_tab.set_effect_library(lib)
        live_tab.state.toggle_group("Movers")
        live_tab.state.stage_intensity("intensity/long_pattern_name_8bar")
        record = next(r for r in live_tab.state.running
                      if r["kind"] == "intensity")
        assert record["label"] == "long pattern name 8bar"
        assert record["key"] == "intensity/long_pattern_name_8bar"
        assert record["groups"] == ["Movers"]

    def test_programmer_bar_label(self, live_tab, tmp_path):
        lib = _riff_library(tmp_path,
                            [("intensity", "long_pattern_name_8bar")])
        live_tab.set_effect_library(lib)
        live_tab.state.toggle_group("Movers")
        live_tab.state.stage_intensity("intensity/long_pattern_name_8bar")
        assert "DIM: LONG PATTERN NAME 8BAR" in \
            live_tab._programmer_label.text()

    def test_queued_label(self, live_tab):
        # Latched EFFECTS touch enqueues a COMPOSITE with its display
        # label; GO fires it apply-only.
        live_tab._queue_latch_btn.setChecked(True)
        live_tab._effect_cells["pulse_sweep"].clicked.emit("pulse_sweep")
        assert live_tab.state.next_up == [{
            "kind": "composite", "key": "pulse_sweep",
            "label": "Pulse Sweep"}]


class TestScenesPool:
    def test_cells_created_per_scene(self, live_tab, tmp_path):
        lib = _scene_library(tmp_path, [
            ("Warm Wash", "looks", "#F0562E"),
            ("Cold Snap", "looks", ""),
        ])
        live_tab.set_scene_library(lib)
        assert set(live_tab._scene_cells) == {"looks/Warm Wash",
                                              "looks/Cold Snap"}

    def test_click_stages_scene(self, live_tab, tmp_path):
        live_tab.set_scene_library(_scene_library(
            tmp_path, [("Warm Wash", "looks", "#F0562E")]))
        cell = live_tab._scene_cells["looks/Warm Wash"]
        cell.clicked.emit("looks/Warm Wash")
        assert live_tab.state.scene == "looks/Warm Wash"
        assert cell.is_active()

    def test_click_same_cell_toggles_off(self, live_tab, tmp_path):
        live_tab.set_scene_library(_scene_library(
            tmp_path, [("Warm Wash", "looks", "")]))
        cell = live_tab._scene_cells["looks/Warm Wash"]
        cell.clicked.emit("looks/Warm Wash")
        assert live_tab.state.scene == "looks/Warm Wash"
        cell.clicked.emit("looks/Warm Wash")
        assert live_tab.state.scene is None

    def test_pool_always_enabled_regardless_of_selection(self, live_tab,
                                                         tmp_path):
        live_tab.set_scene_library(_scene_library(
            tmp_path, [("Warm Wash", "looks", "")]))
        # No selection: scenes are whole-rig, so the pool stays enabled.
        assert live_tab.state.selected == set()
        assert live_tab._scenes_pool.isEnabled() is True
        live_tab.state.toggle_group("Movers")
        assert live_tab._scenes_pool.isEnabled() is True

    def test_empty_library_shows_marked_empty_state(self, live_tab, tmp_path):
        live_tab.set_scene_library(_scene_library(tmp_path, []))
        assert live_tab._scene_cells == {}
        item = live_tab._scenes_grid.itemAtPosition(0, 0)
        assert item is not None
        # MicroLabel renders caps; match case-insensitively.
        assert "no scenes yet" in item.widget().text().lower()

    def test_cells_carry_card_role(self, live_tab, tmp_path):
        live_tab.set_scene_library(_scene_library(
            tmp_path, [("Warm Wash", "looks", "#F0562E")]))
        cell = live_tab._scene_cells["looks/Warm Wash"]
        assert cell.property("role") == "card"

    def test_set_scene_emits_state_changed(self, live_tab):
        hits = []
        live_tab.state.state_changed.connect(lambda: hits.append(1))
        live_tab.state.set_scene("looks/Warm Wash")
        live_tab.state.set_scene("looks/Warm Wash")  # toggle off
        assert len(hits) == 2
        assert live_tab.state.scene is None

    def test_scene_for_key_resolves_the_pool_key(self, live_tab,
                                                 tmp_path):
        # The busk output layer resolves LiveState.scene through this.
        live_tab.set_scene_library(_scene_library(
            tmp_path, [("Warm Wash", "looks", "#F0562E")]))
        scene = live_tab.scene_for_key("looks/Warm Wash")
        assert scene is not None and scene.color == "#F0562E"
        assert live_tab.scene_for_key("looks/Ghost") is None
        assert live_tab.scene_for_key(None) is None

    def test_programmer_bar_shows_scene(self, live_tab, tmp_path):
        live_tab.set_scene_library(_scene_library(
            tmp_path, [("Warm Wash", "looks", "")]))
        live_tab.state.set_scene("looks/Warm Wash")
        assert "SCENE: WARM WASH" in live_tab._programmer_label.text()


def _spot_config(groups=None, spot_rows=(("DS Centre", 0.0, -2.5, 0.0),
                                         ("Drum Riser", 0.0, 1.5, 0.6)),
                 elements=()):
    """A config with spike marks and (by default) one static PAR group
    plus one mover (type MH) group, for POSITION pool tests."""
    from config.models import Spot
    cfg = _config(groups or (
        ("Front Pars", "#D9A441", 2),
        ("Movers", "#C95FD0", 2, "MH"),
    ))
    cfg.spots = {name: Spot(name=name, x=x, y=y, z=z)
                 for name, x, y, z in spot_rows}
    cfg.stage_elements = list(elements)
    return cfg


# The six geometry presets, in the pool's deterministic order (the
# contract of utils/position_presets.compute_presets).
GEOMETRY_PRESET_IDS = ["preset:centre", "preset:audience", "preset:cross",
                       "preset:fanout", "preset:floor", "preset:ceiling"]


@pytest.fixture
def position_tab(qapp):
    from gui.theme_manager import ThemeManager
    from gui.tabs.live_tab import LiveTab

    ThemeManager().apply(qapp, "dark")
    tab = LiveTab(_spot_config(), parent=None)
    yield tab
    # Free the tree now (see the live_tab fixture note): a bare
    # deleteLater accumulates widgets across the worker and segfaults
    # ThemeManager.apply's global re-polish on offscreen Linux.
    tab.deleteLater()
    qapp.processEvents()


class TestMovementShapesPool:
    """The MOVEMENT SHAPES cells (phase 4): stage/toggle through the
    real state, movers-only gating, no-mover warning, programmer bar.
    position_tab carries a real MH group ("Movers") plus a PAR group."""

    def test_shape_touch_stages_and_toggles(self, position_tab):
        position_tab.state.toggle_group("Movers")
        cell = position_tab._movement_cells["circle"]
        cell.clicked.emit("circle")
        assert position_tab.state.shapes == {"Movers": "circle"}
        assert cell.is_active()
        assert any(r["kind"] == "shape"
                   for r in position_tab.state.running)
        cell.clicked.emit("circle")             # release
        assert position_tab.state.shapes == {}
        assert not any(r["kind"] == "shape"
                       for r in position_tab.state.running)

    def test_groups_hold_shapes_independently(self, position_tab):
        position_tab.state.set_selection(["Movers"])
        position_tab.state.stage_shape("circle")
        position_tab.state.set_selection(["Front Pars"])
        position_tab.state.stage_shape("fan")
        assert position_tab.state.shapes == {
            "Movers": "circle", "Front Pars": "fan"}

    def test_shapes_section_gates_on_movers(self, position_tab):
        assert position_tab._shapes_section.isEnabled() is False
        position_tab.state.toggle_group("Movers")
        assert position_tab._shapes_section.isEnabled() is True
        position_tab.state.toggle_group("Movers")
        position_tab.state.toggle_group("Front Pars")   # PARs only
        assert position_tab._shapes_section.isEnabled() is False

    def test_shape_without_movers_warns(self, position_tab):
        position_tab._movement_cells["circle"].clicked.emit("circle")
        assert "NO MOVER GROUP SELECTED" \
            in position_tab._programmer_label.text()

    def test_programmer_names_the_shape(self, position_tab):
        position_tab.state.toggle_group("Movers")
        position_tab._movement_cells["figure_8"].clicked.emit("figure_8")
        assert "SHAPE: FIG-8" \
            in position_tab._programmer_label.text()

    def test_kill_row_clears_the_shape(self, position_tab):
        state = position_tab.state
        state.toggle_group("Movers")
        state.stage_shape("bounce")
        index = next(i for i, r in enumerate(state.running)
                     if r["kind"] == "shape")
        state.kill_playback(index)
        assert state.shapes == {}

    def test_release_all_clears_the_shape(self, position_tab):
        state = position_tab.state
        state.toggle_group("Movers")
        state.stage_shape("fan")
        state.release_all()
        assert state.shapes == {}

    def test_size_chips_set_the_orbit_radius(self, position_tab):
        from gui.tabs.live_tab import DEFAULT_SHAPE_SIZE_M, SHAPE_SIZES
        state = position_tab.state
        assert state.shape_size == DEFAULT_SHAPE_SIZE_M
        # The chips live inside the movers-gated section: enable it.
        state.toggle_group("Movers")
        # The M chip starts checked; clicking L moves the radius.
        buttons = dict(
            (label, btn) for btn, meters in
            position_tab._shape_size_buttons
            for size_label, size_m in SHAPE_SIZES
            if size_m == meters for label in [size_label])
        assert buttons["M"].isChecked()
        buttons["L"].click()
        assert state.shape_size == dict(SHAPE_SIZES)["L"]
        assert buttons["L"].isChecked()
        assert not buttons["M"].isChecked()
        # Preference, not programmer content: survives RELEASE ALL.
        state.release_all()
        assert state.shape_size == dict(SHAPE_SIZES)["L"]

    def test_shape_size_clamps(self, position_tab):
        state = position_tab.state
        state.set_shape_size(99.0)
        assert state.shape_size == 5.0
        state.set_shape_size(0.0)
        assert state.shape_size == 0.1

    def test_stagger_fader_sets_the_spread(self, position_tab):
        state = position_tab.state
        assert state.shape_stagger == 0          # unison by default
        position_tab._stagger_slider.value_changed.emit(60)
        assert state.shape_stagger == 60
        # The state sync mirrors the value back onto the fader.
        assert position_tab._stagger_slider.value() == 60
        state.set_shape_stagger(999)
        assert state.shape_stagger == 100        # clamped
        # A preference like size: survives RELEASE ALL.
        state.release_all()
        assert state.shape_stagger == 100


class TestPositionPool:
    def test_stage_position_applies_per_selected_group(self, position_tab):
        hits = []
        state = position_tab.state
        state.state_changed.connect(lambda: hits.append(1))
        state.set_selection(["Movers"])
        state.stage_position("mark:DS Centre", "DS Centre")
        assert state.positions == {"Movers": "mark:DS Centre"}
        assert state.position_labels["mark:DS Centre"] == "DS Centre"
        # Same id on the same selection again -> released from it.
        state.stage_position("mark:DS Centre")
        assert state.positions == {}
        assert len(hits) == 3   # set_selection + two touches

    def test_groups_hold_positions_independently(self, position_tab):
        # The per-group policy: a selected group takes the position,
        # the group holding another target is unaffected.
        state = position_tab.state
        state.set_selection(["Movers"])
        state.stage_position("mark:Drum Riser", "Drum Riser")
        state.set_selection(["Front Pars"])
        state.stage_position("preset:audience", "Audience")
        assert state.positions == {"Movers": "mark:Drum Riser",
                                   "Front Pars": "preset:audience"}
        # Releasing from Front Pars leaves Movers aimed.
        state.stage_position("preset:audience")
        assert state.positions == {"Movers": "mark:Drum Riser"}

    def test_stage_position_without_selection_is_a_no_op(self, position_tab):
        state = position_tab.state
        state.stage_position("mark:DS Centre", "DS Centre")
        assert state.positions == {}

    def test_cells_built_presets_then_marks_in_order(self, position_tab):
        # The six geometry presets, then the marks in config order
        # (no elements placed in this config -> no element presets).
        assert list(position_tab._position_cells) == \
            GEOMETRY_PRESET_IDS + ["mark:DS Centre", "mark:Drum Riser"]

    def test_cells_are_the_pool_positions(self, position_tab):
        # utils/position_presets.pool_positions is the pool's list (the
        # .qxw export's position scenes read it): ids, labels, order.
        from utils.position_presets import pool_positions
        assert list(position_tab._position_labels.items()) == \
            pool_positions(position_tab.config)

    def test_cells_carry_card_role_and_coordinate_tag(self, position_tab):
        cell = position_tab._position_cells["mark:DS Centre"]
        assert cell.property("role") == "card"
        # Stage-space x · y (meters, one decimal) as a small mono tag.
        assert cell.tag_label is not None
        assert cell.tag_label.text() == "0.0 · -2.5"
        assert position_tab._position_cells[
            "mark:Drum Riser"].tag_label.text() == "0.0 · 1.5"

    def test_preset_cells_carry_tags(self, position_tab):
        cells = position_tab._position_cells
        # Point presets tag their target coordinates (mono, like the
        # marks); pattern presets say each mover derives its own.
        assert cells["preset:centre"].tag_label.text() == "0.0 · 0.0"
        # Default 10 x 6 m stage: audience target y = -(6/2 + 3).
        assert cells["preset:audience"].tag_label.text() == "0.0 · -6.0"
        assert cells["preset:cross"].tag_label.text() == "Per fixture"
        assert cells["preset:fanout"].tag_label.text() == "Per fixture"
        assert cells["preset:floor"].tag_label.text() == "Per fixture"
        assert cells["preset:ceiling"].tag_label.text() == "Per fixture"

    def test_element_preset_cell_built(self, qapp):
        from config.models import StageElement
        from gui.theme_manager import ThemeManager
        from gui.tabs.live_tab import LiveTab

        cfg = _spot_config(elements=[StageElement(
            kind="drum-riser", x=0.0, y=1.5, element_id="drums1")])
        ThemeManager().apply(qapp, "dark")
        tab = LiveTab(cfg, parent=None)
        try:
            cell = tab._position_cells["preset:element:drums1"]
            from utils.position_presets import pool_positions
            assert list(tab._position_labels.items()) == \
                pool_positions(cfg)
            # DisplayLabel renders caps.
            assert cell.name_label.text() == "DRUMS"
            assert cell.tag_label.text() == "0.0 · 1.5"
        finally:
            tab.deleteLater()
            qapp.processEvents()

    def test_click_applies_and_second_click_releases(self, position_tab):
        position_tab.state.set_selection(["Movers"])
        cell = position_tab._position_cells["mark:DS Centre"]
        cell.clicked.emit("mark:DS Centre")
        assert position_tab.state.positions == {"Movers": "mark:DS Centre"}
        assert position_tab.state.position_labels["mark:DS Centre"] == \
            "DS Centre"
        cell.clicked.emit("mark:DS Centre")
        assert position_tab.state.positions == {}

    def test_active_cell_outlined_selection_scoped(self, position_tab):
        state = position_tab.state
        state.set_selection(["Movers"])
        state.stage_position("mark:Drum Riser", "Drum Riser")
        assert position_tab._position_cells["mark:Drum Riser"].is_active()
        assert not position_tab._position_cells["mark:DS Centre"].is_active()
        # The outline follows the selection (like the colour pool): a
        # selection whose groups hold nothing outlines nothing.
        state.set_selection(["Front Pars"])
        assert not position_tab._position_cells["mark:Drum Riser"].is_active()
        state.set_selection(["Movers"])
        state.stage_position("mark:Drum Riser")
        assert not position_tab._position_cells["mark:Drum Riser"].is_active()

    def test_empty_config_shows_marked_empty_state(self, live_tab):
        # three_group_config has no spots: the geometry presets still
        # render (they are computed, never empty), the MARKS subsection
        # shows an honest marker.
        assert list(live_tab._position_cells) == GEOMETRY_PRESET_IDS
        item = live_tab._marks_grid.itemAtPosition(0, 0)
        assert item is not None
        text = item.widget().text().lower()
        assert "no marks yet" in text
        assert "stage tab" in text
        # Word-wrapped so it cannot clip in the narrow fifth column.
        assert item.widget().wordWrap() is True

    def test_pool_gated_on_mover_selection(self, position_tab):
        # No selection -> no movers -> greyed.
        assert position_tab._position_section.isEnabled() is False
        # A static-only selection stays greyed.
        position_tab.state.toggle_group("Front Pars")
        assert position_tab._position_section.isEnabled() is False
        # Adding the mover group enables the pool.
        position_tab.state.toggle_group("Movers")
        assert position_tab._position_section.isEnabled() is True
        # Dropping it greys the pool again.
        position_tab.state.toggle_group("Movers")
        assert position_tab._position_section.isEnabled() is False

    def test_capabilities_flag_counts_as_movers(self, qapp):
        # A group whose scanned capabilities carry has_movement gates
        # open even when the fixture type is not MH/WASH.
        from config.models import FixtureGroupCapabilities
        from gui.theme_manager import ThemeManager
        from gui.tabs.live_tab import LiveTab

        cfg = _spot_config(groups=(("Spider", "#5F86C9", 1),))
        cfg.groups["Spider"].capabilities = FixtureGroupCapabilities(
            has_movement=True)
        ThemeManager().apply(qapp, "dark")
        tab = LiveTab(cfg, parent=None)
        try:
            tab.state.toggle_group("Spider")
            assert tab._position_section.isEnabled() is True
        finally:
            tab.deleteLater()
            qapp.processEvents()

    def test_update_from_config_prunes_removed_mark(self, position_tab):
        position_tab.state.set_selection(["Movers"])
        position_tab.state.stage_position("mark:DS Centre", "DS Centre")
        del position_tab.config.spots["DS Centre"]
        position_tab.update_from_config()
        # Positions are config-bound: the stale mark is pruned...
        assert position_tab.state.positions == {}
        # ...and the pool rebuilt without its cell.
        assert list(position_tab._position_cells) == \
            GEOMETRY_PRESET_IDS + ["mark:Drum Riser"]

    def test_update_from_config_keeps_valid_mark(self, position_tab):
        position_tab.state.set_selection(["Movers"])
        position_tab.state.stage_position("mark:Drum Riser", "Drum Riser")
        del position_tab.config.spots["DS Centre"]
        position_tab.update_from_config()
        assert position_tab.state.positions == {"Movers": "mark:Drum Riser"}
        assert position_tab._position_cells["mark:Drum Riser"].is_active()

    def test_geometry_preset_never_pruned(self, position_tab):
        position_tab.state.set_selection(["Movers"])
        position_tab.state.stage_position("preset:cross", "Cross")
        position_tab.config.spots.clear()
        position_tab.update_from_config()
        assert position_tab.state.positions == {"Movers": "preset:cross"}
        assert position_tab._position_cells["preset:cross"].is_active()

    def test_element_preset_pruned_with_its_element(self, qapp):
        from config.models import StageElement
        from gui.theme_manager import ThemeManager
        from gui.tabs.live_tab import LiveTab

        cfg = _spot_config(elements=[StageElement(
            kind="drum-riser", x=0.0, y=1.5, element_id="drums1")])
        ThemeManager().apply(qapp, "dark")
        tab = LiveTab(cfg, parent=None)
        try:
            tab.state.set_selection(["Movers"])
            tab.state.stage_position("preset:element:drums1", "Drums")
            cfg.stage_elements.clear()
            tab.update_from_config()
            assert tab.state.positions == {}
            assert "preset:element:drums1" not in tab._position_cells
        finally:
            tab.deleteLater()
            qapp.processEvents()

    def test_adding_an_element_rebuilds_the_pool(self, position_tab):
        from config.models import StageElement
        assert "preset:element:drums1" not in position_tab._position_cells
        position_tab.config.stage_elements.append(StageElement(
            kind="drum-riser", x=0.0, y=1.5, element_id="drums1"))
        position_tab.update_from_config()
        assert "preset:element:drums1" in position_tab._position_cells

    def test_state_update_from_config_position_semantics(self, position_tab):
        # Direct LiveState contract: prune when absent, keep when present.
        state = position_tab.state
        state.positions = {"Movers": "mark:DS Centre"}
        state.update_from_config(["Movers"], ["DS Centre", "Drum Riser"])
        assert state.positions == {"Movers": "mark:DS Centre"}
        state.update_from_config(["Movers"], ["Drum Riser"])
        assert state.positions == {}

    def test_position_dropped_with_its_group(self, position_tab):
        # Like colours: a group that left the config takes its applied
        # position with it.
        state = position_tab.state
        state.positions = {"Movers": "mark:DS Centre",
                           "Gone": "mark:DS Centre"}
        state.update_from_config(["Movers"], ["DS Centre"])
        assert state.positions == {"Movers": "mark:DS Centre"}

    def test_legacy_bare_id_migrates_to_mark_namespace(self, position_tab):
        # The pre-namespace ids (raw spot names, one release old) are
        # migrated on the next config sync, not accreted alongside.
        state = position_tab.state
        state.positions = {"Movers": "DS Centre"}
        state.update_from_config(["Movers"], ["DS Centre"])
        assert state.positions == {"Movers": "mark:DS Centre"}
        state.positions = {"Movers": "Gone Mark"}
        state.update_from_config(["Movers"], ["DS Centre"])
        assert state.positions == {}

    def test_programmer_bar_shows_position(self, position_tab):
        position_tab.state.toggle_group("Movers")
        position_tab.state.stage_position("mark:DS Centre", "DS Centre")
        assert "POS: DS CENTRE" in position_tab._programmer_label.text()
        position_tab.state.stage_position("mark:DS Centre")
        assert "POS:" not in position_tab._programmer_label.text()

    def test_programmer_bar_shows_preset_label(self, position_tab):
        position_tab.state.toggle_group("Movers")
        position_tab._position_cells["preset:cross"].clicked.emit(
            "preset:cross")
        assert "POS: CROSS" in position_tab._programmer_label.text()

    def test_programmer_bar_shows_held_positions_without_selection(
            self, position_tab):
        state = position_tab.state
        state.set_selection(["Movers"])
        state.stage_position("mark:DS Centre", "DS Centre")
        state.clear_selection()
        # Mirrors the colour HELD branch: still aimed, still reported.
        assert "POS: DS CENTRE" in position_tab._programmer_label.text()

    def test_release_all_clears_positions(self, position_tab):
        position_tab.state.set_selection(["Movers"])
        position_tab.state.stage_position("mark:DS Centre", "DS Centre")
        position_tab._release_all_btn.click()
        assert position_tab.state.positions == {}


class TestLibraryStatePreserved:
    def test_scene_survives_and_effects_prune_with_groups(self,
                                                          live_tab):
        """Scenes are group-agnostic and survive any config change;
        per-group intensity/shape (what a composite writes) follow their
        group out of the config."""
        live_tab.state.toggle_group("Movers")
        live_tab.state.stage_composite("pulse_sweep")
        live_tab.state.set_scene("looks/Warm Wash")
        new_config = _config((("Spots", "#5F86C9", 1),))
        live_tab.config = new_config
        live_tab.update_from_config()
        assert live_tab.state.intensities == {}   # "Movers" left the rig
        assert live_tab.state.shapes == {}
        assert live_tab.state.scene == "looks/Warm Wash"

    def test_effects_survive_when_their_group_does(self, live_tab):
        live_tab.state.toggle_group("Movers")
        live_tab.state.stage_composite("pulse_sweep")
        new_config = _config((("Movers", "#C95FD0", 2, "MH"),))
        live_tab.config = new_config
        live_tab.update_from_config()
        assert live_tab.state.intensities == {"Movers": "intensity/Pulse"}
        assert live_tab.state.shapes == {"Movers": "circle"}

    def test_running_and_next_up_survive_group_change(self, live_tab):
        live_tab.state.toggle_group("Movers")
        live_tab.state.stage_composite("pulse_sweep")
        live_tab.state.enqueue("scene", "looks/Warm Wash", "Warm Wash")
        new_config = _config((("Movers", "#C95FD0", 2, "MH"),))
        live_tab.config = new_config
        live_tab.update_from_config()
        # The composite decomposes into an intensity + a shape record.
        assert {r["key"] for r in live_tab.state.running} == {
            "intensity/Pulse", "circle"}
        assert [r["key"] for r in live_tab.state.next_up] == \
            ["looks/Warm Wash"]


class TestRunningStack:
    """The running stack mirrors the per-group intensity/shape mappings
    (one record per distinct key with its group list) plus the single
    scene record - the mechanics composites and INTENSITY FX both rely
    on. Exercised through the intensity path (a composite writes the
    same records for its intensity half)."""

    def test_stage_intensity_creates_running_record(self, live_tab):
        live_tab.state.toggle_group("Movers")
        live_tab.state.stage_intensity("intensity/Pulse")
        assert live_tab.state.running == [{
            "kind": "intensity", "key": "intensity/Pulse",
            "label": "Pulse", "groups": ["Movers"], "paused": False}]

    def test_release_touch_removes_record(self, live_tab):
        live_tab.state.toggle_group("Movers")
        live_tab.state.stage_intensity("intensity/Pulse")
        live_tab.state.stage_intensity("intensity/Pulse")
        assert live_tab.state.running == []

    def test_restaging_the_selection_swaps_its_record(self, live_tab):
        """Staging a new key over the same selection releases the old
        one there - one record per DISTINCT running key."""
        live_tab.state.toggle_group("Movers")
        live_tab.state.stage_intensity("intensity/Pulse")
        live_tab.state.stage_intensity("intensity/Wave")
        assert [r["key"] for r in live_tab.state.running] == \
            ["intensity/Wave"]

    def test_one_record_per_distinct_key_with_groups(self, live_tab):
        live_tab.state.set_selection(["Movers", "Front Pars"])
        live_tab.state.stage_intensity("intensity/Pulse")
        live_tab.state.set_selection(["Rear Wash"])
        live_tab.state.stage_intensity("intensity/Wave")
        records = [r for r in live_tab.state.running
                   if r["kind"] == "intensity"]
        assert [(r["key"], r["groups"]) for r in records] == [
            ("intensity/Pulse", ["Front Pars", "Movers"]),
            ("intensity/Wave", ["Rear Wash"])]

    def test_partial_release_shrinks_the_record(self, live_tab):
        """Releasing one group of a two-group key keeps the record
        with the remaining group (paused flag preserved)."""
        live_tab.state.set_selection(["Movers", "Front Pars"])
        live_tab.state.stage_intensity("intensity/Pulse")
        live_tab.state.toggle_pause(0)
        live_tab.state.set_selection(["Front Pars"])
        live_tab.state.stage_intensity("intensity/Pulse")   # release Pars
        record = live_tab.state.running[0]
        assert record["groups"] == ["Movers"]
        assert record["paused"] is True

    def test_scene_record_parallel_to_effect(self, live_tab):
        live_tab.state.set_scene("looks/Warm Wash")
        assert live_tab.state.running == [{
            "kind": "scene", "key": "looks/Warm Wash",
            "label": "Warm Wash", "paused": False}]
        live_tab.state.set_scene("looks/Cold Snap")
        assert [r["key"] for r in live_tab.state.running] == \
            ["looks/Cold Snap"]
        live_tab.state.set_scene("looks/Cold Snap")
        assert live_tab.state.running == []

    def test_scene_record_stays_single_beside_effects(self, live_tab):
        live_tab.state.toggle_group("Movers")
        live_tab.state.stage_intensity("intensity/Pulse")
        live_tab.state.set_scene("looks/Warm Wash")
        live_tab.state.set_scene("looks/Cold Snap")
        kinds = [r["kind"] for r in live_tab.state.running]
        assert sorted(kinds) == ["intensity", "scene"]

    def test_running_records_render_rows_with_buttons(self, live_tab):
        live_tab.state.toggle_group("Movers")
        live_tab.state.stage_intensity("intensity/Pulse")
        live_tab.state.set_scene("looks/Warm Wash")
        assert len(live_tab._pause_buttons) == 2
        assert len(live_tab._kill_buttons) == 2
        assert live_tab._active_playbacks_label.isHidden()
        for btn in live_tab._kill_buttons:
            assert btn.property("role") == "destructive"

    def test_the_newest_playback_is_on_top(self, live_tab):
        """User decision 2026-12-23. The buttons act on their own row."""
        live_tab.state.toggle_group("Movers")
        live_tab.state.stage_intensity("intensity/Pulse")
        live_tab.state.set_scene("looks/Warm Wash")
        assert [r["kind"] for r in live_tab.state.running] == [
            "intensity", "scene"]
        live_tab._kill_buttons[0].click()
        assert [r["kind"] for r in live_tab.state.running] == ["intensity"]

    def test_kill_removes_record_and_releases_its_groups(self, live_tab):
        live_tab.state.toggle_group("Movers")
        live_tab.state.stage_intensity("intensity/Pulse")
        live_tab._kill_buttons[0].click()
        assert live_tab.state.running == []
        assert live_tab.state.intensities == {}

    def test_kill_scene_record_clears_scene(self, live_tab):
        live_tab.state.toggle_group("Movers")
        live_tab.state.stage_intensity("intensity/Pulse")
        live_tab.state.set_scene("looks/Warm Wash")
        # Kill the scene row (index 1); the intensity keeps running.
        live_tab.state.kill_playback(1)
        assert live_tab.state.scene is None
        assert live_tab.state.intensities == {"Movers": "intensity/Pulse"}
        assert [r["kind"] for r in live_tab.state.running] == ["intensity"]

    def test_toggle_pause_flips_flag_and_row_shows_resume(self, live_tab):
        live_tab.state.toggle_group("Movers")
        live_tab.state.stage_intensity("intensity/Pulse")
        assert live_tab._pause_buttons[0].text() == "PAUSE"
        live_tab._pause_buttons[0].click()
        assert live_tab.state.running[0]["paused"] is True
        assert live_tab._pause_buttons[0].text() == "RESUME"
        live_tab._pause_buttons[0].click()
        assert live_tab.state.running[0]["paused"] is False
        assert live_tab._pause_buttons[0].text() == "PAUSE"

    def test_running_row_tag_names_the_groups(self, live_tab):
        from PyQt6.QtWidgets import QLabel
        live_tab.state.set_selection(["Movers", "Front Pars"])
        live_tab.state.stage_intensity("intensity/Pulse")
        record = live_tab.state.running[0]
        assert record["groups"] == ["Front Pars", "Movers"]
        row = live_tab._make_running_row(0, record)
        texts = " ".join(w.text() for w in row.findChildren(QLabel))
        assert "FRONT PARS + MOVERS" in texts.upper()
        row.deleteLater()


class TestQueue:
    def test_enqueue_appends_and_allows_repeats(self, live_tab):
        live_tab.state.enqueue("composite", "pulse_sweep", "Pulse Sweep")
        live_tab.state.enqueue("composite", "pulse_sweep", "Pulse Sweep")
        live_tab.state.enqueue("scene", "looks/Warm Wash", "Warm Wash")
        assert [r["key"] for r in live_tab.state.next_up] == [
            "pulse_sweep", "pulse_sweep", "looks/Warm Wash"]
        # Enqueueing never touches the live staged state.
        assert live_tab.state.intensities == {}
        assert live_tab.state.scene is None

    def test_fire_next_pops_head_and_applies_effect(self, live_tab):
        live_tab.state.toggle_group("Movers")
        live_tab.state.enqueue("composite", "pulse_sweep", "Pulse Sweep")
        live_tab.state.enqueue("scene", "looks/Warm Wash", "Warm Wash")
        live_tab.state.fire_next()
        # A composite applies its intensity + shape to the selection.
        assert live_tab.state.intensities == {"Movers": "intensity/Pulse"}
        assert live_tab.state.shapes == {"Movers": "circle"}
        assert {r["key"] for r in live_tab.state.running} == {
            "intensity/Pulse", "circle"}
        assert [r["key"] for r in live_tab.state.next_up] == \
            ["looks/Warm Wash"]
        live_tab.state.fire_next()
        assert live_tab.state.scene == "looks/Warm Wash"
        assert live_tab.state.next_up == []

    def test_fire_next_never_toggles_a_running_key_off(self, live_tab):
        live_tab.state.toggle_group("Movers")
        live_tab.state.stage_composite("pulse_sweep")
        live_tab.state.enqueue("composite", "pulse_sweep", "Pulse Sweep")
        live_tab.state.fire_next()
        # GO applies; firing the already-running composite keeps it.
        assert live_tab.state.intensities == {"Movers": "intensity/Pulse"}
        assert live_tab.state.shapes == {"Movers": "circle"}
        assert live_tab.state.next_up == []

    def test_fire_next_on_empty_queue_is_a_noop(self, live_tab):
        hits = []
        live_tab.state.state_changed.connect(lambda: hits.append(1))
        live_tab.state.fire_next()
        assert hits == []
        assert live_tab.state.intensities == {}

    def test_remove_queued_drops_by_index(self, live_tab):
        live_tab.state.enqueue("composite", "pulse_sweep", "Pulse Sweep")
        live_tab.state.enqueue("scene", "looks/Warm Wash", "Warm Wash")
        live_tab.state.remove_queued(0)
        assert [r["key"] for r in live_tab.state.next_up] == \
            ["looks/Warm Wash"]

    def test_queued_row_remove_button(self, live_tab):
        live_tab.state.enqueue("composite", "pulse_sweep", "Pulse Sweep")
        assert len(live_tab._queue_remove_buttons) == 1
        live_tab._queue_remove_buttons[0].click()
        assert live_tab.state.next_up == []

    def test_go_disabled_when_empty_enabled_when_not(self, live_tab):
        assert live_tab._go_btn.isEnabled() is False
        assert not live_tab._queue_empty_hint.isHidden()
        live_tab.state.enqueue("composite", "pulse_sweep", "Pulse Sweep")
        assert live_tab._go_btn.isEnabled() is True
        assert live_tab._queue_empty_hint.isHidden()

    def test_go_button_fires_next(self, live_tab):
        live_tab.state.toggle_group("Movers")
        live_tab.state.enqueue("composite", "pulse_sweep", "Pulse Sweep")
        live_tab._go_btn.click()
        assert live_tab.state.intensities == {"Movers": "intensity/Pulse"}
        assert live_tab.state.next_up == []
        assert live_tab._go_btn.isEnabled() is False

    def test_go_uses_cta_accent_role(self, live_tab):
        assert live_tab._go_btn.property("role") == "cta-accent"
        assert live_tab._queue_latch_btn.property("role") == "output-select"

    def test_latched_touch_enqueues_effect_without_firing(self, live_tab):
        live_tab.state.toggle_group("Movers")
        live_tab._queue_latch_btn.setChecked(True)
        cell = live_tab._effect_cells["pulse_sweep"]
        cell.clicked.emit("pulse_sweep")
        assert live_tab.state.next_up == [{
            "kind": "composite", "key": "pulse_sweep",
            "label": "Pulse Sweep"}]
        # The cell did NOT fire live: nothing staged, cell not active.
        assert live_tab.state.intensities == {}
        assert not cell.is_active()

    def test_latched_touch_enqueues_scene(self, live_tab, tmp_path):
        live_tab.set_scene_library(_scene_library(
            tmp_path, [("Warm Wash", "looks", "")]))
        live_tab._queue_latch_btn.setChecked(True)
        live_tab._scene_cells["looks/Warm Wash"].clicked.emit(
            "looks/Warm Wash")
        assert live_tab.state.next_up == [{
            "kind": "scene", "key": "looks/Warm Wash",
            "label": "Warm Wash"}]
        assert live_tab.state.scene is None

    def test_unlatched_touch_fires_live(self, live_tab):
        live_tab.state.toggle_group("Movers")
        assert live_tab._queue_latch_btn.isChecked() is False
        live_tab._effect_cells["pulse_sweep"].clicked.emit("pulse_sweep")
        assert live_tab.state.intensities == {"Movers": "intensity/Pulse"}
        assert live_tab.state.next_up == []

    def test_state_changed_emitted_by_queue_mutators(self, live_tab):
        live_tab.state.toggle_group("Movers")   # GO needs a selection
        hits = []
        live_tab.state.state_changed.connect(lambda: hits.append(1))
        live_tab.state.enqueue("composite", "pulse_sweep", "Pulse Sweep")
        live_tab.state.fire_next()
        live_tab.state.toggle_pause(0)
        live_tab.state.kill_playback(0)
        live_tab.state.enqueue("scene", "looks/Warm Wash", "Warm Wash")
        live_tab.state.remove_queued(0)
        assert len(hits) == 6


class TestSyncCluster:
    """The fade row's SMPTE surface (2026-07-22): inline timecode
    readout + ARM chip on the busk surface. Display + request only -
    the shell owns arming and reflects the actual state back."""

    def test_arm_chip_emits_the_request(self, live_tab):
        fired = []
        live_tab.chase_arm_requested.connect(fired.append)
        live_tab._arm_chase_btn.setChecked(True)
        assert fired == [True]
        live_tab._arm_chase_btn.setChecked(False)
        assert fired == [True, False]

    def test_set_chase_armed_reflects_without_echo(self, live_tab):
        fired = []
        live_tab.chase_arm_requested.connect(fired.append)
        live_tab.set_chase_armed(True)
        assert live_tab._arm_chase_btn.isChecked()
        assert live_tab._arm_chase_btn.text() == "CHASING"
        live_tab.set_chase_armed(False)
        assert live_tab._arm_chase_btn.text() == "ARM"
        assert fired == []          # shell pushes never re-emit

    def test_ltc_status_shows_inline_timecode(self, live_tab):
        live_tab.set_sync_status("ltc", "locked", "01:23:45:12")
        assert live_tab._sync_chip.text() == "SYNC LTC"
        assert live_tab._sync_tc_label.text() == "01:23:45:12"
        assert not live_tab._sync_tc_label.isHidden()
        live_tab.set_sync_status("ltc", "no_signal")
        assert live_tab._sync_chip.text() == "SYNC LTC · NO SIG"
        assert live_tab._sync_tc_label.text() == "--:--:--:--"
        live_tab.set_sync_status("int")
        assert live_tab._sync_chip.text() == "SYNC INT"
        assert live_tab._sync_tc_label.isHidden()

    def test_device_combo_enumerates_on_activation(self, live_tab,
                                                   monkeypatch):
        """The sync input moved here from the Structure rail
        (2026-07-22): a venue concern, picked on the busk surface."""
        from audio.device_manager import AudioDevice, DeviceManager
        devices = [AudioDevice(index=3, name="Line In (HD Audio)",
                               max_output_channels=0,
                               max_input_channels=2,
                               default_sample_rate=44100.0,
                               host_api="Windows WASAPI",
                               host_api_index=1,
                               display_name="Line In")]
        monkeypatch.setattr(DeviceManager, "enumerate_input_devices",
                            lambda self, **kw: devices)
        live_tab.on_tab_activated()
        combo = live_tab._sync_device_combo
        assert [combo.itemText(i) for i in range(combo.count())] == \
            ["Default input", "Line In"]
        combo.setCurrentIndex(1)
        assert live_tab.config.setlist.sync_device == \
            "Line In (HD Audio)"

    def test_persisted_device_shows_before_enumeration(self, live_tab):
        """The project's saved device reads correctly even when the
        interface is not attached / never enumerated."""
        live_tab.config.setlist.sync_device = "USB Reader (Venue)"
        live_tab._select_persisted_sync_device()
        combo = live_tab._sync_device_combo
        assert combo.currentData() == "USB Reader (Venue)"


class TestRoles:
    def test_actions_use_theme_roles(self, live_tab):
        # DBO is destructive-outline: quiet outline idle, filled red
        # when latched - the plain destructive fill reads identical
        # checked and unchecked.
        assert live_tab._dbo_btn.property("role") == "destructive-outline"
        assert live_tab._strobe_btn.property("role") == "output-select"
        assert live_tab._release_all_btn.property("role") == "cta-outline"
        assert live_tab._active_playbacks_label.property("role") == "hint-box"

    def test_theme_defines_used_roles(self):
        from gui.theme_tokens import render_theme
        qss = render_theme("dark")
        assert 'QPushButton[role="destructive"]' in qss
        assert 'QPushButton[role="output-select"]' in qss
        assert 'QPushButton[role="cta-outline"]' in qss
        assert 'QLabel[role="hint-box"]' in qss
        # The Live tab's feedback states + status chips.
        assert 'QPushButton[role="destructive-outline"]:checked' in qss
        assert 'QPushButton[role="output-select"]:pressed' in qss
        assert 'QLabel#OutputReadout' in qss


class _StubStatusArbiter:
    """Minimal OutputArbiter.status() stand-in for the OUT chip."""

    def __init__(self, running=True, frames=0, mapping=None):
        self.running = running
        self.frames = frames
        self.mapping = {1: 0} if mapping is None else mapping

    def status(self):
        return {"running": self.running, "frames_sent": self.frames,
                "universe_mapping": dict(self.mapping),
                "targets": {uid: "2.0.0.1" if uid == 1
                            else "255.255.255.255" for uid in self.mapping}}


class TestOutputIndicators:
    def test_chips_exist_in_the_fade_row(self, live_tab):
        assert live_tab._out_chip.objectName() == "OutputReadout"
        assert live_tab._sync_chip.objectName() == "OutputReadout"

    def test_default_is_off_and_sync_int(self, live_tab):
        # No arbiter wired: nothing streams, and the chip says so.
        assert live_tab._out_chip.text() == "OUT OFF"
        assert live_tab._out_chip.property("state") == "off"
        # The only clock today is the internal TAP reference (external
        # sync arrives with the sync work: LTC/SMPTE v1.4, rest v1.8).
        assert live_tab._sync_chip.text() == "SYNC INT"
        assert live_tab._sync_chip.property("state") == "on"

    def test_streaming_lights_the_chip(self, live_tab):
        from config.models import Universe
        # Explicit ArtNet universes: an empty output dict reads as the
        # Universes tab's E1.31 default and would earn the * marker.
        live_tab.config.universes = {
            1: Universe(id=1, name="U1", output={"plugin": "ArtNet"}),
            2: Universe(id=2, name="U2", output={"plugin": "ArtNet"}),
        }
        arbiter = _StubStatusArbiter(frames=10, mapping={1: 0, 2: 1})
        live_tab.set_status_arbiter(arbiter)
        arbiter.frames = 11
        live_tab._refresh_output_status()
        assert live_tab._out_chip.text() == "● ARTNET · 2U"
        assert live_tab._out_chip.property("state") == "on"
        assert live_tab._out_chip.toolTip().splitlines() == [
            "U1 -> 2.0.0.1, ArtNet universe 0",
            "U2 -> whole network, ArtNet universe 1"]

    def test_stalled_loop_hollows_the_dot(self, live_tab):
        arbiter = _StubStatusArbiter(frames=10)
        live_tab.set_status_arbiter(arbiter)
        live_tab._refresh_output_status()   # counter frozen since wiring
        assert live_tab._out_chip.text().startswith("○")

    def test_non_artnet_universes_get_the_marker(self, live_tab):
        from config.models import Universe
        live_tab.config.universes = {
            1: Universe(id=1, name="U1", output={"plugin": "ArtNet"}),
            2: Universe(id=2, name="U2", output={"plugin": "E1.31"}),
        }
        arbiter = _StubStatusArbiter(frames=1, mapping={1: 0, 2: 1})
        live_tab.set_status_arbiter(arbiter)
        assert live_tab._out_chip.text().endswith("*")
        tip = live_tab._out_chip.toolTip()
        assert "configured E1.31" in tip
        assert "ArtNet-only" in tip

    def test_stopped_arbiter_reads_off(self, live_tab):
        arbiter = _StubStatusArbiter(running=False)
        live_tab.set_status_arbiter(arbiter)
        assert live_tab._out_chip.text() == "OUT OFF"
        assert live_tab._out_chip.property("state") == "off"

    def test_clearing_the_arbiter_reads_off(self, live_tab):
        live_tab.set_status_arbiter(_StubStatusArbiter(frames=5))
        live_tab.set_status_arbiter(None)
        assert live_tab._out_chip.text() == "OUT OFF"


class TestSyncChipSources:
    """set_sync_status: the shell pushes the LTC chase state onto the
    SYNC chip (docs/ltc-plan.md phase 3)."""

    def test_ltc_states_and_back_to_internal(self, live_tab):
        chip = live_tab._sync_chip
        live_tab.set_sync_status("ltc", "locked", "00:10:00:00")
        assert chip.text() == "SYNC LTC"
        assert chip.property("state") == "on"
        assert "00:10:00:00" in chip.toolTip()
        live_tab.set_sync_status("ltc", "freewheel", "00:10:01:00")
        assert chip.text() == "SYNC LTC · FW"
        assert chip.property("state") == "off"
        live_tab.set_sync_status("ltc", "no_signal")
        assert chip.text() == "SYNC LTC · NO SIG"
        assert chip.property("state") == "off"
        live_tab.set_sync_status("int")
        assert chip.text() == "SYNC INT"
        assert chip.property("state") == "on"


class FakeShowTransport:
    """Duck-typed stand-in for ShowsTab.live_transport()."""

    def __init__(self, songs=None):
        self._songs = songs if songs is not None else [
            ("Alpha", "01 · Alpha"), ("Zebra", "02 · Zebra")]
        self._current = self._songs[0][0] if self._songs else ""
        self._playing = False
        self._position = 42.0
        self._duration = 185.0
        self.calls = []

    def songs(self):
        return list(self._songs)

    def current(self):
        return self._current

    def select(self, name):
        self.calls.append(("select", name))
        self._current = name

    def is_playing(self):
        return self._playing

    def play(self):
        self.calls.append(("play",))
        self._playing = True

    def stop(self):
        self.calls.append(("stop",))
        self._playing = False

    def position(self):
        return self._position

    def duration(self):
        return self._duration


class TestShowTransportStrip:
    """The Live tab's show strip (2026-07-16): the busk surface can
    start/stop the show it busks over and see what plays where. All
    display truth is polled from the injected transport."""

    def test_no_transport_reads_disabled(self, live_tab):
        live_tab.set_show_transport(None)
        assert not live_tab._show_combo.isEnabled()
        assert not live_tab._show_play_btn.isEnabled()
        assert live_tab._show_time.text() == "--:-- / --:--"

    def test_transport_populates_songs_and_time(self, live_tab):
        transport = FakeShowTransport()
        live_tab.set_show_transport(transport)
        combo = live_tab._show_combo
        assert [combo.itemData(i) for i in range(combo.count())] == \
            ["Alpha", "Zebra"]
        assert combo.currentData() == "Alpha"     # follows the Shows tab
        assert live_tab._show_time.text() == "00:42 / 03:05"
        assert live_tab._show_play_btn.text() == "PLAY"
        assert not live_tab._show_play_btn.isChecked()

    def test_play_selects_then_plays_and_reflects(self, live_tab):
        transport = FakeShowTransport()
        live_tab.set_show_transport(transport)
        index = live_tab._show_combo.findData("Zebra")
        live_tab._show_combo.setCurrentIndex(index)
        live_tab._on_show_play_clicked()
        assert ("select", "Zebra") in transport.calls
        assert ("play",) in transport.calls
        assert live_tab._show_play_btn.text() == "STOP"
        assert live_tab._show_play_btn.isChecked()

    def test_stop_goes_through_the_transport(self, live_tab):
        transport = FakeShowTransport()
        transport._playing = True
        live_tab.set_show_transport(transport)
        live_tab._on_show_play_clicked()
        assert transport.calls[-1] == ("stop",)
        assert live_tab._show_play_btn.text() == "PLAY"

    def test_combo_activation_selects_song(self, live_tab):
        transport = FakeShowTransport()
        live_tab.set_show_transport(transport)
        index = live_tab._show_combo.findData("Zebra")
        live_tab._on_show_song_activated(index)
        assert ("select", "Zebra") in transport.calls

    def test_poll_follows_the_shows_tab(self, live_tab):
        """A song loaded IN the Shows tab shows up here on the next
        glance tick without touching the combo."""
        transport = FakeShowTransport()
        live_tab.set_show_transport(transport)
        transport._current = "Zebra"
        transport._playing = True
        live_tab._refresh_show_transport()
        assert live_tab._show_combo.currentData() == "Zebra"
        assert live_tab._show_play_btn.text() == "STOP"


class TestTeardownHygiene:
    """Pins the 2026-08-08 CI crash: xdist workers gw1/gw2 died with a
    native access violation inside ThemeManager.apply -> setStyleSheet,
    reached from this file's `live_tab` fixture.

    Root cause was NOT LiveTab. Every heavy UI fixture in the suite tore
    down with `w.deleteLater(); qapp.processEvents()`, and processEvents()
    does not deliver DeferredDelete at this nesting level, so the trees
    were never freed. They piled up for the whole worker, and because
    ThemeManager.apply re-polishes app.allWidgets() on every call, a later
    apply eventually walked the pile and crashed. LiveTab is the heaviest
    tab (251 widgets), so it died first.
    """

    def test_deleted_later_widget_is_really_gone_after_the_flush(self, qapp):
        from PyQt6.QtWidgets import QWidget
        from PyQt6 import sip
        from tests.conftest import flush_deferred_deletes

        widget = QWidget()
        widget.deleteLater()
        flush_deferred_deletes()
        assert sip.isdeleted(widget), (
            "flush_deferred_deletes() did not free a deleteLater()'d widget; "
            "the suite-wide leak that crashed CI is back"
        )

    def test_live_tab_cycles_do_not_accumulate_widgets(self, qapp,
                                                       three_group_config):
        """The real invariant: building and tearing down LiveTab
        repeatedly must not grow QApplication.allWidgets(). Before the
        fix this grew by 251 per cycle and never came back down."""
        from gui.tabs.live_tab import LiveTab
        from tests.conftest import flush_deferred_deletes

        flush_deferred_deletes()
        baseline = len(qapp.allWidgets())

        for _ in range(3):
            tab = LiveTab(three_group_config, parent=None)
            tab.deleteLater()
            flush_deferred_deletes()

        grew_by = len(qapp.allWidgets()) - baseline
        assert grew_by < 251, (
            f"LiveTab widget trees are accumulating ({grew_by} widgets left "
            f"after 3 build/teardown cycles); one whole tab is 251"
        )


class TestPositionPoolTracksMarks:
    """The pre-show rig check (user call 2026-08-08): drop a mark on the
    Stage tab, come to LIVE, aim the movers at it.

    The POSITION pool used to refresh ONLY on project load, so a mark
    added during a session was invisible here until a reload."""

    def test_a_mark_added_after_load_appears_on_activation(self, live_tab,
                                                           three_group_config):
        from config.models import Spot
        before = set(live_tab._position_cells)
        three_group_config.spots["Checkpoint"] = Spot(
            name="Checkpoint", x=1.0, y=2.0, z=0.0)
        live_tab.on_tab_activated()
        after = set(live_tab._position_cells)
        assert "mark:Checkpoint" in after
        assert "mark:Checkpoint" not in before

    def test_a_removed_mark_disappears_on_activation(self, live_tab,
                                                     three_group_config):
        from config.models import Spot
        three_group_config.spots["Gone"] = Spot(name="Gone", x=0.0, y=0.0,
                                                z=0.0)
        live_tab.on_tab_activated()
        assert "mark:Gone" in set(live_tab._position_cells)
        del three_group_config.spots["Gone"]
        live_tab.on_tab_activated()
        assert "mark:Gone" not in set(live_tab._position_cells)

    def test_a_moved_or_raised_mark_is_read_again(self, live_tab,
                                                  three_group_config):
        """The cell names the place, and the one that is on stays lit."""
        from config.models import Spot
        mark = three_group_config.spots["M"] = Spot("M", x=1.0, y=2.0)
        live_tab.on_tab_activated()
        live_tab.state.set_selection(["Movers"])
        live_tab.state.stage_position("mark:M", "M")
        assert live_tab._position_cells["mark:M"].is_active()
        mark.x, mark.z = 3.0, 1.6
        live_tab.on_tab_activated()
        cell = live_tab._position_cells["mark:M"]
        assert "3.0 / 2.0 / 1.6 m" in cell.toolTip()
        assert cell.is_active()
        mark.z = 1.65       # as the plan shows it
        live_tab.on_tab_activated()
        assert "3.0 / 2.0 / 1.65 m" in \
            live_tab._position_cells["mark:M"].toolTip()

    def test_activation_without_changes_is_cheap(self, live_tab):
        """The fingerprint guard must short-circuit, or every tab switch
        rebuilds the whole pool."""
        live_tab.on_tab_activated()
        rebuilt = []
        live_tab._populate_position_pool = lambda: rebuilt.append(1)
        live_tab.on_tab_activated()
        assert rebuilt == []
