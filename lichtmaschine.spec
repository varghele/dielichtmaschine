# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for Die Lichtmaschine (bundled with Visualizer).

Project files use the native .lms extension (plain YAML on disk; see
utils/app_identity.PROJECT_EXT). The built executable already accepts a
project path as its first argument (main.py -> open_project_on_launch),
so a .lms double-click opens the project once the OS association points
at Lichtmaschine.exe. Registering that association is an installer's job
(HKCR\.lms + a ProgId whose shell/open/command runs `Lichtmaschine.exe
"%1"`); this project ships a raw PyInstaller folder / zip with no
installer yet, so association is set up manually until one exists.
"""

import glob
import os

from PyQt6.QtCore import QLibraryInfo

project_root = os.path.abspath(SPECPATH)

# The compiled catalogs of the interface, as far as they were built on
# this machine (scripts/update_translations.py), and for each language Qt's
# own one, which has the texts of the standard buttons.
translations = [
    (path, 'translations')
    for path in glob.glob(os.path.join(project_root, 'translations', '*.qm'))]
_qt_translations = QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)
for _ts in glob.glob(os.path.join(project_root, 'translations', '*.ts')):
    _language = os.path.splitext(os.path.basename(_ts))[0].split('_', 1)[1]
    translations.append((os.path.join(_qt_translations,
                                      f'qtbase_{_language}.qm'),
                         'PyQt6/Qt6/translations'))

a = Analysis(
    ['main.py'],
    pathex=[project_root],
    binaries=[],
    datas=[
        ('custom_fixtures', 'custom_fixtures'),
        # resources/ carries the themes plus the brand assets
        # (resources/brand/) and the bundled fonts (resources/fonts/),
        # so the rebranded identity ships without extra entries.
        ('resources', 'resources'),
        ('riffs', 'riffs'),
        # The scene library (Live tab SCENES pool + pause looks) loads
        # from scenes/<category>/*.json next to scene_library.py.
        # Forgotten when scenes arrived: a frozen app had an EMPTY
        # pool, which would also silence a scene-mode pause look.
        # CATEGORY DIRS ONLY - bundling the whole scenes/ tree put
        # __init__.py/scene_library.py/__pycache__ on disk next to the
        # frozen package and the exe HUNG AT BOOT (2026-07-17); a data
        # dir must never carry package .py files. Whatever categories
        # exist at build time ship (bench/stellwerk are machine-local
        # gig data - build on the machine whose scenes you need).
        *[(f'scenes/{d}', f'scenes/{d}')
          for d in sorted(os.listdir(os.path.join(project_root,
                                                  'scenes')))
          if os.path.isdir(os.path.join(project_root, 'scenes', d))
          and not d.startswith(('_', '.'))],
        ('visualizer', 'visualizer'),
        # Starter rigs + demo shows for File -> New from Template. Only
        # rigs/ and shows/ - demos/media, demos/reference and the
        # generator scripts stay out of the bundle.
        ('demos/rigs', 'demos/rigs'),
        ('demos/shows', 'demos/shows'),
        *translations,
    ],
    hiddenimports=[
        'visualizer',
        'visualizer.main',
        'visualizer.artnet',
        'visualizer.artnet.listener',
        'visualizer.renderer',
        'visualizer.renderer.camera',
        'visualizer.renderer.engine',
        'visualizer.renderer.fixtures',
        'visualizer.renderer.gizmo',
        'visualizer.renderer.stage',
        'visualizer.tcp',
        'visualizer.tcp.client',
        # config is a namespace package (no __init__.py)
        'config.models',
        'config.compact_serializer',
        # gui subpackages
        'gui.dialogs',
        'gui.dialogs.autogen_dialog',
        'gui.dialogs.generation_inspector',
        'gui.dialogs.orientation_dialog',
        'gui.dialogs.render_dialog',
        'gui.dialogs.workspace_options_dialog',
        'gui.tabs',
        'gui.tabs.base_tab',
        'gui.tabs.configuration_tab',
        'gui.tabs.fixtures_tab',
        'gui.tabs.shows_tab',
        'gui.tabs.stage_tab',
        'gui.tabs.structure_tab',
        # keyring finds its backend at runtime (GDTF Share password
        # store); make sure the Windows vault backend is bundled.
        'keyring.backends.Windows',
    ],
    hookspath=[],
    hooksconfig={},
    # The app finds its own libportaudio on Linux.
    runtime_hooks=['scripts/pyinstaller/rth_bundled_libs.py'],
    # Test deps the runtime doesn't need. requirements.txt installs pytest
    # for the CI test step; PyInstaller picks it up via static analysis
    # otherwise. Excluding keeps the bundle ~5-10 MB smaller.
    excludes=['pytest', '_pytest', 'hypothesis'],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='Lichtmaschine',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    icon=os.path.join(project_root, 'resources', 'brand', 'lichtmaschine.ico'),
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='Lichtmaschine',
)
