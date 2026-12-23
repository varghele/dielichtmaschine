//! effects/movement_effects.py, DMXManager._movement_target_at and
//! utils/pan_track.py.

use crate::dimmer::modulo;
use crate::rig::Lamp;
use std::f64::consts::PI;

/// The place in this list is the number Python hands over.
pub const NAMES: [&str; 11] = [
    "static", "circle", "diamond", "square", "triangle", "figure_8", "lissajous", "random",
    "bounce", "linear_sweep", "fan",
];

pub enum Target {
    Manual,
    Point([f64; 3]),
    /// Middle and the two directions of a plane on the stage.
    Plane([f64; 3], [f64; 3], [f64; 3]),
}

pub struct Motion {
    pub shape: u8,
    pub speed: f64,
    pub centre: (f64, f64),
    pub pan_limits: (f64, f64),
    pub tilt_limits: (f64, f64),
    pub amplitude: (f64, f64),
    pub ratio: (f64, f64),
    pub phase: Option<f64>,
    pub target: Target,
    /// Where each lamp of the lane has its middle, and its pan track with
    /// the part of a cycle it was made for.
    pub centres: Vec<(f64, f64)>,
    pub tracks: Vec<Option<(f64, Track)>>,
}

/// A place in a figure.
struct At {
    t: f64,
    progress: f64,
    cycles: f64,
    index: f64,
    total: usize,
    phase: Option<f64>,
}

impl At {
    fn corner(&self, corners: i64) -> (usize, f64) {
        let n = corners as f64;
        let phase = self.progress * n * self.cycles + self.offset(n);
        let whole = phase as i64;
        (whole.rem_euclid(corners) as usize, phase - whole as f64)
    }
    fn offset(&self, n: f64) -> f64 {
        self.phase.map_or(0.0, |degrees| self.index * degrees / 360.0 * n)
    }
}

fn polygon(at: &At, corners: &[(f64, f64)]) -> (f64, f64) {
    let (corner, part) = at.corner(corners.len() as i64);
    let (a, b) = (corners[corner], corners[(corner + 1) % corners.len()]);
    (a.0 + part * (b.0 - a.0), a.1 + part * (b.1 - a.1))
}

fn shape(kind: u8, at: &At, c: (f64, f64), a: (f64, f64), ratio: (f64, f64)) -> (f64, f64) {
    let t = at.t;
    match NAMES[kind as usize] {
        "circle" => (c.0 + a.0 * t.cos(), c.1 + a.1 * t.sin()),
        "diamond" => polygon(at, &[
            (c.0, c.1 - a.1), (c.0 + a.0, c.1), (c.0, c.1 + a.1), (c.0 - a.0, c.1),
        ]),
        "square" => polygon(at, &[
            (c.0 - a.0, c.1 - a.1), (c.0 + a.0, c.1 - a.1),
            (c.0 + a.0, c.1 + a.1), (c.0 - a.0, c.1 + a.1),
        ]),
        "triangle" => polygon(at, &[
            (c.0, c.1 - a.1),
            (c.0 + a.0 * 0.866, c.1 + a.1 * 0.5),
            (c.0 - a.0 * 0.866, c.1 + a.1 * 0.5),
        ]),
        "figure_8" => (c.0 + a.0 * t.sin(), c.1 + a.1 * (2.0 * t).sin()),
        "lissajous" => (c.0 + a.0 * (ratio.0 * t).sin(), c.1 + a.1 * (ratio.1 * t).sin()),
        "random" => (
            c.0 + a.0 * (0.5 * (3.0 * t).sin() + 0.3 * (7.0 * t).sin() + 0.2 * (11.0 * t).sin()),
            c.1 + a.1 * (0.5 * (5.0 * t).sin() + 0.3 * (11.0 * t).sin() + 0.2 * (13.0 * t).sin()),
        ),
        "bounce" => {
            let b = at.progress * 4.0 * at.cycles + at.offset(4.0);
            let pan = (modulo(b, 2.0) - 1.0).abs();
            let tilt = (modulo(b + 0.5, 2.0) - 1.0).abs();
            (c.0 - a.0 + 2.0 * a.0 * pan, c.1 - a.1 + 2.0 * a.1 * tilt)
        }
        "linear_sweep" => {
            let s = at.progress * 2.0 * at.cycles + at.offset(2.0);
            (c.0 - a.0 + 2.0 * a.0 * (modulo(s, 2.0) - 1.0).abs(), c.1)
        }
        "fan" => {
            let spread = (t.sin() + 1.0) / 2.0;
            let place = if at.total > 1 {
                2.0 * at.index / (at.total as f64 - 1.0) - 1.0
            } else {
                0.0
            };
            (c.0 + a.0 * place * spread, c.1 + a.1 * place * spread * 0.3)
        }
        _ => c,
    }
}

