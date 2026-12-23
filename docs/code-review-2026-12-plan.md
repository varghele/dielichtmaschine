# Code review 2026-12: findings and fix plan

Whole-codebase review of 2026-12-23, run on `v1.7-timeline-ergonomics` at
`14300e5` (file and line references are from there). 63 distinct bugs, each
reproduced by a second reader: 20 high, 34 medium, 9 low, plus 18 UI
consistency findings.

Decided 2026-12-23: the 20 high findings are fixed on `v1.5.6-housekeeping`,
then the medium and low findings and the UI consistency defects, then the
design guide (`docs/design/GUIDE.md`, written). v1.5.6 is merged into v1.7 after that.
Repro scripts named below lived in a temporary folder and are not kept.

## Status log

- 2026-12-23: plan written, fixes of the high findings started.
- 2026-12-23: #5 done, `fix(morph): config_hash and the autosave fallback leave the live project's location alone`. New `Configuration.write_copy` (same bytes as `save`, so the hash is unchanged). Tests: `tests/e2e/test_project_file_safety.py::TestConfigHashLeavesTheProjectAlone`.
- 2026-12-23: #41 done, `fix(shows): opening a song never handles input on a half-built timeline`. The load no longer pumps events, and a load requested during a load runs after it. Tests: `tests/e2e/test_shows_tab_sync.py::TestSteppingThroughTheSelector`.
- 2026-12-23: #49 done, `fix(audio): files with the same name no longer overwrite each other in the project`. Shared helper `utils/audio_bundle.py` (never overwrites, reuses equal content); #9 can use it in `utils/config_merge.py`. Tests: `tests/e2e/test_project_file_safety.py::TestSameNamedAudioFiles`.
- 2026-12-23: #1 and #2 done, `fix(shows): the Shows tab writes back only its own edits and picks up outside changes`. One rule for the tab's widget copy: `save_to_config` writes only lanes or audio changed on the tab since the last load or write, into the song object it loaded; `sync_from_config` is the one call for everything that writes to songs from outside. Because the open song now stores its audio by name like every other song, Save As copies the bundle along. Tests: `tests/e2e/test_shows_tab_sync.py::TestStructureWritesSurvive` and `::TestAudioReference`.
- 2026-12-23: #3 done, `fix(structure): the Structure and Shows tabs follow each other's song, also after rename and delete`. The hook goes through `window()`; `MainWindow.on_show_selected` uses `sync_from_config` and does not follow while a show runs or a chase is armed. Tests: `tests/e2e/test_shows_tab_sync.py::TestSongSelectionSync`.
- 2026-12-23: #43 done, `fix(import): a song imported over the open one is loaded on the Shows tab and saved`. Tests: `tests/e2e/test_shows_tab_sync.py::TestImportOverTheOpenSong`.
- 2026-12-23: #4 done, `fix(import): a QLC+ workspace import starts an untitled project and asks before replacing one`. It also goes through `_rebind_tabs_to_config` now. Tests: `tests/e2e/test_project_file_safety.py::TestWorkspaceImport`.
- 2026-12-23: #3 review follow-up, `fix(app): closing the window waits for the audio decodes of both song tabs`: opening a song now decodes its audio on both tabs, and closing (or tearing down) the window destroyed the Structure tab's running QThread, which aborts the process; it was also behind sporadic e2e worker deaths. Tests: `tests/e2e/test_shows_tab_sync.py::TestSongSelectionSync::test_closing_waits_for_the_decodes_of_both_tabs`.
- 2026-12-23: #3 and #2 review follow-up, `fix(structure): a slow audio decode no longer replaces the file just picked on the Shows tab`: a decode that only opening the song started no longer writes a reference that changed meanwhile; the Structure tab resolves audio through `resolve_audio_file` like the Shows tab. Tests: `tests/e2e/test_shows_tab_sync.py::TestSongSelectionSync::test_slow_decode_there_keeps_the_file_just_picked_here` and `::TestAudioReference::test_absolute_path_from_another_pc_is_found_in_the_bundle`.
- 2026-12-23: #1 and #49 review follow-up, `fix(shows): audio reloaded on the Structure tab under the same name reaches the Shows tab`: `sync_from_config` compares the file behind the reference with the loaded one, not the names. Tests: `tests/e2e/test_shows_tab_sync.py::TestStructureWritesSurvive::test_missing_file_loaded_again_there_plays_on_the_shows_tab` and `::test_other_file_of_the_same_name_replaces_the_first`.
- 2026-12-23: #1 review follow-up, `fix(render): the video render finds song audio in the project's audiofiles folder`: the open song is stored by name since the fix, and `OfflineRenderer` looked such names up only under `shows_directory`. Tests: `tests/e2e/test_shows_tab_sync.py::TestAudioReference::test_video_render_finds_the_open_songs_audio`.
- 2026-12-23: #1 review follow-up, `fix(audio): Save As also takes along bundled files stored by absolute path`: older versions stored the open song's bundled file by absolute path, and Save As skipped those. Tests: `tests/e2e/test_shows_tab_sync.py::TestAudioReference::test_save_as_takes_absolute_references_into_the_bundle_along`.
- 2026-12-23: #18 done, `fix(output): stopping Auto mode no longer stops an output others still need`. The arbiter's loop has owners (`start(owner)` / `release_loop(owner)`), used by the OUTPUT switch, Auto and the pre-flight. Found on the way and fixed with it: after Auto the shared output stayed on Auto's node and preview, and a refused Auto start redirected the playing show. Tests: `tests/e2e/test_output_follows_rig.py::TestAutoAndOutputShareTheLoop`, `tests/unit/test_output_arbiter.py::TestSharedLoop`.
- 2026-12-23: #21 done, `fix(shows): switching OUTPUT on during a song joins it at the current position`. New `ShowsArtNetController.join_playback` claims the slot before the loop starts, so no idle frame flashes. Tests: `tests/e2e/test_output_follows_rig.py::TestOutputOnMidSong`.
- 2026-12-23: #23 and #58 done, `fix(output): address edits and new fixture models reach the running output`. One place in the shell, `MainWindow.sync_output_rig` (called by `on_groups_changed`, gated by `rig_fingerprint`: 0.03 ms unchanged, about 3 ms for a rebuild with 300 fixtures), refreshes the timeline controller, Auto, the arbiter and the staged live slots (which keep their beat). The inspector's universe, address and name edits are debounced. Tests: `tests/e2e/test_output_follows_rig.py::TestRigEditsReachTheOutput`.
- 2026-12-23: #17 done, `fix(app): opening another project moves the DMX output to its rig`. `_rebind_tabs_to_config` disarms the chase, stops the show and Auto and blacks the old rig out on its own node before anything is rebound, then registers the new rig and switches OUTPUT back on if it was on. Tests: `tests/e2e/test_output_follows_rig.py::TestOpeningAnotherProject`.
- 2026-12-23: #17 review follow-up, `fix(app): the old rig does not flash white when another project is opened`: the output is released before the show stops, so no idle frame reaches the old rig. Tests: `tests/e2e/test_output_follows_rig.py::TestOpeningAnotherProject::test_no_white_flash_on_the_old_rig`.
- 2026-12-23: #21 review follow-up, `fix(shows): a song kept off the output by Auto, or paused, is back on it afterwards`: `MainWindow.take_output_back` (Auto stopped) sends a song that was refused at PLAY, and OUTPUT off and on holds a paused song's look again. Both showed the full-white idle look. Tests: `tests/e2e/test_output_follows_rig.py::TestAutoAndOutputShareTheLoop`, `::TestOutputOnMidSong`.
- 2026-12-23: #21 review follow-up, `fix(output): removed and muted lanes and the previous song let go of the rig`: a lane removed or muted inside a running block kept its light (also across OUTPUT off and on), and a song without a timeline played the previous song's lanes. Tests: `tests/e2e/test_output_follows_rig.py::TestOutputOnMidSong`.
- 2026-12-23: #58 review follow-up, `fix(output): Target IP edits and removed universes no longer lose the rig`: an existing output controller never asked for the Target IP again, now OUTPUT and PLAY do; after removing a universe that still has fixtures, a song showed the full-white idle look on them. Tests: `tests/e2e/test_output_follows_rig.py::TestRigEditsReachTheOutput::test_target_ip_from_the_next_output_or_play`, `::test_song_plays_on_when_its_universe_is_removed`.
- 2026-12-23: #19 done, `fix(shows): a song without audio no longer runs on the previous song's player`. `_get_current_position` asks the player only while it plays, as `_update_playback` does. Tests: `tests/e2e/test_song_clock.py::test_song_without_audio_after_one_with_audio`.
- 2026-12-23: #22 done, `fix(audio): a song longer than its audio file plays to its end`. The player's clock is no longer held at the end of the file and starts and seeks past it in silence, which covers both tabs; a seek the mixer refuses still moves the clock. The transport has no looping. Tests: `tests/e2e/test_song_clock.py::TestAudioShorterThanTheSong`, `tests/unit/test_song_audio_player.py::TestPositionPastTheFile`.
- 2026-12-23: #20 done, `fix(timecode): a chased show survives leaving the Shows tab and resumes when stopped`. Leaving the tab no longer pauses while the chase is armed, returning to it does not reload a running show, and the runner restarts the current song when the transport is not playing, except in its last 0.25 s (it may finish that much ahead of the timecode). Tests: `tests/e2e/test_ltc_chase_e2e.py::TestChasedShowKeepsRunning`, `tests/unit/test_setlist_runner.py::TestResume`.
- 2026-12-23: #20 review follow-up, `fix(timecode): the chase returns to its own song, plays its new parts and ends with the window`: a song started on the LIVE tab during a signal loss was driven to the desk song's position when timecode came back; a song with parts added on the Structure tab (#48, still open for manual playback) was started and stopped on every tick after its old end; closing the window left the chase armed, and it started the show again if another window kept the app running. Tests: `tests/e2e/test_ltc_chase_e2e.py::TestChasedShowKeepsRunning`, `tests/unit/test_setlist_runner.py::TestResume`.
- 2026-12-23: #22 review follow-up, `fix(audio): lights and sound stay together after a seek in a long MP3`: the #22 fix started the clock before the mixer had found the position (about 0.1 s late in a 4 minute MP3), so the lights led the sound after a seek; it counts from the sound again. The chase, which would then seek on every tick (as it did before #22), aims ahead by the measured time. Tests: `tests/e2e/test_song_clock.py::test_chase_settles_when_the_mixer_starts_slowly`, `tests/unit/test_song_audio_player.py::TestPositionPastTheFile::test_seek_counts_from_when_the_sound_starts`.
- 2026-12-23: #7 done, `fix(morph): spatial subset groups keep their fixtures after a save`. The chosen fixtures get the subset as a secondary membership in `Fixture.groups` (primary unchanged); an existing but empty subset group is filled again. Tests: `tests/unit/test_morph_compile.py::TestTransforms` (the two `test_spatial_subset_*` round-trip and refill tests), `tests/e2e/test_morph_screen_shell.py::TestMorphScreenShell::test_committed_subset_group_survives_the_venue_save`.
- 2026-12-23: #44 done, `fix(timeline): the first effect deleted from its context menu can be undone`. An empty `QUndoStack` is falsy; the check is `is not None` now. A scan of every truth test in the code against all PyQt6 classes with a length found no second real case (the `if layout:` checks in `gui/gui.py` run on placeholders without a layout). Tests: `tests/e2e/test_timeline_undo_e2e.py::TestDeleteEffect`.
- 2026-12-23: #45 done, `fix(timeline): undo and redo follow a lane that was removed and restored`. The block commands hold the runtime lane and look its widget up on the Shows tab when they run; Autogen with Replace clears the stack. Found on the way: blocks were found by equality, so undoing a paste onto its original removed the original. Tests: `tests/e2e/test_timeline_undo_e2e.py::TestLaneRebuiltInBetween`, `::test_undoing_a_paste_removes_the_copy_not_its_equal`.
- 2026-12-23: #57 done, `fix(stage): the orientation panel keeps invert flags and writes only what was edited`. The panel loads the flags of the whole selection (mixed = partially checked), tracks the changed fields (pose, height, each flag), and the inline path writes only those; the modal still applies pose and height as a whole, the flags only when clicked. Found on the way: the panel kept the previous project's configuration after another one was opened. A mixed box has no look of its own in the theme yet (it paints like an unticked one). Tests: `tests/e2e/test_stage_inspector.py`, `tests/unit/test_dmx_invert.py::TestOrientationPanelUI`.
- 2026-12-23: #57 review follow-up, `fix(stage): corrections from the venue pre-flight survive the next edit on the Stage tab`: the pre-flight writes to the config behind the Stage tab, which kept the old values in its plan and panel; the next edit there wrote the old orientation and height back. Tests: `tests/e2e/test_stage_inspector.py::test_a_venue_preflight_correction_survives_the_next_stage_edit`.
- 2026-12-23: #57 review follow-up, `fix(stage): the invert boxes are redrawn when a mixed selection becomes uniform`: a partially checked box counts as checked for Qt, so ticking it from code did not repaint it and an inverted head looked not inverted. Tests: `tests/e2e/test_stage_inspector.py::test_the_box_is_redrawn_when_the_selection_is_no_longer_mixed`.
- 2026-12-23: #16 done, `fix(import): the lighting-table wizard reads 2.101 as universe 2 address 101`. Three digits after the separator are required: a sheet that stored 2.100 as a number shows "2.1", which is a row error now, like every other fraction. Tests: `tests/unit/test_csv_table_import.py::TestBuildFixtures::test_universe_dot_address`, `::test_unclear_patch_is_a_row_error`.
- 2026-12-23: #15 done, `fix(config): a project with only empty effect blocks keeps their times and names`. Load only: `expand_compact` skipped a file that has `light_block_defs` but no `block_defs`; the file format is unchanged, so no schema step. Tests: `tests/unit/test_compact_serializer.py::TestBackwardCompat::test_all_empty_blocks_keep_time_and_name`.
- 2026-12-23: #14 done, `fix(fixtures): duplicate and the JSON rig export keep the pan/tilt invert flags`. Duplicate is a deep copy with a new name and patch. The CSV rig sheet has fixed columns and still carries no invert flags. Tests: `tests/unit/test_fixtures_tab.py::test_duplicate_copies_every_property`, `tests/unit/test_fixture_io.py::TestJsonRoundTrip::test_invert_flags_and_calibration`.
- 2026-12-23: #8 done, `fix(structure): deleting a song keeps audio other songs still use`. The bundled file is remembered at delete and removed after the next real save if no song of the project resolves to it (`utils/audio_bundle.py::delete_unused_audio`). Tests: `tests/e2e/test_song_audio_files.py::TestDeletingASong`.
- 2026-12-23: #9 and #13 done, `fix(import): imported shows bring their own audio, and .lms projects can be picked`. `utils/config_merge.py` copies through `bundle_audio_file`; without copying, a song whose name would resolve to another file refers to the original. Tests: `tests/e2e/test_song_audio_files.py::TestImportShowsFromConfig`, `tests/unit/test_config_merge.py::TestAudioCopy`.
- 2026-12-23: #11 and #70 done, `fix(fixtures): group settings survive saves and edits, and none reach the next project`. `_update_groups` keeps the group objects and only renews their members; the tab's colour memory is cleared on a config swap and never overrides a colour the project has. The CLI export read no intensities at all and takes the project's now. Demo rig and show exports: 0 of 10 changed. Tests: `tests/e2e/test_project_switch.py::TestNothingLeaksIntoTheNextProject`, `::TestExportIntensity`, `tests/unit/test_fixtures_tab.py::test_an_imported_group_colour_wins_over_the_remembered_one`, `tests/unit/test_fixture_io.py::TestApplyFixtureList::test_append_keeps_groups_that_wait_for_fixtures`.
- 2026-12-23: #12 and #67 done, `fix(stage): fixtures are matched by identity, so a rename or a shared name loses nothing`. Each stage item holds its `Fixture`; the plan, the orientation panel, "apply to group" and the layer view stopped looking fixtures up by name. The native output's channel maps, the Live, pause and pre-flight layers, the shape planes and the 3D view had the same name key, so a second fixture of a name stayed dark; `add_channel_map` / `channel_map_of` give each its own. Saved group order handles repeated names. #67 is reproducible until the delayed refresh after a rename (400 ms or the tab change) has run. Tests: `tests/e2e/test_fixture_names.py`.
- 2026-12-23: #10 and #69 done, `fix(stage): renaming a mark or a layer takes everything that names it along`. `Configuration.rename_spot` rewrites all songs under the timeline edit lock; `StageView.spot_renamed` tells the shell, which updates unsaved lane widgets, the undo history, the clipboard and the Live state. Deleting a mark in use asks. `_edit_layer` and `_remove_layer` update `stage_elements`. Scene library files are per user, not per project, and are not rewritten. Tests: `tests/e2e/test_stage_renames.py`.
- 2026-12-23: #71 done, `fix(autosave): no recovery file outlives a save`. `_clear_autosave` waits for the running writer first; a recovered backup is adopted, so the next save clears it also under another path. Tests: `tests/e2e/test_project_switch.py::TestNoRecoveryFileOutlivesASave`.
- 2026-12-23: #72 done, `fix(shell): opening a project is not an unsaved change`. `FixturesTab.complete_config` and `MainWindow._name_bundled_audio` fill in what the tabs added later, and the clean baseline is taken after the rebind unless a legacy song was converted in it. Schema steps in `Configuration.load` were never meant to raise the marker and no longer do by accident. Tests: `tests/e2e/test_project_switch.py::TestOpeningIsNotAnEdit`.
- 2026-12-23: #8 follow-up, `fix(structure): deleting a song keeps audio another project in the folder uses`. Deleting songs and then Save As next to the original took the original's audio. `utils/audio_bundle.py::used_by_neighbour` reads the other project files first; one it cannot read counts as a user. Tests: `tests/e2e/test_song_audio_files.py::TestDeletingASong::test_kept_for_the_other_project_in_the_folder`, `::test_other_files_in_the_folder`.
- 2026-12-23: #9 follow-up, `fix(import): shows imported into an unsaved project keep their audio`. Without a bundle folder the song got a bare file name and a false "not found"; it refers to the original now, as every import without a copy does. Tests: `tests/e2e/test_song_audio_files.py::TestImportShowsFromConfig::test_into_a_project_that_was_never_saved`.
- 2026-12-23: #10 follow-up, `fix(stage): a movement trimmed off a block follows a renamed mark`. The undo history also holds the movements an edge trim dropped (`EnvelopeState`); undo brought them back with the old name. Tests: `tests/e2e/test_stage_renames.py::TestRenamedMark::test_a_movement_trimmed_off_follows`.
- 2026-12-23: #12 and #67 follow-up, `fix(output): a fixture never drives its namesake and keeps its light during a rename`. `channel_map_of` fell back to the namesake's map when a fixture has no definition, and found nothing between a rename and the rebuild of the maps. Tests: `tests/e2e/test_fixture_names.py::TestTwoFixturesWithOneName::test_an_unknown_model_does_not_drive_its_namesake`, `::test_a_fixture_keeps_its_light_while_it_is_renamed`.
- 2026-12-23: #71 follow-up, `fix(autosave): saving a project leaves the recovery file of another one alone`. The manager remembered the last backup across a project switch, so saving B deleted the backup of unsaved work in A (or of recovered untitled work). `AutosaveManager.prime` forgets it. Tests: `tests/e2e/test_project_switch.py::TestNoRecoveryFileOutlivesASave::test_the_other_projects_backup_is_not_cleared`.
- 2026-12-23: #24 done, `fix(output): DMX goes out on the ArtNet universe number set in the Setup tab`. One rule, `universe_mapping_from_config` in `utils/artnet/arbiter.py` (subnet x 16 + universe; two universes never share a number), used by the shell, Auto's table (which stores only the user's own numbers now), the pre-flight (a venue file drives its own node and numbers) and the viewer feed. Schema step 1 to 2 turns the numbers the app had filled in itself into what was sent so far. The field labelled "Net" is the subnet everywhere else (file, card), so it counts as one; the label is unchanged. Tests: `tests/e2e/test_output_follows_rig.py::TestConfiguredUniverseNumber`, `tests/unit/test_output_arbiter.py::TestUniverseMappingFromConfig`, `tests/unit/test_config_migrations.py::TestV1ArtnetUniverseNumbers`, `tests/unit/test_auto_settings.py`, `tests/unit/test_visualizer_frame.py::TestArtnetUniverseNumbers`.
- 2026-12-23: #25 done, `fix(auto): the previews get DMX again after Auto mode stops`. Node, universe numbers and mirror were already handed back since #18; what was left: the Shows tab's preview stood still until the next PLAY, and a refused Auto start with the mirror unticked switched the mirror off under the playing show for a moment. Tests: `tests/e2e/test_output_follows_rig.py::TestAutoAndOutputShareTheLoop::test_auto_leaves_nothing_of_its_routing_behind`, `::test_refused_auto_start_leaves_the_mirror_on`.
- 2026-12-23: #26 done, `fix(output): an LED bar shows its colour again when the dimmer block ends first`. The factors are dropped at the start of a frame unless a dimmer block still runs on the bar (kept then, because a colour lane above the dimmer lane reads them). Export and the video render were checked by reading: the export has no such state, the render uses the same renderer and gains the fix. Tests: `tests/unit/test_playback_history.py`.
- 2026-12-23: #29 done, `fix(auto): the movement speed limit is degrees per second at any frame rate`. The limiter works on every head's final pan and tilt of a frame, with the time since the last frame (at most 0.1 s) and the head's own ranges; it also holds the way to the idle centre and back, which jumped. Tests: `tests/unit/test_movement_speed_limit.py`.
- 2026-12-23: #27 done, `fix(timecode): setlist edits reach an armed chase without touching the running song`. `_ltc_tick` compares a signature of entries, triggers and song lengths (0.02 ms with 40 songs) and rebuilds the runner's windows; the running song keeps the window it was started in and is followed under a new name. The second case (another project) is covered since #17: opening one disarms the chase. Tests: `tests/e2e/test_ltc_chase_e2e.py::TestSetlistEditsWhileArmed`, `tests/unit/test_setlist_runner.py::TestEditsWhileASongRuns`.
- 2026-12-23: #28 done, `fix(live): a running movement shape follows moved marks and fixtures`. The repatch and project-load parts are covered by the high fixes (`sync_output_rig` restages, `_rebind_output` syncs the binders); tests added for a project with and without the group and for a mode change. Still open was the position: a shape kept the anchors of the moment it was staged, so a mark, element or head moved on the Stage tab was ignored; the binder now restages when the stage geometry changed (checked on tab changes and stage edits, not per frame). Tests: `tests/e2e/test_output_follows_rig.py::TestLiveEffectsFollow`.
- 2026-12-23: #37 done, `fix(shows): SOLO silences the other lanes in playback, video and export`. One rule, `config.models.audible_lanes` (not muted, and soloed once any lane is; MUTE wins over SOLO), read by the timeline controller, the offline renderer and the export. The export does with SOLO what it does with MUTE: the tracks are all written, the silent ones with `isMute="1"`. Export hashes of the 5 demo rigs and 5 demo shows unchanged (none of them soloes). Tests: `tests/e2e/test_output_follows_rig.py::test_solo_silences_the_other_lanes_while_playing`, `tests/unit/test_render.py::test_mute_and_solo_pick_the_lanes_of_the_video`, `tests/unit/test_shows_to_xml.py::TestLanesTheExportLeavesOut::test_solo_exports_the_other_lanes_muted`.
- 2026-12-23: #64 done, `fix(visualizer): the 3D views follow address, universe and mode edits`. `FixtureManager` rebuilds a renderer when anything of the payload it was built from changed, not only the pose; an unchanged rig of 60 fixtures costs 0.1 ms. The standalone viewer also gets rig edits from the Fixtures tab and a new ArtNet number from Setup (`ShowsTab.refresh_viewer_feed`, 0.6 ms). Tests: `tests/unit/test_fixture_manager_updates.py`, `tests/e2e/test_viewer_feed.py::TestPatchEdits`.
- 2026-12-23: #77 done, `fix(visualizer): the viewer feed serves the project that is open`. The project switch sends the new rig to a running feed, also for projects without songs, and starting the feed again takes the open project. Tests: `tests/e2e/test_viewer_feed.py::TestProjectSwitch`.
- 2026-12-23: #66 done, `fix(live): the LIVE tab knows the groups of the Fixtures tab at once`. `on_groups_changed` refreshes the Live tab (before the output, so a pattern on a deleted group ends with it) and the tiles are rebuilt when a name, colour or fixture count changed. There is no group rename on the Fixtures tab; moving the fixtures to a new group counts as a new group. Tests: `tests/e2e/test_output_follows_rig.py::TestLiveTabFollowsTheGroups`.
- 2026-12-23: #24 follow-up, `fix(output): the viewer's mirror stays on the project's ArtNet numbers`. The viewer reads its DMX on the numbers of the open project, but the mirror sent Auto's own numbers, or a venue file's, so it went dark; after a number was edited while output streams the two could disagree as well. The arbiter keeps a mapping for the mirror (`set_viewer_mapping`), changed together with what the viewer is told (`MainWindow._sync_viewer_numbers`). Tests: `tests/e2e/test_output_follows_rig.py::TestConfiguredUniverseNumber::test_auto_keeps_a_number_of_its_own`, `::test_preflight_of_a_venue_file`, `::test_a_number_typed_while_output_streams`.
- 2026-12-23: #24 follow-up, `fix(preflight): every item of a venue file drives the venue's node`. From the second DRIVE on, the pre-flight went to the open project's node and universe numbers: asking for the shared output puts the project's routing back. The dialog asks once. Tests: `tests/e2e/test_output_follows_rig.py::TestConfiguredUniverseNumber::test_preflight_of_a_venue_file`.
- 2026-12-23: #26 follow-up, `fix(auto): FILL NOW cannot drop a frame of the LED bars`. The clean-up of ended dimmer factors read a running block twice while Auto's FILL NOW can end it from the UI thread; the frame was then lost. Tests: `tests/unit/test_playback_history.py::test_a_dimmer_block_ended_from_another_thread_mid_frame`.
- 2026-12-23: #30 and #33 done, `fix(autogen): generated blocks follow the meter and gradual tempo of their section`. One bar-time formula: `SongStructure.get_bars_duration`, shared with the part durations and the bar grid. Autogen output of the five demo rigs (demo parts and a constant-tempo 4/4 song with odd tempos) is identical to before. Tests: `tests/unit/test_autogen_sections.py::TestBlocksFillTheirSection`.
- 2026-12-23: #34 done, `fix(autogen): a repeated section name gets its own audio analysis`. Sections and parts are paired by place, also in the Structure tab's AUDIO ANALYSIS rows. Tests: `tests/unit/test_autogen_sections.py::TestRepeatedSectionNames` and `::TestStructureTabFlow::test_analysis_rows_show_the_selected_repeat`.
- 2026-12-23: #39 done, `fix(autogen): groups without fixtures give the no-lanes message, not a Python error`. Tests: `tests/unit/test_autogen_sections.py::TestStructureTabFlow::test_groups_without_fixtures_say_so`.
- 2026-12-23: #32 done, `fix(export): a second export aims plane movements at the current stage`. No cache on the config; a sequence computes the planes once. The other caches the export reads (definitions, yoke, physical ranges) depend on the fixture library only and are cleared on a rescan. The export also turned a freshly opened project dirty because the Stage tab writes back equal but not pickle-identical values; it writes only real differences now. Tests: `tests/e2e/test_workspace_export.py::TestExportingTwice` and `::test_exporting_is_not_an_edit`.
- 2026-12-23: #38 done, `fix(export): the generated pause show never touches a song of the project`. The show and its MIDI input device go onto a shallow copy of the config; before, the device was added to the project after the inputs were written, so only the second export had it. Tests: `tests/e2e/test_workspace_export.py::TestPauseShow`.
- 2026-12-23: #31 done, `fix(export): long and off-tempo strobes keep flashing in the QLC+ workspace`. The 512-step cap is gone; above 512 steps a block whose effects repeat becomes a `Loop` sequence of one period with a `Duration` on its ShowFunction (`utils/to_xml/sequence_loop.py`), everything else is written out. Second cause found on the way: the strobe's step came from the tempo, but the effect runs at 2 Hz times speed, so it aliased in short blocks too, away from 120 BPM. Hashes: 5 of 5 demo rigs identical, 2 of 5 demo shows change (`band_midsize`, `festival_mainstage`: 5 strobe sequences each). Not checked in QLC+ itself: a looped clip on the show timeline. Tests: `tests/unit/test_long_effect_export.py` (plays the exported workspace back against the effects).
- 2026-12-23: #35 done, `fix(export): master effects and scenes count a fixture in two groups once`. Under its primary group (first group wins). Tests: `tests/unit/test_master_presets.py::TestFixtureInTwoGroups` (whose export helper fails on any scene with a fixture twice).
- 2026-12-23: #36 done, `fix(export): master presets open every dimmer and use the fixture's own colour wheel`. One helper (`_color_look`) for colours, scenes and Party, following the group colour scenes, and `_dimmer_channels` for every effect. Hashes: 5 of 5 demo rigs and 5 of 5 demo shows change, each in the same 35 scenes (7 Scene, 5 Color, 7 Party, 8 Pulse, 8 Sparkle steps). Tests: `tests/unit/test_master_presets.py::TestMastersOpenEveryDimmer`.
- 2026-12-23: #46 done, `fix(timeline): SNAP off applies to moving, resizing and drawing effects`. An effect reads the state of its lane instead of keeping a copy that nothing updated. Tests: `tests/e2e/test_timeline_editing.py::TestSnapChip`.
- 2026-12-23: #47 done, `fix(timeline): a lane's row and effects follow the targets it gets`. The lane tells the grid when its sublane count changed, also after a group change on the Fixtures tab; an effect's height comes from the sublane bands, so a zoom step no longer stretches it on short lanes. Tests: `tests/e2e/test_timeline_editing.py::TestLaneTargets`.
- 2026-12-23: #48 done, `fix(shows): part edits on the Structure tab reach the open song on the Shows tab`. Part edits go through `sync_from_config`, which reloads only the structure. The Shows tab's structure works on copies of the parts: it shared them with the Structure tab, so an edit changed the running song and a changed tempo or bar count was not noticed as an outside change. Tests: `tests/e2e/test_shows_tab_sync.py::TestPartsFollow`, `tests/e2e/test_ltc_chase_e2e.py::TestChasedShowKeepsRunning::test_shortening_the_running_song_does_not_cut_it`.
- 2026-12-23: #51 done, `fix(timeline): Shift+click on an effect does not create a copy`. Below 4 pixels of travel, or back at the start, the press is a click: with SNAP on, one pixel moves an off-grid effect to the beat. Tests: `tests/e2e/test_timeline_editing.py::TestShiftDragCopy`.
- 2026-12-23: #52 done, `fix(timeline): copied effects are pasted into the lane they came from`. The clipboard holds the lane itself; its name and place among lanes of that name count after a reload or in another song. Ctrl+V bypassed the undo stack; both paste paths share one helper now. Tests: `tests/e2e/test_timeline_editing.py::TestPasteLane`.
- 2026-12-23: #53 done, `fix(timeline): OK in the colour dialog keeps what was not changed`. The dialog's fixtures come from all targets of the lane (`resolve_targets_unique`), and `accept` writes only the differences to what it showed on opening. The four block dialogs flip the morph provenance only when the block changed. Tests: `tests/e2e/test_timeline_editing.py::TestColourDialog`.
- 2026-12-23: #54 done, `fix(riffs): Save as Riff keeps every setting of the blocks`. Beyond the four dimmer fields: `palette_role` and the three movement targets; special blocks were complete. New keys are written only when set, so existing riff files stay the same. Tests: `tests/e2e/test_timeline_editing.py::TestSaveAsRiff`, which compares all dataclass fields, so a new field that riffs drop fails there.
- 2026-12-23: #55 done, `fix(timeline): the effect dialogs keep typed fractions`. One helper, `timeline_ui/slider_link.py::link_slider`, links every slider with a decimal field; the slider no longer writes its rounded step back. Tests: `tests/e2e/test_timeline_editing.py::TestFractionsInTheBlockDialogs`.
- 2026-12-23: #39 review, `fix(autogen): a part without a name does not stop the generator`. The section type was the first word of the name. Tests: `tests/unit/test_autogen_sections.py::TestStructureTabFlow::test_a_part_without_a_name`.
- 2026-12-23: #35 review, `fix(export): the pause show plays a fixture in two groups once`. One lane per group gave a shared mover two tracks with different movements; a lane now targets the fixtures whose primary group it is. Hashes: 5 of 5 demo rigs and 5 of 5 demo shows identical. Tests: `tests/e2e/test_workspace_export.py::TestPauseShow::test_a_fixture_in_two_groups_plays_once`.
- 2026-12-23: #31 review, `fix(export): the steps of a sequence follow the blocks inside it`. Three more ways for a step to be too long for its effect: no step began at a block edge (`_cut_at_block_edges`), the movement resolution was spread over the whole effect, and the first sample could lie before the start. Hashes: 5 of 5 demo rigs and 5 of 5 demo shows identical. Tests: `tests/unit/test_long_effect_export.py::test_a_colour_begins_and_ends_on_time`, `::test_a_short_movement_in_a_long_block_runs_smoothly`, `::test_a_block_begins_lit`.
- 2026-12-23: #54 review, `fix(riffs): the first riff can be saved to an empty library`. A library without riffs counted as no library. Tests: `tests/e2e/test_timeline_editing.py::TestSaveAsRiff::test_the_first_riff_of_an_empty_library`.
- 2026-12-23: #53, #54 and #55 review, `fix(timeline): OK in the block dialogs keeps what was not changed`. The dimmer, movement and special dialogs wrote every field back: waterfall and fade directions were reset, the movement speed became 0 (its spinbox was never loaded), unknown targets (now possible through riffs) were cleared, fractions rounded. They write only changes now (`timeline_ui/dialog_values.py::write_changes`; `link_slider` moved there from `slider_link.py`). Tests: `tests/e2e/test_timeline_editing.py::TestUntouchedFieldsOfTheBlockDialogs`.
- 2026-12-23: Enter bound to the wrong button done, `fix(dialogs): Enter presses the main button, never DRIVE`. Also `AutogenDialog`, whose first palette chip took Enter from GENERATE. Where a desktop lists Enter among the keys that press a focused button (GNOME, KDE), DRIVE ignores it itself. Tests: `tests/unit/test_dialog_default_buttons.py`.
- 2026-12-23: Stage invert boxes without a selection done, `fix(stage): the invert boxes are disabled without a selection`. They stayed enabled although a click had nothing to write to. Tests: `tests/e2e/test_stage_inspector.py::test_a_click_without_a_selection_is_not_kept_for_the_next_one`.
- 2026-12-23: The Stage tab says Morph has not shipped: done, `fix(stage): MORPH opens the morph screen, PLACE MARK says what it does`. The button asks, the shell opens the screen. Tests: `tests/e2e/test_morph_screen_shell.py::TestMorphScreenShell::test_the_stage_tabs_morph_button_opens_it`.
- 2026-12-23: PLACE MARK tooltip: done, same commit. Tests: `tests/unit/test_stage_layers.py::TestActionStrip::test_place_mark_tooltip_says_what_a_click_does`.
- 2026-12-23: The project file has three names done, `fix(ui): the project file is called project everywhere`. About 35 strings. Words like "configured" stay. The lint list is `BANNED` in the test. Tests: `tests/unit/test_ui_wording.py`.
- 2026-12-23: "Show" and "song" are mixed done, `fix(ui): a song is not called a show`. Tests: `tests/unit/test_ui_wording.py`.
- 2026-12-23: Messages point to tabs and controls that do not exist done, `fix(ui): messages name tabs and controls that exist`. Also the "AIM click" in two tooltips of the movement dialog and "Live Controls" on the Fixtures tab. The titles of the hidden tab bar match the navigation. Tests: `tests/unit/test_ui_wording.py`, which checks "X tab" in every string against the navigation.
- 2026-12-23: Spelling and capitalisation: done, `fix(ui): one spelling and one label per action`. POP OUT, AUTOGEN on both tabs (the long form does not fit the Timeline toolbar at 1280 pixels), "Refresh devices", "Select all" / "Select none", "Copy to clipboard", Delete instead of Remove. "Visualizer" keeps its z, it is the program's name. Tests: `tests/unit/test_ui_wording.py`.
- 2026-12-23: Group title loses its ampersand: done, same commit and test (no string may hold a single "&").
- 2026-12-23: Live SIZE buttons S / M / L done, `style(live): the colour and position pools scroll instead of crushing their buttons`. The buttons gave way because the whole column could not scroll; the colour column had the same cause. Tests: `tests/visual/test_720p_layout.py::test_live_pool_controls_keep_their_size`.
- 2026-12-23: Disabled buttons look enabled done, `style(theme): disabled buttons and check boxes look disabled in every role`. The theme only had a disabled style for five button roles, and none for check boxes. One rule after all role rules now covers every role. Tests: `tests/visual/test_button_states.py`.
- 2026-12-23: Quick colour presets done, `style(timeline): colour presets show their colour with a readable label`. White was painted without its white channel, and the text colour followed HSL lightness. One helper, `gui/theme_style.ink_on`, now picks the text colour on the LIVE swatches, the part colour button and the presets. Tests: `tests/visual/test_swatch_ink.py`.
- 2026-12-23: Headlines use the wrong typeface done, `style(theme): headlines render in Barlow Condensed`. The app-wide font rule beat the font set in code. The theme now pins the family for headline labels; size and weight still come from each label. Tests: `tests/visual/test_headline_font.py`.
- 2026-12-23: Neighbouring caps buttons use two typefaces done, `style(ui): caps buttons in one row share one typeface and show their state`. The buttons that lacked a display role got one; a delete button in a caps row takes the display font through `caps="true"`. The same role rule had hidden the checked state of outlined toggles. Tests: `tests/visual/test_720p_layout.py::test_caps_buttons_in_a_row_share_one_typeface` (all tabs), `tests/visual/test_button_states.py::test_a_toggle_shows_that_it_is_on`.
- 2026-12-23: FILL NOW has a dead style rule done, `style(ui): caps buttons in one row share one typeface and show their state`. The local rule names the button's real role now. Test: `tests/visual/test_720p_layout.py::test_local_sheets_name_the_role_of_their_widget` (every local sheet in the window).
- 2026-12-23: DELETE is clipped on the Structure tab done, `style(ui): caps buttons in one row share one typeface and show their state`. Not only on Windows: the width was measured in the condensed font while the button drew in the wider text font. Family and weight are pinned in the theme now, and the three buttons are in the clipping sweep. Test: `tests/visual/test_720p_layout.py::test_the_song_buttons_have_room_for_their_text`.
- 2026-12-23: The same action is styled differently in different places done, `style(ui): TAP, POP OUT and delete look the same on every tab`. TAP is an `output-select` chip, POP OUT a `pane-icon` header button, delete in panels `destructive-outline`. Test: `tests/unit/test_button_typography.py::TestSameActionSameStyle` (all tabs and the palette editor).
- 2026-12-23: Dialog confirm buttons do not follow one pattern done, `style(dialogs): the confirm button is the accent one in every dialog`. Every accept button carries role `primary`; the render dialog lost its own button colours, and the orientation dialog uses a button box, which orders its buttons like the other dialogs. A shared `dialog_buttons()` helper is left for the guide. Tests: `tests/unit/test_dialog_default_buttons.py`.
- 2026-12-23: Combo boxes, spin boxes and checkboxes lack their usual marks done, `style(theme): arrows, ticks and round radio buttons in the standard controls`. The theme draws them from one SVG per mark and theme, written from the tokens by `scripts/generate_theme_marks.py` into `resources/themes/marks/` (inside `resources/`, so the packaged app has them). Covers the partly checked state and list items too. Tests: `tests/visual/test_control_marks.py`, `tests/unit/test_theme_tokens.py::test_control_marks_are_written_from_the_tokens`.
- 2026-12-23: #75 done, `fix(visualizer): the 3D views render in device pixels on a scaled display`. The preview passed its logical size to GL as the viewport; it uses the framebuffer's device pixels now, so the drawing matches the ring picking, which works on the whole widget. Rendered at scale 1 and 2. Tests: `tests/unit/test_gl_hidpi.py`.
- 2026-12-23: #76 done, `fix(visualizer): the 3D views render in device pixels on a scaled display`. Same cause: the offscreen buffer, the viewport and the axis cross of the main view use device pixels now (`docs/gl-gotchas.md` #5). Tests: `tests/unit/test_gl_hidpi.py`.
- 2026-12-23: Enter bound to the wrong button review, `fix(dialogs): Enter is Apply in Set Orientation and stays GENERATE in the generator`. Set Orientation was left out: Enter on opening or in an angle field pressed the first preset and set the mounting to Hanging. A default set before the button is in the dialog is forgotten by Qt; the generator had the same flaw once the focus had passed over GENERATE or CANCEL. Tests: `tests/unit/test_dialog_default_buttons.py::test_enter_on_opening_presses_the_main_button`, `::test_enter_in_a_number_field_presses_the_main_button`.
- 2026-12-23: The project file has three names review, `fix(ui): morph and pre-flight messages say project`. Texts built in `utils/morph/` are not in the catalog, so the wording test never saw them. Also the menu names in `demos/README.md`. Tests: `tests/unit/test_morph_preflight.py`, `tests/unit/test_morph_compile.py`.
- 2026-12-23: Spelling and capitalisation review, `fix(ui): the German audio settings show the whole device label`. The longer "Refresh devices" label took the room from "Ausgabegerät"; the dialog is wider now. Tests: `tests/visual/test_german_dialogs.py`.
- 2026-12-23: decided by the user and done, `feat(output): opening another project switches OUTPUT off and says why`. Open, recover and import all go through `_rebind_tabs_to_config`. If DMX was being sent, it counts as OUTPUT pressed off: PLAY does not send either until it is on again, and the status bar says so until then. A session that never sent DMX keeps the default (on with the first PLAY). Tests: `tests/e2e/test_output_follows_rig.py::TestOpeningAnotherProject`.
- 2026-12-23: decided by the user and done, `fix(output): fixtures no lane drives are dark while a song plays in SETUP and SHOW`. The timeline's layer takes the idle floor away while it holds the playback slot (`hides_idle_look`, PLAY to STOP with pauses), so SETUP and SHOW show a song as LIVE does: a lamp with a dimmer block and no colour is not filled up with white any more. The pre-flight and Auto mode keep the floor of the section. Tests: `tests/e2e/test_output_follows_rig.py::TestUndrivenFixturesDuringASong`.
- 2026-12-23: decided by the user and done, `fix(timeline): undo and redo leave a locked song alone and keep the history`. The stack holds commands of the open song only (opening another one clears it), so the lock of that song decides. Tests: `tests/e2e/test_timeline_undo_e2e.py::TestLockedSong`.
- 2026-12-23: decided by the user and done, `fix(timeline): undoing a lane removal puts the lane back in its old place`, on screen, in the running output and in the song. Found on the way and left alone: during playback a lane whose block starts later overrides the lanes already running, even one below it, so "lane order wins" holds only among blocks that start together. Tests: `tests/e2e/test_timeline_undo_e2e.py::TestLaneOrder`, `tests/e2e/test_output_follows_rig.py::test_a_restored_lane_loses_to_the_lower_one_again`.
- 2026-12-23: decided by the user and done, `fix(timecode): the Structure tab does not play while the chase is armed`. A song playing there pauses when the chase is armed. Test: `tests/e2e/test_song_clock.py::test_the_structure_tab_does_not_play_while_the_chase_is_armed`.
- 2026-12-23: decided by the user and done, `fix(output): a universe deleted with fixtures on it goes dark and stays deleted`. `Configuration.removed_universes` (saved only when there is one) is respected by `ensure_universes_for_fixtures`; everybody else reads `dark_universes()`. The arbiter sends nothing for such a universe, whoever renders. Add Universe brings it back before it makes a new one. The exports of the 5 demo rigs and 5 demo shows hash the same as before these commits. Tests: `tests/e2e/test_output_follows_rig.py::TestDeletedUniverse`, `tests/unit/test_models.py`.
- 2026-12-23: done, `fix(export): Enter cancels an export past an open venue pre-flight`. Test: `tests/e2e/test_workspace_export.py::test_enter_on_the_preflight_warning_cancels`. The clean-up of unused audio files is deferred by the user, ROADMAP v1.6.
- 2026-12-23: the six decided behaviours, review. `fix(output): OUTPUT switched on over a paused song holds its look instead of full white`: a song started with OUTPUT off (the state after opening a project), or while Auto had the output, and then paused never held the playback slot, so switching on lit the whole rig white. `fix(fixtures): duplicates are patched past a deleted universe, and an emptied one is free again`: a duplicate landed on the dark universe, and after its last fixture was deleted, or the rig replaced by an import, the number stayed dark for the next fixture. `fix(output): no white flash when OUTPUT goes off during a song`: the slot went before the loop, so a frame of the idle look could slip in. Left alone: a lane removed or muted while the song is paused keeps its light until PLAY goes on (a paused song holds its look); when the timecode chase goes from one song to the next, SETUP and SHOW show the idle look while the next song loads, as before. Tests: `tests/e2e/test_output_follows_rig.py::test_first_on_while_paused_holds_the_look`, `::test_without_its_fixtures_it_is_a_number_like_any_other`, `::test_a_duplicate_is_patched_past_it`, `::test_no_white_flash_when_the_output_goes_off`.
- 2026-12-23: the design guide is written, `docs(design): the UI guide` (`docs/design/GUIDE.md`; `docs/design/README.md` is history). The values were measured in the real window first. 95 % of the spacing literals lie on 0, 2, 4, 6, 8, 10, 12, 14, 16, 20, 24; 10 and 14 are in it because they are common. What does not follow the rules yet is listed at its end, for the lints that come next.
- 2026-12-23: shared code for it: `gui/ui_metrics.py` (`refactor(ui): shared sizes live in gui/ui_metrics.py`), `gui/dialog_buttons.py` (`refactor(dialogs): one helper builds the buttons of every dialog`, all 19 button rows), `gui/group_palette.py` (`refactor(ui): one group palette for every tab`, four copies). Grabs of the seven tabs and seven dialogs were identical before and after. The helper translates Cancel, which had stayed English in German. `ink_on` had no private copy left; the patchbay's `ink_on_fill` stays, because `ink_on` picks light text on the accent. Tests: `tests/unit/test_ui_metrics.py`, `tests/unit/test_dialog_default_buttons.py`, `tests/unit/test_group_palette.py`, `tests/visual/test_german_dialogs.py`.
- 2026-12-23: TAP corrected, `style(ui): TAP is a target to hit in time on Auto and Live`. `22fc684` had made it a 31 x 29 px chip on Auto; it is at least 64 x 36 px on both tabs now (`density="performance"`), and the rule is in the guide. Tests: `tests/visual/test_720p_layout.py::test_tap_is_a_comfortable_target`.
- 2026-12-23: `style(ui): green is play, filled red is stop, one accent button per tab`. + LANE is outlined, the x of a lane is outlined red, AUTO beside the input gain is a chip. Tests: `tests/visual/test_720p_layout.py::test_filled_buttons_keep_their_meaning`. And `fix(ui): what is destroyed is deleted, not removed` (stage layer, stage element, lane). Tests: `tests/unit/test_ui_wording.py`.
- 2026-12-23: known layout defects done. `fix(dialogs): the export options scroll and RGB / WHEEL keep their height`, `fix(live): the pools show whole columns on a small screen` (also ticks "LIVE pool label truncation" in v1.6), `fix(ui): the song info, the grid buttons and the German window fit 1280x720` (RENAME SONG is RENAME now), `fix(live): the timecode input list gets the free room of its row`. Tests: `tests/visual/test_german_dialogs.py`, `test_720p_layout.py`, `test_720p_german.py` (new, the whole window in German). They change Windows goldens: Live, Structure and the timeline chrome.
- 2026-12-23: German done. `fix(i18n): the standard buttons of Qt are German in the German app` (Qt's own catalog, bundled by the spec), `fix(i18n): the venue pre-flight is German in the German app` (marked in `utils/morph/preflight.py`, translated where shown). Left: the morph report in `utils/morph/compile.py` and `plan.py` builds its sentences with f-strings and also writes them to a file, so it needs structured messages, not marking. The packaged app needs a compiled `lichtmaschine_de.qm`, which the release workflow does not build. Tests: `tests/unit/test_i18n.py`, `tests/e2e/test_workspace_export.py`.
- 2026-12-23: guide enforced, `refactor(dialogs): the Close buttons come from the helper too` and `test(ui): the rules of the UI guide are linted`. Lints 1, 3, 4, 7, 8 (default button) and 9 are in `tests/unit/test_guide_lint.py`, each proven on planted code, with an exact allowlist; 2, 5, 6, the first half of 8 and 10 existed and name the guide now; 11 measures every visible text button of the window and of the dialogs, in both languages. The allowlist holds 1 rounded corner, 29 glyphs, 6 tables and 74 sizes.
- 2026-12-23: review of the guide and its lints. Fixed: `fix(live): the playback and queue lists scroll instead of crushing QUEUE and STROBE` (the sweep had only seen an idle Live tab), `fix(auto): the group rows stay inside their panel in German` (the sweep did not look at scroll areas without a horizontal bar), `test(ui): the guide lints follow a role through a helper and tell names of two functions apart` (a typo in the role of KILL went unseen, a label was listed as a button; 73 sizes left) and `docs(design): the button heights are those with the fonts of the app` (they had been measured with a fallback font). Tests: `tests/visual/test_720p_layout.py`, `test_720p_german.py`, `test_german_dialogs.py`, `tests/unit/test_guide_lint.py`. Left: the 3D viewer in its own window never installs a translator, so it stays English in the German app although its texts are translated.
- 2026-12-23: seven more user decisions built. Save / Don't Save / Cancel
  before unsaved work goes away (`MainWindow._may_leave_project`,
  `test_unsaved_work.py`); dark between songs under an armed chase
  (`_sync_idle_policy`, `test_ltc_chase_e2e.py`); German in releases with a
  picker (`release.yml`, `utils/translations.py`, `test_language_choice.py`);
  No as the default of every question about a loss (`test_guide_lint.py`);
  FLASH as large as TAP (`test_720p_layout.py`); the viewer follows the
  language; the newest playback on top (`test_live_tab.py`). The Live goldens
  (dark, 720p) change with FLASH and need Windows.

## high (20)

### #1 Audio loaded (or a song generated) in the Structure tab is wiped by the next save, because the Shows tab writes back stale widget state
`gui/tabs/shows_tab.py:1892`

Open a project whose song has no audio. On the Structure tab, load an audio file for that song and press Ctrl+S. The saved project has audio_file_path ''. Visiting the Shows tab instead also shows no audio, and leaving that tab wipes the reference. By the same code path, lanes from the Structure tab's AUTOGENERATE SONG are replaced by the Shows tab's old lanes on save (this variant was read, not run).

Check: Own repro with the real MainWindow. Loading my.wav on the Structure tab set the song audio in memory; after save_configuration the file on disk had an empty audio path. I also ran the autogen variant by feeding 5 lanes through _on_autogen_finished: 5 lanes in memory, the Shows tab still showed 1, and 1 was saved. Neither Structure path marks the Shows tab dirty.

Fix: After any outside write to a song's timeline_data (Structure audio load, Structure autogen, song imports), reload the Shows tab if that song is open there. More robust: have save_to_config write only when the Shows tab itself changed something, and skip it while _config_dirty is set.

### #2 Saving a project whose audio file cannot be found permanently erases the song's audio reference
`gui/tabs/shows_tab.py:1904` (also reported as [42])

Copy a .lms to another PC without its audiofiles/ folder (or with the drive unmounted), open it and press Ctrl+S, or just leave the Shows tab and save. The open song's audio_file_path becomes ''. Restoring the audio folder later does not bring the audio back.

Check: Own MainWindow test (club_band.lms without audiofiles/): opened it and called save_configuration. The saved reference went from 'monsters_demo.ogg' to ''. After restoring the audio folder and reopening, the lane path was still ''. Cause: _load_show Priority 3 calls clear_audio, then save_to_config stores the empty lane path.

Fix: In save_to_config, keep the model's existing audio_file_path when the lane is empty because the lookup failed. Clear it only on an explicit user removal, and prefer storing the basename when the file is in the bundle.

### #3 Renaming a song in the Structure tab detaches the Shows tab: later timeline edits are silently not saved
`gui/tabs/structure_tab.py:3377` (also reported as [40, 60])

Open a project, rename the current song on the Structure tab, switch to the Shows tab (the combo shows the new name and the lanes are visible), add an effect block and press Ctrl+S. The 'Success' box appears but the block is not in the file. All edits are lost until another song is selected.

Check: Own test through the real MainWindow. After open and rename, the Shows combo shows NEW but current_song_name stays Demo. I added a block and saved: 8 blocks in the UI, 7 on disk. Same result whether or not Shows was visited before the rename.

Fix: Call the shell through self.window() or a signal instead of self.parent(), and update shows_tab.current_song_name on rename. In shows_tab.on_tab_activated, reload when current_song_name differs from the combo's data. Note that enabling the hook also makes _load_show run, so flush the old song's edits first.

### #4 Import QLC+ Workspace keeps the open project's path, so Ctrl+S overwrites that project with the imported rig
`gui/gui.py:1897` (also reported as [59])

With project A open, choose Import QLC+ Workspace and pick a .qxw. The whole configuration is replaced by the imported fixtures. Press Ctrl+S: no file dialog appears and A.lms is overwritten. All its songs, setlist and marks are gone.

Check: Triggered actionImportWorkspace and then actionSaveConfig. config_path stayed on the open p.lms, no save dialog appeared, and the reloaded p.lms had no songs. No question is asked before the open project is replaced.

Fix: Set self.config_path = None after a successful workspace import so the first save asks for a location, confirm before replacing a non-empty project, and use _rebind_tabs_to_config.

### #5 config_hash() saves to a temp file and leaves the live project pointing at /tmp: audio added after an export goes to /tmp/audiofiles
`utils/morph/plan.py:73`

With a saved project open, run Create Workspace (even if the options dialog is cancelled) or open the Venue Pre-Flight dialog. Then load an audio file into a song and save. The audio is copied to /tmp/audiofiles/ instead of the project's folder and the project stores that /tmp path, so the song is silent after a reboot or on another PC. Until the next save, songs with a bare filename also report 'Audio file not found', which then triggers the reference-erasing bug above.

Check: Own test: opened a project, saved it, called create_workspace and cancelled the options dialog. config._loaded_from then pointed at the temp yaml and is_config_dirty went from False to True, so the untested dirty-marker claim also holds. An audio file added after that was not copied to the project bundle, and the next save stored an absolute '<tmp>/audiofiles/newsong.wav' path.

Fix: Split serialization from save: hash a dumped string without touching the object, or restore _loaded_from in config_hash. Only a real project save should update _loaded_from.

### #7 Morph 'spatial subset' groups lose all their fixtures on save and reload, so the morphed lanes light nothing
`utils/morph/compile.py:206`

In the morph patchbay, set a wire's spatial subset to left-half, commit, save the target and open it at the venue. The group 'PAR (left half)' exists but is empty, and every lane morphed onto it drives no fixture. The first save from the main window then drops the group completely.

Check: Called resolve_spatial_subset on club_band: the group Front PARs (left half) held 2 fixtures in memory. After Configuration.save and load the group exists but is empty. compile_song calls this function, and nothing in utils/morph writes fixture.groups. The patchbay offers the subset transform. I read the compile/commit path but did not run the whole morph screen.

Fix: Append subset_name to fixture.groups (as a secondary membership) for the chosen fixtures when materializing the group. Also handle re-morphing a target where the group already exists but is empty.

### #17 Opening another project leaves the timeline's DMX controller on the old project's patch: the new show does not reach the rig
`gui/gui.py:847` (also reported as [56])

Open project A, press PLAY once (output is enabled by default, so this creates the controller), stop. Open project B and press PLAY. Audio and playhead run, but the rig gets only the old project's idle channels and no lane drives any fixture. It stays that way until the app restarts. A running Auto controller and any staged Live engine slots also stay on the old project.

Check: Own test through the real load path: club_band, play and stop, open festival_mainstage, play. It was the same controller object, its config was not the current one, every lane resolved to 0 fixtures, and neither the controller's nor the arbiter's maps matched the new rig. artnet_enabled defaults to True in ShowsTab, so one PLAY is enough to set this up.

Fix: In _rebind_tabs_to_config, clean up and drop shows_tab.artnet_controller, remembering whether output was on, and rebuild it lazily or immediately for the new config. Refresh the shared arbiter's maps, universes and mapping, stop a running Auto engine, and clear the Live binders' staged signatures.

### #18 Stopping Auto mode kills the shared output loop while OUTPUT still reads ON, so the next timeline PLAY sends nothing
`auto/dmx_output.py:132`

Play a show with OUTPUT on, stop it, start Auto, stop Auto, then play the show again. The rig stays dark and no packets are sent. The toolbar says OUTPUT ON, and the first OUTPUT click only turns it 'off', so two clicks are needed. Live busking over the idle output dies the same way.

Check: Own test on the shell's shared arbiter: OUTPUT on, then AutoDMXController start and stop, gives arbiter.running False while output_enabled stays True. _start_playback then sent 0 frames in 300 ms. auto_tab passes this same shared arbiter. I drove the controller directly, not the Auto tab's button.

Fix: Remember in AutoDMXController.start() whether the loop was already running, as PreflightRigLayer._started_loop does, and stop it only if Auto started it. Also make start_playback() call arbiter.start(), which is idempotent.

### #19 A song without audio, played after a song with audio, is rendered to DMX frozen at its start position
`gui/tabs/shows_tab.py:2206`

Play song A, which has an audio file. Select song B, which has no audio or whose file is missing, and press PLAY. The playhead moves and the UI looks normal, but the lights stay frozen on B's first frame for the whole song. Under an LTC chase the reported position is also stuck, so the runner sees constant drift and reseeks on every tick.

Check: Played song A with real audio, then song B without audio. B's playhead reached 1.98 s while the controller's current_time and _get_current_position stayed at 0.0, and the wire showed the idle floor (dimmer 255) instead of the block's 200. As a control, after releasing the player the position moved and the wire showed 200.

Fix: In _get_current_position use the player only when it is owned AND player.is_playing(), else return playhead_position, the same condition as _update_playback. Also release the player in _start_playback when the song has no audio.

### #20 Leaving the Shows tab during an armed LTC chase pauses the show, and the chase never resumes it for the rest of that song
`utils/timecode/runner.py:133` (also reported as [62])

Chase armed and song 1 running from timecode. The operator looks at the Shows tab, then switches to LIVE or any other tab. The show pauses and the lights freeze on the last frame until the next song's window opens, although timecode is still locked. Play is disabled while armed, so the way out is to disarm. The same gap applies when the desk stops mid-song, the show runs out on its own clock during the hold, and the desk rolls the same song again: nothing starts.

Check: Own test with a fake locked LTC service: the chase started the song (playing True). Switching to the LIVE tab paused it, and 20 further ticks left it paused with runner.current_song unchanged. Going back to the Shows tab did not resume it, and Play is disabled while armed. If the operator never enters the Shows tab, playback keeps running. docs/ltc-plan.md says stopping is only an operator action or window end, so this is not intended. I read but did not run the desk-relocate variant.

Fix: Give the transport an is_playing() and have the runner call play_at(song_pos) when the current song is resolved but not playing. Also skip the pause in on_tab_deactivated while the chase is armed.

### #21 Turning OUTPUT on, or off and on, while a song is playing leaves the timeline out of the output; in SETUP/SHOW the rig goes to full white
`gui/tabs/shows_tab.py:2363`

A song is playing. The operator toggles OUTPUT off and on again, or first switches OUTPUT on after starting the song. The song keeps running in the UI, but the rig shows the 'fixtures visible' floor (every dimmer at 255), or black in the LIVE section, until the song is stopped or paused and started again.

Check: Own test: with a song playing I called _toggle_artnet twice. is_playing stays True, but the layer state is 'stopped', the slot owner is None and the loop is running. The last frame has 44 channels at 255 (the visible floor). _on_artnet_toggle(True) never calls start_playback.

Fix: In _on_artnet_toggle(True), after enabling, call update_position(...) and start_playback() when self.is_playing, handling a refused slot as _start_playback does.

### #22 Playback hangs forever when the audio file is shorter than the song structure
`audio/simple_audio_player.py:356`

The song's parts add up to a little more than the audio file, for example a final part rounded up to whole bars. When the audio ends, the playhead stops at the audio's length. The song never finishes and the rig holds that one frame until the user presses STOP. The Structure tab uses the same logic.

Check: Used an 8 s song with a 1 s WAV. After 3 s and after 9.5 s the playhead was still 1.0 and is_playing was True for both the tab and the player. The song never ends. The Structure tab uses the same player.is_playing()/get_current_position logic (read, not run).

Fix: Do not clamp the wall-clock position while playing, so the transport runs on to the song end. Alternatively mark the player as not playing at the end of the file and let the tab's timer fallback, and _get_current_position, take over.

### #23 A fixture of a model not yet in the project stays dark after it is added, once the output controller exists
`utils/artnet/shows_artnet_controller.py:178`

Play or enable output once, then add a fixture of a new type on the Fixtures tab and use it in a lane. It gets no DMX from the timeline and is missing from the idle floor. Restarting the app fixes it.

Check: Own test: after one play, added a fixture of a new model and one of an existing model, then ran on_groups_changed, saved, returned to the Shows tab and played. The new-model fixture was missing from both controller and arbiter maps although freshly built maps contain it. The existing-model fixture was mapped correctly. Cause: update_fixtures rebuilds with the definitions dict captured at construction.

Fix: In update_fixtures, refresh fixture_definitions through get_cached_fixture_definitions for the config's current models before rebuilding. Add manufacturer and model to the fingerprint so a model change under the same name is seen too.

### #41 Stepping quickly through the song selector empties the timeline of the song passed over
`gui/tabs/shows_tab.py:1341`

On the Shows tab, focus the song combo on A and press Down twice quickly, hold it, or scroll the wheel, so a second event is queued while B is loading. Song B ends with zero lanes in the project, permanently after the next save.

Check: Own test: posted two Down key presses to the visible song combo on the Shows tab with songs A, B and C at one lane each. Afterwards the lane counts were A 1, B 0, C 1. The queued key is handled inside _load_show's processEvents() while lane_widgets is empty, and save_to_config writes that empty list to B.

Fix: Replace processEvents() with sendPostedEvents(None, DeferredDelete), or processEvents(ExcludeUserInputEvents), and add a loading guard that makes save_to_config a no-op until the lanes are built.

### #43 Importing a song over the one open on the Shows tab is reverted by the next save
`gui/gui.py:2000` (also reported as [61, 6])

Song A is open on the Shows tab. File > Import Show Structure, pick a file for A, confirm the overwrite. The success message appears, but Ctrl+S (or leaving the Shows tab) puts the old lanes back and the imported timeline is lost.

Check: Ran actionImportShowStructure over the open song: 3 lanes in memory, 1 lane on disk after save, whether started from the Shows or the Structure tab. I also ran Import Shows from Config with overwrite: song A, open in Shows, went back to 1 lane, while song B kept its imported 3.

Fix: After both imports call shows_tab.mark_config_dirty() and shows_tab.update_from_config(), as convert_movement_targets does.

### #44 The first effect deleted from its context menu cannot be undone, and its dead widget stays selected
`timeline_ui/light_lane_widget.py:606`

Open a song (the undo stack is empty), right-click an effect, Delete Entire Effect. Ctrl+Z does nothing and the effect is gone. If it was the only selected effect, the next click that clears the selection raises RuntimeError.

Check: Own test: bool(QUndoStack()) is False. With an empty stack, emitting remove_requested (the signal the lane connects to this delete) took the lane from 7 to 6 blocks and left the stack count at 0, so undo restored nothing. The next clear_selection raised RuntimeError because the LightBlockWidget was already deleted.

Fix: Test 'if undo_stack is not None:'. In the direct branch also remove the widget from the selection manager and emit block_edited.

### #45 Undo and redo raise and desync the timeline once a lane was removed and restored, or replaced by Autogen
`timeline_ui/undo_commands.py:49`

a) Add a lane, add an effect, Ctrl+Z twice, Ctrl+Y twice: the effect is in the data (it plays and saves) but is not on the timeline, and a RuntimeError is raised. b) Add an effect, remove its lane, Ctrl+Z (lane back), Ctrl+Z: RuntimeError, the effect leaves the data but stays drawn. c) Edit, run Autogen with Replace, Ctrl+Z: RuntimeError.

