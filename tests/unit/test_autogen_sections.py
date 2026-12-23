"""Autogenerate lays each section's blocks inside that section.

Runs the generator the way the AUTOGEN buttons do, with only the audio
analysis stubbed: the meter and a gradual tempo decide how long a bar
lasts, a repeated section name keeps its own analysis, and a rig without
fixtures gives an empty result instead of an error.
"""

import pytest

import autogen.generator as generator
from audio.spectral_analysis import SectionAnalysis, SongAnalysis
from config.models import (Configuration, Fixture, FixtureGroup, FixtureMode,
                           ShowPart)
from timeline.song_structure import SongStructure


def _part(name, signature="4/4", bpm=120.0, num_bars=8, transition="instant"):
    return ShowPart(name=name, color="#123456", signature=signature, bpm=bpm,
                    num_bars=num_bars, transition=transition)


def _config():
    fixture = Fixture(
        universe=1, address=1, manufacturer="Generic", model="RGB",
        name="P1", groups=["Wash"], current_mode="3ch",
        available_modes=[FixtureMode("3ch", 3)])
    return Configuration(
        fixtures=[fixture],
        groups={"Wash": FixtureGroup("Wash", [fixture])})


@pytest.fixture
def stub_audio(monkeypatch):
    """One analysis per part, in order; loudness from ``levels``."""
    levels = []

    def analyze(_path, structure):
        sections = []
        for i, part in enumerate(structure.parts):
            level = levels[i] if i < len(levels) else 0.5
            sections.append(SectionAnalysis(
                name=part.name, start_time=part.start_time,
                end_time=part.start_time + part.duration,
                spectral_flux_avg=level, transient_sharpness=0.5,
                spectral_richness=0.8, vocal_presence=0.0,
                spectral_centroid_avg=2000.0, rms_energy=level,
                spectral_contrast_avg=1.0))
        return SongAnalysis(sections=sections,
                            duration=structure.get_total_duration())

    def no_frames(path):
        raise FileNotFoundError(path)

    monkeypatch.setattr(generator, "analyze_song", analyze)
    monkeypatch.setattr("audio.spectral_analysis.compute_frame_features",
                        no_frames)
    return levels


def _generate(parts):
    structure = SongStructure()
    structure.load_from_show_parts(parts)
    lanes, report = generator.generate_show("x.wav", structure, _config())
    blocks = sorted((b for lane in lanes for b in lane.light_blocks),
                    key=lambda b: b.start_time)
    return structure, blocks, report


def _assert_blocks_tile_the_song(structure, blocks):
    """End to end without a gap or an overlap, sublanes included, and
    with an edge on every section boundary."""
    assert blocks[0].start_time == 0.0
    for before, after in zip(blocks, blocks[1:]):
        assert after.start_time == pytest.approx(before.end_time, abs=1e-6)
    assert blocks[-1].end_time == pytest.approx(
        structure.get_total_duration(), abs=1e-6)
    starts = [b.start_time for b in blocks]
    for part in structure.parts:
        assert any(s == pytest.approx(part.start_time, abs=1e-6)
                   for s in starts), part.name
    for block in blocks:
        for sub in block.dimmer_blocks + block.colour_blocks:
            assert (sub.start_time, sub.end_time) == (
                block.start_time, block.end_time)


class TestBlocksFillTheirSection:

    @pytest.mark.parametrize("signature", ["4/4", "3/4", "6/8", "7/8", "2/2"])
    @pytest.mark.parametrize("num_bars", [3, 8, 9])
    def test_every_meter(self, stub_audio, signature, num_bars):
        structure, blocks, _ = _generate([
            _part("Verse", signature, num_bars=num_bars),
            _part("Chorus", signature, num_bars=num_bars)])
        _assert_blocks_tile_the_song(structure, blocks)

    @pytest.mark.parametrize("bpm, target", [(160.0, 80.0), (80.0, 160.0)])
    @pytest.mark.parametrize("num_bars", [3, 8, 9])
    def test_gradual_tempo(self, stub_audio, bpm, target, num_bars):
        structure, blocks, _ = _generate([
            _part("Verse", bpm=bpm),
            _part("Break", bpm=target, num_bars=num_bars,
                  transition="gradual"),
            _part("Chorus", bpm=target)])
        _assert_blocks_tile_the_song(structure, blocks)

    def test_gradual_phrase_edges_are_bar_lines(self, stub_audio):
        structure, blocks, _ = _generate([
            _part("Verse", bpm=160.0),
            _part("Break", bpm=80.0, transition="gradual")])
        bars = [t for t, is_bar in structure.get_beat_times_in_range(
            0.0, structure.get_total_duration() + 1.0) if is_bar]
        for block in blocks:
            assert min(abs(block.start_time - t) for t in bars) < 1e-6


