"""UI translation loading (i18n scaffolding, shell pass S3).

English is the source language and the default. A different language
is opted into via the ``ui/language`` setting (e.g. ``de``); the
corresponding compiled catalog ``translations/lichtmaschine_<lang>.qm``
is then installed on the QApplication. The editable catalogs are the
``.ts`` files next to it (source of truth, committed); compile them
with Qt Linguist's lrelease - see scripts/update_translations.py.
Qt's own texts (Save, Yes, No, the file and colour dialogs) come from the
catalog that PyQt6 ships, ``qtbase_<lang>.qm``; it goes in with ours.

The value is picked in View > Language and read once, at the start of the
app and of the standalone 3D viewer.
"""

import glob
import logging
import os

from PyQt6.QtCore import QLibraryInfo, QTranslator

from utils.paths import get_project_root

logger = logging.getLogger(__name__)

CATALOG_PREFIX = "lichtmaschine_"

#: The languages' own names, for the picker.
LANGUAGE_NAMES = {"en": "English", "de": "Deutsch"}


def translations_dir() -> str:
    return os.path.join(get_project_root(), "translations")


def catalog_path(language: str) -> str:
    return os.path.join(translations_dir(), f"{CATALOG_PREFIX}{language}.qm")


def available_languages() -> dict:
    """{code: own name} of English and every compiled catalog."""
    codes = ["en"] + sorted(
        os.path.basename(path)[len(CATALOG_PREFIX):-len(".qm")]
        for path in glob.glob(catalog_path("*")))
    return {code: LANGUAGE_NAMES.get(code, code) for code in codes}


def chosen_language() -> str:
    """The language the app starts in; English without a catalog for the
    one that is set."""
    from utils.app_settings import app_settings
    language = app_settings().value("ui/language", type=str)
    return language if language in available_languages() else "en"


def install_qt_translator(app, language: str) -> bool:
    """Install Qt's own catalog, for the texts Qt itself puts on buttons."""
    translator = QTranslator(app)
    folder = QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)
    if not translator.load(f"qtbase_{language}", folder):
        logger.warning(f"i18n: Qt has no catalog for '{language}' in {folder}")
        return False
    return app.installTranslator(translator)


def install_translator(app) -> bool:
    """Install the user's chosen UI language on the application.

    Returns True when a translator was installed. English (or an unset
    setting, or a missing/uncompiled catalog) leaves the app untouched
    and returns False - the UI then shows the English source strings.
    """
    from utils.app_settings import app_settings

    language = app_settings().value("ui/language", type=str)
    if not language or language == "en":
        return False

    path = catalog_path(language)
    translator = QTranslator(app)
    if not translator.load(path):
        logger.warning(f"i18n: no compiled catalog for '{language}' at {path}; "
              f"falling back to English")
        return False
    # Ours last: the one installed last is asked first.
    install_qt_translator(app, language)
    app.installTranslator(translator)
    return True
