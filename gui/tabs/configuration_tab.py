# gui/tabs/configuration_tab.py
"""Setup > Universes: output routing (North Star card 1d).

Layout: a card list (one row card per universe: UNI · NAME · OUTPUT ·
DESTINATION · CHANNELS USED · STATUS) with an inspector on the right
editing the selected universe. Protocol-irrelevant fields are not
disabled cells anymore - the inspector simply shows the page for the
selected output type, which is how the mockup solves the old
"mysteriously dead cells" problem.

Data contract unchanged: Universe.output = {'plugin', 'line',
'parameters': {...}} edited in place; gui.py still calls
update_from_config()/save_to_config().
"""

import ipaddress
import logging
from PyQt6 import QtWidgets, QtCore
from PyQt6.QtGui import QBrush, QColor, QFont, QPainter
from PyQt6.QtCore import Qt, pyqtSignal, QCoreApplication

from config.models import Configuration, Universe
from gui.theme_style import active_tokens
from gui.theme_tokens import PAINTED
from gui.ui_metrics import ACTION_STRIP_HEIGHT
from utils.artnet.arbiter import (
    artnet_targets_from_config, broadcast_universes, universe_list,
    universe_mapping_from_config)
from utils.dmx_device_detection import (
    get_device_display_names, get_device_port_by_display_name,
)
from utils.user_warnings import quiet
from .base_tab import BaseTab

logger = logging.getLogger(__name__)

# Kept for import compatibility.
_DISABLED_FG = QBrush(QColor(PAINTED["disabled_cell_text"]))

PROTOCOLS = ("ArtNet", "E1.31", "DMX USB")

# Reference 03 puts the universe inspector at 420px.
INSPECTOR_WIDTH = 420

# The ArtNet "broadcast" destination convention (utils/artnet/README.md).
BROADCAST_IP = "255.255.255.255"

# No address for ArtNet: only the user knows the one of the node.
_PROTOCOL_DEFAULTS = {
    "ArtNet": {"ip": "", "subnet": "0", "universe": "0"},
    "E1.31": {"multicast": "true", "ip": "239.255.0.1", "port": "5568",
              "universe": "1"},
    "DMX USB": {"device": ""},
}


def channels_used(config, universe_id: int) -> int:
    """Sum of the channel footprints patched into a universe."""
    total = 0
    for fixture in getattr(config, "fixtures", []) or []:
        if fixture.universe != universe_id:
            continue
        for mode in fixture.available_modes or []:
            if mode.name == fixture.current_mode:
                total += mode.channels
                break
    return total


def fixtures_on_universe(config, universe_id: int) -> list:
    """The fixtures patched to a given universe (by DMX universe id)."""
    return [f for f in getattr(config, "fixtures", []) or []
            if f.universe == universe_id]


def sent_numbers(config) -> dict:
    """{universe id: the ArtNet number the app sends it on}."""
    with quiet():       # the output says it when it sends
        return universe_mapping_from_config(config)


def sent_elsewhere(universe: Universe, sent: int = None) -> bool:
    """Whether the app sends an ArtNet universe on another number (``sent``)
    than the one entered: that one is taken or cannot be used."""
    if sent is None or export_only(universe):
        return False
    params = universe.output.get("parameters", {}) or {}
    try:
        return int(str(params.get("subnet") or "0")) * 16 \
            + int(str(params.get("universe", ""))) != sent
    except ValueError:
        return True


def destination_summary(universe: Universe, sent: int = None) -> str:
    """The mono one-liner describing where a universe goes. ``sent``: the
    ArtNet number the app uses, named when it is not the one entered."""
    protocol = universe.output.get("plugin", "E1.31")
    params = universe.output.get("parameters", {}) or {}
    if protocol == "ArtNet":
        ip = (params.get("ip") or "").strip() or QCoreApplication.translate(
            "ConfigurationTab", "whole network")
        if sent_elsewhere(universe, sent):
            return QCoreApplication.translate(
                "ConfigurationTab", "sent as uni {0} (0-based) · {1}").format(
                    sent, ip)       # the end is cut in a small window
        return (QCoreApplication.translate(
            "ConfigurationTab", "{0} · subnet {1} · uni {2} (0-based)").format(
                ip, params.get('subnet', '0'), params.get('universe', '0')))
    if protocol == "E1.31":
        uni = params.get("universe", "1")
        if (params.get("multicast", "true") or "true").lower() == "true":
            return QCoreApplication.translate(
                "ConfigurationTab", "multicast · uni {0}").format(uni)
        ip = params.get("ip", "") or QCoreApplication.translate(
            "ConfigurationTab", "no ip")
        return QCoreApplication.translate(
            "ConfigurationTab", "{0}:{1} · uni {2}").format(
                ip, params.get('port', '5568'), uni)
    device = params.get("device", "")
    return device if device else QCoreApplication.translate(
        "ConfigurationTab", "no device selected")


def export_only(universe: Universe) -> bool:
    """The app itself sends ArtNet only. The other types are for the QLC+
    workspace; the app sends such a universe as ArtNet."""
    return universe.output.get("plugin", "E1.31") != "ArtNet"


def has_destination(universe: Universe) -> bool:
    """Whether the output has its essential destination configured."""
    protocol = universe.output.get("plugin", "E1.31")
    params = universe.output.get("parameters", {}) or {}
    if protocol == "DMX USB":
        return bool(params.get("device"))
    ip = (params.get("ip") or "").strip()
    if protocol == "ArtNet":
        try:
            return int(ipaddress.IPv4Address(ip)) != 0
        except ValueError:      # still being typed, or a name
            return False
    return bool(ip)


