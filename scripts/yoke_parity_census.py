"""Yoke pan/tilt census: the .qxw export vs native output on the WIRE
(docs/yoke-export-parity-plan.md, Stage 0).

Movers whose definition resolves a real yoke (utils/yoke.fixture_yoke)
are aimed in solver convention; native output converts them to the
real yoke in the output arbiter (OutputArbiter._hardware_frame), the
export converts each step at generation time. This script measures how
far the two land apart.

For every export Sequence that carries a movement block (both the
envelope path and the lane-sampled path of utils/to_xml), at every
step's sample instant, it compares the exported pan/tilt (coarse and
fine; a channel the step does not write is 0, as QLC+ loads it) with
the native wire frame: a DMXManager of the envelope's OWN song (its
song structure, so the tempo is the one native plays) renders the
step's envelopes at that instant with the safe idle state on, like
show playback (a movement writes its 16-bit solver value, coarse and
fine, since Stage 4 of the plan), and the arbiter's own
``_hardware_frame`` converts the result like the packets bound for the node. A FadeIn step reaches its values at the end of its fade, so it is
compared there (utils/to_xml/step_fades.py).

Only movers the arbiter rewrites are counted (a resolved yoke chain or
an inverted pan/tilt). Per file and mover (manufacturer and model) and
axis it reports:

- exact / +-1 / more: the coarse byte, export minus wire;
- exact16: coarse AND fine equal;
- mean and max error in degrees (16-bit values at the map's range);
- pan swings between consecutive steps of one Sequence, counted per
  side (native, export) and how many happen at the same step on both
  sides: FULL turns (a jump of FULL_TURN_DEGREES or more: the yoke
  picked the other alias of a 540 degree pan, 360 degrees away) and
  HALF turns (HALF_TURN_DEGREES up to a full turn: the pan swings round
  while the beam passes near the pan axis, where the pan angle is
  degenerate). Both kinds are also split by where the step pair lies:
  inside ONE movement block, inside a movement crossfade, or across a
  block boundary (Stage 3: a block keeps its pan alias, so in-block
  full turns should be 0 except where a figure cannot stay inside the
  yoke; the tilt-flip alias of 2026-11-23 removes the in-block half
  turns where the figure allows it);
- tilt swings by the same context: a tilt jump of TILT_SWING_DEGREES or
  more between consecutive steps while the pan stays under a half turn
  (the tilt-flip alias can mirror the tilt across the pan axis without
  a pan swing, which the pan counts cannot see).

Native renders with the playback layer's pan alias references (each
movement block's pan track, utils/pan_track), as the arbiter applies
them to the frame bound for the node.

Usage (from anywhere; PYTHONHASHSEED does not matter here):
    python scripts/yoke_parity_census.py                (default files)
    python scripts/yoke_parity_census.py FILE [FILE ...]

The default files are the demo shows, the reference project and the
test fixtures. The numbers depend on the definitions the machine
resolves (a GDTF file in the user library or gdtf_fixtures/ shadows a
.qxf), so compare runs on ONE machine.
"""
import glob
import os
import sys
import tempfile
from collections import defaultdict, namedtuple
from dataclasses import dataclass, field

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, REPO_ROOT)

from config.models import Configuration                    # noqa: E402
from utils.artnet.arbiter import OutputArbiter             # noqa: E402
from utils.artnet.dmx_manager import DMXManager            # noqa: E402
from utils.create_workspace import create_qlc_workspace    # noqa: E402
from utils.export_cli import DEFAULT_VC_OPTIONS            # noqa: E402
from utils.to_xml import unified_sequence                  # noqa: E402
from utils.to_xml.step_fades import parse_step_values      # noqa: E402
from utils.yoke import fixture_yoke                        # noqa: E402

#: Pan jumps between consecutive samples (a few tens of ms apart, so a
#: real move is far smaller). A full-turn alias swing is 360 degrees
#: give or take the motion of one step; the half turns measured in the
#: demos sit between 150 and 210 degrees with the tilt unchanged.
FULL_TURN_DEGREES = 270.0
HALF_TURN_DEGREES = 120.0
#: A tilt jump this large between consecutive samples is a swing too:
#: the tilt mirrored across the pan axis (the tilt-flip alias) where the
#: pan does not swing with it.
TILT_SWING_DEGREES = 90.0

