# Stage setup: what the walk found and what to build (v1.6)

Status: stages 1 to 4 built on 2026-12-24, stages 5 and 6 on 2026-12-25, stages 7 to 10 on 2026-12-26, stages 11 and 12 on 2026-12-27. All 12 are built. A finishing round on 2026-12-27 did most of the small rest; what is left is at the end of stage 12. Four walks through the running app (project setup, trusses, layers, plot), each repeated by a second checker. Branch `v1.6-stage-refinement` at `d48c904`.

## The answer

1. The basic path works: adding 20 lamps, grouping, saving, docking by dragging and the plot of a small rig were all fine. What spoils it is editing by mouse on the plan.
2. Fix first: a mere click can hang a lamp on a truss, a right-click can change the wrong lamp, and deleting a rotated or shortened truss crashes the app. These repairs are small.
3. The printed plot can mislead a venue: wrong heights, side lamps pointing outwards, lamps in front of the stage missing, and "Exported" when no file was written.
4. The largest gaps are undo, moving several lamps at once, and spreading lamps along a truss. Undo comes first, because the other two change many lamps in one go.
5. Proposal: 12 stages, each committed with tests. After stages 1 to 4 the setup can be trusted. Stages 5 to 7 make it quick. The rest is comfort and paper.

## Decided by the user (2026-12-24)

1. A lamp of another layer is hung on a truss when it is really dragged there. Holding Alt lets it pass. While a layer is active, only the trusses of that layer catch lamps.
2. A truss has its own height. The layer is only for showing and hiding. Old projects take the height from the layer.
3. The plot leaves out hidden layers and names them in a line such as "Not shown: Front Truss (16 lamps)". A tick box "Include hidden layers" prints them.
4. When a truss gets shorter, lamps that no longer fit move to the new end, and the app says how many.

Decided on 2026-12-26 (questions 5, 8, 9 and 6 below):

5. A tower gets a height, and each lamp on it keeps its own height between the floor and the top. A straight truss stays lying.
6. The drawing has one bay every 0.5 m and a profile of 0.3 m. It is only the drawing, not the stock lengths.
7. The row of layer buttons becomes one drop-down. The key L stays (question 9).
8. Lamps are numbered from 1 on each truss, left to right as seen on the plan. Every number can be edited, is stored, and stays when the lamp is moved (question 6).

Decided on 2026-12-27 (question 7):

9. On the plot, stage left and right are named as the performer sees them, facing the audience, and depth is measured from the front edge. On the plot only: the Stage tab keeps counting from the middle.

Decided on 2026-12-27 (question 10, and what stage 11 left open):

10. The venue gets first model, mode, channels, address and height of the lamps. Then a title block with show, venue, name with phone or mail, version and notes, saved in the project. Empty fields are not printed. Power and weight only where the fixture file has them.
11. An FOH desk far in front of the stage does not shrink the drawing. It stands at the edge of the page with its true distance written beside it.

## Findings

Worst first: 1 to 18 are high, 19 to 46 medium, 47 to 56 low. Size: S small, M medium, L large.

| No. | What you notice | Size | Kind |
|---|---|---|---|
| 1 | Deleting a truss after rotating or shortening it crashes the app | S | bug |
| 2 | A mere click hangs a lamp on the truss above it, or takes it off | S | bug |
| 3 | Hidden and locked trusses still catch lamps | S | bug |
| 4 | Right-click changes the selected lamp, not the thing under the mouse | S | bug |
| 5 | The plot says "Exported" although no file was written | S | bug |
| 6 | Side lamps point away from the stage, on the plot and on the plan | S | bug |
| 7 | Heights are missing on the plot, and some are wrong | M | bug, missing |
| 8 | Lamps in front of or beside the stage are missing on the plot, but counted | M | bug |
| 9 | Rotating or shortening a truss leaves its lamps in the air | M | bug |
| 10 | The panel and the layer list keep old values | S | bug |
| 11 | Nothing on the Stage tab can be undone | L | missing |
| 12 | A click often hits the neighbour, and a truss with lamps cannot be grabbed | S | bug |
| 13 | A truss or lamp jumps to the mouse when it is grabbed | S | bug |
| 14 | Several selected lamps do not move together | M | bug |
| 15 | New lamps lie in one pile in the middle | M | clumsy |
| 16 | No align, no spreading along a truss, no typed X and Y, no arrow keys | L | missing |
| 17 | Many layers make the window wider than the screen | M | bug |
| 18 | Texts on the plot cover each other or run off the paper | M | looks |
| 19 | Trusses are drawn too short and stretched | M | bug, looks |
| 20 | A truss, its lamps and its layer drift apart | M | bug |
| 21 | Switching Snap to grid on moves all lamps | S | bug |
| 22 | Locked lamps still react, and lamps above each other cannot be reached | M | bug, missing |
| 23 | Nothing shows that a lamp will dock or is docked | M | clumsy |
| 24 | Towers, corners and circles take lamps in the wrong places | M | bug, missing |
| 25 | With an active layer, new or just moved things are locked at once | M | clumsy |
| 26 | Nothing shows that a layer is hidden | M | clumsy |
| 27 | The plot prints lamps of hidden layers without their truss | S | bug |
| 28 | Stage elements have no panel, no keys and no copy | M | missing |
| 29 | Delete and Duplicate on the Fixtures tab use only the first lamp | M | bug |
| 30 | The DMX mode can only be changed lamp by lamp | M | clumsy |
| 31 | The 3D preview opens as a thin strip | S | bug |
| 32 | The first step on the start screen does nothing | S | bug |
| 33 | Universes start as E1.31 and say READY, but the app sends ArtNet | S | bug |
| 34 | Typing 8.5 as stage width gives 85 m | S | bug |
| 35 | The drawn grid is not the grid lamps snap to | S | bug |
| 36 | Names on the plan are cut and lie on each other | M | looks |
| 37 | There is no empty new project | S to M | missing |
| 38 | The fixture search does not find "retro flat" | S to M | bug |
| 39 | The plot does not say lamp type, mode or channels, and there is no patch list | L | missing |
| 40 | Lamps above each other are one symbol on the plot | M | looks |
| 41 | Hanging and standing lamps look the same on the plot | M | looks |
| 42 | Bars do not have their real length | M | looks |
| 43 | Odd scales such as 1:49 and 1:78 | S | clumsy |
| 44 | Lamps have no number | M | missing |
| 45 | The title block has only file name, size, scale and date | M | missing |
| 46 | No centre line, no stage left and right, no dimensions | S to M | missing |
| 47 | Truss and layer names differ, and a deleted truss leaves its layer | S | clumsy |
| 48 | Small layer annoyances | S | clumsy |
| 49 | Wrong words for truss sizes | S | looks |
| 50 | Zoom is lost when the window changes size | S | clumsy |
| 51 | A turned hanging lamp counts as "Custom" | S | looks |
| 52 | The scale bar or the legend runs off the page | S | bug |
| 53 | Group colours fail in black and white | S | looks |
| 54 | Text on the plot is small, also on large paper | S | looks |
| 55 | The export dialog helps little | S | clumsy |
| 56 | Marks for aiming are printed without explanation | S | looks |

## The findings one by one

"From" names the entry in the logs of the walk. Where a statement was only read in the code or not checked, the text says so.

### 1. Deleting a truss after rotating or shortening it crashes the app

**Done in stage 1 (2026-12-24).**

High, size S, stage 1. From: truss-1.

- **Steps:** Truss of 8 m. Right-click, rotate by 45 degrees (or shorten to 3 m), then Delete element. The app dies at once or a moment later. Unsaved work is lost. Lengthening, or deleting an unchanged truss, is safe.
- **Cause:** `gui/stage_items.py:838`, `:840`, `:770-772` and `:867` change the shape first. `prepareGeometryChange()` comes only at `:880`, so Qt keeps old entries that point at a deleted item.
- **Fix:** Call `prepareGeometryChange()` before every change of rotation, size or label, in one setter. The checker tried this for the rotation and the crash was gone. Upright and turned bars follow the same pattern (`gui/stage_items.py:94`, `gui/tabs/stage_tab.py:2689`). That part is read from the code, no crash was seen. A small offscreen test did not show the crash, so the test must check the scene index or use the desk tests.

### 2. A mere click hangs a lamp on the truss above it, or takes it off

**Done in stage 1 (2026-12-24).**

High, size S, stage 1. From: setup-5, truss-2, layers-1.

- **Steps:** A lamp stands on the floor under a truss. Click it once without moving the mouse. It jumps to 4 m, changes its layer and is docked. After the truss was rotated or shortened, a click undocks lamps. A floor lamp cannot stay under a truss.
- **Cause:** `gui/stage_items.py:162`: every mouse release calls `handle_fixture_drop` (`gui/StageView.py:606`), moved or not.
- **Fix:** Remember where the press was. Move and dock only after the usual drag distance. The guard is needed in `mouseMoveEvent` too, not only at the release.

### 3. Hidden and locked trusses still catch lamps

**Done in stage 1 (2026-12-24).**

High, size S, stage 1. From: layers-2, truss-15.

- **Steps:** Hide the layer Truss 1. Drag a lamp to where the truss is. The lamp docks to the invisible truss and vanishes from the plan. With Ground as the active layer, a click on a Ground lamp under the dimmed truss also moves it to the truss and locks it.
- **Cause:** `gui/StageView.py:584` (`_truss_item_at`) checks neither visible nor dimmed.
- **Fix:** Skip hidden and dimmed trusses. Do it together with 2 and 20. Otherwise a lamp that is still docked to a skipped truss would be undocked by the drop.

### 4. Right-click changes the selected lamp, not the thing under the mouse

**Done in stage 1 (2026-12-24).**

High, size S, stage 1. From: setup-18, truss-12, layers-13.

- **Steps:** Select a strobe. Right-click a moving head, Set Orientation, Standing, Apply. The strobe changes, the head does not. With a lamp selected, a truss menu cannot be opened at all. After hanging a lamp it is always selected, so this is the normal case.
- **Cause:** `gui/StageView.py:1192`: the menu looks at the selection first.
- **Fix:** Look under the pointer first. If that item is not selected, select it and show its menu. If it is one of several selected lamps, keep the whole selection.

### 5. The plot says "Exported" although no file was written

**Done in stage 4 (2026-12-24).**

High, size S, stage 4. From: plot-1.

- **Steps:** Save the plot to a folder that cannot be written. The app reports success, but there is no file. Over a write-protected old PDF it also reports success and the old plot stays. With a simulated full disk the PDF is cut off and unreadable.
- **Cause:** `gui/stage_plot.py:134` (`render_pdf`): the painter fails without an exception and nobody checks.
- **Fix:** Check that `begin()` is True. Paint into memory, write the bytes to a temporary file, then swap it in. Checking `end()` alone is not enough, it said True for the cut-off file. The branch many-universes has an `atomic_write` in `config/models.py`. It is for text today and could learn bytes.

### 6. Side lamps point away from the stage, on the plot and on the plan

**Done in stage 4 (2026-12-24).**

High, size S, stage 4. From: plot-6.

- **Steps:** Open theatre_static or festival_mainstage. The lamps on the side booms have their tick pointing outwards. The 3D view shows them shining inwards, which is right.
- **Cause:** `gui/stage_plot.py:53` (`plot_fixture_angle`) and `gui/stage_items.py:402` (`_paint_rotation`) use yaw + 90. Right is yaw - 90. They agree only at yaw 0 and 180. `tests/unit/test_fixture_direction.py` pins the wrong formula.
- **Fix:** One shared function for both, taken from the 3D orientation (`utils/orientation.py:125`, `fixture_rotation_matrix`). Bars have their own fault: a hanging bar turned by 90 degrees is drawn as if not turned (`gui/stage_items.py:15`). This was calculated, not seen in the window. The tests must compare the drawing with the 3D direction. For moving heads the tick is the side the base faces.