def is_ready(universe: Universe, sent: int = None) -> bool:
    """Whether the app sends this universe where the user said. ``sent``:
    the ArtNet number it uses."""
    return has_destination(universe) and not export_only(universe) \
        and not sent_elsewhere(universe, sent)


def universe_status(universe: Universe, sent: int = None) -> tuple:
    """(the word on the card, why)."""
    params = universe.output.get("parameters", {}) or {}
    if is_ready(universe, sent):
        return QCoreApplication.translate("ConfigurationTab", "READY"), ""
    if not export_only(universe) and (params.get("ip") or "").strip():
        return QCoreApplication.translate("ConfigurationTab", "CHECK"), (
            QCoreApplication.translate(
                "ConfigurationTab", "This number is taken or cannot be used. "
                "The app sends the universe as {0}.").format(sent)
            if has_destination(universe) else QCoreApplication.translate(
                "ConfigurationTab", "The Target IP is no IP address. Nothing "
                "is sent, unless it is a name that the network knows."))
    if has_destination(universe):
        return QCoreApplication.translate("ConfigurationTab", "EXPORT"), ""
    return QCoreApplication.translate("ConfigurationTab", "UNSET"), ""


class StatusDot(QtWidgets.QWidget):
    """Small round status indicator (function color, painted - the
    theme fonts carry no dot glyph)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(9, 9)
        self._ok = False

    def set_ok(self, ok: bool) -> None:
        self._ok = bool(ok)
        self.update()

    def paintEvent(self, event):
        # Read at paint time, so the dot follows theme switches.
        tokens = active_tokens()
        color = QColor(tokens["success"] if self._ok
                       else tokens["status_dot_idle"])
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setBrush(QBrush(color))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawEllipse(self.rect().adjusted(1, 1, -1, -1))


class ChannelBar(QtWidgets.QWidget):
    """Channels-used meter: steel fill, accent when the row is
    selected (mockup behaviour)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(110, 6)
        self._fraction = 0.0
        self._selected = False

    def set_state(self, fraction: float, selected: bool) -> None:
        self._fraction = max(0.0, min(1.0, fraction))
        self._selected = selected
        self.update()

    def paintEvent(self, event):
        tokens = active_tokens()
        painter = QPainter(self)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(tokens["meter_track"]))
        painter.drawRect(self.rect())
        if self._fraction > 0:
            painter.setBrush(QColor(
                tokens["accent"] if self._selected else tokens["meter_fill"]))
            painter.drawRect(0, 0, int(self.width() * self._fraction),
                             self.height())


class UniverseRowCard(QtWidgets.QWidget):
    """One universe as a 1d row card. Display-only; editing happens in
    the inspector. Emits ``selected(universe_id)`` on click."""

    clicked = pyqtSignal(int)
    context_requested = pyqtSignal(int, QtCore.QPoint)

    # Shared grid so all cards + the header row align.
    COLUMN_WIDTHS = (52, 170, 110, -1, 190, 90)  # -1 = stretch

    def __init__(self, universe_id: int, parent=None):
        super().__init__(parent)
        from gui.typography import ElidedLabel, mono_font

        self.universe_id = universe_id
        self.setObjectName("UniverseCard")
        self.setProperty("role", "universe-card")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(56)

        layout = QtWidgets.QHBoxLayout(self)
        layout.setContentsMargins(16, 8, 16, 8)
        layout.setSpacing(12)

        self.uni_label = QtWidgets.QLabel(f"U{universe_id}")
        self.uni_label.setFont(mono_font(12))
        self.uni_label.setObjectName("UniverseCardId")
        self.uni_label.setFixedWidth(self.COLUMN_WIDTHS[0])
        layout.addWidget(self.uni_label)

        self.name_label = QtWidgets.QLabel("")
        font = self.name_label.font()
        font.setBold(True)
        self.name_label.setFont(font)
        self.name_label.setFixedWidth(self.COLUMN_WIDTHS[1])
        layout.addWidget(self.name_label)

        self.output_chip = QtWidgets.QLabel("")
        self.output_chip.setObjectName("UniverseCardOutput")
        self.output_chip.setProperty("role", "output-chip")
        self.output_chip.setFont(mono_font(9))
        self.output_chip.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.export_mark = QtWidgets.QLabel(QCoreApplication.translate(
            "ConfigurationTab", "QLC+ export only"))
        self.export_mark.setObjectName("UniverseCardExportMark")
        self.export_mark.setFont(mono_font(7))
        self.export_mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.export_mark.hide()
        output_widget = QtWidgets.QWidget()
        output_widget.setFixedWidth(self.COLUMN_WIDTHS[2])
        output_box = QtWidgets.QVBoxLayout(output_widget)
        output_box.setContentsMargins(0, 0, 0, 0)
        output_box.setSpacing(2)
        output_box.addWidget(self.output_chip, 1)
        output_box.addWidget(self.export_mark)
        layout.addWidget(output_widget)

        # Gives way in a small window, so that the status stays in sight.
        self.destination_label = ElidedLabel("")
        self.destination_label.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Expanding,
            QtWidgets.QSizePolicy.Policy.Preferred)
        self.destination_label.setFont(mono_font(9))
        self.destination_label.setObjectName("UniverseCardDestination")
        layout.addWidget(self.destination_label, 1)

        used_box = QtWidgets.QHBoxLayout()
        used_box.setSpacing(8)
        self.channel_bar = ChannelBar()
        used_box.addWidget(self.channel_bar)
        self.used_label = QtWidgets.QLabel("0/512")
        self.used_label.setFont(mono_font(9))
        self.used_label.setObjectName("UniverseCardUsed")
        used_box.addWidget(self.used_label)
        used_widget = QtWidgets.QWidget()
        used_widget.setLayout(used_box)
        used_widget.setFixedWidth(self.COLUMN_WIDTHS[4])
        layout.addWidget(used_widget)

        status_box = QtWidgets.QHBoxLayout()
        status_box.setSpacing(6)
        self.status_dot = StatusDot()
        status_box.addWidget(self.status_dot)
        self.status_label = QtWidgets.QLabel("")
        self.status_label.setFont(mono_font(9))
        self.status_label.setObjectName("UniverseCardStatus")
        status_box.addWidget(self.status_label)
        status_widget = QtWidgets.QWidget()
        status_widget.setLayout(status_box)
        status_widget.setFixedWidth(self.COLUMN_WIDTHS[5])
        layout.addWidget(status_widget)

    def update_data(self, universe: Universe, used: int,
                    selected: bool, sent: int = None) -> None:
        self.name_label.setText(universe.name or QCoreApplication.translate(
            "ConfigurationTab", "Universe {0}").format(universe.id))
        protocol = universe.output.get("plugin", "E1.31")
        self.output_chip.setText(protocol.upper())
        self.destination_label.setText(destination_summary(universe, sent))
        self.destination_label.setToolTip(self.destination_label.text())
        self.used_label.setText(f"{used}/512")
        self.channel_bar.set_state(used / 512.0, selected)
        self.export_mark.setVisible(export_only(universe))
        self.status_dot.set_ok(is_ready(universe, sent))
        status, why = universe_status(universe, sent)
        self.status_label.setText(status)
        self.status_label.setToolTip(why)
        self.set_selected(selected)

    def set_selected(self, selected: bool) -> None:
        self.setProperty("selected", "true" if selected else "false")
        self.output_chip.setProperty("active",
                                     "true" if selected else "false")
        for widget in (self, self.output_chip):
            style = widget.style()
            if style:
                style.unpolish(widget)
                style.polish(widget)

    def mousePressEvent(self, event):
        self.clicked.emit(self.universe_id)
        event.accept()

    def contextMenuEvent(self, event):
        # Right-click a card: Add / Remove-this-universe menu. Accept the
        # event so it does not also bubble up to the list's own add menu.
        self.context_requested.emit(self.universe_id, event.globalPos())
        event.accept()


