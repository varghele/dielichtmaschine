//! What runs on a lane at a time, and its values for each lamp: the block
//! part of utils/artnet/dmx_manager.py and utils/timeline_sampling.py.

use crate::dimmer::{self, Context, Kept, Levels, Spread};
use crate::motion::{Motion, Target};
use crate::rig::{split16, wheel_slot, Blend, Frame, Lamp, Sink};
use crate::tape::Tape;

/// When a block is on, and its fades (already fitted to its length).
struct Span {
    start: f64,
    end: f64,
    fade_in: f64,
    fade_out: f64,
}

struct Dimmer {
    kind: u8,
    speed: f64,
    intensity: f64,
    down: bool,
    out: bool,
    global: bool,
    phase_per_lamp: bool,
    build: f64,
    spread: Option<Spread>,
}

struct Colour {
    /// Red, green, blue, white, amber, cyan, magenta, yellow, UV, lime.
    values: [f64; 10],
    wheel: Option<i64>,
    nearest: u8,
}

struct Special {
    gobo: i64,
    prism: i64,
    focus: i64,
    zoom: i64,
}

pub struct Lane {
    pub on: bool,
    /// The lamps from left to right, -1 for one without channels; and as
    /// the lane lists them.
    members: Vec<i32>,
    listed: Vec<i32>,
    dimmers: Vec<(Span, Dimmer)>,
    colours: Vec<(Span, Colour)>,
    motions: Vec<(Span, Motion)>,
    specials: Vec<(Span, Special)>,
}

fn blocks<T>(t: &mut Tape, one: impl Fn(&mut Tape) -> T) -> Vec<(Span, T)> {
    t.list(|t| {
        let span = Span { start: t.f(), end: t.f(), fade_in: t.f(), fade_out: t.f() };
        (span, one(t))
    })
}

impl Lane {
    pub fn read(t: &mut Tape, lamps: &[Lamp]) -> Lane {
        let on = t.b();
        let (members, listed) = (t.ints(), t.ints());
        let dimmers = blocks(t, |t| Dimmer {
            kind: t.i() as u8,
            speed: t.f(),
            intensity: t.f(),
            down: t.b(),
            out: t.b(),
            global: t.b(),
            phase_per_lamp: t.b(),
            build: t.f(),
            spread: t.b().then(|| {
                let (centre, count, seed) = (t.b(), t.u(), t.text());
                Spread {
                    centre,
                    count,
                    places: t.list(|t| t.list(|t| t.u())),
                    names: (0..count).map(|n| (format!("{seed} {n}"), 0)).collect(),
                }
            }),
        });
        let colours = blocks(t, |t| {
            let values: [f64; 10] = t.array();
            let wheel = t.i();
            Colour {
                wheel: (wheel >= 0).then_some(wheel),
                nearest: wheel_slot([values[0], values[1], values[2]]),
                values,
            }
        });
        let mut motions = blocks(t, |t| Motion {
            shape: t.i() as u8,
            speed: t.f(),
            centre: (t.f(), t.f()),
            pan_limits: (t.f(), t.f()),
            tilt_limits: (t.f(), t.f()),
            amplitude: (t.f(), t.f()),
            ratio: (t.f(), t.f()),
            phase: t.b().then(|| t.f()),
            target: match t.i() {
                0 => Target::Manual,
                1 => Target::Point(t.array()),
                _ => Target::Plane(t.array(), t.array(), t.array()),
            },
            centres: Vec::new(),
            tracks: Vec::new(),
        });
        let specials = blocks(t, |t| Special {
            gobo: t.i(),
            prism: t.i(),
            focus: t.i(),
            zoom: t.i(),
        });
        for (_, motion) in &mut motions {
            motion.prepare(lamps, &members);
        }
        Lane { on, members, listed, dimmers, colours, motions, specials }
    }

    pub fn name_seeds(&mut self, kept: &mut Kept) {
        for (_, block) in &mut self.dimmers {
            for (name, id) in block.spread.iter_mut().flat_map(|s| &mut s.names) {
                *id = kept.name_id(name);
            }
        }
    }

