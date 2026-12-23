//! effects/dimmer_effects.py and effects/spread.run_dimmer.

use crate::rng::{first_random, md5_head, Twister};
use std::collections::HashMap;
use std::f64::consts::PI;

/// Python's `%` for floats.
pub fn modulo(a: f64, b: f64) -> f64 {
    let r = a % b;
    if r != 0.0 && (r < 0.0) != (b < 0.0) {
        r + b
    } else {
        r
    }
}

/// The place in this list is the number Python hands over.
pub const NAMES: [&str; 15] = [
    "static", "stroke", "throb", "ping_pong", "chase", "wave", "waterfall", "fill",
    "random_stroke", "sparkle", "pulse", "strobe", "fade", "cascade", "heartbeat",
];
const FILL: u8 = 7;
pub const SPARKLE: u8 = 9;

/// What an effect needs to know, for one lamp.
#[derive(Clone)]
pub struct Context {
    pub time: f64,
    pub duration: f64,
    pub speed: f64,
    pub bpm: f64,
    pub index: usize,
    pub total: usize,
    pub segments: usize,
    pub segmented: bool,
    pub start: f64,
    pub down: bool,
    pub out: bool,
    pub global: bool,
    pub phase_per_lamp: bool,
    pub build: f64,
    /// Stands for the name, the seed of the random effects.
    pub name_id: u32,
    pub name_hash: u32,
}

/// Random numbers that are expensive to make and used for many frames.
#[derive(Default)]
pub struct Kept {
    names: HashMap<String, u32>,
    sparkle: HashMap<(u32, i64), (u32, Vec<f64>)>,
    shuffles: HashMap<(i64, usize), (u32, Vec<usize>)>,
    frame: u32,
}

impl Kept {
    /// The number that stands for a name, also after a change of the rig.
    pub fn name_id(&mut self, name: &str) -> u32 {
        if let Some(id) = self.names.get(name) {
            return *id;
        }
        let id = self.names.len() as u32;
        self.names.insert(name.to_string(), id);
        id
    }

    pub fn next_frame(&mut self) {
        self.frame = self.frame.wrapping_add(1);
        if self.frame % 256 == 0 {
            let now = self.frame;
            self.sparkle.retain(|_, (used, _)| now.wrapping_sub(*used) < 256);
            self.shuffles.retain(|_, (used, _)| now.wrapping_sub(*used) < 256);
        }
    }

    /// Draws the numbers of `sparkle` for a step, for all these lamps (id,
    /// name, segments) together; those already there stay.
    pub fn draw<'a>(&mut self, lamps: impl Iterator<Item = (u32, &'a str, usize)>, step: i64) {
        let mut missing: Vec<(u32, usize, u32)> = Vec::new();
        for (id, name, count) in lamps {
            let (used, levels) = self.sparkle.entry((id, step)).or_default();
            *used = self.frame;
            for segment in levels.len()..count {
                let seed = md5_head(format!("{name}_seg{segment}_{step}").as_bytes());
                missing.push((id, segment, seed));
                levels.push(0.0);
            }
        }
        for some in missing.chunks(8) {
            let seeds = std::array::from_fn(|k| some.get(k).map_or(0, |(_, _, seed)| *seed));
            for ((id, segment, _), random) in some.iter().zip(first_random(&seeds)) {
                self.sparkle.get_mut(&(*id, step)).unwrap().1[*segment] = random * 0.7 + 0.3;
            }
        }
    }

    /// Everything a running `sparkle` needs in this frame, and a part of the
    /// step after that, so that no frame has to draw them all at once.
    pub fn draw_ahead<'a, I>(&mut self, lamps: impl Fn(usize) -> I, count: usize, at: f64)
    where
        I: Iterator<Item = (u32, &'a str, usize)>,
    {
        let step = at as i64;
        self.draw(lamps(count), step);
        self.draw(lamps(count), step + 1);
        let part = (at - step as f64) * 1.25 * count as f64;
        self.draw(lamps((part as usize + 1).min(count)), step + 2);
    }

    fn levels(&self, name_id: u32, step: i64) -> &[f64] {
        &self.sparkle[&(name_id, step)].1
    }

    fn shuffled(&mut self, seed: i64, count: usize) -> &[usize] {
        let frame = self.frame;
        let (used, order) = self
            .shuffles
            .entry((seed, count))
            .or_insert_with(|| (frame, Twister::new(seed).shuffled(count)));
        *used = frame;
        order
    }
}

fn bounce(time: f64, beat: f64, speed: f64, items: usize) -> (f64, bool) {
    let pass = (beat * 2.0) / speed;
    let at = modulo(time, pass * 2.0);
    let last = items as f64 - 1.0;
    if at < pass {
        (at / pass * last, true)
    } else {
        (last * (1.0 - (at - pass) / pass), false)
    }
}

