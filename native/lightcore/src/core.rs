//! One frame from the song, the Live tab and the masters:
//! ShowsArtNetController, LiveEngine, LiveBuskLayer and OutputArbiter.

use crate::dimmer::{modulo, Kept};
use crate::lanes::{look_ahead, update, Lane, Segments, Work};
use crate::looks::{self, Plan, Wanted};
use crate::rig::{wheel_slot, Frame, Lamp, Sink};
use crate::tape::Tape;
use std::collections::HashMap;

const RAINBOW_SECONDS: f64 = 6.0;

struct Part {
    start: f64,
    duration: f64,
    bpm: f64,
    before: f64,
    gradual: bool,
}

/// timeline/song_structure.py, get_bpm_at_time
struct Tempo {
    default: f64,
    parts: Vec<Part>,
}

impl Tempo {
    fn at(&self, t: f64) -> f64 {
        let found = self
            .parts
            .iter()
            .find(|p| p.start <= t && t < p.start + p.duration)
            .or_else(|| self.parts.last().filter(|p| t >= p.start + p.duration));
        match found {
            None => self.default,
            Some(p) if !p.gradual => p.bpm,
            Some(p) => {
                let progress = if p.duration > 0.0 {
                    ((t - p.start) / p.duration).max(0.0).min(1.0)
                } else {
                    0.0
                };
                p.before + (p.bpm - p.before) * progress.powf(0.52)
            }
        }
    }
}

/// An effect that runs on the Live tab for one group (LiveEngine._Slot).
struct Slot {
    bpm: f64,
    beats: f64,
    at: f64,
    last: Option<f64>,
    paused: bool,
    /// Lanes that run this many seconds ahead.
    passes: Vec<(f64, Vec<Lane>)>,
    segments: Segments,
}

/// What a group shows from the Live tab.
struct Busk {
    group: usize,
    colour: Option<([f64; 3], Option<[f64; 3]>)>,
    has_colour: bool,
    fx: i64, // 0 none, 1 rainbow
    level: f64,
    flash: bool,
    pattern: bool, // an effect of the Live tab drives its dimmers
    look: Option<usize>,
}

struct Live {
    bpm: f64,
    strobe: Option<f64>,
    grandmaster: i64,
    dbo: bool,
    blackout: bool,
    lit: Vec<u8>,
    paused_looks: Vec<bool>,
    busks: Vec<Busk>,
    open: Vec<usize>,
    aims: Vec<(usize, u8)>,
}

pub struct Core {
    lamps: Vec<Lamp>,
    groups: Vec<Vec<i32>>,
    /// Number of each universe on the wire, -1: not sent.
    pub wires: Vec<i32>,
    idle: Frame,
    floor: Vec<u8>,
    htp: Vec<u8>,
    masters: Vec<u8>,
    tempo: Tempo,
    lanes: Vec<Lane>,
    segments: Segments,
    slots: HashMap<i64, Slot>,
    order: Vec<i64>,
    live: Live,
    plans: HashMap<usize, Plan>,
    look_beats: [Option<f64>; looks::NAMES.len()],
    looks_at: Option<f64>,
    kept: Kept,
    work: Work,
    play: Frame,
    busk: Frame,
    references: Vec<Option<(f64, f64)>>,
    pub node: Vec<u8>,
    pub viewer: Vec<u8>,
}

