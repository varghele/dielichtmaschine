"""ConfigurationTab: the North Star 1d card list + inspector.

Supersedes the old table-cell tests: protocol-irrelevant fields are no
longer disabled table cells (the source of the historical "mysteriously
dead white cells" bug) - the inspector simply shows the page for the
selected output type, so wrong-protocol fields cannot be interacted
with at all. These tests pin the new structure and the unchanged data
contract (Universe.output edited in place, gui.py's
update_from_config/save_to_config entry points).
"""

from __future__ import annotations

import os
from unittest.mock import patch

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def _make_config(protocols=("ArtNet",)):
    from config.models import Configuration, Universe

    params_for = {
        "ArtNet": {"ip": "192.168.1.50", "subnet": "0", "universe": "0"},
        "E1.31": {"multicast": "true", "ip": "239.255.0.1",
                  "port": "5568", "universe": "1"},
        "DMX USB": {"device": ""},
    }
    cfg = Configuration()
    cfg.universes = {
        i + 1: Universe(
            id=i + 1, name=f"Universe {i + 1}",
            output={"plugin": p, "parameters": dict(params_for[p]),
                    "line": "0"},
        )
        for i, p in enumerate(protocols)
    }
    return cfg


def _make_tab(qapp, protocols=("ArtNet",), config=None):
    from gui.theme_manager import ThemeManager
    from gui.tabs.configuration_tab import ConfigurationTab

    ThemeManager().apply(qapp, "dark")
    cfg = config if config is not None else _make_config(protocols)
    with patch(
        "gui.tabs.configuration_tab.get_device_display_names",
        return_value=["No Device"],
    ):
        tab = ConfigurationTab(cfg, parent=None)
    return tab


class TestCardList:
    def test_one_card_per_universe_first_selected(self, qapp):
        tab = _make_tab(qapp, ("ArtNet", "E1.31"))
        try:
            assert sorted(tab._cards) == [1, 2]
            assert tab._selected_id == 1
            assert tab._cards[1].property("selected") == "true"
            assert tab._cards[2].property("selected") == "false"
        finally:
            tab.deleteLater()

    def test_card_shows_protocol_chip_and_destination(self, qapp):
        tab = _make_tab(qapp, ("ArtNet",))
        try:
            card = tab._cards[1]
            assert card.output_chip.text() == "ARTNET"
            assert "192.168.1.50" in card.destination_label.text()
            assert "0-based" in card.destination_label.text()
            assert card.status_label.text() == "READY"
        finally:
            tab.deleteLater()

    def test_click_selects_and_loads_inspector(self, qapp):
        tab = _make_tab(qapp, ("ArtNet", "E1.31"))
        try:
            tab._on_card_clicked(2)
            assert tab._selected_id == 2
            assert tab._cards[2].property("selected") == "true"
            assert tab.protocol_buttons["E1.31"].isChecked()
            assert tab.param_stack.currentIndex() == 1
        finally:
            tab.deleteLater()

    def test_channels_used_counts_current_mode_footprints(self, qapp):
        from config.models import Fixture, FixtureMode
        from gui.tabs.configuration_tab import channels_used

        cfg = _make_config(("ArtNet",))
        cfg.fixtures = [
            Fixture(universe=1, address=1, manufacturer="M", model="X",
                    name="A", group="G", current_mode="Std",
                    available_modes=[FixtureMode(name="Std", channels=10)],
                    type="PAR"),
            Fixture(universe=1, address=20, manufacturer="M", model="X",
                    name="B", group="G", current_mode="Big",
                    available_modes=[FixtureMode(name="Std", channels=10),
                                     FixtureMode(name="Big", channels=24)],
                    type="PAR"),
            Fixture(universe=2, address=1, manufacturer="M", model="X",
                    name="C", group="G", current_mode="Std",
                    available_modes=[FixtureMode(name="Std", channels=8)],
                    type="PAR"),
        ]
        assert channels_used(cfg, 1) == 34
        assert channels_used(cfg, 2) == 8

        tab = _make_tab(qapp, config=cfg)
        try:
            assert tab._cards[1].used_label.text() == "34/512"
        finally:
            tab.deleteLater()