impl Motion {
    /// The middle of the figure for each lamp; -1 is one without a map.
    pub fn prepare(&mut self, lamps: &[Lamp], members: &[i32]) {
        self.centres = members
            .iter()
            .map(|m| match self.target {
                Target::Point(point) if *m >= 0 => lamps[*m as usize].aim(point),
                _ => self.centre,
            })
            .collect();
        self.tracks = members.iter().map(|_| None).collect();
    }

    /// (progress, cycles) of a block this many seconds in.
    pub fn phase(&self, time: f64, duration: f64, bpm: f64) -> (f64, f64) {
        if duration <= 0.0 {
            return (0.0, 0.0);
        }
        let bar = 60.0 / bpm * 4.0;
        (time / duration, if bar > 0.0 { duration / bar * self.speed * 0.25 } else { 0.0 })
    }

    /// Pan and tilt in DMX steps (_movement_target_at).
    pub fn aim(
        &self, lamp: &Lamp, progress: f64, cycles: f64, index: usize, total: usize,
    ) -> (f64, f64) {
        let mut t = 2.0 * PI * cycles * progress;
        let phase = self.phase.filter(|_| total > 1);
        if let Some(degrees) = phase {
            t += index as f64 * (degrees * PI / 180.0);
        }
        let at = At { t, progress, cycles, index: index as f64, total, phase };
        let (pan, tilt) = if let Target::Plane(middle, u, v) = &self.target {
            let (a, b) = shape(self.shape, &at, (127.5, 127.5), (50.0, 50.0), self.ratio);
            let (a, b) = ((a - 127.5) / 50.0, (b - 127.5) / 50.0);
            let metres = self.amplitude.0 / 20.0;
            lamp.aim(std::array::from_fn(|i| {
                middle[i] + a * metres * u[i] + b * metres * v[i]
            }))
        } else {
            shape(self.shape, &at, self.centres[index], self.amplitude, self.ratio)
        };
        (
            pan.min(self.pan_limits.1).max(self.pan_limits.0),
            tilt.min(self.tilt_limits.1).max(self.tilt_limits.0),
        )
    }

    /// Where the yoke should be, so that it does not turn round in the
    /// middle of a figure. None where the lamp has no choice.
    pub fn reference(
        &mut self, lamp: &Lamp, progress: f64, cycles: f64, index: usize, total: usize,
    ) -> Option<(f64, f64)> {
        let half = lamp.pan_range / 2.0;
        if !lamp.moves() || half < 180.0 || !lamp.convert {
            return None;
        }
        let part = if cycles >= 1.0 {
            // Whole cycles are all alike; 2.0 keeps it apart from parts.
            2.0 + (modulo(cycles, 1.0) * 1e9).round_ties_even() / 1e9
        } else {
            cycles
        };
        if !matches!(&self.tracks[index], Some((made_for, _)) if *made_for == part) {
            let samples = if self.shape == 0 { 1 } else { SAMPLES };
            let track = Track::build(
                |x| {
                    let (pan, tilt) = self.aim(lamp, x, 1.0, index, total);
                    lamp.wire_pose(pan, tilt)
                },
                cycles, half, samples,
            );
            self.tracks[index] = Some((part, track));
        }
        let position = if cycles.is_finite() { progress * cycles } else { 0.0 };
        self.tracks[index].as_ref().map(|(_, track)| track.at(position))
    }
}

