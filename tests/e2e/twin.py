"""The same edits in two real windows, one with the classic calculation and
one with the prepared table, or with that one in the output process: after
every edit both must send the same light, and at once. Edits are chosen by a random generator and made the way
a user makes them (mouse, dialogs, the handlers behind the buttons)."""
from __future__ import annotations

import random
import time
import traceback
from dataclasses import replace
from types import SimpleNamespace

from PyQt6.QtCore import QPoint
from PyQt6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QDoubleSpinBox, QSlider,
    QSpinBox)

from audio.realtime_spectral import LiveFeatureFrame
from config.models import (
    PauseLook, Riff, RiffColourBlock, RiffDimmerBlock, RiffMovementBlock,
    SavedLook, Scene, Setlist, SetlistEntry, SongTrigger, Spot,
    StageElement, StageLayer)
from demos.generate_large_rig import build_large_show
from scripts.frame_referee_cases import CONTENT
from tests.e2e.conftest import TAB_FIXTURES, TAB_SHOWS, TAB_STAGE, goto_tab
from tests.e2e.test_output_follows_rig import fake_audio_input, start_auto
from tests.e2e.test_timeline_editing import at, drag
from utils.artnet.arbiter import OutputArbiter
from utils.dmx_conflicts import lint_dmx_addresses
from utils.timecode import FPS_25

TAB_LIVE = 6
SUBLANES = ("dimmer", "colour", "movement", "special")
FRAME = 1 / 44


class Library:
    """Riffs and scenes, without files."""

    def __init__(self):
        half = {"start_beat": 0.0, "end_beat": 4.0}
        rest = {"start_beat": 3.0, "end_beat": 8.0}
        self.riffs = {f"test/{r.name}": r for r in (
            Riff("Pulse", "test", length_beats=8.0, dimmer_blocks=[
                RiffDimmerBlock(**half, effect_type="pulse"),
                RiffDimmerBlock(**rest, effect_type="wave")]),
            Riff("Colours", "test", length_beats=8.0, colour_blocks=[
                RiffColourBlock(**half, red=255.0),
                RiffColourBlock(**rest, blue=200.0, look="wave")]),
            Riff("Heads", "test", length_beats=8.0, movement_blocks=[
                RiffMovementBlock(**half, effect_type="circle")]))}

    def get_riff(self, key):
        return self.riffs.get(key)


