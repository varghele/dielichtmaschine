"""Text and still pictures as looks (docs/matrix-plan.md, stage 6): the
pixel font, the content on a grid, picture files, saving, native output
against the export, loops and the dialog. In the 3D view:
tests/visual/test_text_in_3d.py."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import base64
import io
import subprocess
import sys
import time
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image

from config.models import (ColourBlock, Configuration, DimmerBlock, SavedLook,
                           LightBlock, LightLane, Riff, RiffColourBlock,
                           Song, TimelineData)
from effects import content
from effects.content import (PictureError, decode_picture, look_content,
                             read_picture)
from effects.looks import Places, look_colours, look_cycle_beats
from effects.pixel_font import _SEVEN, text_pixels
from tests.unit.test_dimmer_spread import BAR, HEAD, PANEL, PAR, Lane, _block
from tests.unit.test_export_live_parity import _parse_step
from tests.unit.test_looks import grid
from tests.unit.test_timeline_looks import (AURA, BLUE, _assert_alike, _look,
                                            _mixed)
from utils.artnet.live_layer import LiveBuskLayer
from utils.artnet.look_writer import LookPlan
from utils.matrix_grid import lane_surface
from utils.to_xml.sequence_loop import find_loop
from utils.to_xml.unified_sequence import generate_unified_sequence_steps

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))
STRIP = ("Showtec", "Sunstrip Active", "10 Channels Mode", 10, "SUNSTRIP")
WHITE = (255, 255, 255)


def _stored(pixels) -> str:
    out = io.BytesIO()
    Image.fromarray(np.asarray(pixels, dtype=np.uint8), "RGB").save(out, "PNG")
    return base64.b64encode(out.getvalue()).decode()


def _photo(width=128, height=128) -> str:
    """As large as a stored picture gets: noise does not compress."""
    return _stored(np.random.default_rng(1).integers(
        0, 256, (height, width, 3)))


def _drawn(block, surface, beat, second=None):
    """[row, column] what each cell of a full grid shows, 0 to 1."""
    light, colours = look_colours(
        block.look, Places.of(surface), beat, WHITE, second,
        look_content(block, surface.rows, surface.cols))
    shown = np.zeros((surface.rows, surface.cols))
    for cell, level in zip(surface.cells, light * colours.max(axis=1) / 255):
        shown[cell.row, cell.col] = level
    return shown


def _text(words, rows, cols, beat=0.0, **kw):
    return _drawn(_look("text", look_text=words, **kw),
                  grid(*[cols] * rows), beat) > 0.5


class TestFont:
    @pytest.mark.parametrize("small, height", [(False, 7), (True, 5)])
    def test_every_sign_is_whole_and_its_own(self, small, height):
        seen = {}
        for char in _SEVEN:
            pixels = text_pixels(f"!{char}!", small)[:, 2:-2]
            assert pixels.shape[0] == height and 1 <= pixels.shape[1] <= 5
            assert pixels.any() or char == " "
            seen.setdefault(pixels.tobytes() + bytes([pixels.shape[1]]),
                            []).append(char)
        assert [chars for chars in seen.values() if len(chars) > 1] == []

    def test_german_and_small_letters(self):
        assert np.array_equal(text_pixels("größe"), text_pixels("GRÖßE"))
        assert not np.array_equal(text_pixels("ß"), text_pixels("SS"))
        for umlaut, plain in zip("ÄÖÜ", "AOU"):
            for small in (False, True):
                dots = text_pixels(umlaut, small)[0]
                assert list(dots) == [0, 1, 0, 1, 0]
                assert not np.array_equal(text_pixels(umlaut, small),
                                          text_pixels(plain, small))

    def test_what_it_does_not_have(self):
        assert np.array_equal(text_pixels("é"), text_pixels("E"))
        assert np.array_equal(text_pixels("a\nb"), text_pixels("A B"))
        assert np.array_equal(text_pixels("漢"), text_pixels("?"))
        assert text_pixels("  ").shape == (7, 0)

    @pytest.mark.parametrize("typed, shown", [
        ("\u2665\ufe0f", "\u2665"),            # a heart from an emoji picker
        ("a\u200bb", "AB"), ("x\u0302", "X"),   # an accent on its own
        ("\U0001f468\u200d\U0001f469\u200d\U0001f467", "???")])
    def test_what_cannot_be_seen_is_left_out(self, typed, shown):
        assert np.array_equal(text_pixels(typed), text_pixels(shown))


class TestText:
    def test_it_stands_still_when_it_fits(self):
        shown = _text("Hi", 7, 11)
        assert np.array_equal(shown[:, 1:10], text_pixels("HI"))
        assert not shown[:, [0, 10]].any()
        assert np.array_equal(_text("Hi", 7, 11, beat=3.3), shown)

    def test_it_runs_from_right_to_left(self):
        words = text_pixels("LANG")
        assert not _text("LANG", 7, 8).any()        # comes from outside
        for step in range(1, 8 + words.shape[1]):
            shown = _text("LANG", 7, 8, beat=step / 6)
            for col in range(8):
                x = col - 8 + step
                expected = words[:, x] if 0 <= x < words.shape[1] else False
                assert np.array_equal(shown[:, col],
                                      np.broadcast_to(expected, 7))

    @pytest.mark.parametrize("rows, height, top", [
        (5, 5, 0), (6, 5, 0), (7, 7, 0), (10, 7, 1), (14, 14, 0),
        (17, 14, 1)])
    def test_the_rows_decide_the_size(self, rows, height, top):
        shown = _text("I", rows, 9)
        lit = np.flatnonzero(shown.any(axis=1))
        assert (lit[0], len(lit)) == (top, height)

    @pytest.mark.parametrize("rows", [0, 1, 2, 3, 4])
    def test_too_few_rows_do_not_crash(self, rows):
        if rows:
            assert _text("I", rows, 9).any()
        else:
            assert not content._text_content("I", 0, 0).lit.any()
            assert not content._picture_content(
                _photo(4, 4), False, True, 0, 0).rgb.any()

    def test_colours(self):
        """The letters in the first colour, on the second or on dark."""
        surface = grid(*[5] * 7)
        letters = text_pixels("H").ravel()
        block = _look("text", look_text="H")
        for second in (None, (0, 0, 255)):
            light, colours = look_colours(
                "text", Places.of(surface), 0, (255, 0, 0), second,
                look_content(block, 7, 5))
            shown = light[:, None] * colours
            assert (shown[letters] == (255, 0, 0)).all()
            assert (shown[~letters] == (second or (0, 0, 0))).all()

    def test_uneven_rows(self):
        light, _ = look_colours(
            "text", Places.of(grid(12, 8, 8, 8, 8)), 1.0, WHITE, None,
            look_content(_look("text", look_text="HALLO"), 5, 12))
        assert light.shape == (44,) and 0 < light.sum() < 44

    def test_no_words(self):
        assert not _text("", 7, 8, beat=1).any()

    def test_it_reads_from_left_to_right_on_the_real_grid(self):
        """Three strips across, seven rows by height, on a lane whose
        fixtures come in no order, hung in every way the strips can be."""
        words = text_pixels("LÖ5")
        for angles in ((0, 90, 0), (0, -90, 0), (180, 0, 0)):
            lane = Lane(*[(STRIP, x, 0) for _ in range(7)
                          for x in (1.1, -1.1, 0)])
            for n, f in enumerate(lane.fixtures):
                f.z = 1 + 0.5 * (n // 3)
                f.yaw, f.pitch, f.roll = angles
            surface = lane_surface(lane.config, lane.sorted)
            assert (surface.rows, surface.cols) == (7, 30)
            lit = [cell for cell, level in zip(surface.cells, look_colours(
                "text", Places.of(surface), 0, WHITE, None, look_content(
                    _look("text", look_text="LÖ5"), 7, 30))[0]) if level]
            seen = np.zeros((7, 30), dtype=bool)
            for cell in lit:
                # Where the lamp is on the stage, without the grid's word.
                fixture = lane.sorted[cell.fixture]
                order = cell.cell if angles[0] == 0 else 9 - cell.cell
                seen[round((4 - fixture.z) / 0.5),
                     order + 10 * round(fixture.x / 1.1 + 1)] = True
            left = (30 - words.shape[1]) // 2
            assert np.array_equal(seen[:, left:left + words.shape[1]], words)
            assert seen.sum() == words.sum()


class TestPicture:
    def show(self, pixels, rows, cols, beat=0.0, **kw):
        block = _look("picture", look_picture=_stored(pixels), **kw)
        light, colours = look_colours(
            "picture", Places.of(grid(*[cols] * rows)), beat, WHITE, None,
            look_content(block, rows, cols))
        return (light[:, None] * colours).reshape(rows, cols, 3)

    def test_it_shows_its_own_colours_the_right_way_up(self):
        pixels = np.arange(8 * 4 * 3).reshape(4, 8, 3) * 2
        assert np.allclose(self.show(pixels, 4, 8), pixels)

    def test_a_large_one_is_averaged(self):
        pixels = np.zeros((100, 100, 3))
        pixels[:, ::2] = 200
        assert np.allclose(self.show(pixels, 5, 5), 100)

    def test_fit_and_fill(self):
        pixels = np.zeros((30, 10, 3))
        pixels[:10], pixels[10:20], pixels[20:] = \
            (255, 0, 0), (0, 255, 0), (0, 0, 255)
        filled = self.show(pixels, 6, 6)
        assert (filled == (0, 255, 0)).all()        # its middle
        fitted = self.show(pixels, 6, 6, look_fit=True)
        assert not fitted[:, [0, 1, 4, 5]].any()
        assert (fitted[:2, 2:4] == (255, 0, 0)).all()
        assert (fitted[4:, 2:4] == (0, 0, 255)).all()

    @pytest.mark.parametrize("size", [(128, 1), (1, 128), (77, 31), (3, 3)])
    @pytest.mark.parametrize("shape", [(1, 1), (1, 9), (7, 30), (150, 200)])
    def test_fill_leaves_no_lamp_dark(self, size, shape):
        pixels = np.full((*size, 3), 90)
        for drift in (False, True):
            assert self.show(pixels, *shape, look_drift=drift,
                             beat=0.7).min() > 89

    def test_only_what_is_seen_is_enlarged(self, monkeypatch):
        """One narrow and tall picture took 0.6 s, or held the output that
        long: it was made 33792 rows high for the one that shows."""
        sizes = []
        resize = Image.Image.resize

        def spy(image, size, *args, **kw):
            sizes.append(tuple(size))
            return resize(image, size, *args, **kw)
        monkeypatch.setattr(Image.Image, "resize", spy)
        ramp = np.repeat(np.arange(128)[:, None, None], 3, axis=2)
        for pixels, rows, cols, drift in (
                (ramp, 1, 264, False), (ramp, 1, 264, True),
                (ramp.transpose(1, 0, 2), 40, 3, False)):
            shown = self.show(pixels, rows, cols, look_drift=drift)
            assert np.abs(shown - 63.5).max() <= 1      # its middle
        assert sizes == [(264, 1), (264, 1), (3, 40)]

    def test_the_first_frame_reads_no_file(self):
        """It runs on the output thread, under the edit lock."""
        code = (
            "import sys\n"
            "from effects.content import _picture_content\n"
            "seen = []\n"
            "sys.addaudithook(lambda event, args: seen.append(args[0])\n"
            "                 if event in ('open', 'import') else None)\n"
            f"made = _picture_content({_photo(4, 4)!r}, False, True, 5, 9)\n"
            "assert made.rgb.any()\n"
            "assert not seen, seen\n")
        done = subprocess.run([sys.executable, "-c", code], text=True,
                              capture_output=True, cwd=ROOT)
        assert done.returncode == 0, done.stderr

    def test_it_drifts_to_the_left_and_comes_back(self):
        pixels = np.zeros((4, 8, 3))
        pixels[:, 5] = 255
        def at(beat):
            return self.show(pixels, 4, 8, beat, look_drift=True)[0, :, 0]
        assert at(0).argmax() == 5
        assert at(4).argmax() == 3
        assert np.allclose(at(1)[4:6], 127.5)       # half way
        assert np.allclose(at(16), at(0))
        assert np.allclose(at(12)[7], 255)          # from the right again

    def test_a_broken_one_is_dark(self):
        for data in ("", "?", "AAAA", _stored(np.zeros((200, 200, 3))),
                     base64.b64encode(b"\x89PNG\r\n\x1a\nxx").decode()):
            assert decode_picture(data) is None
            shown = look_content(_look("picture", look_picture=data), 3, 4)
            assert not shown.rgb.any() and shown.cycle_beats == 0


class TestPictureFile:
    def save(self, tmp_path, image, name="p.png", **kw):
        path = str(tmp_path / name)
        image.save(path, **kw)
        return path

    @pytest.mark.parametrize("name", ["p.png", "p.jpg", "p.bmp", "p.gif",
                                      "p.webp"])
    def test_every_kind_is_scaled_down(self, tmp_path, name):
        path = self.save(tmp_path, Image.new("RGB", (900, 300), (200, 40, 0)),
                         name)
        image = decode_picture(read_picture(path))
        assert image.size == (128, 43)
        assert np.abs(np.asarray(image).astype(int) - (200, 40, 0)).max() < 12

    def test_a_small_one_keeps_its_pixels(self, tmp_path):
        pixels = np.arange(5 * 7 * 3, dtype=np.uint8).reshape(5, 7, 3)
        path = self.save(tmp_path, Image.fromarray(pixels, "RGB"))
        assert np.array_equal(np.asarray(decode_picture(read_picture(path))),
                              pixels)

    def test_transparent_is_dark(self, tmp_path):
        image = Image.new("RGBA", (4, 4), (255, 255, 255, 0))
        image.putpixel((1, 1), (255, 0, 0, 255))
        shown = np.asarray(decode_picture(
            read_picture(self.save(tmp_path, image))))
        assert shown.sum() == 255 and shown[1, 1, 0] == 255

    @pytest.mark.parametrize("mode", ["I;16", "I;16B"])
    def test_sixteen_bits_of_grey(self, tmp_path, mode):
        eight = np.arange(256, dtype=np.uint16).reshape(16, 16)
        image = Image.frombytes(mode, (16, 16), (eight * 257).astype(
            ">u2" if mode == "I;16B" else "<u2").tobytes())
        shown = np.asarray(decode_picture(
            read_picture(self.save(tmp_path, image))))
        assert (shown == eight[:, :, None]).all()

    def test_a_photo_held_upright(self, tmp_path):
        exif = Image.Exif()
        exif[0x0112] = 6
        path = self.save(tmp_path, Image.new("RGB", (40, 20)), "p.jpg",
                         exif=exif)
        assert decode_picture(read_picture(path)).size == (20, 40)

    def test_limits_come_before_the_decoder(self, tmp_path, monkeypatch):
        path = self.save(tmp_path, Image.new("RGB", (300, 300)))
        monkeypatch.setattr(content, "PICTURE_MAX_PIXELS", 80_000)
        monkeypatch.setattr(Image.Image, "convert", None)
        with pytest.raises(PictureError) as error:
            read_picture(path)
        assert error.value.reason == "pixels"
        monkeypatch.setattr(content, "PICTURE_MAX_BYTES", 100)
        with pytest.raises(PictureError) as error:
            read_picture(path)
        assert error.value.reason == "size"

    def test_no_picture(self, tmp_path):
        path = tmp_path / "p.png"
        whole = self.save(tmp_path, Image.effect_noise((90, 90), 50), "w.png")
        cut = open(whole, "rb").read()[:2000]
        for raw in (b"", b"hello", b"<svg/>", cut):
            path.write_bytes(raw)
            with pytest.raises(PictureError) as error:
                read_picture(str(path))
            assert error.value.reason == "unreadable"
        with pytest.raises(PictureError):
            read_picture(str(tmp_path / "gone.png"))


CONTENT = dict(look_text="Grüße 1", look_picture="QUJD", look_fit=True,
               look_drift=True)


class TestSaved:
    @pytest.mark.parametrize("cls", [ColourBlock, RiffColourBlock])
    def test_round_trip_and_clean_default(self, cls):
        assert not CONTENT.keys() & cls(0, 4, look="wave").to_dict().keys()
        block = cls(0, 4, look="text", **CONTENT)
        assert cls.from_dict(block.to_dict()) == block

    def test_a_project_file_has_the_picture_in_it_once(self, tmp_path):
        picture = _photo()
        blocks = [LightBlock(n, n + 1, "", colour_blocks=[_look(
            "picture", n, n + 1, look_picture=picture)]) for n in range(5)]
        blocks.append(LightBlock(5, 6, "", colour_blocks=[_look(
            "text", 5, 6, look_text="123")]))       # stays a text
        config = Configuration(songs={"S": Song("S", timeline_data=(
            TimelineData(lanes=[LightLane("L", ["G"],
                                          light_blocks=blocks)])))})
        path = tmp_path / "p.lms"
        config.save(str(path))
        assert path.read_text("utf-8").count(picture[:60]) == 1
        lane, = Configuration.load(str(path)).songs["S"].timeline_data.lanes
        assert [b.colour_blocks for b in lane.light_blocks] \
            == [b.colour_blocks for b in blocks]

    def test_a_riff_keeps_it_both_ways(self, qapp):
        from types import SimpleNamespace
        from tests.unit.test_dimmer_spread import _Tempo
        from timeline_ui.save_riff_dialog import SaveRiffDialog
        riff = Riff(name="r", category="c", length_beats=4, colour_blocks=[
            RiffColourBlock(0, 4, look="text", **CONTENT)])
        made = riff.to_light_block(0.0, _Tempo())
        assert made.colour_blocks[0].look_text == "Grüße 1"
        saved = SaveRiffDialog._convert_block_to_riff(
            SimpleNamespace(block=made, bpm=120.0), "n", "c", "", [])
        assert saved.colour_blocks == riff.colour_blocks


def _picture(**kw):
    x = np.linspace(0, 255, 24)
    pixels = np.zeros((6, 24, 3))
    pixels[:, :, 0], pixels[:, :, 2] = x, x[::-1]
    pixels[3:, :, 1] = 80
    return _look("picture", look_picture=_stored(pixels), white=20.0, **kw)


class TestExportPlaysWhatTheRigPlays:
    @pytest.mark.parametrize("block", [
        _look("text", look_text="Hallo", white=20.0),
        _look("text", look_text="Hallo", second_color=BLUE),
        _look("text", look_text="Hallo", effect_speed="1/2"),
        _picture(), _picture(look_drift=True),
        _picture(look_drift=True, look_fit=True)],
        ids=["dark", "blue", "slow", "still", "drift", "fit"])
    def test_every_kind(self, block):
        frames = _assert_alike(
            _mixed(), [_block("static", "line", intensity=208.675)], [block])
        if block.look == "text" or block.look_drift:
            assert len({str(f) for f in frames}) > 5

    def test_a_dimmer_effect_on_top_and_heads(self):
        _assert_alike(_mixed(), [_block("wave", "line")],
                      [_picture(look_drift=True)])
        _assert_alike(Lane((AURA, 0, 0), (AURA, 1, 0), (AURA, 2, 0)), [],
                      [_picture(look_drift=True)])

    @pytest.mark.parametrize("pair", [
        (_look("text", 0, 5, look_text="Hallo", ramp_in=2.0),
         _picture(start=3.0, crossfade=True, look_drift=True)),
        (_picture(end=5.0), ColourBlock(3, 8, green=200.0, crossfade=True))],
        ids=["text-picture", "picture-plain"])
    def test_fades_and_crossfades(self, pair):
        _assert_alike(_mixed(), [_block("wave", "line")], list(pair),
                      times=np.arange(0.1, 7.9, 0.31), blended=True)

    def test_a_picture_on_lamps_without_colour_is_a_grey_one(self):
        """Pure blue is dark there, not as bright as white."""
        frames = {}
        for rgb in (WHITE, (0, 0, 255)):
            block = _look("picture", look_picture=_stored([[rgb]]))
            frame = _assert_alike(Lane((PANEL, 0, 0)),
                                  [_block("static", intensity=255.0)],
                                  [block], times=[1.0])[0]
            frames[rgb] = sorted(frame[0])[-20]    # a pixel, no master
        assert frames[WHITE] == 255 and 0 < frames[0, 0, 255] < 60

    def test_a_wheel_takes_the_nearest_slot(self):
        """Not the block's own slot, and no white emitter of the block."""
        lane = Lane((HEAD, 0, 0), (PAR, 1, 0))
        plain = _assert_alike(lane, [_block()], [_picture()], times=[1.0])
        other = _assert_alike(lane, [_block()], [_picture(
            color_mode="Wheel", color_wheel_position=77)], times=[1.0])
        assert plain == other


