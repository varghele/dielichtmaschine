"""The rules of the UI guide (docs/design/GUIDE.md) that can be read from
the source, in the style of tests/unit/test_theme_lint.py.

- ``role``: every role that is set, or named in a local style rule, has a
  rule in the theme template. A typo gives a plain button and no error.
- ``radius``: corners are square.
- ``glyph``: no emoji, and only the text glyphs the guide lists.
- ``table``: every table goes through ``apply_modern_table_style``.
- ``default``: every dialog says which button Enter presses.
- ``spacing``: gaps, margins and button heights come from the scales in
  gui/ui_metrics.py.

Where the code is not there yet, the place is in ``ALLOWED``: by file and
scope, with the exact number of places, so the list can only shrink. Do
not add to it for new code.

The guide's other rules are checked where the widgets are:
test_ui_wording.py (words, single &), test_dialog_default_buttons.py
(button rows), tests/visual/test_button_states.py (disabled looks) and
tests/visual/test_720p_layout.py (clipped buttons, local style rules).
"""

import ast
import functools
import re
import unicodedata

import pytest

from gui.theme_tokens import template_path
from gui.ui_metrics import FIXED_BTN_HEIGHTS, SPACING
from tests.unit.test_theme_lint import (_parse, _rel, _scopes, _strings,
                                        _ui_sources)

with open(template_path(), encoding="utf-8") as _f:
    TEMPLATE = _f.read()

ROLE_RULE = re.compile(r"""\[role=["']?([\w-]+)["']?\]""")
ROLES = set(ROLE_RULE.findall(TEMPLATE))

#: rule -> (section of the guide, what to do)
ADVICE = {
    "role": ("Buttons", "take a role of the theme template, or add its rule "
                        "to resources/themes/theme.qss.template first"),
    "radius": ("Colour", "corners are square: drop the border-radius"),
    "glyph": ("Icons", "use a line icon (gui/icons.py) or one of the text "
                       "glyphs the guide lists"),
    "table": ("Tables, empty places, hints",
              "call apply_modern_table_style(table)"),
    "default": ("Dialogs", "take the buttons from gui/dialog_buttons.py, or "
                           "setDefault(True) on the button Enter presses"),
    "spacing": ("Sizes", "take a value of SPACING or FIXED_BTN_HEIGHTS in "
                         "gui/ui_metrics.py"),
}


# -- the rules: each yields (line, scope, what) ---------------------------

def _name(func) -> str:
    return func.attr if isinstance(func, ast.Attribute) \
        else getattr(func, "id", "")


def _calls(tree):
    return (n for n in ast.walk(tree) if isinstance(n, ast.Call))