class TestInspectorEditing:
    def test_protocol_switch_resets_params_to_defaults(self, qapp):
        tab = _make_tab(qapp, ("ArtNet",))
        try:
            tab._on_protocol_selected("E1.31")
            output = tab.config.universes[1].output
            assert output["plugin"] == "E1.31"
            assert output["parameters"]["multicast"] == "true"
            assert tab.param_stack.currentIndex() == 1
            assert tab._cards[1].output_chip.text() == "E1.31"
        finally:
            tab.deleteLater()

    def test_param_edit_writes_through_and_updates_card(self, qapp):
        tab = _make_tab(qapp, ("ArtNet",))
        try:
            tab._on_param_edited("ip", "10.0.0.7")
            assert tab.config.universes[1].output["parameters"]["ip"] == "10.0.0.7"
            assert "10.0.0.7" in tab._cards[1].destination_label.text()
        finally:
            tab.deleteLater()

    def test_e131_multicast_locks_ip_and_autocalculates(self, qapp):
        tab = _make_tab(qapp, ("E1.31",))
        try:
            assert not tab.e131_ip.isEnabled()  # multicast on
            tab._on_e131_universe_edited("258")
            params = tab.config.universes[1].output["parameters"]
            assert params["ip"] == "239.255.1.2"  # 258 = 1*256 + 2
            tab.e131_multicast.setChecked(False)
            assert tab.e131_ip.isEnabled()
            assert params["multicast"] == "false"
        finally:
            tab.deleteLater()

    def test_name_edit_updates_card(self, qapp):
        tab = _make_tab(qapp, ("ArtNet",))
        try:
            tab._on_name_edited("Main rig")
            assert tab.config.universes[1].name == "Main rig"
            assert tab._cards[1].name_label.text() == "Main rig"
        finally:
            tab.deleteLater()

    def test_usb_without_device_reads_unset(self, qapp):
        tab = _make_tab(qapp, ("DMX USB",))
        try:
            card = tab._cards[1]
            assert card.status_label.text() == "UNSET"
            assert "no device" in card.destination_label.text()
        finally:
            tab.deleteLater()


class TestAddRemove:
    def test_add_universe_appends_and_selects(self, qapp):
        tab = _make_tab(qapp, ("ArtNet",))
        try:
            tab._add_universe()
            assert sorted(tab.config.universes) == [1, 2]
            assert tab._selected_id == 2
            assert tab._cards[2].property("selected") == "true"
        finally:
            tab.deleteLater()

    def test_remove_selected_universe(self, qapp):
        tab = _make_tab(qapp, ("ArtNet", "E1.31"))
        try:
            tab._on_card_clicked(2)
            tab._remove_universe()
            assert sorted(tab.config.universes) == [1]
            assert 2 not in tab._cards
            assert tab._selected_id == 1
        finally:
            tab.deleteLater()

    def test_empty_config_disables_inspector(self, qapp):
        from config.models import Configuration
        cfg = Configuration()
        cfg.universes = {}
        tab = _make_tab(qapp, config=cfg)
        try:
            assert not tab.name_edit.isEnabled()
            assert not tab.remove_universe_btn.isEnabled()
        finally:
            tab.deleteLater()