Check: Own test. a) Add lane, add block, undo twice, redo twice: RuntimeError 'TimelineWidget has been deleted', data 1 block, widgets 0. b) Add block, remove lane, undo twice: RuntimeErrors again. Without a sys.excepthook the process aborted; the app installs one, so there it is an error report plus a desynced timeline. The Autogen Replace variant (c) was not run.

Fix: Store the runtime lane in the commands and look up its current widget through the tab at undo/redo time. Clear the stack (or push one undoable command) when Autogen replaces lanes.

### #49 Loading an audio file with the same name as another song's file overwrites that song's audio in the project
`gui/tabs/shows_tab.py:1264`

Song A uses /x/mix.wav (copied to audiofiles/mix.wav). Load /y/mix.wav for song B: it is copied over audiofiles/mix.wav without a warning, and song A now plays B's audio.

Check: Loaded two different mix.wav files for songs A and B through _on_audio_file_loaded. Both songs now point to the same audiofiles/mix.wav, which holds B's samples. No message appeared. The user's original source file is untouched, but the project's copy of A is lost. The Structure tab has the same unguarded copy2 (read).

Fix: If the destination exists with different content, copy to a free name (mix-2.wav) and store that name. Share one helper between the two tabs.

### #57 Stage tab orientation panel erases a fixture's INVERT PAN / INVERT TILT on any edit
`gui/dialogs/orientation_dialog.py:2324`

