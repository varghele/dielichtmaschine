# UI guide

The authority for buttons, sizes, spacing, type, dialogs, states, tables,
icons and wording. It describes the app as it is (measured 2026-12-23 in the
real window at 1280x720 and 1920x1080), not an ideal. `README.md` in this
folder is the mockup handoff of 2026-07-07 and only history.

- Changing the look means changing this file in the same commit.
- **Check** names the test that fails when a rule is broken. "None" means
  that only a reader notices.
- `test_guide_lint.py` reads the rules from the source, one per name in
  brackets below. Places that do not follow them yet are in its `ALLOWED`,
  which may only shrink. The rest is listed at the end.

## Buttons

The role is a dynamic property, set before the button is shown:
`button.setProperty("role", "cta-outline")`. The look is in
`resources/themes/theme.qss.template`. Heights include padding and border, with
the fonts the app ships.

Roles exist only in the template: a value it has no rule for gives a plain
button and no error (`test_guide_lint.py` [role]).

| Role | Use it for | Text | Height | Example |
|---|---|---|---|---|
| `cta-accent` | the main action of a screen, at most one | CAPS, condensed | 36 (GO 37, FILL NOW 66) | AUTOGEN, PLOT STAGE |
| `cta-outline` | the other actions in the same row | CAPS, condensed | 36 (START ENGINE 66) | INSPECTOR, + LANE |
| none | an ordinary button in a panel or dialog | Sentence case | 36 | Duplicate, Browse... |
| `primary` | the accept button of a dialog, nothing else | Sentence case | 36 | OK, Render |
| `success` | PLAY of the transport, nothing else | icon or word | 36 | play on Timeline |
| `destructive` | STOP, and the last confirmation before a loss | icon or word | 36 | stop, KILL |
| `destructive-outline` | delete in a panel; a kill switch that fills while on | as its row | 36, lane 20 | Delete Part, BO, DBO |
| `output-select` | chips: options, toggles, small console actions | CAPS, Barlow 8 | 28 | SNAP, LOCK, BPM AUTO, the closed layer drop-down |
| `segment` | one choice out of a joined group | CAPS, Barlow 8 | 22 | grid, + LAYER |
| `mode-chip`, `bias-chip` | the mode of a group, the plane bias, in Auto | CAPS, mono 9 and 8 | 28, 24 | CURATED |
| `lane-chip`, `lane-chip-accent` | the header of a timeline lane | CAPS, mono 9 px | 18 | M, S, + BLOCK |
| `pane-icon` | the header of a pane | CAPS or icon | 18, icon 20 | POP OUT, chevron |
| `add-tile` | the dashed tile that adds to a list of cards | + THING | tile | + SONG |
| `nav`, `subnav`, `topbar-icon`, `element-tile`, `status-pill` | the shell and the stage palette | - | - | topbar.py |

