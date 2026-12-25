"""Shared helpers for visual regression tests.

Two families of checks:

**Ink analysis** (machine-independent, default suite): grab a widget,
find the bounding box of "ink" (pixels that differ from the background),
and assert the ink is neither touching the widget edges nor narrower
than the text's font-metrics advance. This catches the "+ rendered as a
cut-off sliver" class of bug, where QSS padding shrinks a fixed-width
button's content rect below the glyph size — the glyph clips *inside*
the widget, so edge-touch detection alone misses it.

**Golden screenshots** (per-platform, tolerance-based): compare a
QImage against a stored golden PNG under ``goldens/<sys.platform>/``.
Set ``QLC_REGEN_GOLDENS=1`` to (re)write goldens instead of comparing.
Goldens are platform-scoped because the offscreen QPA renders fonts
differently per OS (on Windows it has no font database at all and draws
fallback boxes — stable on one platform, useless across platforms).
"""

from __future__ import annotations

import os
import sys

import numpy as np
from PyQt6.QtGui import QFontMetrics, QImage

GOLDENS_DIR = os.path.join(os.path.dirname(__file__), 'goldens', sys.platform)


def qimage_to_array(image: QImage) -> np.ndarray:
    """QImage -> HxWx4 uint8 RGBA array (copies; row padding stripped)."""
    image = image.convertToFormat(QImage.Format.Format_RGBA8888)
    ptr = image.constBits()
    ptr.setsize(image.sizeInBytes())
    raw = np.frombuffer(ptr, dtype=np.uint8).reshape(
        image.height(), image.bytesPerLine())
    return raw[:, : image.width() * 4].reshape(
        image.height(), image.width(), 4).copy()


def ink_bbox(image: QImage, threshold: int = 60):
    """Bounding box of non-background pixels as (left, top, right, bottom),
    or None if the image is blank. Background = the top-left corner pixel;
    a pixel is ink when its summed RGB distance from that exceeds
    ``threshold``."""
    arr = qimage_to_array(image).astype(np.int16)
    bg = arr[0, 0, :3]
    ink = np.abs(arr[:, :, :3] - bg).sum(axis=2) > threshold
    ys, xs = np.nonzero(ink)
    if len(xs) == 0:
        return None
    return int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())


def glyph_ink_bbox(button, threshold: int = 30):
    """Bounding box of the *glyph* ink only, as (left, top, right, bottom).

    Grabs the button with its text, then with the text blanked, and
    diffs the two renders — the changed pixels are exactly the glyph.
    Immune to button chrome (borders, rounded corners, gradients) that
    legitimately touches the widget edges and fooled a naive
    background-distance detector. Returns None when the text paints
    nothing at all.
    """
    text = button.text()
    smallest, largest = button.minimumSize(), button.maximumSize()
    # In a layout it would shrink without its text, and nothing could be
    # compared.
    button.setFixedSize(button.size())
    try:
        with_text = qimage_to_array(button.grab().toImage()).astype(np.int16)
        button.setText("")
        without_text = qimage_to_array(
            button.grab().toImage()).astype(np.int16)
    finally:
        button.setText(text)
        button.setMinimumSize(smallest)
        button.setMaximumSize(largest)
    assert with_text.shape == without_text.shape
    diff = np.abs(with_text[:, :, :3] - without_text[:, :, :3]).max(axis=2)
    ys, xs = np.nonzero(diff > threshold)
    if len(xs) == 0:
        return None
    return int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())


def assert_text_not_clipped(button, *, min_edge_margin: int = 1,
                            metrics_slack: int = 5) -> None:
    """Fail if a text button's glyph renders clipped.

    Two independent conditions on the glyph ink (chrome excluded via
    glyph_ink_bbox):
    1. It must stay ``min_edge_margin`` px away from every widget edge.
    2. Its width must be at least the font-metrics advance of the text
       minus ``metrics_slack`` — this catches QSS-padding clipping,
       where the glyph is truncated *inside* the widget and the
       remaining sliver sits nowhere near an edge.

    Both the render and the metrics use the same font engine, so the
    check is self-consistent on any platform — but only meaningful for
    *fixed-width* buttons whose text is short enough to fit under the
    offscreen fallback font too. Auto-sized buttons can't clip (their
    sizeHint uses the same metrics); keep long-text fixed-width buttons
    out of offscreen sweeps.
    """
    text = button.text()
    assert text, "assert_text_not_clipped needs a text button"

    image_w, image_h = button.width(), button.height()
    bbox = glyph_ink_bbox(button)
    assert bbox is not None, (
        f"Button {text!r}: the text paints no pixels at all "
        f"({image_w}x{image_h})"
    )
    left, top, right, bottom = bbox

    for name, margin in (
        ("left", left),
        ("top", top),
        ("right", image_w - 1 - right),
        ("bottom", image_h - 1 - bottom),
    ):
        assert margin >= min_edge_margin, (
            f"Button {text!r}: glyph ink touches the {name} edge "
            f"(margin {margin}px) — clipped by the widget bounds"
        )

    ink_width = right - left + 1
    expected = QFontMetrics(button.font()).horizontalAdvance(text)
    assert ink_width >= expected - metrics_slack, (
        f"Button {text!r}: rendered glyph is {ink_width}px wide but the "
        f"text should span ~{expected}px — clipped by the QSS-padding "
        f"content rect (fixed width too small; use TOOLBAR_BTN_WIDTH or "
        f"drop the fixed width)"
    )