class TestContextMenu:
    """Right-click add / remove universes (card menu + empty-space menu)."""

    def test_remove_by_id_targets_that_universe_not_the_selection(self, qapp):
        tab = _make_tab(qapp, ("ArtNet", "E1.31"))
        try:
            tab._on_card_clicked(1)          # #1 selected
            tab._remove_universe_by_id(2)     # remove the OTHER one
            assert sorted(tab.config.universes) == [1]
            assert tab._selected_id == 1      # selection untouched
        finally:
            tab.deleteLater()

    def test_remove_by_id_ignores_missing_or_none(self, qapp):
        tab = _make_tab(qapp, ("ArtNet",))
        try:
            tab._remove_universe_by_id(99)
            tab._remove_universe_by_id(None)
            assert sorted(tab.config.universes) == [1]
        finally:
            tab.deleteLater()

    def test_card_menu_selects_and_offers_add_and_remove(self, qapp, monkeypatch):
        from PyQt6 import QtWidgets
        from PyQt6.QtCore import QPoint

        tab = _make_tab(qapp, ("ArtNet", "E1.31"))
        try:
            captured = {}
            monkeypatch.setattr(
                QtWidgets.QMenu, "exec",
                lambda menu, *a, **k: captured.setdefault(
                    "texts", [act.text() for act in menu.actions()]))
            tab._show_card_context_menu(2, QPoint(0, 0))
            assert tab._selected_id == 2      # right-click selected the card
            assert captured["texts"] == ["Add Universe", "Delete Universe"]
        finally:
            tab.deleteLater()

    def test_empty_space_menu_offers_add_only(self, qapp, monkeypatch):
        from PyQt6 import QtWidgets
        from PyQt6.QtCore import QPoint

        tab = _make_tab(qapp, ("ArtNet",))
        try:
            captured = {}
            monkeypatch.setattr(
                QtWidgets.QMenu, "exec",
                lambda menu, *a, **k: captured.setdefault(
                    "texts", [act.text() for act in menu.actions()]))
            tab._show_list_context_menu(QPoint(5, 5))
            assert captured["texts"] == ["Add Universe"]
        finally:
            tab.deleteLater()

    def test_triggering_menu_remove_deletes_that_universe(self, qapp, monkeypatch):
        from PyQt6 import QtWidgets
        from PyQt6.QtCore import QPoint

        tab = _make_tab(qapp, ("ArtNet", "E1.31"))
        try:
            def fake_exec(menu, *a, **k):
                for act in menu.actions():
                    if act.text() == "Delete Universe":
                        act.trigger()
            monkeypatch.setattr(QtWidgets.QMenu, "exec", fake_exec)
            tab._exec_universe_menu(QPoint(0, 0), 2)
            assert sorted(tab.config.universes) == [1]
        finally:
            tab.deleteLater()

    def test_triggering_menu_add_appends_a_universe(self, qapp, monkeypatch):
        from PyQt6 import QtWidgets
        from PyQt6.QtCore import QPoint

        tab = _make_tab(qapp, ("ArtNet",))
        try:
            def fake_exec(menu, *a, **k):
                for act in menu.actions():
                    if act.text() == "Add Universe":
                        act.trigger()
            monkeypatch.setattr(QtWidgets.QMenu, "exec", fake_exec)
            tab._exec_universe_menu(QPoint(0, 0), None)
            assert sorted(tab.config.universes) == [1, 2]
        finally:
            tab.deleteLater()

    def test_card_emits_context_requested_on_right_click(self, qapp,
                                                         monkeypatch):
        from PyQt6 import QtGui, QtWidgets
        from PyQt6.QtCore import QPoint

        tab = _make_tab(qapp, ("ArtNet",))
        try:
            # The tab's own handler on this signal opens a QMenu, and
            # QMenu.exec is a MODAL event loop: unstubbed it blocks the
            # whole test run forever (froze two full-suite runs on
            # 2026-07-14 - see docs/qt-gotchas.md). Stub it and use the
            # capture to prove the menu wiring fired.
            menus = []
            monkeypatch.setattr(
                QtWidgets.QMenu, "exec",
                lambda self, *a, **k: menus.append(self))
            received = []
            tab._cards[1].context_requested.connect(
                lambda uid, pos: received.append(uid))
            event = QtGui.QContextMenuEvent(
                QtGui.QContextMenuEvent.Reason.Mouse, QPoint(2, 2))
            tab._cards[1].contextMenuEvent(event)
            assert received == [1]
            assert len(menus) == 1
        finally:
            tab.deleteLater()


def _patch_fixture(universe, address=1):
    from config.models import Fixture, FixtureMode
    return Fixture(universe=universe, address=address, manufacturer="M",
                   model="X", name=f"F{universe}", group="G",
                   current_mode="Std",
                   available_modes=[FixtureMode(name="Std", channels=8)],
                   type="PAR")