| Rule | Check |
|---|---|
| At most one `cta-accent` per tab; `primary` never on a tab; green only on PLAY, filled red only on STOP | `test_720p_layout.py::test_filled_buttons_keep_their_meaning` (KILL rows are not in its project) |
| The heights of this table are those of the app | `test_720p_layout.py::test_the_button_heights_of_the_guide` (Linux; not `density`) |
| One action has one role on every tab | `test_button_typography.py::TestSameActionSameStyle` (TAP, POP OUT, delete) |
| CAPS and the condensed font go together; a row of caps buttons has one typeface | `test_button_typography.py`, `test_720p_layout.py::test_caps_buttons_in_a_row_share_one_typeface` |
| A red outline in a caps row also gets `caps="true"` | same |
| A small fixed-size button also gets `density="compact"` | `test_widget_clipping.py`, only for the buttons in its list |
| A plain or `cta` button with one glyph or icon is at least `TOOLBAR_BTN_WIDTH` (40) wide; chips, segments and lane or pane headers may be narrower | `test_widget_clipping.py`, only for the buttons in its list |
| A button with one glyph or icon has a tooltip | none |
| No visible text button is cut off, in no tab at 1280x720 and in no dialog, in both languages | `test_720p_layout.py`, `test_720p_german.py`, `test_german_dialogs.py`, each `::test_no_button...is_cut_off` |
| A local style rule names the role its button has | `test_720p_layout.py::test_local_sheets_name_the_role_of_their_widget` |
| No button height in code when the theme sets one (`docs/qt-gotchas.md` #8) | none |

**Performance controls.** What is hit in time with the music needs a target
nobody has to aim at: at least 64 x 36 px (`PERFORMANCE_BTN_MIN`), on every
tab, however compact its row is. Today that is TAP on Auto and Live and FLASH on Live. They
keep the role of their neighbours and get `density="performance"`. Check:
`test_720p_layout.py::test_tap_is_a_comfortable_target` and
`test_flash_is_a_comfortable_target`.

### One label per action

| Action | Label | Role |
|---|---|---|
| open the 3D view in its own window | POP OUT | `pane-icon` |
| destroy a thing | Delete, DELETE in a caps row, × or - with a tooltip | `destructive-outline` |
| take a thing out of a list or group, the thing survives | Remove | none |
| cut a morph connection | Unpatch | none |
| generate a song | AUTOGEN on a button, "Autogenerate" in text | `cta-accent` on Timeline, `cta-outline` on Structure |
| search again for devices | Refresh devices | none |
| tick everything, nothing | Select all, Select none | none |
| choose a file or folder | Browse... | none |
| show a file that was just written, in its own program | Open file | none |
| keep a text or picture for the Live tab | Save to pool... | none |
| take a function off a key of a MIDI board | UNASSIGN | `output-select` |
| copy a text | Copy to clipboard | none |
| tempo from taps | TAP | `output-select`, `density="performance"` |

Check: `test_ui_wording.py` for the labels, except Browse.

## Sizes

`gui/ui_metrics.py` holds the scales and every size that has a name.

| What | Values |
|---|---|
| Spacing | 0, 2, 4, 6, 8, 10, 12, 14, 16, 20, 24 |
| Between controls | 8, in a tight row 6, inside one control 2 or 4 |
| Sides of a strip or tab | 16 |
| Sides of a panel, card, pane header | 14 or 12 |
| Topbar, subnav | 48, 30 |
| Action strip above a tab, pane header, status line | 38, 30, 26 |
| Table row, table header | 32, 36 |
| Fixed button heights in code | 18, 20, 24, 28, 30, 44, 66 |

95 % of the 1294 spacing values in the code are on the scale. A value of the
scale may be written as a plain number. A named size is imported.

| Rule | Check |
|---|---|
| Strips, pane headers and tables take the shared heights | `test_ui_metrics.py`, `test_stage_layers.py` |
| New spacing and fixed button heights come from the scales | `test_guide_lint.py` [spacing] |
| Every tab fits a 1280x720 window; a column that does not fit scrolls, it does not squash its controls | `test_720p_layout.py`, in German `test_720p_german.py`: the tabs as they open, and LIVE with playbacks and a queue. `test_large_rig_layout.py`: with 20 universes and 59 groups |
| A note beside a title is shown whole or not at all | `test_720p_layout.py::test_a_note_beside_a_pool_title_is_whole_or_absent`, Live |

## Type

`gui/typography.py`: `DisplayLabel`, `MicroLabel`, `display_font`,
`mono_font`. Sizes in points.

| Voice | Font | Sizes | For |
|---|---|---|---|
| Display | Barlow Condensed, CAPS, tracked | 11 strip buttons, 13 panel titles, 15 headlines, 19 song title, 20 and up hero | headlines, tabs, CTAs |
| Text | Barlow | the app default | sentences, forms, dialogs |
| Mono | IBM Plex Mono | 8 captions, 7 second lines, 9 values, 60 the Auto tempo | numbers, captions, the chips of Auto and of a lane |

| Rule | Check |
|---|---|
| Never build a `QFont` with a brand family by hand: the theme's font rule beats `setFont`, so the family also needs a theme rule | `test_headline_font.py` for headlines, else none |
| Caps come from the label classes, not from the string, so that a translation keeps its case. Button texts are typed in caps | `test_typography.py` |

## Colour

| What | Where | Check |
|---|---|---|
| Interface colours | tokens in `gui/theme_tokens.py`, read through the template, `bind_style` or `active_tokens` | `test_theme_lint.py` |
| Group colours | `gui/group_palette.py` (`group_color`) | `test_group_palette.py`, `test_theme_lint.py` |
| Text on a colour the user picked | `gui/theme_style.ink_on(fill)` | `test_swatch_ink.py` |
| Text on the accent | token `on_accent`, not `ink_on` | none |
| Corners | radius 0 | `test_theme_tokens.py`, `test_guide_lint.py` [radius] |

Green, blue, orange-yellow and red mean good, information, warning and error.
The accent never carries one of these meanings.

### The drawing of a MIDI board

`gui/midi/board_view.py`. The body is `panel`, a control `raised` with a
`border` line. A pad has the colour of its function: dim while assigned,
full while active, blinking while queued. A button or pad with a light of
few colours shows the one the board can show. Printed names are
`text_disabled`, names of functions `text` or `ink_on`. The selection is a
2 px accent frame; a function that is gone has a dashed `warning` frame.
A fader handle is filled at the level, hollow where a fader waits. Check:
`test_midi_tab_golden.py`, `test_midi_tab.py`.

### The drawing of a matrix grid

`gui/dialogs/matrix_grid_dialog.py`. The body is `panel`, a cell is filled
with the colour of its group, a fixture has a 1 px `border` frame around its
cells, 2 px `accent` when selected. Row numbers are mono 8 in
`text_secondary`. Check: `test_matrix_grid.py` for the colour of a cell.

### A look

`timeline_ui/look_preview.py`, in the colour block dialog: the body is
`panel`, a dark cell `window`, a lit one the colour of the look over it. It
moves only while it can be seen. On the timeline the segment of a look swings
between its two colours every 24 px (one colour: into `window`; rainbow: all
colours), and its label is the look, the speed when it is not 1, and the
colours: `WAVE 1/2 RED · BLUE`. Plain colour blocks stay as they are.
A lane of lamps without colour has the COL row as soon as it has more than one
lamp or pixel. It is for looks: a block drawn there starts as a wave.
The dialog shows only the rows its look uses. A text has its words in the
label, `TEXT HELLO · RED`, in the case they were typed. A picture has no
colour names, and its segment repeats six of its colours every 144 px. In the
preview its dark parts are black in both themes. What limits a text or a
picture (too few rows, nothing chosen) stands below the preview in one
`hint-info`.
Check: `test_timeline_looks.py`, `test_content_looks.py`.

## Dialogs

1. One sentence that says what the dialog does, if the title does not.
2. The controls: a `QFormLayout` for label and field, a `QGroupBox` from two
   topics up. Qt's own margins; do not set others.
3. The buttons: `buttons = dialog_buttons(self)` from `gui/dialog_buttons.py`,
   last in the layout. Pass a verb when OK says too little: Save, Apply.
   A dialog that only shows something ends with `close_button(self)`.
4. When the controls can be taller than a small screen they go into a scroll
   area above the buttons, as in the workspace export dialog.

| Rule | Check |
|---|---|
| OK and Cancel come from `dialog_buttons`: accent accept button, order of the platform, Enter accepts, Escape cancels, both labels translated | `test_dialog_default_buttons.py` |
| Every dialog with buttons says which one Enter presses | `test_guide_lint.py` [default] |
| Other buttons in the dialog that could take Enter on opening get `setAutoDefault(False)` | same, for the dialogs in its list |
| A dialog that only shows something has one plain Close button, and it is the default | `test_dialog_default_buttons.py` |
| Enter never moves the rig and never skips a warning | same, `test_workspace_export.py` |
| Labels fit in German | `test_german_dialogs.py`: buttons in every dialog it can open, labels in the audio settings |
| The buttons Qt names itself (Yes, No, Save in a question) follow the language of the app | `test_i18n.py` |
| A question names what is lost, and its default button is the harmless one: No for delete, replace and overwrite | `test_guide_lint.py::test_every_question_names_its_default` |
| Unsaved work: Save, Don't Save, Cancel, with Save as the default | `test_unsaved_work.py` |

## States

| State | Look | Check |
|---|---|---|
| Disabled | grey text, no fill, for every role | `test_button_states.py` |
| On (checked) | accent outline and tint; `segment` and the mode chips fill; BO and DBO fill red | `test_button_states.py` |
| Focus | accent border on fields; buttons show none | none |
| Invalid input | `state="invalid"` on a `QLineEdit`: orange border, the old value stays. In a dialog OK is off meanwhile, and a `hint-info` above the buttons says why, in a place that is kept for it | `test_structure_tab.py`, the start time; `test_layer_dialog.py` |
| Switched off, still there (a hidden layer) | struck out and `text_disabled` in every list, in the drop-down with a crossed eye; in a menu only struck out (`gui/hidden_layers.strike_hidden`) | `test_stage_shows_truth.py`, `test_layer_picker.py`, `test_layer_column.py` |
| On or off of the engine | `status` or `state` property on the label, never a colour in code | `test_theme_lint.py` |

A control that has nothing to act on is disabled, not silent. Undo and Redo
act on the shown tab: the Timeline has a list, Stage and Fixtures share one.
They name the step ("Undo Move PAR 1"), and after a step of the rig the status
bar names it too, because the tab may not show it, and says what does not come
back (`test_stage_undo.py`, `test_fixtures_undo.py`). In a field the keys take
back the typing first, then they go on to the list (`share_undo_keys`), and while
a menu is open or the mouse drags they wait. A name or an address
counts when it is finished: with Enter, on leaving the field, when something
else is selected, by a save. Then it is one step, never one for each letter. On
the other tabs they stay on, so that the key can say why nothing happens
(`test_timeline_undo_e2e.py`). Only on the morph screen they are off:
it has its own Undo on the same key (`test_morph_screen_shell.py`).
Set a property on a widget that is already visible, and it needs
`style().unpolish(w); style().polish(w)`.

## Tables, empty places, hints

| Need | Use | Check |
|---|---|---|
| A table | `apply_modern_table_style(table)` | `test_modern_table.py`, its use `test_guide_lint.py` [table] |
| Table cells with own colours | no `::item` rule in the theme (`docs/qt-gotchas.md` #1) | none |
| The columns of the fixture table | they give way in a small window so that all fit without scrolling, the name keeps the rest; a width set by the user stays. LAYER is chosen by a double-click on its cell or with a right-click for all selected rows | `test_layer_column.py`, `test_720p_layout.py` |
| Nothing there yet | a label with role `hint-box` that says what to do. With `answer="true"` it is in `text_secondary`: it answers what the user did | none |
| A fact, an explanation | role `hint-info`, `hint-accent` | none |
| One choice out of a list that can get long, in a strip (the stage layers) | one drop-down of a fixed width (`gui/widgets/layer_picker.py`), never a row of buttons: neither number nor length of the names may widen the window. Closed it shows the choice as typed, ending in "…" where it does not fit, whole in the tooltip, with the accent outline when it is not ALL, and a crossed eye with the number of hidden ones. Open: the chosen row has the accent bar and tint, an eye at the left hides or shows without closing the list, a right-click has the rest, the buttons are below, more than 14 rows scroll. Arrows, Enter, Esc, and Space for the eye. A button reached with the keys has the raised ground, without the frame of the system. The list opens upwards when more of it fits there. It does not move when something is chosen | `test_layer_picker.py`, `test_720p_layout.py::test_many_layers_need_no_width` |
| The legend on the stage plan | an entry for each sign that is on the plan now and none for others, its mark drawn by the code of the plan (`gui/widgets/plan_legend.py`); the entries wrap, no names, no cut text. It stands where it covers neither the title block nor the word AUDIENCE | `test_plan_legend.py` |
| The order of the stage layers | the lowest first, equal heights in the order they were made, in every list, menu and on the plot (`Configuration.layers_by_height`) | `test_layer_order.py` |
| A name that is too long for its panel | `ElidedLabel`, or in a list an elided item; the whole name in the tooltip | `test_layer_picker.py` |
| Something is missing in a view on purpose (hidden layers) | a note in every view: `hint-info` above the 3D view, also in the window of its own (POP OUT), on the stage plan a badge with an `info` border, which takes the place of the caption when both do not fit | `test_stage_shows_truth.py`, `test_visualizer_frame.py` |
| The front of a lamp on plan and plot | the tick of its symbol, turned by `plan_symbol_angle`; on the plan a wall mount has a bar at its back | `test_plot_truth.py` |
| Zoom of the stage plan | another project, another stage size and FIT VIEW (F) show the stage and all that stands beside it, but not what is hidden. A new size of the window or a splitter fits again only until the user zooms or pans: then zoom and middle stay | `test_plan_zoom.py` |
| How a lamp is mounted (dot, legend, buttons of the panel) | one function recognises it from the angles, `utils/orientation.preset_of`: a lamp that hangs or stands does so whichever way it is turned, a wall mount is one only facing its wall. A dot, green the bar of a wall mount, a ring when tilted, grey for an angle of its own. It never changes the angles | `test_plan_legend.py` |
| A lamp in the hand will hang on a truss | the truss gets the `accent` border and tint, the lamp stands on its metal (the line, the arms, the ring; on a tower inside its square) with the new height, on a tower its own, the status bar says "Hangs on Truss 1 at 4 m", and the panel shows the new height and layer. Shown is what letting go does, and all of it goes with the drag | `test_stage_group_drag.py`, `test_truss_metal.py` |
| A lamp hangs on a truss (plan only, not the plot) | a small hook in the colour of the names on the edge of its symbol, clear of the tick and nearer to its lamp than to a neighbour half a metre away | `test_stage_group_drag.py` |
| Several lamps in one place on the plan | the higher one is drawn over the lower one, a locked one below all others. The top one has their number in a small box beside its symbol, filled in the colour of the names (dimmed: only its outline) and never smaller than 11 px on the screen, and one name stands there, that of the selected or else the top one. A click selects the top one, a click again the next below, around to the top; the status bar says "PAR 3 · 4 m · 2 of 3 here", the tooltip lists all. Dragging, the menu and the wheel take the one that was reached; without a selection the wheel stays with the lamp it began with until the mouse moves away | `test_stacked_lamps.py` |
| Lamps while a layer is active | on it: as always. On no layer, when it has a truss to hang them on: half visible and free. All others: 18 % and locked. A lamp that the user takes off the layer stays free until something else is selected | `test_active_layer.py` |
| The number of a lamp | from 1 on each truss (`utils/fixture_numbers.py` has the order), stored, typed in the Stage panel or in the # column of the Fixtures table (double-click), an empty field is none (`gui/widgets/number_field.py`). "Number fixtures" asks before it replaces numbers. Two equal ones on one truss are allowed: the Stage panel says so in a `hint-info`, the # cell gets the colour of an address conflict. On the plot it stands in place of the name | `test_fixture_numbers.py` |
| The texts at the lamps and trusses of the stage plan | one piece of code draws them, `gui/plan_labels.py`. A lamp with a number shows it and its address (3, 1.045), one without the end of its name ("…Par 12") and its height; the full name is in the tooltip and the panel. None lies on another text or a lamp. Each lamp shows as much as it has room for, down to the bare number, and that has the first right to its place. Neighbours in the way of each other show less together, so an evenly filled truss looks even, and two lamps close together change nothing at the others. Below a row, beside a column, outside a ring; at the other side when something stands there. The texts are as large at every zoom or grow slower than the plan, so more appear when you zoom in. During a drag none comes, goes or jumps. A truss has its name once, along it, never upside down, a ring in its middle; it gives way to the numbers, goes beyond the end of the truss, or is left out until you zoom in | `test_plan_labels.py` |
| A truss or another stage element on plan and plot | in its true size, over the outside of its lines (`gui/truss_drawing.py`). A truss has equal bays of about 0.5 m and lines that stay as wide at every zoom (2 px on the screen, 0.3 mm on paper); bays that would blur are left out. A backdrop is a rectangle of the same line. The grid is 1 px at every zoom, so it stays behind them. The library tile keeps the picture | `test_truss_drawing.py` |
| What stands at a lamp on the plot | the letters of its groups and its number (or name), below them address, layer (L1) and height. Number and address are bold, names are not. A long name keeps its end ("Front P… 12") | `test_plot_texts.py`, `test_plot_truth.py` |
| Where a text stands on the plot | on white ground, on nothing that is drawn: no text, lamp, outline, mark or line, hardly ever on a truss or across the edge of a riser (`gui/plot_texts.py`). Below its lamp, else above or beside it, else further away with a thin line that crosses no lamp, text, number of a stack or other line. The text of a lamp also gets a line where another lamp would be nearer to it, or it is left out. Without room the letters go first, then height and layer, then the name, the address last | `test_plot_texts.py` with `tests/plot_check.py` |
| A lamp without all of its text on the plot | said in bold in the title row: "No room for a label: 3 lamps", "Label not complete: 12 lamps". Never in silence. These numbers come first in the row and are never cut: a long name after them is shortened, then the row gets smaller | `test_plot_texts.py` |
| The size of a text on the plot | in `tm` (`Sheet`): a millimetre at A4, 1.2 at A3, 1.4 at A2. At a lamp 2.8 number, 2.5 name and address, 2.2 the rest; no text is below 2.1, whole pixels are rounded up. A page is laid out at 300 dpi whatever the picture has, so PDF and PNG say the same. All room for texts is measured, never assumed: fonts differ between systems | `test_plot_texts.py` |
| The scale of the plot | the largest usual one that fits (1:20, 25, 40, 50, 60, 75, 80, 100 ...), true on the paper to 0.1 mm. The scale bar is always at the foot of the legend | `test_plot_page.py` |
| Sides and distances on the plot (not on the plan) | as the performer sees them: STAGE RIGHT is at the left of the page. Numbers count from the dashed centre line (CL) to both sides and from the front edge to the back, negative in front of it. A truss says how far its middle is from both, a corner its joint: "D 5.5 m · SR 2 m" | `test_plot_page.py` |
| A bar on the plot | its length and depth from the fixture file at the scale of the page, turned and looked at from above (`utils/fixture_size.py`), no side below 2 mm; an upright one is its foot. Other lamps are a symbol of at least 4 mm. The plan keeps its symbols | `test_plot_page.py`, `test_fixture_size.py` |
| Where the light goes on the plot | an arrow out of the symbol (a thin line without a head belongs to a text), none for straight down or up. A lamp that stands has a second edge. Both work in black and white | `test_plot_page.py` |
| A lamp under another one on the plot | when less than half of it can be seen, its edge is drawn dashed on top, and its text always has a line. All arrows are drawn over the symbols | `test_plot_texts.py` |
| Risers, amps and the like on the plot | their picture with grey lines of 0.2 mm, whatever their size | `test_plot_page.py`, `test_truss_drawing.py` |
| Several lamps in one place on the plot | the symbol of the top one with their number in a black box at the first corner where it hides nothing, and a table from the top down: height, a small lamp with its arrow when they do not all hang and shine alike, group, number or name, address. The rule for one place is that of the plan (`free_places.stacks_of`) | `test_plot_page.py` |
| A group on the plot | a letter in a box in its colour, the same at the lamp and in the legend, by the order of the names. The box keeps it apart from number and address. No I and no O | `test_plot_page.py` |
| The legend of the plot | lamp types, groups, layers, what is not shown, and the signs that are on this page. It gets more columns before anything is left out, then a list ends in "and 12 more". A long name is shortened in its middle, never its count | `test_plot_page.py` |
| The title block of the plot | at the left show and page number in the heading ("2 / 4", only when there are several), below it stage size, scale and number of lamps, then in bold what the page leaves out, never longer than its row. At the right, beside them, version with date, contact, venue and file (`gui/plot_title.py`): version and contact are bold, whoever holds two prints looks for those. What has no room there gets rows below over the whole width, and so do the notes; those are a list in the legend when the drawing gets larger by it. An empty field is not there and takes no room; without a version the date stands with the scale. A long entry has two rows, then "…"; notes have three and are all on the last page | `test_plot_venue.py`, `test_plot_title.py` |
| Something far in front of the stage on the plot | at the lower edge in the row of AUDIENCE, below a line with a break and "Further away, not to scale" (`gui/plot_far.py`), its side true, its distance written beside it: "FOH desk, 16 m from the front edge". Several without room beside each other are numbered boxes with a list below: "2 Camera, 12 m, SR 0.5 m". Never a lamp or a truss, and only when the scale gets larger by it | `test_plot_venue.py` |
| The lamp types on the plot | symbol, maker and model with their number, below it mode, channels, power and weight ("14 Channel · 14 ch · 100 W · 4.6 kg"). With several types each has a small letter in its lens, on the drawing and in the key; a lamp under another one, and a stack of several types, have it in a circle in their text. Groups have capitals in a coloured box, so the two are not mixed up. What the fixture file does not say is left out, and "no fixture file" or "unknown mode" is said. Without room they are on page 2 and the legend, or the title, says so | `test_plot_venue.py` |
| The patch pages | A4, one table for each universe by address (`gui/plot_patch.py`). No row is cut, a column nobody has anything in is left out, heading and column names come again on each page, and the foot of each page explains SR, SL, depth and height. "!" is an address used more than once or past channel 512, "*" a number of channels from the project; both are explained above the table, not by colour. First the names the plot had no room for, at the end the sums, and weight and power of the lamps on each truss | `test_plot_venue.py`, `test_patch_list.py` |
| Marks on the plot | only on request, then with a line in the legend | `test_plot_venue.py` |
| The export of the plot | one window (`gui/dialogs/stage_plot_dialog.py`), one button that opens it (PLOT STAGE) and the entry in File. What is on the pages at the left, the title block at the right, the file below. A tick with nothing to act on is off and grey, and has the user's choice again when it has. It stays open after the export: a line says what was written, "Open file" beside it, and Cancel is called Close while nothing would be lost. While it exports the whole window is off, and what is clicked then goes nowhere. The ending of the file follows the format | `test_stage_plot_dialog.py`, `test_german_dialogs.py` |
| Selecting and lighting up a stage element | a frame along its edge, turned with it, around both arms of a corner and both sides of a ring. A click hits the same area, not the hole or the open side; a tower has a wider edge, because the symbol of a lamp on it is larger than the tower. A frame drawn with the mouse takes an element only when it goes all around it, a lamp as soon as it touches it | `test_truss_drawing.py`, `test_element_panel.py` |
| The page of a stage element | with elements and no lamps selected it takes the place of the page of a lamp in the Stage panel (`gui/element_panel.py`): name, X, Y, height (trusses, towers), angle in degrees, the sizes in the words of the size dialog, layer, and the lamps on a truss, one click on which selects it. Several show what they share, and sizes only when they are of one kind. A field has no rule of its own, it calls what the menu calls. With lamps selected too it is the page of the lamps ("4 fixtures · Truss 1"), and X and Y are for all | `test_element_panel.py`, `test_720p_layout.py::test_the_page_of_an_element_fits` |
| The height of a mark | with marks and nothing else selected one field takes the place of the page of a lamp, 0 to 30 m like a truss; an older height outside of that stays. In the list a right-click asks for it. The list names it like that of a layer, the plan below the name; plan, movement dialog and Live tab write it alike, one decimal, two when it has them (`height_text`) | `test_stage_undo.py` |
| Lock elements | a switch in the strip and in the menus of the plan, `cta-outline`, checked while on. Clicks and frames go through all elements, trusses still catch lamps, nothing is dimmed. A way of looking at the plan: not saved, no undo step, off for another project. A click on one says in the status bar why nothing happens; a new element stays free until something else is selected | `test_element_panel.py` |
| A try to edit a locked song | a note beside the mouse, "Song is locked · click LOCK at the top to unlock", and the LOCK button filled with the accent for the 4 seconds it stands; the status bar says it too. Never a message box, one note however often it is tried, it takes no click. Selecting is allowed: a click on a block says nothing, a drag does. Controls that are off answer a click as well. A menu that would edit has the sentence as its first line, in the normal text colour, and its editing entries are off (`timeline_ui/locking.py`) | `test_song_lock.py` |
| The menu of several elements | only what is for all of them; the entry to delete names their number. "Assign to Layer" has a tick at the present layer, for lamps too, when all that will move is on it | `test_element_panel.py` |
| The size of a stage element | one dialog in the words of its kind (`gui/dialogs/element_size_dialog.py`): Length, Arm length, Diameter, Profile and Height, else Width and Depth. The menu entry has the same word. When OK would change more than what was typed (an oval gets round), a line above the fields says so | `test_truss_metal.py` |
| A place or a number that several selected fixtures share | the number, or "-" when they differ; what is typed is for all. Their X and Y count with Enter or on leaving the field, not digit by digit, and Esc takes the typing back. A click selects the "-", so that it never becomes a minus (`gui/widgets/place_field.py`, also for a size, a height, an angle) | `test_stage_arrange.py`, `test_element_panel.py` |
| Several rows of the fixture table | the inspector is for all of them: "4 fixtures" as title, universe, mode, primary group and role change for each, "-" where they differ; name and address are off. With several models an entry of the mode box also names the model. A new mode or universe gives free addresses (`utils/repatch.py`) or changes nothing, and the status bar says what else happened: new addresses, fixtures left alone, no room. The arrows of the universe go past one without room. The wheel changes a field only when it has the focus (`gui/widgets/wheel_needs_focus.py`). In a low window the inspector scrolls, not its two buttons | `test_several_fixtures.py`, `test_repatch.py` |
| Delete and Duplicate in the fixture table | for all selected rows, by button, menu, Del and Ctrl+D while the table has the focus and no cell is edited. Delete asks once, with the name or the number. Copies stand beside their originals (`free_places.place_copies`). Copies and added fixtures are selected, and the table has the focus afterwards | `test_several_fixtures.py` |
| The search in the fixture browser | word by word in any order, without regard to case and hyphens, in the real maker, model and type (`utils/fixture_names.py`). Joined words count too ("movinghead"). Without a hit a `hint-box` with `answer="true"` in place of the list says so and what to try. What the search hides is not selected, the only hit is. Up and Down choose in the list while the cursor stays in the field. One row for each maker and model: the file the app uses | `test_fixture_browser.py`, `test_fixture_names.py` |
| The status of a universe | READY with the green dot only for ArtNet with an IP address and on the number entered, which is what the app sends; CHECK when the address is none or another number is sent, with the reason as tooltip; EXPORT for E1.31 and DMX USB, UNSET without a destination, all three with the grey dot. The words have to fit in 57 px, in German too. "QLC+ export only" stands below the type of the card and above the choice of types. In a small window the destination is cut, not the status | `test_configuration_tab.py` |
| Keys on the plan (arrows, Ctrl+A, Ctrl+D, Delete) | only while the plan has the focus, never as a shortcut of the tab: fields and lists need the same keys. No key scrolls the plan, and with nothing selected the arrows do nothing. The menu key opens the menu of what is selected. A menu shows the key of its entry, the tooltip of FIT VIEW lists all. They are for elements as for lamps; a truss takes its lamps along, and one that is selected with it moves and is copied once. Delete is for elements and marks, never for lamps: those are deleted on the Fixtures tab | `test_stage_arrange.py`, `test_element_panel.py` |
| An entry of a menu that does nothing now | `text_disabled`, for all menus from the theme | none |
| Something new comes without a place | a free one beside the others, never on top of them (`utils/free_places.py`) | `test_free_places.py` |
| Something is missing on the stage plot | bold in the title row: "Not shown: Front Truss (16 lamps)", and in the legend | `test_plot_truth.py` |
| A decimal number | `DecimalSpinBox`, asked for in a dialog of its own `decimal_spin_box.get_double`: both take 8.5 and 8,5 on every system. Never `QDoubleSpinBox` or `QInputDialog.getDouble` | `test_decimal_fields.py` |
| A length in metres in a panel | `MetreSpinBox`: a `DecimalSpinBox` that shows 12 without zeros | `test_stage_shows_truth.py` |
| A caption above a group of controls | `MicroLabel`; as a strip in a `section-caption` | none |
| A status line at the bottom of a tab | `StatusLabel`: ends in "…" where the window ends, the whole text in the tooltip, what is wrong in front | `test_large_rig_layout.py` |
| Caption and value | `gui/widgets/stat_tile.py`: `stat-tile` with `stat-caption` and `stat-value`. A value that can be typed over is a field with the role `stat-value`: a line below it, arrows at its right | none |
| A small tag | `Chip` (neutral, warning, error, accent) | none |

## Icons

Line SVGs in `resources/icons/`: 16x16, stroke 1.5, `currentColor`, drawn with
`line_icon` or `shell_icon` (`gui/icons.py`). Check: `test_icons.py`, which has
the list of files. Arrows and ticks of the standard controls are generated from
the tokens (`scripts/generate_theme_marks.py`).

Text glyphs that may stand for an icon: `+` add, `-` or `×` delete, `↓` opens a
menu, `→` leads to, `✓` done. No emoji. Check: `test_guide_lint.py` [glyph].

## Wording

| Word | Means |
|---|---|
| Project | the file (.lms). Never "configuration" |
| Show | the setlist: all songs in their order |
| Song | one entry of the show with its timeline |
| Part | a section of a song: verse, chorus |
| Lane | a row of the timeline that drives groups or fixtures |
| Block | a stretch on a lane: an effect, or dimmer, colour, movement, special in it |
| Mark | a named point on the stage |
| Universes, Fixtures, Stage, Structure, Timeline, Live, Auto, MIDI | the tabs. A message names them like this |

| Rule | Check |
|---|---|
| The words above, British spelling (colour, centre, analyse), one label per action, no single `&` | `test_ui_wording.py` |
| A tab named in a message exists | `test_ui_wording.py::test_messages_name_tabs_that_exist` |
| "Visualizer" keeps its z: it is the name of the program | `test_ui_wording.py` |
| CAPS for buttons in strips, consoles and chips; sentence case in dialogs, menus, forms and messages | tabs: `test_button_typography.py`; dialogs and menus: none |
| "..." when a dialog follows and the user has to choose something in it | none |
| " · " separates, no em-dash | none |
| Every string is a literal `translate` call with a German entry | `test_i18n_coverage.py` |

### German

Keep it short, without "Bitte" where an instruction will do, and without
addressing anybody: "Zuerst einen Song auswählen." Only the About text
speaks to the reader, and it says du.

| Rule | Check |
|---|---|
| Lighting and music jargon stays English: Fixture, Dimmer, Strobe, Flash, Beam, Truss, Release, Hold, Clear, Play, Stop, Speed, Beat, Yaw, Pitch, Roll, DMX-Output | `test_ui_wording.py::test_german_keeps_the_jargon` |
| A stage layer is a Layer. Ebene is only the plane a movement runs on | same |
| A mark is a Marker, as on a grandMA; the intensity FX are Dimmer-FX | same |
| Autogenerate is "Autogen", with or without caps | same |
| Tabs: "im Tab Bühne", not "im Bühnen-Tab" | same |

## Not there yet

Leave these or fix them; do not copy them.

- **Tables:** six of eight do not use `apply_modern_table_style`: the GDTF
  share pane, the three of the CSV wizard, the movement conversion and the
  universe table on Auto.
- **Emoji:** the category icons of the riff library (`riff_browser_widget.py`).
- **Glyphs:** `◀ ▶` in the riff library where the other panes use the chevron
  icon, `X` for removing a queue entry on Live, `▸ ● ○ ◐` as state marks.
- **Caps in dialogs:** GENERATE and CANCEL (with the `cta` roles), CONVERT,
  CONNECT, DOWNLOAD, the buttons of the venue pre-flight, CLOSE in About.
- **Button rows not from the helper:** the render dialog (Cancel shows only
  while it renders), the CSV wizard (Back and Next), the generator, the
  morph screen and the movement conversion.
- **English in the German app:** the report of a morph (`utils/morph`), whose
  sentences are also written to a file.
- **Title Case** in menus and some buttons: "Add Layer", "Delete Fixture",
  "Continue Anyway".
- **Tooltips:** M and S of a lane have none.
- **Off the spacing scale:** 1, 3, 5, 7, 9, 13, 15, 18, 28, 30, 32, together
  5 %.
- **Theme tokens:** `ink_on_fill` in the morph patchbay is a third ink next to
  the two of `ink_on`.