### 7. Heights are missing on the plot, and some are wrong

**Done in stage 4 (2026-12-24).**

High, size M, stage 4. From: plot-3.

- **Steps:** Plot any demo: no lamp has a height. Put a lamp of the layer "Front Truss (2.6 m)" to 4.5 m: the paper still says L1, so 2.6 m.
- **Cause:** `gui/stage_plot.py:373` (`_draw_fixtures`) prints only address and layer mark. `:220` never reads the truss height.
- **Fix:** Print "H 4.5 m" at each lamp that hangs free or differs from its layer, and the height beside each truss.

### 8. Lamps in front of or beside the stage are missing on the plot, but counted

**Done in stage 4 (2026-12-24).**

High, size M, stage 4. From: plot-2.

- **Steps:** In club_band drag a lamp 1.5 m in front of the stage edge and plot. It is not on the page. Title and legend still count it. There is no warning. The same happens to a FOH desk.
- **Cause:** `gui/stage_plot.py:176` (`_paint`) takes the scale from the stage size only.
- **Fix:** Fit the page to the stage plus all lamps and elements that are printed. Later, perhaps a shortened FOH distance with a mark.

### 9. Rotating or shortening a truss leaves its lamps in the air

**Done in stage 2 (2026-12-24).** The sign guessed below was wrong: yaw grows with the angle of the truss, checked against the 3D view.

High, size M, stage 2. From: truss-7.

- **Steps:** Hang lamps, rotate the truss by 45 degrees. The lamps stay in the old line but still count as docked. After shortening from 8 to 4 m a lamp hangs 1 m beyond the end.
- **Cause:** `gui/stage_items.py:837-844` changes only the truss. Only a drag calls `move_docked_fixtures` (`gui/StageView.py:654`).
- **Fix:** Work out each lamp's place along the truss before the change and put it back there after it. Turn the lamps along. The sign of that turn is most likely the opposite of the truss angle. It is read from the code and must be checked in 3D (`docs/coordinate-frames-and-orientation.md`). For lamps beyond a new end see question 4.

### 10. The panel and the layer list keep old values

**Done in stages 2 and 3 (2026-12-24).**

High, size S, stage 3. From: truss-9, setup-9, layers-7, truss-16, layers-8.

- **Steps:** Drag a lamp from 0.5 m onto a truss at 4 m. The panel still says 0.50 and "No layer". One click on the up arrow of Z-Height puts the lamp to 0.6 m. X and Y stay old after a drag too. After Truss Height 5.5 the layer button and the list still say 4 m.
- **Cause:** `gui/tabs/stage_tab.py:1447`: the panel is filled only when the selection changes. `:1370` uses `fixtures_changed` only for the 3D views. `gui/StageView.py:663` tells nobody that a layer changed.
- **Fix:** Refresh the panel and the group rows on `fixtures_changed`, collected by a short timer. Check first that the signal is sent during a drag. Add a signal for changed layers. Redraw the lamp after a drop, because its own label can stay old.

### 11. Nothing on the Stage tab can be undone

**Partly done in stage 1 (2026-12-24):** Ctrl+Z outside the Timeline tab does nothing and says so. On the morph screen it belongs to the patchbay.

**Done in stage 5 (2026-12-25)**, for the Stage tab and for Delete and Duplicate on the Fixtures tab.

High, size L, stage 5. From: setup-3, truss-8, layers-3.

- **Steps:** Move, rotate, dock or delete anything, press Ctrl+Z. Nothing comes back. Deleting on the Fixtures tab is the same. Worse: if the timeline has undo steps, Ctrl+Z on the Stage tab takes back a timeline edit that you do not see. The checker tried this with a stand-in step.
- **Cause:** `gui/gui.py:869`: the only undo list belongs to the timeline, and its shortcut works everywhere.
- **Fix:** Stage 1: Ctrl+Z outside the timeline does nothing and says so. Stage 5: the stage gets its own undo list. One step per drag or dialog keeps the stage part of the project (lamps, layers, elements, marks) before and after. The lock of the timeline stays as it is.

### 12. A click often hits the neighbour, and a truss with lamps cannot be grabbed

**Done in stage 1 (2026-12-24).**

High, size S, stage 1. From: setup-1, truss-3, layers-12.

- **Steps:** Eight PARs 1 m apart. A click on the centre of PAR 1 picks PAR 2. With four lamps 2 m apart on an 8 m truss, no point of the truss can be hit. Dragging "the truss" pulls a lamp off.
- **Cause:** `gui/stage_items.py:94`: the box for the text is at least 2 m wide and counts as the lamp, because there is no `shape()`. A rotated truss (`:677`) reacts in its whole square.
- **Fix:** Give lamps a `shape()` with the symbol only, following the angle of bars. Give elements a `shape()` with the rotated body plus a few pixels. This also repairs the wheel zoom over labels.

### 13. A truss or lamp jumps to the mouse when it is grabbed

**Done in stage 1 (2026-12-24).**

High, size S, stage 1. From: truss-4, setup-14.

- **Steps:** Grab an 8 m truss near its end and pull it 1 m forward. It also moves 3.5 m sideways, with its lamps. A lamp jumps up to 10 cm when snap is off.
- **Cause:** `gui/stage_items.py:751-755` and `:142-151` put the centre at the mouse position. Marks do so at `:547-551` with snap on.
- **Fix:** Keep the distance between mouse and centre from the press. One shared helper for lamps, elements and marks.

### 14. Several selected lamps do not move together

**Done in stage 6 (2026-12-25).**

High, size M, stage 6. From: setup-2, truss-10.

- **Steps:** Draw a frame around 8 PARs and drag one. Only that one moves. Hanging 8 lamps takes 8 drags.
- **Cause:** `gui/stage_items.py:131-158` moves only itself. Marks (`:543`) do so with snap on, elements (`:745`) always.
- **Fix:** The plan moves the whole selection by one common, snapped distance. At the release each lamp is checked for docking.

### 15. New lamps lie in one pile in the middle

**Done in stage 6 (2026-12-25).**

High, size M, stage 6. From: setup-6, truss-21.

- **Steps:** Add 20 lamps, open the Stage tab. All are at 0/0 and only the top one can be grabbed. A second click on a truss tile also puts the new truss exactly on the first one.
- **Cause:** `gui/tabs/fixtures_tab.py:2100-2102` and `gui/StageView.py:471-478` always use 0/0.
- **Fix:** Put a new set of lamps in a free row at the front edge. Put a new element beside the last one and select it. When trusses overlap, dock to the nearest one, not the oldest.

### 16. No align, no spreading along a truss, no typed X and Y, no arrow keys

**Done in stage 6 (2026-12-25).** The job takes 7 actions now.

High, size L, stage 6. From: setup-4.

- **Steps:** Eight PARs evenly on a 10 m truss take about 14 actions and mental arithmetic (count not repeated by the checker). Only the height can be typed, for one or many.
- **Cause:** Not built. Menu `gui/StageView.py:1192-1257`, keys `:1324-1355`. X and Y are plain labels (`gui/tabs/stage_tab.py:1196-1257`).
- **Fix:** In this order: number fields for X and Y, arrow keys and Ctrl+A, "Spread along truss" and align, duplicate with a distance.

### 17. Many layers make the window wider than the screen

**Done in stage 8 (2026-12-26).**

High, size M, stage 8. From: layers-4.

- **Steps:** Twelve layers on a festival rig: the window needs 2055 px. The panel, the 3D view and EXPORT are off a Full HD screen, on every tab. At 1280 px the limit is passed with the 7th truss.
- **Cause:** `gui/tabs/stage_tab.py:349` and `:2240`: all layer buttons stand in one row that cannot fold.
- **Fix:** One drop-down for the layers, with an eye and the height for each. Add a test at 1280x720 with 12 layers. This is a rule of the design guide.

### 18. Texts on the plot cover each other or run off the paper

**Done in stage 11 (2026-12-27).**

High, size M, stage 11. From: plot-5, plot-11, plot-18.

- **Steps:** festival_mainstage at A4: five pairs of truss lamps are printed over each other. In band_midsize the stage outline cuts through four addresses. Long names leave the page and lose their count.
- **Cause:** `gui/stage_plot.py:73` (`choose_label_rect`) tries only 8 places and knows no page edge. `:378` starts with an empty list, so outline, element names and AUDIENCE are not avoided.
- **Fix:** Measure the real text. Avoid all lines, texts and the page edge. Search further away and draw a thin line to the lamp. White background behind texts. Shorten long names but keep the count.

### 19. Trusses are drawn too short and stretched

**Done in stage 7 (2026-12-26).**

Medium, size M, stage 7. From: truss-5, truss-6, plot-8.

- **Steps:** An 8 m truss measures 6.7 m on the plan and on the plot. Lamps at its ends hang in the air. Every length has the same five diagonals, almost flat from 6 m on. A 10 m truss measures 8.3 m on paper that prints a scale.
- **Cause:** `gui/stage_items.py:710` and `gui/stage_plot.py:247` stretch one picture (`resources/stageplot/truss-straight.svg`) that has an empty margin.
- **Fix:** One shared function draws trusses in metres. Straight: number of bays = length / 0.5 m, rounded, so no odd rest piece. Corner: two arms. Circle: two rings with bays by arc length. Tower: a square with a cross. Line width fixed on the screen, in mm on paper. When zoomed out, draw fewer bays. The picture stays for the library tile. Other elements (a 6 m backdrop measures 5.2 m) need their margin taken off. Reference pictures change.

### 20. A truss, its lamps and its layer drift apart

**Done in stage 2 (2026-12-24).** In stage 1 already: another layer takes a lamp off its truss, in the menu and the panel.

Medium, size M, stage 2. From: truss-17, layers-9, layers-17.

- **Steps:** Set the layer of a truss to (none) or delete the layer. Truss Height then asks, takes a number and does nothing. A lamp dropped there gets no height. A docked lamp put on another layer keeps moving with the old truss.
- **Cause:** The height lives in the layer, not in the truss. `gui/StageView.py:663` returns silently. `gui/tabs/stage_tab.py:2501` counts only lamps before deleting. `gui/StageView.py:682` keeps `docked_to`.
- **Fix:** The truss gets its own height (question 2). Changing the truss height or layer takes the docked lamps along. Choosing another layer for a lamp undocks it, in the menu and in the panel. That last part goes into stage 1.

### 21. Switching Snap to grid on moves all lamps

**Done in stage 1 (2026-12-24).**

Medium, size S, stage 1. From: setup-13, truss-22, layers-10 (part).

- **Steps:** Untick and tick Snap to grid. Every lamp jumps to the next grid point, also locked ones and lamps on a slanted truss. No undo.
- **Cause:** `gui/StageView.py:699-703` calls `snap_all_fixtures_to_grid`. That hidden lamps move too was seen in one run and is plain in the code.
- **Fix:** The tick only affects the next drag. If wanted, a menu entry "Snap selection to grid" that leaves docked lamps out.

### 22. Locked lamps still react, and lamps above each other cannot be reached

**Partly done in stage 1 (2026-12-24):** a locked lamp has no edit menu, and a right-click reaches the lamp below it.

**Done in stage 8 (2026-12-26).**

Medium, size M, stage 8. From: layers-10, layers-11.

- **Steps:** With Top active, right-click a dimmed lamp: Set Orientation really turns it. With two lamps on one spot, a click always picks the same one, and the names are printed over each other. Ctrl+click, right-click and Shift+wheel hit the dimmed lamp on top.
- **Cause:** `gui/StageView.py:1192` and the Ctrl and wheel handlers use `itemAt()`, which returns the dimmed lamp. All lamps have the same drawing order.
- **Fix:** Draw higher lamps above lower ones. One helper finds the topmost lamp that is not dimmed. A second click goes to the next lamp below. The locked menu goes into stage 1, the rest into stage 8.