A mover has Invert pan and Invert tilt set. Select it on the Stage tab and change only its height in the inline panel. Both flags are switched off, so the head runs mirrored on the rig and in the QLC+ export. Ticking the box in the inline panel also does nothing at first; the tick is then written to whichever fixture is edited next.

Check: Own test on the Stage tab: selected a mover with both invert flags True. The panel's box reads False, and changing only the Z spinbox set invert_pan and invert_tilt to False in the config. Clicking the box did not change the config. set_fixtures never reloads the checkboxes.

Fix: Load both checkboxes from the config fixture in set_fixtures with signals blocked, emit values_changed on user click, and write the flags only when the user changed them (also protects mixed multi-selections).

### #58 Address edits and Compact addresses never reach the running DMX output
`gui/tabs/fixtures_tab.py:1524`

With OUTPUT on, change a fixture's address from 1 to 400 in the inspector, or use Compact addresses. The table shows the new address, but the old channels keep being driven and the new ones stay at 0, even after OUTPUT off and on.

Check: With OUTPUT on, changed the address from 1 to 400 in the inspector, went back to Shows and played. The wire still drove channels 1-6 and channel 400 stayed at 0, also after OUTPUT off and on, both idle and playing. As a control, calling _notify_main_window moved the output to 400. _apply_address_moves (Compact and Untangle) also lacks the call (read).