    /// The pan tracks of all movements, before they are needed.
    pub fn build_tracks(&mut self, lamps: &[Lamp], bpm_at: impl Fn(f64) -> f64) {
        let total = self.members.len();
        for (span, motion) in &mut self.motions {
            let (_, cycles) = motion.phase(0.0, span.end - span.start, bpm_at(span.start));
            for (index, member) in self.members.iter().enumerate() {
                if *member >= 0 {
                    motion.reference(&lamps[*member as usize], 0.0, cycles, index, total);
                }
            }
        }
    }
}

/// Draws the numbers of the blocks that begin within a second, some lamps in
/// each frame: all at once they would make the first frame a long one.
pub fn look_ahead(lanes: &[Lane], lamps: &[Lamp], t: f64, kept: &mut Kept) {
    for lane in lanes.iter().filter(|lane| lane.on) {
        for (span, block) in &lane.dimmers {
            let ahead = span.start - t;
            if ahead > 1.0 {
                break;
            }
            if ahead <= 0.0 || block.kind != dimmer::SPARKLE {
                continue;
            }
            let all = block.names_in(lane.members.len());
            let count = (((1.0 - ahead) * 1.1 * all as f64) as usize + 1).min(all);
            for step in [0, 1] {
                kept.draw(block.names(&lane.members, lamps, count), step);
            }
        }
    }
}

impl Dimmer {
    /// How many names the random numbers of the block come from: its lamps,
    /// or its places on the grid.
    fn names_in(&self, members: usize) -> usize {
        self.spread.as_ref().map_or(members, |s| s.names.len())
    }

    /// The first `count` of them: number, name, how many segments.
    fn names<'a>(
        &'a self, members: &'a [i32], lamps: &'a [Lamp], count: usize,
    ) -> Box<dyn Iterator<Item = (u32, &'a str, usize)> + 'a> {
        match &self.spread {
            Some(spread) => {
                Box::new(spread.names[..count].iter().map(|(name, id)| (*id, &name[..], 1)))
            }
            None => Box::new(
                present(&members[..count], lamps)
                    .map(|(_, _, lamp)| (lamp.name_id, &lamp.name[..], lamp.segments)),
            ),
        }
    }
}

/// (block, weight) from the lowest up, as timeline_sampling.active_layers.
/// The blocks are in the order they start.
fn active<T>(blocks: &[(Span, T)], t: f64, into: &mut Vec<(usize, f64)>) {
    into.clear();
    for (number, (span, _)) in blocks.iter().enumerate() {
        if span.start > t {
            break;
        }
        if t < span.end {
            let mut weight = 1f64;
            if span.fade_in > 0.0 && t - span.start < span.fade_in {
                weight = weight.min((t - span.start) / span.fade_in);
            }
            if span.fade_out > 0.0 && span.end - t < span.fade_out {
                weight = weight.min((span.end - t) / span.fade_out);
            }
            let weight = weight.min(1.0).max(0.0);
            if weight >= 1.0 {
                into.clear(); // it hides what is below
            }
            into.push((number, weight));
        }
    }
}

/// The level of each segment of a bar, from the dimmer block for the colour
/// block. It stays from frame to frame while a dimmer block runs.
#[derive(Default)]
pub struct Segments {
    of: Vec<Option<Vec<f64>>>,
    known: Vec<usize>,
    dimmed: Vec<bool>,
}

impl Segments {
    pub fn new(lamps: usize) -> Self {
        Segments {
            of: (0..lamps).map(|_| None).collect(),
            known: Vec::new(),
            dimmed: vec![false; lamps],
        }
    }
    fn keep(&mut self, lamp: usize, levels: Option<Vec<f64>>) {
        if levels.is_some() && self.of[lamp].is_none() {
            self.known.push(lamp);
        }
        self.of[lamp] = levels;
    }
    /// Forget those of lamps without a dimmer block now.
    fn drop_ended(&mut self, lanes: &[Lane], running: &[Active]) {
        self.known.retain(|lamp| self.of[*lamp].is_some());
        self.known.sort_unstable();
        self.known.dedup();
        if self.known.is_empty() {
            return;
        }
        self.dimmed.fill(false);
        for (lane, active) in lanes.iter().zip(running) {
            if !active.dimmer.is_empty() {
                for member in lane.members.iter().filter(|m| **m >= 0) {
                    self.dimmed[*member as usize] = true;
                }
            }
        }
        let (of, dimmed) = (&mut self.of, &self.dimmed);
        self.known.retain(|lamp| {
            if !dimmed[*lamp] {
                of[*lamp] = None;
            }
            dimmed[*lamp]
        });
    }
}