class TestRemoveConfirmation:
    """Deleting a universe with fixtures still patched to it asks first."""

    def test_helper_lists_fixtures_on_that_universe(self, qapp):
        from gui.tabs.configuration_tab import fixtures_on_universe
        cfg = _make_config(("ArtNet", "E1.31"))
        cfg.fixtures = [_patch_fixture(1), _patch_fixture(1, 20),
                        _patch_fixture(2)]
        assert len(fixtures_on_universe(cfg, 1)) == 2
        assert len(fixtures_on_universe(cfg, 2)) == 1
        assert fixtures_on_universe(cfg, 9) == []

    def test_empty_universe_removed_without_prompt(self, qapp, monkeypatch):
        from PyQt6 import QtWidgets
        tab = _make_tab(qapp, ("ArtNet", "E1.31"))
        try:
            def boom(*a, **k):
                raise AssertionError("should not prompt for an empty universe")
            monkeypatch.setattr(QtWidgets.QMessageBox, "question", boom)
            tab._remove_universe_by_id(2)
            assert sorted(tab.config.universes) == [1]
        finally:
            tab.deleteLater()

    def test_patched_universe_prompts_and_cancel_keeps_it(self, qapp, monkeypatch):
        from PyQt6 import QtWidgets
        tab = _make_tab(qapp, ("ArtNet", "E1.31"))
        try:
            tab.config.fixtures = [_patch_fixture(2)]
            asked = {}
            def no(parent, title, text, *a, **k):
                asked["text"] = text
                return QtWidgets.QMessageBox.StandardButton.No
            monkeypatch.setattr(QtWidgets.QMessageBox, "question",
                                staticmethod(no))
            tab._remove_universe_by_id(2)
            assert sorted(tab.config.universes) == [1, 2]  # kept
            assert asked["text"].startswith(
                "Universe 2 still has 1 fixture patched to it.")
            tab.config.fixtures.append(_patch_fixture(2, 20))
            tab._remove_universe_by_id(2)
            assert asked["text"].startswith(
                "Universe 2 still has 2 fixtures patched to it.")
        finally:
            tab.deleteLater()

    def test_patched_universe_prompts_and_confirm_removes_it(self, qapp, monkeypatch):
        from PyQt6 import QtWidgets
        tab = _make_tab(qapp, ("ArtNet", "E1.31"))
        try:
            tab.config.fixtures = [_patch_fixture(2), _patch_fixture(2, 20)]
            monkeypatch.setattr(
                QtWidgets.QMessageBox, "question",
                staticmethod(lambda *a, **k:
                             QtWidgets.QMessageBox.StandardButton.Yes))
            tab._remove_universe_by_id(2)
            assert sorted(tab.config.universes) == [1]  # removed
        finally:
            tab.deleteLater()

    def test_remove_button_also_confirms(self, qapp, monkeypatch):
        from PyQt6 import QtWidgets
        tab = _make_tab(qapp, ("ArtNet", "E1.31"))
        try:
            tab._on_card_clicked(2)
            tab.config.fixtures = [_patch_fixture(2)]
            calls = []
            monkeypatch.setattr(
                QtWidgets.QMessageBox, "question",
                staticmethod(lambda *a, **k: calls.append(1) or
                             QtWidgets.QMessageBox.StandardButton.No))
            tab._remove_universe()  # the inspector button path
            assert calls == [1]                    # it prompted
            assert sorted(tab.config.universes) == [1, 2]  # cancelled
        finally:
            tab.deleteLater()