class TestRepeatedSectionNames:

    LEVELS = [0.1, 0.4, 0.7, 1.0]

    def _report(self, stub_audio, names):
        stub_audio[:] = self.LEVELS
        return _generate([_part(name) for name in names])

    def test_same_result_as_with_unique_names(self, stub_audio):
        _, blocks, report = self._report(
            stub_audio, ["Verse", "Chorus", "Verse", "Chorus"])
        _, unique_blocks, unique = self._report(
            stub_audio, ["Verse 1", "Chorus 1", "Verse 2", "Chorus 2"])
        assert [s.rms_energy for s in report.sections] == self.LEVELS
        energies = [s.relative_energy for s in report.sections]
        assert energies == [s.relative_energy for s in unique.sections]
        assert energies == sorted(set(energies))
        assert ([(b.start_time, b.effect_name, b.dimmer_blocks[0].intensity)
                 for b in blocks]
                == [(b.start_time, b.effect_name, b.dimmer_blocks[0].intensity)
                    for b in unique_blocks])


class TestStructureTabFlow:
    """AUTOGENERATE SONG on the Structure tab, with the worker run in
    place of its thread."""

    @pytest.fixture
    def tab(self, qapp, stub_audio, monkeypatch):
        from unittest.mock import patch

        from PyQt6.QtWidgets import QDialog, QMessageBox

        import gui.dialogs.autogen_dialog as autogen_dialog
        from autogen.matcher import AutogenConfig
        from config.models import Song, TimelineData
        from gui.tabs.structure_tab import StructureTab

        class AcceptedDialog:
            result_config = AutogenConfig()
            result_key_signature = None
            result_palette = None

            def __init__(self, *args, **kwargs):
                pass

            def exec(self):
                return QDialog.DialogCode.Accepted

        monkeypatch.setattr(autogen_dialog, "AutogenDialog", AcceptedDialog)
        monkeypatch.setattr(autogen_dialog.AutogenWorker, "start",
                            lambda worker: worker.run())
        self.messages = []
        for kind in ("information", "warning", "critical"):
            monkeypatch.setattr(QMessageBox, kind, staticmethod(
                lambda *a, **k: self.messages.append(a[2])))

        config = _config()
        config.songs["Alpha"] = Song(
            name="Alpha",
            parts=[_part(n) for n in ("Verse", "Chorus", "Verse", "Chorus")],
            timeline_data=TimelineData())
        with patch("utils.midi_utils.discover_midi_profiles", return_value=[]):
            tab = StructureTab(config, parent=None)
        tab.update_from_config()
        tab._load_show("Alpha")
        monkeypatch.setattr(tab, "_shows_tab_delegate", lambda: None)
        monkeypatch.setattr(tab, "_autogen_audio_path", lambda: "song.wav")
        yield tab
        tab.cleanup()
        tab.deleteLater()

    def test_analysis_rows_show_the_selected_repeat(self, tab, stub_audio):
        stub_audio[:] = [0.1, 0.4, 0.7, 1.0]
        tab._on_autogenerate()
        parts = tab.config.songs["Alpha"].parts
        for index, level in enumerate(stub_audio):
            tab._selected_index = index
            assert tab._section_report(parts[index]).rms_energy == level

    def test_a_part_without_a_name(self, tab):
        """The name field can be emptied."""
        tab._selected_index = 1
        tab._on_part_name_edited("")
        tab._on_autogenerate()
        lanes = tab.config.songs["Alpha"].timeline_data.lanes
        assert lanes and lanes[0].light_blocks, self.messages

    def test_groups_without_fixtures_say_so(self, tab):
        for group in tab.config.groups.values():
            group.fixtures.clear()
        tab.config.fixtures.clear()
        tab._on_autogenerate()
        assert len(self.messages) == 1
        assert self.messages[0].startswith("No lanes were generated.")
        assert tab.autogen_btn.isEnabled()
        assert tab.config.songs["Alpha"].timeline_data.lanes == []
