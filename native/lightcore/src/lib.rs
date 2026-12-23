//! The light, calculated without Python. Python hands over the rig, the
//! song and the Live tab as lists of numbers (tape.rs) whenever they change;
//! a frame is then one call, or none at all while `output.rs` runs.
//!
//! The C functions below are all there is to call
//! (utils/artnet/rust_core.py). ctypes lets go of Python's lock for each.

pub mod core;
pub mod dimmer;
pub mod lanes;
pub mod looks;
pub mod motion;
pub mod output;
pub mod rig;
pub mod rng;
pub mod tape;

use crate::core::Core;
use output::{Clock, Output, Route};
use std::cell::RefCell;
use std::panic::{catch_unwind, AssertUnwindSafe};
use std::sync::atomic::Ordering::Relaxed;
use std::sync::{Arc, Mutex, MutexGuard};
use std::time::Instant;
use tape::Tape;

pub struct Handle {
    core: Arc<Mutex<Core>>,
    clock: Arc<Mutex<Clock>>,
    output: Mutex<Option<Output>>,
}

thread_local! {
    static ERROR: RefCell<String> = const { RefCell::new(String::new()) };
}

/// 0, or -1 with the reason in `lc_error`. A panic must not reach Python.
fn guarded(work: impl FnOnce()) -> i32 {
    match catch_unwind(AssertUnwindSafe(work)) {
        Ok(()) => 0,
        Err(reason) => {
            let text = reason
                .downcast_ref::<String>()
                .cloned()
                .or_else(|| reason.downcast_ref::<&str>().map(|s| s.to_string()))
                .unwrap_or_else(|| "unknown".into());
            ERROR.with(|e| *e.borrow_mut() = text);
            -1
        }
    }
}

fn numbers<'a>(data: *const f64, count: usize) -> &'a [f64] {
    unsafe { std::slice::from_raw_parts(data, count) }
}

impl Handle {
    fn core(&self) -> MutexGuard<'_, Core> {
        // After a panic in one frame the next one starts from scratch anyway.
        self.core.lock().unwrap_or_else(|e| e.into_inner())
    }
}

/// A core for a rig, or null.
#[no_mangle]
pub extern "C" fn lc_new(data: *const f64, count: usize) -> *mut Handle {
    let mut made = std::ptr::null_mut();
    guarded(|| {
        let mut tape = Tape::new(numbers(data, count));
        let core = Core::new(&mut tape);
        tape.end();
        let clock = Clock { position: None, runs: false, at: Instant::now() };
        made = Box::into_raw(Box::new(Handle {
            core: Arc::new(Mutex::new(core)),
            clock: Arc::new(Mutex::new(clock)),
            output: Mutex::new(None),
        }));
    });
    made
}

/// # Safety
/// `handle` comes from `lc_new` and is not used again.
#[no_mangle]
pub unsafe extern "C" fn lc_free(handle: *mut Handle) {
    if !handle.is_null() {
        drop(Box::from_raw(handle));
    }
}

/// Copies the reason of the last error of this thread, at most `room` bytes.
#[no_mangle]
pub extern "C" fn lc_error(into: *mut u8, room: usize) -> usize {
    ERROR.with(|e| {
        let text = e.borrow();
        let count = text.len().min(room);
        unsafe { std::ptr::copy_nonoverlapping(text.as_ptr(), into, count) };
        count
    })
}

/// A change: what kind, up to two numbers with it, and the tape.
#[no_mangle]
pub extern "C" fn lc_change(
    handle: &Handle, kind: i32, a: i64, b: i64, data: *const f64, count: usize,
) -> i32 {
    guarded(|| {
        let mut tape = Tape::new(numbers(data, count));
        let mut core = handle.core();
        match kind {
            0 => core.set_song(&mut tape),
            1 => core.set_lane(a as usize, &mut tape),
            2 => core.set_audible(&mut tape),
            3 => core.set_live(&mut tape),
            4 => core.set_plan(a as usize, &mut tape),
            5 => core.stage(a, b, &mut tape),
            6 => core.kill(a),
            7 => core.pause(a, b != 0),
            _ => panic!("unknown change {kind}"),
        }
        tape.end();
    })
}

/// `new` takes over the clocks of `old` (after a change of the rig).
#[no_mangle]
pub extern "C" fn lc_take_clocks(new: &Handle, old: &Handle) -> i32 {
    guarded(|| new.core().take_clocks(&old.core()))
}

/// One frame into two buffers of 512 bytes for each universe. A position
/// that is not a number: the song stands still.
#[no_mangle]
pub extern "C" fn lc_frame(
    handle: &Handle, position: f64, now: f64, node: *mut u8, viewer: *mut u8,
) -> i32 {
    guarded(|| {
        let mut core = handle.core();
        core.frame((!position.is_nan()).then_some(position), now);
        unsafe {
            std::ptr::copy_nonoverlapping(core.node.as_ptr(), node, core.node.len());
            std::ptr::copy_nonoverlapping(core.viewer.as_ptr(), viewer, core.viewer.len());
        }
    })
}

/// Tells the running output where the song is now (not a number: stopped).
#[no_mangle]
pub extern "C" fn lc_clock(handle: &Handle, position: f64, runs: i32) -> i32 {
    guarded(|| {
        *handle.clock.lock().unwrap_or_else(|e| e.into_inner()) = Clock {
            position: (!position.is_nan()).then_some(position),
            runs: runs != 0,
            at: Instant::now(),
        };
    })
}

/// Starts the output. The tape: rate, port, the address for the 3D view
/// (empty: none), then for each universe its address (empty: not sent).
#[no_mangle]
pub extern "C" fn lc_output_start(handle: &Handle, data: *const f64, count: usize) -> i32 {
    guarded(|| {
        let mut tape = Tape::new(numbers(data, count));
        let (hertz, port) = (tape.f(), tape.u());
        let address = |ip: String| {
            (!ip.is_empty()).then(|| format!("{ip}:{port}").parse().expect("not an IP address"))
        };
        let mirror = address(tape.text());
        let nodes = tape.list(|t| address(t.text()));
        let wires = handle.core().wires.clone();
        let routes = nodes
            .into_iter()
            .zip(wires)
            .enumerate()
            .filter_map(|(place, (node, wire))| {
                Some(Route { place, wire: u16::try_from(wire).ok()?, node: node? })
            })
            .collect();
        let mut output = handle.output.lock().unwrap_or_else(|e| e.into_inner());
        *output = None; // the old one ends before the new one starts
        *output = Some(
            Output::start(handle.core.clone(), handle.clock.clone(), routes, mirror, hertz)
                .expect("no socket"),
        );
    })
}

#[no_mangle]
pub extern "C" fn lc_output_stop(handle: &Handle) -> i32 {
    guarded(|| *handle.output.lock().unwrap_or_else(|e| e.into_inner()) = None)
}

/// Frames sent, frames that came late, the longest one in microseconds, and
/// packets that could not be sent.
#[no_mangle]
pub extern "C" fn lc_output_counts(handle: &Handle, into: &mut [u64; 4]) -> i32 {
    guarded(|| {
        if let Some(output) = &*handle.output.lock().unwrap_or_else(|e| e.into_inner()) {
            let c = &output.counts;
            *into = [&c.frames, &c.late, &c.worst_us, &c.errors].map(|n| n.load(Relaxed));
        }
    })
}