Fix: Call _notify_main_window() in both handlers (debounced for typing).

## medium (34)

### #8 Deleting a song deletes an audio file that other songs still use
`gui/tabs/structure_tab.py:3405` (also reported as [50])

Two songs share one audio file, for example after importing a show with 'Rename the imported show', which reuses the same bundled file. Delete one of them on the Structure tab. The file is removed from disk at once, so the other song has no audio, and closing without saving does not bring it back.

Check: Own test with two songs referencing one bundled file: _delete_show on one song removed the file from disk (exists True, then False) while the other song remained. The confirm dialog does announce 'Associated audio files' and 'cannot be undone', but not that another song uses the file. Lowered to medium: only the bundle copy is lost, and it needs a shared file. I did not run the import-with-rename route.

Fix: Remove the file only when no other song references the same basename, and ideally defer the deletion until the project is saved.

### #9 Importing a show whose audio filename already exists in the project silently attaches the wrong audio
`utils/config_merge.py:127`

Import a show that uses 'track.wav' from last year's project into a project that already has a different 'track.wav'. The imported show plays the other song's audio, and the result dialog says nothing about it.

Check: Own test of merge_shows with two different t.wav files: it returns audio_action='already-present', the target file keeps the old content, and the imported song references it. The code has no content comparison. I did not check the audio loader (copy2 overwrite) part.