### 23. Nothing shows that a lamp will dock or is docked

**Done in stage 6 (2026-12-25).**

Medium, size M, stage 6. From: truss-11.

- **Steps:** Drag a lamp over a truss. Nothing changes until you let go. Afterwards a docked lamp looks like any other. The text "Truss 1" even stays when the truss is gone, because it names the layer.
- **Cause:** Docking is decided only at the release (`gui/StageView.py:606`).
- **Fix:** While dragging: light up the truss, put the lamp on its line, show the new height. A small hook sign on docked lamps. A status line "Hung on Truss 1 at 4 m".

### 24. Towers, corners and circles take lamps in the wrong places

**Done in stage 7 (2026-12-26).**

Medium, size M, stage 7. From: truss-13.

- **Steps:** A lamp in the empty middle of a circle counts as hung, also in the open corner of a corner truss. On a tower every lamp gets the same 4 m.
- **Cause:** `gui/StageView.py:584-604` tests the box for every kind. `:623` puts lamps on the line for straight trusses only.
- **Fix:** One function per kind for "nearest point of the truss". Towers have a height and keep the height of each lamp (question 5).

### 25. With an active layer, new or just moved things are locked at once

**Done in stage 8 (2026-12-26).**

Medium, size M, stage 8. From: truss-14, layers-14, layers-15.

- **Steps:** Make Ground active and click a truss tile. The new truss is dimmed and cannot be moved. A lamp pulled off the active truss is locked too. A copied lamp ignores the active layer. For a newly added lamp this is read from the code. The button ALL is the way out.
- **Cause:** `gui/StageView.py:480` and `:634`, `gui/tabs/fixtures_tab.py:2081`.
- **Fix:** A new truss makes its own layer the active one. A lamp just pulled off stays free until something else is selected. Lamps without a layer can be hung on the active truss. New lamps join the active layer. A copy keeps the layer of its original. Add a Layer column to the Fixtures table.

### 26. Nothing shows that a layer is hidden

**Done in stage 3 (2026-12-24).** Not in the separate 3D window.

Medium, size M, stage 3. From: layers-6.

- **Steps:** Hide a layer. Its button looks as before. In the 3D view of the Timeline the lamps are missing without a word. A click on their group selects nothing and says nothing. DMX goes on, but no text says so.
- **Cause:** `gui/tabs/stage_tab.py:2236` and `:2205` do not look at `visible`. `gui/StageView.py:1383` skips silently.
- **Fix:** A struck-out button and row, and a note on the plan and the 3D previews: "1 layer hidden, 4 lamps. DMX goes on."

### 27. The plot prints lamps of hidden layers without their truss

**Done in stage 4 (2026-12-24).**

Medium, size S, stage 4. From: plot-9, layers-5.

- **Steps:** Hide "Front Truss" and plot. The lamps are printed, the truss is not. Nothing says so.
- **Cause:** `gui/stage_plot.py:373` never asks `config.is_fixture_visible`. `:220` does check the layer.
- **Fix:** One rule for both, correct counts, and a line that names what is not shown (question 3).

### 28. Stage elements have no panel, no keys and no copy

**Done in stage 9 (2026-12-26).**

Medium, size M, stage 9. From: setup-17, truss-19, layers-18, truss-20 (part).

- **Steps:** Click a truss or riser: the panel says "No fixture selected". Delete and Ctrl+D do nothing. A selection frame does not catch elements. A frame that starts on a riser drags the riser. Turning works only in steps of 45 degrees, and only in the right-click menu.
- **Cause:** `gui/tabs/stage_tab.py:2576` and `gui/StageView.py:1183` look only for lamps and marks. `:1338` deletes only marks.
- **Fix:** A panel page with name, X, Y, height, length, depth, angle, layer and the lamps on it. Delete and duplicate, for a truss with or without new lamps. A switch "Lock elements". The menu ticks the present layer.

### 29. Delete and Duplicate on the Fixtures tab use only the first lamp

**Done in stage 10 (2026-12-26).**

Medium, size M, stage 10. From: setup-10, truss-20 (part).

- **Steps:** Select four PARs, press the Delete button. One is gone, without a question. The Delete key does nothing. Duplicate copies one lamp and puts it exactly on the original.
- **Cause:** `gui/tabs/fixtures_tab.py:2169-2178` and `:2247-2275` use a single row.
- **Fix:** Use all selected rows, ask with the number, add the key. Put a copy one grid step beside the original, along the truss if it hangs.

### 30. The DMX mode can only be changed lamp by lamp

**Done in stage 10 (2026-12-26).**

Medium, size M, stage 10. From: setup-11.

- **Steps:** Four pixel bars selected, mode set to 51 channels: only the first changes and then overlaps its neighbours. The browser always adds the first mode.
- **Cause:** `gui/tabs/fixtures_tab.py:2076`, `:2098` and `:1550-1560`.
- **Fix:** A mode box next to Quantity. Mode, universe and role for the whole selection, with free addresses found for all of them.

### 31. The 3D preview opens as a thin strip

**Done in stage 3 (2026-12-24).**

Medium, size S, stage 3. From: setup-7, layers-24.

- **Steps:** Start with fresh settings. About 20 px of the 3D view can be seen. Dragging the divider once repairs it for good.
- **Cause:** `gui/tabs/stage_tab.py:1113` and `:1178-1191`: no start sizes, no smallest height.
- **Fix:** About 40 percent of the column at the first start, at least 220 px where the window allows it. Check it at 1280x720.

### 32. The first step on the start screen does nothing

**Done in stage 3 (2026-12-24).**

Medium, size S, stage 3. From: setup-8.

- **Steps:** Start the app, click "Add a universe". Nothing happens. The same with any step whose tab was open last.
- **Cause:** `gui/gui.py:1317` only changes the tab number. It is already the current one, so no page is shown.
- **Fix:** Also call `show_pages`.

### 33. Universes start as E1.31 and say READY, but the app sends ArtNet

**Done in stage 10 (2026-12-26).**

Medium, size S, stage 10. From: setup-20.

- **Steps:** Add a universe, switch OUTPUT on. The card says E1.31 and READY. The app sends ArtNet to the whole network. An sACN node gets nothing. The made-up address 192.168.1.100 also counts as READY.
- **Cause:** `gui/tabs/configuration_tab.py:821` and `:95-101`, `utils/artnet/arbiter.py:66-87`.
- **Fix:** The branch many-universes already does part of this: it takes over the node of the universe before and warns about broadcast. Still open there: the very first universe, the mark "QLC+ export only" on E1.31 and USB, and READY for an address nobody typed. Build only that, after the merge.

### 34. Typing 8.5 as stage width gives 85 m

**Done in stage 3 (2026-12-24).**

Medium, size S, stage 3. From: setup-15.

- **Steps:** Type 8.5: the point is swallowed. A saved width of 10.5 is shown as 10, though the plan is right. When the stage gets smaller, lamps end up outside without a word.
- **Cause:** `gui/tabs/stage_tab.py:678-686` and `:1601-1602`: whole numbers only.
- **Fix:** Decimal fields for width and depth, and a hint such as "10 lamps are outside the stage".

### 35. The drawn grid is not the grid lamps snap to

**Done in stage 3 (2026-12-24).**

Medium, size S, stage 3. From: setup-16.

- **Steps:** At 0.25 m the lines drift away from the numbers. On an 11 m stage with a 1 m grid a snapped lamp sits in the middle of a square.
- **Cause:** `gui/StageView.py:893-904` rounds to whole pixels and starts at the left edge. Snapping (`:705-719`) counts from the centre.
- **Fix:** Draw the lines from the centre outwards, without rounding.

### 36. Names on the plan are cut and lie on each other

**Done in stage 9 (2026-12-26).** On the plot only the number instead of the name; its layout is stage 11.

Medium, size M, stage 9. From: setup-12, truss-23.

- **Steps:** "ga Bar 5 LED RGBW (" loses its number at the end. Rows of PARs cannot be read. The name of a rotated truss stands 3 m away from it, and on the plot it runs through the truss.
- **Cause:** `gui/stage_items.py:244`, `:277` and `:727-732`, `gui/stage_plot.py:258`.
- **Fix:** Show a short number and the address, the full name in the panel. Write the truss name once, along the truss, not at each lamp. Uses the number from 44, if you want it (question 6).

### 37. There is no empty new project

**Done in stage 10 (2026-12-26).**

Medium, size S to M, stage 10. From: setup-19.

- **Steps:** NEW PROJECT offers five finished rigs. An empty project exists only right after the start.
- **Cause:** `gui/gui.py:1742-1790` lists only the templates.
- **Fix:** "Empty stage" as the first entry, with width and depth. Also as File > New.

### 38. The fixture search does not find "retro flat"

**Done in stage 10 (2026-12-26).**

Medium, size S to M, stage 10. From: setup-21.

- **Steps:** "retro flat", "moving head" and "Hero Spot" find nothing. "retro-flat" works. All built-in lamps have the maker "custom_fixtures".
- **Cause:** `utils/fixture_library.py:450-466` uses folder and file names. `gui/dialogs/fixture_browser_dialog.py:166-170` compares the whole text.
- **Fix:** Show the real names. Search word by word in any order, also by type. Keep the stored names exactly as they are, including spaces at the end.

### 39. The plot does not say lamp type, mode or channels, and there is no patch list

**Done in stage 12 (2026-12-27).**

Medium, size L, stage 12. From: plot-4.

- **Steps:** Read the plot as the venue: no model, no DMX mode, no channel count. File > Export Fixture List writes them as CSV, but not in a form to print, and nothing on the Stage tab points to it.
- **Cause:** `gui/stage_plot.py:480` lists groups and layers only. `:134` never starts a second page.
- **Fix:** A key with symbol, model, mode, channels and count. Then patch pages sorted by universe and address. Reuse the data of `utils/fixture_io.py`.

### 40. Lamps above each other are one symbol on the plot

**Done in stage 11 (2026-12-27).**

Medium, size M, stage 11. From: plot-12.

- **Steps:** A side tower with lamps at 2, 4, 6 and 8 m prints one symbol with four names around it. Nobody can tell which address goes where.
- **Cause:** `gui/stage_plot.py:373` never compares positions.
- **Fix:** One symbol with a small list from top to bottom: height, name, address.

### 41. Hanging and standing lamps look the same on the plot

**Done in stage 11 (2026-12-27).**

Medium, size M, stage 11. From: plot-7.

- **Steps:** Floor beams and truss beams have the same symbol, and all ticks point to the back wall. Bars have their tick at the narrow end.
- **Cause:** `gui/stage_plot.py:53` reads only the yaw. The mounting is not used.
- **Fix:** No tick for lamps that shine straight up or down. Mark floor lamps. For bars take the beam direction from the 3D orientation.

### 42. Bars do not have their real length

**Done in stage 11 (2026-12-27).**

Medium, size M, stage 11. From: plot-19.

- **Steps:** Every bar is 11 mm long on paper, at any scale. An upright bar is drawn lying down. The plan also uses a fixed size.
- **Cause:** `gui/stage_plot.py:377`: fixed symbol size.
- **Fix:** Take length and depth from the fixture file, with a smallest readable size. An upright bar becomes a small square.

### 43. Odd scales such as 1:49 and 1:78

**Done in stage 11 (2026-12-27).**

Medium, size S, stage 11. From: plot-13.

- **Steps:** No scale ruler fits the paper.
- **Cause:** `gui/stage_plot.py:207`: the scale is whatever fills the page.
- **Fix:** Take the next usual scale: 1:20, 25, 40, 50, 60, 75, 80, 100, 200. Do it together with 18, because the drawing gets a little smaller.

### 44. Lamps have no number

**Done in stage 9 (2026-12-26).**

Medium, size M, stage 9. From: plot-10.

