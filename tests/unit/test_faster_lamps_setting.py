"""Settings > "Faster 3D view (trial)": kept, and drawn with at once
(visualizer/lamp_drawing.py; the pictures: tests/visual)."""
from types import SimpleNamespace

from PyQt6.QtWidgets import QMainWindow


def test_the_action_is_in_the_settings_menu(qapp):
    from gui.Ui_MainWindow import Ui_MainWindow
    window = QMainWindow()
    try:
        ui = Ui_MainWindow()
        ui.setupUi(window)
        assert ui.actionFasterLamps in ui.menuSettings.actions()
        assert ui.actionFasterLamps.isCheckable()
        assert not ui.actionFasterLamps.isChecked()
    finally:
        window.deleteLater()


def test_the_choice_is_kept_and_every_view_is_drawn_again(qapp, monkeypatch):
    from gui.gui import MainWindow
    from utils.app_settings import app_settings
    from visualizer import lamp_drawing
    monkeypatch.delenv("LAMP_DRAWING", raising=False)
    drawn, said = [], []
    fake = SimpleNamespace(
        statusBar=lambda: SimpleNamespace(
            showMessage=lambda text, _ms: said.append(text)),
        **{tab: SimpleNamespace(embedded_visualizer=SimpleNamespace(
            rebuild_lamps=lambda tab=tab: drawn.append(
                (tab, lamp_drawing.together()))))
           for tab in ("stage_tab", "shows_tab", "auto_tab")})
    try:
        for on in (True, False):
            drawn.clear()
            MainWindow._on_toggle_faster_lamps(fake, on)
            assert drawn == [("stage_tab", on), ("shows_tab", on),
                             ("auto_tab", on)]
        assert len(said) == 2
    finally:
        app_settings().remove(lamp_drawing.SETTING)
