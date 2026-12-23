//! The lamps, the DMX buffers, and aiming: utils/orientation.py,
//! utils/yoke.py and the channel maps of utils/artnet/dmx_manager.py.
//! A channel is one number over all universes: universe * 512 + channel,
//! or -1 where it lies outside.

use crate::rng::md5_head;
use crate::tape::Tape;

#[derive(Clone, Copy, PartialEq)]
pub enum Blend {
    Scale,
    Lerp,
    Snap,
}

/// The channels of a lamp, in the order Python hands them over.
#[derive(Default)]
pub struct Channels {
    pub dimmer: Vec<i32>,
    pub red: Vec<i32>,
    pub green: Vec<i32>,
    pub blue: Vec<i32>,
    pub white: Vec<i32>,
    pub amber: Vec<i32>,
    pub cyan: Vec<i32>,
    pub magenta: Vec<i32>,
    pub yellow: Vec<i32>,
    pub uv: Vec<i32>,
    pub lime: Vec<i32>,
    pub pan: Vec<i32>,
    pub tilt: Vec<i32>,
    pub pan_fine: Vec<i32>,
    pub tilt_fine: Vec<i32>,
    pub wheel: Vec<i32>,
    pub gobo: Vec<i32>,
    pub prism: Vec<i32>,
    pub focus: Vec<i32>,
    pub zoom: Vec<i32>,
    pub shutter: Vec<(i32, i64)>,
}

pub struct Lamp {
    pub name: String,
    pub name_hash: u32,
    pub name_id: u32,
    pub pixelbar: bool,
    pub segmented: bool,
    pub colour_segments: bool,
    pub segments: usize,
    pub pan_range: f64,
    pub tilt_range: f64,
    place: [f64; 3],
    turn: [f64; 9],
    pub convert: bool,
    pub flipped: bool,
    pub invert_pan: bool,
    pub invert_tilt: bool,
    pub ch: Channels,
    /// First channel of the blend table, and the table.
    pub first: usize,
    pub blends: Vec<Blend>,
}

impl Lamp {
    pub fn read(t: &mut Tape) -> Self {
        let name = t.text();
        let kind = t.i(); // 1 a bar with colours, 2 a sunstrip
        let (pan_range, tilt_range) = (t.f(), t.f());
        let (place, turn) = (t.array(), t.array());
        let (convert, flipped) = (t.b(), t.b());
        let (invert_pan, invert_tilt) = (t.b(), t.b());
        let mut ch = Channels::default();
        for list in [
            &mut ch.dimmer, &mut ch.red, &mut ch.green, &mut ch.blue, &mut ch.white,
            &mut ch.amber, &mut ch.cyan, &mut ch.magenta, &mut ch.yellow, &mut ch.uv,
            &mut ch.lime, &mut ch.pan, &mut ch.tilt, &mut ch.pan_fine, &mut ch.tilt_fine,
            &mut ch.wheel, &mut ch.gobo, &mut ch.prism, &mut ch.focus, &mut ch.zoom,
        ] {
            *list = t.ints();
        }
        ch.shutter = t.list(|t| (t.i() as i32, t.i()));
        let mut table = t.list(|t| (t.i(), t.i()));
        table.retain(|(channel, _)| *channel >= 0);
        let table: Vec<(usize, i64)> = table.iter().map(|(c, k)| (*c as usize, *k)).collect();
        let used = || {
            table.iter().map(|(c, _)| *c)
                .chain(ch.shutter.iter().filter(|(c, _)| *c >= 0).map(|(c, _)| *c as usize))
        };
        let first = used().min().unwrap_or(0);
        let mut blends = vec![Blend::Snap; used().max().map_or(0, |last| last - first + 1)];
        for (channel, class) in &table {
            blends[channel - first] = match class {
                0 => Blend::Scale,
                1 => Blend::Lerp,
                _ => Blend::Snap,
            };
        }
        let colour_segments = !(ch.red.is_empty() && ch.white.is_empty());
        let segmented = kind != 0 && (colour_segments || ch.dimmer.len() > 1);
        let segments = if segmented && colour_segments {
            [&ch.red, &ch.green, &ch.blue, &ch.white].iter().map(|c| c.len()).max().unwrap()
        } else {
            ch.dimmer.len()
        };
        Lamp {
            name_hash: md5_head(name.as_bytes()),
            name,
            name_id: 0,
            pixelbar: kind == 1,
            segmented,
            colour_segments,
            segments: segments.max(1),
            pan_range,
            tilt_range,
            place,
            turn,
            convert,
            flipped,
            invert_pan,
            invert_tilt,
            ch,
            first,
            blends,
        }
    }

    pub fn moves(&self) -> bool {
        !(self.ch.pan.is_empty() || self.ch.tilt.is_empty())
    }

