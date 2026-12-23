//! effects/looks.py and utils/artnet/look_writer.LookPlan.write.

use crate::dimmer::modulo;
use crate::rig::{wheel_slot, Frame};
use crate::tape::Tape;
use std::f64::consts::TAU;

pub const NAMES: [&str; 9] = [
    "roll", "wave", "ripple", "plasma", "rain", "sparkle", "checker", "gradient", "rainbow",
];
const TARGETS: usize = 13;
const RED: usize = 0; // green, blue follow
const WHITE: usize = 3;
const WHITE_ONLY: usize = 4;
const CYAN: usize = 5; // magenta, yellow follow
const DARK: usize = 8;
const WHEEL: usize = 9;
const MASTER: usize = 10;
const DIMMER: usize = 11;
const PLAIN: usize = 12;

struct Place {
    u: f64,
    v: f64,
    row: i64,
    col: i64,
    nth: i64,
}

/// The cells of a group and the channels that follow each one.
pub struct Plan {
    places: Vec<Place>,
    rows: usize,
    cols: usize,
    undimmed: Vec<bool>,
    /// (channel, cell)
    targets: [Vec<(usize, usize)>; TARGETS],
    wheel_cells: Vec<usize>,
    shutters: Vec<(usize, u8)>,
}

impl Plan {
    pub fn read(t: &mut Tape) -> Self {
        let places: Vec<Place> = t.list(|t| Place {
            u: t.f(),
            v: t.f(),
            row: t.i(),
            col: t.i(),
            nth: t.i(),
        });
        let (rows, cols) = (t.u(), t.u());
        let mut undimmed = vec![false; places.len()];
        for cell in t.ints() {
            undimmed[cell as usize] = true;
        }
        let targets: [Vec<(usize, usize)>; TARGETS] =
            std::array::from_fn(|_| t.list(|t| (t.u(), t.u())));
        let mut wheel_cells: Vec<usize> = targets[WHEEL].iter().map(|(_, c)| *c).collect();
        wheel_cells.sort_unstable();
        wheel_cells.dedup();
        let shutters = t.list(|t| (t.u(), t.i() as u8));
        Plan { places, rows, cols, undimmed, targets, wheel_cells, shutters }
    }
}

fn noise(numbers: &[i64]) -> f64 {
    let mut state = 0u64;
    for number in numbers {
        state = state
            .wrapping_add(0x9E3779B97F4A7C15u64.wrapping_mul((*number as u64).wrapping_add(1)));
        state = (state ^ (state >> 30)).wrapping_mul(0xBF58476D1CE4E5B9);
        state = (state ^ (state >> 27)).wrapping_mul(0x94D049BB133111EB);
        state ^= state >> 31;
    }
    (state >> 11) as f64 / (1u64 << 53) as f64
}

fn swing(turns: f64) -> f64 {
    0.5 - 0.5 * (TAU * turns).cos()
}

#[derive(Clone, Copy)]
struct Shown {
    light: f64,
    mix: f64,
    hue: Option<f64>,
}

fn between(x: f64, two: bool) -> Shown {
    if two {
        Shown { light: 1.0, mix: x, hue: None }
    } else {
        Shown { light: 1.0 - x, mix: 0.0, hue: None }
    }
}

fn cell(plan: &Plan, p: &Place, look: usize, beat: f64, two: bool) -> Shown {
    match NAMES[look] {
        "roll" => {
            let half = (1.5 / (plan.cols as f64 - 1.0).max(1.0)).max(0.2);
            let way = 1.0 + 2.0 * half;
            let (turn, at) = ((beat / 4.0).floor(), modulo(beat / 4.0, 1.0));
            let far = (p.u - (at * way - half)).abs() / half;
            let light = if far < 1.0 { swing((1.0 - far) / 2.0) } else { 0.0 };
            Shown { light, mix: modulo(turn, 2.0), hue: None }
        }
        "wave" => between(swing(p.u + 0.35 * (1.0 - p.v) - beat / 4.0), two),
        "ripple" => {
            let far = (2.0 * p.u - 1.0).hypot(2.0 * p.v - 1.0) / 2f64.sqrt();
            between(swing(1.5 * far - beat / 2.0), two)
        }
        "plasma" => {
            let t = beat / 16.0;
            let (x, y) = (2.0 * p.u - 1.0, 2.0 * p.v - 1.0);
            let round = (x - 0.4 * (TAU * t).sin()).hypot(y - 0.4 * (TAU * t).cos());
            let total = (TAU * (0.7 * x + t)).sin()
                + (TAU * (0.6 * y - 2.0 * t)).sin()
                + (TAU * (0.45 * (x + y) + t)).sin()
                + (TAU * (0.8 * round - t)).sin();
            between(swing(total / 8.0 + 0.25), two)
        }
        "rain" => {
            let clock = beat / 2.0 + noise(&[p.col, 1]);
            let (drop, at) = (clock.floor() as i64, modulo(clock, 1.0));
            let tail = (1.5 / (plan.rows as f64 - 1.0).max(1.0)).max(0.35);
            let behind = p.v - (1.0 - at * (1.0 + tail));
            let falls = noise(&[p.col, drop, 2]) < 0.75;
            let light = if falls && behind >= 0.0 && behind < tail {
                1.0 - behind / tail
            } else {
                0.0
            };
            let mix = (noise(&[p.col, drop, 3]) < 0.5) as u8 as f64;
            Shown { light, mix, hue: None }
        }
        "sparkle" => {
            let own = p.row * 4096 + p.col;
            let clock = beat + noise(&[own, 4]);
            let (flash, at) = (clock.floor() as i64, modulo(clock, 1.0));
            let lit = noise(&[own, flash, 5]) < 0.4;
            let light = if lit { (1.0 - at) * (1.0 - at) } else { 0.0 };
            let mix = (noise(&[own, flash, 6]) < 0.5) as u8 as f64;
            Shown { light, mix, hue: None }
        }
        "checker" => between(
            (p.row + p.nth + beat.floor() as i64).rem_euclid(2) as f64,
            two,
        ),
        "gradient" => between(swing(p.u / 2.0 - beat / 16.0), two),
        _ => Shown {
            light: 1.0,
            mix: 0.0,
            hue: Some(modulo(p.u + 0.25 * p.v - beat / 16.0, 1.0)),
        },
    }
}