DEFAULT_PATTERNS = ("demos/shows/*.lms", "demos/reference/*.yaml",
                    "tests/fixtures/*.yaml", "tests/fixtures/*.lms")


def default_files():
    return sorted(path for pattern in DEFAULT_PATTERNS
                  for path in glob.glob(os.path.join(REPO_ROOT, pattern)))


@dataclass
class AxisStats:
    """One mover type's pan or tilt over every sample of one file."""
    has_fine: bool = False
    n: int = 0
    exact: int = 0
    off_by_one: int = 0
    more: int = 0
    exact16: int = 0
    deg_sum: float = 0.0
    deg_max: float = 0.0

    def add(self, export16, wire16, value_range):
        delta = (export16 >> 8) - (wire16 >> 8)
        self.n += 1
        if delta == 0:
            self.exact += 1
        elif abs(delta) == 1:
            self.off_by_one += 1
        else:
            self.more += 1
        self.exact16 += export16 == wire16
        deg = abs(export16 - wire16) / 65535.0 * value_range
        self.deg_sum += deg
        self.deg_max = max(self.deg_max, deg)

    @property
    def deg_mean(self):
        return self.deg_sum / self.n if self.n else 0.0


def swing_kind(degrees):
    """'full', 'half' or None for one pan jump."""
    if degrees >= FULL_TURN_DEGREES:
        return "full"
    if degrees >= HALF_TURN_DEGREES:
        return "half"
    return None


#: Where a step pair lies (Stage 3 of the plan): both instants inside
#: the same single movement block, either inside a movement crossfade,
#: or across a block boundary.
CONTEXTS = ("block", "crossfade", "boundary")


@dataclass
class FlipStats:
    """Pan swings between consecutive steps of one Sequence:
    {kind: count} per side, and how many land on the same step with the
    same kind on both sides; both kinds also per context
    ({context: {side: count}}, CONTEXTS); and the tilt swings without a
    pan swing per context (``tilt_by_context``, TILT_SWING_DEGREES)."""
    pairs: int = 0
    native: dict = field(default_factory=lambda: {"full": 0, "half": 0})
    export: dict = field(default_factory=lambda: {"full": 0, "half": 0})
    both: dict = field(default_factory=lambda: {"full": 0, "half": 0})
    full_by_context: dict = field(default_factory=lambda: {
        context: {"native": 0, "export": 0} for context in CONTEXTS})
    half_by_context: dict = field(default_factory=lambda: {
        context: {"native": 0, "export": 0} for context in CONTEXTS})
    tilt_by_context: dict = field(default_factory=lambda: {
        context: {"native": 0, "export": 0} for context in CONTEXTS})

    def add(self, native_degrees, export_degrees, context="block",
            native_tilt=0.0, export_tilt=0.0):
        self.pairs += 1
        nat, exp = swing_kind(native_degrees), swing_kind(export_degrees)
        if nat:
            self.native[nat] += 1
        if exp:
            self.export[exp] += 1
        if nat and nat == exp:
            self.both[nat] += 1
        if nat == "full":
            self.full_by_context[context]["native"] += 1
        if exp == "full":
            self.full_by_context[context]["export"] += 1
        if nat == "half":
            self.half_by_context[context]["native"] += 1
        if exp == "half":
            self.half_by_context[context]["export"] += 1
        if not nat and native_tilt >= TILT_SWING_DEGREES:
            self.tilt_by_context[context]["native"] += 1
        if not exp and export_tilt >= TILT_SWING_DEGREES:
            self.tilt_by_context[context]["export"] += 1


@dataclass
class MoverReport:
    pan: AxisStats = field(default_factory=AxisStats)
    tilt: AxisStats = field(default_factory=AxisStats)
    flips: FlipStats = field(default_factory=FlipStats)


#: One generated Sequence: the song structure of its song, its steps and
#: start (ms), the envelopes it was built from, the generator's keyword
#: arguments and which export path built it ("envelope" or "lane").
Record = namedtuple("Record",
                    "structure steps start_ms envelopes kwargs path times")


class _NoSender:
    """The arbiter is only used for its pure _hardware_frame; it must
    never open a socket."""

    def send_dmx(self, *args, **kwargs):     # pragma: no cover
        raise RuntimeError("the census never sends")