    /// Pan and tilt in degrees that point the lamp at a place on the stage
    /// (calculate_pan_tilt).
    fn aim_degrees(&self, target: [f64; 3]) -> (f64, f64) {
        let d: [f64; 3] = std::array::from_fn(|i| target[i] - self.place[i]);
        let length = (d[0] * d[0] + d[1] * d[1] + d[2] * d[2]).sqrt();
        if length < 0.001 {
            return (0.0, 0.0);
        }
        // Stage to scene: height is the second axis there.
        let v = [d[0] / length, d[2] / length, d[1] / length];
        let r = &self.turn;
        let local: [f64; 3] =
            std::array::from_fn(|i| r[i] * v[0] + r[3 + i] * v[1] + r[6 + i] * v[2]);
        let tilt = local[2].min(1.0).max(-1.0).asin();
        let pan = if tilt.cos().abs() < 0.001 { 0.0 } else { local[1].atan2(local[0]) };
        let limit = |v: f64, range: f64| v.min(range / 2.0).max(-range / 2.0);
        (limit(degrees(pan), self.pan_range), limit(degrees(tilt), self.tilt_range))
    }

    /// The same in DMX steps, as a movement counts them (solver_aim_dmx).
    pub fn aim(&self, target: [f64; 3]) -> (f64, f64) {
        let (pan, tilt) = self.aim_degrees(target);
        let steps = |angle, range, fine: bool| {
            if fine {
                encode16(angle, range) as f64 / 256.0
            } else {
                encode8(angle, range) as f64
            }
        };
        (
            steps(pan, self.pan_range, !self.ch.pan_fine.is_empty()),
            steps(tilt, self.tilt_range, !self.ch.tilt_fine.is_empty()),
        )
    }

    /// Where the real yoke stands for a pan and tilt of a movement
    /// (solver_wire_pose).
    pub fn wire_pose(&self, pan: f64, tilt: f64) -> (f64, f64) {
        let seen = |value: f64, fine: &[i32]| {
            let v = split16(value);
            if fine.is_empty() { v & 0xFF00 } else { v }
        };
        to_yoke(
            decode16(seen(pan, &self.ch.pan_fine), self.pan_range),
            decode16(seen(tilt, &self.ch.tilt_fine), self.tilt_range),
            self.flipped,
        )
    }

    /// Rewrites pan and tilt in the buffer for the lamp itself
    /// (apply_yoke_to_universe, wire_pan_tilt).
    pub fn to_wire(&self, buffer: &mut [u8], reference: Option<(f64, f64)>) {
        let ch = &self.ch;
        let first = |list: &[i32]| match list.first() {
            Some(c) if *c >= 0 => Some(buffer[*c as usize] as i64),
            _ => None,
        };
        let (pan_c, pan_f) = (first(&ch.pan), first(&ch.pan_fine));
        let (tilt_c, tilt_f) = (first(&ch.tilt), first(&ch.tilt_fine));
        let whole = |c: Option<i64>, f: Option<i64>| c.unwrap_or(0) * 256 + f.unwrap_or(0);
        let (mut pan, mut tilt) = (whole(pan_c, pan_f), whole(tilt_c, tilt_f));
        if self.convert {
            let angle = |c: Option<i64>, v, range| if c.is_some() { decode16(v, range) } else { 0.0 };
            let mut pose = to_yoke(
                angle(pan_c, pan, self.pan_range),
                angle(tilt_c, tilt, self.tilt_range),
                self.flipped,
            );
            if let Some(reference) = reference {
                pose = alias(pose, reference, self.pan_range / 2.0, self.tilt_range / 2.0);
            }
            let encode = |angle, range, fine: Option<i64>| match fine {
                Some(_) => encode16(angle, range),
                None => encode8(angle, range) * 256,
            };
            pan = encode(pose.0, self.pan_range, pan_f);
            tilt = encode(pose.1, self.tilt_range, tilt_f);
        }
        if self.invert_pan {
            pan = 65535 - pan;
        }
        if self.invert_tilt {
            tilt = 65535 - tilt;
        }
        for (coarse, fine, value) in
            [(&ch.pan, &ch.pan_fine, pan), (&ch.tilt, &ch.tilt_fine, tilt)]
        {
            for (list, byte) in [(coarse, value >> 8), (fine, value & 0xFF)] {
                for c in list.iter().filter(|c| **c >= 0) {
                    buffer[*c as usize] = byte as u8;
                }
            }
        }
    }
}

pub fn degrees(radians: f64) -> f64 {
    radians * (180.0 / std::f64::consts::PI)
}

fn radians(degrees: f64) -> f64 {
    degrees * (std::f64::consts::PI / 180.0)
}