/// The values of several blocks for one lamp, blended.
#[derive(Default)]
struct Mixer {
    first: i32,
    own: Vec<Option<f64>>,
    below: Vec<Option<f64>>,
}

impl Sink for Mixer {
    fn set(&mut self, channel: i32, value: i64) {
        if channel >= 0 {
            self.own[(channel - self.first) as usize] = Some(value.clamp(0, 255) as f64);
        }
    }
}

/// timeline_sampling.blend_channels for one channel
fn blend(below: Option<f64>, own: Option<f64>, w: f64, kind: Blend) -> Option<f64> {
    match (below, own, kind) {
        (None, own, Blend::Scale) => own.map(|own| own * w),
        (None, own, _) => own,
        (Some(below), Some(own), Blend::Snap) => Some(if w >= 0.5 { own } else { below }),
        (Some(below), Some(own), _) => Some(below * (1.0 - w) + own * w),
        (Some(below), None, Blend::Scale) => Some(below * (1.0 - w)),
        (below, None, _) => below.filter(|_| w < 0.5),
    }
}

impl Mixer {
    fn start(&mut self, lamp: &Lamp) {
        self.first = lamp.first as i32;
        for list in [&mut self.own, &mut self.below] {
            list.clear();
            list.resize(lamp.blends.len(), None);
        }
    }
    fn layer(&mut self, lamp: &Lamp, weight: f64) {
        for ((below, own), kind) in self.below.iter_mut().zip(&mut self.own).zip(&lamp.blends) {
            *below = blend(*below, own.take(), weight, *kind);
        }
    }
    fn finish(&self, out: &mut Frame) {
        for (offset, value) in self.below.iter().enumerate() {
            if let Some(value) = value {
                out.set(self.first + offset as i32, (value + 0.5).floor() as i64);
            }
        }
    }
}

#[derive(Default)]
struct Active {
    dimmer: Vec<(usize, f64)>,
    colour: Vec<(usize, f64)>,
    motion: Vec<(usize, f64)>,
    special: Vec<(usize, f64)>,
}

/// Room to work in, kept so that a frame does not ask for memory.
#[derive(Default)]
pub struct Work {
    running: Vec<Active>,
    levels: Vec<Levels>,
    out: Vec<f64>,
    mixer: Mixer,
}

fn write_dimmer(
    lamp: &Lamp, block: &Dimmer, c: &Context, kept: &mut Kept, levels: &mut Levels,
    out: &mut Vec<f64>, sink: &mut impl Sink,
) -> Option<Vec<f64>> {
    let all = dimmer::run(block.kind, block.spread.as_ref(), c, kept, levels, out);
    let mut segments = None;
    let dimmers = &lamp.ch.dimmer;
    match all {
        None if lamp.segmented && lamp.colour_segments => {
            sink.all(dimmers, block.intensity as i64);
            segments = Some(out.clone());
        }
        None => {
            for (i, channel) in dimmers.iter().enumerate() {
                match out.get(i) {
                    Some(level) => sink.set(*channel, (block.intensity * level) as i64),
                    None if !lamp.segmented => sink.set(*channel, block.intensity as i64),
                    None => {}
                }
            }
        }
        Some(level) if lamp.pixelbar && lamp.colour_segments => {
            sink.all(dimmers, block.intensity as i64);
            segments = Some(vec![level; lamp.segments]);
        }
        Some(level) => sink.all(dimmers, (block.intensity * level) as i64),
    }
    for (channel, value) in &lamp.ch.shutter {
        sink.set(*channel, *value);
    }
    segments
}

