# gui/screens/morph_screen.py
"""Tools > Morph to Venue: the full-window morph flow, hosted in the
main window's page_stack next to Home (v1.5b phase 4 rehosted
2026-07-16; frame per docs/design/screens/11-morph-wizard.html, board
per 15-morph-patch-flow-6d).

Formerly a modal QDialog (gui/dialogs/morph_wizard.py). A morph is an
iterative session - while patching you consult the Stage tab, the
timeline and the coverage checker - so the flow now lives on a screen:
the shell nav stays usable, navigating away KEEPS the in-progress
morph (Tools > Morph to Venue returns to it), and the patchbay gets
the whole window instead of a starved dialog.

Four steps over the tested engine in utils/morph - the screen holds no
compile logic of its own:

1. TARGET - pick the venue config (.lms / legacy .yaml). The source is
   the currently open project, passed in. LOAD PLAN... adopts an
   existing *.morphplan.yaml (the re-morph workflow); a hash mismatch
   against either config shows a non-blocking warning banner.
2. PATCH - wire the plan (gui/dialogs/morph_patchbay.py).
3. REVIEW - the completeness checker per song x target group x
   capability (gap rows highlighted as blocking warnings), the morph
   report from a DRY-RUN compile into a deep copy of the target, and
   the destroyed-hand-edits manifest when re-morphing.
4. COMMIT - applies for real (apply_morph force flow: the manifest is
   shown and explicitly confirmed), then offers "Save target as..."
   and "Save plan as...".

Isolation contract: the real target config object is mutated ONLY by
the commit button. Review compiles into a deep copy; discarding the
screen changes nothing. Saving stamps plan.source_hash / target_hash
via utils/morph/plan.config_hash so a changed rig invalidates visibly.

Exit contract (the modeless part): EXIT with a wired, uncommitted plan
asks KEEP (leave the screen alive in the stack; ``leave_requested``) or
DISCARD (``closed``); committed or empty flows close without asking.
The host owns teardown - it calls ``shutdown()`` before dropping the
widget. The host also owns staleness: a screen built for a config the
window no longer has must be discarded, not resumed (gui.py checks
``source_config is self.config`` on open).
"""

from __future__ import annotations

import copy
import datetime
import os
import shutil
import tempfile

from PyQt6 import QtCore, QtGui, QtWidgets
from PyQt6.QtCore import Qt, pyqtSignal, QCoreApplication, QT_TRANSLATE_NOOP

from utils import app_identity
from utils.morph import preview as morph_preview
from utils.morph.checker import group_capabilities
from utils.morph.compile import (_song_duration, apply_morph,
                                 compile_setlist, pending_destruction)
from utils.morph.plan import MorphPlan, PlanError, config_hash

from gui.dialogs.morph_patchbay import SUBLANE_LABELS, MorphPatchbay
from gui.theme_style import bind_style, token_color
from gui.typography import DisplayLabel
from gui.widgets.modern_table import apply_modern_table_style

# Module-level UI strings are only MARKED here (QT_TRANSLATE_NOOP) and
# translated where shown: a translate() at import time would run before
# the translator is installed.
PLAN_FILTER = QT_TRANSLATE_NOOP(
    "MorphScreen", "Morph plans (*.morphplan.yaml);;All files (*)")

PAGE_TARGET, PAGE_PATCHBAY, PAGE_REVIEW, PAGE_COMMIT = range(4)

STEP_TITLES = (QT_TRANSLATE_NOOP("MorphScreen", "1 · TARGET"),
               QT_TRANSLATE_NOOP("MorphScreen", "2 · PATCH"),
               QT_TRANSLATE_NOOP("MorphScreen", "3 · REVIEW"),
               QT_TRANSLATE_NOOP("MorphScreen", "4 · COMMIT"))

#: shown on a preview side whose render came back None
PREVIEW_UNAVAILABLE = QT_TRANSLATE_NOOP(
    "MorphScreen", "PREVIEW UNAVAILABLE (no GL / empty song)")

#: slider resolution: one tick = 0.1 s of show time
PREVIEW_TICKS_PER_SECOND = 10

#: seconds between rendered scrub frames (user call 2026-08-08). The
#: marginal cost of one more frame inside a batch is ~10 ms, so density
#: is nearly free; what costs is the forward pass to the LAST frame.
PREVIEW_STRIP_INTERVAL_S = 2.0


class _PreviewWorker(QtCore.QThread):
    """Run one preview render (utils/morph/preview.render_strip) off the
    GUI thread (each render is a full GL pass; the review page must
    never freeze on it)."""
    ok = QtCore.pyqtSignal(object)
    fail = QtCore.pyqtSignal(str)

    def __init__(self, fn, parent=None):
        super().__init__(parent)
        self._fn = fn

    def run(self):
        try:
            self.ok.emit(self._fn())
        except Exception as exc:   # a failed render must never kill the flow
            self.fail.emit(QCoreApplication.translate(
                "MorphScreen", "Preview render failed: {0}").format(exc))


def _config_summary(config, path: str = "") -> str:
    songs = len(getattr(config, "songs", {}) or {})
    parts = [QCoreApplication.translate(
        "MorphScreen", "{0} fixtures").format(len(config.fixtures)),
             QCoreApplication.translate(
                 "MorphScreen", "{0} groups").format(len(config.groups))]
    if songs:
        parts.append(QCoreApplication.translate(
            "MorphScreen", "{0} song(s)").format(songs))
    if path:
        parts.insert(0, os.path.basename(path))
    return " · ".join(parts)


