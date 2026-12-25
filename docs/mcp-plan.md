# MCP server: building and analysing shows with an LLM

Status: stages 1 to 6 are built, and tested on Linux. Open: a test by an
independent LLM session, Windows, the judgement of the user, the release (see
"Open points"). Branch `varghele/lichtmaschine-mcp`, from
`v1.6-stage-refinement`. Setup for users: [mcp.md](mcp.md).

Goal: an LLM client (Claude Code first) can read a project, build and edit
light shows in it, and check the result with analysis tools, without the
user giving up control of the file or of the lamps.

## Decided by the user (2026-12-25)

| # | Question | Decision |
|---|---|---|
| D1 | Base branch | `v1.6-stage-refinement`. It has ramps, crossfades, matrix looks, schema 4 and the Qt-free light calculation. The server ships only after that branch reaches `main` |
| D2 | Milestone | v1.7.0, "Show building with an LLM (MCP)", the release after v1.6.0 (decided 2026-12-25, before: v1.7b) |
| D3 | First release | Project files plus a reload notice in the app (stages 1 to 6). The connection to the running app (stage 7) and control of real light (stage 8) come later, stage 8 only after a decision of its own |
| D4 | Where edits land | In the project file itself, with a backup of every version |

## What the review found

"Tested" was run on demo projects, "read" comes from the code only.

**Works today on `v1.6-stage-refinement`, with PyQt6 blocked (tested)**
- All five demo shows export to `.qxw`. (On `main` this fails for four of
  them, and the fifth is written without its show functions.)
- Whole songs can be sampled at 44 Hz through `DMXManager.schedule_lane`:
  0.4 to 2.2 ms per frame for 9 to 60 fixtures. A 4 minute song on the
  60 fixture rig extrapolates to about 23 s, so results need a cache.

**Works on `main` (tested there; not repeated on v1.6)**
- Load, add a lane, blocks and a riff, save, reload: nothing lost.
- `autogen.generator.generate_show` (3 s for 24 s of audio) and
  `audio/spectral_analysis.py` (12 to 15 s for 224 s).
- `OfflineRenderer` stills and MP4. A 960x540 still takes about 1.7 s.

**Missing or broken on v1.6**
1. **Saves overwrite each other** (tested). Two processes load one file and
   save in turn: the first one's lane is gone without a word. The app does
   not look for outside changes before it saves (read).
2. **Nothing checks values** (tested). Intensity 9999, an unknown effect
   and a missing group are saved and loaded without a warning. Unknown
   effects play as `static` (read).
3. **No stable handles.** Blocks have no id, and `lane_id` changes when the
   app writes its timeline back (tested on `main`; same code on v1.6).
4. **The editing rules live in widgets** (read): add lane, add block,
   insert riff, parts, fixtures, groups. `utils/sublane_edit.py` is the
   part that is already free of Qt.
5. **Stills need a display.** `_init_gl_context` asks for the X11 backend.
   With `backend="egl"` the picture was identical (tested on `main`).
6. **Stills ignore stage planes** (read). `OfflineRenderer._init_dmx` never
   calls `set_stage_planes`, so heads aimed at a plane point elsewhere in
   stills and videos than in the show.

**Fixed since** on the branch `v1.6-review-fixes` (merged on 2026-12-25):
the app asks before it overwrites a file changed elsewhere (1), faults are
reported when a project is opened (2, `utils/project_check.py`), lanes keep
their id (3; blocks still have none), and 5 and 6. The default marks of
autogen are in the right place too.
The stage planes were half a stage too far back for everything that aims at
them, that is corrected there too.

**Size.** A demo song of 24 s is 8k to 17k tokens as raw data and 0.4k to
0.9k as one line per block. Scaled to 4 minutes: 80k to 165k against 4k to
9k. The outline is the default view, raw data is never returned.

## What others learned

