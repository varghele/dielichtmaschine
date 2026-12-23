"""i18n scaffolding: catalog integrity and the translator loader."""

import os
import xml.etree.ElementTree as ET

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from utils.translations import catalog_path, install_translator, translations_dir


class TestGermanCatalog:
    def _root(self):
        path = os.path.join(translations_dir(), "lichtmaschine_de.ts")
        assert os.path.isfile(path)
        return ET.parse(path).getroot()

    def test_parses_with_shell_context(self):
        root = self._root()
        contexts = [c.findtext("name") for c in root.findall("context")]
        assert "Shell" in contexts

    def test_covers_the_shell_vocabulary(self):
        root = self._root()
        shell = next(c for c in root.findall("context")
                     if c.findtext("name") == "Shell")
        sources = {m.findtext("source") for m in shell.findall("message")}
        expected = {"Setup", "Show", "Auto", "Universes", "Fixtures",
                    "Stage", "Structure", "Timeline", "Ready", "Menu"}
        missing = expected - sources
        assert not missing, f"catalog lacks shell strings: {sorted(missing)}"

    def test_every_message_has_a_translation(self):
        root = self._root()
        for message in root.iter("message"):
            source = message.findtext("source")
            translation = message.find("translation")
            assert translation is not None and (translation.text or ""), source


class TestInstallTranslator:
    @pytest.fixture
    def ini_settings(self, tmp_path, monkeypatch):
        from PyQt6.QtCore import QSettings
        from utils import app_settings as mod
        monkeypatch.setattr(mod, "_settings_format",
                            QSettings.Format.IniFormat)
        QSettings.setPath(QSettings.Format.IniFormat,
                          QSettings.Scope.UserScope, str(tmp_path))
        yield

    def test_unset_language_installs_nothing(self, qapp, ini_settings):
        assert install_translator(qapp) is False

    def test_english_installs_nothing(self, qapp, ini_settings):
        from utils.app_settings import app_settings
        app_settings().setValue("ui/language", "en")
        assert install_translator(qapp) is False

    def test_missing_catalog_degrades_gracefully(self, qapp, ini_settings):
        from utils.app_settings import app_settings
        app_settings().setValue("ui/language", "xx")
        assert install_translator(qapp) is False
        assert not os.path.exists(catalog_path("xx"))

    def test_the_standard_buttons_of_qt_follow(self, qapp, ini_settings,
                                               tmp_path, monkeypatch):
        """Yes, No and Save in a question stayed English in the German app:
        Qt's texts are not in our catalog."""
        import shutil

        from PyQt6.QtCore import QLibraryInfo, QTranslator
        from PyQt6.QtWidgets import QMessageBox

        from utils import translations as mod
        from utils.app_settings import app_settings
        # Any valid catalog without these words stands in for ours, whose
        # compiled form is a build product.
        ours = tmp_path / "lichtmaschine_de.qm"
        shutil.copy(os.path.join(QLibraryInfo.path(
            QLibraryInfo.LibraryPath.TranslationsPath), "qt_help_de.qm"), ours)
        monkeypatch.setattr(mod, "catalog_path", lambda language: str(ours))
        app_settings().setValue("ui/language", "de")
        assert install_translator(qapp) is True
        button = QMessageBox.StandardButton
        box = QMessageBox(QMessageBox.Icon.Question, "", "",
                          button.Yes | button.No | button.Save
                          | button.Cancel)
        try:
            texts = [box.button(b).text().replace("&", "")
                     for b in (button.Yes, button.No, button.Save,
                               button.Cancel)]
            assert texts == ["Ja", "Nein", "Speichern", "Abbrechen"]
        finally:
            box.deleteLater()
            for translator in qapp.findChildren(QTranslator):
                qapp.removeTranslator(translator)
                translator.deleteLater()


def test_the_packaged_app_gets_the_catalogs():
    """Runs the PyInstaller spec with the build steps stubbed out."""
    from utils.paths import get_project_root
    datas = []

    class _Step:
        pure = scripts = binaries = datas = ()

        def __init__(self, *args, **kwargs):
            datas.extend(kwargs.get("datas", ()))
    root = get_project_root()
    with open(os.path.join(root, "lichtmaschine.spec"),
              encoding="utf-8") as f:
        code = compile(f.read(), "lichtmaschine.spec", "exec")
    exec(code, {"SPECPATH": root, "Analysis": _Step, "PYZ": _Step,
                "EXE": _Step, "COLLECT": _Step})
    qt = [source for source, target in datas
          if target == "PyQt6/Qt6/translations"]
    assert [os.path.basename(path) for path in qt] == ["qtbase_de.qm"]
    assert all(os.path.isfile(path) for path in qt)
    # Our own ones ship when they have been compiled.
    compiled = [name for name in os.listdir(translations_dir())
                if name.endswith(".qm")]
    assert sorted(os.path.basename(source) for source, target in datas
                  if target == "translations") == sorted(compiled)
