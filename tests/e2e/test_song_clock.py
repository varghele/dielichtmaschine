"""What clock a playing song runs on (code review 2026-12: #19).
Driven through the real MainWindow and the real pygame player on SDL's
dummy audio device.
"""
from __future__ import annotations

import pytest

from audio import simple_audio_player as sap
from config.models import DimmerBlock, LightBlock, SetlistEntry
from tests.e2e.test_output_follows_rig import (  # noqa: F401 (fixtures)
    LEVEL, make_config, open_config, par, rig, wait_for, wire)
from tests.e2e.test_project_file_safety import (make_song, make_wav,
                                                wait_audio)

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