def _record_exports(config):
    """Export ``config`` and return one Record per generated Sequence.
    The two step
    generators are wrapped for the duration of the export; their caller
    (utils/to_xml/shows_to_xml.py) holds the song structure as a local,
    which is the only way to learn the Sequence's own song."""
    records = []
    real_env = unified_sequence.generate_unified_sequence_steps
    real_lane = unified_sequence.generate_lane_segment_steps
    real_build = unified_sequence.build_unified_step
    built = []          # (exact sample time, ms) of the steps built

    def build(*args, **kwargs):
        if "time_s" in kwargs:      # the envelope path
            built.append((kwargs["time_s"], kwargs["step_duration_ms"]))
        return real_build(*args, **kwargs)

    def caller_structure():
        local = sys._getframe(2).f_locals
        if "song_structure" not in local:
            raise RuntimeError(
                "yoke_parity_census: the export caller no longer holds "
                "'song_structure'; update _record_exports")
        return local["song_structure"]

    def envelope_path(*args, **kwargs):
        built.clear()
        steps, loops = real_env(*args, **kwargs)
        env = kwargs["light_block"]
        start_ms = int(unified_sequence.envelope_bounds(env)[0] * 1000)
        # Steps are sampled at exact fractions of a millisecond.
        times, at = {}, start_ms
        for time_s, hold in built:
            times[at] = time_s
            at += hold
        records.append(Record(caller_structure(), steps, start_ms, [env],
                              kwargs, "envelope", times))
        return steps, loops

    def lane_path(*args, **kwargs):
        steps, start_ms = real_lane(*args, **kwargs)
        records.append(Record(caller_structure(), steps, start_ms,
                              list(kwargs["envelopes"]), kwargs, "lane",
                              {}))
        return steps, start_ms

    unified_sequence.generate_unified_sequence_steps = envelope_path
    unified_sequence.generate_lane_segment_steps = lane_path
    unified_sequence.build_unified_step = build
    handle, out = tempfile.mkstemp(suffix=".qxw")
    os.close(handle)
    try:
        options = dict(DEFAULT_VC_OPTIONS)
        options["qlc_target_version"] = "5.2.1"
        create_qlc_workspace(config, options, output_path=out)
    finally:
        unified_sequence.generate_unified_sequence_steps = real_env
        unified_sequence.generate_lane_segment_steps = real_lane
        unified_sequence.build_unified_step = real_build
        os.remove(out)
    return records


def _read16(buf, fmap, coarse, fine):
    value = buf[fmap.get_absolute_address(coarse[0])[1]] << 8
    if fine:
        value |= buf[fmap.get_absolute_address(fine[0])[1]]
    return value


def _exported16(values, fid, coarse, fine):
    value = values.get((fid, coarse[0]), 0) << 8
    if fine:
        value |= values.get((fid, fine[0]), 0)
    return value


def _movement_state(manager):
    """The census lane's movement layers this frame, as
    ((id(block), weight), ...); () when no movement plays."""
    entry = manager.active_blocks.get("L", {}).get("movement")
    if not entry:
        return ()
    return tuple((id(block), weight) for block, weight in entry[1])


def _context(previous_state, state):
    """CONTEXTS entry for a step pair from its two movement states."""
    single = (len(previous_state) == 1 and previous_state[0][1] >= 1.0
              and len(state) == 1 and state[0][1] >= 1.0)
    if single and previous_state[0][0] == state[0][0]:
        return "block"
    if len(previous_state) > 1 or len(state) > 1:
        return "crossfade"
    return "boundary"