fn fraction(angle: f64, range: f64) -> f64 {
    let half = range / 2.0;
    let part = if half > 0.0 { angle / half } else { 0.0 };
    (part.min(1.0).max(-1.0) + 1.0) / 2.0
}

fn encode16(angle: f64, range: f64) -> i64 {
    (fraction(angle, range) * 65535.0).round_ties_even() as i64
}

fn encode8(angle: f64, range: f64) -> i64 {
    ((fraction(angle, range) * 65535.0 / 256.0).round_ties_even() as i64).min(255)
}

fn decode16(value: i64, range: f64) -> f64 {
    (value as f64 / 65535.0 - 0.5) * range
}

/// A pan or tilt in DMX steps as 16 bits (solver_dmx16).
pub fn split16(value: f64) -> i64 {
    (value.min(255.0).max(0.0) * 256.0) as i64
}

/// solver_to_gdtf_axes
fn to_yoke(pan: f64, tilt: f64, flipped: bool) -> (f64, f64) {
    let (p, t) = (radians(pan), radians(tilt));
    let (dx, dy, dz) = (t.cos() * p.cos(), t.cos() * p.sin(), t.sin());
    let up = if flipped { dz } else { -dz };
    let tilt = degrees(up.min(1.0).max(-1.0).acos());
    let pan = if (dz.abs() - 1.0).abs() > 1e-9 {
        degrees((-dx).atan2(if flipped { -dy } else { dy }))
    } else {
        0.0
    };
    (-pan, -tilt)
}

/// utils/pan_track.yoke_alias
fn alias(pose: (f64, f64), reference: (f64, f64), half_pan: f64, half_tilt: f64) -> (f64, f64) {
    let mut best: Option<((bool, f64, bool, f64), (f64, f64))> = None;
    for flip in [false, true] {
        let tilt = if flip { -pose.1 } else { pose.1 };
        for k in -2..=2 {
            let pan = pose.0 + if flip { 180.0 } else { 0.0 } + 360.0 * k as f64;
            if pan.abs() > half_pan + 1e-9 {
                continue;
            }
            let (a, b) = (pan - reference.0, tilt - reference.1);
            // One outside the tilt travel only when none fits.
            let key = (tilt.abs() > half_tilt + 1e-9, a * a + b * b, flip, pan.abs());
            if best.as_ref().is_none_or(|(known, _)| key < *known) {
                best = Some((key, (pan, tilt)));
            }
        }
    }
    best.map_or(pose, |(_, pose)| pose)
}

/// The slot of a colour wheel nearest to a colour (rgb_to_color_wheel).
pub fn wheel_slot(c: [f64; 3]) -> u8 {
    const SLOTS: [([f64; 3], u8); 8] = [
        ([255.0, 255.0, 255.0], 12),
        ([255.0, 0.0, 0.0], 37),
        ([255.0, 255.0, 0.0], 63),
        ([173.0, 216.0, 230.0], 88),
        ([0.0, 255.0, 0.0], 113),
        ([255.0, 170.0, 0.0], 138),
        ([238.0, 130.0, 238.0], 163),
        ([0.0, 0.0, 255.0], 188),
    ];
    let mut best = (f64::INFINITY, 12);
    for (slot, value) in SLOTS {
        let far: f64 = (0..3).map(|i| (c[i] - slot[i]) * (c[i] - slot[i])).sum();
        if far.sqrt() < best.0 {
            best = (far.sqrt(), value);
        }
    }
    best.1
}

/// The values of all universes and who drives them: 1 where something was
/// written (the claim mask of the DMXManager).
#[derive(Default, Clone)]
pub struct Frame {
    pub values: Vec<u8>,
    pub mask: Vec<u8>,
}

impl Frame {
    pub fn new(channels: usize) -> Self {
        Frame { values: vec![0; channels], mask: vec![0; channels] }
    }
    pub fn clear(&mut self) {
        self.values.fill(0);
        self.mask.fill(0);
    }
    pub fn copy_from(&mut self, other: &Frame) {
        self.values.copy_from_slice(&other.values);
        self.mask.copy_from_slice(&other.mask);
    }
    pub fn put(&mut self, channel: usize, value: u8) {
        self.values[channel] = value;
        self.mask[channel] = 1;
    }
}

/// Where the blocks write: straight into a frame, or aside for blending.
pub trait Sink {
    fn set(&mut self, channel: i32, value: i64);
    fn all(&mut self, channels: &[i32], value: i64) {
        for channel in channels {
            self.set(*channel, value);
        }
    }
}

impl Sink for Frame {
    fn set(&mut self, channel: i32, value: i64) {
        if channel >= 0 {
            self.put(channel as usize, value.clamp(0, 255) as u8);
        }
    }
}
