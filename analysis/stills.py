"""Pictures of the 3D view at chosen times, on one sheet with labels.

Drawn in a process of its own: two OpenGL contexts in one process are not
safe, and a crash of the driver must not take the caller along. It opens no
window and needs no display. A picture shows neither strobe nor movement."""

import io
import json
import os
import subprocess
import sys
import time
from typing import Callable, Optional, Sequence

from authoring.errors import AuthoringError, unknown

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
#: Longest side of a sheet. LLMs scale larger pictures down.
MAX_SIDE = 1536
MAX_BYTES = 3_000_000
#: Pictures up to this number -> columns. More are refused.
_COLUMNS = ((1, 1), (4, 2), (12, 3), (24, 4))
MAX_PICTURES = _COLUMNS[-1][0]
_LABEL = 24
_BACK, _FRONT = (24, 24, 28), (235, 235, 235)
#: Places tried in a bar for its brightest moment.
_TRIES = 16


def contact_sheet(project: str, song_name: str, out: str,
                  times: Optional[Sequence] = None, camera: str = "Front",
                  timeout_s: float = 240.0,
                  cancelled: Optional[Callable[[], bool]] = None) -> dict:
    """Draw the sheet into the new file ``out`` (.png or .jpg) and say
    what is on it. ``times`` are places as SongClock.seconds takes them;
    without them each part gives one, the brightest moment of its middle
    bar. The project is read from its file, as saved."""
    from utils.render.camera_presets import CAMERA_PRESETS
    if camera not in CAMERA_PRESETS:
        raise unknown("camera", camera, CAMERA_PRESETS)
    if os.path.splitext(out)[1].lower() not in (".png", ".jpg", ".jpeg"):
        raise AuthoringError("bad_file_name", "The sheet is a .png or .jpg")
    if os.path.lexists(out):
        raise _exists(out)
    if not os.path.isdir(os.path.dirname(os.path.abspath(out))):
        raise AuthoringError("no_folder", "The folder for "
                             f"'{os.path.basename(out)}' does not exist")
    if times is not None and not 1 <= len(times) <= MAX_PICTURES:
        raise AuthoringError("too_many_pictures", f"A sheet has 1 to "
                             f"{MAX_PICTURES} pictures, not {len(times)}")
    order = {"project": os.path.abspath(project), "song": song_name,
             "out": os.path.abspath(out), "camera": camera,
             "times": None if times is None else [
                 vars(t) if hasattr(t, "part") else t for t in times]}
    answer = _in_a_child(order, timeout_s, cancelled)
    if "error" in answer:
        raise AuthoringError(answer["error"], answer["text"],
                             answer.get("candidates", ()))
    return answer


def _in_a_child(order, timeout_s, cancelled) -> dict:
    child = subprocess.Popen(
        [sys.executable, "-m", "analysis.stills"], cwd=ROOT,
        stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL, text=True, encoding="utf-8")
    data, end = json.dumps(order), time.monotonic() + timeout_s
    try:
        while True:
            try:
                said, _none = child.communicate(data, timeout=0.2)
                break
            except subprocess.TimeoutExpired:
                data = None         # it has been sent
            if cancelled and cancelled():
                raise AuthoringError("cancelled", "Cancelled, there is no "
                                     "sheet")
            if time.monotonic() > end:
                raise AuthoringError("too_slow", f"The pictures were not "
                                     f"done after {timeout_s:g} s")
    finally:
        if child.poll() is None:
            child.kill()
            child.communicate()
    try:
        return json.loads(said.strip().splitlines()[-1])
    except (IndexError, ValueError):
        raise AuthoringError(
            "render_failed", "The process that draws the pictures ended "
            f"without a result (code {child.returncode}). Perhaps there is "
            "no OpenGL here") from None


def _exists(out) -> AuthoringError:
    return AuthoringError("file_exists", f"'{os.path.basename(out)}' exists "
                          f"already and is not overwritten. Take another "
                          f"name")


# -- in the child --------------------------------------------------------

def _draw(order) -> dict:
    from analysis.sampler import Sampler
    from config.models import Configuration
    config = Configuration.load(order["project"])
    sampler = Sampler(config, order["song"])
    clock = sampler.clock
    left_out = 0
    if order["times"] is None:
        left_out = max(0, len(clock.labels) - MAX_PICTURES)
        times = [_moment(sampler, label)
                 for label in clock.labels[:MAX_PICTURES]]
    else:
        times = [clock.seconds(place) for place in order["times"]]
    # The very end of the song is dark by definition.
    times = [min(t, clock.duration - 0.001) for t in times]
    columns = next(c for most, c in _COLUMNS if len(times) <= most)
    width = MAX_SIDE // columns // 2 * 2
    if columns == 1:
        width = 1024
    height = width * 9 // 16
    # The space of the font is so narrow that "Verse1 2.3" reads as 12.3.
    labels = [f"{place.part}   {str(place)[len(place.part):].strip()}   "
              f"({t:.1f} s)" for t, place in
              ((t, clock.place(t)) for t in times)]
    pictures = _pictures(config, sampler, times, order["camera"], width,
                         height)
    size = _save(_sheet(pictures, labels, columns), order["out"])
    return {"file": os.path.basename(order["out"]), "size": size,
            "pictures": [{"at": str(clock.place(t)), "seconds": round(t, 2)}
                         for t in times],
            "parts_left_out": left_out}