fn write_colour(lamp: &Lamp, block: &Colour, segments: Option<&Vec<f64>>, sink: &mut impl Sink) {
    let ch = &lamp.ch;
    let mut values = block.values;
    let white = values[3];
    if ch.white.is_empty() && white > 0.0 {
        for value in &mut values[..3] {
            *value = (*value + white).min(255.0);
        }
    }
    let lists = [
        &ch.red, &ch.green, &ch.blue, &ch.white, &ch.amber, &ch.cyan, &ch.magenta, &ch.yellow,
        &ch.uv, &ch.lime,
    ];
    for (list, value) in lists.iter().zip(values) {
        for (i, channel) in list.iter().enumerate() {
            let level = segments.and_then(|s| s.get(i));
            sink.set(*channel, level.map_or(value, |level| value * level) as i64);
        }
    }
    let colourless = ch.red.is_empty() && ch.green.is_empty() && ch.blue.is_empty();
    match block.wheel {
        Some(slot) => sink.all(&ch.wheel, slot),
        None if colourless => sink.all(&ch.wheel, block.nearest as i64),
        None => {}
    }
}

fn write_special(lamp: &Lamp, block: &Special, sink: &mut impl Sink) {
    sink.all(&lamp.ch.gobo, block.gobo);
    sink.all(&lamp.ch.prism, block.prism);
    sink.all(&lamp.ch.focus, block.focus);
    sink.all(&lamp.ch.zoom, block.zoom);
}

/// The lamps of a list that have channels, with their place in it.
fn present<'a>(
    list: &'a [i32], lamps: &'a [Lamp],
) -> impl Iterator<Item = (usize, usize, &'a Lamp)> {
    list.iter()
        .enumerate()
        .filter(|(_, m)| **m >= 0)
        .map(|(place, m)| (place, *m as usize, &lamps[*m as usize]))
}