const SAMPLES: usize = 32;
const STEP_DEGREES: f64 = 30.0;
const DEPTH: usize = 6;
const FREE_JUMP: f64 = 90.0;
const FLIP_TILT: f64 = 90.0;
const MAX_FREE: usize = 7;

fn wrap(delta: f64) -> f64 {
    modulo(delta + 180.0, 360.0) - 180.0
}

/// round(value, 6), good enough to compare with.
fn round6(value: f64) -> f64 {
    (value * 1e6).round_ties_even()
}

/// Whether so many half turns are an odd number of them.
fn odd(turned: f64) -> bool {
    ((turned / 180.0).round_ties_even() as i64).rem_euclid(2) == 1
}

/// How many of the sorted numbers are not above `x` (bisect_right).
fn up_to<T: PartialOrd>(sorted: &[T], x: T) -> usize {
    sorted.partition_point(|v| *v <= x)
}

/// The pose of the yoke over one cycle of a figure (utils/pan_track.py
/// explains it).
pub struct Track {
    x: Vec<f64>,
    pan: Vec<f64>,
    tilt: Vec<f64>,
    cyclic: bool,
}

type Sample = (f64, (f64, f64));

fn refine(
    pose: &impl Fn(f64) -> (f64, f64), a: Sample, b: Sample, depth: usize, out: &mut Vec<Sample>,
) {
    if wrap(b.1 .0 - a.1 .0).abs() <= STEP_DEGREES || depth >= DEPTH {
        out.push(b);
        return;
    }
    let x = (a.0 + b.0) / 2.0;
    let middle = (x, pose(x));
    refine(pose, a, middle, depth + 1, out);
    refine(pose, middle, b, depth + 1, out);
}