class ConfigurationTab(BaseTab):
    """Universe configuration: card list + inspector (North Star 1d)."""

    def __init__(self, config: Configuration, parent=None):
        self._selected_id = None
        self._cards = {}
        #: {type: parameters} of the selected universe, while its panel is
        #: open: a look at another type does not cost the typed address.
        self._left_types = {}
        super().__init__(config, parent)

    # ------------------------------------------------------------------
    # UI construction
    # ------------------------------------------------------------------
    def setup_ui(self):
        from gui.typography import DisplayLabel, MicroLabel, display_font

        main_layout = QtWidgets.QVBoxLayout(self)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        # 38px action strip matching the Fixtures tab, so the accent
        # "+ ADD ..." button lands in the exact same spot when switching
        # between the two tabs. No tab title: the shell subnav names the
        # screen (reference 03).
        strip = QtWidgets.QWidget()
        strip.setFixedHeight(ACTION_STRIP_HEIGHT)
        strip_row = QtWidgets.QHBoxLayout(strip)
        strip_row.setContentsMargins(16, 0, 16, 0)
        strip_row.setSpacing(12)
        strip_row.addStretch(1)

        # No manual "UPDATE CONFIG" button: inspector edits write through
        # live, and unsaved changes are autosaved for crash recovery, so
        # there is nothing to push by hand. Ctrl+S writes the project file.
        self.add_universe_btn = QtWidgets.QPushButton(QCoreApplication.translate(
            "ConfigurationTab", "+ ADD UNIVERSE"))
        self.add_universe_btn.setProperty("role", "cta-accent")
        self.add_universe_btn.setFont(display_font(11, QFont.Weight.Bold,
                                                   tracking_em=0.08))
        self.add_universe_btn.setToolTip(QCoreApplication.translate(
            "ConfigurationTab", "Add Universe"))
        self.add_universe_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        strip_row.addWidget(self.add_universe_btn)
        main_layout.addWidget(strip)

        # Body + status strip carry the tab's inner margins.
        content = QtWidgets.QWidget()
        content_layout = QtWidgets.QVBoxLayout(content)
        content_layout.setContentsMargins(16, 10, 16, 12)
        content_layout.setSpacing(10)

        body = QtWidgets.QHBoxLayout()
        body.setSpacing(16)

        # -- Left: mono header + card list ------------------------------
        list_column = QtWidgets.QVBoxLayout()
        list_column.setSpacing(0)

        header_row = QtWidgets.QHBoxLayout()
        header_row.setContentsMargins(16, 0, 16, 8)
        header_row.setSpacing(12)
        widths = UniverseRowCard.COLUMN_WIDTHS
        for text, width in (
                (QCoreApplication.translate("ConfigurationTab", "UNI"), widths[0]),
                (QCoreApplication.translate("ConfigurationTab", "NAME"), widths[1]),
                (QCoreApplication.translate("ConfigurationTab", "OUTPUT"), widths[2]),
                (QCoreApplication.translate("ConfigurationTab", "DESTINATION"), -1),
                (QCoreApplication.translate("ConfigurationTab", "CHANNELS USED"), widths[4]),
                (QCoreApplication.translate("ConfigurationTab", "STATUS"), widths[5]),
        ):
            label = MicroLabel(text, point_size=8, tracking_em=0.1)
            if width > 0:
                label.setFixedWidth(width)
                header_row.addWidget(label)
            else:
                header_row.addWidget(label, 1)
        list_column.addLayout(header_row)

        self.card_container = QtWidgets.QVBoxLayout()
        self.card_container.setSpacing(0)
        cards_host = QtWidgets.QWidget()
        # Right-click empty list space to add a universe (cards handle
        # their own right-click for the per-card menu).
        self.card_list_host = cards_host
        cards_host.setContextMenuPolicy(
            Qt.ContextMenuPolicy.CustomContextMenu)
        cards_host.customContextMenuRequested.connect(
            self._show_list_context_menu)
        cards_layout = QtWidgets.QVBoxLayout(cards_host)
        cards_layout.setContentsMargins(0, 0, 0, 0)
        cards_layout.addLayout(self.card_container)
        cards_layout.addStretch(1)
        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        scroll.setWidget(cards_host)
        list_column.addWidget(scroll, 1)

        body.addLayout(list_column, 1)

        # -- Right: inspector -------------------------------------------
        body.addWidget(self._build_inspector())
        content_layout.addLayout(body, 1)
        content_layout.addWidget(self._build_status_strip())
        main_layout.addWidget(content, 1)

        self.update_from_config()

    def _build_inspector(self) -> QtWidgets.QWidget:
        from gui.typography import (
            DisplayLabel, MicroLabel, display_font, mono_font,
        )

        panel = QtWidgets.QWidget()
        panel.setObjectName("UniverseInspector")
        panel.setProperty("role", "inspector")
        panel.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        panel.setFixedWidth(INSPECTOR_WIDTH)
        layout = QtWidgets.QVBoxLayout(panel)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(10)

        # Reference: display-caps "U1 · MAIN RIG" heading.
        self.inspector_title = DisplayLabel(QCoreApplication.translate(
            "ConfigurationTab", "Universe"), point_size=13,
                                            weight=QFont.Weight.Bold,
                                            tracking_em=0.05)
        layout.addWidget(self.inspector_title)

        layout.addWidget(MicroLabel(QCoreApplication.translate(
            "ConfigurationTab", "Name"), point_size=8, tracking_em=0.1))
        self.name_edit = QtWidgets.QLineEdit()
        self.name_edit.textEdited.connect(self._on_name_edited)
        layout.addWidget(self.name_edit)

        type_row = QtWidgets.QHBoxLayout()
        type_row.addWidget(MicroLabel(QCoreApplication.translate(
            "ConfigurationTab", "Output type"), point_size=8,
                                      tracking_em=0.1))
        type_row.addStretch(1)
        export_note = QtWidgets.QLabel(QCoreApplication.translate(
            "ConfigurationTab", "E1.31, DMX USB: QLC+ export only"))
        export_note.setObjectName("UniverseExportNote")
        export_note.setFont(mono_font(8))
        type_row.addWidget(export_note)
        layout.addLayout(type_row)
        chips_row = QtWidgets.QHBoxLayout()
        chips_row.setSpacing(4)
        self.protocol_buttons = {}
        group = self._protocol_group = QtWidgets.QButtonGroup(panel)
        group.setExclusive(True)
        for protocol in PROTOCOLS:
            button = QtWidgets.QPushButton(protocol.upper())
            button.setCheckable(True)
            button.setProperty("role", "output-select")
            button.setFont(mono_font(8, tracking_em=0.05))
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setToolTip(QCoreApplication.translate(
                "ConfigurationTab", "Sent by the app, and in the QLC+ export.")
                if protocol == "ArtNet" else QCoreApplication.translate(
                    "ConfigurationTab",
                    "QLC+ export only: the app itself sends ArtNet."))
            button.clicked.connect(
                lambda _=False, p=protocol: self._on_protocol_selected(p))
            group.addButton(button)
            chips_row.addWidget(button)
            self.protocol_buttons[protocol] = button
        layout.addLayout(chips_row)

        # Per-protocol parameter pages
        self.param_stack = QtWidgets.QStackedWidget()

        # ArtNet page
        artnet_page = QtWidgets.QWidget()
        artnet_form = QtWidgets.QFormLayout(artnet_page)
        artnet_form.setContentsMargins(0, 4, 0, 0)
        self.artnet_ip = QtWidgets.QLineEdit()
        self.artnet_subnet = QtWidgets.QLineEdit()
        self.artnet_universe = QtWidgets.QLineEdit()
        self.artnet_ip.setPlaceholderText(QCoreApplication.translate(
            "ConfigurationTab", "none: whole network"))
        artnet_form.addRow(QCoreApplication.translate(
            "ConfigurationTab", "Target IP"), self.artnet_ip)
        artnet_form.addRow(QCoreApplication.translate(
            "ConfigurationTab", "Net"), self.artnet_subnet)
        artnet_form.addRow(QCoreApplication.translate(
            "ConfigurationTab", "Universe (0-based)"), self.artnet_universe)
        # Output rate is a real constant of the ArtNet sender, not a
        # setting: show it as a read-only readout (reference RATE cell).
        from utils.artnet.sender import ArtNetSender
        self.artnet_rate = QtWidgets.QLabel(
            f"{ArtNetSender.MAX_SEND_RATE_HZ} Hz")
        self.artnet_rate.setFont(mono_font(9))
        self.artnet_rate.setToolTip(
            QCoreApplication.translate(
                "ConfigurationTab",
                "ArtNet output is rate limited to {0} Hz (fixed).").format(
                    ArtNetSender.MAX_SEND_RATE_HZ))
        artnet_form.addRow(QCoreApplication.translate(
            "ConfigurationTab", "Rate"), self.artnet_rate)
        # "Broadcast" is the 255.255.255.255 target convention, not a
        # separate model field: the toggle just drives the IP.
        self.artnet_broadcast = QtWidgets.QCheckBox(QCoreApplication.translate(
            "ConfigurationTab", "Broadcast"))
        self.artnet_broadcast.setToolTip(
            QCoreApplication.translate(
                "ConfigurationTab",
                "Send to 255.255.255.255 so every node on the subnet "
                "receives the universe."))
        self.artnet_broadcast.toggled.connect(self._on_broadcast_toggled)
        artnet_form.addRow("", self.artnet_broadcast)
        self.artnet_subnet.setToolTip(
            QCoreApplication.translate(
                "ConfigurationTab",
                "ArtNet subnet, 0 if you are unsure. Each subnet counts "
                "16 universes: subnet 1 with universe 0 is sent as "
                "universe 16."))
        for edit, key in ((self.artnet_ip, "ip"),
                          (self.artnet_subnet, "subnet"),
                          (self.artnet_universe, "universe")):
            edit.textEdited.connect(
                lambda text, k=key: self._on_param_edited(k, text))
            # Not while typing: half an address may be somebody else's.
            edit.editingFinished.connect(self._sync_addresses)
        self.artnet_ip.textEdited.connect(
            lambda _: self._sync_broadcast_checkbox())
        self.param_stack.addWidget(artnet_page)

        # E1.31 page
        e131_page = QtWidgets.QWidget()
        e131_form = QtWidgets.QFormLayout(e131_page)
        e131_form.setContentsMargins(0, 4, 0, 0)
        self.e131_multicast = QtWidgets.QCheckBox(QCoreApplication.translate(
            "ConfigurationTab", "Multicast"))
        self.e131_multicast.setToolTip(
            QCoreApplication.translate(
                "ConfigurationTab",
                "E1.31 Multicast mode\nChecked: uses multicast IP "
                "(auto-calculated from universe)\n"
                "Unchecked: uses unicast IP (manual entry)"))
        self.e131_multicast.toggled.connect(self._on_multicast_toggled)
        e131_form.addRow("", self.e131_multicast)
        self.e131_ip = QtWidgets.QLineEdit()
        self.e131_port = QtWidgets.QLineEdit()
        self.e131_universe = QtWidgets.QLineEdit()
        e131_form.addRow(QCoreApplication.translate(
            "ConfigurationTab", "IP address"), self.e131_ip)
        e131_form.addRow(QCoreApplication.translate(
            "ConfigurationTab", "Port"), self.e131_port)
        e131_form.addRow(QCoreApplication.translate(
            "ConfigurationTab", "Universe"), self.e131_universe)
        self.e131_ip.textEdited.connect(
            lambda text: self._on_param_edited("ip", text))
        self.e131_port.textEdited.connect(
            lambda text: self._on_param_edited("port", text))
        self.e131_universe.textEdited.connect(self._on_e131_universe_edited)
        self.param_stack.addWidget(e131_page)

        # DMX USB page
        usb_page = QtWidgets.QWidget()
        usb_form = QtWidgets.QVBoxLayout(usb_page)
        usb_form.setContentsMargins(0, 4, 0, 0)
        self.device_combo = QtWidgets.QComboBox()
        self.device_combo.addItems(get_device_display_names())
        self.device_combo.currentTextChanged.connect(self._on_device_changed)
        usb_form.addWidget(self.device_combo)
        self.refresh_devices_btn = QtWidgets.QPushButton(QCoreApplication.translate(
            "ConfigurationTab", "Refresh devices"))
        self.refresh_devices_btn.setToolTip(QCoreApplication.translate(
            "ConfigurationTab", "Refresh USB DMX device list"))
        usb_form.addWidget(self.refresh_devices_btn)
        usb_form.addStretch(1)
        self.param_stack.addWidget(usb_page)

        layout.addWidget(self.param_stack)

        # Info explainer (reference: info-blue left bar). Only meaningful
        # for ArtNet's 0-based numbering, so it hides on other protocols.
        self.numbering_hint = QtWidgets.QLabel(
            QCoreApplication.translate(
                "ConfigurationTab",
                "ArtNet universe numbering is 0-based to match the wire "
                "protocol. QLC+ shows this universe as \"1\"."))
        self.numbering_hint.setProperty("role", "hint-info")
        self.numbering_hint.setWordWrap(True)
        hint_font = self.numbering_hint.font()
        hint_font.setPointSize(8)
        self.numbering_hint.setFont(hint_font)
        layout.addWidget(self.numbering_hint)

        # Its counterpart for the types the app does not send.
        self.export_hint = QtWidgets.QLabel()
        self.export_hint.setProperty("role", "hint-info")
        self.export_hint.setWordWrap(True)
        self.export_hint.setFont(hint_font)
        layout.addWidget(self.export_hint)

        layout.addStretch(1)

        self.remove_universe_btn = QtWidgets.QPushButton(QCoreApplication.translate(
            "ConfigurationTab", "Delete Universe"))
        self.remove_universe_btn.setProperty(
            "role", "destructive-outline")
        layout.addWidget(self.remove_universe_btn)

        self._page_for = {"ArtNet": 0, "E1.31": 1, "DMX USB": 2}
        return panel

    def _build_status_strip(self) -> QtWidgets.QWidget:
        """Mono footer: universe count + how many have a destination."""
        from gui.typography import StatusLabel

        strip = QtWidgets.QWidget()
        row = QtWidgets.QHBoxLayout(strip)
        row.setContentsMargins(0, 0, 0, 0)
        self.status_line = StatusLabel()
        row.addWidget(self.status_line)
        row.addStretch(1)
        return strip

    def _refresh_status_strip(self) -> None:
        universes = getattr(self.config, "universes", {}) or {}
        ready = sum(1 for u in universes.values() if has_destination(u))
        total = len(universes)
        noun = QCoreApplication.translate(
            "ConfigurationTab", "UNIVERSE") if total == 1 else QCoreApplication.translate(
                "ConfigurationTab", "UNIVERSES")
        text = QCoreApplication.translate(
            "ConfigurationTab", "{0} {1} · {2} CONFIGURED").format(
                total, noun, ready)
        dark = sorted(self.config.dark_universes())
        if dark:
            text += " · " + QCoreApplication.translate(
                "ConfigurationTab",
                "{0} DELETED, ITS FIXTURES HAVE NO OUTPUT UNTIL YOU ADD IT "
                "AGAIN").format(f"U{dark[0]}")
        broadcast = broadcast_universes(self.config)
        if broadcast:
            text += " · " + QCoreApplication.translate(
                "ConfigurationTab",
                "{0} BROADCAST TO THE WHOLE NETWORK").format(
                    universe_list(broadcast))
        self.status_line.setText(text)
        self.status_line.setToolTip(text + "\n\n" + QCoreApplication.translate(
            "ConfigurationTab",
            "The app sends a universe without an ArtNet Target IP to every "
            "device in the network. Enter the address of its node to send it "
            "only there.") if broadcast else text)

    def connect_signals(self):
        self.add_universe_btn.clicked.connect(self._add_universe)
        self.remove_universe_btn.clicked.connect(self._remove_universe)
        self.refresh_devices_btn.clicked.connect(self._refresh_devices)

    # ------------------------------------------------------------------
    # Config <-> UI
    # ------------------------------------------------------------------
    def update_from_config(self):
        """Rebuild the card list from the configuration."""
        self._left_types = {}
        while self.card_container.count():
            item = self.card_container.takeAt(0)
            widget = item.widget()
            if widget:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()
        self._cards = {}

        universes = getattr(self.config, "universes", {}) or {}
        if self._selected_id not in universes:
            self._selected_id = min(universes) if universes else None

        for universe_id, universe in sorted(universes.items()):
            card = UniverseRowCard(universe_id)
            card.clicked.connect(self._on_card_clicked)
            card.context_requested.connect(self._show_card_context_menu)
            self.card_container.addWidget(card)
            self._cards[universe_id] = card
        self._refresh_cards()
        self._load_inspector()

    def _refresh_cards(self):
        sent = sent_numbers(self.config)
        for universe_id, card in self._cards.items():
            universe = self.config.universes.get(universe_id)
            if universe is None:
                continue
            card.update_data(universe, channels_used(self.config, universe_id),
                             universe_id == self._selected_id,
                             sent.get(universe_id))
        if hasattr(self, "status_line"):
            self._refresh_status_strip()

    def _selected_universe(self):
        if self._selected_id is None:
            return None
        return self.config.universes.get(self._selected_id)

    def _load_inspector(self):
        universe = self._selected_universe()
        enabled = universe is not None
        for widget in (self.name_edit, self.remove_universe_btn,
                       self.param_stack):
            widget.setEnabled(enabled)
        for button in self.protocol_buttons.values():
            button.setEnabled(enabled)
        if universe is None:
            self.inspector_title.setText(QCoreApplication.translate(
                "ConfigurationTab", "No universe"))
            self._empty_form()
            self.numbering_hint.setVisible(False)
            self.export_hint.setVisible(False)
            return

        # Reference heading: "U1 · MAIN RIG".
        name = universe.name or QCoreApplication.translate(
            "ConfigurationTab", "Universe {0}").format(universe.id)
        self.inspector_title.setText(f"U{universe.id} · {name}")
        protocol = universe.output.get("plugin", "E1.31")
        params = universe.output.get("parameters", {}) or {}

        self.name_edit.blockSignals(True)
        self.name_edit.setText(universe.name or QCoreApplication.translate(
            "ConfigurationTab", "Universe {0}").format(universe.id))
        self.name_edit.blockSignals(False)

        for name, button in self.protocol_buttons.items():
            button.blockSignals(True)
            button.setChecked(name == protocol)
            button.blockSignals(False)
        self.param_stack.setCurrentIndex(self._page_for.get(protocol, 1))

        # The 0-based-numbering explainer only applies to ArtNet.
        self.numbering_hint.setVisible(protocol == "ArtNet")
        self._refresh_export_hint(universe)

        if protocol == "ArtNet":
            self._set_text_silent(self.artnet_ip, params.get("ip", ""))
            self._set_text_silent(self.artnet_subnet, params.get("subnet", "0"))
            self._set_text_silent(self.artnet_universe,
                                  params.get("universe", "0"))
            self._sync_broadcast_checkbox()
            self.artnet_ip.setEnabled(not self.artnet_broadcast.isChecked())
        elif protocol == "E1.31":
            multicast = (params.get("multicast", "true") or
                         "true").lower() == "true"
            self.e131_multicast.blockSignals(True)
            self.e131_multicast.setChecked(multicast)
            self.e131_multicast.blockSignals(False)
            self._set_text_silent(self.e131_ip, params.get("ip", ""))
            self.e131_ip.setEnabled(not multicast)
            self._set_text_silent(self.e131_port, params.get("port", "5568"))
            self._set_text_silent(self.e131_universe,
                                  params.get("universe", "1"))
        else:  # DMX USB
            stored = params.get("device", "")
            self.device_combo.blockSignals(True)
            index = -1
            for i in range(self.device_combo.count()):
                if stored and stored in self.device_combo.itemText(i):
                    index = i
                    break
            if index >= 0:
                self.device_combo.setCurrentIndex(index)
            self.device_combo.blockSignals(False)

    def _empty_form(self) -> None:
        """No universe: nothing of the one before is left in the fields."""
        for edit in (self.name_edit, self.artnet_ip, self.artnet_subnet,
                     self.artnet_universe, self.e131_ip, self.e131_port,
                     self.e131_universe):
            self._set_text_silent(edit, "")
        for box in (self.artnet_broadcast, self.e131_multicast):
            box.blockSignals(True)
            box.setChecked(False)
            box.blockSignals(False)
        self._protocol_group.setExclusive(False)    # else one stays marked
        for button in self.protocol_buttons.values():
            button.setChecked(False)
        self._protocol_group.setExclusive(True)
        self.param_stack.setCurrentIndex(0)

    def _refresh_export_hint(self, universe: Universe) -> None:
        """Where the app sends a universe that is not ArtNet."""
        self.export_hint.setVisible(export_only(universe))
        ip = artnet_targets_from_config(self.config).get(
            universe.id, BROADCAST_IP)
        self.export_hint.setText(QCoreApplication.translate(
            "ConfigurationTab",
            "QLC+ export only. The app itself sends this universe as ArtNet "
            "to the whole network. Choose ArtNet to enter an address.")
            if ip == BROADCAST_IP else QCoreApplication.translate(
                "ConfigurationTab",
                "QLC+ export only. The app itself sends this universe as "
                "ArtNet to {0}.").format(ip))

    @staticmethod
    def _set_text_silent(edit: QtWidgets.QLineEdit, text: str) -> None:
        edit.blockSignals(True)
        edit.setText(text)
        edit.blockSignals(False)

    # ------------------------------------------------------------------
    # Interaction
    # ------------------------------------------------------------------
    def _on_card_clicked(self, universe_id: int):
        if universe_id != self._selected_id:
            self._left_types = {}
        self._selected_id = universe_id
        self._refresh_cards()
        self._load_inspector()

    def _on_name_edited(self, text: str):
        universe = self._selected_universe()
        if universe is not None:
            universe.name = text
            self.inspector_title.setText(f"U{universe.id} · {text}")
            self._refresh_cards()

    def _on_protocol_selected(self, protocol: str):
        universe = self._selected_universe()
        if universe is None:
            return
        if universe.output.get("plugin") != protocol:
            node = self.config.node_for_new_universe(universe.id)
            left = universe.output.get("plugin", "E1.31")
            universe.output["plugin"] = protocol
            params = universe.output.setdefault("parameters", {})
            self._left_types[left] = dict(params)
            params.clear()
            params.update(self._left_types.get(
                protocol, _PROTOCOL_DEFAULTS[protocol]))
            if protocol == "ArtNet" and protocol not in self._left_types:
                params["universe"] = str(max(0, universe.id - 1))
                params["ip"] = node
        self._load_inspector()
        self._refresh_cards()
        self._sync_addresses()

    def _on_param_edited(self, key: str, text: str):
        universe = self._selected_universe()
        if universe is not None:
            universe.output.setdefault("parameters", {})[key] = text
            self._refresh_cards()

    def _on_e131_universe_edited(self, text: str):
        universe = self._selected_universe()
        if universe is None:
            return
        params = universe.output.setdefault("parameters", {})
        params["universe"] = text
        if (params.get("multicast", "true") or "true").lower() == "true":
            try:
                number = int(text) if text else 1
            except ValueError:
                number = 1
            params["ip"] = f"239.255.{number >> 8}.{number & 0xFF}"
            self._set_text_silent(self.e131_ip, params["ip"])
        self._refresh_cards()

    def _on_broadcast_toggled(self, checked: bool):
        """Broadcast is the 255.255.255.255 target, not a model flag."""
        universe = self._selected_universe()
        if universe is None:
            return
        params = universe.output.setdefault("parameters", {})
        if checked:
            self._previous_unicast_ip = params.get("ip", "")
            params["ip"] = BROADCAST_IP
        elif params.get("ip") == BROADCAST_IP:
            params["ip"] = getattr(self, "_previous_unicast_ip", "") or ""
        self._set_text_silent(self.artnet_ip, params.get("ip", ""))
        self.artnet_ip.setEnabled(not checked)
        self._refresh_cards()
        self._sync_addresses()

    def _sync_broadcast_checkbox(self):
        """Keep the toggle honest when the IP is typed by hand."""
        is_broadcast = self.artnet_ip.text().strip() == BROADCAST_IP
        self.artnet_broadcast.blockSignals(True)
        self.artnet_broadcast.setChecked(is_broadcast)
        self.artnet_broadcast.blockSignals(False)

    def _on_multicast_toggled(self, checked: bool):
        universe = self._selected_universe()
        if universe is None:
            return
        params = universe.output.setdefault("parameters", {})
        params["multicast"] = str(checked).lower()
        if checked:
            try:
                number = int(params.get("universe", "1") or 1)
            except ValueError:
                number = 1
            params["ip"] = f"239.255.{number >> 8}.{number & 0xFF}"
            self._set_text_silent(self.e131_ip, params["ip"])
        self.e131_ip.setEnabled(not checked)
        self._refresh_cards()

    def _on_device_changed(self, display_name: str):
        universe = self._selected_universe()
        if universe is None:
            return
        port = get_device_port_by_display_name(display_name)
        universe.output.setdefault("parameters", {})["device"] = (
            port if port else display_name)
        self._refresh_cards()

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------
    def save_to_config(self):
        """Inspector edits write through immediately; this is kept for
        the gui.py save flow and just refreshes derived displays."""
        self._refresh_cards()
        logger.info("Universe configuration updated")

    def _add_universe(self):
        """A new universe, or the lowest deleted one that still has
        fixtures: they get their output back. ArtNet, to the node of the
        one before; without one the address stays empty."""
        dark = self.config.dark_universes()
        existing = list(self.config.universes.keys()) or [0]
        universe_id = min(dark) if dark else max(existing) + 1
        node = self.config.node_for_new_universe(universe_id)
        self.config.universes[universe_id] = Universe(
            id=universe_id,
            name=f"Universe {universe_id}",
            output={
                'plugin': 'ArtNet',
                'line': '0',
                'parameters': {**_PROTOCOL_DEFAULTS["ArtNet"], 'ip': node,
                               'universe': str(universe_id - 1)},
            },
        )
        self._selected_id = universe_id
        self.update_from_config()
        self._sync_output()

    def _sync_output(self):
        """The running output follows an added or deleted universe."""
        sync = getattr(self.window(), "sync_output_rig", None)
        if sync is not None:
            sync()

    def _sync_addresses(self):
        """The running output follows a changed address or number."""
        follow = getattr(self.window(), "follow_output_addresses", None)
        if follow is not None:
            follow()

    def _remove_universe(self):
        """The inspector's Remove button: drops the selected universe."""
        self._remove_universe_by_id(self._selected_id)

    def _remove_universe_by_id(self, universe_id):
        """Drop one universe by id (shared by the button and the
        right-click menu). No-op when it is missing/None.

        If fixtures are still patched to it, confirm first: removing the
        universe leaves those fixtures with no output. An empty universe
        is removed without a prompt (matches the plain delete)."""
        if universe_id is None or universe_id not in self.config.universes:
            return
        patched = fixtures_on_universe(self.config, universe_id)
        if patched and not self._confirm_remove_with_fixtures(
                universe_id, len(patched)):
            return
        self.config.remove_universe(universe_id)
        if self._selected_id == universe_id:
            self._selected_id = None
        self.update_from_config()
        self._sync_output()

    def _confirm_remove_with_fixtures(self, universe_id: int,
                                      count: int) -> bool:
        """Ask before removing a universe that still has fixtures on it.
        Returns True to proceed. Defaults to No (the safe choice)."""
        # Whole singular and plural templates: German changes the verb
        # with the count (ist / sind), so a shared template with a
        # translated noun reads wrong for one fixture.
        if count == 1:
            text = QCoreApplication.translate(
                "ConfigurationTab",
                "Universe {0} still has 1 fixture patched to it. Deleting the "
                "universe leaves that fixture with no output.\n\n"
                "Delete it anyway?").format(universe_id)
        else:
            text = QCoreApplication.translate(
                "ConfigurationTab",
                "Universe {0} still has {1} fixtures patched to it. Deleting "
                "the universe leaves them with no output.\n\n"
                "Delete it anyway?").format(universe_id, count)
        resp = QtWidgets.QMessageBox.question(
            self, QCoreApplication.translate(
                "ConfigurationTab", "Delete universe"),
            text,
            QtWidgets.QMessageBox.StandardButton.Yes
            | QtWidgets.QMessageBox.StandardButton.No,
            QtWidgets.QMessageBox.StandardButton.No)
        return resp == QtWidgets.QMessageBox.StandardButton.Yes

    # ------------------------------------------------------------------
    # Right-click context menus (add / remove)
    # ------------------------------------------------------------------
    def _show_card_context_menu(self, universe_id: int,
                                global_pos: QtCore.QPoint):
        """Menu for a right-clicked card: select it, then offer Add and
        Remove-this-universe."""
        self._on_card_clicked(universe_id)
        self._exec_universe_menu(global_pos, universe_id)

    def _show_list_context_menu(self, pos: QtCore.QPoint):
        """Menu for empty list space: Add only (nothing to remove)."""
        global_pos = self.card_list_host.mapToGlobal(pos)
        self._exec_universe_menu(global_pos, None)

    def _exec_universe_menu(self, global_pos: QtCore.QPoint, universe_id):
        menu = QtWidgets.QMenu(self)
        menu.addAction(QCoreApplication.translate(
            "ConfigurationTab", "Add Universe"), self._add_universe)
        if universe_id is not None:
            menu.addAction(
                QCoreApplication.translate(
                    "ConfigurationTab", "Delete Universe"),
                lambda: self._remove_universe_by_id(universe_id))
        menu.exec(global_pos)

    def _refresh_devices(self):
        names = get_device_display_names()
        current = self.device_combo.currentText()
        self.device_combo.blockSignals(True)
        self.device_combo.clear()
        self.device_combo.addItems(names)
        index = self.device_combo.findText(current)
        if index >= 0:
            self.device_combo.setCurrentIndex(index)
        self.device_combo.blockSignals(False)
        logger.info("USB DMX device list refreshed")
