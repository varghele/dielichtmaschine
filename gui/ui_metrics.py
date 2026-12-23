"""Shared sizes of the interface: spacing, control and strip heights,
text sizes (docs/design/GUIDE.md, "Sizes").

The scales are the values the app already uses most, not a new grid.
Writing a value of a scale as a plain number is fine
(``layout.setSpacing(8)``); a size with a name below is imported, so it
has one place to change. Heights that come from the theme (a normal
button, a chip, a segment) live in ``theme.qss.template``: QSS
``min-height`` beats ``setMinimumHeight`` (docs/qt-gotchas.md #8), so
never set those in code.
"""

#: Gaps and margins in px. 8, 6 and 4 separate controls, 14 and 16 are the
#: side margins of panels and strips.
SPACING = (0, 2, 4, 6, 8, 10, 12, 14, 16, 20, 24)

# -- controls ---------------------------------------------------------------
#: Least width of a button that holds one glyph or icon: the theme's
#: 14 px side padding clips the glyph below this.
TOOLBAR_BTN_WIDTH = 40
#: TAP: hit in time with the music, so it takes a target nobody has to aim
#: at. The theme rule QPushButton[density="performance"] sets the size.
PERFORMANCE_BTN_MIN = (64, 36)
#: The big buttons of the Auto tab (FILL NOW, START ENGINE).
HERO_BTN_HEIGHT = 66
#: Heights a button gets in code (setFixedHeight / setFixedSize), smallest
#: first: compact audio header, lane chips, icon chips, mode chips, dialog
#: header action, hero.
FIXED_BTN_HEIGHTS = (18, 20, 24, 28, 30, 44, HERO_BTN_HEIGHT)

# -- strips and tables ------------------------------------------------------
TOPBAR_HEIGHT = 48
SUBNAV_HEIGHT = 30
#: The strip above a tab's content that holds its main buttons.
ACTION_STRIP_HEIGHT = 38
#: The caption row of the 3D preview pane.
PANE_HEADER_HEIGHT = 30
#: The footer line of a tab and of the window.
STATUS_STRIP_HEIGHT = 26
TABLE_ROW_HEIGHT = 32
TABLE_HEADER_HEIGHT = 36

# -- text, in points --------------------------------------------------------
#: Mono caps: hints under a control, second lines.
TEXT_MICRO_SMALL = 7
#: Mono caps: captions, chips, status lines. The default of the small text.
TEXT_MICRO = 8
#: Mono numbers and values.
TEXT_READOUT = 9
#: Condensed caps: buttons in an action strip, the subnav.
TEXT_ACTION = 11
#: Condensed caps: titles of panels and lanes, the section tabs.
TEXT_TITLE = 13
#: Condensed caps: the default headline.
TEXT_HEADLINE = 15