class TestReferenceChrome:
    """Deltas closed in the screen-03 diff pass."""

    def test_no_tab_title(self, qapp):
        """The shell subnav names the screen (reference has no title)."""
        tab = _make_tab(qapp, ("ArtNet",))
        try:
            assert not hasattr(tab, "config_label")
        finally:
            tab.deleteLater()

    def test_inspector_title_is_uni_and_name(self, qapp):
        tab = _make_tab(qapp, ("ArtNet",))
        try:
            assert tab.inspector_title.text() == "U1 · UNIVERSE 1"
            tab._on_name_edited("Main rig")
            assert tab.inspector_title.text() == "U1 · MAIN RIG"
        finally:
            tab.deleteLater()

    def test_rate_readout_comes_from_the_sender_constant(self, qapp):
        """Rate is a fixed property of the ArtNet sender, not a setting."""
        from utils.artnet.sender import ArtNetSender
        tab = _make_tab(qapp, ("ArtNet",))
        try:
            assert tab.artnet_rate.text() == \
                f"{ArtNetSender.MAX_SEND_RATE_HZ} Hz"
        finally:
            tab.deleteLater()

    def test_broadcast_toggle_drives_the_ip(self, qapp):
        """'Broadcast' is the 255.255.255.255 convention, not a field."""
        from gui.tabs.configuration_tab import BROADCAST_IP
        tab = _make_tab(qapp, ("ArtNet",))
        try:
            params = tab.config.universes[1].output["parameters"]
            assert not tab.artnet_broadcast.isChecked()

            tab.artnet_broadcast.setChecked(True)
            assert params["ip"] == BROADCAST_IP
            assert not tab.artnet_ip.isEnabled()

            tab.artnet_broadcast.setChecked(False)
            assert params["ip"] == "192.168.1.50"  # restored unicast
            assert tab.artnet_ip.isEnabled()
        finally:
            tab.deleteLater()

    def test_typing_the_broadcast_ip_checks_the_toggle(self, qapp):
        from gui.tabs.configuration_tab import BROADCAST_IP
        tab = _make_tab(qapp, ("ArtNet",))
        try:
            tab.artnet_ip.setText(BROADCAST_IP)
            tab._sync_broadcast_checkbox()
            assert tab.artnet_broadcast.isChecked()
        finally:
            tab.deleteLater()

    def test_numbering_hint_is_artnet_only(self, qapp):
        tab = _make_tab(qapp, ("ArtNet",))
        try:
            assert tab.numbering_hint.isVisibleTo(tab)
            assert tab.numbering_hint.property("role") == "hint-info"
            tab._on_protocol_selected("E1.31")
            assert not tab.numbering_hint.isVisibleTo(tab)
        finally:
            tab.deleteLater()

    def test_hint_info_role_uses_the_info_colour(self):
        from gui.theme_tokens import THEMES, render_theme
        rule = render_theme("dark").split(
            'QLabel[role="hint-info"] {', 1)[1].split("}", 1)[0]
        assert THEMES["dark"]["info"] in rule

    def test_status_strip_counts_configured_universes(self, qapp):
        tab = _make_tab(qapp, ("ArtNet", "DMX USB"))
        try:
            # ArtNet has an ip; the USB universe has no device yet.
            assert tab.status_line.text() == "2 UNIVERSES · 1 CONFIGURED"
        finally:
            tab.deleteLater()

    def test_the_strip_names_what_goes_to_the_whole_network(self, qapp):
        tab = _make_tab(qapp, ("ArtNet",) * 5)
        try:
            assert "BROADCAST" not in tab.status_line.text()
            for uid in (1, 2, 3, 5):
                tab._on_card_clicked(uid)
                tab._on_param_edited("ip", "")
            assert "U1-U3, U5 BROADCAST" in tab.status_line.text()
            assert "Target IP" in tab.status_line.toolTip()
            for uid in (1, 2, 3, 5):
                tab._on_card_clicked(uid)
                tab._on_param_edited("ip", "10.0.0.1")
            assert "BROADCAST" not in tab.status_line.text()
            assert "Target IP" not in tab.status_line.toolTip()
        finally:
            tab.deleteLater()

    def test_a_new_universe_goes_to_the_node_before_it(self, qapp):
        """It used to: one address got everything."""
        tab = _make_tab(qapp, ("ArtNet",))
        try:
            tab.config.universes[1].output["parameters"]["ip"] = "10.0.0.1"
            tab._add_universe()
            output = tab.config.universes[2].output
            assert (output["plugin"], output["parameters"]["ip"],
                    output["parameters"]["universe"]) == (
                        "ArtNet", "10.0.0.1", "1")
            tab._on_protocol_selected("E1.31")
            tab._on_protocol_selected("ArtNet")
            assert output["parameters"]["ip"] == "10.0.0.1"
            output["parameters"]["ip"] = "255.255.255.255"
            tab._add_universe()     # broadcast is not taken over
            assert tab.config.universes[3].output["parameters"]["ip"] == \
                "10.0.0.1"
        finally:
            tab.deleteLater()


class TestContract:
    def test_update_from_config_rebuilds_after_external_change(self, qapp):
        from config.models import Universe
        tab = _make_tab(qapp, ("ArtNet",))
        try:
            tab.config.universes[9] = Universe(
                id=9, name="Late", output={
                    "plugin": "ArtNet", "line": "0",
                    "parameters": {"ip": "1.2.3.4", "subnet": "0",
                                   "universe": "3"}})
            tab.update_from_config()
            assert 9 in tab._cards
            assert tab._cards[9].name_label.text() == "Late"
        finally:
            tab.deleteLater()