Fix: Compare size or hash when the name exists. If the content differs, copy under a unique name and store that basename in the song. Do the same in both audio loaders.

### #10 Renaming a mark breaks every movement block that aims at it
`gui/StageView.py:767`

Movement blocks in a song target the mark 'Singer'. Rename the mark to 'Lead' on the Stage tab. The blocks still point at 'Singer', so the movers fall back to the block's raw pan/tilt in playback and in the .qxw export, with no warning at rename time.

Check: Renamed the mark through StageTab._rename_selected_mark and saved. The marks on disk were Crowd, Lead, Stage, while the movement block still targeted Singer. dmx_manager.py:1345 and unified_sequence.py:719 look the name up in config.spots. A block that also has a target_point falls back to that point; the others fall to raw pan/tilt.

Fix: On rename, rewrite target_spot_name in all songs' movement blocks (and in the Shows tab's live lanes) and any staged 'mark:<old>' position. On delete, warn when blocks still use the mark.

### #11 Group export intensity is reset to 255 on every save, export and group edit
`gui/tabs/fixtures_tab.py:1252` (also reported as [63])

Set 'Max export intensity' for a group to 120 in the workspace export dialog. The next time the dialog opens it shows 255 again, and the saved project always contains 255, so the balancing must be re-entered for each export and is easily forgotten.

Check: Own test: the project file had export_intensity 120, it loaded as 120, and after save_configuration the file held 255. An empty group that came from the file was dropped by the same save. _update_groups rebuilds each group from existing_props, which lacks export_intensity.

Fix: Reuse the existing FixtureGroup object and only reset its fixtures list, as utils/fixture_io.apply_fixture_list does, so no property can be forgotten. Keep existing empty groups unless they are deleted explicitly.

### #12 Two fixtures with the same name: saving moves the first one onto the last one's position
`gui/StageView.py:373` (also reported as [68])

Give two fixtures the same name in the Fixtures inspector (nothing prevents it) or open a project that has duplicate names. Press Ctrl+S. The first fixture's position, height, orientation and layer are overwritten with the last one's, and movers then aim from the wrong place.

Check: Own test: renamed fixture 2 to fixture 1's name through the inspector handler. The save in the same session kept both positions, because the stage items were still keyed by the old names. After reopening and saving, both fixtures are at x=-1.13 (the first was at -3.4). So the damage starts once the stage view is rebuilt with duplicate names, not on the first Ctrl+S.

Fix: Enforce unique names in the inspector and when loading or importing a .qxw, or have each stage item hold its Fixture object instead of looking it up by name.

### #13 Import Shows from Config cannot select .lms projects
`gui/gui.py:2080` (also reported as [78])

File > Import Shows from Config, then browse to last year's project. The app saves projects as .lms, but the dialog filter only offers *.yaml and *.yml and has no 'All files' entry, so normal projects are not listed.

Check: Triggered the real menu action and captured the dialog filter: Config files (*.yaml *.yml), with no .lms entry and no All files entry. Projects are saved as .lms, so normal projects are not offered. Typing the file name may still work, depending on the dialog.

Fix: Use app_identity.project_open_filter() here.

### #14 Duplicate Fixture and the JSON rig export drop the pan/tilt invert flags
`gui/tabs/fixtures_tab.py:2227` (also reported as [73])

Duplicate a moving head that has INVERT PAN set. The copy has it off, so that head mirrors its pan on the rig. The copy also loses its stage layer. Exporting the rig as JSON and importing it elsewhere loses the invert flags for all heads.

Check: Own test: duplicated a fixture with invert_pan and invert_tilt True, layer 'L' and a calibration. The copy had False, False, '' and {}. write_fixture_list_json output contains no invert key at all, so the JSON half is now reproduced too.

Fix: Duplicate with copy.deepcopy and then change name, universe and address. Add the missing fields to the JSON writer and reader.

### #24 A setup universe's ArtNet universe number is ignored by native output
`utils/artnet/arbiter.py:321` (also reported as [74])

On the Setup tab, set universe 1 to ArtNet, Target IP 10.0.0.5, Universe (0-based) 4, to match a node port. Native output sends to universe 0 at that IP, so the node's port gets nothing. Only the Target IP field has an effect. The Net field is not read by the native output code either.

Check: Own test: universe 1 set to ArtNet, IP 127.0.0.1, universe '4'. The arbiter sends to wire universe 0. The mapping is hard-coded as u-1, and only the 'ip' parameter is read in utils/artnet. docs/output-sync-plan.md describes the missing mapping on the Shows path as background, not as an accepted limit. ensure_universes_for_fixtures stores the 1-based id in this field, so a fix needs a migration.

Fix: Derive the mapping from each ArtNet universe's parameters, including Net, and refresh it in output_arbiter() next to the target IP. Existing projects need care: ensure_universes_for_fixtures writes the 1-based id into that field, so correct that value or migrate it before honouring the field.

### #25 Auto mode leaves its target IP, universe mapping, mirror setting and preview callback on the shared arbiter after it stops
`auto/dmx_output.py:120`

Run Auto once with its own IP (default 192.168.1.151) or a changed universe table, then stop. Later timeline playback goes to Auto's IP and Auto's universes instead of the ones from Setup. The Shows tab's embedded 3D preview gets no more frames, and if Auto's mirror was unticked the standalone visualizer goes dark.

Check: Drove AutoTab._on_start and _on_stop with a fake audio input, its default IP, universe mapped to 5 and mirror unticked. Before: 255.255.255.255, mapping {1: 0}, mirror True. After Auto stopped, OUTPUT was toggled back on and PLAY pressed, frames went to 192.168.1.151 universe 5, mirror was False, and the Shows preview received 0 frames.

Fix: Save the arbiter's target, mapping, mirror flag and callback when Auto starts and restore them in stop(). Alternatively have the Shows controller re-apply its own target, mapping and callback on every enable_output/start_playback.

### #26 Pixel bars keep the last dimmer-effect factors after the dimmer block ends, so a still-running colour block is scaled by a stale frame
`utils/artnet/dmx_manager.py:1074`

On an LED bar without a master dimmer (dj_edm, festival_mainstage rigs), place a strobe dimmer block 0-2 s and a colour block 0-4 s. Played through, the bar is black from 2 s to 4 s, or stuck at whatever factor the last dimmer frame had. After a seek to 3 s it is full red. The output depends on history, and the leftover factor also survives into the next song.

Check: Own DMXManager run at 44 Hz on the dimmerless LED BAR in dj_edm and festival_mainstage, dimmer block 0-2 s and red block 0-4 s. At t=3 a seek gives all 255. Play-through gives all 0 with strobe, and a frozen gradient (215,185,159...) with waterfall. Twinkle and static happened to match.

