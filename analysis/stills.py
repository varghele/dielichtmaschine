"""Pictures of the 3D view at chosen times, on one sheet with labels.

Drawn in a process of its own: two OpenGL contexts in one process are not
safe, and a crash of the driver must not take the caller along. It opens no
window and needs no display. A picture shows neither strobe nor movement."""

import base64
import io
import os
import sys
from typing import Callable, Optional, Sequence

from analysis import child
from authoring.errors import AuthoringError, unknown

#: Longest side of a sheet. LLMs scale larger pictures down.
MAX_SIDE = 1536
MAX_BYTES = 2_000_000
#: Pictures up to this number -> columns. More are refused.
_COLUMNS = ((1, 1), (4, 2), (12, 3), (24, 4))
MAX_PICTURES = _COLUMNS[-1][0]
_LABEL = 24
_BACK, _FRONT = (24, 24, 28), (235, 235, 235)
#: Places tried in a bar for its brightest moment.
_TRIES = 16


def contact_sheet(project: str, song_name: str,
                  times: Optional[Sequence] = None, camera: str = "Front",
                  kind: str = "jpeg", revision: Optional[str] = None,
                  timeout_s: float = 240.0,
                  cancelled: Optional[Callable[[], bool]] = None) -> dict:
    """Draw the sheet: {"picture": bytes, "size", "pictures": [{"at",
    "seconds"}], "parts_left_out"}. ``times`` are places as
    SongClock.seconds takes them; without them each part gives one, the
    brightest moment of its middle bar. ``kind``: jpeg or png. The project
    is read from its file, as saved; with ``revision`` (the hash of the
    file) another content is refused."""
    from utils.render.camera_presets import CAMERA_PRESETS
    if camera not in CAMERA_PRESETS:
        raise unknown("camera", camera, CAMERA_PRESETS)
    if times is not None and not 1 <= len(times) <= MAX_PICTURES:
        raise AuthoringError("too_many_pictures", f"A sheet has 1 to "
                             f"{MAX_PICTURES} pictures, not {len(times)}")
    order = {"project": os.path.abspath(project), "song": song_name,
             "camera": camera, "kind": kind, "revision": revision,
             "times": None if times is None else [
                 vars(t) if hasattr(t, "part") else t for t in times]}
    try:
        answer = child.run("analysis.stills", order, timeout_s, cancelled)
    except AuthoringError as error:
        if error.code != child.CRASHED:
            raise
        raise AuthoringError(
            "render_failed", f"The pictures could not be drawn ({error}). "
            f"Perhaps there is no OpenGL here") from None
    answer["picture"] = base64.b64decode(answer["picture"])
    return answer


# -- in the child --------------------------------------------------------

def _draw(order) -> dict:
    from analysis.sampler import Sampler
    from config.models import Configuration
    from utils.project_file import content_hash
    config = Configuration.load(order["project"])
    if order["revision"] not in (None, content_hash(order["project"])):
        raise AuthoringError("old_revision", "The project was written while "
                             "the pictures were drawn. Ask for them again")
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
    picture, size = _packed(_sheet(pictures, labels, columns), order["kind"])
    return {"picture": base64.b64encode(picture).decode(), "size": size,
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
        child.ROOT, "resources", "fonts", "Barlow-Medium.ttf"), 17)
    draw = ImageDraw.Draw(sheet)
    for number, (picture, label) in enumerate(zip(pictures, labels)):
        x = number % columns * width
        y = number // columns * (height + _LABEL)
        while len(label) > 4 and draw.textlength(label, font) > width - 12:
            label = label[:-4] + "..."
        draw.text((x + 6, y + 1), label, _FRONT, font)
        sheet.paste(picture, (x, y + _LABEL))
    return sheet


def _packed(sheet, kind) -> tuple:
    """(bytes of the file, [width, height]), smaller when it is too large."""
    while True:
        data = io.BytesIO()
        if kind == "jpeg":
            sheet.save(data, "JPEG", quality=88)
        else:
            sheet.save(data, "PNG", optimize=True)
        if data.tell() <= MAX_BYTES:
            return data.getvalue(), list(sheet.size)
        sheet = sheet.resize((sheet.width * 3 // 4, sheet.height * 3 // 4))


if __name__ == "__main__":
    sys.exit(child.serve(_draw))