def _moment(sampler, label) -> float:
    """The brightest moment in the middle bar of a part. Just the middle
    could fall between two pulses."""
    from analysis.lamps import lamp_light
    from utils.artnet.dmx_manager import channel_map_of
    import numpy as np
    clock, part = sampler.clock, sampler.clock.part(label)
    bar = part.num_bars // 2
    start = clock.bounds(label)[0] \
        + clock.structure.get_bars_duration(part, 0, bar)
    length = clock.structure.get_bars_duration(part, bar, 1)
    lamps = [(f, channel_map_of(sampler.manager.fixture_maps, f))
             for f in sampler.config.fixtures]
    times = [start + length * step / _TRIES for step in range(_TRIES)]
    frames = {}
    for seconds in times:
        for universe, values in sampler.at(seconds).items():
            frames.setdefault(universe, []).append(
                np.frombuffer(bytes(values), np.uint8))
    frames = {universe: np.stack(rows) for universe, rows in frames.items()}
    total = np.zeros(_TRIES)
    for fixture, channels in lamps:
        lamp = lamp_light(fixture, channels, frames[fixture.universe])
        if lamp is not None:
            total += lamp.rgb.max(axis=2).mean(axis=1)
    return times[int(total.argmax())]


def _pictures(config, sampler, times, camera, width, height) -> list:
    """With the renderer of the stills and videos, but only the frames
    that are wanted: the light of a frame does not need the ones before."""
    from PIL import Image
    from utils.render.offline_renderer import OfflineRenderer
    renderer = OfflineRenderer(
        config, sampler.song, sampler.manager.fixture_definitions,
        camera_preset_name=camera, width=width, height=height,
        show_gizmos=False)
    structure = sampler.clock.structure
    pictures = []
    try:
        renderer._init_gl_context()
        renderer._init_renderers()
        renderer._init_dmx(structure)
        view = renderer._setup_camera()
        for seconds in times:
            renderer._update_dmx_at_time(seconds, structure)
            renderer._apply_dmx_to_fixtures()
            renderer._render_frame(view)
            pictures.append(Image.frombytes(
                "RGB", (width, height),
                renderer._fbo.read(components=3, alignment=1)).transpose(
                    Image.Transpose.FLIP_TOP_BOTTOM))
    finally:
        renderer._cleanup()
    return pictures


def _sheet(pictures, labels, columns):
    from PIL import Image, ImageDraw, ImageFont
    width, height = pictures[0].size
    rows = -(-len(pictures) // columns)
    sheet = Image.new("RGB", (columns * width, rows * (height + _LABEL)),
                      _BACK)
    font = ImageFont.truetype(os.path.join(
        ROOT, "resources", "fonts", "Barlow-Medium.ttf"), 17)
    draw = ImageDraw.Draw(sheet)
    for number, (picture, label) in enumerate(zip(pictures, labels)):
        x = number % columns * width
        y = number // columns * (height + _LABEL)
        while len(label) > 4 and draw.textlength(label, font) > width - 12:
            label = label[:-4] + "..."
        draw.text((x + 6, y + 1), label, _FRONT, font)
        sheet.paste(picture, (x, y + _LABEL))
    return sheet


def _save(sheet, out) -> list:
    jpeg = not out.lower().endswith(".png")
    while True:
        data = io.BytesIO()
        if jpeg:
            sheet.save(data, "JPEG", quality=88)
        else:
            sheet.save(data, "PNG", optimize=True)
        if data.tell() <= MAX_BYTES:
            break
        sheet = sheet.resize((sheet.width * 3 // 4, sheet.height * 3 // 4))
    try:
        with open(out, "xb") as file:       # x: never an existing one
            file.write(data.getvalue())
    except FileExistsError:
        raise _exists(out) from None
    return list(sheet.size)


def _main() -> int:
    order = json.loads(sys.stdin.read())
    try:
        answer = _draw(order)
    except AuthoringError as error:
        answer = {"error": error.code, "text": str(error),
                  "candidates": error.candidates}
    except Exception as error:
        # Its text could name folders, the kind of it is enough here.
        answer = {"error": "render_failed", "text": "The pictures could not "
                  f"be drawn ({type(error).__name__})"}
    print(json.dumps(answer), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(_main())
