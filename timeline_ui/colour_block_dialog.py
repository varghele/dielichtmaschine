# timeline_ui/colour_block_dialog.py
# Dialog for editing colour sublane block parameters
# Simplified version with presets, hex picker, RGBW sliders, and optional color wheel

from typing import Optional

from PyQt6.QtWidgets import (QDialog, QButtonGroup, QVBoxLayout, QHBoxLayout, QFormLayout,
                             QGroupBox, QSlider, QSpinBox, QLabel,
                             QDialogButtonBox, QWidget, QPushButton,
                             QComboBox, QFrame, QGridLayout, QLineEdit,
                             QScrollArea, QSizePolicy)
from PyQt6.QtCore import (QByteArray, QT_TRANSLATE_NOOP, QCoreApplication,
                          Qt)
from .fade_fields import FadeFields, beat_seconds
from PyQt6.QtGui import QColor, QPixmap
from config.models import ColourBlock, SavedLook
from effects.content import (CONTENT_LOOKS, PICTURE, PICTURE_MAX_BYTES, TEXT,
                             TEXT_MAX_LENGTH, TEXT_MIN_ROWS, PictureError,
                             look_content, read_picture)
from effects.timing import parse_speed
from utils import sublane_edit
from gui.dialog_buttons import dialog_buttons
from timeline_ui.dialog_values import changed_fields
from timeline_ui.look_preview import LookPreview
from gui.typography import mono_font
from gui.theme_style import active_tokens, ink_on

#: Longest name in the pool of texts and pictures.
POOL_NAME_LENGTH = 40

#: role combo sentinel labels (v1.5 palette roles). English sources,
#: translated where shown; the combo's itemData is the key ("" literal,
#: None new role), never the text.
LITERAL_LABEL = QT_TRANSLATE_NOOP("ColourBlockDialog",
                                  "Literal colour (no role)")
NEW_ROLE_LABEL = QT_TRANSLATE_NOOP("ColourBlockDialog", "New role...")


def rgbw_color(r: int, g: int, b: int, w: int) -> QColor:
    """How an RGBW value looks: the white channel lifts the RGB mix
    towards white."""
    factor = w / 255.0
    return QColor(*(min(255, int(c + (255 - c) * factor))
                    for c in (r, g, b)))