def _assigned(tree):
    """(target, value) of every assignment, annotated or not."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            yield from ((target, node.value) for target in node.targets)
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            yield node.target, node.value


def _key(scopes, node):
    """What a name in source text means here: an attribute of ``self``
    belongs to its class, any other name to its function."""
    name, scope = ast.unparse(node), scopes[id(node)]
    return (scope.split(".")[0] if name.startswith("self.") else scope), name


def _passed_in(tree, scopes, name):
    """What the calls in this file pass for the parameter ``name`` of the
    function around it, and its default."""
    for func in ast.walk(tree):
        if (not isinstance(func, (ast.FunctionDef, ast.AsyncFunctionDef))
                or scopes[id(func)] != scopes[id(name)]):
            continue
        params = [arg.arg for arg in func.args.args]
        if name.id not in params:
            continue
        index = params.index(name.id)
        defaults = [None] * (len(params) - len(func.args.defaults)) \
            + func.args.defaults
        yield from defaults[index:index + 1]
        for call in _calls(tree):
            if _name(call.func) != func.name:
                continue
            at = index - (params[0] == "self")
            yield from call.args[at:at + 1]
            yield from (k.value for k in call.keywords if k.arg == name.id)


def role(tree, scopes):
    for call in _calls(tree):
        if (_name(call.func) == "setProperty" and len(call.args) == 2
                and isinstance(call.args[0], ast.Constant)
                and call.args[0].value == "role"):
            values = [call.args[1]]
            if isinstance(call.args[1], ast.Name):
                name = call.args[1]
                values += [value for target, value in _assigned(tree)
                           if _key(scopes, target) == _key(scopes, name)]
                values += _passed_in(tree, scopes, name)
            # Both arms of "a if x else b", but not the condition.
            while values:
                value = values.pop()
                if isinstance(value, ast.IfExp):
                    values += [value.body, value.orelse]
                elif isinstance(value, ast.Constant) and value.value \
                        and value.value not in ROLES:
                    yield call.lineno, scopes[id(call)], value.value
    for node, line, text in _strings(tree):
        for name in ROLE_RULE.findall(text):
            if name not in ROLES:
                yield line, scopes[id(node)], name


RADIUS = re.compile(r"border(?:-\w+)*-radius\s*:\s*([^;}]*)")


def radius(tree, scopes):
    for node, line, text in _strings(tree):
        for value in RADIUS.findall(text):
            if re.search(r"[1-9X]", value):  # X: a hole of an f-string
                yield line, scopes[id(node)], f"border-radius: {value}"


#: Add, delete, menu, leads to, done; the separator · is punctuation.
GLYPHS = set("+-×↓→✓")


def glyph(tree, scopes):
    for node, line, text in _strings(tree):
        for char in text:
            if (ord(char) > 0x2000 and char not in GLYPHS
                    and unicodedata.category(char) in ("So", "Sm", "Sk")):
                yield line, scopes[id(node)], char


def table(tree, scopes):
    """Also a subclass: RowOutlineTableWidget is a table like the others."""
    styled = {_key(scopes, call.args[0]) for call in _calls(tree)
              if _name(call.func) == "apply_modern_table_style" and call.args}
    names = {id(value): target for target, value in _assigned(tree)}
    for call in _calls(tree):
        if _name(call.func).endswith(("TableWidget", "TableView")):
            target = names.get(id(call))
            if target is None or _key(scopes, target) not in styled:
                yield (call.lineno, scopes[id(call)],
                       ast.unparse(target) if target else "a table")


def _defines_enter(node) -> bool:
    for call in _calls(node):
        name = _name(call.func)
        if name in ("dialog_buttons", "close_button") or (
                name == "setDefault" and call.args
                and isinstance(call.args[0], ast.Constant)
                and call.args[0].value is True):
            return True
    return False


def default(tree, scopes):
    """A dialog class, or a function that builds a QDialog in place."""
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef):
            if not any(ast.unparse(base).split(".")[-1] == "QDialog"
                       for base in node.bases):
                continue
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if not any(_name(call.func) == "QDialog" for call in _calls(node)):
                continue
        else:
            continue
        has_buttons = any(_name(call.func).endswith("Button")
                          for call in _calls(node))
        if has_buttons and not _defines_enter(node):
            yield node.lineno, scopes[id(node)], "no default button"


BUTTONS = ("QPushButton", "QToolButton")
SPACING_CALLS = ("setSpacing", "addSpacing", "setContentsMargins",
                 "setHorizontalSpacing", "setVerticalSpacing")


def spacing(tree, scopes):
    buttons = {_key(scopes, target) for target, value in _assigned(tree)
               if isinstance(value, ast.Call)
               and _name(value.func) in BUTTONS}
    button_classes = {
        node.name for node in ast.walk(tree) if isinstance(node, ast.ClassDef)
        and any(ast.unparse(b).split(".")[-1] in BUTTONS for b in node.bases)}
    for call in _calls(tree):
        name = _name(call.func)
        scope = scopes[id(call)]
        if name in SPACING_CALLS:
            values, allowed = call.args, SPACING
        elif name in ("setFixedHeight", "setFixedSize") and call.args:
            owner = ast.unparse(call.func.value)
            if _key(scopes, call.func.value) not in buttons and not (
                    owner == "self" and scope.split(".")[0] in button_classes):
                continue
            values, allowed = call.args[-1:], FIXED_BTN_HEIGHTS
        else:
            continue
        for value in values:
            try:
                number = ast.literal_eval(value)
            except ValueError:
                continue  # a named size, or computed
            if number not in allowed:
                yield call.lineno, scope, f"{name}({number})"


RULES = {rule.__name__: rule
         for rule in (role, radius, glyph, table, default, spacing)}

#: {rule: {file: {(scope, what): number of places}}}
ALLOWED = {
    # The mark for a round fixture symbol in the legend of the plan.
    "radius": {
        "gui/tabs/stage_tab.py": {
            ("StageTab._build_legend", "border-radius: 6px"): 1,
        },
    },
    # Emoji of the riff library, arrows and state marks; the stage plot is a
    # printed page.
    "glyph": {
        "gui/dialogs/morph_patchbay.py": {
            ("FILTER_MARK", "◐"): 1,
        },
        "gui/stage_plot.py": {
            ("StagePlotRenderer._draw_stage", "▼"): 2,
            ("StagePlotRenderer._draw_title_block", "≈"): 1,
        },
        "gui/tabs/auto_tab.py": {
            ("AutoTab.__init__", "▸"): 2,
        },
        "gui/tabs/live_tab.py": {
            ("LiveTab._refresh_output_status", "○"): 1,
            ("LiveTab._refresh_output_status", "●"): 1,
        },
        "gui/widgets/auto/riff_palette.py": {
            ("GroupRiffConstraintPanel._build_group_row", "▶"): 1,
            ("GroupRiffConstraintPanel.update_active_riffs", "▶"): 2,
        },
        "timeline_ui/light_block_widget.py": {
            ("dimmer_effect_caps", "↑"): 1,
        },
        "timeline_ui/riff_browser_widget.py": {
            ("CollapsedRiffBar._setup_ui", "◀"): 1,
            ("RiffBrowserPanel._on_search_changed", "↔"): 1,
            ("RiffBrowserPanel._on_search_changed", "⚡"): 1,
            ("RiffBrowserPanel._on_search_changed", "⭐"): 1,
            ("RiffBrowserPanel._on_search_changed", "💥"): 1,
            ("RiffBrowserPanel._on_search_changed", "📁"): 1,
            ("RiffBrowserPanel._on_search_changed", "📈"): 1,
            ("RiffBrowserPanel._on_search_changed", "🔄"): 1,
            ("RiffBrowserPanel._populate_tree", "↔"): 1,
            ("RiffBrowserPanel._populate_tree", "⚡"): 1,
            ("RiffBrowserPanel._populate_tree", "⭐"): 1,
            ("RiffBrowserPanel._populate_tree", "💥"): 1,
            ("RiffBrowserPanel._populate_tree", "📁"): 1,
            ("RiffBrowserPanel._populate_tree", "📈"): 1,
            ("RiffBrowserPanel._populate_tree", "🔄"): 1,
            ("RiffBrowserPanel._setup_ui", "↻"): 1,
            ("RiffBrowserPanel._setup_ui", "▶"): 1,
        },
    },
    # Plain Qt tables.
    "table": {
        "gui/dialogs/csv_import_wizard.py": {
            ("CsvImportWizard._build_file_page", "self.raw_table"): 1,
            ("CsvImportWizard._build_mapping_page", "self.mapped_table"): 1,
            ("CsvImportWizard._build_preview_page", "self.resolved_table"): 1,
        },
        "gui/dialogs/gdtf_share_pane.py": {
            ("GDTFSharePane.__init__", "self.table"): 1,
        },
        "gui/dialogs/movement_migration_dialog.py": {
            ("MovementMigrationDialog.__init__", "self.report_table"): 1,
        },
        "gui/tabs/auto_tab.py": {
            ("AutoTab._build_setup_area", "self._universe_table"): 1,
        },
    },
    # 1 is mostly the room for a hairline border.
    "spacing": {
        "gui/Ui_MainWindow.py": {
            ("Ui_MainWindow.setupUi", "setFixedSize(14)"): 1,
        },
        "gui/dialogs/about_dialog.py": {
            ("AboutDialog.__init__", "setContentsMargins(28)"): 2,
        },
        "gui/dialogs/autogen_dialog.py": {
            ("AutogenDialog._build_header", "setContentsMargins(18)"): 2,
            ("AutogenDialog._build_palette_block", "setSpacing(5)"): 1,
            ("AutogenDialog._build_params_grid",
             "setHorizontalSpacing(18)"): 1,
            ("AutogenDialog._section_caption", "setContentsMargins(7)"): 2,
        },
        "gui/dialogs/morph_patchbay.py": {
            ("MorphPatchbay._build_source_row", "setContentsMargins(30)"): 1,
            ("MorphPatchbay._build_source_row", "setFixedSize(22)"): 1,
        },
        "gui/dialogs/workspace_options_dialog.py": {
            ("WorkspaceOptionsDialog._setup_ui", "setContentsMargins(5)"): 2,
        },
        "gui/progress_manager.py": {
            ("StatusBarProgress.__init__", "setSpacing(5)"): 1,
        },
        "gui/tabs/auto_tab.py": {
            ("AutoTab._build_center_panel", "setSpacing(28)"): 1,
            ("AutoTab._build_center_panel", "setSpacing(32)"): 1,
            ("AutoTab._build_center_panel", "setSpacing(5)"): 1,
            ("AutoTab._build_input_row", "setSpacing(5)"): 2,
            ("_EngineLogView.__init__", "setSpacing(3)"): 1,
            ("_GroupRow.__init__", "setContentsMargins(13)"): 1,
        },
        "gui/tabs/fixtures_tab.py": {
            ("FixturesTab._add_fixtures_from_qxf",
             "setContentsMargins(15)"): 2,
            ("FixturesTab._make_group_row", "setContentsMargins(13)"): 1,
            ("FixturesTab._make_group_row", "setSpacing(3)"): 1,
        },
        "gui/tabs/live_tab.py": {
            ("LiveTab._build_pools", "setSpacing(1)"): 1,
            ("LiveTab._row_text", "setSpacing(1)"): 1,
            ("_LibraryCell.__init__", "setSpacing(3)"): 1,
            ("_PlaceholderCell.__init__", "setSpacing(1)"): 1,
            ("_SelectTile.__init__", "setSpacing(1)"): 1,
        },
        "gui/tabs/shows_tab.py": {
            ("ShowsTab._create_block_inspector", "setSpacing(3)"): 1,
            ("ShowsTab._create_block_inspector", "setSpacing(5)"): 1,
            ("ShowsTab._stat_tile", "setContentsMargins(5)"): 2,
            ("ShowsTab._stat_tile", "setSpacing(1)"): 1,
        },
        "gui/tabs/stage_tab.py": {
            ("StageTab._element_grid", "setSpacing(1)"): 1,
            ("StageTab._make_group_row", "setContentsMargins(13)"): 1,
            ("StageTab._stat_tile", "setContentsMargins(7)"): 2,
            ("StageTab._stat_tile", "setContentsMargins(9)"): 2,
        },
        "gui/tabs/structure_tab.py": {
            ("PartCard.__init__", "setSpacing(5)"): 1,
            ("SetlistSongCard.__init__", "setSpacing(3)"): 1,
            ("StructureTab._build_setlist_rail", "setContentsMargins(1)"): 4,
            ("StructureTab._build_setlist_rail", "setFixedHeight(32)"): 1,
            ("StructureTab._segment_host", "setContentsMargins(1)"): 4,
            ("StructureTab.setup_ui", "setContentsMargins(1)"): 4,
            ("StructureTab.setup_ui", "setContentsMargins(28)"): 4,
            ("StructureTab.setup_ui", "setSpacing(28)"): 1,
        },
        "gui/widgets/home_screen.py": {
            ("HomeScreen.__init__", "addSpacing(80)"): 1,
            ("HomeScreen.__init__", "setSpacing(-1)"): 1,
            ("HomeScreen.__init__", "setSpacing(18)"): 1,
            ("RecentRow.__init__", "setContentsMargins(9)"): 2,
        },
        "timeline_ui/audio_lane_widget.py": {
            ("AudioLaneWidget._create_compact_controls_widget",
             "setContentsMargins(3)"): 2,
            ("AudioLaneWidget.create_controls_widget", "setFixedSize(25)"): 1,
        },
        "timeline_ui/colour_block_dialog.py": {
            ("ColorPresetButton.__init__", "setFixedHeight(35)"): 1,
            ("ColourBlockDialog.setup_ui", "setSpacing(5)"): 1,
        },
        "timeline_ui/light_lane_widget.py": {
            ("LightLaneWidget.create_controls_widget", "setSpacing(3)"): 1,
        },
        "visualizer/main.py": {
            ("VisualizerWindow._build_header._chip", "setFixedHeight(22)"): 1,
        },
    },
}


@functools.lru_cache(maxsize=None)
def _sources():
    return [(_rel(path), tree, _scopes(tree))
            for path in _ui_sources() for tree in [_parse(path)]]


def found(rule):
    """{(file, scope, what): [lines]}"""
    places = {}
    for rel, tree, scopes in _sources():
        for line, scope, what in RULES[rule](tree, scopes):
            places.setdefault((rel, scope, what), []).append(line)
    return places


@pytest.mark.parametrize("rule", RULES)
def test_the_code_follows_the_guide(rule):
    offenders = [
        f"{rel}:{','.join(map(str, lines))}: {what} in {scope}"
        for (rel, scope, what), lines in sorted(found(rule).items())
        if len(lines) > ALLOWED.get(rule, {}).get(rel, {}).get(
            (scope, what), 0)]
    section, advice = ADVICE[rule]
    assert not offenders, (
        f'docs/design/GUIDE.md, "{section}": {advice}.\n  '
        + "\n  ".join(offenders))


@pytest.mark.parametrize("rule", RULES)
def test_the_allowlist_only_shrinks(rule):
    places = found(rule)
    stale = [f"{rel}: {what} in {scope}: {count} allowed, {left} found"
             for rel, allowed in ALLOWED.get(rule, {}).items()
             for (scope, what), count in allowed.items()
             for left in [len(places.get((rel, scope, what), []))]
             if left < count]
    assert not stale, ("fixed, so lower or drop it in ALLOWED:\n  "
                       + "\n  ".join(stale))


METHOD = "class C:\n    def f(self):\n        "
DIALOG = "class D(QtWidgets.QDialog):\n    def __init__(self):\n        "


@pytest.mark.parametrize("rule, code, expected", [
    ("role", 'b.setProperty("role", "cta-acent")', ["cta-acent"]),
    ("role", 'b.setProperty("role", "primry" if x == "no" else "segment")',
     ["primry"]),
    ("role", "def chip(self, text, role, tip=''):\n"
             "    b.setProperty('role', role)\n"
             "self.chip('A', 'segmnt')\nself.chip('B', role='segment')",
     ["segmnt"]),
    ("role", "def chip(text, role='segmnt'):\n"
             "    b.setProperty('role', role)", ["segmnt"]),
    ("role", "def f(x):\n    r = 'segmnt' if x else 'segment'\n"
             "    b.setProperty('role', r)", ["segmnt"]),
    ("role", """w.setStyleSheet('QLabel[role="hint"] { padding: 2px; }')""",
     ["hint"]),
    ("role", 'b.setProperty("role", "cta-accent"); '
             'b.setProperty("state", "nonsense")', []),
    ("radius", 'w.setStyleSheet("border-radius: 4px;")',
     ["border-radius: 4px"]),
    ("radius", 'w.setStyleSheet(f"border-top-left-radius: {r}px;")',
     ["border-radius: Xpx"]),
    ("radius", 'w.setStyleSheet("border-radius: 0px; padding: 3px;")', []),
    ("glyph", 'QPushButton("\\U0001F4C1 Open")', ["\U0001F4C1"]),
    ("glyph", 'QPushButton("\\u25B6")', ["\u25b6"]),
    ("glyph", 'QPushButton("+ Song \\u00b7 1/4 \\u2193 \\u00d7 20 \\u00b0")', []),
    ("table", "self.t = QTableWidget(0, 2)", ["self.t"]),
    ("table", METHOD + "self.t = QTableWidget(); self.u = QTableWidget(); "
              "apply_modern_table_style(self.t)", ["self.u"]),
    ("table", "self.t: QTableWidget = RowOutlineTableWidget()", ["self.t"]),
    ("table", METHOD + "self.t: QTableWidget = QTableWidget(); "
              "apply_modern_table_style(self.t)", []),
    ("table", "def f():\n    t = QTableWidget()\n"
              "    apply_modern_table_style(t)\n"
              "def g():\n    t = QTableWidget()", ["t"]),
    ("default", DIALOG + "b = QPushButton()", ["no default button"]),
    ("default", DIALOG + "b = QPushButton(); b.setDefault(False)",
     ["no default button"]),
    ("default", DIALOG + "b = QPushButton(); b.setDefault(True)", []),
    ("default", DIALOG + "row.addWidget(dialog_buttons(self))", []),
    ("default", DIALOG + "self.bar = QProgressBar()", []),
    ("default", "def f(self):\n    d = QDialog(self)\n    QPushButton(d)",
     ["no default button"]),
    ("spacing", "row.setSpacing(7)", ["setSpacing(7)"]),
    ("spacing", "row.setContentsMargins(8, 9, 8, 0)",
     ["setContentsMargins(9)"]),
    ("spacing", "row.setSpacing(8); row.setContentsMargins(*margins)", []),
    ("spacing", METHOD + "self.b = QPushButton(); self.b.setFixedHeight(25)",
     ["setFixedHeight(25)"]),
    ("spacing", "b = QPushButton()\nb.setFixedSize(26, 24)\n"
                "bar.setFixedHeight(25)", []),
    ("spacing", METHOD + "self.b: QPushButton = QPushButton(); "
                "self.b.setFixedHeight(25)", ["setFixedHeight(25)"]),
    ("spacing", "def f():\n    b = QPushButton()\n"
                "def g():\n    b = QLabel()\n    b.setFixedHeight(25)", []),
    ("spacing", "class B(QPushButton):\n    def f(self):\n"
                "        self.setFixedHeight(35)", ["setFixedHeight(35)"]),
])
def test_a_planted_violation_is_found(rule, code, expected):
    tree = ast.parse(code)
    assert [what for _, _, what in RULES[rule](tree, _scopes(tree))] \
        == expected


#: Questions whose Yes loses nothing: recover a backup, add songs, start a
#: server, write a checklist anew. All others default to No.
HARMLESS_YES = {"Recover unsaved changes", "Legacy CSV Songs Found",
                "Start TCP Server?", "Venue Pre-Flight"}


def test_every_question_names_its_default():
    """Without a default Qt takes Yes: one Enter too many deleted a song
    (user decision 2026-12-23)."""
    import os
    from utils.paths import get_project_root
    root, seen, wrong = get_project_root(), 0, []
    for package in ("gui", "timeline_ui", "visualizer"):
        for folder, _dirs, files in os.walk(os.path.join(root, package)):
            for name in files:
                if not name.endswith(".py"):
                    continue
                with open(os.path.join(folder, name), encoding="utf-8") as f:
                    tree = ast.parse(f.read())
                for node in ast.walk(tree):
                    if not (isinstance(node, ast.Call)
                            and isinstance(node.func, ast.Attribute)
                            and node.func.attr == "question"
                            and "QMessageBox" in ast.unparse(node.func)):
                        continue
                    seen += 1
                    title = next(
                        (n.value for n in reversed(list(ast.walk(
                            node.args[1]))) if isinstance(n, ast.Constant)
                         and isinstance(n.value, str)), "")
                    default = ast.unparse(node.args[4]) \
                        if len(node.args) > 4 else "none"
                    want = "Yes" if title in HARMLESS_YES else "No"
                    if not default.endswith("." + want):
                        wrong.append(f"{name}:{node.lineno} {title!r}: "
                                     f"{default}, not {want}")
    assert seen >= 10
    assert not wrong, "\n".join(wrong)