- **Steps:** There is only the long name. The names need the space that causes the overlaps in 18.
- **Cause:** `Fixture` in `config/models.py` has no field for it.
- **Fix:** A stored, editable number (question 6). A number worked out from the position would change with every move and no longer match a printed sheet.

### 45. The title block has only file name, size, scale and date

**Done in stage 12 (2026-12-27).**

Medium, size M, stage 12. From: plot-14.

- **Steps:** Nobody can see who made the plot, for which show and venue, and which version it is.
- **Cause:** `gui/stage_plot.py:262` and the dialog in `gui/tabs/stage_tab.py:1947` have no fields.
- **Fix:** Show, venue, name with contact, version and a line for notes, saved in the project.

### 46. No centre line, no stage left and right, no dimensions

**Done in stage 11 (2026-12-27).**

Medium, size S to M, stage 11. From: plot-20.

- **Steps:** Try to measure a position with the plot in hand. All grid lines look alike and depth counts from the middle.
- **Cause:** `gui/stage_plot.py:290`.
- **Fix:** A dashed centre line, side names, depth from the front edge, distance of each truss. Beware: the code calls +X "stage right", but with the audience at the bottom the performer's right is on the LEFT of the page. Do not copy the word from the code (question 7).

### 47. Truss and layer names differ, and a deleted truss leaves its layer

**Done in stage 2 (2026-12-24).**

Low, size S, stage 2. From: truss-18, truss-24, layers-22.

- **Steps:** Name a truss "Front Truss": the layer stays "Truss 2". Rename the layer: the next truss is a second "Truss 1". Deleting a truss with lamps does not ask and leaves the layer.
- **Cause:** `gui/stage_items.py:867`, `gui/tabs/stage_tab.py:2456`, `gui/StageView.py:554`. The last one is on purpose and pinned by `tests/unit/test_truss_docking.py:160`.
- **Fix:** Rename both together while they are equal, and handle a name that is taken. Ask before deleting a truss with lamps. Remove its layer when nothing else uses it.

### 48. Small layer annoyances

**Done in stage 8 (2026-12-26).**

Low, size S, stage 8. From: layers-16, layers-19, layers-20, layers-21, layers-23.

- **Steps:** L shows hidden layers again. Layers stay in the order they were made. The legend shows dashed lines that are not on the plan, and cuts texts. A wrong name in the layer dialog ends in silence. DEFINE... with ALL active edits the first layer.
- **Cause:** `gui/tabs/stage_tab.py:2350`, `:646`, `:980`, `:2403` and `:2294`. The cause of the cut legend text is only a guess.
- **Fix:** L skips hidden layers. Sort by height (this changes L1, L2 on the plot when a height changes). A legend that matches the plan. OK is off for an empty or used name. DEFINE is off with ALL.

### 49. Wrong words for truss sizes

**Done in stage 7 (2026-12-26).**

Low, size S, stage 7. From: truss-25.

- **Steps:** "Truss Length" of a corner asks for "Width", then a second dialog asks for "Depth". A circle can become an oval.
- **Cause:** `gui/stage_items.py:774-804`.
- **Fix:** One small dialog per kind: length, arm length, diameter, or profile and height.

### 50. Zoom is lost when the window changes size

**Done in stage 9 (2026-12-26).**

Low, size S, stage 9. From: setup-22.

- **Steps:** Zoom in, make the window 20 px narrower: the whole stage is back. Fit View leaves out lamps beside the stage.
- **Cause:** `gui/StageView.py:1030` and `:839`.
- **Fix:** Fit again only if you have not zoomed. Fit View includes everything placed.

### 51. A turned hanging lamp counts as "Custom"

**Done in stage 9 (2026-12-26).**

Low, size S, stage 9. From: setup-23.

- **Steps:** Turn a hanging head by 90 degrees: the dot turns grey. No legend explains the dots.
- **Cause:** `_find_matching_preset` in `gui/dialogs/orientation_dialog.py` compares the yaw too.
- **Fix:** Ignore the yaw for hanging and standing, keep it for walls. Explain the dots in the legend.

### 52. The scale bar or the legend runs off the page

**Done in stage 11 (2026-12-27).**

Low, size S, stage 11. From: plot-16, plot-17.

- **Steps:** club_band at A2: the scale bar ends at the paper edge. With 40 groups the layers and the scale bar are gone.
- **Cause:** `gui/stage_plot.py:528` never goes below 1 m. `:480` does not look at the page end.
- **Fix:** Allow shorter bars. Draw the scale bar at a fixed place. Put a long list into columns.

### 53. Group colours fail in black and white

**Done in stage 11 (2026-12-27).**

Low, size S, stage 11. From: plot-15.

- **Steps:** Nine groups become the same grey. Lamp names help in the demos.
- **Cause:** `gui/stage_plot.py:373`: the group is shown by colour only.
- **Fix:** A group letter at the lamp and in the legend.

### 54. Text on the plot is small, also on large paper

**Done in stage 11 (2026-12-27).**

Low, size S, stage 11. From: plot-21.

- **Steps:** About 6 pt at A4 and the same at A2. Judged on the screen, not on a real print.
- **Cause:** `gui/stage_plot.py:421` and `:256`: fixed sizes.
- **Fix:** Let the text grow with the paper, address in bold. Only together with 18.

### 55. The export dialog helps little

**Done in stage 12 (2026-12-27).**

Low, size S, stage 12. From: plot-22, plot-23.

- **Steps:** Two buttons with different names do the same. The paper size is forgotten. Landscape only. PNG chosen and a name without ending gives a PDF.
- **Cause:** `gui/tabs/stage_tab.py:1947`, `gui/stage_plot.py:44`.
- **Fix:** One button. Format, paper and direction in one dialog that remembers them. A button to open the file.

### 56. Marks for aiming are printed without explanation

**Done in stage 12 (2026-12-27).**

Low, size S, stage 12. From: plot-24.

- **Steps:** Orange crosses "Stage" and "Crowd" are on the paper of every demo show.
- **Cause:** `gui/stage_plot.py:444` and `:480`.
- **Fix:** A line in the legend and a tick box "Show marks".

## Why docking did not feel right in July

The snap itself is correct (truss-26). Everything around it gets in the way. The truss jumps when you grab it (13). Lamps cover it (12). A click alone docks (2). The right-click hits the lamp (4). Nothing announces the docking (23). The panel shows old values (10). The drawn end is not the real end (19). Lamps go up one by one (14). Rotating forgets them (9). Nothing can be undone (11). So it was not your handling.

## The v1.6 list in ROADMAP.md, item by item

| Item | Result |
|---|---|
| Stage plot export follow-up | Findings 5 to 8, 18, 19, 27, 39 to 46, 52 to 56. Stages 4, 7, 9, 11, 12 |
| Stage layers follow-up | Findings 3, 10, 17, 20, 22, 25, 26, 48. Stages 1, 2, 3, 8 |
| Truss rendering: segments, not stretching | Finding 19, stage 7. New: the drawn length is also wrong |
| Verify and refine truss docking | Findings 1 to 4, 9, 12 to 14, 20, 23, 24. Stages 1, 2, 6, 7. Risers: question 11 |
| Stage-setup workflow pass | Findings 11, 14 to 16, 28 to 38, 50, 51. Stages 3, 5, 6, 9, 10 |
| A locked song should refuse edits visibly | Not walked, not in these stages. Small, own commit |
| Migrate anonymous target_points onto named marks | Not walked. Needs the real gig project and its two scripts. Wait (question 13) |
| Per-fixture beam/base axes for mixed rigs | Not walked. Touches the orientation maths. Wait (question 13). Finding 6 changes only the 2D drawing, not this |
| Song-switch waveform stall | Done in v1.5.5 |
| Structure-tab rail rebuild cost | Not walked, not in these stages. Small, own commit |
| Clean up unused audio files | Not walked. You deferred it on 2026-12-23 |
| LIVE pool label truncation | Done in v1.5.6 |

Trusses in the 3D view stay in v1.12. They can use the bay count of stage 7.

## What works well

- Adding lamps: 20 lamps of four kinds in four groups took 36 clicks. Addresses, colours and names were right.
- Grouping with Shift and right-click. The orientation dialog for several lamps.
- Dragging an element tile onto the plan. Wheel zoom at the pointer. Shift and wheel for the height.
- Dropping a lamp on a straight truss, also a slanted one: right line, height and layer. It stops at the real end.
- Dragging a truss takes its lamps along. Truss Height moves them too.
- Saving and loading kept positions, heights, layers, visibility, docking and truss length.
- Hiding a layer works at once in the plan and the 3D views, and the DMX values stay the same.
- Deleting a layer that has lamps asks first.
- The 3D preview is clear once its pane is larger.
- The plot takes about a second, is always white, and is clean for small rigs. Universe and address are at every lamp. Moves not yet saved are included.

## What was not tried

- Printing on real paper. A PDF that is open in a viewer on Windows. A real read-only stick.
- Windows, macOS, a normal desktop with its own window frames and file dialogs. The walk ran on a virtual screen.
- The German app. Most of the light theme (only the plot was checked in it).
- The separate 3D window, POP OUT, and the speed of 3D with a large rig.
- GDTF Share, import of fixture lists, rigs over several universes.
- Morphing and the QLC+ export with layers or docked lamps.
- Opening another project after a truss was rotated. It might crash like 1.
- Lamps in several groups on the plot. The A2 pages of the large rigs were not looked at closely.

## Order to build it

Each stage is one or more commits with tests. German texts come with every new text. An intended change of the look also changes `docs/design/GUIDE.md`.

### Stage 1: Safe clicks

Built on 2026-12-24. The crash is a commit of its own that also fits v1.5.6. Tests: `test_stage_mouse.py`, `test_stage_elements.py`, `test_timeline_undo_e2e.py`, and `tests/desk/test_stage_window.py` with the mouse of a virtual screen. Settled on the way: Alt counts at the moment the lamp is let go, and also takes a hung lamp off; a right-click on the empty stage offers only Select All and Deselect All.

- **Findings:** 1, 2, 3, 4, 12, 13, 21
- **What:** What you touch is what changes, and nothing changes by a mere click. Also: Ctrl+Z no longer reaches into the timeline (part of 11), a locked lamp has no edit menu (part of 22), and another layer undocks a lamp (part of 20).
- **Files:** `gui/stage_items.py`, `gui/StageView.py`, `gui/tabs/stage_tab.py`, `gui/gui.py`
- **Tests:** `test_truss_docking.py`, `test_stage_elements.py`, `test_stage_layers.py`, and the crash as a desk test
- **Also changed on many-universes:** `gui/gui.py`

### Stage 2: A truss and its lamps are one thing

Built on 2026-12-24. The height is `StageElement.z_height`, schema 4 (`config/migrations.py`). Tests: `test_truss_and_lamps.py` (menus, the 3D direction with the matrix of the renderer, the matrix grid), `test_config_migrations.py`, `tests/desk/test_stage_window.py`. Settled on the way:

- A lamp turned to an angle of another preset takes its name (a left wall mount turned by 90 degrees is one of the back wall). Otherwise the repair of old angles on loading would turn it back.
- Truss Height moves the lamps that hang on the truss, not lamps put on its layer by hand. The layer shows the new height when it had the old one and no other truss is on it.
- Another height for a layer still moves the lamps put on it by hand, and the trusses that hang at its height, with their lamps. A truss with a height of its own keeps it.
- Truss and layer are renamed together while they have the same name. A name that another layer has is refused.
- Deleting a truss removes its layer when nothing else is on it. Lamps that hung on it stay on the layer, so then it stays too.
- Repaired in the review, both in projects from before v1.6: a lamp that hangs on a truss but is on another layer rises with its truss when the layer of the truss gets another height, and a lamp left beside a turned truss lands on the end of the truss, not beside it, when the truss gets shorter.
- Left for stage 4 (finding 6): the plan and the plot still draw a turned lamp in the old wrong direction, and a hanging bar not turned at all. The 3D view is right.