impl Core {
    pub fn new(t: &mut Tape) -> Core {
        let wires = t.ints();
        let channels = wires.len() * 512;
        let mut kept = Kept::default();
        let mut lamps = t.list(Lamp::read);
        for lamp in &mut lamps {
            lamp.name_id = kept.name_id(&lamp.name);
        }
        let groups = t.list(|t| t.ints());
        let mut floor = vec![0; channels];
        for (channel, value) in t.list(|t| (t.u(), t.i() as u8)) {
            floor[channel] = value;
        }
        let marked = |t: &mut Tape| {
            let mut mask = vec![0u8; channels];
            for channel in t.ints() {
                mask[channel as usize] = 1;
            }
            mask
        };
        let (htp, masters) = (marked(t), marked(t));
        // DMXManager._set_safe_idle_state
        let mut idle = Frame::new(channels);
        for lamp in &lamps {
            for (channel, value) in &lamp.ch.shutter {
                idle.set(*channel, *value);
            }
            idle.all(&lamp.ch.wheel, 0);
            for list in [&lamp.ch.pan, &lamp.ch.tilt, &lamp.ch.pan_fine, &lamp.ch.tilt_fine] {
                idle.all(list, 127);
            }
        }
        let count = lamps.len();
        Core {
            lamps,
            groups,
            wires,
            idle,
            floor,
            htp,
            masters,
            tempo: Tempo { default: 120.0, parts: Vec::new() },
            lanes: Vec::new(),
            segments: Segments::new(count),
            slots: HashMap::new(),
            order: Vec::new(),
            live: Live {
                bpm: 120.0,
                strobe: None,
                grandmaster: 100,
                dbo: false,
                blackout: false,
                lit: vec![0; channels],
                paused_looks: vec![false; looks::NAMES.len()],
                busks: Vec::new(),
                open: Vec::new(),
                aims: Vec::new(),
            },
            plans: HashMap::new(),
            look_beats: [None; looks::NAMES.len()],
            looks_at: None,
            kept,
            work: Work::default(),
            play: Frame::new(channels),
            busk: Frame::new(channels),
            references: vec![None; count],
            node: vec![0; channels],
            viewer: vec![0; channels],
        }
    }

    pub fn set_song(&mut self, t: &mut Tape) {
        self.tempo = Tempo {
            default: t.f(),
            parts: t.list(|t| Part {
                start: t.f(),
                duration: t.f(),
                bpm: t.f(),
                before: t.f(),
                gradual: t.b(),
            }),
        };
        let mut lanes = t.list(|t| Lane::read(t, &self.lamps));
        for lane in &mut lanes {
            lane.name_seeds(&mut self.kept);
            lane.build_tracks(&self.lamps, |at| self.tempo.at(at));
        }
        self.lanes = lanes;
    }

    pub fn set_lane(&mut self, number: usize, t: &mut Tape) {
        let mut lane = Lane::read(t, &self.lamps);
        lane.name_seeds(&mut self.kept);
        lane.build_tracks(&self.lamps, |at| self.tempo.at(at));
        self.lanes[number] = lane;
    }

    pub fn set_audible(&mut self, t: &mut Tape) {
        for lane in &mut self.lanes {
            lane.on = t.b();
        }
    }

    // -- the Live tab ------------------------------------------------------

    pub fn stage(&mut self, id: i64, donor: i64, t: &mut Tape) {
        let (bpm, beats) = (t.f(), t.f());
        let mut passes = t.list(|t| (t.f(), t.list(|t| Lane::read(t, &self.lamps))));
        for lane in passes.iter_mut().flat_map(|(_, lanes)| lanes) {
            lane.name_seeds(&mut self.kept);
        }
        let mut slot = Slot {
            bpm,
            beats,
            at: 0.0,
            last: None,
            paused: false,
            passes,
            segments: Segments::new(self.lamps.len()),
        };
        if let Some(donor) = self.slots.get(&donor) {
            slot.at = modulo(donor.at, beats);
            slot.last = donor.last.filter(|_| !donor.paused);
        }
        self.slots.insert(id, slot);
    }

    pub fn kill(&mut self, id: i64) {
        self.slots.remove(&id);
    }

    pub fn pause(&mut self, id: i64, paused: bool) {
        if let Some(slot) = self.slots.get_mut(&id) {
            if slot.paused && !paused {
                slot.last = None;
            }
            slot.paused = paused;
        }
    }

    pub fn set_plan(&mut self, group: usize, t: &mut Tape) {
        self.plans.insert(group, Plan::read(t));
    }

    pub fn set_live(&mut self, t: &mut Tape) {
        self.order = t.list(|t| t.i());
        let rgb = |t: &mut Tape| t.array::<3>();
        self.live = Live {
            bpm: t.f(),
            strobe: t.b().then(|| t.f()),
            grandmaster: t.i(),
            dbo: t.b(),
            blackout: t.b(),
            lit: {
                let mut lit = vec![0; self.masters.len()];
                for channel in t.ints() {
                    lit[channel as usize] = 1;
                }
                lit
            },
            paused_looks: (0..looks::NAMES.len()).map(|_| t.b()).collect(),
            busks: t.list(|t| Busk {
                group: t.u(),
                has_colour: t.b(),
                colour: t.b().then(|| (rgb(t), t.b().then(|| rgb(t)))),
                fx: t.i(),
                level: t.f(),
                flash: t.b(),
                pattern: t.b(),
                look: usize::try_from(t.i()).ok(),
            }),
            open: t.list(|t| t.u()),
            aims: t.list(|t| (t.u(), t.i() as u8)),
        };
    }