impl Track {
    pub fn build(
        pose: impl Fn(f64) -> (f64, f64), cycles: f64, half_range: f64, samples: usize,
    ) -> Track {
        let cyclic = cycles >= 1.0;
        let span = if cyclic { 1.0 } else { cycles.max(0.0) };
        let mut points = vec![(0.0, pose(0.0))];
        if samples > 1 && span > 0.0 {
            let mut before = points[0];
            for i in 1..=samples {
                let x = span * i as f64 / samples as f64;
                let now = (x, pose(x));
                refine(&pose, before, now, 0, &mut points);
                before = now;
            }
        }
        let count = points.len();
        let x: Vec<f64> = points.iter().map(|p| p.0).collect();
        let tilts: Vec<f64> = points.iter().map(|p| p.1 .1).collect();
        let steps: Vec<f64> =
            points.windows(2).map(|w| wrap(w[1].1 .0 - w[0].1 .0)).collect();
        let free: Vec<usize> = (0..steps.len())
            .filter(|i| steps[*i].abs() > FREE_JUMP)
            .take(MAX_FREE)
            .collect();
        let mut base = vec![points[0].1 .0];
        for step in &steps {
            base.push(base[base.len() - 1] + step);
        }
        let mut cuts = vec![0];
        cuts.extend(free.iter().map(|i| i + 1));
        let ends: Vec<usize> = cuts[1..].iter().copied().chain([count]).collect();
        let parts: Vec<(usize, usize)> = cuts.iter().copied().zip(ends).collect();
        let extremes: Vec<(f64, f64)> = parts
            .iter()
            .map(|(a, b)| {
                base[*a..*b].iter().fold((f64::INFINITY, f64::NEG_INFINITY), |(lo, hi), v| {
                    (lo.min(*v), hi.max(*v))
                })
            })
            .collect();
        let weight = |i: usize| {
            if count > 1 {
                (x[(i + 1).min(count - 1)] - x[i.saturating_sub(1)]) / 2.0
            } else {
                1.0
            }
        };
        let weights: Vec<f64> =
            parts.iter().map(|(a, b)| (*a..*b).map(weight).sum()).collect();
        // For each free jump: how far the rest is turned, a half turn kept.
        let options: Vec<Vec<(f64, bool)>> = free
            .iter()
            .map(|i| {
                let turn = if steps[*i] > 0.0 { -360.0 } else { 360.0 };
                let mut o = vec![(0.0, true), (turn, true)];
                if tilts[*i].abs() + tilts[*i + 1].abs() <= FLIP_TILT {
                    o.push((turn / 2.0, false));
                }
                o
            })
            .collect();
        let end_x = if cyclic { modulo(cycles, 1.0) } else { x[count - 1] };
        let end = up_to(&x, end_x).saturating_sub(1).min(count - 1);
        let end_part = up_to(&cuts, end) - 1;

        let mut choice = vec![0usize; options.len()];
        let mut offsets = vec![0.0; parts.len()];
        let mut best: Option<([f64; 9], Vec<f64>, f64)> = None;
        loop {
            let mut halves = 0.0;
            for (i, (option, c)) in options.iter().zip(&choice).enumerate() {
                offsets[i + 1] = offsets[i] + option[*c].0;
                halves += option[*c].1 as u8 as f64;
            }
            let (mut lo, mut hi) = (f64::INFINITY, f64::NEG_INFINITY);
            for ((a, b), offset) in extremes.iter().zip(&offsets) {
                lo = lo.min(a + offset);
                hi = hi.max(b + offset);
            }
            let middle = (lo + hi) / 2.0;
            let last = offsets[offsets.len() - 1];
            let turns = if cyclic {
                ((base[count - 1] + last - base[0]) / 180.0).round_ties_even().abs()
            } else {
                0.0
            };
            for k in -4..=4 {
                let shift = 180.0 * k as f64;
                let outside = (-half_range - (lo + shift)).max(0.0)
                    + (hi + shift - half_range).max(0.0);
                let flipped: f64 = weights
                    .iter()
                    .zip(&offsets)
                    .filter(|(_, offset)| odd(**offset + shift))
                    .map(|(w, _)| w)
                    .sum();
                let (mut beyond, mut other, mut centring) = (0.0, 0.0, 0.0);
                if flipped > 0.0 {
                    for (pan, offset) in
                        [(base[0], offsets[0]), (base[end], offsets[end_part])]
                    {
                        let far = (pan + offset + shift).abs() > 180.0;
                        beyond += far as u8 as f64;
                        other += (far || odd(offset + shift)) as u8 as f64;
                    }
                    centring = round6((middle + shift).abs());
                }
                let key = [
                    turns, round6(outside), halves, beyond, other, centring,
                    round6(flipped), round6(hi - lo), round6((middle + shift).abs()),
                ];
                if best.as_ref().is_none_or(|(known, _, _)| key < *known) {
                    best = Some((key, offsets.clone(), shift));
                }
            }
            // The next choice, the last jump first.
            let Some(i) = (0..choice.len()).rev().find(|i| choice[*i] + 1 < options[*i].len())
            else {
                break;
            };
            choice[i] += 1;
            choice[i + 1..].fill(0);
        }
        let (_, offsets, shift) = best.unwrap();
        let (mut pan, mut tilt) = (base, tilts);
        for ((a, b), offset) in parts.iter().zip(&offsets) {
            let sign = if odd(offset + shift) { -1.0 } else { 1.0 };
            for i in *a..*b {
                pan[i] = pan[i] + offset + shift;
                tilt[i] *= sign;
            }
        }
        Track { x, pan, tilt, cyclic }
    }

    pub fn at(&self, position: f64) -> (f64, f64) {
        let count = self.x.len();
        if count == 1 {
            return (self.pan[0], self.tilt[0]);
        }
        let x = if self.cyclic {
            modulo(position, 1.0)
        } else {
            position.max(0.0).min(self.x[count - 1])
        };
        let i = up_to(&self.x, x).saturating_sub(1).min(count - 2);
        let (a, b) = (self.x[i], self.x[i + 1]);
        let part = if b > a { (x - a) / (b - a) } else { 0.0 };
        let mix = |v: &[f64]| v[i] + part * (v[i + 1] - v[i]);
        (mix(&self.pan), mix(&self.tilt))
    }
}