class ColorPreviewWidget(QFrame):
    """Widget showing color preview."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(60)
        self.setFrameShape(QFrame.Shape.Box)
        # Read once: only ever inside a modal dialog (exec'd), so no
        # theme switch can happen while it is open.
        self._border = active_tokens()["border"]
        self.setStyleSheet(
            f"background-color: #000000; border: 1px solid {self._border};")
        self._color = QColor(0, 0, 0)

    def set_color(self, color: QColor):
        """Update the preview color."""
        self._color = color
        self.setStyleSheet(
            f"background-color: {color.name()}; "
            f"border: 1px solid {self._border};")

    def color(self) -> QColor:
        return self._color


class ColorPresetButton(QPushButton):
    """Button for quick color selection.

    The fill is a *data* color (a standard light colour); only the
    neutral border comes from the active theme.
    """

    def __init__(self, name: str, color: QColor, parent=None):
        super().__init__(name, parent)
        self.color_value = color
        self.setFixedHeight(35)
        self.setMinimumWidth(70)
        # Read once: only ever inside a modal dialog (exec'd), so no
        # theme switch can happen while it is open.
        tokens = active_tokens()
        border = tokens["border"]
        accent = tokens["accent"]
        # Set button style with the color
        text_color = ink_on(color)
        self.setStyleSheet(f"""
            QPushButton {{
                background-color: {color.name()};
                color: {text_color};
                border: 1px solid {border};
                border-radius: 0px;
                font-weight: bold;
            }}
            QPushButton:hover {{
                border: 1px solid {accent};
            }}
            QPushButton:pressed {{
                border: 2px solid {accent};
            }}
        """)


class PaletteEditorDialog(QDialog):
    """Edit the song's colour palette (role -> RGB).

    Small role list with a swatch button per row (QColorDialog) plus
    add/remove. On accept it writes ``Song.palette`` and calls
    ``song.apply_palette()`` so every role-tagged block in the song
    re-resolves immediately - changing "primary" re-skins the whole
    song, which is the point of the indirection (v1.5 design doc 4.4).
    """

    def __init__(self, song, parent=None):
        super().__init__(parent)
        self.song = song
        self.setWindowTitle(QCoreApplication.translate("ColourBlockDialog", "Edit Palette"))
        self.setMinimumWidth(380)
        self._rows = []   # (name_edit, swatch_btn, remove_btn, container)

        layout = QVBoxLayout(self)
        hint = QLabel(
            QCoreApplication.translate(
                "ColourBlockDialog",
                "Roles resolve to colours per song. Blocks tagged with a "
                "role re-resolve when the palette changes; literal blocks "
                "are never touched."))
        hint.setWordWrap(True)
        layout.addWidget(hint)

        self._rows_layout = QVBoxLayout()
        self._rows_layout.setSpacing(4)
        layout.addLayout(self._rows_layout)

        add_btn = QPushButton(QCoreApplication.translate("ColourBlockDialog", "Add role"))
        add_btn.clicked.connect(lambda: self.add_role("", (255, 255, 255)))
        layout.addWidget(add_btn)
        layout.addStretch()

        buttons = dialog_buttons(self)
        layout.addWidget(buttons)

        for role, rgb in (song.palette or {}).items():
            self.add_role(role, tuple(rgb))

    # -- rows (plain methods so tests drive them without mouse events) --

    def add_role(self, name: str, rgb: tuple) -> int:
        """Append a role row; returns its index."""
        container = QWidget()
        row = QHBoxLayout(container)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)

        name_edit = QLineEdit(name)
        name_edit.setPlaceholderText(QCoreApplication.translate(
            "ColourBlockDialog",
            "role name (e.g. primary)"))
        row.addWidget(name_edit, 1)

        swatch = QPushButton()
        swatch.setFixedSize(48, 24)
        swatch.clicked.connect(lambda _=False, c=container:
                               self._pick_colour(c))
        row.addWidget(swatch)

        remove = QPushButton(QCoreApplication.translate("ColourBlockDialog", "Delete"))
        remove.setProperty("role", "destructive-outline")
        remove.clicked.connect(lambda _=False, c=container:
                               self._remove_row(c))
        row.addWidget(remove)

        self._rows_layout.addWidget(container)
        self._rows.append((name_edit, swatch, remove, container))
        self._set_swatch(swatch, rgb)
        return len(self._rows) - 1

    def _set_swatch(self, swatch: QPushButton, rgb: tuple) -> None:
        swatch.rgb = (int(rgb[0]), int(rgb[1]), int(rgb[2]))
        # Read once: only ever inside a modal dialog (exec'd), so no
        # theme switch can happen while it is open.
        border = active_tokens()["border"]
        swatch.setStyleSheet(
            f"QPushButton {{ background-color: "
            f"rgb({swatch.rgb[0]}, {swatch.rgb[1]}, {swatch.rgb[2]}); "
            f"border: 1px solid {border}; border-radius: 0px; }}")

    def set_role_color(self, index: int, rgb: tuple) -> None:
        self._set_swatch(self._rows[index][1], rgb)

    def remove_role(self, index: int) -> None:
        self._remove_row(self._rows[index][3])

    def _remove_row(self, container) -> None:
        for i, (_, _, _, c) in enumerate(self._rows):
            if c is container:
                self._rows.pop(i)
                self._rows_layout.removeWidget(container)
                container.deleteLater()
                return

    def _pick_colour(self, container) -> None:
        from PyQt6.QtWidgets import QColorDialog
        for name_edit, swatch, _, c in self._rows:
            if c is container:
                current = QColor(*swatch.rgb)
                color = QColorDialog.getColor(initial=current, parent=self)
                if color.isValid():
                    self._set_swatch(
                        swatch, (color.red(), color.green(), color.blue()))
                return

    def palette(self) -> dict:
        """Role -> [r, g, b] from the current rows (blank names skipped)."""
        result = {}
        for name_edit, swatch, _, _ in self._rows:
            role = name_edit.text().strip()
            if role:
                result[role] = list(swatch.rgb)
        return result

    def accept(self):
        """Write the palette to the song and re-resolve tagged blocks."""
        self.song.palette = self.palette()
        self.song.apply_palette()
        super().accept()


class ColourBlockDialog(QDialog):
    """Dialog for editing colour sublane block parameters.

    Simplified UI with:
    - A look over the lamps of the lane, or one colour for all
    - Quick preset buttons for standard colors
    - Hex color picker
    - RGBW sliders
    - Optional color wheel (if fixture supports it)
    """

    # Standard light color presets (name, R, G, B, W values). Names are
    # QT_TRANSLATE_NOOP-marked and translated on the preset buttons.
    PRESET_COLORS = [
        (QT_TRANSLATE_NOOP("ColourBlockDialog", "Red"), 255, 0, 0, 0),
        (QT_TRANSLATE_NOOP("ColourBlockDialog", "Green"), 0, 255, 0, 0),
        (QT_TRANSLATE_NOOP("ColourBlockDialog", "Blue"), 0, 0, 255, 0),
        # Use W channel for white
        (QT_TRANSLATE_NOOP("ColourBlockDialog", "White"), 0, 0, 0, 255),
        (QT_TRANSLATE_NOOP("ColourBlockDialog", "Amber"), 255, 100, 0, 0),
        ("UV", 75, 0, 130, 0),
        (QT_TRANSLATE_NOOP("ColourBlockDialog", "Lime"), 180, 255, 0, 0),
        (QT_TRANSLATE_NOOP("ColourBlockDialog", "Yellow"), 255, 255, 0, 0),
        (QT_TRANSLATE_NOOP("ColourBlockDialog", "Cyan"), 0, 255, 255, 0),
        (QT_TRANSLATE_NOOP("ColourBlockDialog", "Magenta"), 255, 0, 255, 0),
        (QT_TRANSLATE_NOOP("ColourBlockDialog", "Orange"), 255, 165, 0, 0),
        (QT_TRANSLATE_NOOP("ColourBlockDialog", "Pink"), 255, 105, 180, 0),
    ]

    def __init__(self, block: ColourBlock, color_wheel_options: list = None,
                 parent=None, song=None, has_rgb: bool = True, bpm=None,
                 grid=None, config=None):
        """Create the colour block dialog.

        Args:
            block: ColourBlock to edit
            color_wheel_options: Optional list of (name, dmx_value, hex_color) tuples
                                 from fixture definition. If provided, shows color wheel selector.
            parent: Parent widget
            song: Optional Song owning this block (v1.5 palette roles).
                  Provides the role list and enables EDIT PALETTE...;
                  without it, only literal + free-text roles work.
            has_rgb: Whether the fixtures have RGB channels. Without
                  them (wheel-only movers) the RGB / WHEEL switch is
                  locked to WHEEL.
            bpm: Tempo at the block start, for the fade beat hint and the
                  preview of a look.
            grid: The lane's grid (utils/matrix_grid.lane_surface) for the
                  preview of a look; None shows no preview.
            config: The project, for its pool of texts and pictures; None
                  hides the pool.
        """
        super().__init__(parent)
        self.block = block
        # Set by accept(): the fields it changed (sublane_edit.SublaneChange)
        self.applied_change = None
        self.bpm = bpm
        self.song = song
        self._second = None         # second colour of a look, if any
        self._picture = ""          # as stored, see effects/content.py
        self.color_wheel_options = color_wheel_options or []
        self.has_rgb = has_rgb
        self.config = config
        self.grid = grid if grid is not None and grid.cells else None

        self.setWindowTitle(QCoreApplication.translate("ColourBlockDialog", "Edit Colour Block"))
        self.setMinimumWidth(500)
        self.setMinimumHeight(650)

        self.setup_ui()
        self.load_current_values()
        self._update_preview_from_sliders()
        self._opened_with = self._shown_values()

    def setup_ui(self):
        main_layout = QVBoxLayout(self)

        # Create scroll area for the content
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll_widget = QWidget()
        layout = QVBoxLayout(scroll_widget)

        # Timing info (read-only display)
        timing_group = QGroupBox(QCoreApplication.translate("ColourBlockDialog", "Timing"))
        timing_layout = QFormLayout()

        self.start_label = QLabel()
        self.end_label = QLabel()
        self.duration_label = QLabel()
        timing_layout.addRow(QCoreApplication.translate("ColourBlockDialog", "Start:"), self.start_label)
        timing_layout.addRow(QCoreApplication.translate("ColourBlockDialog", "End:"), self.end_label)
        timing_layout.addRow(QCoreApplication.translate("ColourBlockDialog", "Duration:"), self.duration_label)

        # v1.7 edge fades (seconds; the beat hint is the block's start
        # tempo). Dragging the handles on the timeline edits the same.
        self.fade_fields = FadeFields(self.block)
        self.fade_in_spin = self.fade_fields.fade_in
        self.fade_out_spin = self.fade_fields.fade_out
        timing_layout.addRow(QCoreApplication.translate("ColourBlockDialog", "Fade in:"), self.fade_in_spin)
        timing_layout.addRow(QCoreApplication.translate("ColourBlockDialog", "Fade out:"), self.fade_out_spin)
        self.fade_hint_label = None
        beat = beat_seconds(self.bpm)
        if beat > 0:
            self.fade_hint_label = QLabel(QCoreApplication.translate(
                "ColourBlockDialog", "1 beat = {0} s").format(f"{beat:.2f}"))
            self.fade_hint_label.setProperty("role", "micro")
            timing_layout.addRow("", self.fade_hint_label)

        timing_group.setLayout(timing_layout)
        layout.addWidget(timing_group)

        layout.addWidget(self._look_group())

        # Color preview and hex picker
        preview_group = QGroupBox(QCoreApplication.translate("ColourBlockDialog", "Colour Preview"))
        preview_layout = QVBoxLayout()

        self.color_preview = ColorPreviewWidget()
        preview_layout.addWidget(self.color_preview)

        # Hex picker row
        hex_layout = QHBoxLayout()
        self.pick_color_btn = QPushButton(QCoreApplication.translate(
            "ColourBlockDialog",
            "Pick colour..."))
        self.pick_color_btn.clicked.connect(self._open_color_picker)
        self.hex_label = QLabel("#000000")
        self.hex_label.setFont(mono_font(11))
        hex_layout.addWidget(self.pick_color_btn)
        hex_layout.addWidget(self.hex_label)
        hex_layout.addStretch()
        preview_layout.addLayout(hex_layout)

        preview_group.setLayout(preview_layout)
        layout.addWidget(preview_group)

        # Palette role (v1.5): the block can carry a role instead of
        # being a pure literal; Song.apply_palette() re-resolves tagged
        # blocks when the palette changes.
        role_group = QGroupBox(QCoreApplication.translate("ColourBlockDialog", "Palette Role"))
        role_layout = QHBoxLayout()

        self.role_combo = QComboBox()
        self._rebuild_role_combo()
        self.role_combo.currentIndexChanged.connect(self._on_role_changed)
        role_layout.addWidget(self.role_combo, 1)

        self.new_role_edit = QLineEdit()
        self.new_role_edit.setPlaceholderText(QCoreApplication.translate(
            "ColourBlockDialog",
            "new role name"))
        self.new_role_edit.setVisible(False)
        role_layout.addWidget(self.new_role_edit, 1)

        self.edit_palette_btn = QPushButton(QCoreApplication.translate(
            "ColourBlockDialog",
            "Edit palette..."))
        self.edit_palette_btn.clicked.connect(self._edit_palette)
        if self.song is None:
            self.edit_palette_btn.setEnabled(False)
            self.edit_palette_btn.setToolTip(
                QCoreApplication.translate(
                    "ColourBlockDialog",
                    "The song owning this block could not be resolved; "
                    "roles can still be typed, the palette is edited from "
                    "the song's timeline."))
        role_layout.addWidget(self.edit_palette_btn)

        role_group.setLayout(role_layout)
        layout.addWidget(role_group)

        # Quick preset buttons
        preset_group = QGroupBox(QCoreApplication.translate("ColourBlockDialog", "Quick Presets"))
        preset_layout = QGridLayout()
        preset_layout.setSpacing(5)

        self.preset_buttons = []
        for i, (name, r, g, b, w) in enumerate(self.PRESET_COLORS):
            color = rgbw_color(r, g, b, w)
            btn = ColorPresetButton(QCoreApplication.translate("ColourBlockDialog", name), color)
            btn.clicked.connect(lambda checked, r=r, g=g, b=b, w=w: self._apply_preset(r, g, b, w))
            self.preset_buttons.append(btn)
            row = i // 4
            col = i % 4
            preset_layout.addWidget(btn, row, col)

        preset_group.setLayout(preset_layout)
        layout.addWidget(preset_group)

        # Color wheel (only if fixture has one)
        if self.color_wheel_options:
            wheel_group = QGroupBox(QCoreApplication.translate("ColourBlockDialog", "Colour Wheel"))
            wheel_layout = QFormLayout()

            # Explicit output mode (decision 2026-10-12): RGB drives the
            # colour mix and leaves the wheel / macro channel alone, WHEEL
            # sends the chosen slot. It used to be inferred (any wheel
            # option meant WHEEL), so an RGB edit on a par with a colour
            # macro played the macro colour instead.
            mode_row = QWidget()
            # The theme gives a segment no minimum height, so without this
            # the scrolled form presses the pair to 15 px.
            mode_row.setSizePolicy(QSizePolicy.Policy.Preferred,
                                   QSizePolicy.Policy.Fixed)
            mode_layout = QHBoxLayout(mode_row)
            mode_layout.setContentsMargins(0, 0, 0, 0)
            mode_layout.setSpacing(0)
            self.mode_group = QButtonGroup(self)
            self.mode_group.setExclusive(True)
            self.mode_rgb_btn = QPushButton("RGB")
            self.mode_wheel_btn = QPushButton(QCoreApplication.translate(
                "ColourBlockDialog",
                "WHEEL"))
            for idx, btn in enumerate((self.mode_rgb_btn, self.mode_wheel_btn)):
                btn.setCheckable(True)
                btn.setProperty("role", "segment")
                btn.setProperty("divider", "true" if idx else "false")
                btn.setFont(mono_font(8))
                self.mode_group.addButton(btn)
                mode_layout.addWidget(btn)
            mode_layout.addStretch()
            if not self.has_rgb:
                self.mode_rgb_btn.setEnabled(False)
                self.mode_rgb_btn.setToolTip(
                    QCoreApplication.translate(
                        "ColourBlockDialog",
                        "These fixtures have no RGB channels"))
            self.mode_wheel_btn.setChecked(True)
            wheel_layout.addRow(QCoreApplication.translate("ColourBlockDialog", "Output:"), mode_row)

            self.wheel_combo = QComboBox()
            for name, dmx_value, hex_color in self.color_wheel_options:
                self.wheel_combo.addItem(name, (dmx_value, hex_color))

            self.wheel_combo.currentIndexChanged.connect(self._on_wheel_changed)
            wheel_layout.addRow(QCoreApplication.translate("ColourBlockDialog", "Position:"), self.wheel_combo)

            wheel_group.setLayout(wheel_layout)
            layout.addWidget(wheel_group)

        # RGBW sliders
        rgbw_group = QGroupBox(QCoreApplication.translate("ColourBlockDialog", "RGBW Values"))
        rgbw_layout = QFormLayout()

        # Create sliders for R, G, B, W. The sliders adopt the themed
        # look (accent handle); the channel is named by the row label.
        self.sliders = {}
        for channel, label in [("red", QCoreApplication.translate("ColourBlockDialog", "Red")),
                               ("green", QCoreApplication.translate("ColourBlockDialog", "Green")),
                               ("blue", QCoreApplication.translate("ColourBlockDialog", "Blue")),
                               ("white", QCoreApplication.translate("ColourBlockDialog", "White"))]:
            row = QHBoxLayout()
            slider = QSlider(Qt.Orientation.Horizontal)
            slider.setRange(0, 255)

            spinbox = QSpinBox()
            spinbox.setRange(0, 255)
            spinbox.setFixedWidth(60)

            slider.valueChanged.connect(spinbox.setValue)
            spinbox.valueChanged.connect(slider.setValue)
            slider.valueChanged.connect(self._update_preview_from_sliders)

            row.addWidget(slider, 1)
            row.addWidget(spinbox)

            self.sliders[channel] = (slider, spinbox)
            rgbw_layout.addRow(f"{label}:", row)

        rgbw_group.setLayout(rgbw_layout)
        layout.addWidget(rgbw_group)

        # Add stretch to push content to top
        layout.addStretch()

        # Set up scroll area
        scroll.setWidget(scroll_widget)
        main_layout.addWidget(scroll)

        # Dialog buttons (outside scroll area)
        buttons = dialog_buttons(self)
        self.ok_button = buttons.button(QDialogButtonBox.StandardButton.Ok)
        main_layout.addWidget(buttons)

    # -- look (docs/matrix-plan.md, stage 4) ----------------------------------

    def _look_group(self) -> QGroupBox:
        """A plain colour, or a look that runs over the lane's lamps."""
        # Deferred: importing the gui tabs pulls in timeline_ui.
        from gui.tabs import live_tab
        from gui.tabs.live_tab import MATRIX_LOOKS, look_label

        group = QGroupBox(QCoreApplication.translate("ColourBlockDialog", "Look"))
        form = QFormLayout()
        self.look_combo = QComboBox()
        self.look_combo.addItem(QCoreApplication.translate(
            "ColourBlockDialog", "None, one colour for all"), "")
        for look_id, _label, hint in MATRIX_LOOKS + live_tab.CONTENT_LOOKS:
            self.look_combo.addItem(look_label(look_id), look_id)
            self.look_combo.setItemData(
                self.look_combo.count() - 1,
                QCoreApplication.translate("LiveTab", hint),
                Qt.ItemDataRole.ToolTipRole)
        self.look_combo.currentIndexChanged.connect(self._on_look_changed)
        form.addRow(QCoreApplication.translate("ColourBlockDialog", "Look:"), self.look_combo)

        self._add_content_rows(form)
        self._add_pool_row(form)

        self.speed_combo = QComboBox()
        self.speed_combo.addItems(["1/16", "1/8", "1/4", "1/2", "1", "2", "4", "8", "16"])
        self.speed_combo.currentIndexChanged.connect(self._refresh_look)
        self.speed_label = QLabel(QCoreApplication.translate("ColourBlockDialog", "Speed:"))
        form.addRow(self.speed_label, self.speed_combo)

        # The first colour is that of the block, below
        self.second_row = QWidget()
        row = QHBoxLayout(self.second_row)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        self.second_combo = QComboBox()
        self.second_combo.currentIndexChanged.connect(self._on_second_changed)
        row.addWidget(self.second_combo, 1)
        self.second_btn = QPushButton()
        self.second_btn.setFixedSize(60, 28)
        self.second_btn.setProperty("density", "compact")
        self.second_btn.setToolTip(QCoreApplication.translate(
            "ColourBlockDialog", "Choose the second colour"))
        self.second_btn.setAutoDefault(False)
        self.second_btn.clicked.connect(self._pick_second)
        row.addWidget(self.second_btn)
        self.second_label = QLabel()
        form.addRow(self.second_label, self.second_row)

        self.look_preview = None
        if self.grid is not None:
            self.look_preview = LookPreview(self.grid, self.bpm or 120.0)
            form.addRow(self.look_preview)
        self.look_hint = QLabel()
        self.look_hint.setProperty("role", "hint-info")
        self.look_hint.setWordWrap(True)
        form.addRow(self.look_hint)
        group.setLayout(form)
        return group

    # -- text and pictures (docs/matrix-plan.md, stage 6) ---------------------

    def _add_content_rows(self, form: QFormLayout) -> None:
        self.text_edit = QLineEdit()
        self.text_edit.setMaxLength(TEXT_MAX_LENGTH)
        self.text_edit.textChanged.connect(self._refresh_look)
        self.text_label = QLabel(QCoreApplication.translate("ColourBlockDialog", "Text:"))
        form.addRow(self.text_label, self.text_edit)

        self.picture_row = QWidget()
        row = QHBoxLayout(self.picture_row)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        self.picture_view = QLabel()
        self.picture_view.setFixedHeight(48)
        row.addWidget(self.picture_view)
        self.picture_btn = QPushButton(QCoreApplication.translate("ColourBlockDialog", "Browse..."))
        self.picture_btn.setAutoDefault(False)
        self.picture_btn.clicked.connect(self._browse_picture)
        row.addWidget(self.picture_btn)
        row.addStretch(1)
        self.picture_label = QLabel(QCoreApplication.translate("ColourBlockDialog", "Picture:"))
        form.addRow(self.picture_label, self.picture_row)

        self.fit_combo = QComboBox()
        self.fit_combo.addItem(QCoreApplication.translate(
            "ColourBlockDialog", "Fill, edges are cut off"), False)
        self.fit_combo.addItem(QCoreApplication.translate(
            "ColourBlockDialog", "Fit, the rest stays dark"), True)
        self.fit_combo.currentIndexChanged.connect(self._refresh_look)
        self.fit_label = QLabel(QCoreApplication.translate("ColourBlockDialog", "Size:"))
        form.addRow(self.fit_label, self.fit_combo)

        self.drift_combo = QComboBox()
        self.drift_combo.addItem(QCoreApplication.translate(
            "ColourBlockDialog", "Stands still"), False)
        self.drift_combo.addItem(QCoreApplication.translate(
            "ColourBlockDialog", "Drifts across"), True)
        self.drift_combo.currentIndexChanged.connect(self._on_look_changed)
        self.drift_label = QLabel(QCoreApplication.translate("ColourBlockDialog", "Motion:"))
        form.addRow(self.drift_label, self.drift_combo)

    def _add_pool_row(self, form: QFormLayout) -> None:
        """The texts and pictures saved in the project. Saving and deleting
        act at once, they are no part of the block."""
        self.pool_row = QWidget()
        row = QHBoxLayout(self.pool_row)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        self.pool_combo = QComboBox()
        self.pool_combo.setToolTip(QCoreApplication.translate(
            "ColourBlockDialog",
            "Texts and pictures of the pool are also on the Live tab and for "
            "MIDI boards"))
        self.pool_combo.activated.connect(self._load_from_pool)
        row.addWidget(self.pool_combo, 1)
        self.pool_save_btn = QPushButton(
            QCoreApplication.translate("ColourBlockDialog", "Save to pool..."))
        self.pool_save_btn.setAutoDefault(False)
        self.pool_save_btn.clicked.connect(self._save_to_pool)
        row.addWidget(self.pool_save_btn)
        self.pool_delete_btn = QPushButton(
            QCoreApplication.translate("ColourBlockDialog", "Delete"))
        self.pool_delete_btn.setProperty("role", "destructive-outline")
        self.pool_delete_btn.setAutoDefault(False)
        self.pool_delete_btn.clicked.connect(self._delete_from_pool)
        row.addWidget(self.pool_delete_btn)
        self.pool_label = QLabel(QCoreApplication.translate("ColourBlockDialog", "Pool:"))
        form.addRow(self.pool_label, self.pool_row)

    def shown_look(self) -> SavedLook:
        """The text or picture as chosen, as the pool keeps it."""
        look, content = self.look_combo.currentData(), self._shown_content()
        if look == TEXT:
            content = {"look_text": content["look_text"]}
        else:
            del content["look_text"]
        return SavedLook(look, self.speed_combo.currentText()
                         if self._look_moves() else "1", **content)

    def _refresh_pool(self, name: Optional[str] = None) -> None:
        """List the saved ones of the look, ``name`` chosen, else the one
        that is as in the dialog."""
        if self.config is None:
            return
        shown = self.shown_look()
        combo = self.pool_combo
        combo.clear()
        combo.addItem(QCoreApplication.translate("ColourBlockDialog", "Choose..."), None)
        for key, saved in self.config.look_pool.items():
            if saved.look == shown.look:
                combo.addItem(key, key)
                if name == key or name is None and saved == shown:
                    combo.setCurrentIndex(combo.count() - 1)
        combo.setEnabled(combo.count() > 1)
        self._refresh_pool_buttons()

    def _refresh_pool_buttons(self) -> None:
        self.pool_save_btn.setEnabled(bool(
            self._picture if self.look_combo.currentData() == PICTURE
            else self.text_edit.text().strip()))
        self.pool_delete_btn.setEnabled(
            self.pool_combo.currentData() is not None)

    def _load_from_pool(self, _index=0) -> None:
        name = self.pool_combo.currentData()
        saved = self.config.look_pool.get(name)
        if saved is not None:
            if self.speed_combo.findText(saved.effect_speed) < 0:
                self.speed_combo.addItem(saved.effect_speed)
            self.speed_combo.setCurrentText(saved.effect_speed)
            if saved.look == TEXT:
                self.text_edit.setText(saved.look_text)
            else:
                self.fit_combo.setCurrentIndex(int(saved.look_fit))
                self.drift_combo.setCurrentIndex(int(saved.look_drift))
                self.set_picture(saved.look_picture)
        self._refresh_pool_buttons()

    def _save_to_pool(self) -> None:
        from PyQt6.QtWidgets import QInputDialog
        name, ok = QInputDialog.getText(
            self, QCoreApplication.translate("ColourBlockDialog", "Save to Pool"),
            QCoreApplication.translate("ColourBlockDialog", "Name:"),
            text=self.pool_combo.currentData()
            or self._shown_content()["look_text"].strip()[:POOL_NAME_LENGTH])
        if ok:
            self.save_to_pool(name)

    def save_to_pool(self, name: str) -> None:
        """Save what is shown as ``name``; asks before it replaces."""
        from PyQt6.QtWidgets import QMessageBox
        name = " ".join(name.split())[:POOL_NAME_LENGTH].strip()
        # As in _shown_content: the cut can leave half an emoji.
        name = name.encode("utf-8", "ignore").decode()
        if not name:
            return
        pool, saved = self.config.look_pool, self.shown_look()
        if pool.get(name, saved) != saved and QMessageBox.question(
                self, QCoreApplication.translate("ColourBlockDialog", "Replace in Pool?"),
                QCoreApplication.translate(
                    "ColourBlockDialog",
                    "'{0}' is already in the pool. Replace it, also on the "
                    "Live tab and on MIDI boards?").format(name),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No
                ) != QMessageBox.StandardButton.Yes:
            return
        # A new dict: the output thread reads this one.
        self.config.look_pool = {**pool, name: saved}
        self._refresh_pool(name)

    def _delete_from_pool(self) -> None:
        from PyQt6.QtWidgets import QMessageBox
        name = self.pool_combo.currentData()
        if name is None or QMessageBox.question(
                self, QCoreApplication.translate("ColourBlockDialog", "Delete from Pool?"),
                QCoreApplication.translate(
                    "ColourBlockDialog",
                    "Delete '{0}' from the pool? It also goes from the Live "
                    "tab and from MIDI boards. Blocks on the timeline keep "
                    "it.").format(name),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No
                ) != QMessageBox.StandardButton.Yes:
            return
        self.config.look_pool = {
            key: saved for key, saved in self.config.look_pool.items()
            if key != name}
        self._refresh_pool("")

    def _browse_picture(self):
        from PyQt6.QtWidgets import QFileDialog
        path, _ = QFileDialog.getOpenFileName(
            self, QCoreApplication.translate("ColourBlockDialog", "Choose a picture"), "",
            QCoreApplication.translate("ColourBlockDialog", "Pictures")
            + " (*.png *.jpg *.jpeg *.bmp *.gif *.webp)")
        if path:
            self.load_picture(path)

    def load_picture(self, path: str) -> None:
        """Take the picture into the block, or say why not."""
        from PyQt6.QtWidgets import QMessageBox
        try:
            self.set_picture(read_picture(path))
            return
        except PictureError as error:
            reason = error.reason
        if reason == "size":
            text = QCoreApplication.translate(
                "ColourBlockDialog",
                "The file is larger than {0} MB. Choose a smaller one."
                ).format(PICTURE_MAX_BYTES // 1_000_000)
        elif reason == "pixels":
            text = QCoreApplication.translate(
                "ColourBlockDialog",
                "The picture has too many pixels. Choose a smaller one.")
        else:
            text = QCoreApplication.translate(
                "ColourBlockDialog",
                "This file cannot be read as a picture.")
        QMessageBox.warning(
            self, QCoreApplication.translate("ColourBlockDialog", "Choose a picture"), text)

    def set_picture(self, data: str) -> None:
        """Show ``data`` (as stored in the block) as the chosen picture."""
        self._picture = data
        pixmap = QPixmap()
        if data:
            pixmap.loadFromData(QByteArray.fromBase64(data.encode("ascii", "replace")))
        self.picture_view.setVisible(not pixmap.isNull())
        if not pixmap.isNull():
            self.picture_view.setPixmap(pixmap.scaled(
                160, self.picture_view.height(),
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation))
        self._refresh_look()

    def _content_hint(self) -> str:
        """What to know about the text or picture; "" when nothing is."""
        look = self.look_combo.currentData()
        if look == TEXT:
            if self.grid is not None and self.grid.rows < TEXT_MIN_ROWS:
                return QCoreApplication.translate(
                    "ColourBlockDialog",
                    "Text cannot be read here. It needs {0} rows of lamps or "
                    "pixels, this lane has {1}."
                    ).format(TEXT_MIN_ROWS, self.grid.rows)
            if not self.text_edit.text().strip():
                return QCoreApplication.translate(
                    "ColourBlockDialog",
                    "Nothing written yet, the lamps show no letters.")
        elif look == PICTURE:
            if not self._picture:
                return QCoreApplication.translate(
                    "ColourBlockDialog",
                    "No picture chosen yet, the lamps stay dark.")
            return QCoreApplication.translate(
                "ColourBlockDialog",
                "A picture brings its own colours. A small copy of it is "
                "saved in the project.")
        return ""

    def _rebuild_second_combo(self, role: str, own: bool):
        """None + own colour + one entry per palette role. itemData: None,
        "" (own colour) or the role."""
        combo = self.second_combo
        roles = list((self.song.palette or {}).keys()) if self.song else []
        if role and role not in roles:
            roles.append(role)
        combo.blockSignals(True)
        combo.clear()
        combo.addItem(QCoreApplication.translate("ColourBlockDialog", "None, into dark"), None)
        combo.addItem(QCoreApplication.translate("ColourBlockDialog", "Own colour"), "")
        for name in roles:
            combo.addItem(name, name)
        combo.setCurrentIndex(
            2 + roles.index(role) if role else 1 if own else 0)
        combo.blockSignals(False)

    def second_colour(self):
        """(colour or None, role) of the look as chosen."""
        role = self.second_combo.currentData()
        if role is None:
            return None, ""
        rgb = self._palette_rgb(role) or self._second
        return (list(rgb) if rgb else None), role

    def _look_moves(self) -> bool:
        """Whether the look as chosen has a speed."""
        look = self.look_combo.currentData()
        return bool(look) and (
            look != PICTURE or self.drift_combo.currentData())

    def _on_look_changed(self, _index=0):
        look = self.look_combo.currentData()
        # A rainbow and a picture bring their colours
        two = bool(look) and look not in ("rainbow", PICTURE)
        moves = self._look_moves()
        for widget, shown in (
                (self.speed_label, moves), (self.speed_combo, moves),
                (self.look_preview, bool(look)),
                (self.text_label, look == TEXT),
                (self.text_edit, look == TEXT),
                *((widget, look == PICTURE) for widget in (
                    self.picture_label, self.picture_row, self.fit_label,
                    self.fit_combo, self.drift_label, self.drift_combo))):
            if widget is not None:
                widget.setVisible(shown)
        pool = self.config is not None and look in CONTENT_LOOKS
        self.pool_label.setVisible(pool)
        self.pool_row.setVisible(pool)
        self.second_label.setText(
            QCoreApplication.translate("ColourBlockDialog", "Background:")
            if look == TEXT else
            QCoreApplication.translate("ColourBlockDialog", "Second colour:"))
        self.second_label.setVisible(two)
        self.second_row.setVisible(two)
        self._refresh_look()
        if self.sender() is not self.drift_combo:
            self._refresh_pool()

    def _on_second_changed(self, _index=0):
        if self.second_combo.currentData() == "" and self._second is None:
            self._second = [255.0, 255.0, 255.0]
        self._refresh_look()

    def _pick_second(self):
        from PyQt6.QtWidgets import QColorDialog
        current = self.second_colour()[0] or (255, 255, 255)
        color = QColorDialog.getColor(
            initial=QColor(*(int(v) for v in current)), parent=self)
        if color.isValid():
            self.set_second([float(color.red()), float(color.green()),
                             float(color.blue())])

    def set_second(self, rgb, role: str = ""):
        """Show ``rgb`` (None: into dark) as the second colour."""
        self._second = list(rgb) if rgb else None
        self._rebuild_second_combo(role, rgb is not None)
        self._refresh_look()

    def _refresh_look(self, _index=0):
        """The second swatch, the hint and the preview, from the controls."""
        hint = self._content_hint()
        self.look_hint.setText(hint)
        self.look_hint.setVisible(bool(hint))
        self._refresh_pool_buttons()
        second, _role = self.second_colour()
        # Read once: only ever inside a modal dialog (exec'd), so no
        # theme switch can happen while it is open.
        fill = QColor(*(int(v) for v in second)).name() if second \
            else "transparent"
        self.second_btn.setStyleSheet(
            f"QPushButton {{ background-color: {fill}; "
            f"border: 1px solid {active_tokens()['border']}; }}")
        if self.look_preview is not None:
            first = self.color_preview.color()
            self.look_preview.show_look(
                self.look_combo.currentData(),
                (first.red(), first.green(), first.blue()), second,
                parse_speed(self.speed_combo.currentText()),
                look_content(ColourBlock(
                    0, 0, look=self.look_combo.currentData(),
                    **self._shown_content()), self.grid.rows, self.grid.cols))

    def _shown_content(self) -> dict:
        # The limit of the field can cut an emoji in two, and a file cannot
        # hold half of one.
        text = self.text_edit.text().encode("utf-8", "ignore").decode()
        return {"look_text": text,
                "look_picture": self._picture,
                "look_fit": self.fit_combo.currentData(),
                "look_drift": self.drift_combo.currentData()}

    # -- palette role (v1.5) ------------------------------------------------

    def _rebuild_role_combo(self, keep: str = None):
        """Literal + one entry per Song.palette key + New role...
        The block's own role is always listed (a role can outlive its
        palette entry). itemData carries the raw role; the New role
        sentinel carries None."""
        current = keep if keep is not None else self.block.palette_role
        roles = list((self.song.palette or {}).keys()) if self.song else []
        if current and current not in roles:
            roles.append(current)
        self.role_combo.blockSignals(True)
        self.role_combo.clear()
        self.role_combo.addItem(QCoreApplication.translate("ColourBlockDialog", LITERAL_LABEL), "")
        for role in roles:
            self.role_combo.addItem(role, role)
        self.role_combo.addItem(QCoreApplication.translate("ColourBlockDialog", NEW_ROLE_LABEL), None)
        index = self.role_combo.findData(current) if current else 0
        self.role_combo.setCurrentIndex(max(0, index))
        self.role_combo.blockSignals(False)

    def _on_role_changed(self):
        self.new_role_edit.setVisible(
            self.role_combo.currentData() is None)
        # Show the role's colour NOW. Picking "secondary" used to leave
        # the sliders on whatever the block already was, so the block
        # stayed white until the palette editor was next accepted - it
        # read as the role simply not working (reported 2026-08-09).
        rgb = self._palette_rgb(self.selected_role())
        if rgb is not None:
            self._apply_preset(rgb[0], rgb[1], rgb[2],
                               int(self.sliders["white"][0].value()))

    def _palette_rgb(self, role):
        """(r, g, b) for a role in the song's palette, else None."""
        if not role or self.song is None:
            return None
        rgb = (getattr(self.song, "palette", None) or {}).get(role)
        if not rgb or len(rgb) < 3:
            return None
        return int(rgb[0]), int(rgb[1]), int(rgb[2])

    def selected_role(self) -> str:
        """The role the dialog will write on accept ("" = literal)."""
        data = self.role_combo.currentData()
        if data is None:                       # New role... free text
            return self.new_role_edit.text().strip()
        return data

    def _edit_palette(self):
        """Open the song palette editor; on accept the song's palette
        is written and every role-tagged block re-resolved, so reload
        this block's (possibly rewritten) literals into the sliders."""
        if self.song is None:
            return
        dialog = PaletteEditorDialog(self.song, parent=self)
        if dialog.exec():
            self._rebuild_role_combo(keep=self.selected_role())
            self._on_role_changed()
            self.sliders["red"][0].setValue(int(self.block.red))
            self.sliders["green"][0].setValue(int(self.block.green))
            self.sliders["blue"][0].setValue(int(self.block.blue))
            _second, role = self.second_colour()
            self._rebuild_second_combo(role, self._second is not None
                                       and self.second_combo.currentData()
                                       is not None)
            self._refresh_look()

    def _apply_preset(self, r, g, b, w):
        """Apply a preset color to the sliders and update wheel position."""
        self.sliders["red"][0].setValue(r)
        self.sliders["green"][0].setValue(g)
        self.sliders["blue"][0].setValue(b)
        self.sliders["white"][0].setValue(w)

        # Also update wheel position to closest match (if wheel available)
        if self.color_wheel_options and hasattr(self, 'wheel_combo'):
            # For wheel matching, blend white into RGB (same as preview)
            # so that White preset (0,0,0,255) matches white on the wheel
            match_r, match_g, match_b = r, g, b
            if w > 0:
                factor = w / 255.0
                match_r = min(255, int(r + (255 - r) * factor))
                match_g = min(255, int(g + (255 - g) * factor))
                match_b = min(255, int(b + (255 - b) * factor))

            closest_index = self._find_closest_wheel_color(match_r, match_g, match_b)
            if closest_index >= 0:
                self.wheel_combo.blockSignals(True)
                self.wheel_combo.setCurrentIndex(closest_index)
                self.wheel_combo.blockSignals(False)

    def _find_closest_wheel_color(self, r: int, g: int, b: int) -> int:
        """Find the closest color wheel position to the given RGB values.

        Args:
            r, g, b: RGB values (0-255)

        Returns:
            Index of closest color in wheel_combo, or -1 if no wheel
        """
        if not self.color_wheel_options:
            return -1

        min_distance = float('inf')
        closest_index = 0

        for i, (name, dmx_value, hex_color) in enumerate(self.color_wheel_options):
            # Parse hex color to RGB
            if hex_color and hex_color.startswith('#'):
                try:
                    wheel_r = int(hex_color[1:3], 16)
                    wheel_g = int(hex_color[3:5], 16)
                    wheel_b = int(hex_color[5:7], 16)

                    # Calculate Euclidean distance
                    distance = ((r - wheel_r) ** 2 +
                               (g - wheel_g) ** 2 +
                               (b - wheel_b) ** 2) ** 0.5

                    if distance < min_distance:
                        min_distance = distance
                        closest_index = i
                except (ValueError, IndexError):
                    continue

        return closest_index

    def _on_wheel_changed(self, index):
        """Handle color wheel selection change."""
        if index >= 0 and self.color_wheel_options:
            dmx_value, hex_color = self.wheel_combo.currentData()
            if hex_color:
                # Update preview with wheel color
                color = QColor(hex_color)
                self.color_preview.set_color(color)
                self.hex_label.setText(hex_color.upper())
                # Also set RGB sliders to match
                self.sliders["red"][0].blockSignals(True)
                self.sliders["green"][0].blockSignals(True)
                self.sliders["blue"][0].blockSignals(True)
                self.sliders["red"][0].setValue(color.red())
                self.sliders["green"][0].setValue(color.green())
                self.sliders["blue"][0].setValue(color.blue())
                self.sliders["red"][0].blockSignals(False)
                self.sliders["green"][0].blockSignals(False)
                self.sliders["blue"][0].blockSignals(False)
                self._refresh_look()

    def _update_preview_from_sliders(self):
        """Update the color preview from current slider values."""
        r = self.sliders["red"][1].value()
        g = self.sliders["green"][1].value()
        b = self.sliders["blue"][1].value()
        w = self.sliders["white"][1].value()

        color = rgbw_color(r, g, b, w)
        self.color_preview.set_color(color)
        self.hex_label.setText(color.name().upper())
        self._refresh_look()

    def _open_color_picker(self):
        """Open system color picker dialog."""
        from PyQt6.QtWidgets import QColorDialog

        current_color = self.color_preview.color()
        color = QColorDialog.getColor(initial=current_color, parent=self)

        if color.isValid():
            # Apply picked color to sliders
            self.sliders["red"][0].setValue(color.red())
            self.sliders["green"][0].setValue(color.green())
            self.sliders["blue"][0].setValue(color.blue())
            # Reset white when picking a color
            self.sliders["white"][0].setValue(0)

            # Also update wheel position to closest match (if wheel available)
            if self.color_wheel_options and hasattr(self, 'wheel_combo'):
                closest_index = self._find_closest_wheel_color(color.red(), color.green(), color.blue())
                if closest_index >= 0:
                    self.wheel_combo.blockSignals(True)
                    self.wheel_combo.setCurrentIndex(closest_index)
                    self.wheel_combo.blockSignals(False)

    def load_current_values(self):
        """Load current block values into the dialog."""
        # Timing
        self.start_label.setText(f"{self.block.start_time:.2f}s")
        self.end_label.setText(f"{self.block.end_time:.2f}s")
        duration = self.block.end_time - self.block.start_time
        self.duration_label.setText(f"{duration:.2f}s")
        self.fade_fields.load()

        # Look (one this version does not know stays selected)
        if self.look_combo.findData(self.block.look) < 0:
            self.look_combo.addItem(self.block.look, self.block.look)
        if self.speed_combo.findText(self.block.effect_speed) < 0:
            self.speed_combo.addItem(self.block.effect_speed)
        self.look_combo.setCurrentIndex(
            self.look_combo.findData(self.block.look))
        self.speed_combo.setCurrentText(self.block.effect_speed)
        self.text_edit.setText(self.block.look_text)
        self.fit_combo.setCurrentIndex(int(self.block.look_fit))
        self.drift_combo.setCurrentIndex(int(self.block.look_drift))
        self.set_picture(self.block.look_picture)
        self.set_second(self.block.second_color, self.block.second_role)
        self._on_look_changed()

        # RGBW values
        self.sliders["red"][0].setValue(int(self.block.red))
        self.sliders["green"][0].setValue(int(self.block.green))
        self.sliders["blue"][0].setValue(int(self.block.blue))
        self.sliders["white"][0].setValue(int(self.block.white))

        # Color wheel (if available)
        if self.color_wheel_options and hasattr(self, 'wheel_combo'):
            self._show_slot()
            wheel_mode = (self.block.color_mode == "Wheel"
                          or not self.has_rgb)
            (self.mode_wheel_btn if wheel_mode
             else self.mode_rgb_btn).setChecked(True)

    def _show_slot(self):
        """Select the block's wheel slot. OK only writes changes, so a slot
        that is not the block's must not look chosen: a wheel block with a
        slot these fixtures do not have shows none, and an RGB block on
        wheel-only fixtures shows the slot closest to its colour."""
        wheel = self.block.color_mode == "Wheel"
        if not wheel and not self.has_rgb:
            index = self._find_closest_wheel_color(
                int(self.block.red), int(self.block.green),
                int(self.block.blue))
        else:
            index = next(
                (i for i in range(self.wheel_combo.count())
                 if self.wheel_combo.itemData(i)[0]
                 == self.block.color_wheel_position), -1 if wheel else 0)
        self.wheel_combo.setCurrentIndex(index)

    def _shown_values(self) -> dict:
        """What the dialog shows now; accept writes the differences to
        what it showed when it opened."""
        values = {channel: spinbox.value()
                  for channel, (_slider, spinbox) in self.sliders.items()}
        values["role"] = self.selected_role()
        values["look"] = self.look_combo.currentData()
        values["speed"] = self.speed_combo.currentText()
        values["content"] = self._shown_content()
        second, second_role = self.second_colour()
        values["second"] = (tuple(second) if second else None, second_role)
        if self.color_wheel_options:
            values["slot"] = self.wheel_combo.currentIndex()
            values["wheel"] = self.mode_wheel_btn.isChecked()
        return values

    def pending_values(self) -> dict:
        """Field name -> value the accept writes. The dialog cannot show
        everything a block can hold (another colour mode, a wheel slot
        these fixtures do not have, fractions), so what was not touched
        stays as it is."""
        shown = self._shown_values()
        changed = changed_fields(self._opened_with, shown)
        # Edge fades (v1.7); they clamp to the block together
        values = self.fade_fields.values()
        if not changed:
            return values

        values.update((channel, float(changed[channel]))
                      for channel in self.sliders if channel in changed)

        # A plain colour keeps nothing of a look it had, a look nothing of
        # the text or picture of another, a still picture no speed.
        if changed.keys() & {"look", "speed", "second", "content"}:
            look = shown["look"]
            second, second_role = shown["second"] if look else (None, "")
            values.update(
                look=look,
                effect_speed=shown["speed"] if self._look_moves() else "1",
                second_color=[float(v) for v in second] if second else None,
                second_role=second_role)
            content = shown["content"]
            values.update(
                look_text=content["look_text"] if look == TEXT else "",
                look_picture=content["look_picture"]
                if look == PICTURE else "",
                look_fit=look == PICTURE and content["look_fit"],
                look_drift=look == PICTURE and content["look_drift"])

        # Palette role. A role that RESOLVES wins over the sliders: the
        # block IS the role's colour, and the next Song.apply_palette()
        # (palette editor or morph) would overwrite the sliders anyway,
        # so letting them win here only shows a colour the block will
        # not keep. An unresolvable role (brand new, or one the palette
        # has no entry for) leaves the literals alone.
        role = shown["role"]
        values["palette_role"] = role
        rgb = self._palette_rgb(role)
        if rgb is not None:
            values.update(red=float(rgb[0]), green=float(rgb[1]),
                          blue=float(rgb[2]))

        # Colour mode: the explicit RGB / WHEEL switch decides. The slot
        # is kept either way, so switching back to WHEEL later finds it.
        was_wheel = self.block.color_mode == "Wheel"
        if shown.get("wheel"):
            values["color_mode"] = "Wheel"
        elif "wheel" in shown or changed.keys() & self.sliders.keys():
            values["color_mode"] = "RGB"
        if "slot" in changed or (shown.get("wheel") and not was_wheel):
            values["color_wheel_position"], _ = self.wheel_combo.currentData()
        return values

    def accept(self):
        """Write every field to the block in one change and close.

        The new values are built first and assigned together under
        TIMELINE_EDIT_LOCK (utils.sublane_edit.apply_fields), so a
        playback frame never renders a half-applied block. The fields
        that changed are kept as ``applied_change`` for the caller's
        one undo step (None when the accept changed nothing)."""
        self.applied_change = sublane_edit.apply_fields(
            self.block, self.pending_values())
        super().accept()
