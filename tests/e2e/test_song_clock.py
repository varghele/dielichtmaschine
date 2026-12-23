"""What clock a playing song runs on: its audio while there is some, the
wall clock without it or after it (code review 2026-12: #19, #22).
Driven through the real MainWindow and the real pygame player on SDL's
dummy audio device. Also who may start it: nobody on the Structure tab
while a timecode chase is armed.
"""
from __future__ import annotations

import time

import pytest

from audio import simple_audio_player as sap
from config.models import (DimmerBlock, LightBlock, Setlist, SetlistEntry,
                           SongTrigger)
from tests.e2e.conftest import TAB_SHOWS, TAB_STRUCTURE, goto_tab
from tests.e2e.test_output_follows_rig import (  # noqa: F401 (fixtures)
    LEVEL, make_config, open_config, par, rig, wait_for, wire)
from tests.e2e.test_project_file_safety import (make_song, make_wav,
                                                wait_audio)
from utils.timecode import FPS_25, SetlistTimecodeRunner

pytestmark = pytest.mark.skipif(not sap.PYGAME_AVAILABLE,
                                reason="needs pygame")

SR = 44100


@pytest.fixture(autouse=True)
def dummy_audio(monkeypatch):
    monkeypatch.setenv("SDL_AUDIODRIVER", "dummy")
    sap._reset_shared_player_for_tests()
    yield
    sap._reset_shared_player_for_tests()