/// DMXManager.update_dmx: all lanes at a time, one after another into
/// `out`. `references` (one for each lamp) only for the song.
#[allow(clippy::too_many_arguments)]
pub fn update(
    lanes: &mut [Lane], lamps: &[Lamp], t: f64, bpm: f64, kept: &mut Kept,
    segments: &mut Segments, work: &mut Work, out: &mut Frame,
    mut references: Option<&mut [Option<(f64, f64)>]>,
) {
    let Work { running, levels, out: room, mixer } = work;
    running.resize_with(lanes.len().max(running.len()), Active::default);
    for (lane, now) in lanes.iter().zip(running.iter_mut()) {
        // A muted lane has nothing that runs.
        let t = if lane.on { t } else { f64::NEG_INFINITY };
        active(&lane.dimmers, t, &mut now.dimmer);
        active(&lane.colours, t, &mut now.colour);
        active(&lane.motions, t, &mut now.motion);
        active(&lane.specials, t, &mut now.special);
    }
    segments.drop_ended(lanes, running);

    for (lane, now) in lanes.iter_mut().zip(running.iter()) {
        let total = lane.members.len();
        if !now.dimmer.is_empty() {
            levels.resize_with(now.dimmer.len().max(levels.len()), Levels::default);
            levels.iter_mut().for_each(Levels::clear);
            for (block, _) in &now.dimmer {
                let (span, block) = &lane.dimmers[*block];
                if block.kind == dimmer::SPARKLE {
                    kept.draw_ahead(
                        |count| block.names(&lane.members, lamps, count),
                        block.names_in(total),
                        dimmer::sparkle_at(t - span.start, block.speed),
                    );
                }
            }
            for (index, number, lamp) in present(&lane.members, lamps) {
                let context = |span: &Span, block: &Dimmer| Context {
                    time: t - span.start,
                    duration: span.end - span.start,
                    speed: block.speed,
                    bpm,
                    index,
                    total,
                    segments: lamp.segments,
                    segmented: lamp.segmented,
                    start: span.start,
                    down: block.down,
                    out: block.out,
                    global: block.global,
                    phase_per_lamp: block.phase_per_lamp,
                    build: block.build,
                    name_id: lamp.name_id,
                    name_hash: lamp.name_hash,
                };
                if let [(only, 1.0)] = now.dimmer[..] {
                    let (span, block) = &lane.dimmers[only];
                    let c = context(span, block);
                    let own = write_dimmer(lamp, block, &c, kept, &mut levels[0], room, out);
                    segments.keep(number, own);
                    continue;
                }
                // Without a dimmer the segments are the brightness; with one
                // it carries the fade, and both would square it.
                let kind = if lamp.ch.dimmer.is_empty() { Blend::Scale } else { Blend::Lerp };
                let mut folded: Vec<Option<f64>> = Vec::new();
                mixer.start(lamp);
                for ((block, weight), levels) in now.dimmer.iter().zip(levels.iter_mut()) {
                    let (span, block) = &lane.dimmers[*block];
                    let c = context(span, block);
                    let own = write_dimmer(lamp, block, &c, kept, levels, room, mixer)
                        .unwrap_or_default();
                    mixer.layer(lamp, *weight);
                    folded.resize(own.len().max(folded.len()), None);
                    for (i, below) in folded.iter_mut().enumerate() {
                        *below = blend(*below, own.get(i).copied(), *weight, kind);
                    }
                }
                mixer.finish(out);
                let any = folded.iter().any(Option::is_some);
                segments.keep(
                    number,
                    any.then(|| folded.iter().map(|level| level.unwrap_or(0.0)).collect()),
                );
            }
        }
        if !now.colour.is_empty() {
            for (_, number, lamp) in present(&lane.listed, lamps) {
                let own = segments.of[number].as_ref();
                if let [(only, 1.0)] = now.colour[..] {
                    write_colour(lamp, &lane.colours[only].1, own, out);
                    continue;
                }
                mixer.start(lamp);
                for (block, weight) in &now.colour {
                    write_colour(lamp, &lane.colours[*block].1, own, mixer);
                    mixer.layer(lamp, *weight);
                }
                mixer.finish(out);
            }
        }
        if !now.motion.is_empty() {
            for (index, number, lamp) in present(&lane.members, lamps) {
                let mut aim: Option<(f64, f64)> = None;
                let mut reference: Option<(f64, f64)> = None;
                for (layer, (block, w)) in now.motion.iter().enumerate() {
                    let (span, motion) = &mut lane.motions[*block];
                    let (progress, cycles) =
                        motion.phase(t - span.start, span.end - span.start, bpm);
                    let own = motion.aim(lamp, progress, cycles, index, total);
                    let mix = |a: (f64, f64), b: (f64, f64)| {
                        (a.0 * (1.0 - w) + b.0 * w, a.1 * (1.0 - w) + b.1 * w)
                    };
                    aim = Some(aim.map_or(own, |below| mix(below, own)));
                    if references.is_some() {
                        let own = motion.reference(lamp, progress, cycles, index, total);
                        reference = if layer == 0 {
                            own
                        } else {
                            reference.zip(own).map(|(below, own)| mix(below, own))
                        };
                    }
                }
                let (pan, tilt) = aim.unwrap();
                for (value, coarse, fine) in
                    [(pan, &lamp.ch.pan, &lamp.ch.pan_fine), (tilt, &lamp.ch.tilt, &lamp.ch.tilt_fine)]
                {
                    let value = split16(value);
                    out.all(coarse, value >> 8);
                    out.all(fine, value & 0xFF);
                }
                if let Some(references) = references.as_deref_mut() {
                    references[number] = reference;
                }
            }
        }
        if !now.special.is_empty() {
            for (_, _, lamp) in present(&lane.listed, lamps) {
                if let [(only, 1.0)] = now.special[..] {
                    write_special(lamp, &lane.specials[only].1, out);
                    continue;
                }
                mixer.start(lamp);
                for (block, weight) in &now.special {
                    write_special(lamp, &lane.specials[*block].1, mixer);
                    mixer.layer(lamp, *weight);
                }
                mixer.finish(out);
            }
        }
    }
}
