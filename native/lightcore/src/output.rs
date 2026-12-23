//! The output loop: calculates and sends at a fixed rate in a thread of its
//! own that never touches Python. Art-Net as utils/artnet/sender.py, but
//! each universe has its own address and its own counter (1 to 255).

use crate::core::Core;
use std::net::{SocketAddr, UdpSocket};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering::Relaxed};
use std::sync::{Arc, Mutex};
use std::thread::JoinHandle;
use std::time::{Duration, Instant};

/// Where the song is: it runs on by itself between two calls.
#[derive(Clone, Copy)]
pub struct Clock {
    pub position: Option<f64>,
    pub runs: bool,
    pub at: Instant,
}

impl Clock {
    fn now(&self, now: Instant) -> Option<f64> {
        let gone = now.saturating_duration_since(self.at).as_secs_f64();
        self.position.map(|p| if self.runs { p + gone } else { p })
    }
}

#[derive(Default)]
pub struct Counts {
    pub frames: AtomicU64,
    pub late: AtomicU64,
    pub worst_us: AtomicU64,
    pub errors: AtomicU64,
}

pub struct Output {
    stop: Arc<AtomicBool>,
    pub counts: Arc<Counts>,
    thread: Option<JoinHandle<()>>,
}

/// Where a universe goes: its place in the buffer, its number on the wire,
/// the lamp node and, if wanted, the 3D view on this computer.
pub struct Route {
    pub place: usize,
    pub wire: u16,
    pub node: SocketAddr,
}

fn packet(into: &mut Vec<u8>, counter: u8, universe: u16, values: &[u8]) {
    into.clear();
    into.extend_from_slice(b"Art-Net\0\x00\x50\x00\x0e");
    into.extend_from_slice(&[counter, 0]);
    into.extend_from_slice(&(universe & 0x7FFF).to_le_bytes());
    into.extend_from_slice(&512u16.to_be_bytes());
    into.extend_from_slice(values);
}

impl Output {
    pub fn start(
        core: Arc<Mutex<Core>>, clock: Arc<Mutex<Clock>>, routes: Vec<Route>,
        mirror: Option<SocketAddr>, hertz: f64,
    ) -> std::io::Result<Output> {
        let socket = UdpSocket::bind("0.0.0.0:0")?;
        let (stop, counts) = (Arc::new(AtomicBool::new(false)), Arc::new(Counts::default()));
        let (stopped, told) = (stop.clone(), counts.clone());
        let period = Duration::from_secs_f64(1.0 / hertz);
        let thread = std::thread::Builder::new().name("light output".into()).spawn(move || {
            let begun = Instant::now();
            let mut due = begun;
            let mut counter = 0u8;
            let (mut node, mut viewer) = (Vec::new(), Vec::new());
            let mut data = Vec::with_capacity(600);
            while !stopped.load(Relaxed) {
                let now = Instant::now();
                let position = clock.lock().unwrap_or_else(|e| e.into_inner()).now(now);
                {
                    let mut core = core.lock().unwrap_or_else(|e| e.into_inner());
                    core.frame(position, (now - begun).as_secs_f64());
                    node.clone_from(&core.node);
                    viewer.clone_from(&core.viewer);
                }
                counter = counter % 255 + 1;
                let part = |values: &[u8], place: usize| {
                    <[u8; 512]>::try_from(&values[place * 512..][..512]).unwrap()
                };
                for route in &routes {
                    packet(&mut data, counter, route.wire, &part(&node, route.place));
                    if socket.send_to(&data, route.node).is_err() {
                        told.errors.fetch_add(1, Relaxed);
                    }
                    if let Some(mirror) = mirror {
                        packet(&mut data, counter, route.wire, &part(&viewer, route.place));
                        let _ = socket.send_to(&data, mirror);
                    }
                }
                told.frames.fetch_add(1, Relaxed);
                told.worst_us.fetch_max(now.elapsed().as_micros() as u64, Relaxed);
                due += period;
                let after = Instant::now();
                match due.checked_duration_since(after) {
                    Some(left) => std::thread::sleep(left),
                    None => {
                        // Too late: go on from here instead of catching up.
                        told.late.fetch_add(1, Relaxed);
                        due = after;
                    }
                }
            }
        })?;
        Ok(Output { stop, counts, thread: Some(thread) })
    }
}

impl Drop for Output {
    fn drop(&mut self) {
        self.stop.store(true, Relaxed);
        if let Some(thread) = self.thread.take() {
            let _ = thread.join();
        }
    }
}