def cut_off_buttons(root) -> list:
    """What is wrong with the visible text buttons below ``root``: too
    narrow or too flat for the text, or cut off by the widget around it.

    Measured, not rendered, so nothing has to be listed: the width against
    the button's own size hint (which knows the bold of a checked one), the
    height of the ink against the room inside border and padding. A button
    in a scroll area may be scrolled out of view, not cut by its parents
    inside it, and only in a direction that has a scroll bar. An icon-only
    button has no text to lose."""
    from PyQt6.QtCore import QPoint, QRect, Qt
    from PyQt6.QtWidgets import (QAbstractScrollArea, QPushButton, QStyle,
                                 QStyleOptionButton)
    found = []
    for button in root.findChildren(QPushButton):
        text = button.text().replace("&", "")
        if not button.isVisible() or not text.strip():
            continue
        button.ensurePolished()
        problems = []
        need = button.sizeHint().width()
        if button.width() < need:
            problems.append(f"{button.width()} px wide, needs {need}")
        option = QStyleOptionButton()
        option.initFrom(button)
        room = button.style().subElementRect(
            QStyle.SubElement.SE_PushButtonContents, option, button).height()
        ink = QFontMetrics(button.font()).tightBoundingRect(text).height()
        if room < ink:
            problems.append(f"{room} px high inside, needs {ink}")
        parent = button.parentWidget()
        while parent is not None and parent is not root.parentWidget():
            area = QRect(button.mapTo(parent, QPoint(0, 0)), button.size())
            if isinstance(parent.parentWidget(), QAbstractScrollArea):
                # The viewport: rows above and below it can be scrolled to,
                # columns only when there is a bar for them.
                if (parent.parentWidget().horizontalScrollBarPolicy()
                        == Qt.ScrollBarPolicy.ScrollBarAlwaysOff
                        and (area.left() < 0
                             or area.right() >= parent.width())):
                    problems.append("wider than its scroll area")
                break
            if not parent.rect().contains(area):
                problems.append(f"cut off by {type(parent).__name__} "
                                f"{parent.objectName()!r}")
                break
            parent = parent.parentWidget()
        if problems:
            found.append(f"{text!r}: {', '.join(problems)}")
    return found


#: For the message of an assertion on :func:`cut_off_buttons`.
CUT_OFF = 'docs/design/GUIDE.md, "Buttons": a button shows its whole text.'


def compare_to_golden(image: QImage, name: str, *,
                      channel_tolerance: int = 25,
                      max_diff_fraction: float = 0.01) -> None:
    """Compare ``image`` to goldens/<platform>/<name>.png.

    A pixel counts as differing when any RGB channel deviates by more
    than ``channel_tolerance``; the comparison fails when more than
    ``max_diff_fraction`` of pixels differ. QLC_REGEN_GOLDENS=1 rewrites
    the golden instead. Missing golden -> pytest.skip (generate + commit
    goldens on the platform you develop on).
    """
    import pytest

    golden_path = os.path.join(GOLDENS_DIR, f"{name}.png")
    if os.environ.get("QLC_REGEN_GOLDENS") == "1":
        os.makedirs(GOLDENS_DIR, exist_ok=True)
        assert image.save(golden_path), f"could not write {golden_path}"
        pytest.skip(f"golden regenerated: {golden_path}")
    if not os.path.exists(golden_path):
        pytest.skip(
            f"no golden for {sys.platform}: {golden_path} "
            f"(run with QLC_REGEN_GOLDENS=1 to create)"
        )

    golden = QImage(golden_path)
    assert (image.width(), image.height()) == (golden.width(), golden.height()), (
        f"{name}: size {image.width()}x{image.height()} != golden "
        f"{golden.width()}x{golden.height()}"
    )

    actual = qimage_to_array(image).astype(np.int16)[:, :, :3]
    expected = qimage_to_array(golden).astype(np.int16)[:, :, :3]
    differing = (np.abs(actual - expected) > channel_tolerance).any(axis=2)
    fraction = float(differing.mean())
    if fraction > max_diff_fraction:
        # Keep the evidence: without the failing render, diagnosing a
        # mismatch that only happens in a particular suite ordering (or
        # flakes) means re-running the whole ordering under regen
        # tricks. failures/ is gitignored.
        failures_dir = os.path.join(os.path.dirname(__file__), "failures")
        os.makedirs(failures_dir, exist_ok=True)
        image.save(os.path.join(failures_dir, f"{name}_actual.png"))
        overlay = qimage_to_array(image)[:, :, :3].copy()
        overlay[differing] = (255, 0, 255)
        try:
            from PIL import Image as _PILImage
            _PILImage.fromarray(overlay).save(
                os.path.join(failures_dir, f"{name}_diff.png"))
        except ImportError:
            pass
    assert fraction <= max_diff_fraction, (
        f"{name}: {fraction:.2%} of pixels differ from the golden "
        f"(allowed {max_diff_fraction:.2%}); actual render + diff saved "
        f"to tests/visual/failures/. If the change is intended, "
        f"regenerate with QLC_REGEN_GOLDENS=1 and review the diff."
    )
