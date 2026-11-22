"""v1.7 stage 4: the fade triangles, the crossfade X and the hard-cut
hatch paint where they should and nowhere else
(docs/timeline-ramps-plan.md D7).

Relative pixel assertions, no golden: each case renders the same block
widget twice in one process (with and without the feature) and checks
WHERE the two images differ, so the test runs on any platform and font
setup. The win32 goldens of a ramped and a crossfaded block are
regenerated on the desk later (ROADMAP v1.7).
"""

from __future__ import annotations

import os

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QWidget

from config.models import DimmerBlock, FixtureGroupCapabilities, LightBlock
from tests.visual.harness import qimage_to_array
from timeline_ui.light_block_widget import LightBlockWidget


class _Timeline:
    pixels_per_second = 100.0
    song_structure = None

    def time_to_pixel(self, t):
        return t * self.pixels_per_second

    def pixel_to_time(self, px):
        return px / self.pixels_per_second

    def height(self):
        return 120

    def find_nearest_beat_time(self, t):
        return t


class _Lane:
    sublane_height = 50
    num_sublanes = 2
    capabilities = FixtureGroupCapabilities(
        has_dimmer=True, has_colour=True, has_movement=False,
        has_special=False)

    def __init__(self, block):
        from types import SimpleNamespace
        self.lane = SimpleNamespace(light_blocks=[block])

    def get_sublane_index(self, sublane_type):
        return {"dimmer": 0, "colour": 1}[sublane_type]


def _render(block, no_marks=False, monkeypatch=None):
    parent = QWidget()
    widget = LightBlockWidget(block, _Timeline(), _Lane(block), parent=parent)
    if no_marks:
        monkeypatch.setattr(widget, "_draw_overlap_marks",
                            lambda *a, **k: None)
    try:
        return widget, qimage_to_array(widget.grab().toImage())[:, :, :3] \
            .astype(np.int16)
    finally:
        parent.deleteLater()


def _diff_mask(a, b):
    return (np.abs(a - b) > 0).any(axis=2)


@pytest.fixture(params=["dark", "light"])
def theme(request, qapp):
    from gui.theme_manager import ThemeManager
    ThemeManager().apply(qapp, request.param)
    yield request.param
    ThemeManager().apply(qapp, "dark")


def _envelope(*dimmers):
    return LightBlock(start_time=0.0, end_time=max(d.end_time for d in dimmers),
                      effect_name="t", dimmer_blocks=list(dimmers))


def test_fade_triangles_paint_only_inside_the_ramps(theme):
    plain = _envelope(DimmerBlock(start_time=0.0, end_time=4.0,
                                  intensity=255.0))
    ramped = _envelope(DimmerBlock(start_time=0.0, end_time=4.0,
                                   intensity=255.0, ramp_in=1.0,
                                   ramp_out=1.0))
    widget, img_plain = _render(plain)
    _w, img_ramped = _render(ramped)
    band_y, band_h = widget.sublane_band_rect("dimmer")
    top, bottom = int(band_y) + 2, int(band_y + band_h) - 2
    diff = _diff_mask(img_plain, img_ramped)
    assert diff.any()
    ys, xs = np.nonzero(diff)
    # only inside the two triangles' boxes (ramp in 0..100 px, ramp out
    # 300..400 px; +-2 px of antialiasing and line width), in the band
    inside = (((xs <= 103) | (xs >= 297))
              & (ys >= top - 2) & (ys <= bottom + 2))
    assert inside.all()
    # shaded above the hypotenuse, untouched below it
    assert diff[top + 4, 20] and diff[top + 4, 380]
    assert not diff[bottom - 3, 95] and not diff[bottom - 3, 305]
    # nothing between the ramps changes
    assert not diff[:, 110:290].any()


def test_crossfade_x_and_hard_cut_hatch_paint_inside_the_overlap(
        theme, monkeypatch):
    def lane(flag):
        return _envelope(
            DimmerBlock(start_time=0.0, end_time=6.0, intensity=255.0),
            DimmerBlock(start_time=4.0, end_time=10.0, intensity=255.0,
                        crossfade=flag))
    widget, crossfade = _render(lane(True))
    _w, hard_cut = _render(lane(False))
    _w, crossfade_bare = _render(lane(True), no_marks=True,
                                 monkeypatch=monkeypatch)
    _w, hard_cut_bare = _render(lane(False), no_marks=True,
                                monkeypatch=monkeypatch)
    band_y, band_h = widget.sublane_band_rect("dimmer")
    top, bottom = int(band_y) + 2, int(band_y + band_h) - 2
    for marked, bare in ((crossfade, crossfade_bare),
                         (hard_cut, hard_cut_bare)):
        diff = _diff_mask(marked, bare)
        ys, xs = np.nonzero(diff)
        assert diff.any()
        # the overlap is 4..6 s = 400..600 px, inside the dimmer band
        assert ((xs >= 398) & (xs <= 602) & (ys >= top - 2)
                & (ys <= bottom + 2)).all()
    # the X crosses at the overlap centre; the hatch leaves gaps there
    centre_y = (top + bottom) // 2
    assert _diff_mask(crossfade, crossfade_bare)[centre_y, 500]
    # the two marks differ from each other
    assert _diff_mask(crossfade, hard_cut)[top:bottom, 400:600].any()
    # and the crossfade tint carries the accent hue (red-dominant)
    tint = crossfade[top + 3:bottom - 3, 410:430] - \
        crossfade_bare[top + 3:bottom - 3, 410:430]
    assert tint[:, :, 0].mean() > tint[:, :, 2].mean()


def test_no_ramps_no_overlap_paints_exactly_as_before(theme, monkeypatch):
    """The v1.7 paint path is inert for a block without fades or
    overlaps: the render equals one with every v1.7 painter stubbed."""
    block = _envelope(DimmerBlock(start_time=0.0, end_time=2.0),
                      DimmerBlock(start_time=2.0, end_time=4.0))
    _w, normal = _render(block)
    monkeypatch.setattr(LightBlockWidget, "_draw_ramp_shading",
                        lambda *a, **k: None)
    monkeypatch.setattr(LightBlockWidget, "_draw_overlap_marks",
                        lambda *a, **k: None)
    _w, stubbed = _render(block)
    assert not _diff_mask(normal, stubbed).any()
