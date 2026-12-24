# ArtNet DMX Output Module

Real-time ArtNet DMX output for Die Lichtmaschine.

Architecture reference: **docs/output-sync-plan.md** (the single
output arbiter, merge rules, phased build). This README describes the
module layout; the plan doc is the source of truth for the design
decisions.

## Overview

One `OutputArbiter` owns the one `ArtNetSender` and the one 44 Hz
send loop. Every producer of light (timeline playback, Auto mode, the
Live busk surface, the v1.7 pause look) is a LAYER: it renders
per-universe `(values, mask)` frames on demand, and the arbiter
merges the stack and sends. Nobody else touches a socket.

## Components

### 1. `ArtNetSender` (sender.py)
Low-level ArtNet packet generator and UDP sender.

- Generates ArtNet OpDmx packets according to specification
- Writes over one packet per universe, counted 1 to 255 for each
- Sends without giving up Python's lock where it can (fast_send.py), so a
  busy window does not stretch a frame
- Rate-limited to 44 Hz per universe (the arbiter forces past this -
  its loop IS the rate limiter)
- Supports broadcast or unicast transmission

### 2. `DMXManager` (dmx_manager.py)
Renderer: manages DMX state for all universes.

- Tracks 512 channels per universe, plus a parallel CLAIM MASK
  (1 = channel deliberately driven this frame; a written 0 is a claim
  to zero). `get_frame(universe)` returns the `(values, mask)` pair a
  layer hands to the arbiter.
- Maps fixtures to DMX channels using `.qxf`/GDTF definitions
  (`FixtureChannelMap`)
- Converts sublane blocks to DMX values in real-time; overlapping
  blocks within one renderer stay LTP, multi-group conflicts are
  lane-order-wins (locked decision)
- No sockets, no threads

### 3. `OutputArbiter` (arbiter.py)
The merge stage and send loop.

- Layer slots: `set_playback_layer` (EXCLUSIVE slot - timeline XOR
  Auto), `set_live_layer`, `set_pause_look_layer`
- Stack, top wins: DBO kill > live > playback > pause look > idle
  floor
- Merge: strict priority (LTP) everywhere except dimmer-class
  channels, which merge HTP between layers; the idle floor is
  fall-through only (never HTP)
- Grandmaster/DBO applied post-merge on each fixture's intensity
  channels (dimmer where one exists, else the colour channels)
- Idle floor policy: `set_idle_policy("visible")` for editor contexts
  (rig lit for authoring), `"blackout"` for live contexts
- `set_targets({universe: address})` sends each universe to its node,
  those without an address as broadcast (`artnet_targets_from_config`);
  `set_target_ip` sends all to one. Two nodes may share ArtNet numbers;
  the viewer gets numbers of its own (`one_node=True`)
- Universe remapping (`set_universe_mapping`) for venue-specific
  wiring, e.g. `{1: 0, 2: 1}` for an Enttec ODE
- `set_local_dmx_callback` feeds the embedded visualizer the
  POST-MERGE frame in-process
- `tick_once(now)` runs one deterministic frame (tests, e2e)

### 4. `ShowsArtNetController` (shows_artnet_controller.py)
Timeline playback as an arbiter layer (adapter).

- Keeps the pre-arbiter public API for the Shows tab
- Schedules lane blocks into its `DMXManager`, renders frames when
  playing, holds the last frame when paused, renders nothing when
  stopped (the floor shows through)
- Creates a private arbiter unless a shared one is injected
  (`arbiter=` kwarg - phase 2 shares it with Auto)

### 5. The output in its own process (output_remote.py, output_process.py)
`LM_OUTPUT_PROCESS=1`, off by default. A busy window then cannot delay the
light.

- `RemoteOutputArbiter` (window) takes the place of `OutputArbiter`, with the
  same methods. `OutputCore` (process) has a real `OutputArbiter`, a
  `ShowsArtNetController` and a Live layer, and makes the light with the same
  code.
- The window sends what changed: `LaneFeed` one block, `RigFeed` one field of
  one lamp or group, the Live state, the song position. The newest frame comes
  back through shared memory (`FrameBoard`) for the 3D view.
- **New state that the light depends on has to be sent too**: a setter of the
  arbiter through `_both`, a field of `LiveState` through `LIVE_FIELDS`, a
  field of the project goes by itself. `tests/e2e/test_same_light.py` finds
  what was forgotten.
- Auto mode and the pre-flight are calculated in the window. The loop moves
  over for them and back afterwards (`_place`).
- A process that ended or hangs for 5 s is replaced. More than 3 times in a
  minute, or when none can be started: the window sends by itself. When the
  window dies, the process sends one dark frame and ends.
- It loads no window and no OpenGL (tested): memory counts on a small computer.
- `LM_ARTNET_LOOPBACK_ONLY=1` lets it send to 127.x only (tests).

## Integration Example

```python
from utils.artnet import ShowsArtNetController

controller = ShowsArtNetController(
    config=config,
    fixture_definitions=fixture_defs,
    song_structure=song_structure,
    target_ip="255.255.255.255",
    local_dmx_callback=embedded_visualizer.feed_dmx,
)
controller.set_light_lanes(lanes)
controller.enable_output()      # arbiter loop starts (floor streams)
controller.start_playback()     # layer renders fresh frames
controller.update_position(t)   # or set_position_callback(...)
controller.stop_playback()      # floor takes over
controller.cleanup()
```

## How a frame happens (44 Hz)

Usually the table of the whole rig (`light_engine.py`, `utils/frame_table/`)
makes it from the state of the layers, without calling their `render`. The
steps below are the classic way (`LM_LIGHT_ENGINE=classic`, and after an error
in the table); both make the same light.

1. The arbiter tick calls each active layer's `render(now)` under the
   arbiter lock.
2. The playback layer pulls fresh audio position (if a position
   callback is set), starts/ends lane blocks, recomputes DMX state
   and returns `(values, mask)` per universe.
3. `compose()` merges floor + layers per the rules above, then
   applies grandmaster/DBO.
4. The merged buffers go to the sender (config universe mapped to the
   0-based wire universe) and to the local visualizer callback.

## Rate

- One loop at **44 Hz** (the ArtNet ceiling). The pre-arbiter
  controllers looped at 30 Hz; this is a real refresh upgrade.
- While output is enabled the merged frame streams continuously -
  the idle floor alone when nothing plays, which doubles as the
  periodic refresh ArtNet receivers expect.

## Troubleshooting

### No DMX output
1. Check that output is enabled (the arbiter loop is running)
2. Check firewall settings (UDP port 6454)
3. Verify fixture definitions are loaded correctly

### Visualizer not receiving
1. Ensure the visualizer listens on the same network
2. Check IP address (use broadcast for testing)
3. Verify universe numbers match (including any universe remapping)

### DMX values incorrect
1. Verify fixture definitions (`.qxf` files) are correct
2. Check fixture current_mode matches available modes
3. Review channel mappings in DMXManager
4. Remember the merge: a higher layer or the grandmaster may be
   shaping the value a producer wrote