class Twin:
    """One window. ``step(number)`` makes the edit of that number, ``sent``
    are the packets since."""

    def __init__(self, window, modals, engine, monkeypatch, universes=3,
                 seed=1, only=None,
                 overlaps=False):
        if engine == "process":     # the table, in the output process
            from utils.artnet import output_remote
            monkeypatch.setenv("LM_OUTPUT_PROCESS", "1")
            monkeypatch.setattr(output_remote.RemoteOutputArbiter,
                                "OPTIONS", {"by_hand": True})
            monkeypatch.setattr(output_remote, "SILENT_S", float("inf"))
            engine = "table"
        else:
            monkeypatch.delenv("LM_OUTPUT_PROCESS", raising=False)
        monkeypatch.setenv("LM_LIGHT_ENGINE", engine)
        self.window, self.modals = window, modals
        self.rng = random.Random(seed)
        self.now, self.position = 5000.0, 9.0
        self.packets = {}
        self.only, self.overlaps = only, overlaps
        self.library = Library()

        def sender(target_ip="255.255.255.255", target_port=6454):
            def send(universe, data, force=False):
                self.packets[(target_ip, universe)] = bytes(data)
                return True
            return SimpleNamespace(send_dmx=send, close=lambda: None)
        monkeypatch.setattr("utils.artnet.arbiter.ArtNetSender", sender)
        # Frames are made by hand, at times both windows agree on.
        monkeypatch.setattr(OutputArbiter, "_loop",
                            lambda self, stop: stop.wait())
        self.open(universes)
        self.tab = window.shows_tab
        monkeypatch.setattr(self.tab, "_get_current_position",
                            lambda: self.position)
        monkeypatch.setattr(self.tab.playback_timer, "start",
                            lambda *a: None)
        self.tab.artnet_enabled = True
        window.live_tab._sync_timer = None
        goto_tab(window, TAB_SHOWS)

    # -- the project ---------------------------------------------------------

    def open(self, universes, bars=16):
        config = build_large_show(universes, bars=bars, songs=2)
        for number, group in enumerate(config.groups.values()):
            if number % 3 == 0:
                group.fixtures[0].groups.append("Mixed")
        from config.models import FixtureGroup
        config.groups["Mixed"] = FixtureGroup("Mixed", [
            f for f in config.fixtures if "Mixed" in f.groups])
        for name, x in (("Singer", 1.0), ("Drums", -3.0)):
            config.spots[name] = Spot(name, x, -2.0, 1.5)
        config.stage_elements.append(StageElement(
            "drum-riser", x=2.0, y=3.0, element_id="riser"))
        for name, content in CONTENT.items():
            config.look_pool[name] = SavedLook(**content)
        for song in config.songs.values():
            song.palette = {"primary": [255, 0, 0], "accent": [0, 80, 255]}
            for lane in song.timeline_data.lanes[::2]:
                for block in lane.light_blocks:
                    block.colour_blocks[0].palette_role = "primary"
                    block.colour_blocks[0].second_role = "accent"
        for lane in config.songs["Large"].timeline_data.lanes[:3]:
            for block in lane.light_blocks:
                for movement in block.movement_blocks:
                    movement.target_plane_name = None
                    movement.target_spot_name = "Singer"
        self.window.config = config
        self.window._rebind_tabs_to_config()
        QApplication.processEvents()

    @property
    def config(self):
        return self.window.config

    @property
    def arbiter(self):
        return self.window.output_arbiter()

    # -- frames --------------------------------------------------------------

    def frames(self, count=2):
        """What each address holds after each of the next frames."""
        found = []
        for _ in range(count):
            self.now += FRAME
            if self.tab.is_playing:
                self.position += FRAME
                if self.position > 30:
                    self.position = 1.0
                self.tab.playhead_position = self.position
            self.packets = {}
            if self.arbiter.running:
                self.arbiter.tick_once(self.now)
                if self.arbiter._engine is not None:
                    end = time.perf_counter() + 0.002
                    self.arbiter._engine.prepare(
                        lambda: time.perf_counter() > end)
            found.append(dict(self.packets))
        return found

    # -- edits ---------------------------------------------------------------

    def actions(self):
        return {name[3:]: getattr(self, name) for name in dir(type(self))
                if name.startswith("do_")}

    def step(self):
        # What starts everything over comes less often.
        names = [n for n in sorted(self.actions()) for _ in range(
            1 if n in ("other_project", "other_song", "delete_group",
                       "stay_paused") else 4)]
        name = self.rng.choice(self.only or names)
        # An action draws as much as it likes without moving the next ones.
        choices = random.Random(self.rng.random())
        self.choose = choices
        try:
            said = self.actions()[name]()
        except Exception:
            said = traceback.format_exc()
        for _ in range(3):
            QApplication.processEvents()
        return f"{name}: {said}"

    def _lane(self, blocks=False):
        lanes = [w for w in self.tab.lane_widgets
                 if w.light_block_widgets or not blocks]
        # Mostly one that does something now.
        return self.choose.choice(lanes) if lanes else None

    def _effect(self):
        goto_tab(self.window, TAB_SHOWS)
        lane = self._lane(blocks=True)
        if lane is None:
            return None
        here = [w for w in lane.light_block_widgets if
                w.block.start_time <= self.position < w.block.end_time]
        return self.choose.choice(here or lane.light_block_widgets)

    def _part(self, effect):
        found = [(s, b) for s in SUBLANES
                 for b in getattr(effect.block, f"{s}_blocks")]
        return self.choose.choice(found) if found else (None, None)

    def do_drag_effect(self):
        effect = self._effect()
        drag(effect, QPoint(effect.width() // 2, 4),
             self.choose.choice((-60, -21, 18, 40)))
        return effect.block.start_time

    def do_trim_effect(self):
        effect = self._effect()
        left = self.choose.random() < 0.5
        drag(effect, QPoint(2 if left else effect.width() - 2, 4),
             self.choose.choice((-30, 30)))
        return effect.block.start_time, effect.block.end_time

    def do_drag_part(self):
        effect = self._effect()
        kind, block = self._part(effect)
        if block is None:
            return
        where = self.choose.choice(("start", "end", "middle"))
        time = {"start": block.start_time, "end": block.end_time,
                "middle": (block.start_time + block.end_time) / 2}[where]
        drag(effect, at(effect, kind, time), self.choose.choice((-40, 25, 60)))
        return kind, where, block.start_time, block.end_time

    def do_draw_part(self):
        effect = self._effect()
        kind = self.choose.choice(SUBLANES)
        getattr(effect.block, f"{kind}_blocks")
        time = effect.block.start_time + self.choose.random() * 4
        drag(effect, at(effect, kind, time), 50)
        return kind, len(getattr(effect.block, f"{kind}_blocks"))

    def do_edit_part(self):
        effect = self._effect()
        kind, block = self._part(effect)
        if block is None:
            return
        changed = []

        def twiddle(dialog):
            widgets = [w for w in dialog.findChildren((
                QComboBox, QSpinBox, QDoubleSpinBox, QSlider, QCheckBox))
                if w.isEnabled() and w.objectName() != "qt_spinbox_lineedit"]
            for _ in range(self.choose.randint(1, 4)):
                widget = self.choose.choice(widgets)
                self._change(widget)
                changed.append(type(widget).__name__)
            dialog.ok_button.click()
            return dialog.result()
        for name in ("Dimmer", "Colour", "Movement", "Special"):
            self.modals.dialogs.on(f"{name}BlockDialog", twiddle)
        effect.open_sublane_dialog(kind, block)
        return kind, changed

    def _change(self, widget):
        if isinstance(widget, QComboBox):
            if widget.count():
                widget.setCurrentIndex(self.choose.randrange(widget.count()))
        elif isinstance(widget, QCheckBox):
            widget.click()
        else:
            share = self.choose.random()
            low, high = widget.minimum(), widget.maximum()
            value = low + share * (high - low)
            widget.setValue(value if isinstance(widget, QDoubleSpinBox)
                            else round(value))

    def do_look(self):
        """A look, text or picture in the fields the dialog writes."""
        from utils.sublane_edit import apply_fields
        effect = self._effect()
        blocks = effect.block.colour_blocks
        if not blocks:
            return
        block = self.choose.choice(blocks)
        content = self.choose.choice([
            {"look": n} for n in ("wave", "roll", "checker", "rain", "")]
            + list(CONTENT.values()))
        apply_fields(block, {"look_text": "", "look_picture": "", **content})
        return content["look"]

    #: What an old or hand written project may hold. Not a speed of 0: the
    #: old code drops the whole song then, the table does not.
    ODD = {"effect_type": ("", "nonsense", "static"),
           "effect_speed": ("", "abc", "16"),
           "intensity": (0, -5.0, 300.0), "look": ("nonsense",),
           "color_mode": ("", "nonsense"), "gobo_index": (-1, 99),
           "red": (0,), "strobe_speed": (-1.0, 99.0),
           "pan_amplitude": (0.0, -40.0, 900.0), "tilt": (-20.0, 400.0),
           "lissajous_ratio": ("", "x", "3:2"),
           "target_spot_name": ("Nobody",), "target_plane_name": ("",),
           "fade_in": (-1.0, 99.0), "fade_out": (99.0,)}

    def do_odd_value(self):
        from utils.sublane_edit import apply_fields
        effect = self._effect()
        kind, block = self._part(effect)
        names = [n for n in self.ODD if hasattr(block, n)]
        if block is None:
            return
        if self.choose.random() < 0.15:
            apply_fields(block, {"end_time": block.start_time})
            return kind, "no length"
        name = self.choose.choice(names)
        value = self.choose.choice(self.ODD[name])
        apply_fields(block, {name: value})
        return kind, name, value

    def do_crossfade(self):
        effect = self._effect()
        for kind in SUBLANES:
            for block in getattr(effect.block, f"{kind}_blocks"):
                targets = effect.crossfade_targets(kind, block)
                if targets:
                    on = self.choose.random() < 0.5
                    return kind, on, effect.set_crossfade(targets, on)

    def do_delete_part(self):
        effect = self._effect()
        kind, block = self._part(effect)
        if block is not None:
            effect._delete_sublane_block(kind, block)
        return kind

    def do_delete_effect(self):
        effect = self._effect()
        effect.lane_widget.remove_light_block_widget(effect)

    def do_paste(self):
        effect = self._effect()
        effect.copy_effect()
        self._lane().paste_effect_at_time(self.position - 1.0)

    def do_add_effect(self):
        goto_tab(self.window, TAB_SHOWS)
        lane = self._lane()
        lane.timeline_widget.playhead_position = self.position
        lane.add_block_button.click()

    def do_riff(self):
        goto_tab(self.window, TAB_SHOWS)
        lane = self._lane()
        lane.riff_library = self.library
        self.modals.messages._violations = []
        key = self.choose.choice(sorted(self.library.riffs))
        lane.on_riff_dropped(key, self.position - 0.5)
        return key

    def do_targets(self):
        goto_tab(self.window, TAB_SHOWS)
        names = list(self.config.groups)
        chosen = self.choose.sample(names, min(len(names),
                                               self.choose.randint(1, 3)))
        chosen = [f"{n}:{self.choose.randint(0, 3)}"
                  if self.choose.random() < 0.3 else n for n in chosen]
        self._lane().on_targets_changed(chosen)
        return chosen

    def do_mute_solo(self):
        goto_tab(self.window, TAB_SHOWS)
        lane = self._lane()
        button = self.choose.choice((lane.mute_button, lane.solo_button))
        button.click()
        if self.choose.random() < 0.7:
            for frame in self.frames(1):
                self.between.append(frame)
            button.click()

    def do_add_lane(self):
        goto_tab(self.window, TAB_SHOWS)
        self.tab.add_lane_btn.click()

    def do_remove_lane(self):
        goto_tab(self.window, TAB_SHOWS)
        if len(self.tab.lane_widgets) > 5:
            self.tab._on_lane_remove_requested(self._lane())

    def do_undo(self):
        for _ in range(self.choose.randint(1, 3)):
            self.window.undo_action.trigger()
        return self.window.undo_stack.index()

    def do_redo(self):
        self.window.redo_action.trigger()
        return self.window.undo_stack.index()

    def do_palette(self):
        song = self.tab._loaded_song
        song.palette["primary"] = [self.choose.randrange(256)
                                   for _ in range(3)]
        return song.apply_palette()

    def do_tempo(self):
        part = self.choose.choice(self.tab._loaded_song.parts)
        part.bpm = self.choose.choice((90.0, 120.0, 131.5))
        part.transition = self.choose.choice(("instant", "gradual"))
        self.tab.sync_from_config()
        return part.bpm

    # -- stage ---------------------------------------------------------------

    def do_move_mark(self):
        goto_tab(self.window, TAB_STAGE)
        view = self.window.stage_tab.stage_view
        name = self.choose.choice(sorted(view.spots) or [None])
        if name is None:
            return
        view.spots[name].setPos(*view.meters_to_pixels(
            self.choose.uniform(-6, 6), self.choose.uniform(-4, 4)))
        view.save_positions_to_config()
        return name

    def do_mark_height(self):
        view = self.window.stage_tab.stage_view
        name = self.choose.choice(sorted(view.spots) or [None])
        if name is None:
            return
        goto_tab(self.window, TAB_STAGE)
        view.set_mark_heights([name], self.choose.choice((0.0, 1.7, 3.0)))
        return name

    def do_mark_names(self):
        goto_tab(self.window, TAB_STAGE)
        view = self.window.stage_tab.stage_view
        names = sorted(self.config.spots)
        if len(names) < 2 or self.choose.random() < 0.3:
            view.add_spot(1.0, 1.0, 2.0)
        elif self.choose.random() < 0.8:
            view.rename_spot(self.choose.choice(names),
                             f"New {self.choose.randrange(1000)}")
        else:
            view.remove_spot(self.choose.choice(names))
        return sorted(self.config.spots)

    def do_move_lamp(self):
        goto_tab(self.window, TAB_STAGE)
        view = self.window.stage_tab.stage_view
        items = [i for i in view.fixtures.values()]
        for item in self.choose.sample(items, min(3, len(items))):
            item.setPos(*view.meters_to_pixels(
                self.choose.uniform(-15, 15), self.choose.uniform(-9, 9)))
        view.save_positions_to_config()

    def do_turn_lamp(self):
        goto_tab(self.window, TAB_STAGE)
        tab = self.window.stage_tab
        items = list(tab.stage_view.fixtures.values())
        values = {"mounting": "standing", "yaw": self.choose.uniform(-90, 90),
                  "pitch": -90.0, "roll": 0.0,
                  "z_height": self.choose.uniform(0, 9),
                  "apply_to_group": self.choose.random() < 0.5}
        if self.choose.random() < 0.5:
            values["invert_pan"] = self.choose.random() < 0.5
        tab._apply_orientation_to_fixtures(
            self.choose.sample(items, 2), values)
        if "invert_pan" in values:
            self.frames(2)      # one frame late: it needs a new table
        return values

    def do_layer(self):
        """Lamps on a truss, and the truss at another height."""
        goto_tab(self.window, TAB_STAGE)
        view = self.window.stage_tab.stage_view
        if not self.config.stage_layers:
            self.config.stage_layers.append(StageLayer("Truss", 4.0))
        for item in view.fixtures.values():
            item.setSelected(self.choose.random() < 0.1)
        view.assign_selected_to_layer("Truss")
        height = self.choose.uniform(1, 8)
        if self.choose.random() < 0.7:
            view.set_truss_height(SimpleNamespace(layer="Truss"), height)
        return height

    def do_layer_column(self):
        """The same from the table of the Fixtures tab."""
        goto_tab(self.window, TAB_FIXTURES)
        tab, layers = self.window.fixtures_tab, self.config.stage_layers
        if len(layers) < 2:
            layers.append(StageLayer(
                f"Floor {len(layers)}", self.choose.uniform(0, 3)))
        rows = [row for row in range(tab.table.rowCount())
                if self.choose.random() < 0.2]
        tab._select_rows(rows)
        name = self.choose.choice(["", *(layer.name for layer in layers)])
        tab._assign_selected_to_layer(name)
        return rows, name

    def do_stage_size(self):
        goto_tab(self.window, TAB_STAGE)
        tab = self.window.stage_tab
        tab.stage_width.setValue(self.choose.randint(20, 45))
        tab._update_stage()

    # -- rig -----------------------------------------------------------------

    def _pick_lamp(self):
        goto_tab(self.window, TAB_FIXTURES)
        tab = self.window.fixtures_tab
        tab.update_from_config(force=True)
        row = self.choose.randrange(len(self.config.fixtures))
        tab.table.selectRow(row)
        return tab, self.config.fixtures[row]

    def _apart(self, tab, lamp, before):
        """Lamps on the same channels are another matter: which of them wins
        there is not the same in both."""
        if not self.overlaps:
            tab._untangle_addresses()
            if lint_dmx_addresses(self.config.fixtures).conflicts:
                lamp.universe, lamp.address, lamp.current_mode = before
        tab._notify_main_window()

    def do_patch(self):
        tab, lamp = self._pick_lamp()
        before = lamp.universe, lamp.address, lamp.current_mode
        tab._on_inspector_address(self.choose.randint(1, 480))
        if self.choose.random() < 0.4:
            tab._on_inspector_universe(self.choose.choice(
                list(self.config.universes)))
        self._apart(tab, lamp, before)
        return lamp.name, lamp.universe, lamp.address

    def do_same_address(self):
        """Two lamps of a kind share one address, as many rigs do. Heads that
        do need not look the same: the old code takes the pose of the yoke
        from one of them, also when a lane drives only the other."""
        if not self.overlaps:
            return
        tab, lamp = self._pick_lamp()
        others = [f for f in self.config.fixtures if f is not lamp
                  and f.model == lamp.model
                  and f.current_mode == lamp.current_mode]
        if others:
            other = self.choose.choice(others)
            lamp.universe, lamp.address = other.universe, other.address
            tab.update_from_config(force=True)
            tab._notify_main_window()
            return lamp.name, other.name

    def do_mode(self):
        tab, lamp = self._pick_lamp()
        before = lamp.universe, lamp.address, lamp.current_mode
        tab._on_inspector_mode(self.choose.randrange(
            max(1, len(lamp.available_modes))))
        self._apart(tab, lamp, before)
        return lamp.current_mode

    def do_patch_several(self):
        """Another universe or mode for some lamps at once."""
        tab, lamp = self._pick_lamp()
        rows = [row for row, other in enumerate(self.config.fixtures)
                if other is lamp or self.choose.random() < 0.4]
        tab._select_rows(rows)
        if self.choose.random() < 0.5:
            tab.insp_universe.setValue(self.choose.choice(
                list(self.config.universes)))
        elif tab.insp_mode.count():
            tab.insp_mode.setCurrentIndex(
                self.choose.randrange(tab.insp_mode.count()))
        if not self.overlaps:
            assert not lint_dmx_addresses(self.config.fixtures).conflicts
        return [(f.name, f.universe, f.address, f.current_mode)
                for f in (self.config.fixtures[row] for row in rows)]

    def do_rename_lamp(self):
        tab, lamp = self._pick_lamp()
        tab._on_inspector_name(f"Lamp {self.choose.randrange(10 ** 6)}")
        tab._notify_main_window()

    def do_remove_lamp(self):
        tab, lamp = self._pick_lamp()
        tab.delete_fixtures([lamp])
        return lamp.name

    def do_membership(self):
        tab, lamp = self._pick_lamp()
        name = self.choose.choice(list(self.config.groups))
        if self.choose.random() < 0.5:
            tab._on_inspector_group(name)
        else:
            tab._assign_selected_to_group(name)
        return lamp.name, lamp.groups

    def do_delete_group(self):
        goto_tab(self.window, TAB_FIXTURES)
        if len(self.config.groups) > 5:
            name = self.choose.choice(list(self.config.groups))
            self.window.fixtures_tab._delete_group(name)
            return name

    def do_group_order(self):
        goto_tab(self.window, TAB_FIXTURES)
        name = self.choose.choice(list(self.config.groups))
        self.window.fixtures_tab._set_group_order_mode(
            name, self.choose.random() < 0.7)
        return name

    def do_matrix(self):
        goto_tab(self.window, TAB_FIXTURES)
        name = self.choose.choice(list(self.config.groups))
        rows = self.choose.randint(1, 4)

        def edit(dialog):
            from config.models import MatrixGrid
            dialog.matrix = MatrixGrid(
                rows_from=self.choose.choice(("auto", "height", "depth")),
                rows={f.name: n % rows for n, f in enumerate(
                    self.config.groups[name].fixtures)}
                if rows > 1 else {})
            return int(QDialog.DialogCode.Accepted)
        self.modals.dialogs.on("MatrixGridDialog", edit)
        self.window.fixtures_tab._edit_matrix(name)
        return name, rows

    def do_universe(self):
        goto_tab(self.window, 0)
        tab = self.window.config_tab if hasattr(self.window, "config_tab") \
            else self.window.configuration_tab
        if len(self.config.universes) > 2 and self.choose.random() < 0.4:
            number = self.choose.choice(list(self.config.universes))
            tab._confirm_remove_with_fixtures = lambda *a: True
            tab._remove_universe_by_id(number)
        else:
            tab._add_universe()
        return list(self.config.universes)

    # -- Live tab ------------------------------------------------------------

    @property
    def live(self):
        return self.window.live_tab

    def do_live_touch(self):
        goto_tab(self.window, TAB_LIVE)
        names = list(self.config.groups)
        self.live.state.set_selection(self.choose.sample(
            names, min(len(names), self.choose.randint(1, 5))))
        from gui.tabs import live_tab as t
        from effects.looks import LOOK_REGISTRY
        from effects.movement_effects import MOVEMENT_REGISTRY
        from utils.position_presets import pool_positions
        pool = self.choose.choice(("colour", "colour", "colour_fx",
                                   "position", "shape", "look", "look",
                                   "effect"))
        key = self.choose.choice({
            "colour": [s[0] for s in t.COLOUR_SWATCHES],
            "colour_fx": ["rainbow"],
            "position": [p for p, _ in pool_positions(self.config)],
            "shape": list(MOVEMENT_REGISTRY),
            "look": list(LOOK_REGISTRY) + [
                f"pool:{n}" for n in self.config.look_pool],
            "effect": list(t.COMPOSITE_BY_ID)}[pool])
        self.live.touch(pool, key)
        return pool, key

    def do_live_level(self):
        state = self.live.state
        group = self.choose.choice(list(self.config.groups))
        what = self.choose.randrange(8)
        value = self.choose.randint(0, 100)
        on = self.choose.random() < 0.5
        if what == 0:
            state.set_grandmaster(max(20, value))
        elif what == 1:
            state.set_submaster(group, value)
        elif what == 2:
            state.set_flash(group, on)
        elif what == 3:
            state.set_strobe_on(on)
        elif what == 4:
            state.set_strobe_rate(value)
        elif what == 5:
            state.set_bpm(60 + value)
        elif what == 6:
            state.set_shape_size(value / 30)
        else:
            state.set_shape_stagger(value)
        return what, value, on

    def do_live_blackout(self):
        state = self.live.state
        setter = self.choose.choice((state.set_blackout, state.set_dbo))
        setter(True)
        self.between += self.frames(1)
        setter(False)

    def do_live_pause(self):
        state = self.live.state
        if state.running:
            state.toggle_pause(self.choose.randrange(len(state.running)))

    def do_live_release(self):
        self.live.state.release_all()

    def do_live_scene(self):
        names = list(self.config.groups)
        scene = Scene(name="S", category="t", color=self.choose.choice(
            ("#ff8800", "")), groups=names[:4],
            positions={names[0]: "mark:Drums", names[1]: "preset:cross"})
        self.live.scene_for_key = lambda key: scene
        self.live.state.set_scene("t/S")

    def do_saved_look(self):
        """The pool of texts and pictures changes while one is shown."""
        look = self.choose.choice(list(self.config.look_pool.values()))
        if look.look == "text":
            look.look_text = f"No {self.choose.randrange(1000)}"
        look.effect_speed = self.choose.choice(("1/2", "1", "4"))

    # -- transport and the others --------------------------------------------

    def do_play(self):
        if not self.tab.is_playing:
            self.tab.play_btn.click()

    def do_pause(self):
        if self.tab.is_playing:
            self.tab.play_btn.click()
            self.between += self.frames(2)
            self.tab._seek_to(self.position)
            self.between += self.frames(1)
            self.tab.play_btn.click()

    def do_stay_paused(self):
        if self.tab.is_playing:
            self.tab.play_btn.click()

    def do_stop(self):
        self.tab.stop_btn.click()
        self.between += self.frames(2)
        self.tab.play_btn.click()

    def do_jump(self):
        self.position = self.choose.uniform(0, 30)
        self.tab._seek_to(self.position)
        return self.position

    def do_let_it_run(self):
        self.between += self.frames(self.choose.randint(5, 40))

    def do_output_off_on(self):
        self.window._toggle_artnet()
        self.between += self.frames(1)
        self.window._toggle_artnet()

    def do_other_song(self):
        goto_tab(self.window, TAB_SHOWS)
        names = list(self.config.songs)
        self.tab._load_show(self.choose.choice(names))
        self.between += self.frames(1)
        self.tab.play_btn.click()

    def do_other_project(self):
        self.window._stop_output_for_rebind()
        self.open(self.choose.randint(2, 4))
        self.tab.artnet_enabled = True
        goto_tab(self.window, TAB_SHOWS)
        self.tab.play_btn.click()

    def do_pause_look(self):
        layer = self.window.pause_look_layer()
        look = PauseLook(mode=self.choose.choice(("blackout", "warm_white")),
                         level=self.choose.randint(10, 100))
        layer.activate(look)
        self.between += self.frames(1)
        self.tab.stop_btn.click()
        self.between += self.frames(1)
        self.tab.play_btn.click()
        if self.choose.random() < 0.5:
            layer.clear()

    def do_preflight(self):
        """The rig check drives one group after the other."""
        self.tab.stop_btn.click()
        kinds = []

        def check(dialog):
            count = len(dialog.checklist.items)
            for number in self.choose.sample(range(count), min(count, 4)):
                dialog.select_item(number)
                dialog.drive_btn.setChecked(True)
                kinds.append(dialog.current_item().drive_state)
                self.between += self.frames(2)
                dialog._on_next_step()
                self.between += self.frames(2)
                dialog.apply_orientation_values(
                    self.choose.choice(list(self.config.groups)), {
                        "mounting": "hanging", "pitch": 90.0, "roll": 0.0,
                        "yaw": self.choose.uniform(-90, 90),
                        "z_height": self.choose.uniform(1, 8),
                        "invert_pan": self.choose.random() < 0.5,
                        "apply_to_group": self.choose.random() < 0.5})
                self.frames(2)
                self.between += self.frames(2)
            dialog.done(0)
            return 0
        self.modals.dialogs.on("PreflightDialog", check)
        self.window.open_venue_preflight()
        self.between += self.frames(1)
        self.tab.play_btn.click()
        return kinds

    # -- both ----------------------------------------------------------------

    def start(self):
        self.tab.play_btn.click()

    def run(self, steps):
        """[(what was done, frames)]"""
        found = []
        self.between = []
        self.start()
        found.append(("play", self.frames(3)))
        for _ in range(steps):
            self.between = []
            said = self.step()
            found.append((said, self.between + self.frames(2)))
        return found


class AutoTwin(Twin):
    """Auto plays instead of the song."""

    #: Of the others, what has a meaning here.
    SHARED = ("move_lamp", "turn_lamp", "layer", "layer_column", "stage_size",
              "patch", "mode",
              "rename_lamp", "remove_lamp", "membership", "delete_group",
              "group_order", "matrix", "universe", "same_address", "live_touch",
              "live_level", "live_blackout", "live_release", "let_it_run",
              "move_mark", "mark_height", "mark_names")

    def __init__(self, window, modals, engine, monkeypatch, *args, **more):
        super().__init__(window, modals, engine, monkeypatch, *args, **more)
        fake_audio_input(monkeypatch)
        monkeypatch.setattr("auto.engine.time",
                            SimpleNamespace(monotonic=lambda: self.now))
        self.auto = window.auto_tab

    def actions(self):
        return {name: action for name, action in super().actions().items()
                if name in self.SHARED or name.startswith("auto")}

    def start(self):
        assert start_auto(self.window)

    def do_auto_listen(self):
        for _ in range(20):
            values = [self.choose.random() for _ in range(7)]
            self.auto._on_feature_frame(LiveFeatureFrame(
                self.now, *values, centroid_hz=self.choose.uniform(60, 6000)))

    def do_auto_bar(self):
        self.now += self.choose.uniform(0.5, 5.0)

    def do_auto_fill(self):
        self.auto._on_fill_now()

    def do_auto_controls(self):
        what = self.choose.randrange(6)
        value = self.choose.random()
        if what == 0:
            self.auto._bpm_spinbox.setValue(round(80 + 80 * value))
        elif what == 1:
            self.auto._on_color_changed(*(
                self.choose.randrange(256) for _ in range(3)))
        elif what == 2:
            self.auto._on_color_changed(0, 0, 0)
        elif what == 3:
            self.auto._energy_fader.set_value(value)
        elif what == 4:
            self.auto._engine.set_group_submaster(
                self.choose.choice(list(self.config.groups)), value)
        else:
            self.auto._speed_slider.setValue(self.choose.randint(20, 400))
        return what, value

    def do_auto_restart(self):
        self.auto._stop_btn.click()
        self.between += self.frames(1)
        assert start_auto(self.window)


class ChaseTwin(Twin):
    """Incoming timecode plays the setlist: two songs with a look between
    them."""

    STARTS = (3600.0, 3620.0)
    #: What the chase does itself, or what would end it.
    LEFT_OUT = ("play", "pause", "stay_paused", "stop", "jump", "other_song",
                "other_project", "pause_look", "preflight", "output_off_on",
                "tempo")

    def __init__(self, window, *args, **more):
        super().__init__(window, *args, **more)
        self.timecode = 3598.0
        self.config.setlist = Setlist(sync_mode="smpte", entries=[
            SetlistEntry(song=song, trigger=SongTrigger(
                mode="smpte", timecode=f"01:00:{start - 3600:02.0f}:00"),
                pause_after=PauseLook(mode="warm_white", level=60))
            for song, start in zip(self.config.songs, self.STARTS)])
        for song in self.config.songs.values():
            song.parts = [replace(song.parts[0], num_bars=8)]
        self.tab.update_from_config()
        service = SimpleNamespace(
            start=lambda: True, stop=lambda: None, state=lambda: "locked",
            detected_rate=lambda: FPS_25, position=lambda: self.timecode)
        window._ltc_service = service
        window.ltc_service = lambda: service

    def actions(self):
        return {name: action for name, action in super().actions().items()
                if name not in self.LEFT_OUT}

    def start(self):
        assert self.window.arm_ltc_chase()
        self.window._ltc_timer.stop()

    def frames(self, count=2):
        found = []
        for _ in range(count):
            self.timecode += 0.15
            if self.timecode > 3640:
                self.timecode = 3598.0
            self.window._ltc_tick()
            started = [s for s in self.STARTS if s <= self.timecode]
            self.position = self.timecode - (started or [self.timecode])[-1]
            found += super().frames(1)
        return found


def differences(one, other, allowed=1):
    """Lines about the frames that are not the same light. A universe that
    is dark need not be sent any more."""
    lines, last = [], ({}, {})
    for number, ((said, first), (also, second)) in enumerate(
            zip(one, other)):
        if said != also:
            lines.append(f"{number}: did {said} / {also}")
            break
        if len(first) != len(second):
            lines.append(f"{number}: {said}: {len(first)}/{len(second)}")
        for nth, (a, b) in enumerate(zip(first, second)):
            for held, sent, other in ((last[0], a, b), (last[1], b, a)):
                held.update(sent)
                for key in other.keys() - sent.keys():
                    if not any(held.get(key, b"")) and not any(other[key]):
                        sent[key] = other[key]
            if a.keys() != b.keys():
                lines.append(f"{number}.{nth}: {said}: other universes "
                             f"{sorted(a.keys() ^ b.keys())}")
                continue
            wrong = [(key, channel, x, y) for key in a
                     for channel, (x, y) in enumerate(zip(a[key], b[key]))
                     if abs(x - y) > allowed
                     and not (abs(x - y) == 255 and channel  # a fine byte
                              and abs(a[key][channel - 1]
                                      - b[key][channel - 1]) == 1)]
            if wrong:
                lines.append(f"{number}.{nth}: {said}: {len(wrong)} wrong, "
                             f"{wrong[:4]}")
    return lines