- **Findings:** 9, 20, 47
- **What:** Rotate, resize, change height or layer, rename, delete with a question.
- **Files:** `gui/stage_items.py`, `gui/StageView.py`, `gui/tabs/stage_tab.py`, `config/models.py` (height of a truss)
- **Tests:** `test_truss_docking.py`, saving and loading old projects
- **Also changed on many-universes:** `config/models.py`

### Stage 3: The window tells the truth

Built on 2026-12-24. Tests: `test_stage_shows_truth.py`, `tests/e2e/test_home_steps.py`, `tests/desk/test_stage_window.py`. Settled on the way:

- One refresh of the panel takes 0.4 ms with a project of 1 MB (480 lamps, 72 groups). It runs at most every 50 ms, during a drag too. A field you are typing in is left alone.
- The note counts: "Hidden layers: 1 · Fixtures: 4 · DMX goes on". A 3D view shows it only when lamps are missing there. The separate 3D window has had the note since the finishing round.
- In a small window the note on the plan takes the place of the caption. It covers the metre numbers only when the active layer has a very long name.
- A click on a group says how many of its lamps were left out, on hidden and on locked layers. The next click on a complete group takes the message away.
- The 3D preview is never lower than 220 px. The chevron still closes it.
- On a German system Qt swallows the point also in the fields that can hold decimals. Width, depth and grid take point and comma now (`gui/widgets/metre_spin_box.py`). The dialogs for truss length, truss height and layer height do not yet.
- "Fixtures outside the stage: 10" stands below the size as long as it is true, also for lamps that are there on purpose.
- The 3D views take over a new grid size at once.

- **Findings:** 10, 26, 31, 32, 34, 35
- **What:** Panel, layer list, hidden layers, grid, stage size, start sizes.
- **Files:** `gui/tabs/stage_tab.py`, `gui/StageView.py`, `gui/gui.py`, `gui/widgets/embedded_visualizer.py` (note on hidden layers)
- **Tests:** `test_stage_tab.py`, `test_stage_layers.py`, reference pictures of the Stage tab. Measure the refresh with a project of about 1 MB
- **Also changed on many-universes:** `gui/gui.py`, `gui/widgets/embedded_visualizer.py`

### Stage 4: The plot tells the truth

Built on 2026-12-24. Tests: `test_plot_truth.py`, `test_fixture_direction.py` (pinned the wrong formula, corrected). Settled on the way:

- One function turns the symbols of plan and plot, `utils/orientation.plan_symbol_angle`, from the matrix of the 3D view. The tests compare both with it for all mountings and yaws.
- A hanging or standing lamp shines straight down or up. Its tick stays the side that shows how the lamp is turned. Telling both apart is finding 41 (stage 11).
- The tick of a bar stands on its long side now. It came out of the end. An upright bar lies across its front, so that its tick is right; its real size is finding 42 (stage 11).
- On the plan the green bar of a wall mount stands on the side of the wall, and "Show orientation axes" draws the axes as they lie in 3D. Both ignored the turn before.
- A height is printed unless the legend gives it for the layer. A truss has it beside it, along the truss, in a gap between the lamps.
- The page fits the stage and all printed lamps and elements. A far FOH desk makes everything smaller. Marks do not: one that is off the page is named in the title row.
- AUDIENCE keeps off lamps and elements: aside first, then further down. The height of a truss keeps off the other trusses, where it would read as theirs.
- Layers that are left out are in the title row, or their sum when the names do not fit. "Fixtures", groups and layers count what is printed ("24 of 40 fixtures").
- The finished page is made in memory and then swapped in (`config.models.atomic_write`, written like the one on many-universes, plus bytes).

- **Findings:** 5, 6, 7, 8, 27
- **What:** No lost lamps, right heights, right directions, honest message.
- **Files:** `gui/stage_plot.py`, `gui/stage_items.py`, `gui/tabs/stage_tab.py`, perhaps a new helper in `utils/orientation.py`
- **Tests:** `test_stage_plot.py`, `test_fixture_direction.py` (corrected), reference pictures of plan and plot
- **Also changed on many-universes:** `config/models.py`, only if `atomic_write` is reused

### Stage 5: Undo for the stage

Built on 2026-12-25: the undo list, every action of the Stage tab, and on the Fixtures tab Delete and Duplicate of fixtures and groups, adding a group, assigning lamps to groups and the primary group. Tests: `tests/e2e/test_stage_undo.py` and `tests/e2e/test_fixtures_undo.py` (their tables `ACTIONS` do every action like a user, take it back and compare the whole project; a new action belongs into one of them), `tests/unit/test_stage_undo.py`, `tests/desk/test_stage_window.py`. Settled on the way:

- One list for the rig, `gui/stage_undo.py`, shared by the Stage and the Fixtures tab: both change the same lamps in one order. Undo and Redo act on the list of the shown tab. Elsewhere they do nothing and say so. The timeline and the morph screen keep theirs.
- An action is wrapped in `with rig_undo.step("move", [lamp]):`. The step keeps what differs, field by field, and writes it back into the same objects. Address, name, mode and groups edited in between stay as they are.
- When a step can no longer be taken back without losing something (its lamp is gone, a value was changed by something that is no step), nothing is written, the list ends and the status bar says why. Another project ends it too, and so do an import and the pre-flight if they changed the rig (`rig_undo.outside()`).
- A number typed or stepped, and the wheel, become one step until a pause of 1.5 s, another field or a save. A ring of the orientation preview is one step per grab.
- The grid size is a step: a number of the project, typed next to the stage size. Visibility of a layer and the active layer are not: they are about looking, like the zoom.
- A field with the cursor in it takes back its own typing first. When nothing of that is left (after Enter, or a click on an arrow), the key goes on to the undo list; Qt lets the field swallow it (`share_undo_keys`).
- While the mouse holds something or a menu is open, the keys do nothing: the menu is for the things that were there when it opened. Delete waits for the mouse too. A dialog or menu that opens during a drag ends the drag where it is, because the release never comes.
- Taking back a new mark that songs aim at asks like deleting it. A position on the Live tab that was cleared because its mark or stage element went does not come back with it, the status bar says so.
- The undo of a renamed mark leaves alone what aimed at the new name before (from a mark deleted earlier): blocks, MIDI pads, the timeline history, the clipboard, Live positions.
- Saving wrote places back that had gone through pixels, a hair beside the old ones. A lamp that was not moved keeps its numbers now.
- Shift and wheel over a mark zooms. Its height has a field in the panel since the finishing round.
- Deleting a lamp or a group leaves the songs alone: lanes aim at a group by its name and find it again. What goes along: the memberships, a group whose last lamp went, the note about a deleted universe. All of it comes back.
- The submasters of a deleted group on the Live and Auto tabs, and its riff choice on Auto, are not in the project. The step keeps them, because the group would otherwise come back at full. Colour, effects and position that ran on it on the Live tab do not come back, the status bar says so: no light goes on because of an undo.
- A universe made for a copy goes with the copy, unless another lamp was patched to it since.
- Duplicate makes that universe in the same step. Before, it came with the next save, and the copy was broadcast until then instead of going to the node of the project.
- Delete and Duplicate still take one lamp (finding 29, stage 10).
- Assigning lamps to groups, Ungroup, Make primary, the primary group in the inspector and adding a group are steps as well: a copy is usually put into another group next, and Duplicate could not be taken back then. A group that comes back to a lamp gets in front only if it was the primary one.
- Not steps, but cheap with what is there: the role of a group in the inspector, its order, the matrix grid, Untangle and Compact addresses, the other fields of the inspector.
- The place shown in the inspector of the Fixtures tab stays old after a lamp was moved on the Stage tab, until another lamp is selected. After an undo it is right.

- **Findings:** 11
- **What:** Own undo list, one step per drag or dialog. Also for Delete and Duplicate on the Fixtures tab.
- **Files:** new `gui/stage_undo.py`, `gui/gui.py`, `gui/StageView.py`, `gui/stage_items.py`, `gui/tabs/stage_tab.py`, `gui/tabs/fixtures_tab.py`
- **Tests:** new undo test per action. `test_timeline_undo.py` must stay as it is. After an undo the running output must follow (`on_groups_changed`)
- **Also changed on many-universes:** `gui/gui.py`, `gui/tabs/fixtures_tab.py`

### Stage 6: Many lamps at once

Built on 2026-12-25: dragging a selection (14), no more pile (15), seeing the docking (23), then numbers, keys, align, spread and copies (16). Tests: `tests/unit/test_stage_group_drag.py`, `tests/unit/test_stage_arrange.py`, `tests/unit/test_free_places.py`, `tests/e2e/test_new_lamp_places.py`, the tables `ACTIONS` of the undo tests, `tests/desk/test_stage_window.py`. Settled on the way:

- `gui/stage_move.py` moves things on the plan, `put` without the mouse. `docking_at` says which truss catches a lamp and where, for the picture during a drag and for the release: what is shown is what happens.
- The grabbed thing goes to the grid, the others keep their distance to it. Locked and hidden ones stay. A click on one of several still selects only that one.
- A truss takes its lamps along once, also hidden or locked ones (stage 2). A truss that moves in the same drag catches none of the lamps that move with it.
- Of several trusses the nearest line catches. When two are equally near, the one the lamp hangs on, then the one drawn on top. A corner, ring or tower counts from its middle until stage 7.
- Esc puts everything back where it was, to the last digit, without a step. Alt works at once, also without moving the mouse. Changing the active layer during a drag ends it where it is, like a dialog.
- Adding lamps is one undo step, "Add 5 fixtures".
- A row for new lamps: Add Fixture, Duplicate on the Fixtures tab, the import of a QLC+ workspace and of a lighting table, which bring no places, and in Import Fixture List every lamp whose row has neither X nor Y. The other places of the file are kept. Nothing else adds lamps. Lamps that are there never move, not even an old pile.
- The row is half a metre from the front edge, one metre from lamp to lamp (bars 1.5 m), centred, or beside lamps that stand there. A further row comes behind it. When no row has room for all of them together, they fill the free places between the lamps that are there; only then the rows get closer.
- A copy made on the Fixtures tab comes off the truss of its original, because it stands at the front.
- The step "Place fixtures" of the start screen is done when a lamp was moved or hung, not when it got its place in the row.
- "Eight PARs evenly on a 10 m truss" takes 7 actions: click the tile, right-click it, Truss Length..., 10 and Enter, frame the lamps, right-click one, Spread along Truss 1. `tests/desk/test_stage_window.py` does and counts it.
- X and Y count when the number is finished (Enter, leaving the field, the arrows of the field, a save), not digit by digit: on the way to 12 a lamp would go to 1 and be caught by a truss there. A hung lamp follows the rule of a drag: over a truss it hangs, on its line, away from it it comes off and keeps its height. The field then shows where the lamp is, not what was typed. One lamp on a turned truss goes to the point of the truss with the typed number, if there is one and the truss runs at least 17 degrees that way; several would all meet there, so they follow the drag. An arrow of the field that the truss takes back says why.
- The "-" of fields that differ is selected by a click and by the first key: typed behind it, 2.5 was -2.5. Esc takes back what is typed.
- Saving takes the typed X and Y first, before the Fixtures tab sorts groups by place.
- One of several lamps that ends beyond the end of a truss comes off or does not hang. Only a single lamp is pulled back to the end (30 cm), several would lie on each other there.
- Align, Spread evenly and a typed number look at every lamp for docking as soon as one of them moves, like a drag. Otherwise a row that looks even is half on the floor.
- The height beside X and Y is shown for several lamps too when they have the same.
- The arrow keys neither hang nor unhook, so a lamp can pass a truss. A hung lamp goes the full step along its truss, to the side that is nearer to the arrow, and stops at the end. Across the truss nothing moves, and the status bar says why. Several on one truss stop together, their distances stay. On a corner, ring or tower they move freely as long as all stay over it (stage 7).
- Align takes the line of the lamp that was right-clicked, not the mean: that one is on the grid, and the user sees which it is. An entry that would put lamps on each other is grey, also when only a truss would pull them together: lamps in a row cannot become a column.
- Spread evenly takes the two lamps farthest apart as the ends. What a lamp stands beside the line between them stays, so a bow stays a bow.
- Spread along a truss leaves half a gap at both ends. Nobody clamps a lamp to the very end, and where two trusses meet the distances go on evenly. The order stays from left to right; on a truss that runs to the back the left one goes to the back. "Not enough room" counts the real width of the lamps in the way they are turned, without a definition 0.3 m, a bar 1 m, and also of the lamps that hang there already.
- Lamps that hang on the truss and are not selected stay. When the even row would lie on one of them, the whole row goes aside by up to half a gap, to where most room is left, but not beyond the end of the truss. When they still overlap, the status bar says so.
- The truss is the one the lamps hang on or are all over. If that is not clear and there are several, a submenu asks. Only straight trusses are offered, and none that is hidden or locked.
- The menu of a truss spreads its own lamps, without hidden and locked ones: they stay where they are.
- Duplicate on the Stage tab makes its copies with the code of the Fixtures tab (`utils/fixture_copies.py`). A copy hangs only if its original does and it is over a truss. A copy of a lamp that stands below a truss stays on the floor. The first distance offered is the width of the selection and one metre to the right; when that leaves the stage, a row behind, else in front. Copies of hanging lamps that do not hang are counted in the status bar. While a layer is active they go on it, or they would be locked at once.
- The hook sign sits on the edge of the symbol, open to the left. Beside the corner of the box it was nearer to the next lamp and looked like a J.
- Ctrl+A, Ctrl+D and the arrows work while the plan has the focus. In a field or a list the keys are theirs.
- Grey entries of all menus look grey now. They could not be told from the others.
- 100 of 480 lamps in a drag: the lamps of the 3D views are no longer built anew when only their place changed, and the plan looks up the theme once per picture.

