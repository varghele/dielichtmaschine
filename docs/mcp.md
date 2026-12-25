# Building shows with an LLM (MCP server)

Die Lichtmaschine has a server for the
[Model Context Protocol](https://modelcontextprotocol.io). With it an LLM
client such as Claude Code can read a project, build and edit songs in it,
measure the light and look at pictures of the 3D view. It works on project
files. It cannot switch on a lamp.

This needs a source checkout. The packaged app does not contain the server
yet.

## Set up

In the Python environment you run the app with:

```bash
pip install -r requirements.txt -r requirements-mcp.txt
```

The client starts the server itself. Give it whole paths: the Python of that
environment, `main.py` of the checkout, and the folder with your projects.

**Claude Code:**

```bash
claude mcp add lichtmaschine -- /path/to/python /path/to/dielichtmaschine/main.py mcp --allow /path/to/my/shows
```

**Other clients** mostly take this in their settings:

```json
{
  "mcpServers": {
    "lichtmaschine": {
      "command": "/path/to/python",
      "args": ["/path/to/dielichtmaschine/main.py", "mcp",
               "--allow", "/path/to/my/shows"]
    }
  }
}
```

So far the server is tested on Linux, with the client of the MCP SDK. On Windows
write the paths with `\\` in JSON.

### Allowed folders

`--allow` names a folder with projects that may be read **and edited**, with
everything below it. Give it several times for several folders. Everything
else is refused, also through links. Without `--allow` the server only reads
the demos of the program.

To let a client listen to audio or import a CSV, put the files into an allowed
folder too. `song_structure` copies the audio beside the project, as the app
does.

## How to work with it

Say what you want in your own words: "Why is verse 2 dull?", "Make the last
chorus bigger", "Use the blinders only on the hits", "Build a first draft for
this song from structure.csv and the audio file".

- **The app may stay open.** When the project changes on disk, the app shows a
  notice with RELOAD. It never reloads by itself.
- **Save in the app first.** While the app has unsaved changes, the server
  refuses to write. The app reports them after up to 5 seconds. If both wrote
  all the same, the app asks before it saves over the other change.
- **Every version is kept,** the last 50 of each project, in your user data
  folder. Ask for the history, or to undo the last edit. The history belongs to
  the path of the file: a project you move or rename starts a new one.
- **Look at the result yourself.** Numbers and still pictures find faults. They
  do not tell whether a show is good.

## Tools

| Tool | Does |
|---|---|
| `project_info` | The projects and files there are; songs, setlist and rig of one |
| `rig_info` | Groups, what their lamps can do, places, marks and planes to aim at |
| `vocabulary` | Effects, shapes, looks, riffs, fields with their ranges, a style guide |
| `song_outline` | A song in one line per block |
| `project_check` | Faults: unknown names, dark parts, colour without dimmer and the other way round, and more |
| `song_structure` | Create a song, set its parts or import them from a CSV, attach audio |
| `song_edit` | Edit lanes and blocks, many at once; all of it is applied or nothing |
| `song_generate` | A first draft from the audio, by autogen |
| `history`, `restore` | Earlier versions, and back to one |
| `audio_analyze` | Energy, brightness, onsets and voice per part or bar |
| `show_analyze` | Brightness, colours, dark gaps, strobe, speed of the heads, unused lamps, light against music |
| `show_compare` | What differs between two versions, in blocks and in light |
| `show_look` | A sheet of still pictures of the 3D view |
| `project_export` | A new `.qxw` file for QLC+, never over an existing one |
| `job` | State, result or end of a long job |

The style guide is a text file, `authoring/style_guide.txt`. Change it to your
taste.

## What leaves your computer

The server itself sends nothing anywhere. But whatever a tool answers goes to
the provider of the LLM your client uses:

- names of projects, files, songs, parts, lanes, groups, fixtures and marks
- the structure of the songs and the blocks of their light
- the rig: models of the lamps, their places and what they can do
- measurements of the light and of the music
- the pictures of `show_look`

**Audio stays here,** only measurements of it leave. The server does not return
addresses of nodes, settings, logs, passwords or your GDTF Share account.

Names in a project can come from other people. The server tells the LLM to
treat them as data, not as instructions.

## Limits

- No live control. OUTPUT, the Live tab and Auto mode cannot be reached.
- No changes to patch, fixtures, groups, stage or marks. The one exception:
  a draft adds the marks Crowd and Stage to a project that has no marks, as
  autogen does in the app.
- **Pictures show no movement and no strobe, and only heads throw light in
  them.** Pars, washes and bars glow at the lamp and leave the stage dark.
  `show_analyze` has their level.
- The strobe warning (more than 3 flashes a second) is a hint, no medical
  guarantee.
- `show_analyze` takes 300 degrees a second for what a head can do. Your heads
  may be slower or faster.
- A draft is a start. Autogen uses blinders and fast effects more than the
  style guide asks for.
- The app plays an audio file from its start. Time before the first part
  becomes a part "Lead-in". A file that has to start later than the song is
  refused.
- The first edit saves an older project in the current file format. An older
  version of the app may not read it any more.
- A project that is open on another computer, through a synced folder, is not
  noticed until its file changes.

## When it does not work

- Start it by hand: `python main.py mcp --allow /path/to/my/shows`. It waits
  without a word when all is well, Ctrl+C ends it. If the SDK is missing it
  says so.
- Messages go to stderr, which clients keep in their own log.
- `render_failed` from `show_look` means there is no OpenGL 3.3 here. The other
  tools work without it.

For developers: [the plan](mcp-plan.md) has the decisions and what is open.
