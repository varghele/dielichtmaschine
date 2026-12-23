//! Calculates recorded frames again and says how far they are off: the same
//! library on another system, without a Python there (docs/trials/c.md).
//! The file: numbers of 8 bytes, each part with its length in front: rig,
//! song, Live tab, positions; then the expected bytes of all frames.

use lightcore::{core::Core, tape::Tape};
use std::time::Instant;

fn main() {
    let path = std::env::args().nth(1).expect("which file?");
    let data = std::fs::read(path).unwrap();
    let mut at = 0;
    let mut part = || {
        let mut number = || {
            at += 8;
            f64::from_le_bytes(data[at - 8..at].try_into().unwrap())
        };
        let count = number() as usize;
        (0..count).map(|_| number()).collect::<Vec<f64>>()
    };
    let (rig, song, live, positions) = (part(), part(), part(), part());
    let expected = &data[at..];
    let mut core = Core::new(&mut Tape::new(&rig));
    core.set_song(&mut Tape::new(&song));
    core.set_live(&mut Tape::new(&live));
    let size = core.node.len();
    assert_eq!(expected.len(), 2 * size * positions.len());
    let (mut off, mut largest, mut spent) = (0, 0, 0.0f64);
    for (n, position) in positions.iter().enumerate() {
        let begun = Instant::now();
        core.frame(Some(*position), 1000.0 + n as f64 / 44.0);
        spent += begun.elapsed().as_secs_f64();
        let wanted = &expected[2 * size * n..];
        for (found, wanted) in [(&core.node, wanted), (&core.viewer, &wanted[size..])] {
            for i in (0..size).filter(|i| found[*i] != wanted[*i]) {
                off += 1;
                // The fine half of 16 bits may turn over: count both halves.
                let whole = |v: &[u8], i: usize| v[i] as i32 * 256 + v[i + 1] as i32;
                let single = (found[i] as i32 - wanted[i] as i32).abs();
                let pair = [i.max(1) - 1, i.min(size - 2)]
                    .map(|i| (whole(found, i) - whole(wanted, i)).abs())
                    .into_iter()
                    .min()
                    .unwrap();
                largest = largest.max(single.min(pair));
                if single.min(pair) > 1 && std::env::args().nth(2).is_some() {
                    println!("frame {n} channel {i}: {} not {}", found[i], wanted[i]);
                }
            }
        }
    }
    println!(
        "{} frames, {} universes: {off} bytes differ, by {largest} at most, {:.3} ms a frame",
        positions.len(), size / 512, 1000.0 * spent / positions.len() as f64
    );
}