class TestLoops:
    def steps(self, block, end=60.0, lane=None):
        lane = lane or Lane((BAR, 0, 0))
        return generate_unified_sequence_steps(
            lane.sorted, lane.ids, lane.defs, LightBlock(
                0, end, "", colour_blocks=[block]), 120.0,
            config=lane.config)

    def test_a_running_text_loops_from_dark_to_dark_on_a_beat(self):
        lane = Lane((BAR, 0, 0))
        block = _look("text", end=60.0, look_text="HALLO")
        # 10 columns and 29 pixels of letters: 39 steps, 6 in a beat
        held = look_content(block, 1, 10)
        assert look_cycle_beats("text", False, held) == 7
        loop = find_loop([[], [block], [], []], 120.0, lane.sorted, 60000,
                         None, lane_surface(lane.config, lane.sorted))
        assert loop.length_ms == 3500
        steps, loops = self.steps(block)
        assert loops and sum(int(s.get("Hold")) for s in steps) == 3500
        assert len(steps) <= 42

    def test_what_stands_still_is_one_step(self):
        for block in (_look("text", end=60.0, look_text="I"),
                      _picture(end=60.0)):
            steps, loops = self.steps(block)
            assert len(steps) == 1 and not loops

    def test_a_drifting_picture_repeats_after_four_bars(self):
        steps, loops = self.steps(_picture(end=60.0, look_drift=True))
        assert loops and sum(int(s.get("Hold")) for s in steps) == 8000
        assert len(steps) <= 80

    @pytest.mark.parametrize("path", ["loop", "lane"])
    @pytest.mark.parametrize("width, bpm", [(64, 120), (128, 120),
                                            (256, 60)])
    def test_a_wide_picture_skips_no_column(self, width, bpm, path):
        """One white column passes over every pixel, in the export too."""
        from utils.to_xml.unified_sequence import (
            LaneSampler, generate_lane_segment_steps)
        lane = Lane(*[(BAR, x, 0) for _ in range(4) for x in (-1.1, 0, 1.1)])
        for n, f in enumerate(lane.fixtures):
            f.z = 1 + 0.5 * (n // 3)
        pixels = np.zeros((512 // width, 128, 3))   # 4 rows of the grid
        pixels[:, 60:62 if width == 64 else 61] = 255    # one on the grid
        end = 16 * 60 / bpm
        envelope = LightBlock(0, end, "", dimmer_blocks=[
            _block("static", end_time=end, intensity=255.0)], colour_blocks=[
            _look("picture", end=end, look_picture=_stored(pixels),
                  look_drift=True)])
        surface = lane_surface(lane.config, lane.sorted)
        assert (surface.rows, surface.cols) == (4, 30)
        assert look_content(envelope.colour_blocks[0], 4, 30).rgb.shape[1] \
            == width
        if path == "loop":
            steps, _ = generate_unified_sequence_steps(
                lane.sorted, lane.ids, lane.defs, envelope, bpm,
                config=lane.config)
        else:
            steps = generate_lane_segment_steps(
                lane.sorted, lane.ids, lane.defs, LaneSampler([envelope]),
                [envelope], bpm, all_lane_fixtures=lane.sorted,
                config=lane.config)[0]
        frames = [_parse_step(step) for step in steps]
        peaks = [max(frame.get(i, {}).get(channel, 0) for frame in frames)
                 for i in range(12) for channel in range(0, 40, 4)]
        assert min(peaks) > (250 if width > 80 else 128)

    def test_every_step_is_one_column(self):
        """Sampled on the beat: no column is skipped or shown twice."""
        steps, _ = self.steps(_look("text", end=6.0, look_text="HALLO WELT",
                                    second_color=BLUE), end=6.0)
        holds = {int(s.get("Hold")) for s in steps}
        assert holds <= {83, 84, *(n + d for n in (167, 250, 333, 417, 500,
                                                  583, 667, 750, 833)
                                   for d in (-1, 0, 1))}


def test_the_festival_rig_stays_fast():
    """Measured below 1.5 ms a frame; the bound is for a busy computer. The
    picture is read once, not in every frame."""
    from utils.artnet.dmx_manager import DMXManager
    from utils.fixture_utils import load_fixture_definitions_from_qlc
    config = Configuration.load("demos/rigs/festival_mainstage.lms")
    manager = DMXManager(config, load_fixture_definitions_from_qlc(
        {(f.manufacturer, f.model) for f in config.fixtures}))
    for look in (_look("text", end=30.0, look_text="DIE LICHTMASCHINE",
                       second_color=BLUE, ramp_in=30.0),
                 _look("picture", end=30.0, look_picture=_photo(),
                       look_drift=True, ramp_in=30.0)):
        block = LightBlock(0, 30, "", dimmer_blocks=[
            DimmerBlock(0, 30, effect_type="wave")], colour_blocks=[look])
        times = []
        for n in range(20):
            if n == 1:
                before = (content._text_content.cache_info().misses,
                          content._picture_content.cache_info().misses)
            start = time.perf_counter()
            manager.clear_active_blocks()
            manager.schedule_lane("L", config.fixtures, [block], 2 + n / 44)
            manager.update_dmx(2 + n / 44)
            times.append(time.perf_counter() - start)
        assert before == (content._text_content.cache_info().misses,
                          content._picture_content.cache_info().misses)
        assert sorted(times)[10] < 0.010, look.look


class TestDialog:
    @pytest.fixture
    def make(self, qapp):
        from timeline_ui.colour_block_dialog import ColourBlockDialog
        made = []

        def dialog(block, rows=5):
            made.append(ColourBlockDialog(block, grid=grid(*[12] * rows)))
            return made[-1]
        yield dialog
        for d in made:
            d.deleteLater()

    def choose(self, dialog, look):
        dialog.look_combo.setCurrentIndex(dialog.look_combo.findData(look))

    def shown(self, dialog):
        return [name for name in (
            "text_edit", "picture_row", "fit_combo", "drift_combo",
            "speed_combo", "second_row", "look_preview", "look_hint")
            if not getattr(dialog, name).isHidden()]

    def test_only_what_has_an_effect_is_shown(self, make):
        dialog = make(ColourBlock(0, 4, red=255))
        assert self.shown(dialog) == []
        self.choose(dialog, "text")
        assert self.shown(dialog) == ["text_edit", "speed_combo",
                                      "second_row", "look_preview",
                                      "look_hint"]
        dialog.text_edit.setText("Hallo")
        assert "look_hint" not in self.shown(dialog)
        self.choose(dialog, "picture")
        assert self.shown(dialog) == ["picture_row", "fit_combo",
                                      "drift_combo", "look_preview",
                                      "look_hint"]
        dialog.drift_combo.setCurrentIndex(1)
        assert "speed_combo" in self.shown(dialog)
        self.choose(dialog, "wave")
        assert self.shown(dialog) == ["speed_combo", "second_row",
                                      "look_preview"]

    def test_too_few_rows_are_said_plainly(self, make):
        block = _look("text", look_text="Hallo")
        hint = make(block, rows=3).look_hint
        assert not hint.isHidden()
        assert "5" in hint.text() and "3" in hint.text()
        assert make(block, rows=5).look_hint.isHidden()

    def test_ok_writes_the_text(self, make):
        dialog = make(ColourBlock(0, 4, red=255))
        self.choose(dialog, "text")
        dialog.text_edit.setText("Hallo")
        dialog.accept()
        assert (dialog.block.look, dialog.block.look_text) \
            == ("text", "Hallo")

    def test_half_a_sign_at_the_limit_is_dropped(self, make, tmp_path):
        """The field counts in halves of an emoji, and half of one cannot be
        written to a file."""
        dialog = make(ColourBlock(0, 4, red=255))
        self.choose(dialog, "text")
        dialog.text_edit.insert("a" * 199 + "\U0001f44d")
        dialog.accept()
        assert dialog.block.look_text == "a" * 199
        config = Configuration(songs={"S": Song("S", timeline_data=(
            TimelineData(lanes=[LightLane("L", ["G"], light_blocks=[
                LightBlock(0, 4, "", colour_blocks=[dialog.block])])])))})
        config.save(str(tmp_path / "p.lms"))

    def test_what_stands_still_keeps_no_speed(self, make):
        from timeline_ui.light_block_widget import look_segment_label
        for drift, speed in ((0, "1"), (1, "2")):
            dialog = make(_look("wave", effect_speed="2"))
            self.choose(dialog, "picture")
            dialog.set_picture(_photo(4, 4))
            dialog.drift_combo.setCurrentIndex(drift)
            dialog.accept()
            block = dialog.block
            assert block.effect_speed == speed
            assert look_segment_label(
                block.look, block.effect_speed, (255, 0, 0, 0)) \
                == ("PICTURE 2" if drift else "PICTURE")

    def test_ok_writes_the_picture(self, make, tmp_path):
        path = str(tmp_path / "p.png")
        Image.new("RGB", (600, 300), (0, 200, 0)).save(path)
        dialog = make(ColourBlock(0, 4, red=255))
        self.choose(dialog, "picture")
        assert dialog.picture_view.isHidden()
        dialog.load_picture(path)
        assert not dialog.picture_view.isHidden()
        dialog.fit_combo.setCurrentIndex(1)
        dialog.drift_combo.setCurrentIndex(1)
        dialog.accept()
        block = dialog.block
        assert decode_picture(block.look_picture).size == (128, 64)
        assert (block.look, block.look_fit, block.look_drift) \
            == ("picture", True, True)

    def test_a_bad_file_is_refused_with_a_reason(self, make, tmp_path,
                                                 monkeypatch):
        from PyQt6.QtWidgets import QMessageBox
        said = []
        monkeypatch.setattr(QMessageBox, "warning",
                            lambda *args: said.append(args[2]))
        path = tmp_path / "p.png"
        path.write_bytes(b"nothing")
        dialog = make(_picture())
        before = dialog._picture
        dialog.load_picture(str(path))
        monkeypatch.setattr(content, "PICTURE_MAX_BYTES", 3)
        dialog.load_picture(str(path))
        assert len(set(said)) == 2
        assert dialog._picture == before

    def test_an_untouched_ok_changes_nothing(self, make):
        for block in (_look("text", look_text="Hallo"),
                      _picture(look_drift=True),
                      _look("picture", look_picture="broken")):
            before = block.to_dict()
            dialog = make(block)
            dialog.accept()
            assert dialog.applied_change is None
            assert block.to_dict() == before

    def test_another_look_leaves_nothing_behind(self, make):
        for look in ("", "wave", "text"):
            dialog = make(_picture(look_drift=True, look_fit=True))
            self.choose(dialog, look)
            dialog.accept()
            assert not CONTENT.keys() & dialog.block.to_dict().keys()


def test_the_label_and_the_fill(qapp):
    from timeline_ui.light_block_widget import (look_gradient,
                                                look_segment_label)
    from PyQt6.QtGui import QColor
    red = (255, 0, 0, 0)
    assert look_segment_label("text", "1", red, BLUE, "Hallo") \
        == "TEXT Hallo · RED · #003CFF"
    assert look_segment_label("text", "2", red) == "TEXT 2 RED"
    assert look_segment_label("picture", "1", red) == "PICTURE"
    stops = look_gradient(0, "picture", QColor("red"), None,
                          look_content(_picture(), 1, 6).rgb[0]).stops()
    assert len(stops) == 6
    assert stops[0][1].blue() > stops[0][1].red()
    assert stops[-1][1].red() > stops[-1][1].blue()


# -- the pool: texts and pictures for the Live tab and the MIDI boards --------

HALLO = SavedLook("text", "2", look_text="HALLO")


def _pool_config(rows=7, **pool):
    lane = Lane(*[(BAR, 0, 0)] * rows)
    for n, f in enumerate(lane.fixtures):
        f.z = 1 + 0.5 * n
        f.universe, f.address = 1 + n // 12, 1 + 40 * (n % 12)
    lane.config.look_pool = dict(pool)
    return lane


class TestPool:
    def test_round_trip_and_no_key_without_one(self, tmp_path):
        config, path = Configuration(), str(tmp_path / "p.lms")
        config.save(path)
        assert "look_pool" not in open(path, encoding="utf-8").read()
        config.look_pool = {
            "Hello: you": HALLO, "7": SavedLook("text", look_text="7"),
            "Photo": SavedLook("picture", look_picture=_photo(),
                               look_fit=True, look_drift=True)}
        config.save(path)
        assert Configuration.load(path).look_pool == config.look_pool

    @pytest.mark.parametrize("saved", [
        HALLO, SavedLook("picture", look_picture=_photo(64, 32),
                         look_drift=True)], ids=["text", "picture"])
    def test_the_live_tab_shows_what_the_timeline_does(self, saved):
        """The same moment of the same look, in the colour of the swatch."""
        lane = _pool_config(X=saved)
        maps = lane.manager.fixture_maps
        state = SimpleNamespace(
            colours={"G": "red"}, looks={"G": "pool:X"}, bpm=120.0,
            submasters={"G": 100})
        layer = LiveBuskLayer(state, lambda: lane.config,
                              [("red", "Red", "#FF0000", None)])
        layer.set_fixture_maps(maps)
        layer.render(10.0)
        frame = layer.render(11.5)
        plan = LookPlan(lane_surface(lane.config, lane.sorted), lane.sorted,
                        maps)
        block = ColourBlock(0, 8, red=255, **vars(saved))
        shown = plan.sample_block(block, 1.5, 120.0)
        values, masks = {}, {}
        plan.put_colours(values, masks, shown, {})
        assert any(values[1])
        assert bytes(frame[1][0]) == bytes(values[1])

    def test_a_deleted_one_leaves_the_lamps_alone(self):
        lane = _pool_config()
        state = SimpleNamespace(looks={"G": "pool:gone"}, bpm=120.0,
                                submasters={"G": 100})
        layer = LiveBuskLayer(state, lambda: lane.config, {})
        layer.set_fixture_maps(lane.manager.fixture_maps)
        assert not layer.render(10.0)


class TestPoolInTheDialog:
    @pytest.fixture
    def make(self, qapp):
        from timeline_ui.colour_block_dialog import ColourBlockDialog
        made = []

        def dialog(block, config=None):
            made.append(ColourBlockDialog(block, config=config or Configuration(
                look_pool={"Hi": HALLO,
                           "Photo": SavedLook("picture",
                                              look_picture=_photo(4, 4))})))
            return made[-1]
        yield dialog
        for d in made:
            d.deleteLater()

    @staticmethod
    def names(dialog):
        combo = dialog.pool_combo
        return [combo.itemData(n) for n in range(1, combo.count())]

    def test_only_for_texts_and_pictures_each_with_its_own(self, make):
        dialog = make(ColourBlock(0, 4, look="wave"))
        assert dialog.pool_row.isHidden()
        dialog.look_combo.setCurrentIndex(dialog.look_combo.findData("text"))
        assert not dialog.pool_row.isHidden() and self.names(dialog) == ["Hi"]
        dialog.look_combo.setCurrentIndex(
            dialog.look_combo.findData("picture"))
        assert self.names(dialog) == ["Photo"]

    def test_without_a_project_there_is_no_pool(self, qapp):
        from timeline_ui.colour_block_dialog import ColourBlockDialog
        dialog = ColourBlockDialog(_look("text", look_text="A"))
        assert dialog.pool_row.isHidden()
        dialog.deleteLater()

    def test_the_block_shows_which_one_it_is(self, make):
        same = make(_look("text", look_text="HALLO", effect_speed="2"))
        assert same.pool_combo.currentData() == "Hi"
        other = make(_look("text", look_text="HALLO"))
        assert other.pool_combo.currentData() is None
        assert not other.pool_delete_btn.isEnabled()

    def test_take_one(self, make):
        dialog = make(_look("text", look_text="OLD"))
        dialog.pool_combo.setCurrentIndex(1)
        dialog.pool_combo.activated.emit(1)
        assert dialog.pool_delete_btn.isEnabled()
        dialog.accept()
        assert (dialog.block.look_text, dialog.block.effect_speed) \
            == ("HALLO", "2")
        dialog = make(_look("picture"))
        assert not dialog.pool_save_btn.isEnabled()
        dialog.pool_combo.setCurrentIndex(1)
        dialog.pool_combo.activated.emit(1)
        dialog.accept()
        assert dialog.block.look_picture == _photo(4, 4)

    def test_save_acts_without_ok(self, make):
        dialog = make(_look("text", look_text="NEW", effect_speed="4"))
        dialog.save_to_pool("  My \n text ")
        dialog.reject()
        assert dialog.config.look_pool["My text"] \
            == SavedLook("text", "4", look_text="NEW")
        assert dialog.pool_combo.currentData() == "My text"
        dialog.save_to_pool("   ")
        assert len(dialog.config.look_pool) == 3

    def test_half_an_emoji_in_a_long_name(self, make, tmp_path):
        dialog = make(_look("text", look_text="NEW"))
        dialog.save_to_pool("a" * 39 + "\ud83d")
        assert "a" * 39 in dialog.config.look_pool
        dialog.config.save(str(tmp_path / "p.lms"))

    @pytest.mark.parametrize("yes", [False, True])
    def test_replace_and_delete_ask(self, make, monkeypatch, yes):
        from PyQt6.QtWidgets import QMessageBox
        asked = []

        def question(_parent, title, *_rest):
            asked.append(title)
            return QMessageBox.StandardButton.Yes if yes \
                else QMessageBox.StandardButton.No
        monkeypatch.setattr(QMessageBox, "question", question)
        dialog = make(_look("text", look_text="NEW"))
        dialog.save_to_pool("Hi")
        assert dialog.config.look_pool["Hi"].look_text \
            == ("NEW" if yes else "HALLO")
        dialog.pool_combo.setCurrentIndex(1)
        dialog._refresh_pool_buttons()
        dialog.pool_delete_btn.click()
        assert ("Hi" in dialog.config.look_pool) is not yes
        assert len(asked) == 2
        assert dialog.text_edit.text() == "NEW"