class TestTheAppSendsArtNet:
    """Finding 33: universes started as E1.31 with READY, but the app sends
    ArtNet to the whole network."""

    def _first(self, qapp):
        from config.models import Configuration
        return _make_tab(qapp, config=Configuration())

    def test_the_first_universe_is_artnet_without_an_address(self, qapp):
        from utils.artnet.arbiter import (
            broadcast_universes, universe_mapping_from_config)
        tab = self._first(qapp)
        try:
            tab.add_universe_btn.click()
            output = tab.config.universes[1].output
            assert output["plugin"] == "ArtNet"
            assert output["parameters"] == {
                "ip": "", "subnet": "0", "universe": "0"}
            card = tab._cards[1]
            assert card.status_label.text() == "UNSET"
            assert "whole network" in card.destination_label.text()
            assert card.export_mark.isHidden()
            assert "U1 BROADCAST" in tab.status_line.text()
            assert broadcast_universes(tab.config) == [1]
            assert universe_mapping_from_config(tab.config) == {1: 0}
        finally:
            tab.deleteLater()

    def test_ready_once_a_whole_address_is_typed(self, qapp):
        from PyQt6.QtTest import QTest
        tab = self._first(qapp)
        try:
            tab.add_universe_btn.click()
            status = []
            for letter in "2.0.0.17":
                QTest.keyClicks(tab.artnet_ip, letter)
                status.append(tab._cards[1].status_label.text())
            assert status == ["CHECK"] * 6 + ["READY"] * 2
            tab.artnet_broadcast.setChecked(True)   # what the user wants
            assert tab._cards[1].status_label.text() == "READY"
        finally:
            tab.deleteLater()

    def test_the_other_types_are_marked(self, qapp):
        tab = _make_tab(qapp, ("ArtNet", "E1.31", "DMX USB"))
        try:
            tab.config.universes[3].output["parameters"]["device"] = "COM3"
            tab.update_from_config()
            cards = tab._cards
            assert [cards[n].export_mark.isHidden() for n in (1, 2, 3)] \
                == [True, False, False]
            assert [cards[n].status_label.text() for n in (1, 2, 3)] \
                == ["READY", "EXPORT", "EXPORT"]
            assert [cards[n].status_dot._ok for n in (1, 2, 3)] \
                == [True, False, False]
            assert tab.export_hint.isHidden()
            tab.protocol_buttons["E1.31"].click()
            assert "whole network" in tab.export_hint.text()
            tab.protocol_buttons["ArtNet"].click()
            assert tab.export_hint.isHidden()
            tab._on_param_edited("ip", "2.0.0.5")
            tab._on_card_clicked(2)
            assert "to 2.0.0.5" in tab.export_hint.text()
            for name in ("E1.31", "DMX USB"):
                assert "export only" in tab.protocol_buttons[name].toolTip()
        finally:
            tab.deleteLater()

    @pytest.mark.parametrize("ip", [
        "127.0.0,5", "127.0.0.5x", "127.0.0.l5", "node", "0.0.0.0",
        "127.0.0", "127.0.0.300"])
    def test_what_is_no_address_is_not_ready(self, qapp, ip):
        """Nothing was sent there, and the card said READY."""
        tab = _make_tab(qapp)
        try:
            tab._on_param_edited("ip", ip)
            card = tab._cards[1]
            assert card.status_label.text() == "CHECK"
            assert "no IP address" in card.status_label.toolTip()
            assert not card.status_dot._ok
            assert "0 CONFIGURED" in tab.status_line.text()
            tab._on_param_edited("ip", " 127.0.0.5 ")   # sent without them
            assert card.status_label.text() == "READY"
            assert card.status_label.toolTip() == ""
        finally:
            tab.deleteLater()

    @pytest.mark.parametrize("number", ["0", "", "abc", "40000", "-1"])
    def test_another_number_than_the_one_entered(self, qapp, number):
        """Taken by the universe before it, or not usable: the card names the
        number the app sends."""
        from utils import user_warnings
        from utils.artnet.arbiter import universe_mapping_from_config
        tab = _make_tab(qapp, ("ArtNet", "ArtNet"))
        try:
            known = len(user_warnings._log.entries())
            tab._on_card_clicked(2)
            tab.artnet_universe.setText(number)
            tab._on_param_edited("universe", number)
            first, second = tab._cards[1], tab._cards[2]
            assert first.status_label.text() == "READY"
            assert second.status_label.text() == "CHECK"
            assert not second.status_dot._ok
            assert "sent as uni 1" in second.destination_label.text()
            # Only looked at: the output reports it when it sends.
            assert len(user_warnings._log.entries()) == known
            assert universe_mapping_from_config(tab.config)[2] == 1
            tab._on_param_edited("universe", "7")
            assert second.status_label.text() == "READY"
            assert "uni 7" in second.destination_label.text()
        finally:
            tab.deleteLater()

    def test_a_look_at_another_type_keeps_the_address(self, qapp):
        tab = _make_tab(qapp, ("ArtNet", "ArtNet"))
        try:
            before = dict(tab.config.universes[1].output["parameters"])
            for name in ("E1.31", "DMX USB", "ArtNet"):
                tab.protocol_buttons[name].click()
            assert tab.config.universes[1].output["parameters"] == before
            assert tab.artnet_ip.text() == before["ip"]
            # Not that of another universe.
            tab.protocol_buttons["E1.31"].click()
            tab._on_card_clicked(2)
            tab.config.universes[2].output["parameters"]["ip"] = "127.0.0.9"
            tab.protocol_buttons["DMX USB"].click()
            tab.protocol_buttons["ArtNet"].click()
            assert tab.artnet_ip.text() == "127.0.0.9"
        finally:
            tab.deleteLater()

    @pytest.mark.parametrize("last", ["ArtNet", "E1.31"])
    def test_no_universe_leaves_an_empty_form(self, qapp, last):
        tab = _make_tab(qapp, ("ArtNet", "E1.31"))
        try:
            tab._on_card_clicked(2)
            tab._on_card_clicked(1)
            tab.protocol_buttons[last].click()
            tab.config.universes = {}
            tab.update_from_config()
            assert not any(button.isChecked()
                           for button in tab.protocol_buttons.values())
            assert not any(edit.text() for edit in (
                tab.name_edit, tab.artnet_ip, tab.artnet_subnet,
                tab.artnet_universe, tab.e131_ip, tab.e131_port,
                tab.e131_universe))
            assert not tab.e131_multicast.isChecked()
            assert not tab.artnet_broadcast.isChecked()
            tab.add_universe_btn.click()
            assert [name for name, button in tab.protocol_buttons.items()
                    if button.isChecked()] == ["ArtNet"]
        finally:
            tab.deleteLater()

    @pytest.mark.parametrize("german", [False, True])
    def test_the_status_is_not_cut(self, qapp, german):
        """NICHT GESETZT was, on each new universe."""
        from gui.fonts import register_brand_fonts
        from tests.visual.test_german_dialogs import _German
        register_brand_fonts()
        translator = _German()
        if german:
            qapp.installTranslator(translator)
        tab = _make_tab(qapp, ("ArtNet",) * 3 + ("E1.31",))
        try:
            for uid, ip in ((2, ""), (3, "x")):
                tab.config.universes[uid].output["parameters"]["ip"] = ip
            tab.update_from_config()
            tab.resize(1280, 580)
            tab.show()
            qapp.processEvents()
            labels = [card.status_label for card in tab._cards.values()]
            assert len({label.text() for label in labels}) == 4
            for label in labels:
                assert label.width() >= label.sizeHint().width(), label.text()
        finally:
            tab.deleteLater()
            qapp.removeTranslator(translator)

    def test_the_universe_of_new_fixtures_has_no_address_either(self, qapp):
        from config.models import Configuration
        config = Configuration(fixtures=[_patch_fixture(1)])
        assert config.ensure_universes_for_fixtures()
        assert config.universes[1].output["parameters"]["ip"] == ""

    def test_a_stored_output_is_only_shown(self, qapp):
        """Also a made-up one of an older version."""
        import copy
        config = _make_config(("E1.31", "ArtNet"))
        config.universes[1].output["parameters"]["ip"] = "192.168.1.1"
        before = copy.deepcopy(config.universes)
        tab = _make_tab(qapp, config=config)
        try:
            tab._on_card_clicked(2)
            tab._on_card_clicked(1)
            tab.save_to_config()
            assert config.universes == before
        finally:
            tab.deleteLater()

    def test_the_status_is_in_sight_in_a_small_window(self, qapp):
        """The destination gives way, not the status."""
        from PyQt6.QtCore import QPoint
        tab = _make_tab(qapp, ("ArtNet", "E1.31"))
        try:
            tab.resize(1280, 580)
            tab.show()
            qapp.processEvents()
            for card in tab._cards.values():
                view = tab.card_list_host.parentWidget()
                right = card.status_label.mapTo(
                    tab, QPoint(card.status_label.width(), 0)).x()
                assert right <= view.mapTo(tab, QPoint(view.width(), 0)).x()
                assert card.destination_label.toolTip() \
                    == card.destination_label.text()
        finally:
            tab.deleteLater()