- **Findings:** 14, 15, 16, 23
- **What:** Drag a group, see the docking, spread along a truss, type X and Y, arrow keys, no more pile.
- **Files:** `gui/StageView.py`, `gui/stage_items.py`, `gui/tabs/stage_tab.py`, `gui/tabs/fixtures_tab.py`
- **Tests:** `test_stage_drag_drop.py`, `test_truss_docking.py`, `test_fixtures_tab.py`, the truss job as a desk test
- **Also changed on many-universes:** `gui/tabs/fixtures_tab.py`

### Stage 7: Real trusses

Built on 2026-12-26: the drawing (19), then catching and towers (24) and the sizes (49). Tests: `test_truss_shape.py`, `test_truss_drawing.py` (measured in the picture), `test_truss_metal.py`, the table `ACTIONS` of `tests/e2e/test_stage_undo.py`, `tests/desk/test_stage_window.py`. Settled on the way:

- `utils/truss_shape.py` is the one place that knows where the metal is. The drawing, docking, arrow keys, typed numbers, spreading, copies and another size ask it.
- Width and depth of a truss are its outer sizes, over the metal. Lamps hang on the centre line: on a circle of 3 m that is a ring of 2.7 m.
- Bays are equal and about 0.5 m, a corner has a joint with a diagonal, a tower is a square with a cross. Zoomed out, bays are halved before they blur. The other elements lost the empty margin of their picture.
- A lamp is caught on the metal and 30 cm beside it, as before. The middle of a circle and the open side of a corner catch nothing and cannot be clicked.
- Where a truss lies on a tower, a lamp over the drawn metal of the truss hangs on the truss, one beside the metal on the tower. Several that are dragged together end on one line: when the truss catches one of them, those over the tower go to it too, up to 30 cm beside it. A lamp stays on the tower it hangs on.
- Of several lamps, one that is let go outside the joint of a corner does not hang, as beyond the end of a truss: all would lie on the joint.
- Old projects: lamps that count as hung, but are in the middle of a circle, stay there and stay hung. They go with their truss. A drag or a typed place brings them to the metal or takes them off; the arrow keys, as always, do neither.
- The height of a tower is the height every truss has already (`StageElement.z_height`), so the project file did not change. It is the top. Old towers keep theirs, mostly 4 m.
- A tower never gets a top of 0 m: it would pull every lamp to the floor. Old ones on a low layer reach up to their highest lamp (in the step to schema 4, which no release has yet), without lamps they are 4 m. A 0 saved by an early build of v1.6 is repaired on loading. A layer that goes to 0 m leaves its tower as high as it was.
- The wheel, the panel, the orientation dialog and the pre-flight stop at the top of the tower, the status bar says "Truss 2 is 4 m high.". A lower tower brings the lamps above it down and says how many, also when its layer gets lower. A higher one leaves them. An old lamp above the top stays until its height or the tower is changed; another angle in the same dialog does not count.
- On the plot a tower says "Top 4 m", not "H 4 m". Lamps say their own height unless it is the one the legend gives for the layer. The legend explains "Top".
- On the plot, name and address of a lamp keep off the metal: below it, on an upright arm or a ring beside it. Where no place is free they get a white edge. The text of a corner stands outside an arm, not in the open side.
- A backdrop is a rectangle of the lines of a truss. Its picture without the margin had lines four times as thick. The pictures of the other elements still stretch (stage 11).
- The lines of the grid stay as thin as those of the trusses when zoomed in.
- A tower is half a metre, the symbol of a lamp 60 cm: a lamp in its middle would hide it. Its click area is therefore 10 px wider than the metal, not 4.
- Arrow keys go around a ring until the lamp is at the side of the arrow, and stop there. Several go by the same way until their middle is there; lamps all around a ring stay. On a corner they go around the joint when the next arm runs that way too. On a tower they go as pressed, up to the edge.
- A typed X or Y of one lamp takes the nearest point of the ring or arm with that number. Up to 45 cm beyond the ring line it is the side of the ring, so half the diameter can be typed.
- Spread along a ring puts the first lamp at the back and the others clockwise. On a corner the row goes over both arms. Lamps that all hang on the truss already keep their order along it. Spread evenly on a ring leaves its widest gap open. A tower is not offered.
- "Not enough room" counts a lamp that is no bar as equally wide in every direction. On a slanted truss it counted too little.
- The size has one dialog: Length, Arm length (a tick for arms of different length, because the model has always held them), Diameter, Profile and Height of a tower, else Width and Depth. Truss Height... is not in the menu of a tower.
- A circle stays round. An oval from an old project is left alone until OK in the dialog, which says before that it makes it round.
- Another length of the arms leaves the joint in its place, so the lamps stay where they are. On a ring the lamps go along with it, old ones as far beside the line as they were. OK without another size moves nothing. A smaller tower keeps its lamps on it.
- The 3D view draws no trusses at all (ROADMAP v1.12), so nothing there had to follow.
- Left: two lamps on one point of a tower are still one symbol on the plot (stage 11); on the plan they have a number since stage 8.

- **Findings:** 19, 24, 49
- **What:** Drawn in metres with bays. Ring, arms and towers catch lamps where the metal is.
- **Files:** new `gui/truss_drawing.py`, `gui/stage_items.py`, `gui/stage_plot.py`, `gui/StageView.py`, `config/models.py` (tower)
- **Tests:** lengths measured in the picture, bay counts, reference pictures. Those for Windows come from CI
- **Also changed on many-universes:** `config/models.py`

### Stage 8: Layers that fit

Built on 2026-12-26: the drop-down (17), order, dialog and legend (48), then stacked lamps (22), the active layer and the Layer column (25). Tests: `test_layer_picker.py`, `test_layer_order.py`, `test_layer_dialog.py`, `test_plan_legend.py`, `test_stacked_lamps.py`, `test_active_layer.py`, `test_layer_column.py`, the tables `ACTIONS` of `tests/e2e/test_stage_undo.py` and `test_fixtures_undo.py`, `tests/visual/test_720p_layout.py` with 12 layers, `tests/desk/test_stage_window.py`. Settled on the way:

- The drop-down has one width, whatever the layers are called. An eye in the list hides a layer without closing it. DEFINE... is off with ALL.
- Layers stand by height everywhere, the lowest first, also as L1, L2 on the plot. L passes over hidden ones.
- The legend is made from what is on the plan, with the drawing code of the plan. It wraps or goes above the title block so that it covers neither that nor the word AUDIENCE (measured from 320 px up); on a small plan it can lie over the front edge. Zoom and pan do not move it.
- Lamps are drawn by height, those of the active layer above the ones on no layer, locked ones below. A selected lower lamp is not lifted: the order stays true. But the mouse, the menu and the wheel go to it. With nothing selected the wheel stays with the lamp it began with until the mouse moves away, also when that gets below another one.
- A first click selects the topmost lamp that is not locked, a repeated one in the same place the next below, then the top again. It counts on release without a drag. Marks in the same place count too. A double click is two clicks. Ctrl+click takes only the topmost in or out. A click elsewhere, or a selection made in another way, starts at the top again.
- Lamps closer than about 20 cm count as one place: a number stands at the top one, one name instead of all, and the tooltip lists them with their heights. Dimmed lamps in one place are drawn as one, else they would add up to a clear one.
- A new truss makes its layer the active one, except with ALL. Undo goes back to the layer that was active before, redo makes the truss's active again. If another one was chosen since, that stays. A layer that was hidden since does not become active again: then it is ALL. The active layer itself is no step.
- A lamp or truss that loses the active layer by an action on the plan stays free until something outside it is selected. A click on the empty stage does not end it. A change in the Fixtures table is not kept free.
- Lamps on no layer are half visible and free while the active layer has a truss to hang them on. Without one they are locked, as before. Ctrl+A leaves them out, clicking a group and a frame do not.
- Copies keep the layer of the original. They go on the active one when they would be locked at once, or when they came off a truss; then they get its height, as new lamps do. Only one that came off a truss of the active layer keeps its own. One rule for both tabs (`utils/stage_layers.layer_of_copy`). A copy of a lamp on no layer therefore no longer joins the active layer when it has a truss.
- The Layer column shows, a double-click or a right-click chooses, for all selected rows. It does the same as the panel of the Stage tab (`utils/stage_layers.put_on`). The columns of the table give way in a small window.
- New lamps on the Fixtures tab stand on the active layer, at its height, and are not hung.
- The hint said others are at 25 %; they are at 18 %, and it says so now.
- Measured with 480 lamps and 12 layers, 100 of them dragged: 5.2 to 6.0 ms per mouse step, 5.7 to 6.7 before. A table of 500 lamps is filled in 26 ms, 33 before.
- Left: lamps in one place are still one symbol on the plot (stage 11), and names of neighbours further apart than 20 cm still lie on each other (stage 9).

- **Findings:** 17, 22, 25, 48
- **What:** Drop-down in place of the button row, stacked lamps, active layer, small annoyances.
- **Files:** `gui/tabs/stage_tab.py`, `gui/StageView.py`, `gui/stage_items.py`, `gui/tabs/fixtures_tab.py` (Layer column)
- **Tests:** `test_stage_layers.py`, `tests/visual/test_720p_layout.py` with 12 layers
- **Also changed on many-universes:** `gui/tabs/fixtures_tab.py`

### Stage 9: Panel for elements, numbers and readable names

Built on 2026-12-26: dots and legend (51), zoom (50), numbers (44), names (36), then the panel and the keys for elements (28). Tests: `test_plan_legend.py`, `test_plan_zoom.py`, `test_fixture_numbers.py`, `test_plan_labels.py`, `test_element_panel.py`, the table `ACTIONS` of `tests/e2e/test_stage_undo.py`, `tests/visual/test_720p_layout.py` in both languages, `tests/desk/test_stage_window.py`. Settled on the way:

