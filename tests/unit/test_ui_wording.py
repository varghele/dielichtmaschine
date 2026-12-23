"""One name per thing in the UI strings (code review 2026-12).

The strings come from the English side of the German catalog, which
tests/unit/test_i18n_coverage.py keeps complete.
"""

import os
import re
import xml.etree.ElementTree as ET

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TS_PATH = os.path.join(ROOT, "translations", "lichtmaschine_de.ts")


def _strings():
    """(context, English) of every string the code still uses."""
    out = []
    for context in ET.parse(TS_PATH).getroot().iter("context"):
        name = context.find("name").text
        for message in context.iter("message"):
            if message.find("translation").get("type") != "vanished":
                out.append((name, message.find("source").text or ""))
    assert len(out) > 1500
    return out


def _matching(pattern):
    return [s for s in _strings() if re.search(pattern, s[1])]


#: pattern -> what to write instead
BANNED = {
    # "configured" and "Configure ..." are ordinary words.
    r"(?i)\bconfig(s|uration|\.yaml)?\b": "project",
    # A show is the setlist; the things in it are songs.
    r"(?i)\b(no|selected|imported|existing|predefined|each) shows?\b"
    r"|\bshow(\(s\)| name| structure| files?| trigger| transport)"
    r"|\bshows (to|from)\b": "song",
    r"\b[Cc]olors?\b(?!:)|\bCOLORS?\b": "colour",  # "color:" is style code
    r"(?i)\bcenter|analyz": "centre, analyse",
    r"(?i)visualiser": "visualizer (the program's name)",
    # One label per action.
    r"POP-OUT|\bPop[ -][Oo]ut\b": "POP OUT",
    r"\b[Aa]uto-[Gg]enerat|AUTOGENERATE|\b[Aa]utogen\b":
        "Autogenerate, AUTOGEN on a button",
    r"COPY TO CLIPBOARD": "Copy to clipboard",
    r"^(Refresh|REFRESH|Refresh Devices)$": "Refresh devices",
    r"^(Clear All|Select All|Select None)$": "Select all / Select none",
    # Delete destroys the thing; Remove takes it out of a list or group.
    r"(?i)\bremove (the )?(fixture|universe|group|layer|element|mark|song|part"
    r"|lane|block|effect)\b|^Remove$|to remove it": "Delete",
    # Qt reads a single & in a title as a shortcut marker and hides it.
    r"(?<!&)&(?!&|\w+;)": "and",
}


@pytest.mark.parametrize("pattern", sorted(BANNED))
def test_banned_words(pattern):
    assert _matching(pattern) == [], (
        f'docs/design/GUIDE.md, "Wording": write {BANNED[pattern]!r}')


@pytest.mark.parametrize("wrong, right", [
    ("Save config", "Save project"), ("Colors", "Colours"),
    ("No shows in the project", "No songs in the project"),
    ("Center", "Centre"), ("Open Visualiser", "Open Visualizer"),
    ("POP-OUT", "POP OUT"), ("Auto-Generate", "Autogenerate"),
    ("COPY TO CLIPBOARD", "Copy to clipboard"),
    ("Refresh", "Refresh devices"), ("Select All", "Select all"),
    ("Remove Universe", "Delete Universe"),
    ("Remove from group", None),
    ("Colour & Intensity", "Colour and Intensity"), ("&&", None),
])
def test_a_planted_word_is_found(wrong, right):
    def banned(text):
        return any(re.search(pattern, text) for pattern in BANNED)
    if right is None:   # correct as it is
        assert not banned(wrong)
    else:
        assert banned(wrong) and not banned(right)


def test_messages_name_tabs_that_exist():
    from gui.widgets.topbar import default_sections
    known = {label for section in default_sections()
             for _key, label, _index in section.screens}
    known |= {"SHARE",  # GDTF SHARE, a tab of the fixture browser
              "Updating", "Saving"}  # progress texts: "Updating tabs..."
    wrong = [(context, name) for context, text in _strings()
             for names in re.findall(r"\b([A-Z]\w+(?: and [A-Z]\w+)?)\s+tabs?\b",
                                     text)
             for name in names.split(" and ") if name not in known]
    assert wrong == []
    assert _matching(r"(?i)live controls|visualizer server|aim click") == []


def test_the_hidden_tab_titles_match_the_navigation(qapp):
    from PyQt6.QtWidgets import QMainWindow
    from gui.Ui_MainWindow import Ui_MainWindow
    from gui.widgets.topbar import default_sections
    window = QMainWindow()
    ui = Ui_MainWindow()
    ui.setupUi(window)
    ui.retranslateUi(window)
    for section in default_sections():
        for _key, label, index in section.screens:
            assert ui.tabWidget.tabText(index) == label
    window.deleteLater()


def _german():
    """(context, German) of every string the code still uses. The About text
    is the author's own."""
    return [(context.find("name").text,
             message.find("translation").text or "")
            for context in ET.parse(TS_PATH).getroot().iter("context")
            for message in context.iter("message")
            if message.find("translation").get("type") != "vanished"
            and context.find("name").text != "AboutDialog"]


#: pattern -> what to write instead. Lighting jargon stays English.
BANNED_GERMAN = {
    r"(?i)scheinwerfer": "Fixture",
    r"(?i)blitz": "Flash",
    r"(?i)traverse": "Truss",
    r"(?i)strahl(?!er)": "Beam",
    r"\bSchl[aä]ge?\b": "Beat",
    r"(?i)freigeben|freigabe": "Release",
    r"\b(Gieren|Neigen)\b": "Yaw, Pitch, Roll",
    r"(?i)\bSTOPP\b": "Stop",
    r"(?i)geschwindigkeit": "Speed",
    r"DMX-Ausgabe": "DMX-Output",
    r"\b(Marken?|MARKEN?)\b|(?i:markierung)": "Marker, as on a grandMA",
    r"(?i)intensitäts-fx": "Dimmer-FX",
    r"(?i)\bebenen? (zuweisen|hinzufügen|löschen|umbenennen)"
    r"|aktive[nr]? ebene|bühnenebene": "Layer (Ebene is a movement plane)",
    r"(?i)auto-generier": "Autogen",
    r"Umschalt-|Umschalt halten": "Shift",
    r"\b(Bühnen|Live|Auto)-Tab\b": "Tab Bühne, Tab Live, Tab Auto",
    r"[„“]": 'straight quotes, "..."',
}


@pytest.mark.parametrize("pattern", sorted(BANNED_GERMAN))
def test_german_keeps_the_jargon(pattern):
    wrong = [s for s in _german() if re.search(pattern, s[1])]
    assert wrong == [], (
        f'docs/design/GUIDE.md, "German": write {BANNED_GERMAN[pattern]!r}')