Fix: Drop _segment_intensities from every fixture map at the start of update_dmx, next to clear_all_dmx.

### #27 The armed LTC chase keeps firing the old setlist after setlist edits or after another project is opened
`gui/gui.py:546` (also reported as [65])

Two cases. (1) With the chase armed, move song 2's SMPTE start from 01:00:09:00 to 01:00:20:00: it still fires at 01:00:09. (2) With the chase armed, open another project whose setlist sync is manual: the chase stays armed with the old project's windows, and when an old window opens it starts whatever song is selected in the new project.

Check: Own test with the repo's chase_window fixture. After moving song 2 to 01:00:20:00 while armed, it still played at :11. After opening another project with manual sync the chase stayed armed, and fed timecode started that project's song 'Demo'.

Fix: Disarm the chase in _rebind_tabs_to_config. Rebuild the runner's windows when setlist entries or song parts change, for example by comparing a cheap signature in _ltc_tick. Make load_song report failure so the runner does not play the wrong song.

### #28 Running Live effects keep driving old DMX addresses after a repatch, and keep running after a project load
`utils/artnet/live_engine.py:332`

Stage an intensity FX on a group in Live, then change that group's fixture address on the Fixtures tab. The effect keeps writing the old address and the fixture at the new address gets nothing from it, until the effect is released and staged again. After opening another project, the old project's effect keeps sending until the next Live touch. If the new project has a group with the same name, the slot is never restaged.

Check: Staged an intensity FX, changed the fixture address from 1 to 400 in the inspector and called on_groups_changed. The engine still claimed the old channels and none at 400. After loading another project without that group, LiveState.intensities was empty but slot intensity:Front PARs stayed active and claimed 4 channels. Releasing and restaging should clear it (read).

Fix: Include a patch fingerprint in the staged signature (config identity plus fixture name, universe, address, mode and position), or add a restage-all method, and call the binders' sync from the config-changed paths.

### #30 Autogenerate writes blocks twice the section length in 6/8 (any x/8 or x/2 meter)
`autogen/generator.py:465`

Song with parts in 6/8 (selectable in the Structure tab), then AUTOGENERATE SONG. Each generated phrase is twice as long as it should be, so every section spills over the whole next section. The two sections' dimmer, colour and movement blocks overlap, and the last section plays far past the song end. 7/8 has the same problem; 2/2 gives blocks that are too short and leave gaps.

Check: Own run of _generate_section_blocks: a 6/8, 120 BPM section at 0-12 s gets blocks up to 24 s, and the 12-24 s section gets blocks up to 36 s. The 4/4 control is exact. Lowered to medium: the result is plainly wrong, but it is limited to meters not in x/4, visible at once, and affects only newly generated lanes.

Fix: Take beats per bar from SongStructure._get_beats_per_bar(part.signature), or simply seconds_per_bar = part.duration / part.num_bars, which also fixes the gradual tempo finding.

### #31 Long strobe or fast effect blocks export as steady light: the 512-step cap aliases with the effect
`utils/to_xml/unified_sequence.py:197`

One light block with strobe speed 2 over 128 s at 120 BPM, or strobe speed 4 over 64 s, or stroke speed 4 over 128 s. On the rig it strobes. The exported .qxw contains ONE step holding full intensity for the whole block. Chase speed 2 over 128 s loses most of its motion, and long movement figures become jumps of about half a second. No export warning is raised. Strobe speed 4 at 120 BPM hits the cap above 32 s (16 bars).

Check: Ran real exports at 120 BPM. Strobe 2 over 128 s, strobe 4 over 64 s and stroke 4 over 128 s each gave ONE step holding for the whole block. The controls were correct: strobe 2 over 32 s gave 256 steps, strobe 4 over 30 s gave 479. The plan doc mentions the 512 clamp only as background, and the code comment claims nothing reaches it, so it is not an accepted limit. Lowered to medium: full loss needs one uninterrupted fast effect block of about 64 s or more; somewhat shorter ones lose only resolution.

Fix: Raise or drop the cap on the envelope path (the lane path allows 2048), or split a long envelope into several Sequences. If a cap still applies, warn the user, and never pick a step longer than the interval the effect needs.

### #32 Second export in one session aims plane-targeted movement at the old stage planes
`utils/to_xml/unified_sequence.py:547`

Movement block targeting a plane (for example Back). Export the workspace, change the stage depth or width (or raise the highest fixture), export again without reloading the project. The second .qxw still holds the pan/tilt values for the old stage, while native output uses the new planes. Exporting also marks a project saved moments earlier as modified.

Check: Own script on festival_mainstage with a movement block targeting plane Back: exported, raised stage_height by 4, exported again. The step values were identical to the first export, while a fresh config with the same change gives different values. The export also changed pickle.dumps(config), so the project turns dirty. Lowered to medium: it needs a geometry change between two exports in one session, and a reload clears it.

Fix: Do not cache on the config. Build the planes once per create_qlc_workspace call and pass them down, or delete the attribute at the start and end of each export.

### #33 Autogenerate ignores gradual tempo: blocks overrun the next section or leave a dark gap
`autogen/generator.py:468`

A part with TRANSITION 'gradual'. From 160 to 80 BPM over 8 bars the section lasts 17.65 s, but autogen writes 24 s of blocks, so the last 6.35 s lie over the next section. From 80 to 160 BPM the section lasts 15.75 s but blocks stop after 12 s, leaving 3.75 s with no light.

Check: Own run: a gradual 160 to 80 BPM section at 12-29.65 s gets blocks up to 36 s. A gradual 80 to 160 BPM section at 24-39.75 s gets blocks only up to 36 s. Same function as 30, but a separate cause (part.bpm is used for every bar).

Fix: Use the real bar boundaries of the part (the accumulation in SongStructure.get_beat_times_in_range), or at least part.duration / part.num_bars, and clamp blocks to section_end.

### #34 Autogenerate gives repeated section names the first occurrence's audio analysis
`autogen/generator.py:329`

Song structured as Verse, Chorus, Verse, Chorus (same names repeated). A quiet first verse and a loud second verse get the same energy, effects, active groups and movement; the second verse stays nearly dark. The inspector report shows the first section's values for both.

Check: Ran generate_show with real analysis on a synthetic WAV with loudness steps .01/.1/.25/.3. Names Verse, Chorus, Verse, Chorus gave relative energy .3/.5/.3/.5; unique names gave .3/.5/.7/.9. The part name handler has no uniqueness check, so duplicate names are reachable.

Fix: Pair sections and parts by index (zip), or match on start_time as well as the name.

### #35 Master effects and scenes leave a fixture that sits in two groups dark or wrong
`utils/to_xml/preset_scenes_to_xml.py:852`

A mover belongs to 'Movers' and to a second group 'All'. In the exported Virtual Console, Master > Ping Pong and Random Stroke skip that mover on its own step, and the chase gains a phantom position. In the curated Master scenes (Fire, Sunset and so on) an RGB fixture gets the palette colour of its last group instead of its primary group.

Check: Own script: put a club_band mover in a second group 'All' and exported with VC options. 41 functions contained two different FixtureVal entries for the same fixture, for example 'RndStrobe Step 10' with '5,0' and '5,255'. create_master_presets never removes duplicates. The conflicting XML is reproduced; which value QLC+ keeps was not tested.

Fix: Track the fixture ids already seen and add each fixture once, under its primary group (first group wins).

### #36 Master colours, scenes, Party and Pulse never open the dimmer of fixtures with a master dimmer channel
`utils/to_xml/preset_scenes_to_xml.py:908`

Export the club_band demo and press Master > Red or Fire in QLC+: the PARs light up, but the Hero Spot 60 movers and the Wild Wash Pro stay dark. Master > Pulse, and the 'Master - Sparkle' chaser that the Sparkle button runs, do not touch those fixtures at all. The per-group colour buttons do open them. Master > Amber also turns the Hero Spot's wheel to Yellow.

Check: Own export of club_band with DEFAULT_VC_OPTIONS. 'Color - Red' gives Movers '7,37' and Back Wash '2,255,3,0,4,0' with no dimmer channel, while the group scene 'Movers - Red' has '5,255,7,37'. Party step 1 also lacks the dimmers, and Pulse step 1 leaves out both groups. 'Color - Amber' sets the wheel to 63, which is Yellow (51-75) in the Hero Spot definition; Amber is 126-150. The finder's note on 'Master - Sparkle' was only read in code; the separate 'Effect - Sparkle' steps do include these fixtures.

Fix: Use one helper that returns both dimmer presets (as _get_dimmer_channels does) in every master builder, and resolve wheel colours through get_color_wheel_info and find_color_wheel_dmx as the group scenes do.

### #37 The lane SOLO button has no effect on playback or export
`timeline_ui/light_lane_widget.py:784`

Press S on one lane in the Shows tab and play, or export: all other lanes keep playing and are exported unmuted. The UI's locked-song text says 'mute/solo stay live', so the user expects it to work.

Check: Clicked S on one lane and played natively: the other lane's fixture still output its block (dimmer 200). Muting that lane did change its output. A code search finds no reader of lane.solo in playback or export; it is only stored and saved. Not listed as open in ROADMAP or the plan docs.

Fix: Add one shared rule, lane audible = not muted and (no lane is soloed or this lane is soloed), and use it in native playback, the offline renderer and the export's isMute.

### #46 Turning SNAP off has no effect on effects: every drag still snaps to the beat
`timeline_ui/timeline_grid.py:352`

Click the SNAP chip off on the Shows tab, then move, trim, resize or draw an effect, or drag a fade handle: it still jumps to the beat grid, so off-grid placement is impossible.

Check: Clicked the SNAP chip off. The timeline widget had snap False but the block widget kept snap True. A 7 px drag that should end at 1.1167 s ended at 1.0 s.

Fix: Have LightBlockWidget read timeline_widget.snap_to_grid instead of keeping a copy, or push the state to every block widget in the fan-out and in create_light_block_widget.

### #47 Changing a lane's targets misaligns the rows below it and can leave effects too short to edit
`timeline_ui/light_lane_widget.py:769`

Add two lanes (each starts with 4 sublanes, 200 px) and set the first to a dimmer-only group: its canvas shrinks to 50 px but its header stays 200 px, so lane 2's canvas sits 150 px above its own header. Going from a dimmer-only lane with effects to movers keeps the effect widgets 50 px high in a 200 px lane, so the colour, movement and special rows cannot be seen or clicked until a zoom or reload.

Check: Own test on band_midsize: switching a 2-sublane lane to a 1-sublane group left the header at 105 px and shrank the stripe to 50 px, so the next lane's header sat at y 326 and its stripe at y 271. Switching a 1-sublane lane to Moving Wash gave a 200 px stripe with a 105 px header and the block widget still 50 px high. A reload restores the alignment.

Fix: Add a TimelineGrid method that re-pins header and stripe to the row height with the same rule as add_light_lane, call it when num_sublanes changes, then call update_position() on every block widget. update_fixture_groups does not recount num_sublanes either.

### #48 Parts added, deleted or reordered on the Structure tab do not reach the Shows tab until the song is reloaded
`gui/tabs/structure_tab.py:2992`

With the song open on Shows, add an 8-bar part on Structure and return: the ruler and total time still end at the old length, and playback stops there, so the new part cannot be played or edited.

Check: Own test: with the song open on Shows, I added a part on Structure and returned. The config duration is 39.75 s, but shows_tab.song_structure still says 23.75 s. _auto_save is a no-op and the Shows tab is not marked dirty. Delete and reorder were not run.

Fix: Mark the Shows tab dirty on every part edit, or have its on_tab_activated compare the parts with song_structure.parts and reload the structure.

### #51 Shift+click on an effect's header creates an invisible duplicate on top of it
`timeline_ui/light_block_widget.py:2222`

Shift+click an effect's header strip without dragging. A second identical effect is pasted at the same position, hidden exactly over the original, and the clipboard is replaced. Moving or deleting the effect later leaves the copy playing.

Check: Own test: a real QTest shift+click on the block header, without moving, raised the lane from 7 to 8 blocks. The new block has the same 0.0-3.75 s range as the original.

Fix: Only copy when the drag moved the envelope (new_start_time differs from drag_start_time).

### #52 Lanes with the same name: Ctrl+C / Ctrl+V pastes every effect into the last of them
`timeline_ui/effect_clipboard.py:168`

With Lane 1 and Lane 2, remove Lane 1 and click add lane: the new lane is also called 'Lane 2'. Select effects on both and copy/paste: all copies land on the second 'Lane 2', so they drive the wrong fixtures.

Check: With 2 lanes, removed the first and added a new one: both lanes were named Lane 2. Select all, copy and paste gave [1, 3] blocks instead of [2, 2]. The lookup in effect_clipboard.py is keyed by name, so the last lane wins.

Fix: Store the source lane's identity (and index) in the clipboard and prefer it when that lane is still on the timeline, with the name as fallback for pasting into another song. Pick an unused number for new lanes.

### #53 On a lane that targets single fixtures, OK in the colour dialog turns a colour-wheel block into RGB
`timeline_ui/light_block_widget.py:2814`

A lane targets 'Spots:0' (one fixture picked in TARGETS). Double-click a Wheel colour block and press OK without a change: the dialog shows no wheel section and the block's mode becomes RGB, so a wheel-only mover no longer gets its wheel colour.

Check: Own test on band_midsize with a Wheel-mode block, accepting ColourBlockDialog unchanged. With a plain group target the mode stays Wheel for all four groups that have a wheel. With the target 'Group:0' it becomes RGB for all of them. The lookup uses the raw first target as a group name, so the wheel options come back empty.

Fix: Resolve the lane's targets to fixtures (resolve_targets_unique) or strip the index with parse_target before the group lookup. With no wheel options, the dialog should leave color_mode as it is.

### #64 Embedded and standalone 3D views ignore address, universe and mode changes
`visualizer/renderer/fixtures.py:3561`

Readdress a fixture, or move it to another universe, without moving it on stage. The 3D preview keeps listening on the old address: the fixture stays dark or shows another fixture's channels, even while the real wire is right.

Check: Used FixtureManager on a real EGL context. After changing the address to 400 and pushing the new payload, the renderer stayed at address 1 and its dimmer read 0.0 for DMX sent at 400. As a control, moving the fixture 0.5 m recreated it at 400 with dimmer 1.0. update_fixtures compares only position and orientation.

Fix: Also compare universe, address, manufacturer, model and mode (or a payload fingerprint) and recreate the renderer when any differ.

### #66 LIVE tab does not learn about groups created or renamed in the Fixtures tab
`gui/gui.py:1219`

Create a group in Fixtures, assign a fixture and switch to LIVE. The group has no SELECT tile and no submaster, so it cannot be busked until the project is reloaded.

Check: Own test: created NewG on the Fixtures tab, assigned a fixture, ran on_groups_changed and opened LIVE. The group is in the config but not in live_tab.state.submasters. on_groups_changed never touches live_tab, and on_tab_activated rebuilds only positions.

Fix: Call live_tab.update_from_config() from on_groups_changed, and include colour and fixture count in the fingerprint.