- Numbers are given when a lamp is hung, or with "Number fixtures". They do not have to differ: two equal ones on one truss are pointed out, not refused. A lamp copied with its truss has a number only when its original has one.
- The plan shows as much text as has room at each lamp, down to the bare number. The number comes first: longer texts and the names of trusses give way to it. Two lamps close together show less, the others on their truss do not.
- Lamps on the floor are one column while each is at most 10 cm beside the next, wherever the column stands.
- A lamp whose angles nobody has set yet has the sign of its label, as after saving and loading.
- No key scrolls the plan, because there is room for 2 km around it. A number that is still typed in the Fixtures table is saved, as in the panel.
- The page for elements (`gui/element_panel.py`) has no rules of its own. Every field calls what the menu or the dialog calls. The menu entries stay.
- With lamps and elements selected the panel is that of the lamps. X and Y are then for all, and a truss takes its lamps along once.
- A frame takes an element only when it goes all around it. One that only touched it would take the truss with every frame around some of its lamps.
- Align takes elements too, a truss with its lamps as one thing. Spreading is for lamps only.
- Delete never deletes lamps on the plan, as before: that is on the Fixtures tab. Several trusses with lamps ask once.
- Copying a truss asks for its lamps, with the tick set. The copy gets the next free name and, when the original has a layer of its own name, one of its own too.
- "Lock elements" is not saved and is off for another project. A new element stays free until something else is selected. Nothing is dimmed by it.
- An angle or size that is typed is for each element by itself, not around their middle.
- Measured with 480 lamps on 12 trusses, before and after stage 9, whole steps with the drawing: 100 lamps dragged 24.7 and 19.2 ms, zoom 30.4 and 27.5 ms, opening the tab 319 and 341 ms. After the review the texts take about 5 ms more for a zoom of 480 lamps with numbers, 13 ms with names; a drag takes no longer.
- Left: lamps on risers (question 11), the layout of the plot (stage 11).

- **Findings:** 28, 36, 44, 50, 51
- **What:** Elements are edited like lamps. Lamps get a stored number, the plan shows it. Zoom stays.
- **Files:** `gui/tabs/stage_tab.py`, `gui/StageView.py`, `gui/stage_items.py`, `gui/dialogs/orientation_dialog.py`, `config/models.py` (number of a lamp)
- **Tests:** `test_stage_elements.py`, `test_orientation.py`, saving and loading, reference pictures
- **Also changed on many-universes:** `config/models.py`

### Stage 10: Start of a project

Built on 2026-12-26: several lamps in the table and the mode box of the fixture browser (29, 30), then universes (33), the empty project (37) and the search (38). Tests: `tests/unit/test_several_fixtures.py`, `tests/unit/test_repatch.py`, `tests/unit/test_fixture_browser.py`, the table `ACTIONS` of `tests/e2e/test_fixtures_undo.py`, `do_patch_several` in `tests/e2e/twin.py`, `tests/unit/test_configuration_tab.py`, `tests/unit/test_fixture_names.py`, `tests/e2e/test_new_project.py`, `tests/desk/test_new_project_window.py`. Settled on the way:

- Delete asks for a single lamp too: with the key it is easily hit by mistake. After it the row that took the place of the first one is selected.
- A copy made on the Fixtures tab no longer goes to the front edge (stage 6). It stands one grid step to the right of its original, or to the left, behind, in front, or as many steps as it takes; a row goes together. On a truss it goes along the metal, on a tower down. When a truss is full, copies hang between the lamps, up to 25 cm apart, then they come off, and the status bar counts them as on the Stage tab. The Stage tab still asks for the distance.
- New addresses (`utils/repatch.py`): a lamp stays where it fits, else it goes to the next free place behind, else before. The order of the selected lamps stays. Lamps that share an address keep sharing it, and an overlap that is there already may stay. A mode never moves a lamp to another universe: then there is no room.
- A universe counts when it is finished (Enter, leaving the field, the arrows, a save), not digit by digit: on the way to 12 the lamps would go through universe 1. Going through several with the arrows, each is looked at from the addresses at the start, and one that the walk made itself goes again when it is left, so those that are passed leave no mark. The walk is one undo step while no more than 1.5 s lie between two arrows. The arrows go past a universe without room and the status bar names it.
- The lowest universe is 1. Universe 0 took the ArtNet number of universe 1, and that one kept the next number for good. A lamp that an old project has in 0 is shown there.
- The wheel over the fields of the inspector does nothing until one of them was clicked: it changed all selected lamps.
- The inspector scrolls when the window is low, only Duplicate and Delete stay. Before, a lamp with two rows of capabilities pushed the status bar off a 720p screen, and with it every answer of this tab.
- After adding and copying the new lamps are selected and the table has the focus, so Del and Ctrl+D work.
- A single lamp gets a free address too. Before, it kept its own and lay on another one.
- With several models selected the mode box lists the modes of each, with the model behind the name. A mode of the same name of another model is another mode.
- The role is that of the primary group, so the step is named after the groups. Lamps in no group are counted.
- The primary group in the inspector is for all selected rows as well: with "4 fixtures" above it, it could not mean the first one only. Name and address are off with several.
- Name and address in the inspector, the order of a group, the matrix grid, Untangle and Compact addresses became steps in the finishing round.
- A new universe is ArtNet and takes the node of the one before, as many-universes built it. Without one the address stays empty, also when a new fixture makes the universe (it was 255.255.255.255, which said READY). The app sends the same packets for both.
- READY means that the app sends the universe where the user said: ArtNet with a whole IP address, or Broadcast ticked, on the number entered. CHECK: the Target IP is no IP address (a name may work, but the app cannot know it), or the number is taken or not usable; then the card names the number that is sent. A universe for QLC+ says EXPORT.
- A look at another type keeps the parameters of the one before, as long as the panel shows the same universe. The panel says where the app sends it meanwhile.
- An old project may hold 192.168.1.100, which an older version made up. It cannot be told from a typed one, so it stays and says READY.
- In a small window the destination is cut with "…". Before, the status was out of sight behind a scroll bar.
- There is one dialog and one menu entry, New Project... with Ctrl+N, in place of "New from Template...". The size counts for the empty stage only, with the limits of the Stage tab.
- The empty project has no file and is not unsaved until something is changed. It opens on the Universes tab, OUTPUT goes off, and the Live tab starts over with its queue, blackout, grandmaster, tempo and all choices.
- The names of the fixtures are read from the top of the files (`utils/fixture_names.py`), kept until the library changes. After 0.1 s a thread does the rest, and the file names stand there until then. The stored names still come from the parse, with every space.
- Of several files with the same maker and model the browser shows only the one that `get_definition` takes. The modes of the others gave lamps without channels.
- Joined words are found too ("movinghead", "par64"), but only from the beginning of a word and not from the maker into the model: otherwise short words hit across the ends of words.
- Up and Down work from the search field, and the only hit is selected. The first of several is not: Enter would add a lamp nobody chose.
- Measured with two QLC+ libraries at once (3439 files, 1791 fixtures): the first opening 170 ms, later ones 70 ms, a typed letter 5 to 35 ms.
- A GDTF file has no word for its type. One that pans or tilts is found as "moving head".

- **Findings:** 29, 30, 33, 37, 38
- **What:** Empty project, universes, fixture browser, several lamps in the table.
- **Files:** `gui/gui.py`, `gui/tabs/configuration_tab.py`, `gui/tabs/fixtures_tab.py`, `gui/dialogs/fixture_browser_dialog.py`, `utils/fixture_library.py`
- **Tests:** `test_configuration_tab.py`, `test_fixtures_tab.py`, `test_fixture_browser.py`
- **Also changed on many-universes:** `gui/gui.py`, `gui/tabs/configuration_tab.py`, `gui/tabs/fixtures_tab.py`. No change in `utils/artnet`

### Stage 11: A plot that can be read

Built on 2026-12-27 in two parts: scale (43), sides and distances (46), bars (42), hanging and standing (41), stacks (40), group letters (53) and the legend (52), then the texts (18, 54). Tests: `test_plot_page.py` (lengths measured in the finished PDF and PNG), `test_plot_texts.py` with `tests/plot_check.py` (finds what lies on each other, for the demos at three sizes, random rigs, German and other fonts), `test_fixture_size.py`, `test_plot_truth.py`, `test_stage_plot.py`. Settled on the way:

- The code is in five files: `gui/plot_sheet.py` (scale, the way from metres to the page, and `Shapes`), `gui/plot_lamps.py`, `gui/plot_texts.py` (the places of the texts), `gui/plot_legend.py`, and `gui/stage_plot.py`, which puts them together.
- `Shapes` has the outline of everything that is drawn, with its kind and its owner, texts too. Whatever is new on the plot goes in there.
- The page fits the stage, all elements and the symbols in their size on paper. Below 1:500 it goes on with 1:1000, 1:1250.
- The numbers stand along the back and the left side, or outside of what is there. The grid across starts at the front edge, where depth is 0.
- Distances of a truss are those of its middle, however it is turned, of a corner those of the middle of its joint. They stand with its height, in a second line when one would be longer than the truss. No dimension lines. "SR 2 m" is missing on the centre line.
- The comments in the code call +X stage right. That is the right of the audience. A test works the sides out from the coordinate document.
- The size of a lamp is the box of the 3D view (`fixture_library.body_m`), turned and seen from above. A bar whose body is long in its height, such as the LED BAR, lies from front to back when its mounting is "standing", as in the 3D view; upright it is as a wall mount.
- A lamp that is no bar keeps a symbol, as wide as the narrower side of its body, at least 4 mm. The symbols are drawn as lines now, because the pictures of the plan have the line for the light in them.
- "Stands" is the mounting, or a light that goes straight up. A tilted one has the second edge and the line.
- Lamps in one place are those of the plan (stage 8, 20 cm). The symbol is that of the top one, with its arrow only. Stacks of more than 12 have a table in columns. When they do not all hang and shine alike, each row has a small lamp with its own arrow.
- Group letters go by the names, not by the order in the project: that one changes with saving. A new group can therefore move letters; a hidden one keeps its own. A lamp in several groups has all their letters, the primary one first.
- The legend takes at most half of the page. The drawing gets smaller for its columns.
- All texts of the plot can be translated now. STAGE RIGHT, STAGE LEFT, SR, SL, D and H are the same in German.
- Texts grow with the square root of the paper: 1 at A4, 1.2 at A3, 1.4 at A2. At A4 an address has 7 pt and is bold. The room around the drawing and the width of the legend are measured from their texts, so no demo got a smaller scale by it.
- A text stands below its lamp, above it, beside it, or up to 26 mm away with a line, the table of a stack up to 70 mm. The line may cross a truss, the outline and the centre line, but no lamp, text, number of a stack or other line.
- A name is shortened before its text goes far away, but nothing else is left out before all places are tried. The order is letters, then height and layer, then the name. A shortened name counts as complete.
- First come first served left lamps without a name beside an empty stage. Now whoever got too little goes first in a new round, its neighbours say less, and at the end one or two may move aside for it. The texts of the trusses come first, or last when the lamps are better off then.
- What is missing is said in the title row, for lamps without a text, with less than all of it, and for other names.
- The comparison in the tests does not use `Shapes`. It reads the ink of the letters from the painter.
- Repaired after a review on the same day: a lamp mostly under another one is dashed on top of it and its text has a line. A text without a line is never nearer to another lamp than to its own. The lines of marks keep off texts, those of stacks off numbers, and a number stands at a corner where nothing hides it. The light has an arrow, because a short line to a text looked the same. Risers and amps have lines of 0.2 mm, and texts do not cross their edges when there is another place.
- Two lamps in each place of a truss took 30 s for 64 lamps at A4. The work of finding places is now counted (`WORK` in `gui/plot_texts.py`) and has an end, by a number and not by the clock: 1.3 s for 64 lamps, 4 to 6 s for 480. A text that ended up far away may also have a neighbour moved for it. festival_mainstage takes 0.05 s at A3.
- 360 random rigs with 9282 lamps at A4: 15 without a text, 174 with less than all of it (before the repair 11 and 148, some of them at the wrong lamp). 480 lamps half a metre apart: 421 without one at A4, where the symbols lie on each other, 9 at A3, none at A2 (before 221, 4 and 0).
- Final check: a text now goes 18 mm away with a line before it stands across the edge of a riser (14 mm before: the table of a side tower hid the edge of the riser beside it at A4). At very small scales an amp or a wedge can still lie under a text.
- Left for the user to decide (done, decision 11): a FOH desk far in the house makes the scale of the whole page smaller (1:150 for 1:75 at A4), because everything that is printed is on the page at its true place (stage 4). It could stand at the edge of the page with its distance written beside it.

