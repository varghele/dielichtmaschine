# MIDI boards

One JSON file per board: a drawing (where every control sits), the MIDI
message of every control, and how its lights are switched. The app needs
no code for a new board. Check a file with
`python -m utils.midi.boards resources/midi_boards/<file>.json`.
`_palettes.json` holds colour tables that several boards share.

## Board

| Key | Meaning |
|---|---|
| `id` | file name without `.json`, e.g. `akai-apc-mini-mk2` |
| `maker`, `model` | as printed on the board |
| `ports` | texts that appear in the board's MIDI port names (lower case is ignored), the port to use first |
| `avoid_ports` | texts of ports that belong to the board but are the wrong ones |
| `setup` | what to set on the board before use, one or two sentences, or `""` |
| `init`, `exit` | messages (hex, SysEx or three bytes) to send at connect and at close |
| `positions` | for boards that tell where their faders are: `ask` (SysEx), `answer` (its first bytes; one byte per control follows) and `controls` (the group, in the order of the answer) |
| `redraw_on` | a message after which the board has lost its lights and gets all of them again |
| `size` | `[width, height]` of the drawing |
| `groups` | the controls, see below |
| `leds` | how lights are switched, by name, see below |
| `sources` | the pages and documents the file rests on |
| `verified` | `document` (the maker's MIDI documentation), `profile` (only a QLC+ or similar profile), `hardware` (tried on the board) |
| `notes` | anything uncertain, one line each |

Unit of the drawing: one pad with its gap is about 1 x 1; x runs right, y
runs down, from the top left of the area that holds the controls. Copy the
proportions of the real board, so a user finds the control under their
finger.

## Group

A group is a block of `cols` x `rows` equal controls (default 1 x 1).

| Key | Meaning |
|---|---|
| `id` | name of the group; its controls are `id.1`, `id.2`, ... row by row from the top left |
| `kind` | `pad`, `button`, `fader`, `knob` (absolute, with end stops or a value of its own), `encoder` (endless, relative) or `crossfader` |
| `x`, `y`, `w`, `h` | place and size of the first control |
| `dx`, `dy` | distance to the next column and row (default 1) |
| `msg` | `note`, `cc` or `pitch` (pitch bend) |
| `ch` | MIDI channel 1 to 16 of the first control |
| `numbers` | note or controller numbers, in the order of the ids; for `pitch` leave it out |
| `ch_step` | what to add to the channel per control (boards that number tracks by channel), default 0 |
| `labels` | printed names, in the order of the ids (may be left out) |
| `led` | name of the entry in `leds`, left out without a light |
| `motor` | `true` for motor faders and for knobs with a light ring that take their value back on the same message |
| `relative` | for `encoder`: `twos` (1 / 127), `offset` (65 / 63), `sign` (1 / 65) or `updown` (1 / 0) |
| `fixed` | `true` for keys the board uses itself (SHIFT, BANK): drawn, not assignable |

## Lights

| Key | Meaning |
|---|---|
| `msg` | `note` or `cc`, default: as the control |
| `ch` | channel to send on, default: the control's own |
| `off` | value for off, default 0 |
| `colours` | `[["#ff0000", 5], ...]`: colour and value to send, or the name of a table in `_palettes.json`. One entry = a light of one colour |
| `dim_ch` | channel that shows the same colours darker |
| `dim` | `[["#400000", 7], ...]`: darker colours, where they have values of their own |
| `blink_ch` | channel that makes the same colours blink |
| `blink` | `[["#ff0000", 2], ...]`: blinking colours, where they have values of their own |
| `rgb` | SysEx in hex with `{n}` (number) and `{r} {g} {b}` for boards that take any colour |
| `rgb_max` | highest value of `{r}`: 63, 127, or 255 with `{r1} {r0}` (two halves of 7 bits) |
| `numbers` | numbers of the lights where they are not those of the controls |

With a table of 64 colours or more and no other way to be dim, the app takes
the dark shades of the table.

Leave out what a board cannot do: the app then blinks by itself and leaves
assigned but inactive lights off where there is no darker colour.