    /// The clocks of another core, for one that takes its place after a
    /// change of the rig: effects and looks go on where they are.
    pub fn take_clocks(&mut self, other: &Core) {
        self.look_beats = other.look_beats;
        self.looks_at = other.looks_at;
        for (id, slot) in &mut self.slots {
            if let Some(old) = other.slots.get(id) {
                slot.at = modulo(old.at, slot.beats);
                slot.last = old.last;
            }
        }
    }

    fn run_slots(&mut self, now: f64) {
        for id in &self.order {
            let Some(slot) = self.slots.get_mut(id) else { continue };
            if !slot.paused {
                if let Some(last) = slot.last {
                    let beats = (now - last).max(0.0) * self.live.bpm / 60.0;
                    slot.at = modulo(slot.at + beats, slot.beats);
                }
                slot.last = Some(now);
            }
            let (t, whole) = (slot.at * 60.0 / slot.bpm, slot.beats * 60.0 / slot.bpm);
            for (ahead, lanes) in &mut slot.passes {
                let t = modulo(t + *ahead, whole);
                update(
                    lanes, &self.lamps, t, slot.bpm, &mut self.kept, &mut slot.segments,
                    &mut self.work, &mut self.busk, None,
                );
            }
        }
    }

    fn run_looks(&mut self, now: f64) {
        let beats = (now - self.looks_at.unwrap_or(now)).max(0.0) * self.live.bpm / 60.0;
        self.looks_at = Some(now);
        for (look, at) in self.look_beats.iter_mut().enumerate() {
            let shown = self.live.busks.iter().any(|b| b.look == Some(look));
            let step = if self.live.paused_looks[look] { 0.0 } else { beats };
            *at = shown.then(|| at.map_or(0.0, |at| at + step));
        }
    }

    /// LiveBuskLayer.render, over what the slots wrote.
    fn run_busk(&mut self, now: f64) {
        let (live, out) = (&self.live, &mut self.busk);
        let open = live.strobe.is_none_or(|hertz| modulo(now * hertz, 1.0) < 0.5);
        for busk in &live.busks {
            let level = if open { busk.level } else { 0.0 };
            let yields = busk.pattern && !busk.flash;
            if let (Some(look), Some(plan)) = (busk.look, self.plans.get(&busk.group)) {
                let (first, second) = busk.colour.unwrap_or(([255.0; 3], None));
                let wanted = Wanted {
                    look,
                    beat: self.look_beats[look].unwrap_or(0.0),
                    first,
                    second,
                    level,
                    full: busk.flash,
                    keep_dimmer: yields,
                    hue_from: (busk.fx != 0).then_some(now / RAINBOW_SECONDS),
                };
                looks::write(plan, &wanted, out);
                continue;
            }
            let members = &self.groups[busk.group];
            for (index, member) in members.iter().enumerate() {
                if *member < 0 {
                    continue;
                }
                let lamp = &self.lamps[*member as usize];
                let ch = &lamp.ch;
                let colour = match (&busk.colour, busk.fx) {
                    (_, 1) => Some(rainbow(now, index, members.len())),
                    (Some((first, second)), 0) if busk.has_colour => {
                        Some(second.filter(|_| index % 2 == 1).unwrap_or(*first))
                    }
                    _ if ch.dimmer.is_empty() => Some([255.0; 3]),
                    _ => None,
                };
                let byte = |v: f64| v.round_ties_even() as i64;
                let mut scale = level;
                if !ch.dimmer.is_empty() {
                    if !yields {
                        out.all(&ch.dimmer, byte(255.0 * level));
                    }
                    scale = 1.0;
                }
                if let Some(c) = colour {
                    for (i, (list, inverse)) in
                        [(&ch.red, &ch.cyan), (&ch.green, &ch.magenta), (&ch.blue, &ch.yellow)]
                            .into_iter()
                            .enumerate()
                    {
                        out.all(list, byte(c[i] * scale));
                        out.all(inverse, byte((255.0 - c[i]) * scale));
                    }
                    let white = if c == [255.0; 3] { 255.0 } else { 0.0 };
                    out.all(&ch.white, byte(white * scale));
                    for list in [&ch.amber, &ch.uv, &ch.lime] {
                        out.all(list, 0);
                    }
                    if ch.red.is_empty() && ch.green.is_empty() && ch.blue.is_empty() {
                        out.all(&ch.wheel, wheel_slot(c) as i64);
                    }
                }
                for (channel, value) in &ch.shutter {
                    out.set(*channel, *value);
                }
            }
        }
        for group in &live.open {
            for member in self.groups[*group].iter().filter(|m| **m >= 0) {
                for (channel, value) in &self.lamps[*member as usize].ch.shutter {
                    out.set(*channel, *value);
                }
            }
        }
        for (channel, value) in &live.aims {
            out.put(*channel, *value);
        }
    }