fn hue_to_rgb(hue: f64) -> [f64; 3] {
    [0.0, 4.0, 2.0].map(|part| {
        255.0 * ((modulo(hue * 6.0 + part, 6.0) - 3.0).abs() - 1.0).clamp(0.0, 1.0)
    })
}

/// How a look is to be shown in this frame.
pub struct Wanted {
    pub look: usize,
    pub beat: f64,
    pub first: [f64; 3],
    pub second: Option<[f64; 3]>,
    pub level: f64,
    pub full: bool,
    pub keep_dimmer: bool,
    pub hue_from: Option<f64>,
}

fn byte(value: f64) -> u8 {
    value.round_ties_even().clamp(0.0, 255.0) as u8
}

pub fn write(plan: &Plan, w: &Wanted, frame: &mut Frame) {
    if plan.places.is_empty() {
        return;
    }
    let two = w.second.is_some();
    let second = w.second.unwrap_or(w.first);
    let needs_plain =
        two && !(plan.targets[PLAIN].is_empty() && plan.targets[WHITE_ONLY].is_empty());
    struct Cell {
        light: f64,
        plain: f64,
        dimmed: f64,
        colour: [f64; 3],
        white: bool,
    }
    let cells: Vec<Cell> = plan
        .places
        .iter()
        .zip(&plan.undimmed)
        .map(|(p, undimmed)| {
            let shown = cell(plan, p, w.look, w.beat, two);
            let hue = w.hue_from.map(|from| modulo(from + p.u, 1.0)).or(shown.hue);
            let colour = match hue {
                Some(hue) => hue_to_rgb(hue),
                None => std::array::from_fn(|i| {
                    w.first[i] + shown.mix * (second[i] - w.first[i])
                }),
            };
            let (light, plain) = if w.full {
                (1.0, 1.0)
            } else if needs_plain {
                (shown.light, cell(plan, p, w.look, w.beat, false).light)
            } else {
                (shown.light, shown.light)
            };
            Cell {
                light,
                plain,
                dimmed: if *undimmed { w.level } else { 1.0 },
                colour,
                white: colour.iter().all(|c| c.round_ties_even() == 255.0),
            }
        })
        .collect();

    let mut put = |target: usize, value: &dyn Fn(&Cell) -> f64| {
        for (channel, cell) in &plan.targets[target] {
            frame.put(*channel, byte(value(&cells[*cell])));
        }
    };
    for part in 0..3 {
        put(RED + part, &|c| c.colour[part] * (c.light * c.dimmed));
    }
    put(WHITE, &|c| if c.white { 255.0 * (c.light * c.dimmed) } else { 0.0 });
    put(WHITE_ONLY, &|c| 255.0 * c.plain * c.dimmed);
    for part in 0..3 {
        put(CYAN + part, &|c| 255.0 - c.colour[part]);
    }
    put(DARK, &|_| 0.0);
    if !plan.wheel_cells.is_empty() {
        let mut slots = vec![0u8; cells.len()];
        for number in &plan.wheel_cells {
            let mut shown = cells[*number].colour;
            if two {
                let gap = |a: &[f64; 3], b: &[f64; 3]| -> f64 {
                    a.iter().zip(b).map(|(a, b)| (a - b).abs()).sum()
                };
                let (a, b) = (gap(&w.first, &shown), gap(&second, &shown));
                let whole = gap(&w.first, &second);
                if (a + b - whole).abs() <= 1e-8 + 1e-5 * whole {
                    shown = if a <= b { w.first } else { second };
                }
            }
            slots[*number] = wheel_slot(shown);
        }
        for (channel, cell) in &plan.targets[WHEEL] {
            frame.put(*channel, slots[*cell]);
        }
    }
    if w.keep_dimmer {
        for (target, plain) in [(DIMMER, false), (PLAIN, true)] {
            let below: Vec<u8> =
                plan.targets[target].iter().map(|(c, _)| frame.values[*c]).collect();
            for ((channel, cell), value) in plan.targets[target].iter().zip(below) {
                let cell = &cells[*cell];
                let light = if plain { cell.plain } else { cell.light };
                frame.put(*channel, byte(value as f64 * light));
            }
        }
    } else {
        let mut put = |target: usize, value: &dyn Fn(&Cell) -> f64| {
            for (channel, cell) in &plan.targets[target] {
                frame.put(*channel, byte(value(&cells[*cell])));
            }
        };
        put(MASTER, &|_| 255.0 * w.level);
        put(DIMMER, &|c| 255.0 * w.level * c.light);
        put(PLAIN, &|c| 255.0 * w.level * c.plain);
    }
    for (channel, value) in &plan.shutters {
        frame.put(*channel, *value);
    }
}
