"""The colours of fixture groups (docs/design/GUIDE.md, "Colour").

Data colours: a group's own colour (``FixtureGroup.color``) is what every
tab shows. The palette supplies one while the user has not picked any, and
the edge of a song that has no parts yet.
"""

from PyQt6.QtGui import QColor

#: Amber, cyan, magenta, green, blue, terracotta, violet, grey: mid tones
#: that read as text on the dark theme and as a tint on both.
GROUP_PALETTE = (
    "#D9A441", "#4ECBD4", "#C95FD0", "#6F9E4C",
    "#5F86C9", "#C96A5F", "#9A7FD0", "#8D9299",
)

#: ``FixtureGroup.color`` of a group nobody gave a colour.
NO_GROUP_COLOR = "#808080"


def saved_group_color(group):
    """The colour the project holds for ``group`` as "#rrggbb", or None
    when it has none of its own."""
    saved = getattr(group, "color", None)
    if saved and saved != NO_GROUP_COLOR and QColor(saved).isValid():
        return QColor(saved).name()
    return None


def group_color(config, name: str, index: int) -> str:
    """The colour of group ``name``: its own, else the palette's for the
    position ``index``."""
    return (saved_group_color(config.groups.get(name))
            or GROUP_PALETTE[index % len(GROUP_PALETTE)])