fn tail(distance: f64, length: f64) -> f64 {
    if distance < -0.5 {
        0.0
    } else if distance < 0.5 {
        1.0
    } else if distance <= length {
        (1.0 - distance / (length + 1.0)) * 0.8
    } else {
        0.0
    }
}

/// Which step of `sparkle` runs, and how far it is.
pub fn sparkle_at(time: f64, speed: f64) -> f64 {
    time / (0.2 / speed)
}

/// One effect for one lamp: a level for all of it, or None and a level for
/// each segment in `out`.
fn effect(kind: u8, c: &Context, kept: &mut Kept, out: &mut Vec<f64>) -> Option<f64> {
    let beat = 60.0 / c.bpm;
    let level = match NAMES[kind as usize] {
        "strobe" => {
            let phase = modulo(c.time * (2.0 * c.speed), 1.0);
            return Some(if phase < 0.5 { 1.0 } else { 0.0 });
        }
        "stroke" => {
            let hit = beat / c.speed;
            (-(modulo(c.time, hit) / hit) * 3.0).exp()
        }
        "throb" => {
            let pulse = beat / c.speed;
            0.7 + (1.0 - 0.7) * (-(modulo(c.time, pulse) / pulse) * 4.0).exp()
        }
        "ping_pong" => {
            if c.total <= 1 {
                1.0
            } else {
                let each = beat / c.speed;
                let last = c.total as i64 - 1;
                let steps = last * 2;
                let current = modulo(c.time, each * steps as f64) / each;
                let step = current as i64;
                let within = (current - step as f64) * each;
                let forward = step < last;
                let active = if forward { step } else { steps - step };
                let index = c.index as i64;
                if index == active {
                    0.2 + 0.8 * (-(within / each) * 3.0).exp()
                } else {
                    let before = if forward { active - 1 } else { active + 1 };
                    if index == before && within < each * 0.3 {
                        0.3 * (1.0 - within / (each * 0.3))
                    } else {
                        0.0
                    }
                }
            }
        }
        "chase" => {
            if c.segmented {
                let n = c.segments;
                let (items, offset) =
                    if c.global { (n * c.total, c.index * n) } else { (n, 0) };
                let length = (items / 2).max(1) as f64;
                let (head, forward) = bounce(c.time, beat, c.speed, items);
                for segment in 0..n {
                    let place = (offset + segment) as f64;
                    out.push(tail(if forward { head - place } else { place - head }, length));
                }
                return None;
            }
            let length = (c.total / 2).max(1) as f64;
            let (head, forward) = bounce(c.time, beat, c.speed, c.total);
            let place = c.index as f64;
            return Some(tail(if forward { head - place } else { place - head }, length));
        }
        "wave" => {
            let cycle = beat * 4.0 / c.speed;
            let length = (c.total as f64 / 2.0).max(2.0);
            let place = 2.0 * PI * (c.index as f64 / length - c.time / cycle);
            (place.sin() + 1.0) / 2.0
        }
        "waterfall" => return waterfall(c, beat, out),
        "fill" => {
            let phase = (beat * 2.0) / c.speed;
            let at = modulo(c.time, phase * 2.0);
            if !c.segmented {
                return Some(if at < phase { 1.0 } else { 0.0 });
            }
            let progress = if at < phase { at / phase } else { 1.0 - (at - phase) / phase };
            let centre = (c.segments as f64 - 1.0) / 2.0;
            let reach = progress * centre;
            for segment in 0..c.segments {
                let distance = (segment as f64 - centre).abs();
                out.push(if distance > reach {
                    0.0
                } else if reach > 0.0 && distance > reach - 1.0 {
                    (reach - distance + 0.2).min(1.0)
                } else {
                    1.0
                });
            }
            return None;
        }
        "random_stroke" => {
            if c.total <= 1 {
                1.0
            } else {
                let each = beat / c.speed;
                let cycle = each * c.total as f64;
                let number = (c.time / cycle) as i64;
                let current = modulo(c.time, cycle) / each;
                let step = current as i64;
                let within = (current - step as f64) * each;
                let seed = (c.start * 1000.0) as i64 + number;
                let active = kept.shuffled(seed, c.total)[step as usize % c.total];
                if c.index == active {
                    0.2 + 0.8 * (-(within / each) * 3.0).exp()
                } else {
                    0.0
                }
            }
        }
        "sparkle" => {
            let at = sparkle_at(c.time, c.speed);
            let step = at as i64;
            let t = at - step as f64;
            let smooth = t * t * (3.0 - 2.0 * t);
            // Drawn before (Kept::draw_ahead).
            out.extend_from_slice(&kept.levels(c.name_id, step)[..c.segments]);
            for (level, next) in out.iter_mut().zip(kept.levels(c.name_id, step + 1)) {
                *level += (next - *level) * smooth;
            }
            return None;
        }
        "pulse" => {
            let cycle = beat * 4.0 / c.speed;
            let offset = if c.phase_per_lamp && c.total > 1 {
                c.index as f64 / c.total as f64 * cycle
            } else {
                0.0
            };
            let phase = (c.time + offset) / cycle * 2.0 * PI;
            0.3 + (1.0 - 0.3) * (phase.sin() + 1.0) / 2.0
        }
        "fade" => {
            if c.duration <= 0.0 {
                return Some(1.0);
            }
            let progress = (c.time / c.duration).min(1.0).max(0.0);
            if c.out { 1.0 - progress } else { progress }
        }
        "cascade" => {
            if c.duration <= 0.0 {
                return Some(1.0);
            }
            let progress = c.time / c.duration;
            if progress < c.build {
                progress / c.build
            } else {
                (1.0 - (progress - c.build) / (1.0 - c.build) * 3.0).max(0.0)
            }
        }
        "heartbeat" => {
            let cycle = beat * 4.0 / c.speed;
            let at = modulo(c.time, cycle) / cycle;
            if at < 0.10 {
                0.2 + (1.0 - 0.2) * (at / 0.10)
            } else if at < 0.20 {
                1.0 - (1.0 - 0.6) * ((at - 0.10) / 0.10)
            } else if at < 0.30 {
                0.6 + (0.8 - 0.6) * ((at - 0.20) / 0.10)
            } else if at < 0.50 {
                0.8 - (0.8 - 0.2) * ((at - 0.30) / 0.20)
            } else {
                0.2
            }
        }
        _ => return Some(1.0), // static
    };
    if c.segmented {
        out.resize(c.segments, level);
        None
    } else {
        Some(level)
    }
}

