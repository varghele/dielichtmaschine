# MIDI control of the Live tab

Status: built 2026-12-23 on `v1.9-midi-control`, not tried on a real board
yet (list at the end). First board: AKAI
Professional APC mini mk2 (the user owns one). Clickable sketch:
https://claude.ai/artifact/5qWNQn1MUixnx9vcrq4hQx (private to the user).

## Decided by the user (2026-12-23)

1. A MIDI tab of its own next to LIVE and AUTO.
2. Three pages for the 64 pads. Faders and edge buttons are the same on
   every page.
3. Assignments are saved per project, with a default layout filled from
   the groups of the project.
4. The board controls the Live tab first. Songs and Auto mode come later.
5. The default layout of the sketch is fine.
6. The board lights up in the correct colours (feedback).

## How it works

- The tab shows a drawing of the board. ASSIGN: select a control in the
  drawing or press it on the board, then pick a function. Drag selects
  several pads, FILL gives them a pool in order. PLAY: the drawing acts
  like the board.
- A button works as toggle, while held (FLASH, STROBE) or once per press
  (TAP, GO), given by the function.
- The faders have no motors: a fader takes over once it passes the level
  on screen, so the light never jumps.
- Functions that are gone (a deleted group or mark) stay assigned, dark on
  the board and marked in the drawing. Renames are followed.

## Feedback

One function computes what each control shows from the Live state; the
drawing and the board both render that result, so they cannot disagree.

| State | Pad | Edge button |
|---|---|---|
| empty or not available | off | off |
| assigned | its colour, dim | off |
| active | its colour, full | on |
| queued | blinking | blinking |

- Pads take exact RGB by SysEx (24h, two 7-bit halves per colour). That
  message is solid only; blinking uses the nearest of the 128 palette
  colours on MIDI channels 11 to 15.
- A pad has one LED: a two-colour palette shows its first colour, and the
  drawing shows it the same way.
- Edge buttons are red (bottom) and green (right), nothing else.
- Any change of the Live state updates the board, also one made with the
  mouse. Only changes are sent. All is sent again after a re-plug or page
  change, and the board goes dark when the app closes.

## APC mini mk2 facts (AKAI protocol v1.0)

- Port 0. Pads: notes 0 to 63, 0 is bottom left. Track buttons: notes
  0x64 to 0x6B. Scene buttons: 0x70 to 0x77. Faders: to be read off the
  board, QLC+'s profile has them as CC 48 to 56.
- The introduction message (60h) is answered (61h) with the position of
  all nine faders: use it at connect.
- SHIFT stays unassigned until checked on the board: it may switch the
  board's own modes.

## As built

- With several controls selected, a click on a function fills them from that
  function on. This replaces the FILL button of the sketch.
- Free track buttons get PAGE 1 to 3 in the default layout.
- UNDO has its own history: the Edit menu's belongs to the timeline song.
- While ASSIGN is on and the tab is open, the board does not work the rig.
- `port:<name>` is the key of a board without a drawing.
- Boards and what is known of them: `docs/midi-boards.md`.

## Parts

1. Runtime: python-rtmidi, ports opened by name, re-plug detection,
   messages handed to the UI thread through a Qt signal. Tests use a fake
   port; no MIDI hardware needed.
2. Board description (controls, positions, LEDs) as data, one per board.
3. Function registry over `LiveState`, shared by mouse and MIDI.
4. Assignments in the project file (schema step).
5. The MIDI tab with the drawing.
6. Feedback.
7. Boards without a drawing: a plain list, press a key to assign it.

To check on the real board: colours, brightness of dim pads next to full
ones, that a pad stops blinking, the fader positions at connect, fader
takeover, re-plug during use, SHIFT, and the port name on Windows.