### #67 Renaming a fixture disconnects it from the Stage plan; moves on the stage are lost
`gui/tabs/fixtures_tab.py:1495`

With the Stage tab already built, rename a fixture in Fixtures, go to Stage and drag it. The icon moves, but the config and the saved file keep the old position.

Check: Built the Stage tab, typed a new name in the Fixtures inspector (editingFinished included) and returned to Stage. stage_view.fixtures still had the old name as key. Moving the item to (3, 2) and saving left the fixture at -3.4, -2.0 on disk.

Fix: Rename through one path that rekeys the stage items, or refresh the stage tab on editingFinished.

### #69 Renaming a stage layer orphans the trusses on it
`gui/tabs/stage_tab.py:2457`

Add a truss, rename its layer from 'Truss 1' to 'Front', then drop a fixture on the truss. It no longer docks or gets the truss height.

Check: Own test with a 'truss-straight' element. Before the rename a dropped fixture gets layer 'Truss 1' and z 4.0. After _edit_layer to 'Front' (5.0 m), element.layer is still 'Truss 1' and the next dropped fixture gets layer '' and keeps z 2.6. In my run docked_to was still set, so the visible loss is the layer and the height, not necessarily the docking itself. _remove_layer was only read.

Fix: Update config.stage_elements in _edit_layer and _remove_layer as well.

### #70 Group colours and empty groups leak from the previously open project into the next one
`gui/tabs/fixtures_tab.py:408`

Open A, then B, where both have a group of the same name but different colours. B's group takes A's colour and Save writes it into B. An empty group created in A also appears in B and is saved there. Separately, an empty group loaded from a file disappears on the next save.

Check: Opened A, then B, and saved, even without visiting Fixtures again. The colour of Front PARs in B on disk changed from #123456 to A's #4477cc, and A's empty group OnlyInA was saved into B. Separately, an empty group stored in a file was gone after load and save.

Fix: On a config swap, clear both and seed them from config.groups (colours, and groups without fixtures).

### #72 An untouched project is marked unsaved right after opening, and gets a false recovery prompt later
`gui/gui.py:1577`

Open any project and do nothing. The unsaved marker appears, an autosave file is written, and on the next open the app reports autosaved changes newer than the project.

Check: Own test on an app-saved project: the fingerprint is stable, but it differs from the clean baseline after the rebind. The dict diff shows parts[].duration and start_time (and an audio path normalisation) being filled in. maybe_backup then writes the sidecar. Closing the window normally leaves it in place, so find_recoverable offers it on the next open.

Fix: Mark clean after the rebind and refresh, or exclude or compute the derived fields before the baseline is taken.

### #75 On a scaled display the orientation preview draws in the bottom-left corner and its rings cannot be grabbed where they appear
`gui/dialogs/orientation_dialog.py:1387`

With display scaling at 150 or 200 percent, open Set Orientation. The fixture is small in the lower-left corner, and dragging a ring needs a click at a different spot from where it is drawn.

Check: Rendered the preview widget myself at QT_SCALE_FACTOR 1 and 2, using the finder's harness. At 2 the framebuffer is 800x600 and the scene fills only the lower-left 400x300. paintGL uses logical width()/height() for the viewport. The ring picking mismatch follows from the code (NDC over the full widget); I did not click it.

Fix: Multiply the viewport by devicePixelRatioF().

### #77 The visualizer TCP feed serves the previous project after a project switch
`gui/tabs/shows_tab.py:2446`

Use the visualizer once, stop it, open another project and open the visualizer again. The external viewer shows the old rig. The same happens when a project without songs is loaded.

Check: Own test with a stub server class: started the feed, stopped it, opened another project and started it again. server.config was still the old project's, also after visiting the Shows tab. With the feed running, loading a rig-only file also left the old config. A later stage edit or song load while it runs corrects it.

Fix: Call tcp_server.update_config(self.config) when the server is started and in the project rebind.

## low (9)

### #15 A project whose effect blocks are all empty envelopes loses their times and names on reload
`config/compact_serializer.py:257`

Save a project in which no effect block has any sublane content yet, for example blocks added on a group whose fixture definition is unknown. After reopening, every block sits at 0-4 s without its name or effect.

Check: Own round trip: a 10-20 s block named 'Mine' with no sublanes loads as 0.0-4.0 with name None. expand_compact returns early when block_defs is missing.

Fix: In expand_compact, return early only when both block_defs and light_block_defs are missing.

### #16 The lighting-table wizard reads '2.101' addresses as universe 1, address 2
`utils/csv_table_import.py:246`

A venue sheet writes DMX addresses as universe.address, such as 2.101. The import patches the fixture at U1 address 2 and reports no row error.

Check: build_fixtures with address 2.101 gave universe 1, address 2 and no error. 2,101 gave the same. 2/101 is correctly reported as a row error.

Fix: Accept only whole-number floats such as '101.0'. Parse 'U.AAA' as universe and address when no universe column is mapped, otherwise report a row error.

### #29 Auto mode's movement speed limit lets heads move about 1.5 times faster than set
`utils/artnet/dmx_manager.py:1426`

Set the Auto movement speed limit to 90 degrees per second. A 540-degree head can pan at up to 132 degrees per second. Tilt uses the pan constant, so on a 190-degree tilt axis it is limited to about 46 degrees per second instead.

Check: Own run of _write_movement with the limit at 90 deg/s, 44 calls (1 s at the arbiter tick rate) on a MAC Aura (539/231 deg): pan moved 131.8 deg and tilt 56.5 deg. The code hardcodes 30 Hz and a 540 deg range. The limiter is off by default (max_movement_speed 0), so low is fair.

Fix: Base the step on the real elapsed time between frames, with current_time from update_dmx and a cap after gaps, and use fixture_map.pan_range and tilt_range per axis.

### #38 Export deletes a user song named PAUSE when the auto pause show is enabled
`utils/create_workspace.py:93`

A project file with pause_show enabled (loaded from older files; the current UI has no switch for it) also has a song called 'PAUSE'. Exporting replaces that song with the generated one and then deletes it from the open project; the next save loses it. If the export raises in between, the generated song stays in the project instead.

Check: Own script: with pause_show.enabled and a user song named PAUSE, create_qlc_workspace left config.songs empty. No code in gui/ sets pause_show, so it needs an older file plus that exact song name. Low is right.

Fix: Do not mutate the live config: export from a shallow copy with its own songs dict and a free name, or restore the previous entry in a finally block.

### #39 Autogenerate shows a raw Python error when the groups contain no fixtures
`autogen/generator.py:84`

A project whose groups are all empty (for example after deleting the fixtures), then AUTOGENERATE SONG. The user sees 'not enough values to unpack (expected 2, got 0)' instead of the intended 'No lanes were generated. Check fixture groups' message.

Check: Own call of generate_show with an empty group (audio analysis stubbed) returns []. AutogenWorker.run unpacks 'lanes, report = generate_show(...)' and emits str(e), so the user sees the raw unpack error.

Fix: Return ([], GenerationReport()) there.

### #54 Save as Riff loses the dimmer effect's direction, scope, build and phase settings
`timeline_ui/save_riff_dialog.py:182`

Save an effect with a waterfall set to 'up' (or a chase scoped globally, a cascade with build 0.3) as a riff and drop it back: it runs 'down' with fixture scope and build 0.7. No message says so.

Check: Own test through SaveRiffDialog._convert_block_to_riff, Riff to_dict/from_dict and to_light_block: waterfall up/global/0.3 comes back as down/fixture/0.7. RiffDimmerBlock has none of these fields.

Fix: Add the four fields to RiffDimmerBlock (written only when not default) and carry them through _convert_block_to_riff and Riff.to_light_block.

### #55 A fractional phase offset cannot be entered in the movement dialog
`timeline_ui/movement_block_dialog.py:752`

Type 22.5 degrees as phase offset (16 heads over a full circle): the field jumps to 22.0. The dimmer dialog's strobe speed does the same, 2.25 Hz becomes 2.2 Hz.

Check: In the real dialogs, setting phase to 22.5 became 22.0 (the field shows one decimal), and accept stored 22.0. Setting strobe to 2.25 became 2.2, although that field shows two decimals.

Fix: Use _sync_spin_from_slider for the phase link and the same rule for strobe. The gobo and prism rotation fields in special_block_dialog.py use the same slider link.

### #71 Autosave running during Save leaves an older recovery file behind
`gui/gui.py:1317`

Press Ctrl+S while the autosave worker is still writing. Save deletes the autosave, then the worker recreates it with the older content. The next open offers this older state as 'newer changes'; accepting it loses the saved work.

Check: Reproduced without slowing the writer: on a 430 KB project, calling _autosave_tick and then saving 10 ms later left an .autosave that find_recoverable offers. It happened in 1 of 6 delays, and never in 6 tries on a 102 KB project. save_configuration does not wait for the worker. Lowered to low: the window is under a second after an autosave tick, and any later save clears the file.

Fix: Wait for the worker (or bump a generation it checks before the final rename) before clearing the autosave.

### #76 On a scaled display the main 3D view renders at reduced resolution with the axis gizmo drawn inside the scene
`visualizer/renderer/engine.py:203`

At 200 percent scaling the 3D preview is pixelated, and the orientation gizmo sits in the middle of the stage instead of the top-right corner.

Check: Rendered RenderEngine at scale 1 and 2 using the finder's hidpi.py and compared the images myself. At scale 2, 111137 of 120000 aligned 2x2 pixel blocks are uniform, so the scene is rendered at half resolution and upscaled. The gizmo sits near the centre of the stage and the top-right corner is empty. paintGL passes logical width() and height().

Fix: Use physical pixels (size times devicePixelRatioF()) for the HDR size, the viewport and the gizmo.

## UI consistency

### Live SIZE buttons S / M / L have no visible label at normal window heights

gui/tabs/live_tab.py:2196-2211 creates them as output-select (padding 6px 4px, min-height 0) in a column that can shrink. With the band_midsize demo I measured each at 14 px high (size hint 28) for LiveTab heights 720, 900 and 980. They reach 28 px at 1080. The shipped golden tests/visual/goldens/win32/live_tab_dark.png also shows empty boxes.

Fix: Give these buttons a minimum height (or use a compact chip role) and add them to the clipping sweep, tested at 720p height.

### Disabled buttons look enabled for most roles

I grabbed enabled and disabled buttons of 13 variants in the dark theme. Pixel-identical: success, cta-outline, output-select, segment, lane-chip, lane-chip-accent, mode-chip, add-tile. The template handles disabled only for the base rule, primary, cta-accent, destructive and destructive-outline (theme.qss.template:128, 147-153, 193). Reachable cases: + LANE on a locked song (shows_tab.py:1447), INSPECTOR before a generation (shows_tab.py:422), Live PLAY with no songs (live_tab.py:1581), RENAME SONG on a locked song (structure_tab.py:2290), AUTOGENERATE SONG while running or locked (structure_tab.py:2798, 2816).

Fix: Add one shared :disabled rule after the role rules, and a test that every button role renders differently when disabled.

### The Stage tab says Morph has not shipped

gui/tabs/stage_tab.py:449-456 shows a permanently disabled MORPH... button with the tooltip 'Arrives with the morph milestone'. Tools > Morph to Venue... works (Ui_MainWindow.py:256, gui.py:1719). tests/unit/test_stage_layers.py:789-790 pins the disabled state.

Fix: Connect the button to the existing Morph action, or remove it, and update the test.

### PLACE MARK tooltip describes behaviour that was removed

stage_tab.py:441-446 says a click points the selected movement block at the spot and Shift keeps the target height. The handler docstring (stage_tab.py:1486 onward) says placement only, never touches a show block, and Shift keeps the mode armed. ROADMAP.md:145 records the change.

Fix: Reuse the correct wording already in the status message at stage_tab.py:1470-1474.

### Quick colour presets are misleading or unreadable

timeline_ui/colour_block_dialog.py:232 defines White as RGB 0,0,0 with W 255, and the button is painted from RGB only (line 381), so 'White' is a black button. Line 69 picks the ink by lightness() > 128, so Yellow, Lime and Cyan get white text. Live and Structure use a luminance formula instead (live_tab.py:234, structure_tab.py:498).

Fix: Paint the swatch with the white channel mixed in, and use one shared ink-on-fill helper everywhere.

### Headlines use the wrong typeface

DisplayLabel resolves to Barlow, not Barlow Condensed, because the template has no [role="display"] family rule. Probe output: 'display-> Barlow'. The Windows Structure golden shows song and part names in Barlow beside condensed buttons.

Fix: Add QLabel[role="display"] { font-family: $font_display$; } with a suitable weight. This changes pixels, so win32 goldens need regenerating on Windows.

### Neighbouring caps buttons use two typefaces

Stage strip: PLACE MARK is cta-outline (condensed), while MORPH... and EXPORT RIDER PDF have no role and render in Barlow (stage_tab.py:435-466). Auto: FILL NOW is cta-accent, START ENGINE has no role (auto_tab.py:793-814). Structure: RENAME SONG is condensed, LOCK and DELETE are not (structure_tab.py:2222-2236).

Fix: Give these buttons display roles, pin the family for destructive-outline when used in caps rows, and extend the test to all tabs.

### FILL NOW has a dead style rule

auto_tab.py:794 sets role cta-accent, but the local sheet at 799 targets QPushButton[role="primary"] { padding: 20px 44px; }. It never matches. Rendered width is 133 px against 203 px for START ENGINE.

Fix: Drop the role from the selector or change it to cta-accent. Lint local sheets whose role selector differs from the widget's role.

### The same action is styled differently in different places

TAP is a filled primary at 50x36 in Auto (auto_tab.py:728) and a grey 30x28 chip in Live (live_tab.py:1706). Pop-out is cta-outline 'POP OUT' in Shows (shows_tab.py:632), role nav 'POP-OUT' in Stage (stage_tab.py:1134-1136), pane-icon 'POP-OUT' in Auto (auto_tab.py:958), and 'Pop Out' in embedded_visualizer.py:70. Delete is filled red 'Remove' and 'Remove Universe' (fixtures_tab.py:823, configuration_tab.py:543), outlined 'DELETE' and '- Delete Part' (structure_tab.py:2234, 1653), and plain grey 'Remove' in the palette editor (colour_block_dialog.py:154).

Fix: Fix one role and one label per action in the guide: for example POP OUT as a pane-header button, and outlined red for every delete in a panel.

### Dialog confirm buttons do not follow one pattern

OK is accent-filled in the five block and target dialogs, Save as Riff and movement conversion (for example dimmer_block_dialog.py:239, target_selection_dialog.py:76). It is plain in Audio Settings, Fixture Libraries, Workspace Export and other button-box dialogs. Render uses its own inline green, 14px button (render_dialog.py:157-172). Orientation puts Cancel before a plain Apply (orientation_dialog.py:2585-2593).

Fix: Add one helper that builds the button box, sets role=primary on the accept button, and fixes order and default. Lint direct QDialogButtonBox use.

### Enter is bound to the wrong button in several dialogs

isDefault() after show(): Render dialog 'Select All', Warnings and Diagnostics 'COPY TO CLIPBOARD', Venue Pre-Flight 'DRIVE'. None of these dialogs calls setDefault, so Qt picks the first auto-default button. I observed the default flag and did not simulate the key press.