fn waterfall(c: &Context, beat: f64, out: &mut Vec<f64>) -> Option<f64> {
    let step = beat / c.speed;
    let fall = |head: f64, place: f64, count: f64| {
        let behind = if c.down { place - head } else { head - place };
        (-1.5 * (modulo(behind, count) / count)).exp()
    };
    if !c.segmented {
        if c.total <= 1 {
            return Some(1.0);
        }
        let total = c.total as f64;
        let mut head = modulo(c.time / (step * total), 1.0) * total;
        if c.down {
            head = (total - 1.0) - head;
        }
        return Some(fall(head, c.index as f64, total));
    }
    let count = c.segments as f64;
    let base = (c.name_hash % 1000) as f64 / 1000.0;
    let phase = (c.start + c.time) / 30.0 * 2.0 * PI;
    let seed = (c.name_hash % 997) as f64 / 997.0 * 2.0 * PI;
    let offset = base + 0.3 * (phase + seed).sin();
    let mut head = modulo(c.time / (step * count) + offset, 1.0) * count;
    if c.down {
        head = (count - 1.0) - head;
    }
    for segment in 0..c.segments {
        out.push(fall(head, segment as f64, count));
    }
    None
}

/// Where a lane's lamps are on its grid (effects/spread.py), worked out by
/// Python: for each lamp the number of each of its segments.
pub struct Spread {
    pub centre: bool,
    pub count: usize,
    pub places: Vec<Vec<usize>>,
    /// For each number the seed of the random effects.
    pub names: Vec<(String, u32)>,
}

/// The levels of a spread effect, for the lamps of one lane in one frame.
#[derive(Default)]
pub struct Levels(Vec<Option<f64>>);

impl Levels {
    pub fn clear(&mut self) {
        self.0.clear();
    }
}

fn level_at(kind: u8, spread: &Spread, c: &Context, kept: &mut Kept, number: usize) -> f64 {
    let mut out = Vec::new();
    if kind == FILL {
        let (number, count) = if spread.centre {
            (spread.count - 1 + number, 2 * spread.count - 1)
        } else {
            (number, spread.count)
        };
        let own = Context { segmented: true, segments: count + 2, ..c.clone() };
        effect(kind, &own, kept, &mut out);
        return out[number + 1];
    }
    let own = Context {
        index: number,
        total: spread.count,
        segments: 1,
        segmented: false,
        phase_per_lamp: true,
        name_id: spread.names[number].1,
        ..c.clone()
    };
    match effect(kind, &own, kept, &mut out) {
        Some(level) => level,
        None => out[0],
    }
}

/// run_dimmer: a level for the whole lamp, or None and one for each segment.
pub fn run(
    kind: u8,
    spread: Option<&Spread>,
    c: &Context,
    kept: &mut Kept,
    known: &mut Levels,
    out: &mut Vec<f64>,
) -> Option<f64> {
    out.clear();
    let Some(spread) = spread else {
        return effect(kind, c, kept, out);
    };
    // Every lamp of the lane asks for the same places: once is enough.
    known.0.resize(spread.count, None);
    let mut level = |number: usize| {
        *known.0[number].get_or_insert_with(|| level_at(kind, spread, c, kept, number))
    };
    let places = &spread.places[c.index];
    if c.segmented {
        out.extend(places.iter().map(|p| level(*p)));
        return None;
    }
    Some(level(places[0]))
}