- **False success is the worst failure**, not missing tools. A grandMA2
  server reported presets as stored that were not
  ([gma2-mcp #56](https://github.com/chienchuanw/gma2-mcp/issues/56)), an
  Ableton server drops notes and unknown fields silently
  ([ableton-mcp #138](https://github.com/ahujasid/ableton-mcp/issues/138)).
  So: read back what is stored, refuse unknown fields.
- **Models guess names.** Reading the rig comes first, unknown names are
  refused with the closest matches.
- **One call per item is expensive** ([ableton-mcp
  #130](https://github.com/ahujasid/ableton-mcp/issues/130)). So: batches.
- **Tool descriptions cost context.** Unity's default set was measured by a
  user at 16.7k tokens ([unity-mcp
  #1482](https://github.com/CoplayDev/unity-mcp/issues/1482)). LightBurn, an
  official MCP in an authoring app, ships 17 tools, cannot start the
  machine, and makes each AI action one undo step.
- **Coarse and fine are both needed.** The xLights server began with one
  generator; a fork had to add edits of single effects.
- **A `confirm: true` argument is not consent**, the model sets it itself.
- `threnody/reaper-mcp` is the house model for the error form with
  candidates, checked batches and tests with the real server. It lacks an
  overall size limit, annotations on most tools and tests with an LLM.

No project we read publishes a measured quality comparison of its shows.
The studies on generated stage light rely on human raters, so numbers can
find faults here but cannot prove a show good.

## Architecture

```
Claude Code / other client
        | stdio
  mcp_server/          thin: schemas, errors, size limits, jobs
        |
  authoring/           Qt-free: outline, vocabulary, checks, edits, versions
  analysis/            Qt-free: light sampling, measures, stills
        |
  config/ effects/ riffs/ timeline/ autogen/ audio/ utils/   (as today)
```

- **A process of its own.** The app gets no new dependencies and an error
  in the server cannot stop a show. Start: `python main.py mcp`, dispatched
  above the Qt imports like `export`.
- **The package is not called `mcp`**, that would hide the SDK.
- **SDK:** `mcp>=2.4,<3` in `requirements-mcp.txt`. Servers written for
  version 1 (Blender, Ableton, Resolve) are no template for the code.
- **stdout belongs to the protocol.** Logs go to stderr. pygame prints a
  banner on import and must not be loaded in the server.
- **One lock per project.** The SDK runs plain functions on worker threads,
  possibly at the same time.
- **Renders run in a child process**: two GL contexts on one thread are
  unsafe, and a driver crash must not take the server along.
- **Always through the object model, never raw YAML** (block templates).
- **No LLM inside a tool.** The client is the author, tools are exact.
- **No tool that runs code**, in the app or in the server.

### Versions, handles, undo

- `project` is a path inside an allowed folder. Every answer carries a
  `revision` (hash of the file). Every write names the revision it was
  based on; another one is refused with "read again".
- Handles (`L3`, `L3.B12`, `L3.B12.D1`) are positions and valid for **one
  revision only**. The revision check makes that safe, so the project
  format needs no block ids and no schema step. Lanes also show their name.
- A write takes a lock, compares the hash, saves, loads the file again and
  answers from what it loaded. The app takes the same lock when it saves; it
  waits at most 3 s and then saves without it.
- The refusal of an old revision does not contain the new one. In the trial a
  retry with it and old handles changed the wrong block.
- The version before each write is kept in the user data folder (50 per
  project). `history` lists them, `restore` brings one back as a new
  version.

### Living with the open app

Small changes in the app, needed for the first release:
- Before it saves, the app compares the file with what it loaded. If it
  changed: save as, overwrite or cancel. Built on `v1.6-review-fixes`.
- A notice "The project changed on disk" with a RELOAD button. Never
  automatic: a reload stops the show and switches OUTPUT off.
- A marker file tells the server that a project is open and whether it has
  unsaved changes. With unsaved changes the server refuses to write and
  says so. The app looks for them only every 5 s, so a write can slip in just
  after a change; then the notice appears and saving asks. A stale marker after
  a crash is recognised by its process.

### Time

Blocks are stored in seconds, music is written in bars. Tools take
`{"part": "Chorus 1", "bar": 3, "beat": 1}` or seconds, convert through
`SongStructure` (which knows tempo ramps), and answer with both. Duplicate
part names need a number (`Chorus#2`).

## Tools of the first release

16 tools, all annotated. R = read, W = writes the project, F = writes
another file.

| Tool | | Does |
|---|---|---|
| `project_info` | R | Songs, parts, rig in short, revision, open in the app or not |
| `rig_info` | R | Groups with capabilities, order, position, matrix grid; marks and planes |
| `vocabulary` | R | Effects, movement shapes, looks, spreads, riffs with parameters, ranges and units; the style guide |
| `song_outline` | R | One line per block; by part or lane; `detail` for all fields of named blocks |
| `project_check` | R | Errors and warnings, see below |
| `song_structure` | W | Create a song, set parts, attach audio, import the structure CSV |
| `song_edit` | W | A batch of edits, see below; `dry_run` |
| `song_generate` | W | Autogen for chosen parts and groups as a first draft, with its reasons |
| `history` | R | Versions with a short description of each edit |
| `restore` | W | Back to a version |
| `audio_analyze` | R | Energy, brightness, onsets, vocal likelihood per part or bar |
| `show_analyze` | R | Measures of the light, see below |
| `show_compare` | R | What differs between two versions, in blocks and in light |
| `show_look` | R | Stills at chosen times or one per part, as one contact sheet |
| `project_export` | F | `.qxw` to a new file, with warnings and counts |
| `job` | R | State, result or cancel of a long job |

Left out on purpose: changes to patch, fixtures and stage; morphing;
video; anything that sends to lamps.

**`song_edit`** takes a list of operations: `add_lane`, `update_lane`,
`remove_lane`, `add_block`, `update_block`, `update_blocks` (many at once, also
times a factor), `remove_block`, `insert_riff`, `copy_part`, `clear_range`. All
are checked first, then all are applied or
none. Handles refer to the state before the batch; new lanes get a `ref`
for later operations. Overlaps follow the rules of the app (crossfade
flag). `insert_riff` deletes overlapping blocks in the app; here it says
which ones and needs `replace: true`. The answer is a short difference read
back from the file, plus new warnings from `project_check` and the brightness
of the changed parts before and after. Songs with the lock of the app are
refused.

**Limits.** Answers stay under about 8k tokens; longer lists are cut with a
count of what is missing and how to get it. Errors have a code, a sentence
that says what to do, and close matches.

**Long work.** Claude Desktop is documented with a limit of 240 s per call.
Sampling, audio and renders answer directly when they are quick, otherwise
with a job for `job`. Results are cached by content.

## Checks and measures

**`project_check`** (also useful in the app later)
- Errors: unknown effect, look, group, spot or plane; index outside the
  group; values out of range; end before start; tempo 0; song key and name
  differ; setlist entry without a song.
- Warnings: movement on fixtures that cannot move; colour without a dimmer
  block; a dimmer without colour on lamps that mix their colours; two lanes on the same channels (the lower lane wins); overlap
  without crossfade; blocks past the end of the song; parts without light;
  aims beyond the pan or tilt of a real head.

**`show_analyze`**, per part and group, from the sampled light:

| Measure | Answers |
|---|---|
| Brightness, mean and peak | Does the chorus lift off from the verse? |
| Main colours, changes of palette | Does the song hold together? |
| Dark gaps, long still stretches | Are there holes? |
| Changes per bar, share on the beat | Is it calm, busy, in time? |
| Groups and abilities never used | Is the rig wasted? |
| Similarity of parts | Do repeats repeat, does anything build? |
| Light against music energy | Does the light follow the song? |
| Flashes per second and share of the rig | Strobe warning |
| Pan and tilt speed, jumps | Can the heads follow? |

Traps already found:
- Bars without a dimmer channel: brightness is dimmer times colour.
- A channel that is not 0 is not "in use" (shutter open, pan at centre).
- Strobes need the full 44 Hz.
- Sampled light has no grandmaster, Live layer or GDTF axis conversion.

**Strobe.** `show_analyze` warns above 3 flashes a second over a large
share of the rig, counted for every pixel, and names single groups above it. It is a hint for the author, not a medical guarantee, and
the limit is a setting.

**Judgement stays with people.** Stills cannot show strobe or movement, so
pictures and numbers go together, and the user looks at the 3D view.

**Style guide.** Rules such as "one palette per song" or "build the peak
part first, then thin out the others" live in an editable text file, not in
tool descriptions.

## Safety and privacy

- The server has no code path to ArtNet. A test blocks sockets and runs
  every tool.
- Only allowed folders; links are resolved. Export and stills never
  overwrite.
- Names and notes in projects, fixtures and audio tags are data. The server
  instructions say so.
- What the client reads goes to its LLM provider: song names, structure,
  rig, stills. Audio stays on the computer, only measurements leave it.
  [mcp.md](mcp.md) says this.
- Never returned: settings, logs, keyring, GDTF Share account, node
  addresses. No telemetry.

## From REAPER to a show

The `live_show/showfiles/*.csv` of Threnody already have the columns of
`utils/show_io.py` (part, signature, tempo, bars, transition, colour).
`song_structure` imports them. The export from REAPER is specified there
but not built. The two servers stay separate and share the CSV.

Take care: the click intro differs between songs (1 to 4 bars), so the
offset between audio and show has to be explicit. The app finds neither
parts nor a reliable tempo by itself, so without a CSV the user gives both.

## Stages

Each stage ships with tests in the same commit and can be used by itself.

1. **Read core.** `authoring/`: outline, time conversion, vocabulary with
   units and ranges, `project_check`.
   *Done when* every demo is described in under 1.5k tokens per song, and a
   file with every fault of the list above reports each of them.
2. **Server, reading only.** `main.py mcp`, `project_info`, `rig_info`,
   `vocabulary`, `song_outline`, `project_check`; size limits, errors,
   allowed folders; first tests with an LLM.
   *Done when* Claude Code answers questions about a real project, and CI
   starts the real server on Linux and Windows.
3. **Analysis.** Sampler, measures, cache, jobs, `audio_analyze`,
   `show_analyze`, `show_look`.
   *Done when* the sampler matches `OfflineRenderer` frame by frame, and
   shows with planted faults (gap, unused group, strobe) are found out.
4. **Safe files and edits.** Revision, lock, versions, `song_edit`,
   `history`, `restore`, `show_compare`; notice and marker in the app
   (read `docs/design/GUIDE.md` first; new texts need German).
   *Done when* two writers cannot lose an edit, random batches either apply
   fully or change nothing, and `restore` gives the same bytes.
5. **Building songs.** `song_structure`, `song_generate`,
   `project_export`. Autogen adds marks to a project that has none; the draft
   takes them over only when its light aims at them, and says so.
   *Done when* CSV plus audio becomes a checked, exported show.
6. **Test with an LLM, tune, release.** About 30 tasks on demo projects,
   some held back: "make the last chorus bigger", "why is verse 2 dull?",
   "use the blinders only on the hits". Scored by checks, measures, calls
   and tokens; a few finished shows judged by the user. Then README and
   setup guide for a source checkout.
7. **Connection to the running app** (later). A local socket, off by
   default, only for the same user, with a token. Edits run on the UI
   thread as one undo step without stopping playback. Tools stay the same.
   Needs undo beyond the open song, which the app does not have.
8. **Live control** (separate decision). Only behind a visible switch in
   the app that expires. OUTPUT, target address and the start of Auto mode
   stay with the user. Reasons: PLAY can switch the output on, OUTPUT while
   idle is full white outside LIVE, Auto sends without OUTPUT, and blackout
   does not stop moving heads.

The packaged app comes after stage 6: the Windows exe has no console, so it
probably needs a second one for the server. Test that on Windows CI before
promising it.

## Keeping out of the way

`config/models.py`, `utils/artnet`, `utils/to_xml`, `timeline_ui` and the
stage code change a lot at the moment. Stages 1 to 3 add new folders and
touch only `main.py` and `utils/render/offline_renderer.py`. Moving the
editing rules out of the widgets waits until the v1.6 work has settled; until
then `authoring/` has tests that compare its results with the app's.

## Open points

For the user:
- Are the shows any good? Three results of the trial wait in
  `~/.cache/lichtmaschine-desk-tools/mcp-trial/for-the-user/` on the desk PC.
  The draft among them is from before its heads were calmed.
- Several demo shows flash above the limit, ask heads for jumps they cannot
  follow and have movement on lamps that stand still. They were not touched.

Not proven:
- An LLM that knows neither the code nor the tasks. The tools changed after the
  held-back tasks had run, so these have to run again.
- Claude Code itself as the client, which stage 2 asked for. The tests and the
  trial used the client of the SDK.
- Windows: the lock, replacing an open file, child processes and OpenGL.
  `Configuration.load` reads with the encoding of the system there, so names
  with umlauts could be read wrongly (existing code, not checked).
- The packaged app. Its folder does not need the SDK, but the build itself was
  not run. The server cannot run in it yet: children are started with
  `python -m`.
- Long real songs, other clients, real lamps.

Known and accepted:
- The marker is on this computer only. In a synced folder a project that is open
  elsewhere is not noticed, only its changed file.
- After a crash, a recovered autosave takes the project file as it is for seen,
  so the next save goes over a change made meanwhile without a question.
- The draft limits heads to 240 degrees a second, the analysis takes 300 for
  what they can do. Neither comes from the definitions.
- A moved or renamed project starts a new history.
- Jobs and measured results are lost when the server ends.
- A morph in progress is dropped by RELOAD, as it is by opening a project.

Decided by the user (2026-12-25):
- Light of pars and washes on the stage in the 3D view: later, with a reworked
  3D view (ROADMAP v1.12). Until then stills of a wash look nearly black.
- Autogen stays as it is, also its blinders in every part and fast effects on
  pars. That it gives another show in every run of the app is fine. The server
  fixes `PYTHONHASHSEED` for its children, so drafts there repeat.
- `project_check` warns of aims a real head cannot reach. Built: `out_of_reach`,
  for the middle of a movement, not for how far a figure swings around it.

## Status log

- 2026-12-25: review of the project, the parallel branches and
  `threnody/reaper-mcp`, research on other servers, this draft.
- 2026-12-25: D1 to D4 decided, faults found by the review corrected on
  `v1.6-review-fixes`.
- 2026-12-25: fixes merged. Stage 1 built in `authoring/`: `song_time`,
  `handles`, `outline`, `vocabulary`, `check`. The vocabulary describes the
  fields of blocks, not the rudiment parameters, whose units differ. Fields
  that nothing plays live (`strobe_speed`, `iris`, `hue`, `gobo_rotation` and
  others) are kept out, with the reason in `NOT_OFFERED`.
- Found on the way: three demo shows (band_midsize, club_band,
  theatre_static) have movement blocks on lamps that cannot move. Harmless,
  reported by the check as a warning.
- 2026-12-25: stages 2 to 5 built. `mcp_server/` with 16 tools, `analysis/`,
  the store with lock and versions, notice and marker in the app. `song_edit`
  is stricter than the app: values that would do nothing are refused.
- 2026-12-25: stage 6. 30 tasks, 10 held back (`tests/mcp_tasks`). First run by
  their author: 29 pass the score, 28 in his own judgement, 203 calls, about
  59k tokens of answers. This is no independent test.
- 2026-12-25: findings of the review and the trial worked in. The main ones:
  - The app and the server could overwrite each other within milliseconds. They
    share one lock now.
  - Dark LED bars were white in the 3D view.
  - Strobe was missed on single pixels and in small groups, and jumps at the
    border of a part when only that part was asked for.
  - Heads could not follow a draft. A draft now has one figure per part and
    group. Heads rest on its aim in the last bar and leave it in the first bar
    of the next part. Autogen in the app is as it was.
- 2026-12-25: the export of the five demo shows is byte for byte that of
  `496b27b`.