Fix: Set the default button explicitly in every dialog and switch off autoDefault on the others, through the same helper.

### Combo boxes, spin boxes and checkboxes lack their usual marks

theme.qss.template:237 removes the combo drop-down border and defines no arrow. No down-arrow or up-button rule exists in the template, gui/ or timeline_ui/. Spin buttons render as stray corner lines. Checked boxes are a solid square with no tick (line 372), and radio buttons share the square shape (line 366). The win32 Structure golden shows the same.

Fix: Add small themed SVGs for the combo arrow, spin arrows and tick, and make radio buttons visibly different.

### The project file has three names

17 UI strings say 'project' and 44 match 'config' or 'configuration' (a few of those are other uses, such as the Auto table header). The menu says 'Save Configuration' (Ui_MainWindow.py:176) but opens a dialog titled 'Save Project' (gui.py:1308). Home says 'New Project' and 'Open...', the menu says 'Load Configuration'. gui.py:1822 mentions 'your config.yaml' although the format is .lms.

Fix: Use 'project' everywhere in the UI and lint new user-visible 'config' strings.

### 'Show' and 'song' are mixed after the rename

The tab says '+ SONG', but errors say 'No Show Selected' (shows_tab.py:1542, 1599), 'Import Show Structure...' (Ui_MainWindow.py:182), and Live labels its song picker 'Show' (live_tab.py:1470). The menu also has 'Import Legacy CSV Songs...' while its dialog says 'Legacy CSV Shows Found' (gui.py:1821).

Fix: Define show, song and part in the guide's glossary and correct the strings.

### Messages point to tabs and controls that do not exist

auto_tab.py:1918 says 'Configuration tab', but the tab is called Universes (topbar.py:55). stage_tab.py:1779 says to enable 'Visualizer Server' in the Shows tab; no such control exists (that branch is a fallback and hard to reach). audio_settings_dialog.py:48 and preflight_dialog.py:65 say 'Shows' tab or timeline, while the nav says Timeline (topbar.py:65).

Fix: Build tab names in messages from the nav labels, or lint messages against the known tab names.

### Spelling and capitalisation vary between nearby labels

The dialog titled 'Edit Colour Block' contains 'Color Preview', 'Pick Color...' and 'Color Wheel' (colour_block_dialog.py:269, 317, 325, 394). 'COPY TO CLIPBOARD' sits beside 'Close' (warnings_dialog.py:83, 93) but is 'Copy to clipboard' in the crash dialog (crash_dialog.py:59). Also 'Refresh', 'Refresh devices', 'Refresh Devices'; 'Select None' versus 'Clear All'; 'AUTOGEN', 'AUTOGENERATE SONG...', 'Auto-Generate'; and one 'visualiser' (auto_tab.py:1108).

Fix: Choose British 'colour', caps only for chrome-row buttons and sentence case in dialogs. Then add a banned-spelling lint.

### Group title loses its ampersand

timeline_ui/movement_block_dialog.py:527 'Position & Preview' is passed to QGroupBox, which treats & as a shortcut marker. The offscreen render shows 'Position _Preview'.

Fix: Write && or 'and'. Lint single & in button, action, checkbox and group titles.

### DELETE is clipped on the Structure tab in the Windows golden

tests/visual/goldens/win32/structure_tab_dark.png shows the left edge of the D cut off in DELETE (structure_tab.py:2234). My Linux render shows it whole, so it may depend on platform or font metrics. The clipping sweep does not include this button.

Fix: Check on the Windows desk. Pin font family and weight in the role so the size hint matches the painted font, then add the button to the sweep.

## Guide proposal

**Answer to the design bible question:** partly. There is a frozen mockup handoff and a well-enforced colour system. There is no living guide for buttons, sizes, spacing, dialogs or wording, and that is where the visible inconsistencies are.

**Proposal:** add docs/design/GUIDE.md as the living authority, and mark docs/design/README.md as history only. Keep the guide short and back each rule with code.

**What it should contain**
1. **Button table.** One row per role: purpose, case, font, height, example. Suggested rules:
   - One cta-accent per screen, for the main action.
   - primary is the accept button in dialogs.
   - success is transport play only.
   - destructive-outline for deletes in panels; filled red only for stop or a final confirmation.
2. **Action dictionary.** One label, role and icon each for: pop out, delete/remove, refresh, tap, browse, copy, select all/none, autogenerate.
3. **Dialog recipe.** Intro text, group boxes, button order, default button, minimum margins.
4. **Scales.** Suggested starting points taken from the values already most common:
   - Spacing 0, 2, 4, 6, 8, 12, 16, 24.
   - Control heights 18 (lane chip), 22 (segment), 28 (chip), 36 (button), 44 or 66 (hero).
   - Text roles: micro-small 7, micro 8, readout 9 and 11, title 13, screen title 19.
5. **States.** Disabled, checked, focus and invalid for every role.
6. **Tables, empty states, hints.** Which helper or role to use.
7. **Glossary.** Project, show, song, part, lane, block, mark; the tab names; British spelling; where caps are allowed.
8. **Icons.** Line SVGs only, with a list of permitted text glyphs.

**Shared code to add**
- gui/ui_metrics.py for the scales.
- A `dialog_buttons()` helper.
- An `ink_on(color)` helper.
- One shared group palette.

**Rules that can be linted, cheapest first**
1. Every `setProperty("role", ...)` value exists in the template (AST scan, so all files are covered).
2. Every button role renders differently when disabled.
3. No non-zero border-radius outside an allowlist.
4. No emoji in UI string literals.
5. Banned words in translate() strings: Color, visualiser, config, POP-OUT.
6. Single & in titles.
7. Every QTableWidget in a file is passed to `apply_modern_table_style`.
8. QDialogButtonBox only through the helper; every QDialog has an explicit default button.
9. setSpacing, setContentsMargins and setFixedHeight literals come from the scale, with a shrinking allowlist like the colour lint.
10. Role selectors in a local stylesheet match the widget's role.
11. A clipping sweep that walks all visible text buttons at 720p instead of a hand-kept list. It needs an exemption for the fallback-font problem on offscreen Windows.

**Suggested order**
1. Fix the defects that need no design decision: blank SIZE labels, disabled states, MORPH button, PLACE MARK tooltip, colour presets, default buttons, ampersand.
2. Agree the button table and glossary, since those need the owner's choice.
3. Add lints 1 to 6, then the scales.

The font, arrow and disabled-state fixes change pixels, so they need a golden regeneration on Windows.

## Coverage

### data

Read closely: config/models.py, config/migrations.py, config/compact_serializer.py, utils/config_merge.py, utils/autosave.py, utils/show_io.py, utils/fixture_io.py, utils/csv_table_import.py, utils/templates.py, utils/morph/{plan,compile,checker,preflight,preview}.py, utils/morph_cli.py, riffs/riff_library.py, and the save, load, import, export and autosave parts of gui/gui.py.

Read in part, following callers: gui/tabs/{fixtures,shows,structure,stage}_tab.py, gui/StageView.py, gui/screens/morph_screen.py, utils/create_workspace.py, utils/export_cli.py, gui/dialogs/workspace_options_dialog.py, utils/fixture_library.py, utils/app_settings.py, utils/morph/analysis_cache.py, utils/legacy_show_converter.py.

Skimmed: utils/gdtf_loader.py (first half only).

Not read: utils/gdtf_share.py, gdtf_mesh.py, gdtf_data.py, fixture_capabilities.py, fixture_utils.py, utils/movement_migration.py, sublane_presets.py, app_identity.py (grep only), the scene library, most of gui/dialogs/morph_patchbay.py, and the riff save UI.

Checked and not reported: an autosave worker finishing after a manual save and leaving a stale backup. It did not reproduce with a 175 KB project at four different delays; larger projects were not tried.

I searched ROADMAP.md and the docs for the main topics (audio references, export intensity, mark rename, spatial subset, _loaded_from) and found none of these listed as known. I did not read the four 'known and accepted' documents in full.

The GUI repros drive the real MainWindow through the repo's e2e conftest, with GL and modal dialogs stubbed. Repro scripts are in <scratch>/review/datamodel/ (test_model.py, test_gui.py, test_gui2.py, test_gui3.py; run with 'bash run.sh <file> -k <test>'). Running test_gui.py as a whole can abort in teardown from an audio-loader thread touching a deleted widget, so run its tests one at a time. The repo working tree is unchanged.

### output

Read closely: utils/artnet/arbiter.py, shows_artnet_controller.py, sender.py, dmx_manager.py, live_engine.py, live_layer.py, pause_layer.py, preflight_layer.py; auto/dmx_output.py; most of auto/engine.py; utils/timecode/chase.py, runner.py, ltc.py, tc.py; audio/ltc_input.py, live_input.py, ring_buffer.py, simple_audio_player.py; gui/ltc_input_service.py; the playback, output and song-load parts of gui/tabs/shows_tab.py; the arbiter, LTC, config-rebind and tab-change parts of gui/gui.py; start/stop and lifecycle in gui/tabs/auto_tab.py; LiveState mutators in gui/tabs/live_tab.py; Structure tab playback.
Skimmed: utils/yoke.py (wire conversion part), audio/audio_file.py, the second halves of audio/realtime_spectral.py and auto/bpm_detector.py, the beginning of effects/dimmer_effects.py, preflight_dialog.py (arbiter use only), the export's segment code for comparison.
Not read: utils/pan_track.py, rudiments/, effects/movement_effects.py and timing.py, most of effects/dimmer_effects.py, utils/timeline_sampling.py, audio/device_manager.py, audio/spectral_analysis.py, audio/waveform_analyzer.py, auto/settings.py, visualizer/artnet/listener.py.
Repros ran against the real MainWindow offscreen with a stub sender (no packets), the SDL dummy audio driver, and HOME/QSettings in scratch. Auto was reproduced by driving AutoDMXController on the window's shared arbiter the way auto_tab does, not by clicking START, because the e2e audio stub refuses to open. No real audio input or hardware was used. Repo status is clean after the runs.
Rejected as already recorded: Live submasters and the soft blackout not scaling engine effects (docs/archive/live-output-plan.md scope cuts, ROADMAP).

### export

Read closely: utils/to_xml/shows_to_xml.py, setup_to_xml.py, unified_sequence.py, preset_scenes_to_xml.py, virtual_console_to_xml.py; utils/create_workspace.py, utils/export_cli.py, utils/pause_show_generator.py, utils/midi_utils.py, utils/target_resolver.py; main.py; autogen/generator.py, matcher.py, spatial.py, color_generator.py; timeline/song_structure.py; utils/tcp/server.py; effects/timing.py. Read in part, to compare native with export: utils/artnet/dmx_manager.py (scheduling, update_dmx, special blocks), utils/artnet/shows_artnet_controller.py, gui/gui.py (export and dirty fingerprint), gui/tabs/structure_tab.py and gui/dialogs/autogen_dialog.py (autogen launch and result), audio/spectral_analysis.py (section loop). Skimmed: utils/tcp/protocol.py (start only), utils/to_xml/step_fades.py (value parser only), ROADMAP.md and the docs plans (keyword searches for known items). Not read: step_compaction.py, sliders_to_xml.py, timeline/light_lane.py beyond searches, autogen/report.py, all of scripts/ (including export_hash_check.py and yoke_parity_census.py), utils/morph. Not tested: loading any exported file in real QLC+, multi-universe rigs beyond reading the code, the fade collapse path, and determinism across runs. For the autogen repros, r3.py called the block generator directly and r5.py/r6.py stubbed the audio analysis; no real audio was analysed. All scripts and output are in <scratch>/review/export/; the repo was not changed.

### editor

Read closely: timeline_ui/undo_commands.py, effect_clipboard.py, selection_manager.py, light_lane_widget.py, timeline_grid.py; the interaction, undo, dialog and clipboard parts of light_block_widget.py; the load, save, lane, selection, playback and autogen parts of gui/tabs/shows_tab.py; the song, part, audio and autogen handlers of gui/tabs/structure_tab.py; utils/sublane_edit.py; timeline/light_lane.py; the load/save halves of the four block dialogs; the song import, save, tab-switch and config-rebind paths of gui/gui.py.

Skimmed: audio_lane_widget.py, riff_browser_widget.py (first part), save_riff_dialog.py, target_selection_dialog.py, the snap code of timeline_widget.py, auto_tab.py (method list plus activation and the first part of start), and the open/decided items of the plan docs and ROADMAP (by search and in part). None of the findings showed up there.

Not read: audio_waveform_widget.py, master_timeline_widget.py, selection_overlay.py, fade_fields.py, paint code in light_block_widget.py, most of auto_tab.py, the Structure tab's setlist/pause/trigger editors and its playback, autogen_dialog.py and generation_inspector.py.

Ramp and crossfade code was read but I found no defect there; I did not stress it with scripts.

All repro scripts are in <scratch>/review/timeline/ (run: bash <scratch>/review/timeline/run.sh <test file>). They use the real MainWindow with the e2e stubs, offscreen, with settings isolated. In test_repro2.py::test_fast_switch_structure and test_repro3.py::test_fast_cards the suspected Structure-side variant of the fast-switch bug did not occur, because the Structure-to-Shows sync never runs (first finding); fixing that sync without the loading guard could expose it.

### shell

All repro scripts and images are in <scratch>/review/shell (test_a.py to test_g.py via run.sh; hidpi.py and hidpi_o.py run directly). No repo file was changed.

Read closely: gui/gui.py, gui/tabs/configuration_tab.py, gui/tabs/base_tab.py, gui/StageView.py, gui/tabs/fixtures_tab.py from line 560, gui/tabs/stage_tab.py lines 1582-2778 except plot export, utils/autosave.py, utils/artnet/shows_artnet_controller.py, most of utils/artnet/arbiter.py, utils/timecode/runner.py, visualizer/renderer/engine.py, composable_fixtures.py and camera.py, visualizer/artnet/listener.py, visualizer/tcp/client.py, visualizer/build_mode.py, gui/widgets/embedded_visualizer.py, and FixtureManager in visualizer/renderer/fixtures.py.

Read in part or skimmed: visualizer/main.py, gui/tabs/live_tab.py (state, activation, group rebuild), utils/artnet/live_engine.py, gui/stage_items.py, gui/dialogs/orientation_dialog.py (panel logic and paintGL), render_dialog.py, csv_import_wizard.py, workspace_options_dialog.py, fixture_browser_dialog.py, gui/screens/morph_screen.py (preview, exit, commit), visualizer/renderer/hdr.py, gui/widgets/topbar.py, and shows_tab.py and structure_tab.py only where the shell calls them.

Not read: morph_patchbay.py, preflight_dialog.py (only grepped), autogen_dialog.py, generation_inspector.py, the GDTF Share and library dialogs, about/crash/diagnostics/warnings dialogs, screensaver.py, home_screen.py and the remaining small widgets, visualizer/renderer chassis, beams, floor_projection, stage, stage_planes, gizmo and gdtf mesh code, and the legacy fixture renderer classes. Mesh posture, beam geometry and GL leaks inside those renderer files were therefore NOT checked. Theme and language switching were not tested.

The GL checks ran on Mesa through EGL or a hidden Wayland window with a small loader shim, not on Windows.