class MorphScreen(QtWidgets.QWidget):
    """The morph flow as a page-stack screen. ``source_config`` is the
    open project (read only); the target config is loaded here and
    mutated only on commit - the host decides nothing, the save buttons
    write to disk."""

    #: navigate away, KEEP this screen's state (resume via Tools menu)
    leave_requested = pyqtSignal()
    #: the flow is over (committed-close or discard) - host tears down
    closed = pyqtSignal()

    def __init__(self, source_config, source_path: str = "", parent=None):
        super().__init__(parent)

        self.source_config = source_config
        self.source_path = source_path
        self.target_config = None
        self.target_path = ""
        self.plan = MorphPlan(name="morph")
        self.patchbay: MorphPatchbay | None = None
        self.committed = False
        self._dry_result = None
        self._dry_target = None        # the deep copy the dry run compiled into
        self._source_hash = None       # config_hash cache (stable per screen)
        self._target_hash = None
        self._preview_worker = None
        self._preview_dir = None       # scratch dir, created on first render
        #: rendered scrub strip for ONE song: {"song", "times", src, dst}
        self._preview_strip: dict = {}
        self._pending_strip: dict = {}
        #: path -> QPixmap, so scrubbing does not re-decode a PNG per tick
        self._preview_pixmaps: dict = {}

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(10)

        # Screen header: title, step rail, EXIT (replaces the dialog's
        # window chrome + Cancel button).
        header = QtWidgets.QHBoxLayout()
        header.setSpacing(16)
        header.addWidget(DisplayLabel(QCoreApplication.translate(
            "MorphScreen", "MORPH TO VENUE"), point_size=14))
        self._step_labels = []
        for title in STEP_TITLES:
            label = QtWidgets.QLabel(
                QCoreApplication.translate("MorphScreen", title))
            label.setStyleSheet("QLabel { padding: 2px 8px; }")
            self._step_labels.append(label)
            header.addWidget(label)
        header.addStretch(1)
        self.exit_btn = QtWidgets.QPushButton(QCoreApplication.translate(
            "MorphScreen", "Exit"))
        self.exit_btn.setToolTip(
            QCoreApplication.translate(
                "MorphScreen",
                "Leave the morph screen. A wired, uncommitted plan asks "
                "whether to keep it for later or discard it."))
        self.exit_btn.clicked.connect(self.request_exit)
        header.addWidget(self.exit_btn)
        layout.addLayout(header)

        # Non-blocking plan-vs-config warning (design: warn, never block).
        self.banner = QtWidgets.QLabel("")
        self.banner.setWordWrap(True)
        bind_style(self.banner, lambda t: (
            f"QLabel {{ color: {t['warning']};"
            f" border: 1px solid {t['warning']};"
            " padding: 6px 10px; }"))
        self.banner.setVisible(False)
        layout.addWidget(self.banner)

        self._stack = QtWidgets.QStackedWidget()
        self._stack.addWidget(self._build_target_page())
        self._stack.addWidget(self._build_patchbay_page())
        self._stack.addWidget(self._build_review_page())
        self._stack.addWidget(self._build_commit_page())
        layout.addWidget(self._stack, 1)

        row = QtWidgets.QHBoxLayout()
        self.back_btn = QtWidgets.QPushButton(QCoreApplication.translate(
            "MorphScreen", "Back"))
        self.back_btn.clicked.connect(self._go_back)
        row.addWidget(self.back_btn)
        row.addStretch(1)
        self.next_btn = QtWidgets.QPushButton(QCoreApplication.translate(
            "MorphScreen", "Next"))
        self.next_btn.setDefault(True)
        self.next_btn.clicked.connect(self._go_next)
        row.addWidget(self.next_btn)
        layout.addLayout(row)

        self._sync_buttons()

    # ── page 1: target ────────────────────────────────────────────────────

    def _build_target_page(self) -> QtWidgets.QWidget:
        page = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(page)
        layout.setSpacing(8)

        intro = QtWidgets.QLabel(
            QCoreApplication.translate(
                "MorphScreen",
                "Morph the open show onto another rig. Pick the venue's "
                "project; the patchbay wires each source lane stream onto the "
                "target groups. Nothing is written until you commit and save."))
        intro.setWordWrap(True)
        layout.addWidget(intro)

        cards = QtWidgets.QHBoxLayout()
        source_box = QtWidgets.QGroupBox(QCoreApplication.translate(
            "MorphScreen", "Source · the open project"))
        source_layout = QtWidgets.QVBoxLayout(source_box)
        self.source_label = QtWidgets.QLabel(
            _config_summary(self.source_config, self.source_path))
        self.source_label.setWordWrap(True)
        source_layout.addWidget(self.source_label)
        cards.addWidget(source_box, 1)

        target_box = QtWidgets.QGroupBox(QCoreApplication.translate(
            "MorphScreen", "Target · the venue rig"))
        target_layout = QtWidgets.QVBoxLayout(target_box)
        pick_row = QtWidgets.QHBoxLayout()
        self.target_edit = QtWidgets.QLineEdit()
        self.target_edit.setReadOnly(True)
        self.target_edit.setPlaceholderText(QCoreApplication.translate(
            "MorphScreen", "Choose a project file..."))
        browse = QtWidgets.QPushButton(QCoreApplication.translate(
            "MorphScreen", "Browse..."))
        browse.clicked.connect(self._browse_target)
        pick_row.addWidget(self.target_edit, 1)
        pick_row.addWidget(browse)
        target_layout.addLayout(pick_row)
        self.target_label = QtWidgets.QLabel(QCoreApplication.translate(
            "MorphScreen", "No target loaded."))
        self.target_label.setWordWrap(True)
        target_layout.addWidget(self.target_label)
        cards.addWidget(target_box, 1)
        layout.addLayout(cards)

        plan_row = QtWidgets.QHBoxLayout()
        load_plan = QtWidgets.QPushButton(QCoreApplication.translate(
            "MorphScreen", "Load Plan..."))
        load_plan.setToolTip(
            QCoreApplication.translate(
                "MorphScreen",
                "Adopt an existing *.morphplan.yaml - the re-morph workflow"))
        load_plan.clicked.connect(self._browse_plan)
        plan_row.addWidget(load_plan)
        self.plan_label = QtWidgets.QLabel(QCoreApplication.translate(
            "MorphScreen", "Plan: new (empty)"))
        plan_row.addWidget(self.plan_label, 1)
        layout.addLayout(plan_row)
        layout.addStretch(1)
        return page

    def _browse_target(self) -> None:
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, QCoreApplication.translate(
                "MorphScreen", "Choose Target Rig"), "",
            app_identity.project_open_filter())
        if not path:
            return
        from config.models import Configuration
        try:
            config = Configuration.load(path)
        except Exception as exc:
            QtWidgets.QMessageBox.warning(
                self, QCoreApplication.translate(
                    "MorphScreen", "Morph to Venue"),
                QCoreApplication.translate(
                    "MorphScreen", "Could not load {0}:\n{1}").format(
                        os.path.basename(path), exc))
            return
        self.set_target_config(config, path)

    def set_target_config(self, config, path: str = "") -> None:
        """Adopt the venue config (Browse and tests both land here)."""
        self.target_config = config
        self.target_path = path
        # Hash the target NOW: this pins the rig the plan is authored
        # against. Computed after commit it would hash the morphed
        # songs into the identity and every saved plan would read as
        # "rig changed" on its first re-morph.
        self._target_hash = config_hash(config)
        self.target_edit.setText(path)
        self.target_label.setText(_config_summary(config, path))
        # A fresh target invalidates any previous patchbay wiring UI;
        # the plan survives (its edges re-validate against the new rig).
        self.patchbay = MorphPatchbay(self.source_config, config,
                                      self.plan)
        holder = self._patchbay_holder.layout()
        while holder.count():
            item = holder.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
        holder.addWidget(self.patchbay)
        self._update_banner()
        self._sync_buttons()

    def _browse_plan(self) -> None:
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, QCoreApplication.translate(
                "MorphScreen", "Load Morph Plan"), "",
            QCoreApplication.translate("MorphScreen", PLAN_FILTER))
        if not path:
            return
        try:
            self.load_plan_file(path)
        except PlanError as exc:
            QtWidgets.QMessageBox.warning(self, QCoreApplication.translate(
                "MorphScreen", "Morph to Venue"), str(exc))

    def load_plan_file(self, path: str) -> None:
        """Adopt an existing plan file; hash mismatches warn, never
        block."""
        plan = MorphPlan.load(path)
        # Collapse a format-1 (lane-keyed) plan before the patchbay draws
        # it, so the user sees the rig-level wiring they will edit rather
        # than one wire per song.
        migrated = ""
        if plan.needs_migration() and self.source_config is not None:
            dropped = plan.migrate_legacy_edges(self.source_config)
            migrated = QCoreApplication.translate(
                "MorphScreen",
                ", migrated: {0} per-song duplicate(s) collapsed").format(
                    dropped)
        self.set_plan(plan)
        self.plan_label.setText(
            QCoreApplication.translate(
                "MorphScreen", "Plan: {0} ({1} edge(s){2})").format(
                    os.path.basename(path), len(plan.edges), migrated))

    def set_plan(self, plan: MorphPlan) -> None:
        """ONE plan object is shared by screen and patchbay - both
        mutate it, commit and save read it."""
        self.plan = plan
        if self.patchbay is not None:
            self.patchbay.load_plan(plan)
        self._update_banner()

    def _hash_of_source(self) -> str:
        if self._source_hash is None:
            self._source_hash = config_hash(self.source_config)
        return self._source_hash

    def _hash_of_target(self) -> str:
        if self._target_hash is None:
            self._target_hash = config_hash(self.target_config)
        return self._target_hash

    def _update_banner(self) -> None:
        stale = []
        if self.plan.source_hash and \
                self.plan.source_hash != self._hash_of_source():
            stale.append("source")
        if self.target_config is not None and self.plan.target_hash and \
                self.plan.target_hash != self._hash_of_target():
            stale.append("target")
        if stale == ["source", "target"]:
            self.banner.setText(QCoreApplication.translate(
                "MorphScreen",
                "The source and target rig changed since this plan was "
                "authored - review the wiring before committing."))
        elif stale == ["source"]:
            self.banner.setText(QCoreApplication.translate(
                "MorphScreen",
                "The source rig changed since this plan was authored - "
                "review the wiring before committing."))
        elif stale:
            self.banner.setText(QCoreApplication.translate(
                "MorphScreen",
                "The target rig changed since this plan was authored - "
                "review the wiring before committing."))
        self.banner.setVisible(bool(stale))

    # ── page 2: patchbay ──────────────────────────────────────────────────

    def _build_patchbay_page(self) -> QtWidgets.QWidget:
        self._patchbay_holder = QtWidgets.QWidget()
        QtWidgets.QVBoxLayout(self._patchbay_holder)
        return self._patchbay_holder

    # ── page 3: review ────────────────────────────────────────────────────

    def _build_review_page(self) -> QtWidgets.QWidget:
        page = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(page)
        layout.setSpacing(8)

        self.review_summary = QtWidgets.QLabel("")
        self.review_summary.setWordWrap(True)
        layout.addWidget(self.review_summary)

        layout.addWidget(QtWidgets.QLabel(
            QCoreApplication.translate(
                "MorphScreen",
                "Coverage per song, target group and capability (0% on a "
                "capability the group has = blocking warning):")))
        self.coverage_table = QtWidgets.QTableWidget()
        self.coverage_table.setEditTriggers(
            QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        # Go through the shared helper like every other table in the app:
        # a bare QTableWidget shows the palette's default base below the
        # last row, which reads as a block of WHITE under the dark theme
        # (reported 2026-08-08). It also carries the row height, header
        # alignment and alternating tints (see qt-gotchas #1 for why the
        # theme deliberately has no QTableView::item rule).
        apply_modern_table_style(self.coverage_table)
        # ...and the viewport itself, which the helper does not cover:
        # the empty area under the rows is painted by the viewport, not
        # by any item delegate.
        self.coverage_table.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        self.coverage_table.viewport().setAutoFillBackground(True)
        layout.addWidget(self.coverage_table, 2)

        self.destroyed_label = QtWidgets.QLabel("")
        self.destroyed_label.setWordWrap(True)
        bind_style(self.destroyed_label,
                   lambda t: f"QLabel {{ color: {t['error_text']}; }}")
        self.destroyed_label.setVisible(False)
        layout.addWidget(self.destroyed_label)

        layout.addWidget(QtWidgets.QLabel(QCoreApplication.translate(
            "MorphScreen", "Morph report (dry run):")))
        self.report_view = QtWidgets.QPlainTextEdit()
        self.report_view.setReadOnly(True)
        layout.addWidget(self.report_view, 3)

        layout.addWidget(self._build_preview_group(), 3)
        return page

    def _build_preview_group(self) -> QtWidgets.QWidget:
        """Side-by-side preview scrub (design doc 6): source song on
        rig A next to the morphed song on rig B at one show time.
        Renders ON CLICK ONLY - every render is a full GL pass, so the
        slider never triggers one, and constructing the screen never
        renders (the whole flow stays headless-safe)."""
        group = QtWidgets.QGroupBox(QCoreApplication.translate(
            "MorphScreen", "Side-by-side preview"))
        layout = QtWidgets.QVBoxLayout(group)
        layout.setSpacing(6)

        controls = QtWidgets.QHBoxLayout()
        self.preview_song_combo = QtWidgets.QComboBox()
        self.preview_song_combo.currentIndexChanged.connect(
            self._on_preview_song_changed)
        controls.addWidget(self.preview_song_combo)
        self.preview_slider = QtWidgets.QSlider(Qt.Orientation.Horizontal)
        self.preview_slider.setRange(0, 0)
        self.preview_slider.valueChanged.connect(
            self._on_preview_time_changed)
        controls.addWidget(self.preview_slider, 1)
        self.preview_time_label = QtWidgets.QLabel("0.0 s")
        controls.addWidget(self.preview_time_label)
        self.preview_btn = QtWidgets.QPushButton(QCoreApplication.translate(
            "MorphScreen", "RENDER SCRUB"))
        self.preview_btn.setToolTip(
            QCoreApplication.translate(
                "MorphScreen",
                "Render the whole song as a strip of frames, then scrub it "
                "with the slider"))
        self.preview_btn.setEnabled(False)
        self.preview_btn.clicked.connect(self._render_preview)
        controls.addWidget(self.preview_btn)
        layout.addLayout(controls)

        stills = QtWidgets.QHBoxLayout()
        self.preview_src_caption = QtWidgets.QLabel(QCoreApplication.translate(
            "MorphScreen", "SOURCE"))
        self.preview_dst_caption = QtWidgets.QLabel(QCoreApplication.translate(
            "MorphScreen", "MORPHED"))
        self.preview_src_image = QtWidgets.QLabel(
            QCoreApplication.translate(
                "MorphScreen", "No preview rendered yet."))
        self.preview_dst_image = QtWidgets.QLabel(
            QCoreApplication.translate(
                "MorphScreen", "No preview rendered yet."))
        for caption, image in ((self.preview_src_caption,
                                self.preview_src_image),
                               (self.preview_dst_caption,
                                self.preview_dst_image)):
            column = QtWidgets.QVBoxLayout()
            column.setSpacing(4)
            caption.setWordWrap(True)
            column.addWidget(caption)
            image.setMinimumSize(320, 180)
            image.setAlignment(Qt.AlignmentFlag.AlignCenter)
            image.setWordWrap(True)
            column.addWidget(image, 1)
            stills.addLayout(column, 1)
        layout.addLayout(stills, 1)

        self.preview_status = QtWidgets.QLabel("")
        self.preview_status.setWordWrap(True)
        layout.addWidget(self.preview_status)
        return group

    def _enter_review(self) -> None:
        """Dry-run compile into a DEEP COPY - the real target config is
        untouched until commit."""
        target_copy = copy.deepcopy(self.target_config)
        self._dry_result = compile_setlist(
            self.source_config, self.plan, target_copy)
        # Kept for the preview: the morphed songs are realized against
        # THIS rig copy, never against the real (uncommitted) target.
        self._dry_target = target_copy
        self._reset_preview()
        report = self._dry_result.report

        result = self.patchbay.checker()
        caps = group_capabilities(self.target_config)
        gaps = {(g.song, g.target_group, g.sublane)
                for g in result.gaps(caps)}

        headers = [QCoreApplication.translate(
            "MorphScreen", "Song"), QCoreApplication.translate(
            "MorphScreen", "Target group"), QCoreApplication.translate(
            "MorphScreen", "Capability"), QCoreApplication.translate(
            "MorphScreen", "Coverage"),
                   QCoreApplication.translate("MorphScreen", "Edges")]
        self.coverage_table.clear()
        self.coverage_table.setColumnCount(len(headers))
        self.coverage_table.setHorizontalHeaderLabels(headers)
        self.coverage_table.setRowCount(len(result.coverage))
        for r, row in enumerate(result.coverage):
            is_gap = (row.song, row.target_group, row.sublane) in gaps
            values = [row.song, row.target_group,
                      QCoreApplication.translate(
                          "MorphPatchbay", SUBLANE_LABELS[row.sublane]),
                      f"{row.percent}%" + (QCoreApplication.translate(
                          "MorphScreen", " GAP") if is_gap else ""),
                      str(row.routed_edges)]
            for c, value in enumerate(values):
                item = QtWidgets.QTableWidgetItem(value)
                if is_gap:
                    item.setForeground(token_color("invalid_text"))
                self.coverage_table.setItem(r, c, item)
        self.coverage_table.resizeColumnsToContents()
        # Fill the width instead of leaving dead space to the right of
        # the last column: size to content first (so nothing is elided),
        # then let the widest text column absorb the slack.
        header = self.coverage_table.horizontalHeader()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(
            1, QtWidgets.QHeaderView.ResizeMode.Stretch)   # Target group
        header.setSectionResizeMode(
            0, QtWidgets.QHeaderView.ResizeMode.Stretch)   # Song

        errors = len(report.of_kind("error"))
        pieces = [QCoreApplication.translate(
            "MorphScreen", "{0} song(s) compiled").format(
                len(self._dry_result.songs)),
                  QCoreApplication.translate(
                      "MorphScreen", "{0} edge(s)").format(
                          len(self.plan.edges)),
                  QCoreApplication.translate(
                      "MorphScreen", "{0} capability gap(s)").format(
                          len(gaps))]
        if errors:
            pieces.append(QCoreApplication.translate(
                "MorphScreen", "{0} error(s) - commit stays disabled").format(
                    errors))
        if result.unrouted_sources:
            pieces.append(QCoreApplication.translate(
                "MorphScreen",
                "{0} unrouted source stream(s) (deliberate drops)").format(
                    len(result.unrouted_sources)))
        self.review_summary.setText(" · ".join(pieces) + ".")

        manifest = pending_destruction(self._dry_result,
                                       self.target_config, self.plan)
        if manifest:
            self.destroyed_label.setText(
                QCoreApplication.translate(
                    "MorphScreen",
                    "Re-morph will destroy these hand-edited blocks:\n")
                + "\n".join(manifest))
        self.destroyed_label.setVisible(bool(manifest))

        self.report_view.setPlainText(report.to_markdown())

    # ── review page: side-by-side preview ─────────────────────────────────

    def _rig_name(self, path: str, fallback: str) -> str:
        return os.path.basename(path) or fallback

    def _reset_preview(self) -> None:
        """Refill the song selector from the dry run; never renders."""
        songs = self._dry_result.songs if self._dry_result else {}
        self.preview_song_combo.blockSignals(True)
        self.preview_song_combo.clear()
        for name in songs:
            # itemData carries the raw song name (repo rule: never read
            # currentText for the key).
            self.preview_song_combo.addItem(name, name)
        self.preview_song_combo.blockSignals(False)
        self.preview_src_caption.setText(
            QCoreApplication.translate("MorphScreen", "SOURCE - {0}").format(
                self._rig_name(self.source_path, QCoreApplication.translate(
                    "MorphScreen", "source rig"))))
        self.preview_dst_caption.setText(
            QCoreApplication.translate("MorphScreen", "MORPHED - {0}").format(
                self._rig_name(self.target_path, QCoreApplication.translate(
                    "MorphScreen", "target rig"))))
        self.preview_src_image.setText(QCoreApplication.translate(
            "MorphScreen", "No preview rendered yet."))
        self.preview_dst_image.setText(QCoreApplication.translate(
            "MorphScreen", "No preview rendered yet."))
        self.preview_status.setText("")
        self.preview_btn.setEnabled(bool(songs))
        self._on_preview_song_changed()

    def _preview_song_name(self) -> str:
        return self.preview_song_combo.currentData() or ""

    def _on_preview_song_changed(self) -> None:
        """Slider bounds follow the selected song's duration."""
        name = self._preview_song_name()
        song = (self.source_config.songs or {}).get(name)
        duration = _song_duration(song) if song is not None else 0.0
        self.preview_slider.setRange(
            0, max(0, int(duration * PREVIEW_TICKS_PER_SECOND)))
        self.preview_slider.setValue(0)
        # A strip belongs to ONE song; switching songs invalidates it
        # rather than showing the previous song's frames.
        if self._preview_strip.get("song") != name:
            self._preview_strip = {}
            self._preview_pixmaps.clear()
            self.preview_src_image.setPixmap(QtGui.QPixmap())
            self.preview_dst_image.setPixmap(QtGui.QPixmap())
            self.preview_src_image.setText(QCoreApplication.translate(
                "MorphScreen", "No preview rendered yet."))
            self.preview_dst_image.setText(QCoreApplication.translate(
                "MorphScreen", "No preview rendered yet."))
        self._on_preview_time_changed(0)

    def _on_preview_time_changed(self, value: int) -> None:
        self.preview_time_label.setText(
            QCoreApplication.translate(
                "MorphScreen", "{0:.1f} s").format(
                    value / PREVIEW_TICKS_PER_SECOND))
        # Scrubbing shows an ALREADY RENDERED frame; it never starts a
        # render. Rendering stays on the button.
        self._show_strip_frame(value / PREVIEW_TICKS_PER_SECOND)

    def preview_time_s(self) -> float:
        return self.preview_slider.value() / PREVIEW_TICKS_PER_SECOND

    # ── the scrub strip ──────────────────────────────────────────────────

    def strip_times(self, duration: float) -> List[float]:
        """Show times to render for a scrub, every
        PREVIEW_STRIP_INTERVAL_S plus the final moment."""
        if duration <= 0:
            return []
        step = PREVIEW_STRIP_INTERVAL_S
        times = [round(i * step, 3)
                 for i in range(int(duration / step) + 1)]
        last = round(max(0.0, duration - 0.05), 3)
        if not times or times[-1] < last:
            times.append(last)
        return times

    def nearest_strip_time(self, time_s: float) -> Optional[float]:
        """The rendered frame closest to a scrub position, else None."""
        times = self._preview_strip.get("times") or []
        if not times:
            return None
        return min(times, key=lambda t: abs(t - time_s))

    def _show_strip_frame(self, time_s: float) -> None:
        if self._preview_strip.get("song") != self._preview_song_name():
            return
        nearest = self.nearest_strip_time(time_s)
        if nearest is None:
            return
        for key, label in (("src", self.preview_src_image),
                           ("dst", self.preview_dst_image)):
            self._set_preview_pixmap(
                label, (self._preview_strip.get(key) or {}).get(nearest))
        self.preview_status.setText(
            QCoreApplication.translate(
                "MorphScreen", "Frame at {0:.1f} s ({1} rendered).").format(
                    nearest, len(self._preview_strip.get('times') or [])))

    def _set_preview_pixmap(self, label, path) -> None:
        pixmap = self._preview_pixmaps.get(path) if path else None
        if pixmap is None and path:
            pixmap = QtGui.QPixmap(path)
            self._preview_pixmaps[path] = pixmap
        if pixmap is None or pixmap.isNull():
            label.setPixmap(QtGui.QPixmap())
            label.setText(QCoreApplication.translate(
            "MorphScreen", PREVIEW_UNAVAILABLE))
            return
        label.setPixmap(pixmap.scaled(
            label.size(), Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation))

    def _render_preview(self) -> None:
        """RENDER SCRUB: one batched pass per rig, on a worker thread.

        Renders the whole song as a strip of frames rather than the one
        the slider happens to sit on. Twenty frames spread across a 4:39
        song cost the same as ONE frame near its end (7.3 s vs 7.1 s
        measured), because the expensive part is the DMX forward walk,
        not the pixels - so per-frame rendering was paying that walk
        over and over. Afterwards the slider is instant.
        """
        if self._preview_worker is not None \
                and self._preview_worker.isRunning():
            return
        name = self._preview_song_name()
        source_song = (self.source_config.songs or {}).get(name)
        morphed_song = (self._dry_result.songs if self._dry_result
                        else {}).get(name)
        if morphed_song is None or self._dry_target is None:
            return
        duration = _song_duration(source_song) if source_song else 0.0
        times = self.strip_times(duration)
        if not times:
            return
        if self._preview_dir is None:
            self._preview_dir = tempfile.mkdtemp(prefix="lm-morph-preview-")
        # A fresh subdir per render: QPixmap caches by path, so reusing
        # file names would show the previous still.
        out_dir = tempfile.mkdtemp(dir=self._preview_dir)
        source_config, dry_target = self.source_config, self._dry_target

        def work():
            return morph_preview.render_strip(
                source_config, source_song, dry_target, morphed_song,
                times, out_dir)

        worker = _PreviewWorker(work, parent=self)
        worker.ok.connect(self._on_preview_rendered)
        worker.fail.connect(self._on_preview_failed)
        worker.finished.connect(self._on_preview_finished)
        self._preview_worker = worker
        self._pending_strip = {"song": name, "times": times}
        self.preview_btn.setEnabled(False)
        self.preview_status.setText(
            QCoreApplication.translate(
                "MorphScreen",
                "Rendering {0} frames per rig across {1:.0f} s (one pass "
                "each)...").format(len(times), duration))
        worker.start()

    def _on_preview_rendered(self, strip) -> None:
        src, dst = strip
        pending = getattr(self, "_pending_strip", {}) or {}
        rendered = sorted(set(src) | set(dst))
        self._preview_strip = {
            "song": pending.get("song"),
            "times": rendered or (pending.get("times") or []),
            "src": src,
            "dst": dst,
        }
        self._preview_pixmaps.clear()
        if not rendered:
            self._on_preview_failed(QCoreApplication.translate(
                "MorphScreen", PREVIEW_UNAVAILABLE))
            return
        self._show_strip_frame(self.preview_time_s())

    def _on_preview_failed(self, message: str) -> None:
        self.preview_src_image.setText(QCoreApplication.translate(
            "MorphScreen", PREVIEW_UNAVAILABLE))
        self.preview_dst_image.setText(QCoreApplication.translate(
            "MorphScreen", PREVIEW_UNAVAILABLE))
        self.preview_status.setText(message)

    def _on_preview_finished(self) -> None:
        self.preview_btn.setEnabled(
            self.preview_song_combo.count() > 0)

    # ── exit + teardown ───────────────────────────────────────────────────

    def in_progress(self) -> bool:
        """A wired, uncommitted plan is worth asking about; anything
        else exits silently."""
        return not self.committed and bool(self.plan.edges)

    def request_exit(self) -> None:
        """The EXIT button (and the host's programmatic close path)."""
        if not self.in_progress():
            self.closed.emit()
            return
        choice = self._confirm_exit()
        if choice == "keep":
            self.leave_requested.emit()
        elif choice == "discard":
            self.closed.emit()

    def _confirm_exit(self) -> str:
        """'keep' | 'discard' | 'cancel'. Split out so tests drive
        request_exit without a modal dialog."""
        box = QtWidgets.QMessageBox(self)
        box.setWindowTitle(QCoreApplication.translate(
            "MorphScreen", "Leave morph?"))
        box.setText(QCoreApplication.translate(
            "MorphScreen", "The morph plan is wired but not committed."))
        keep = box.addButton(QCoreApplication.translate(
            "MorphScreen", "Keep for Later"),
                             QtWidgets.QMessageBox.ButtonRole.AcceptRole)
        discard = box.addButton(QCoreApplication.translate(
            "MorphScreen", "Discard Morph"),
                                QtWidgets.QMessageBox.ButtonRole
                                .DestructiveRole)
        box.addButton(QtWidgets.QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(keep)
        box.exec()
        if box.clickedButton() is keep:
            return "keep"
        if box.clickedButton() is discard:
            return "discard"
        return "cancel"

    def shutdown(self) -> None:
        """Host-driven teardown: never under a live render; drop the
        scratch stills afterwards. Idempotent."""
        worker = self._preview_worker
        if worker is not None and worker.isRunning():
            worker.wait(30000)
        if self._preview_dir:
            shutil.rmtree(self._preview_dir, ignore_errors=True)
            self._preview_dir = None

    # ── page 4: commit ────────────────────────────────────────────────────

    def _build_commit_page(self) -> QtWidgets.QWidget:
        page = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(page)
        layout.setSpacing(8)

        self.commit_summary = QtWidgets.QLabel("")
        self.commit_summary.setWordWrap(True)
        layout.addWidget(self.commit_summary)

        self.commit_btn = QtWidgets.QPushButton(QCoreApplication.translate(
            "MorphScreen", "Commit Morph"))
        self.commit_btn.clicked.connect(self.commit)
        layout.addWidget(self.commit_btn)

        self.commit_status = QtWidgets.QLabel("")
        self.commit_status.setWordWrap(True)
        layout.addWidget(self.commit_status)

        save_row = QtWidgets.QHBoxLayout()
        self.save_target_btn = QtWidgets.QPushButton(QCoreApplication.translate(
            "MorphScreen", "Save Target As..."))
        self.save_target_btn.setEnabled(False)
        self.save_target_btn.clicked.connect(self._save_target_as)
        save_row.addWidget(self.save_target_btn)
        self.save_plan_btn = QtWidgets.QPushButton(QCoreApplication.translate(
            "MorphScreen", "Save Plan As..."))
        self.save_plan_btn.clicked.connect(self._save_plan_as)
        save_row.addWidget(self.save_plan_btn)
        save_row.addStretch(1)
        layout.addLayout(save_row)

        # Phase 2 hand-off (design doc 7): the on-site checklist for
        # the morphed target, generated from THIS plan. Enabled once
        # the morph is committed - before that there is nothing to
        # verify on the venue rig.
        self.preflight_btn = QtWidgets.QPushButton(QCoreApplication.translate(
            "MorphScreen", "Run Pre-Flight Now..."))
        self.preflight_btn.setEnabled(False)
        self.preflight_btn.clicked.connect(self.open_preflight)
        layout.addWidget(self.preflight_btn)

        layout.addStretch(1)
        return page

    def _enter_commit(self) -> None:
        target = os.path.basename(self.target_path) or QCoreApplication.translate(
            "MorphScreen", "the target project")
        count = len(self._dry_result.songs) if self._dry_result else 0
        self.commit_summary.setText(
            QCoreApplication.translate(
                "MorphScreen",
                "Commit writes {0} morphed song(s) into {1}. The plan can "
                "be saved either way; the target only changes on disk via "
                "Save Target As.").format(count, target))
        self.commit_btn.setEnabled(not self.committed and count > 0)

    def _confirm_destruction(self, manifest) -> bool:
        """The apply_morph force gate: show the manifest, ask. Split out
        so tests can drive commit() without a modal dialog."""
        text = QCoreApplication.translate(
            "MorphScreen",
            "Re-morphing replaces the target songs and will destroy "
            "these hand-edited blocks:\n\n{0}\n\nReplace anyway?").format(
                "\n".join(manifest))
        answer = QtWidgets.QMessageBox.question(
            self, QCoreApplication.translate(
                "MorphScreen", "Destroy hand edits?"), text,
            QtWidgets.QMessageBox.StandardButton.Yes
            | QtWidgets.QMessageBox.StandardButton.No,
            QtWidgets.QMessageBox.StandardButton.No)
        return answer == QtWidgets.QMessageBox.StandardButton.Yes

    def commit(self) -> bool:
        """Compile against the REAL target config and apply. The force
        flow: a non-empty destroyed-hand-edits manifest must be
        explicitly confirmed first."""
        if self.committed or self.target_config is None:
            return False
        result = compile_setlist(self.source_config, self.plan,
                                 self.target_config,
                                 stamp=self._lineage_stamp())
        if result.report.has_errors:
            errors = "\n".join(
                e.format() for e in result.report.of_kind("error"))
            QtWidgets.QMessageBox.warning(
                self, QCoreApplication.translate(
                    "MorphScreen", "Morph to Venue"),
                QCoreApplication.translate(
                    "MorphScreen",
                    "The compile reported errors; nothing was applied:\n"
                    "\n")
                + errors)
            return False
        manifest = pending_destruction(result, self.target_config,
                                       self.plan)
        if manifest and not self._confirm_destruction(manifest):
            return False
        apply_morph(result, self.target_config, self.plan, force=True)
        self.committed = True
        self.commit_btn.setEnabled(False)
        self.save_target_btn.setEnabled(True)
        self.preflight_btn.setEnabled(True)
        self.commit_status.setText(
            QCoreApplication.translate(
                "MorphScreen",
                "Morph applied: {0} song(s) written. Save the target and "
                "the plan to keep them.").format(len(result.songs)))
        self._sync_buttons()
        return True

    def open_preflight(self):
        """Run the venue pre-flight on the committed target (design doc
        7.2-7.4): the checklist generates from THIS plan against config
        B, drives through the shared arbiter when the main window hosts
        the screen, and persists next to the target file."""
        from gui.dialogs.preflight_dialog import PreflightDialog
        arbiter_provider = getattr(self.window(), "output_arbiter", None)
        dialog = PreflightDialog(
            self.target_config,
            config_path=self.target_path,
            plan=self.plan,
            source_config=self.source_config,
            arbiter_provider=arbiter_provider,
            parent=self)
        dialog.exec()

    def _lineage_stamp(self) -> dict:
        from utils.app_identity import APP_VERSION
        return {"app_version": APP_VERSION,
                "timestamp": datetime.datetime.now().isoformat(
                    timespec="seconds"),
                "source_path": self.source_path,
                "target_path": self.target_path}

    def _save_target_as(self) -> None:
        start = self.target_path or ""
        path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self, QCoreApplication.translate(
                "MorphScreen", "Save Morphed Target As"), start,
            app_identity.project_save_filter())
        if not path:
            return
        self.target_config.save(app_identity.ensure_project_ext(path))

    def _save_plan_as(self) -> None:
        path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self, QCoreApplication.translate(
                "MorphScreen", "Save Morph Plan As"), "",
            QCoreApplication.translate("MorphScreen", PLAN_FILTER))
        if not path:
            return
        if not path.endswith(".morphplan.yaml"):
            path += ".morphplan.yaml"
        self.save_plan_to(path)

    def save_plan_to(self, path: str) -> None:
        """Stamp identity hashes + date, then persist (design doc 5.1)."""
        self.plan.source_hash = self._hash_of_source()
        if self.target_config is not None:
            # The committed target contains the morphed songs; the plan
            # pins the rig it was AUTHORED against - the hash cached by
            # set_target_config at load time, before any commit.
            self.plan.target_hash = self._hash_of_target()
        if not self.plan.created:
            self.plan.created = datetime.date.today().isoformat()
        self.plan.save(path)

    # ── navigation ────────────────────────────────────────────────────────

    def _go_next(self) -> None:
        index = self._stack.currentIndex()
        if index == PAGE_TARGET:
            self._stack.setCurrentIndex(PAGE_PATCHBAY)
        elif index == PAGE_PATCHBAY:
            self._enter_review()
            self._stack.setCurrentIndex(PAGE_REVIEW)
        elif index == PAGE_REVIEW:
            self._enter_commit()
            self._stack.setCurrentIndex(PAGE_COMMIT)
        else:
            # Committed: plain close. Uncommitted "Done" on the commit
            # page falls into the same keep/discard gate as EXIT.
            self.request_exit()
        self._sync_buttons()

    def _go_back(self) -> None:
        index = self._stack.currentIndex()
        if index > 0:
            self._stack.setCurrentIndex(index - 1)
        self._sync_buttons()

    def _sync_buttons(self) -> None:
        index = self._stack.currentIndex()
        self.back_btn.setEnabled(index > 0 and not self.committed)
        if index == PAGE_COMMIT:
            self.next_btn.setText(QCoreApplication.translate(
                "MorphScreen", "Close") if self.committed else QCoreApplication.translate(
                    "MorphScreen", "Done"))
            self.next_btn.setEnabled(True)
        else:
            self.next_btn.setText(QCoreApplication.translate(
                "MorphScreen", "Next"))
            self.next_btn.setEnabled(self.target_config is not None)
        for i, label in enumerate(self._step_labels):
            if i == index:
                bind_style(label, lambda t: (
                    f"QLabel {{ padding: 2px 8px; color: {t['accent']};"
                    f" border: 1px solid {t['accent']}; }}"))
            else:
                bind_style(label, lambda t: (
                    "QLabel { padding: 2px 8px;"
                    f" color: {t['morph_step_idle']}; }}"))
