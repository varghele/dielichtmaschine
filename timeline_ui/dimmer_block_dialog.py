# timeline_ui/dimmer_block_dialog.py
# Dialog for editing dimmer sublane block parameters

from PyQt6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QFormLayout,
                             QGroupBox, QSlider, QSpinBox,
                             QLabel, QDialogButtonBox, QCheckBox, QComboBox,
                             QScrollArea, QWidget, QFrame)
from PyQt6.QtCore import QCoreApplication, Qt
from .fade_fields import FadeFields, beat_seconds
from config.models import DimmerBlock
from effects.spread import TRAVELLING
from utils import sublane_edit
from gui.dialog_buttons import dialog_buttons
from gui.widgets.decimal_spin_box import DecimalSpinBox
from timeline_ui.dialog_values import link_slider, changed_fields


class DimmerBlockDialog(QDialog):
    """Dialog for editing dimmer sublane block parameters."""

    def __init__(self, block: DimmerBlock, parent=None, bpm=None):
        """Create the dimmer block dialog.

        Args:
            block: DimmerBlock to edit
            parent: Parent widget
            bpm: Tempo at the block start, for the fade beat hint
        """
        super().__init__(parent)
        self.block = block
        # Set by accept(): the fields it changed (sublane_edit.SublaneChange)
        self.applied_change = None
        self.bpm = bpm

        self.setWindowTitle(QCoreApplication.translate("DimmerBlockDialog", "Edit Dimmer Block"))
        self.setMinimumWidth(450)
        self.setMinimumHeight(550)

        self.setup_ui()
        self.load_current_values()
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
        timing_group = QGroupBox(QCoreApplication.translate("DimmerBlockDialog", "Timing"))
        timing_layout = QFormLayout()

        self.start_label = QLabel()
        self.end_label = QLabel()
        self.duration_label = QLabel()
        timing_layout.addRow(QCoreApplication.translate("DimmerBlockDialog", "Start:"), self.start_label)
        timing_layout.addRow(QCoreApplication.translate("DimmerBlockDialog", "End:"), self.end_label)
        timing_layout.addRow(QCoreApplication.translate("DimmerBlockDialog", "Duration:"), self.duration_label)

        # v1.7 edge fades (seconds; the beat hint is the block's start
        # tempo). Dragging the handles on the timeline edits the same.
        self.fade_fields = FadeFields(self.block)
        self.fade_in_spin = self.fade_fields.fade_in
        self.fade_out_spin = self.fade_fields.fade_out
        timing_layout.addRow(QCoreApplication.translate("DimmerBlockDialog", "Fade in:"), self.fade_in_spin)
        timing_layout.addRow(QCoreApplication.translate("DimmerBlockDialog", "Fade out:"), self.fade_out_spin)
        self.fade_hint_label = None
        beat = beat_seconds(self.bpm)
        if beat > 0:
            self.fade_hint_label = QLabel(QCoreApplication.translate(
                "DimmerBlockDialog", "1 beat = {0} s").format(f"{beat:.2f}"))
            self.fade_hint_label.setProperty("role", "micro")
            timing_layout.addRow("", self.fade_hint_label)

        timing_group.setLayout(timing_layout)
        layout.addWidget(timing_group)

        # Effect group
        effect_group = QGroupBox(QCoreApplication.translate("DimmerBlockDialog", "Effect"))
        effect_layout = QFormLayout()

        # Effect type selector
        self.effect_type_combo = QComboBox()
        self.effect_type_combo.addItems(["static", "stroke", "throb", "ping_pong", "chase", "wave", "waterfall", "fill", "random_stroke", "sparkle", "pulse", "strobe", "fade", "cascade", "heartbeat"])
        effect_layout.addRow(QCoreApplication.translate("DimmerBlockDialog", "Effect Type:"), self.effect_type_combo)

        # Effect speed selector
        self.effect_speed_combo = QComboBox()
        self.effect_speed_combo.addItems(["1/16", "1/8", "1/4", "1/2", "1", "2", "4", "8", "16"])
        self.effect_speed_combo.setCurrentText("1")
        effect_layout.addRow(QCoreApplication.translate("DimmerBlockDialog", "Speed:"), self.effect_speed_combo)

        # Direction selector (waterfall, fade)
        self.direction_combo = QComboBox()
        self.direction_combo.addItems(["down", "up", "in", "out"])
        self.direction_label = QLabel(QCoreApplication.translate("DimmerBlockDialog", "Direction:"))
        effect_layout.addRow(self.direction_label, self.direction_combo)

        # What a travelling effect runs along (docs/matrix-plan.md)
        self.spread_combo = QComboBox()
        for text, spread in (
                (QCoreApplication.translate("DimmerBlockDialog", "Along the fixtures"), "line"),
                (QCoreApplication.translate("DimmerBlockDialog", "By column"), "column"),
                (QCoreApplication.translate("DimmerBlockDialog", "By row"), "row"),
                (QCoreApplication.translate("DimmerBlockDialog", "Diagonal"), "diagonal"),
                (QCoreApplication.translate("DimmerBlockDialog", "From the centre"), "centre")):
            self.spread_combo.addItem(text, spread)
        self.spread_combo.setToolTip(QCoreApplication.translate(
            "DimmerBlockDialog",
            "Columns and rows follow the stage plan.\n"
            "Each pixel of a bar or panel counts."))
        self.spread_label = QLabel(QCoreApplication.translate("DimmerBlockDialog", "Runs:"))
        effect_layout.addRow(self.spread_label, self.spread_combo)

        self.mirror_check = QCheckBox(QCoreApplication.translate(
            "DimmerBlockDialog", "Both halves alike"))
        self.mirror_label = QLabel(QCoreApplication.translate("DimmerBlockDialog", "Mirror:"))
        effect_layout.addRow(self.mirror_label, self.mirror_check)

        self.blocks_spin = QSpinBox()
        self.blocks_spin.setRange(1, 16)
        self.blocks_spin.setToolTip(QCoreApplication.translate(
            "DimmerBlockDialog", "So many neighbours act as one"))
        self.blocks_label = QLabel(QCoreApplication.translate("DimmerBlockDialog", "Blocks of:"))
        effect_layout.addRow(self.blocks_label, self.blocks_spin)

        # Chase scope selector (chase)
        self.chase_scope_combo = QComboBox()
        self.chase_scope_combo.addItems(["fixture", "global"])
        self.chase_scope_label = QLabel(QCoreApplication.translate("DimmerBlockDialog", "Scope:"))
        self.chase_scope_combo.setToolTip(
            QCoreApplication.translate(
                "DimmerBlockDialog",
                "fixture: each fixture animates independently\n"
                "global: all fixtures treated as one continuous chain")
        )
        effect_layout.addRow(self.chase_scope_label, self.chase_scope_combo)

        # Phase offset per fixture (pulse)
        self.phase_offset_check = QCheckBox(QCoreApplication.translate(
            "DimmerBlockDialog",
            "Spread phase across fixtures"))
        self.phase_offset_check.setToolTip(
            QCoreApplication.translate(
                "DimmerBlockDialog",
                "When enabled, each fixture gets a phase offset\n"
                "creating a wave-like breathing effect across the group")
        )
        self.phase_offset_label = QLabel(QCoreApplication.translate(
            "DimmerBlockDialog",
            "Phase Offset:"))
        effect_layout.addRow(self.phase_offset_label, self.phase_offset_check)

        # Build fraction (cascade)
        self.build_fraction_spin = DecimalSpinBox()
        self.build_fraction_spin.setRange(0.1, 0.95)
        self.build_fraction_spin.setSingleStep(0.05)
        self.build_fraction_spin.setValue(0.7)
        self.build_fraction_spin.setToolTip(QCoreApplication.translate(
            "DimmerBlockDialog",
            "Portion of block spent building (rest is release)"))
        self.build_fraction_label = QLabel(QCoreApplication.translate(
            "DimmerBlockDialog",
            "Build Fraction:"))
        effect_layout.addRow(self.build_fraction_label, self.build_fraction_spin)

        # Connect effect type change to show/hide rudiment-specific controls
        self.effect_type_combo.currentTextChanged.connect(self._on_effect_type_changed)
        self.spread_combo.currentIndexChanged.connect(
            lambda _index: self._on_effect_type_changed(
                self.effect_type_combo.currentText()))

        effect_group.setLayout(effect_layout)
        layout.addWidget(effect_group)

        # Intensity group
        intensity_group = QGroupBox(QCoreApplication.translate("DimmerBlockDialog", "Intensity"))
        intensity_layout = QFormLayout()

        # Intensity slider
        intensity_widget = QHBoxLayout()
        self.intensity_slider = QSlider(Qt.Orientation.Horizontal)
        self.intensity_slider.setRange(0, 255)
        self.intensity_spinbox = QSpinBox()
        self.intensity_spinbox.setRange(0, 255)
        self.intensity_slider.valueChanged.connect(self.intensity_spinbox.setValue)
        self.intensity_spinbox.valueChanged.connect(self.intensity_slider.setValue)
        intensity_widget.addWidget(self.intensity_slider, 1)
        intensity_widget.addWidget(self.intensity_spinbox)
        intensity_layout.addRow(QCoreApplication.translate("DimmerBlockDialog", "Intensity:"), intensity_widget)

        # Percentage label
        self.intensity_percent_label = QLabel("100%")
        self.intensity_slider.valueChanged.connect(
            lambda v: self.intensity_percent_label.setText(f"{int(v/255*100)}%")
        )
        intensity_layout.addRow("", self.intensity_percent_label)

        intensity_group.setLayout(intensity_layout)
        layout.addWidget(intensity_group)

        # Strobe group
        strobe_group = QGroupBox(QCoreApplication.translate("DimmerBlockDialog", "Strobe"))
        strobe_layout = QFormLayout()

        # Strobe enable checkbox
        self.strobe_enabled = QCheckBox(QCoreApplication.translate(
            "DimmerBlockDialog",
            "Enable Strobe"))
        self.strobe_enabled.toggled.connect(self._on_strobe_toggled)
        strobe_layout.addRow(self.strobe_enabled)

        # Strobe speed
        strobe_widget = QHBoxLayout()
        self.strobe_slider = QSlider(Qt.Orientation.Horizontal)
        self.strobe_slider.setRange(0, 200)  # 0-20 Hz in 0.1 increments
        self.strobe_spinbox = DecimalSpinBox()
        self.strobe_spinbox.setRange(0.0, 20.0)
        self.strobe_spinbox.setSingleStep(0.5)
        self.strobe_spinbox.setSuffix(" Hz")
        link_slider(self.strobe_slider, self.strobe_spinbox, 10)
        strobe_widget.addWidget(self.strobe_slider, 1)
        strobe_widget.addWidget(self.strobe_spinbox)
        strobe_layout.addRow(QCoreApplication.translate("DimmerBlockDialog", "Speed:"), strobe_widget)

        strobe_group.setLayout(strobe_layout)
        layout.addWidget(strobe_group)

        # Iris group (for fixtures with iris)
        iris_group = QGroupBox(QCoreApplication.translate("DimmerBlockDialog", "Iris"))
        iris_layout = QFormLayout()

        iris_widget = QHBoxLayout()
        self.iris_slider = QSlider(Qt.Orientation.Horizontal)
        self.iris_slider.setRange(0, 255)
        self.iris_spinbox = QSpinBox()
        self.iris_spinbox.setRange(0, 255)
        self.iris_slider.valueChanged.connect(self.iris_spinbox.setValue)
        self.iris_spinbox.valueChanged.connect(self.iris_slider.setValue)
        iris_widget.addWidget(self.iris_slider, 1)
        iris_widget.addWidget(self.iris_spinbox)
        iris_layout.addRow(QCoreApplication.translate("DimmerBlockDialog", "Opening:"), iris_widget)

        # Percentage label
        self.iris_percent_label = QLabel("100%")
        self.iris_slider.valueChanged.connect(
            lambda v: self.iris_percent_label.setText(f"{int(v/255*100)}%")
        )
        iris_layout.addRow("", self.iris_percent_label)

        iris_group.setLayout(iris_layout)
        layout.addWidget(iris_group)

        # Add stretch to push content to top
        layout.addStretch()

        # Set up scroll area
        scroll.setWidget(scroll_widget)
        main_layout.addWidget(scroll)

        # Dialog buttons (outside scroll area)
        buttons = dialog_buttons(self)
        self.ok_button = buttons.button(QDialogButtonBox.StandardButton.Ok)
        main_layout.addWidget(buttons)

    def _on_effect_type_changed(self, effect_type):
        """Show/hide rudiment-specific controls based on selected effect type."""
        # Direction: visible for waterfall and fade
        show_direction = effect_type in ("waterfall", "fade")
        self.direction_label.setVisible(show_direction)
        self.direction_combo.setVisible(show_direction)
        if show_direction:
            # waterfall offers down/up, fade in/out. Repopulate only when
            # the item set changes and keep the current direction when the
            # new set has it: a clear() selects index 0, which reset a
            # loaded "out" / "up" to "in" / "down" on an untouched OK.
            items = ["down", "up"] if effect_type == "waterfall" else ["in", "out"]
            shown = [self.direction_combo.itemText(i)
                     for i in range(self.direction_combo.count())]
            if shown != items:
                current = self.direction_combo.currentText()
                self.direction_combo.clear()
                self.direction_combo.addItems(items)
                if current in items:
                    self.direction_combo.setCurrentText(current)

        # Direction over the grid: visible for the effects that travel
        travels = effect_type in TRAVELLING
        spread = self.spread_combo.currentData()
        over_grid = travels and spread != "line"
        self.spread_label.setVisible(travels)
        self.spread_combo.setVisible(travels)
        # Rings around the centre are alike on all sides already
        show_mirror = over_grid and spread != "centre"
        self.mirror_label.setVisible(show_mirror)
        self.mirror_check.setVisible(show_mirror)
        self.blocks_label.setVisible(over_grid)
        self.blocks_spin.setVisible(over_grid)

        # Chase scope: visible for chase; over the grid it is one chain
        show_scope = effect_type == "chase" and not over_grid
        self.chase_scope_label.setVisible(show_scope)
        self.chase_scope_combo.setVisible(show_scope)

        # Phase offset: visible for pulse; over the grid always on
        show_phase = effect_type == "pulse" and not over_grid
        self.phase_offset_label.setVisible(show_phase)
        self.phase_offset_check.setVisible(show_phase)

        # Build fraction: visible for cascade
        show_build = effect_type == "cascade"
        self.build_fraction_label.setVisible(show_build)
        self.build_fraction_spin.setVisible(show_build)

    def _on_strobe_toggled(self, enabled):
        """Handle strobe enable/disable."""
        self.strobe_slider.setEnabled(enabled)
        self.strobe_spinbox.setEnabled(enabled)
        if not enabled:
            self.strobe_spinbox.setValue(0)

    def load_current_values(self):
        """Load current block values into the dialog."""
        # Timing
        self.start_label.setText(f"{self.block.start_time:.2f}s")
        self.end_label.setText(f"{self.block.end_time:.2f}s")
        duration = self.block.end_time - self.block.start_time
        self.duration_label.setText(f"{duration:.2f}s")
        self.fade_fields.load()

        # Effect
        self.effect_type_combo.setCurrentText(self.block.effect_type)
        self.effect_speed_combo.setCurrentText(self.block.effect_speed)

        self.spread_combo.setCurrentIndex(max(
            0, self.spread_combo.findData(self.block.spread)))
        self.mirror_check.setChecked(self.block.spread_mirror)
        self.blocks_spin.setValue(self.block.spread_blocks)

        # Rudiment-specific parameters. First their controls: the effect
        # decides which directions there are to choose from.
        self._on_effect_type_changed(self.block.effect_type)
        direction = getattr(self.block, 'direction', 'down')
        self.direction_combo.setCurrentText(direction)
        chase_scope = getattr(self.block, 'chase_scope', 'fixture')
        self.chase_scope_combo.setCurrentText(chase_scope)
        phase_offset = getattr(self.block, 'phase_offset_per_fixture', False)
        self.phase_offset_check.setChecked(phase_offset)
        build_fraction = getattr(self.block, 'build_fraction', 0.7)
        self.build_fraction_spin.setValue(build_fraction)

        # Intensity
        self.intensity_slider.setValue(int(self.block.intensity))

        # Strobe
        if self.block.strobe_speed > 0:
            self.strobe_enabled.setChecked(True)
            self.strobe_spinbox.setValue(self.block.strobe_speed)
        else:
            self.strobe_enabled.setChecked(False)
            self._on_strobe_toggled(False)

        # Iris
        self.iris_slider.setValue(int(self.block.iris))

    def _shown_values(self) -> dict:
        """The block's fields as the dialog shows them now."""
        return {
            "effect_type": self.effect_type_combo.currentText(),
            "effect_speed": self.effect_speed_combo.currentText(),
            "direction": self.direction_combo.currentText(),
            "chase_scope": self.chase_scope_combo.currentText(),
            "phase_offset_per_fixture": self.phase_offset_check.isChecked(),
            "build_fraction": self.build_fraction_spin.value(),
            "spread": self.spread_combo.currentData(),
            "spread_mirror": self.mirror_check.isChecked(),
            "spread_blocks": self.blocks_spin.value(),
            "intensity": float(self.intensity_spinbox.value()),
            "strobe_speed": (self.strobe_spinbox.value()
                             if self.strobe_enabled.isChecked() else 0.0),
            "iris": float(self.iris_spinbox.value()),
        }

    def pending_values(self) -> dict:
        """Field name -> value the accept writes: what was changed, and
        the edge fades (which clamp to the block together, v1.7)."""
        return {**changed_fields(self._opened_with, self._shown_values()),
                **self.fade_fields.values()}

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