    // -- the frame ---------------------------------------------------------

    /// Fills `node` (what the lamps get) and `viewer` (what the 3D view
    /// gets). `position` in the song, None while it stands still.
    pub fn frame(&mut self, position: Option<f64>, now: f64) {
        self.kept.next_frame();
        if let Some(t) = position {
            self.play.copy_from(&self.idle);
            self.references.fill(None);
            update(
                &mut self.lanes, &self.lamps, t, self.tempo.at(t), &mut self.kept,
                &mut self.segments, &mut self.work, &mut self.play,
                Some(&mut self.references),
            );
            look_ahead(&self.lanes, &self.lamps, t, &mut self.kept);
        }
        self.busk.clear();
        self.run_slots(now);
        self.run_looks(now);
        self.run_busk(now);
        self.merge(position.is_some());

        self.node.copy_from_slice(&self.viewer);
        for (lamp, reference) in self.lamps.iter().zip(&self.references) {
            if !lamp.moves() || !(lamp.convert || lamp.invert_pan || lamp.invert_tilt) {
                continue;
            }
            // Only while the song has the pan (merge_pan_references).
            let pan = lamp.ch.pan[0];
            let song = position.is_some() && pan >= 0 && self.busk.mask[pan as usize] == 0;
            lamp.to_wire(&mut self.node, reference.filter(|_| song));
        }
    }

    /// OutputArbiter's compose
    fn merge(&mut self, playing: bool) {
        let out = &mut self.viewer[..];
        let count = out.len();
        out.copy_from_slice(if playing { &self.play.values } else { &self.floor });
        let (live, mask) = (&self.busk.values[..count], &self.busk.mask[..count]);
        let (below, htp) = (&self.play.mask[..count], &self.htp[..count]);
        for i in 0..count {
            let highest = playing && htp[i] & below[i] != 0;
            let value = if highest { live[i].max(out[i]) } else { live[i] };
            out[i] = if mask[i] != 0 { value } else { out[i] };
        }
        let masters = &self.masters[..count];
        let (dbo, blackout) = (self.live.dbo, self.live.blackout);
        if dbo || blackout {
            let lit = &self.live.lit[..count];
            for i in 0..count {
                if masters[i] != 0 && (dbo || lit[i] == 0) {
                    out[i] = 0;
                }
            }
        }
        let grand = self.live.grandmaster.clamp(0, 100) as u32;
        if grand < 100 && !dbo {
            for i in 0..count {
                let scaled = (out[i] as u32 * grand / 100) as u8;
                out[i] = if masters[i] != 0 { scaled } else { out[i] };
            }
        }
    }
}

/// live_layer._rainbow_rgb: a full colour that turns with the time.
fn rainbow(now: f64, index: usize, total: usize) -> [f64; 3] {
    let hue = modulo(now / RAINBOW_SECONDS + index as f64 / total as f64, 1.0);
    // colorsys.hsv_to_rgb(hue, 1, 1)
    let sixth = (hue * 6.0) as i64;
    let f = hue * 6.0 - sixth as f64;
    let (q, t) = (1.0 - f, 1.0 - (1.0 - f));
    let c = match sixth.rem_euclid(6) {
        0 => [1.0, t, 0.0],
        1 => [q, 1.0, 0.0],
        2 => [0.0, 1.0, t],
        3 => [0.0, q, 1.0],
        4 => [t, 0.0, 1.0],
        _ => [1.0, 0.0, q],
    };
    c.map(|part| (part * 255.0f64).round_ties_even())
}