- **Findings:** 18, 40, 41, 42, 43, 46, 52, 53, 54
- **What:** Labels, usual scales, stacks, floor lamps, real bar lengths, centre line.
- **Files:** `gui/stage_plot.py`
- **Tests:** `test_stage_plot.py`: no two texts overlap in the five demos at A3, reference pictures
- **Also changed on many-universes:** none

### Stage 12: A plot for the venue

Built on 2026-12-27 in two parts: what is on the pages, that is title block (45), the desk far away (decision 11), lamp key and patch pages (39), marks (56), all of them parameters of `StagePlotRenderer`; then the export dialog (55). Tests: `test_stage_plot_dialog.py` (worked with mouse and keys), "fill in the title block" in the table `ACTIONS` of `tests/e2e/test_stage_undo.py`, `tests/visual/test_german_dialogs.py` (its size in both languages), `tests/desk/test_plot_window.py` (the real window, the PDF read again), `test_plot_title.py` (project, undo), `test_patch_list.py` (against the project and the check of the Fixtures tab), `test_plot_venue.py` with `tests/plot_check.py` (pages, all demos and a rig for a venue at every size, both ways up, German, other fonts). Settled on the way:

- New files: `gui/plot_title.py` (title block), `gui/plot_far.py` (what stands far in the house), `gui/plot_patch.py` (pages after the plot), `utils/patch_list.py` (their data, without Qt). The patch list takes its rows from `fixture_io.fixture_row`, as the CSV does, and addresses used twice from `lint_dmx_addresses`.
- The title block is `Configuration.plot_title`, written only when something is in it. No schema step: older versions skip it. It stays with its project: a rig that is taken over or imported does not bring it along. The show takes the place of the file name in the heading, the file is then named below.
- Version with date, contact, venue and file stand beside the heading, where they cost the drawing nothing; version and contact are bold. Notes have up to three lines over the whole width, or are a list in the legend when the drawing gets larger by it. When three lines are not enough, all of them are at the end of the last page. With a filled title block all demos keep the scale they have with an empty one (A4 and A3, both ways up).
- The rule for things far away: an element more than 2 m in front of the stage, that is no truss and has no lamp on it, may go to the lower edge, below a line with a break. Its side is true, its distance is written, that of its middle as with a truss. Only as many go as the larger scale needs, the farthest first. What is beside or behind the stage stays. Lamps and trusses always stand at their true place, so a lamp in the house still makes the scale smaller.
- What is far away shares the row of AUDIENCE (`gui/plot_far.py`), which needs its room anyway. So one desk, or six things, cost no step of the scale in any demo. Things without room beside each other are numbered boxes in one row with a list below, those at the same place one box.
- Each lamp type has a small letter, in the lens of its lamps and in the key: different models have the same symbol. With one type on the page there is none. A covered lamp and a stack of several types have it in their text.
- The lamp key takes no scale away in a PDF: without room it is on page 2, and the plot says "See page 2", in the title when that line itself would cost something. A picture has no page 2. There the scale may get one step smaller for it, then each type has one line without its mode, then it says that the key is in the PDF.
- The number of channels is that of the mode in the fixture file. Without a file, or without this mode in it, it is that of the project and has a "*".
- Power and weight are those of the mode: in a QXF file a mode can have its own `<Physical>`, which replaces that of the file. When the mode is not in the file, only what all modes have in common is printed.
- What the plot leaves out is in a row of its own in the title. The names among it are listed on the first patch page.
- Under the sums stand lamps, weight and power for each truss, without truss, clamps and cables. A lamp counts for the truss it is docked to.
- A column of the patch pages in which no lamp has anything (numbers, truss or layer) is left out.
- A GDTF file has a weight, but of the power only that of its light source. That is not printed.
- Patch pages are always A4, the way up of the plot, also behind an A2. A picture is only the plot: more files beside it could replace others unasked.
- Hidden layers are left out of key, patch and sums as well, and named on the first patch page. An address shared with a hidden lamp is still reported.
- Marks are off unless asked for (`show_marks`), and then have a line in the legend.
- The page can stand upright (`portrait`). The legend is then below or beside the drawing, whichever gives the larger scale.
- A text far from its lamp gets another try at the end, when the others have moved: with some widths of the legend the table of a bar in band_midsize stood 53 mm away.
- One window exports, `gui/dialogs/stage_plot_dialog.py`, from PLOT STAGE and from File > Export Stage Plot. EXPORT RIDER PDF is gone: it did the same, and the strip has more room now.
- The file is a field in that window, beside the project unless something else is typed. The ending follows the format, whatever is typed; other dots belong to the name ("rig v1.2"). It asks once, about the file that is really written, and not about the one this window has just written. Browse therefore does not ask.
- The window stays open after an export, says what was written and has "Open file". So there is no message to click away, and a second export with another paper is one click.
- The title block goes into the project with the export, as one undo step. Cancel forgets what was typed, and so does an export that fails: the project stays as it was, the fields keep the typing. The other button says Close only when nothing would be lost.
- While it exports the window is off. A click made meanwhile goes nowhere: a Cancel that came too late closed the window as if nothing had been written.
- Format, paper, direction, resolution and ticks are remembered after an export, in the app settings (`stage_plot/`), for all projects. A tick with nothing to act on is off and grey, and comes back when it has something again. "Include hidden layers" is remembered now too; before it was off each time.
- Without lamps there is still no plot.

Finishing round, built on 2026-12-27:

- **Fixtures tab:** name and address, the order and the matrix grid of a group, Untangle and Compact addresses can be undone (`tests/e2e/test_fixtures_undo.py`).
- **Structure rail:** a card is styled only when its look differs. With 40 songs a refresh went from about 12 ms to 1 ms; the 265 ms of the ROADMAP were not seen again on this computer (`tests/unit/test_structure_tab.py`).
- **3D window of its own:** it gets the number of hidden layers and lamps with the lamps and says it like the preview (`tests/e2e/test_viewer_feed.py`).
- **Height of a mark:** one field in the panel, 0 to 30 m, or a right-click in the list; one step of Undo. A song and the Live tab aim at the new height, compared with the solver (`tests/e2e/test_stage_undo.py`, `test_output_follows_rig.py`).
- **Locked song:** every try to edit is answered beside the mouse and on the LOCK button (`timeline_ui/locking.py`, `tests/unit/test_song_lock.py`). The lock refuses what it did before, and since the review also LOAD in the AUDIO header of the Timeline tab, as the Structure tab always did.

What is left:

- **To decide:** lamps on risers (question 11).
- **Later:** of the older items of the v1.6 list (question 13) the anonymous target points, the beam axes for mixed rigs and the clean-up of audio files.
- **To look at once:** a real print, the Browse window and a PDF that is open in a viewer on Windows. Nobody has tried them.
- **Known limits:** a lamp far in the house still makes the scale smaller, because lamps never leave their place. At very small scales an amp or a wedge can lie under a text. A picture (PNG) has no patch list. In a narrow legend the name of an unknown mode can be cut hard; the patch pages have more room. The power of a GDTF lamp is not printed. A long list of things in the house, about ten or more, can cost one step of the scale. A picture of a full rig may have no room for the lamp key at A4; the letters in the lamps are then explained only in the PDF, or at A3. The size of a body (symbol of a bar, 3D view) and its pixels still come from the first `<Physical>` in the file, also when the mode has its own.

- **Findings:** 39, 45, 55, 56
- **What:** Title block, lamp key, patch pages, one export dialog.
- **Files:** `gui/stage_plot.py`, `gui/dialogs/stage_plot_dialog.py`, `config/models.py`, `utils/fixture_io.py`
- **Tests:** `test_stage_plot.py`, saving and loading, patch list against the project
- **Also changed on many-universes:** `config/models.py`

### Overlap with the branch many-universes

Looked up on 2026-12-24 at its commit `690a0b1`.

- **No stage changes** `utils/artnet`, `utils/to_xml`, `utils/matrix_grid.py` or `visualizer/renderer`. At that commit the branch itself had no change in `utils/matrix_grid.py` yet.
- **Files both change:** `gui/gui.py`, `gui/tabs/fixtures_tab.py`, `gui/tabs/configuration_tab.py`, `config/models.py`, `gui/widgets/embedded_visualizer.py`. They are different places in the files, except for finding 33.
- **`translations/lichtmaschine_de.ts`** will clash in every stage with new texts, because the branch moves many line numbers. Merge the code first, then run `scripts/update_translations.py`.
- `CHANGELOG.md`, `CLAUDE.md`, `docs/design/GUIDE.md` and the desk tests (`tests/desk`) are also changed on both sides.
- **Hidden link:** positions, angles and heights feed the matrix grid, the 3D view and the export. Stage 2 turns lamps with their truss, so its tests should also look at the grid and the 3D direction.

## Questions for you

1. **You drag a lamp of another layer over a truss. Should it be hung?** Recommendation: Yes, if you really drag it and the truss lights up. Holding Alt lets it pass. While a layer is active, only the truss of that layer catches lamps.
2. **May a truss keep its own height, with the layer only for showing and hiding?** Recommendation: Yes. Then a truss can never lose its height. Old projects take the height from the layer.
3. **Should the plot print hidden layers?** Recommendation: Leave them out, as on the screen, and print a line such as "Not shown: Front Truss (16 lamps)". Add a tick box "Include hidden layers".
4. **A truss gets shorter and some lamps no longer fit. What should happen?** Recommendation: Move them to the new end and say how many. Undo brings them back, once it exists.
5. **How do you work with towers?** Recommendation: A tower gets a height. Each lamp on it keeps its own height, from 0 to the top. A straight truss stays lying.
6. **Do you number your lamps, and how: through the whole rig, or from 1 on each truss?** Recommendation: A number you can edit, suggested from 1 on each truss, from left to right on the plan.
7. **On the plot: stage left and right as the performer sees them, and depth from the front edge?** Recommendation: Yes to both, on the plot only. The Stage tab keeps counting from the middle.
8. **Which truss do you use? The drawing needs a size for one bay.** Recommendation: 0.5 m per bay and a 0.3 m profile. It is only the drawing, not the stock lengths.
9. **May the row of layer buttons become one drop-down?** Recommendation: Yes. A scrolling row would hide layers again. The key L stays.
10. **Which details does a venue need from you?** Recommendation: First model, mode, channels, address and height. Then show, venue, name with phone or mail, version and notes. Power and weight only where the fixture file has them.
11. **Should lamps also stand on risers and move with them?** Recommendation: Later, risers only, after the truss is right. Not on amps or stairs, where a lamp would change its height by accident.
12. **Should many-universes be merged before this work starts?** Recommendation: Merge it before stage 5 at the latest. Stages 1 to 4 can start now, they overlap in few places.
13. **What about the older leftovers in the v1.6 list (locked song, Structure rail, anonymous marks, beam axes, unused audio files)?** Recommendation: Keep them out of these 12 stages. Do the locked song and the Structure rail as two small commits. The marks and the beam axes wait until the real gig project is at hand. The audio clean-up stays deferred.

Refuted and dropped: setup-24 (different heights on the Fixtures and the Stage tab).