def test_song_without_audio_after_one_with_audio(rig, wire, tmp_path):
    """#19: the rig follows the playhead, not the last song's player."""
    config = make_config([par("P1", 1)])
    config.songs["Song"].timeline_data.audio_file_path = make_wav(
        tmp_path / "a.wav", frames=5 * SR)
    # Dark at first, then LEVEL: a clock stuck at 0 never gets there.
    silent = make_song("Silent")
    lane = config.songs["Song"].timeline_data.lanes[0]
    block = LightBlock(start_time=0.0, end_time=16.0, effect_name="")
    block.dimmer_blocks += [DimmerBlock(0.0, 0.3, intensity=LEVEL // 2),
                            DimmerBlock(0.3, 16.0, intensity=LEVEL)]
    silent.timeline_data.lanes = [type(lane)(
        name="Lane", fixture_targets=["Pars"], light_blocks=[block])]
    config.songs["Silent"] = silent
    config.setlist.entries.append(SetlistEntry(song="Silent"))
    open_config(rig, config)
    tab = rig.shows_tab
    wait_audio(tab.audio_lane)

    tab.play_btn.click()
    assert tab.simple_audio_player.is_playing()
    assert wait_for(lambda: tab._get_current_position() > 0.1)
    tab.show_combo.setCurrentIndex(tab.show_combo.findData("Silent"))
    tab.play_btn.click()

    assert wait_for(lambda: tab.playhead_position > 0.4)
    assert tab.chase_transport().position() == \
        pytest.approx(tab.playhead_position)
    assert wait_for(lambda: wire.value(1) == LEVEL)
    tab.stop_btn.click()


@pytest.fixture(params=["shows", "structure"])
def short_audio(request, main_window, tmp_path):
    """The tab with a 2 s song open whose audio is over after 0.4 s."""
    config = make_config([])
    song = make_song("Song", make_wav(tmp_path / "a.wav",
                                      frames=int(0.4 * SR)))
    song.parts[0].num_bars = 1
    config.songs = {"Song": song}
    config.setlist = Setlist(entries=[SetlistEntry(song="Song")])
    open_config(main_window, config)
    if request.param == "shows":
        goto_tab(main_window, TAB_SHOWS)
        tab = main_window.shows_tab
    else:
        goto_tab(main_window, TAB_STRUCTURE)
        tab = main_window.structure_tab
    wait_audio(tab.audio_lane)
    assert tab.song_structure.get_total_duration() == pytest.approx(2.0)
    return tab


def seek(tab, seconds):
    """Drag the position slider there."""
    tab.position_slider.sliderPressed.emit()
    tab.position_slider.setValue(int(seconds / 2.0 * 1000))
    tab.position_slider.sliderReleased.emit()


class TestAudioShorterThanTheSong:
    """#22: the show runs on to the end of the song."""

    def test_runs_on_without_a_jump_and_finishes(self, short_audio):
        tab, trace = short_audio, []

        def finished():
            if tab.is_playing:
                trace.append((time.time(), tab.playhead_position))
            return not tab.is_playing
        tab.play_btn.click()
        assert tab.simple_audio_player.is_playing()
        start = tab.simple_audio_player._start_time
        assert wait_for(finished, timeout=8)
        assert trace[-1][0] - start >= 1.7
        assert trace[-1][1] > 1.7
        positions = [position for _t, position in trace]
        assert positions == sorted(positions)
        # Never ahead of the clock it was on while the audio ran.
        assert all(p <= t - start + 0.01 for t, p in trace)
        assert tab.playhead_position == 0.0

    def test_pause_and_resume_after_the_audio_ended(self, short_audio):
        tab = short_audio
        tab.play_btn.click()
        assert wait_for(lambda: tab.playhead_position > 0.7)
        tab.play_btn.click()
        paused = tab.playhead_position
        assert not wait_for(lambda: tab.playhead_position != paused,
                            timeout=0.2)
        resumed = time.time()
        tab.play_btn.click()
        assert wait_for(lambda: tab.playhead_position > paused)
        assert tab.playhead_position <= paused + time.time() - resumed + 0.01
        assert wait_for(lambda: not tab.is_playing, timeout=8)

    def test_seek_after_the_audio_ended(self, short_audio):
        tab = short_audio
        tab.play_btn.click()
        assert wait_for(lambda: tab.playhead_position > 0.6)
        seek(tab, 0.1)          # back into the audio
        assert wait_for(lambda: tab.playhead_position < 0.4)
        seek(tab, 1.5)          # and past its end
        assert wait_for(lambda: tab.playhead_position >= 1.5)
        assert wait_for(lambda: not tab.is_playing, timeout=8)

    def test_starting_past_the_end_of_the_audio(self, short_audio):
        tab = short_audio
        seek(tab, 1.2)
        tab.play_btn.click()
        assert wait_for(lambda: tab.playhead_position > 1.3)
        assert wait_for(lambda: not tab.is_playing, timeout=8)


def test_chase_settles_when_the_mixer_starts_slowly(
        main_window, tmp_path, monkeypatch):
    """Starting late in a long MP3 takes the mixer 0.1 s and more. The
    chase then has to seek once, ahead by that much, not on every tick."""
    config = make_config([])
    song = make_song("Song", make_wav(tmp_path / "a.wav", frames=8 * SR))
    config.songs = {"Song": song}
    config.setlist = Setlist(entries=[SetlistEntry(
        song="Song", trigger=SongTrigger(mode="smpte",
                                         timecode="01:00:00:00"))])
    open_config(main_window, config)
    goto_tab(main_window, TAB_SHOWS)
    tab = main_window.shows_tab
    wait_audio(tab.audio_lane)
    starts, real_play = [], sap.pygame.mixer.music.play

    def slow_play(*args, **kwargs):
        time.sleep(0.15)
        real_play(*args, **kwargs)
        starts.append(time.time() - kwargs["start"])
    monkeypatch.setattr(sap.pygame.mixer.music, "play", slow_play)

    runner = SetlistTimecodeRunner(
        config.setlist, tab.chase_transport(),
        duration_of=main_window._chase_song_duration, rate=FPS_25)
    begin = time.time()
    for _ in range(8):
        runner.update(3600.0 + time.time() - begin)
        assert not wait_for(lambda: False, timeout=0.1)
    assert tab.is_playing
    assert len(starts) == 2                     # the start and one seek
    position = tab._get_current_position()
    assert position == pytest.approx(time.time() - begin, abs=0.08)
    # and that is what is heard, too
    assert position == pytest.approx(time.time() - starts[-1], abs=0.04)
    tab.stop_btn.click()


class _NoSignal:
    """The LTC service with an input that opens and stays silent."""
    device_hint = ""

    def start(self): return True
    def stop(self): pass
    def detected_rate(self): return None
    def position(self): return None
    def state(self): return "no_signal"


def test_the_structure_tab_does_not_play_while_the_chase_is_armed(
        rig, tmp_path, monkeypatch):
    from PyQt6.QtCore import Qt
    from PyQt6.QtTest import QTest

    config = make_config([par("P1", 1)])
    config.songs["Song"].timeline_data.audio_file_path = make_wav(
        tmp_path / "a.wav", frames=20 * SR)
    open_config(rig, config)
    goto_tab(rig, TAB_STRUCTURE)
    tab = rig.structure_tab
    wait_audio(tab.audio_lane)
    monkeypatch.setattr(rig, "ltc_service", _NoSignal)

    def seek(permille):
        tab.position_slider.sliderPressed.emit()
        tab.position_slider.setValue(permille)
        tab.position_slider.sliderReleased.emit()

    def silent():
        return not tab.is_playing and not tab.playback_timer.isActive() \
            and not tab.simple_audio_player.is_playing()

    tab.play_btn.click()
    assert tab.is_playing and tab.simple_audio_player.is_playing()
    assert rig.arm_ltc_chase()
    assert silent()                 # the desk is the master now
    for start in (tab.play_btn.click,
                  lambda: QTest.keyClick(tab.play_btn, Qt.Key.Key_Space)):
        rig.statusBar().clearMessage()
        start()
        assert silent()
        assert "Disarm it first" in rig.statusBar().currentMessage()
    seek(300)                       # moves the playhead, no sound
    assert silent()

    rig.disarm_ltc_chase()
    tab.play_btn.click()
    assert tab.is_playing and tab.simple_audio_player.is_playing()
    # From where it was moved to meanwhile.
    assert tab.simple_audio_player.get_current_position() > 1.0
    tab.stop_btn.click()
