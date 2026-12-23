# gui/tabs/__init__.py

from .base_tab import BaseTab
from .configuration_tab import ConfigurationTab
from .fixtures_tab import FixturesTab
from .auto_tab import AutoTab
from .live_tab import LiveTab
from .midi_tab import MidiTab
from .shows_tab import ShowsTab
from .stage_tab import StageTab
from .structure_tab import StructureTab

__all__ = [
    'BaseTab', 'ConfigurationTab', 'FixturesTab', 'AutoTab', 'LiveTab', 'MidiTab',
    'ShowsTab', 'StageTab', 'StructureTab',
]
