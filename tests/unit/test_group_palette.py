"""One palette and one rule for the colour of a group. Four tabs carried
their own copy; tests/unit/test_theme_lint.py rejects a new one."""

import pytest

from config.models import Configuration, FixtureGroup
from gui.group_palette import GROUP_PALETTE, NO_GROUP_COLOR, group_color


@pytest.mark.parametrize("saved, expected", [
    ("#12AB34", "#12ab34"),
    (NO_GROUP_COLOR, GROUP_PALETTE[1]),
    ("", GROUP_PALETTE[1]),
    ("no colour", GROUP_PALETTE[1]),
])
def test_the_own_colour_wins_over_the_palette(saved, expected):
    config = Configuration(
        groups={"Front": FixtureGroup("Front", [], color=saved)})
    assert group_color(config, "Front", 1) == expected
    assert group_color(config, "unknown", len(GROUP_PALETTE)) \
        == GROUP_PALETTE[0]


def test_a_new_group_has_no_colour_of_its_own():
    assert FixtureGroup("Front", []).color == NO_GROUP_COLOR


def test_auto_and_live_give_a_group_the_same_colour(qapp):
    from gui.tabs.auto_tab import AutoTab
    from gui.tabs.live_tab import LiveTab
    config = Configuration(groups={
        name: FixtureGroup(name, [], color=color)
        for name, color in (("A", NO_GROUP_COLOR), ("B", "#102030"),
                            ("C", NO_GROUP_COLOR))})
    tabs = [cls(config, parent=None) for cls in (AutoTab, LiveTab)]
    try:
        for tab in tabs:
            tab.update_from_config()
            assert tab._group_colors == {
                "A": GROUP_PALETTE[0], "B": "#102030",
                "C": GROUP_PALETTE[2]}
    finally:
        for tab in tabs:
            tab.deleteLater()