def census_config(config):
    """{(manufacturer, model): MoverReport} for one loaded project."""
    arbiter = OutputArbiter(sender=_NoSender())
    managers = {}
    report = defaultdict(MoverReport)
    for structure, steps, start_ms, envelopes, kw, _, times in _record_exports(
            config):
        if not any(env.movement_blocks for env in envelopes):
            continue
        manager = managers.get(id(structure))
        if manager is None:
            # Show playback's manager, the safe idle state on (a
            # movement overwrites the idle fine bytes with its own
            # since Stage 4 of the plan).
            manager = DMXManager(config, kw["fixture_definitions"],
                                 emit_safe_idle=True)
            manager.song_structure = structure
            managers[id(structure)] = manager
        movers = []
        for fx in kw["fixtures"]:
            fmap = manager.fixture_maps.get(fx.name)
            if fmap is None or not (fmap.pan_channels and fmap.tilt_channels):
                continue
            convert, _ = fixture_yoke(fx.manufacturer, fx.model,
                                      getattr(fmap, "mode_name", ""))
            if not (convert or fx.invert_pan or fx.invert_tilt):
                continue
            fid = kw["fixture_id_map"][(fx.universe, fx.address)]
            movers.append((fx, fmap, fid))
        if not movers:
            continue
        seg_start = min(unified_sequence.envelope_bounds(env)[0]
                        for env in envelopes)
        previous = {}
        at = start_ms
        for step in steps:
            fade = int(step.get("FadeIn", "0"))
            t = times.get(at) if not fade else None
            if t is None:
                t = max((at + fade) / 1000.0, seg_start)
            at += fade + int(step.get("Hold", "0"))
            manager.clear_active_blocks()
            manager.schedule_lane("L", kw["all_lane_fixtures"], envelopes, t)
            manager.update_dmx(t)
            # The playback layer's pan alias references go with its
            # frame (Stage 3; the arbiter merges them per mover).
            wire = arbiter._hardware_frame(
                {u: bytearray(buf) for u, buf in manager.dmx_state.items()},
                manager.fixture_maps, dict(manager.pan_references))
            state = _movement_state(manager)
            values = parse_step_values(step.text)
            for fx, fmap, fid in movers:
                mover = report[(fx.manufacturer, fx.model.strip())]
                buf = wire[fmap.universe]
                pans, tilts = [], []
                for stats, coarse, fine, rng in (
                        (mover.pan, fmap.pan_channels, fmap.pan_fine_channels,
                         fmap.pan_range),
                        (mover.tilt, fmap.tilt_channels,
                         fmap.tilt_fine_channels, fmap.tilt_range)):
                    stats.has_fine = bool(fine)
                    exp16 = _exported16(values, fid, coarse, fine)
                    wire16 = _read16(buf, fmap, coarse, fine)
                    stats.add(exp16, wire16, rng)
                    if not pans:
                        pans = [wire16, exp16]
                    else:
                        tilts = [wire16, exp16]
                last = previous.get(fx.name)
                if last is not None:
                    scale = fmap.pan_range / 65535.0
                    tilt_scale = fmap.tilt_range / 65535.0
                    mover.flips.add(abs(pans[0] - last[0][0]) * scale,
                                    abs(pans[1] - last[0][1]) * scale,
                                    _context(last[1], state),
                                    abs(tilts[0] - last[2][0]) * tilt_scale,
                                    abs(tilts[1] - last[2][1]) * tilt_scale)
                previous[fx.name] = (pans, state, tilts)
    return dict(report)


def census_file(path):
    return census_config(Configuration.load(path))


def format_report(label, report):
    lines = [label]
    if not report:
        lines.append("   no yoke-converted movers in a movement Sequence")
    for (manufacturer, model), mover in sorted(report.items()):
        lines.append(f"   {manufacturer} {model}")
        for axis, stats in (("pan", mover.pan), ("tilt", mover.tilt)):
            lines.append(
                f"      {axis:<4} n {stats.n}  exact {stats.exact}  "
                f"+-1 {stats.off_by_one}  more {stats.more}  "
                f"exact16 {stats.exact16}  "
                f"mean {stats.deg_mean:.2f} deg  max {stats.deg_max:.2f} deg"
                f"  fine channel {'yes' if stats.has_fine else 'no'}")
        flips = mover.flips
        for kind in ("full", "half"):
            lines.append(
                f"      {kind}-turn pan swings over {flips.pairs} step "
                f"pairs: native {flips.native[kind]}  "
                f"export {flips.export[kind]}  "
                f"same step {flips.both[kind]}")
        lines.append("      full turns by context: " + "  ".join(
            f"{context} native {counts['native']} export {counts['export']}"
            for context, counts in flips.full_by_context.items()))
        lines.append("      half turns by context: " + "  ".join(
            f"{context} native {counts['native']} export {counts['export']}"
            for context, counts in flips.half_by_context.items()))
        lines.append("      tilt swings by context: " + "  ".join(
            f"{context} native {counts['native']} export {counts['export']}"
            for context, counts in flips.tilt_by_context.items()))
    return "\n".join(lines)


def main(argv):
    paths = argv or default_files()
    for path in paths:
        print(format_report(os.path.relpath(path, REPO_ROOT),
                            census_file(path)), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
