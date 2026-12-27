from PyQt6 import QtCore, QtWidgets, QtGui
from PyQt6.QtWidgets import QToolButton
from PyQt6.QtGui import QAction, QFont
from utils.app_identity import APP_NAME, SETTINGS_APP


class Ui_MainWindow(object):
    def setupUi(self, MainWindow):
        MainWindow.setObjectName(SETTINGS_APP)
        # Fallback geometry only — main.py uses showMaximized so this only
        # applies if the window is later un-maximized by the user.
        MainWindow.resize(1600, 1000)
        MainWindow.setWindowTitle(APP_NAME)

        # Create central widget
        self.centralwidget = QtWidgets.QWidget(parent=MainWindow)
        self.centralwidget.setObjectName("centralwidget")

        # The Save/Load/Import/Create actions live on the shell topbar.
        # Icons are brand line-SVGs applied theme-aware in
        # apply_shell_icons (re-run on theme switch); the QAction objects
        # keep their names so gui.py's existing connections keep working.
        self.saveAction = QAction(QtCore.QCoreApplication.translate("Shell", "Save Project"), MainWindow)
        self.loadAction = QAction(QtCore.QCoreApplication.translate("Shell", "Open Project..."), MainWindow)
        self.importWorkspaceAction = QAction(QtCore.QCoreApplication.translate("Shell", "Import Workspace"), MainWindow)
        self.createWorkspaceAction = QAction(QtCore.QCoreApplication.translate("Shell", "Create Workspace"), MainWindow)

        # ArtNet / TCP-Visualizer status widgets. Per-theme styling lives
        # in the QSS template; here we only set role/status dynamic
        # properties that the stylesheet targets. gui.py's
        # _update_toolbar_status drives text + status props; the widgets
        # are packed into topbar StatusChips in setupStatusAndMenu.
        self.artnet_status_indicator = QtWidgets.QLabel(QtCore.QCoreApplication.translate("Shell", "OFF"))
        self.artnet_status_indicator.setProperty("status", "off")
        self.artnet_status_indicator.setToolTip(
            QtCore.QCoreApplication.translate("Shell",
                "DMX output status (native ArtNet)"))
        # The toggle is a small square that fills with the status color
        # (QSS [status=...] rules); no glyph, so no font dependency.
        self.artnet_toggle_btn = QtWidgets.QPushButton("")
        self.artnet_toggle_btn.setFixedSize(14, 14)
        self.artnet_toggle_btn.setProperty("role", "status-pill")
        self.artnet_toggle_btn.setProperty("status", "off")
        self.artnet_toggle_btn.setToolTip(QtCore.QCoreApplication.translate("Shell",
                "Click to toggle DMX output"))
        self.artnet_toggle_btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)

        self.tcp_status_indicator = QtWidgets.QLabel(QtCore.QCoreApplication.translate("Shell", "OFF"))
        self.tcp_status_indicator.setProperty("status", "off")
        self.tcp_status_indicator.setToolTip(QtCore.QCoreApplication.translate("Shell",
                "Visualizer feed status"))
        # A labelled ACTION button, not an anonymous status square:
        # OPEN launches the standalone visualizer and starts its TCP
        # feed in one click, STOP ends the feed. Text is driven by
        # gui.py's _update_toolbar_status; width from the text (a
        # fixed narrow width would clip the glyphs, CLAUDE.md).
        self.tcp_toggle_btn = QtWidgets.QPushButton(QtCore.QCoreApplication.translate("Shell", "OPEN"))
        self.tcp_toggle_btn.setProperty("role", "output-select")
        # compact density: the default 6px vertical padding clips the
        # label inside the 26px chip row (CLAUDE.md glyph-clip rule).
        self.tcp_toggle_btn.setProperty("density", "compact")
        self.tcp_toggle_btn.setProperty("status", "off")
        from gui.typography import mono_font
        self.tcp_toggle_btn.setFont(mono_font(8, QFont.Weight.DemiBold))
        self.tcp_toggle_btn.setFixedHeight(20)
        self.tcp_toggle_btn.setToolTip(
            QtCore.QCoreApplication.translate("Shell",
                "Launch the standalone visualizer and start its feed"))
        self.tcp_toggle_btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)

        # Main layout: [topbar][subnav][tab pages]; the topbar + subnav
        # rows are inserted by setupStatusAndMenu once actions exist.
        self.central_layout = QtWidgets.QVBoxLayout(self.centralwidget)
        self.central_layout.setContentsMargins(0, 0, 0, 0)
        self.central_layout.setSpacing(0)
        self.tabWidget = QtWidgets.QTabWidget(parent=self.centralwidget)

        # Configuration/Universes tab (UI created by ConfigurationTab)
        self.tab_config = QtWidgets.QWidget()

        # Fixtures Tab (UI created by FixturesTab)
        self.tab = QtWidgets.QWidget()

        # Stage Tab (UI created by StageTab)
        self.tab_stage = QtWidgets.QWidget()

        # Shows Tab (UI created by ShowsTab)
        self.tab_2 = QtWidgets.QWidget()

        # Structure Tab (UI created by StructureTab)
        self.tab_structure = QtWidgets.QWidget()

        # Auto Tab (UI created by AutoTab) — real-time audio-reactive
        # auto-generation pipeline. Was originally a separate QMainWindow
        # opened from a "Live" menu (Ctrl+L) before being folded in as the
        # sixth tab. Renamed from "Live" to "Auto" so a future Live tab
        # (operator runtime view) can claim that name.
        self.tab_auto = QtWidgets.QWidget()

        # Live Tab (UI created by LiveTab) - the touch-palette busking
        # surface (North Star screen 09, layout 3b). The "Live" name was
        # freed when the old Live tab became Auto.
        self.tab_live = QtWidgets.QWidget()

        # MIDI Tab (UI created by MidiTab) - what the keys and faders of a
        # MIDI board do on the Live tab.
        self.tab_midi = QtWidgets.QWidget()

        # Add tabs to widget
        self.tabWidget.addTab(self.tab_config, "Universes")
        self.tabWidget.addTab(self.tab, "Fixtures")
        self.tabWidget.addTab(self.tab_stage, "Stage")
        self.tabWidget.addTab(self.tab_structure, "Structure")
        self.tabWidget.addTab(self.tab_2, "Timeline")
        self.tabWidget.addTab(self.tab_auto, "Auto")
        self.tabWidget.addTab(self.tab_live, "Live")
        self.tabWidget.addTab(self.tab_midi, "MIDI")

        # The shell topbar + subnav are the visible navigation; the tab
        # bar itself is hidden and the QTabWidget stays as the page host
        # (indices unchanged, so Ctrl+L and _on_tab_changed keep working).
        # A QStackedWidget hosts [Home | tab pages] so the Home screen
        # (North Star 1a) never disturbs tab indices.
        self.tabWidget.tabBar().setVisible(False)
        from gui.widgets.home_screen import HomeScreen
        self.home_screen = HomeScreen(parent=self.centralwidget)
        self.page_stack = QtWidgets.QStackedWidget(parent=self.centralwidget)
        self.page_stack.addWidget(self.home_screen)
        self.page_stack.addWidget(self.tabWidget)
        self.page_stack.setCurrentWidget(self.home_screen)
        self.central_layout.addWidget(self.page_stack)
        MainWindow.setCentralWidget(self.centralwidget)

        # Setup status bar and menu
        self.setupStatusAndMenu(MainWindow)

        self.tabWidget.setCurrentIndex(0)
        QtCore.QMetaObject.connectSlotsByName(MainWindow)

    def retranslateUi(self, MainWindow):
        # Literal calls (pylupdate6 cannot see an alias); the window
        # title is the brand name and stays untranslated.
        MainWindow.setWindowTitle(APP_NAME)
        # Tab titles
        self.tabWidget.setTabText(self.tabWidget.indexOf(self.tab_config), QtCore.QCoreApplication.translate("Shell", "Universes"))
        self.tabWidget.setTabText(self.tabWidget.indexOf(self.tab), QtCore.QCoreApplication.translate("Shell", "Fixtures"))
        self.tabWidget.setTabText(self.tabWidget.indexOf(self.tab_stage), QtCore.QCoreApplication.translate("Shell", "Stage"))
        self.tabWidget.setTabText(self.tabWidget.indexOf(self.tab_structure), QtCore.QCoreApplication.translate("Shell", "Structure"))
        self.tabWidget.setTabText(self.tabWidget.indexOf(self.tab_2), QtCore.QCoreApplication.translate("Shell", "Timeline"))
        self.tabWidget.setTabText(self.tabWidget.indexOf(self.tab_auto), QtCore.QCoreApplication.translate("Shell", "Auto"))
        self.tabWidget.setTabText(self.tabWidget.indexOf(self.tab_live), QtCore.QCoreApplication.translate("Shell", "Live"))
        self.tabWidget.setTabText(self.tabWidget.indexOf(self.tab_midi), QtCore.QCoreApplication.translate("Shell", "MIDI"))
        # Toolbar actions
        self.saveAction.setText(QtCore.QCoreApplication.translate("Shell", "Save Project"))
        self.loadAction.setText(QtCore.QCoreApplication.translate("Shell", "Open Project..."))

    def setupStatusAndMenu(self, MainWindow):
        # 26px mono status strip: contextual hint left, version right.
        # showMessage() still works for transient messages (saves etc.).
        from gui.typography import MicroLabel
        from gui.ui_metrics import STATUS_STRIP_HEIGHT
        from utils.app_identity import APP_VERSION

        self.statusbar = QtWidgets.QStatusBar(parent=MainWindow)
        self.statusbar.setFixedHeight(STATUS_STRIP_HEIGHT)
        self.statusbar.setSizeGripEnabled(False)
        self.status_hint = MicroLabel(
            QtCore.QCoreApplication.translate("Shell", "Ready"),
            point_size=8, tracking_em=0.1)
        self.status_hint.setObjectName("StatusHint")
        self.statusbar.addWidget(self.status_hint)
        from utils.app_identity import APP_DOMAIN
        version_label = MicroLabel(f"v{APP_VERSION} · {APP_DOMAIN}",
                                   point_size=8, tracking_em=0.1)
        version_label.setObjectName("StatusVersion")
        self.statusbar.addPermanentWidget(version_label)
        MainWindow.setStatusBar(self.statusbar)

        # File menu
        self.menuFile = QtWidgets.QMenu(QtCore.QCoreApplication.translate("Shell", "File"), parent=MainWindow)
        self.actionNewProject = QAction(QtCore.QCoreApplication.translate("Shell", "New Project..."), MainWindow)
        self.actionNewProject.setShortcut("Ctrl+N")
        self.actionSaveConfig = QAction(QtCore.QCoreApplication.translate("Shell", "Save Project"), MainWindow)
        self.actionSaveConfig.setShortcut("Ctrl+S")
        self.actionSaveConfigAs = QAction(QtCore.QCoreApplication.translate("Shell", "Save Project As..."), MainWindow)
        self.actionSaveConfigAs.setShortcut("Ctrl+Shift+S")
        self.actionLoadConfig = QAction(QtCore.QCoreApplication.translate("Shell", "Open Project..."), MainWindow)
        self.actionLoadConfig.setShortcut("Ctrl+O")
        self.actionImportShowStructure = QAction(QtCore.QCoreApplication.translate("Shell", "Import Song Structure..."), MainWindow)
        self.actionExportShowStructure = QAction(QtCore.QCoreApplication.translate("Shell", "Export Song Structure..."), MainWindow)
        self.actionImportFixtureList = QAction(QtCore.QCoreApplication.translate("Shell", "Import Fixture List..."), MainWindow)
        # Foreign venue spreadsheets (column-mapping wizard,
        # gui/dialogs/csv_import_wizard.py) vs. the app's own fixture
        # list layout above.
        self.actionImportCsvTable = QAction(
            QtCore.QCoreApplication.translate("Shell", "Import Lighting Table (CSV)..."), MainWindow)
        self.actionExportFixtureList = QAction(QtCore.QCoreApplication.translate("Shell", "Export Fixture List..."), MainWindow)
        self.actionExportStagePlot = QAction(QtCore.QCoreApplication.translate("Shell", "Export Stage Plot..."), MainWindow)
        self.actionImportShowsFromConfig = QAction(QtCore.QCoreApplication.translate("Shell", "Import Songs from Project..."), MainWindow)
        self.actionImportLegacyCsv = QAction(QtCore.QCoreApplication.translate("Shell", "Import Legacy CSV Songs..."), MainWindow)
        self.actionImportWorkspace = QAction(QtCore.QCoreApplication.translate("Shell", "Import QLC+ Workspace..."), MainWindow)
        self.actionCreateWorkspace = QAction(QtCore.QCoreApplication.translate("Shell", "Create QLC+ Workspace"), MainWindow)
        self.actionExit = QAction(QtCore.QCoreApplication.translate("Shell", "Exit"), MainWindow)
        self.actionExit.setShortcut("Ctrl+Q")

        self.menuFile.addAction(self.actionNewProject)
        self.menuFile.addSeparator()
        self.menuFile.addAction(self.actionSaveConfig)
        self.menuFile.addAction(self.actionSaveConfigAs)
        self.menuFile.addAction(self.actionLoadConfig)
        self.menuFile.addSeparator()
        self.menuFile.addAction(self.actionImportShowStructure)
        self.menuFile.addAction(self.actionExportShowStructure)
        self.menuFile.addAction(self.actionImportShowsFromConfig)
        self.menuFile.addAction(self.actionImportLegacyCsv)
        self.menuFile.addSeparator()
        self.menuFile.addAction(self.actionImportFixtureList)
        self.menuFile.addAction(self.actionImportCsvTable)
        self.menuFile.addAction(self.actionExportFixtureList)
        self.menuFile.addAction(self.actionExportStagePlot)
        self.menuFile.addSeparator()
        self.menuFile.addAction(self.actionImportWorkspace)
        self.menuFile.addAction(self.actionCreateWorkspace)
        self.menuFile.addSeparator()
        self.menuFile.addAction(self.actionExit)

        # View menu — fullscreen toggle + theme picker.
        self.menuView = QtWidgets.QMenu(QtCore.QCoreApplication.translate("Shell", "View"), parent=MainWindow)
        self.actionToggleFullscreen = QAction(QtCore.QCoreApplication.translate("Shell", "Toggle Fullscreen"), MainWindow)
        self.actionToggleFullscreen.setShortcut("F11")
        self.actionToggleFullscreen.setCheckable(True)
        self.menuView.addAction(self.actionToggleFullscreen)
        self.actionScreensaver = QAction(QtCore.QCoreApplication.translate("Shell", "Screensaver"), MainWindow)
        # F7 opens the pause screen. Free key (F11 is fullscreen; F and L
        # are widget-scoped in the Stage tab). register_menu_shortcuts
        # re-adds it to the window so it fires without a menubar.
        self.actionScreensaver.setShortcut("F7")
        self.menuView.addAction(self.actionScreensaver)
        self.menuView.addSeparator()

        self.menuTheme = QtWidgets.QMenu(QtCore.QCoreApplication.translate("Shell", "Theme"), parent=self.menuView)
        self.themeActionGroup = QtGui.QActionGroup(MainWindow)
        self.themeActionGroup.setExclusive(True)
        self.actionThemeDark = QAction(QtCore.QCoreApplication.translate("Shell", "Dark"), MainWindow)
        self.actionThemeDark.setCheckable(True)
        self.actionThemeLight = QAction(QtCore.QCoreApplication.translate("Shell", "Light"), MainWindow)
        self.actionThemeLight.setCheckable(True)
        self.themeActionGroup.addAction(self.actionThemeDark)
        self.themeActionGroup.addAction(self.actionThemeLight)
        self.menuTheme.addAction(self.actionThemeDark)
        self.menuTheme.addAction(self.actionThemeLight)
        self.menuView.addMenu(self.menuTheme)

        # Tools menu - batch operations on the loaded config. First
        # resident: the v1.5a movement migration (trace each manual
        # pan/tilt movement block's centre beam onto the stage and write
        # the landing point as its world target; gui.py wires the
        # handler, utils/movement_migration.py does the tracing).
        self.menuTools = QtWidgets.QMenu(QtCore.QCoreApplication.translate("Shell", "Tools"), parent=MainWindow)
        # Venue adaptation first (the task the user reaches for here):
        # the morph screen + patchbay (gui/screens/morph_screen.py,
        # design doc docs/design-show-morphing.md; lived in the File
        # menu as a dialog until 2026-07-16 - it is a venue WORKFLOW
        # like the two below, not a file operation).
        self.actionMorphToVenue = QAction(QtCore.QCoreApplication.translate("Shell", "Morph to Venue..."), MainWindow)
        self.menuTools.addAction(self.actionMorphToVenue)
        # Venue pre-flight: the generated on-site checklist that drives
        # the rig into testable states (design doc 7, v1.5b phase 5).
        # gui.py wires the handler; the same dialog also opens from the
        # morph screen's commit page.
        self.actionVenuePreflight = QAction(QtCore.QCoreApplication.translate("Shell", "Venue Pre-Flight..."),
                                            MainWindow)
        self.menuTools.addAction(self.actionVenuePreflight)
        # Batch migration on the loaded config: the v1.5a movement
        # conversion (trace each manual pan/tilt movement block's centre
        # beam onto the stage and write the landing point as its world
        # target; utils/movement_migration.py does the tracing).
        self.actionConvertMovementTargets = QAction(
            QtCore.QCoreApplication.translate("Shell", "Convert Movement to World Targets..."), MainWindow)
        self.menuTools.addAction(self.actionConvertMovementTargets)
        # Render-to-video: lived in its own one-action Render menu
        # until 2026-07-22 - it is a tool over the loaded show, not a
        # menu category. gui.py wires the handler.
        self.menuTools.addSeparator()
        self.actionRenderToVideo = QAction(QtCore.QCoreApplication.translate("Shell", "Render Songs to Video..."),
                                           MainWindow)
        self.menuTools.addAction(self.actionRenderToVideo)

        # Settings menu
        self.menuSettings = QtWidgets.QMenu(QtCore.QCoreApplication.translate("Shell", "Settings"), parent=MainWindow)
        self.actionAudioSettings = QAction(QtCore.QCoreApplication.translate("Shell", "Audio Settings..."), MainWindow)
        self.actionAudioSettings.setShortcut("Ctrl+,")
        self.menuSettings.addAction(self.actionAudioSettings)
        # User fixture-library directories (GDTF + .qxf), folded into
        # the definition search path (gui/dialogs/library_paths_dialog.py).
        self.actionLibraryPaths = QAction(QtCore.QCoreApplication.translate("Shell", "Fixture Libraries..."), MainWindow)
        self.menuSettings.addAction(self.actionLibraryPaths)
        # GDTF Share account (username in QSettings, password in the OS
        # credential store; gui/dialogs/gdtf_share_account_dialog.py).
        self.actionGDTFShareAccount = QAction(
            QtCore.QCoreApplication.translate("Shell", "GDTF Share Account..."), MainWindow)
        self.menuSettings.addAction(self.actionGDTFShareAccount)
        # Hidden deep setting: toggle the canvas sub-lane purpose labels in
        # the Show Timeline. Checkable, persisted to the
        # "timeline/show_sublane_labels" QSettings key (default on).
        self.actionShowSublaneLabels = QAction(
            QtCore.QCoreApplication.translate("Shell", "Show timeline sub-lane labels"), MainWindow)
        self.actionShowSublaneLabels.setCheckable(True)
        self.menuSettings.addAction(self.actionShowSublaneLabels)
        # Equal lamps drawn together (visualizer/lamp_drawing.py), off by
        # default until it was looked at on real screens.
        self.actionFasterLamps = QAction(
            QtCore.QCoreApplication.translate("Shell", "Faster 3D view (trial)"), MainWindow)
        self.actionFasterLamps.setCheckable(True)
        self.menuSettings.addAction(self.actionFasterLamps)

        # Help menu
        self.menuHelp = QtWidgets.QMenu(QtCore.QCoreApplication.translate("Shell", "Help"), parent=MainWindow)
        self.actionOpenLogFolder = QAction(QtCore.QCoreApplication.translate("Shell", "Open Log Folder"), MainWindow)
        self.menuHelp.addAction(self.actionOpenLogFolder)
        # Copyable bug-report block (gui/dialogs/diagnostics_dialog.py).
        self.actionDiagnostics = QAction(QtCore.QCoreApplication.translate("Shell", "Diagnostics..."), MainWindow)
        self.menuHelp.addAction(self.actionDiagnostics)
        # Structured user warnings from the last export/load
        # (gui/dialogs/warnings_dialog.py, utils/user_warnings.py).
        self.actionWarnings = QAction(QtCore.QCoreApplication.translate("Shell", "Warnings..."), MainWindow)
        self.menuHelp.addAction(self.actionWarnings)
        self.actionAbout = QAction(QtCore.QCoreApplication.translate("Shell", "About"), MainWindow)
        self.menuHelp.addAction(self.actionAbout)

        # No QMenuBar (North Star shell): the menus live in one overflow
        # QMenu behind the topbar's ☰ button. gui.py inserts the Edit
        # menu into this container (before View - final order File,
        # Edit, View, Tools, Settings, Help), and re-registers every
        # shortcut on the window afterwards (register_menu_shortcuts)
        # since popup-only actions don't fire their shortcuts app-wide.
        self.overflow_menu = QtWidgets.QMenu(MainWindow)
        self.overflow_menu.addMenu(self.menuFile)
        self.overflow_menu.addMenu(self.menuView)
        self.overflow_menu.addMenu(self.menuTools)
        self.overflow_menu.addMenu(self.menuSettings)
        self.overflow_menu.addMenu(self.menuHelp)

        # ── Shell topbar + subnav ────────────────────────────────────
        from gui.widgets.topbar import (
            ShellNav, StatusChip, SubNav, TopBar, TopBarIconButton,
            default_sections,
        )

        sections = default_sections()
        self.topbar = TopBar(sections, parent=self.centralwidget)
        self.subnav = SubNav(parent=self.centralwidget)

        # Right side of the topbar: icon shortcuts, overflow menu,
        # filename, status chips.
        for action in (self.saveAction, self.loadAction,
                       self.importWorkspaceAction, self.createWorkspaceAction):
            btn = TopBarIconButton()
            btn.setDefaultAction(action)
            if action is self.importWorkspaceAction:
                # The import icon offers a choice: QLC+ workspace or a
                # venue's CSV lighting table. InstantPopup means the
                # click opens the menu; the default action only lends
                # its icon (apply_shell_icons keeps recoloring it). The
                # same QAction objects live in the File menu, so
                # register_menu_shortcuts covers any future shortcuts.
                self.import_menu = QtWidgets.QMenu(MainWindow)
                self.import_menu.addAction(self.actionImportWorkspace)
                self.import_menu.addAction(self.actionImportCsvTable)
                btn.setMenu(self.import_menu)
                btn.setPopupMode(
                    QToolButton.ToolButtonPopupMode.InstantPopup)
                # On the action, not the button: QToolButton re-syncs
                # its tooltip from the default action on every action
                # change (apply_shell_icons re-sets the icon per theme).
                self.importWorkspaceAction.setToolTip(
                    QtCore.QCoreApplication.translate(
                        "Shell",
                        "Import (QLC+ workspace or CSV lighting table)"))
                self.import_btn = btn
            self.topbar.right_layout.addWidget(btn)

        self.overflow_btn = TopBarIconButton()
        self.overflow_btn.setToolTip(
            QtCore.QCoreApplication.translate("Shell", "Menu"))
        self.overflow_btn.setMenu(self.overflow_menu)
        self.overflow_btn.setPopupMode(
            QToolButton.ToolButtonPopupMode.InstantPopup)
        self.topbar.right_layout.addWidget(self.overflow_btn)

        self.topbar.right_layout.addSpacing(8)
        self.topbar.right_layout.addWidget(self.topbar.filename_label)
        self.topbar.right_layout.addSpacing(8)

        # OUTPUT = the master DMX switch (native ArtNet); VISUALIZER
        # pairs the feed status with an explicit OPEN/STOP action.
        self.artnet_chip = StatusChip(
            QtCore.QCoreApplication.translate("Shell", "Output"), self.artnet_status_indicator, self.artnet_toggle_btn)
        self.tcp_chip = StatusChip(
            QtCore.QCoreApplication.translate("Shell", "Visualizer"), self.tcp_status_indicator, self.tcp_toggle_btn)
        self.topbar.right_layout.addWidget(self.artnet_chip)
        self.topbar.right_layout.addWidget(self.tcp_chip)

        self.central_layout.insertWidget(0, self.topbar)
        self.central_layout.insertWidget(1, self.subnav)
        self.shell_nav = ShellNav(sections, self.topbar, self.subnav,
                                  self.tabWidget)
        self.apply_shell_icons()

        # Home <-> tabs switching. Any navigation shows the tab pages;
        # the brand block returns Home. On Home no section is active and
        # the subnav row hides.
        self.topbar.home_selected.connect(self.show_home)
        self.topbar.section_selected.connect(lambda _key: self.show_pages())
        self.subnav.screen_selected.connect(lambda _i: self.show_pages())
        # External navigation (e.g. Ctrl+L jumping to Auto) must leave
        # Home too.
        self.tabWidget.currentChanged.connect(lambda _i: self.show_pages())
        self.show_home()

    def show_home(self) -> None:
        """Show the Home landing page (no active section)."""
        self.page_stack.setCurrentWidget(self.home_screen)
        self.topbar.set_active_section(None)
        self.subnav.setVisible(False)

    def show_pages(self) -> None:
        """Show the tab pages and restore the shell nav state."""
        self.page_stack.setCurrentWidget(self.tabWidget)
        self.subnav.setVisible(True)
        self.shell_nav.sync_to_tab(self.tabWidget.currentIndex())

    def apply_shell_icons(self, theme: str = None) -> None:
        """(Re)apply the brand line icons in the active theme's color.

        Called once at setup and again after every theme switch - the
        icons are rasterized pixmaps, so unlike QSS they don't recolor
        on repolish.
        """
        from gui.icons import shell_icon
        for action, name in (
            (self.saveAction, "save"),
            (self.loadAction, "open"),
            (self.importWorkspaceAction, "import"),
            (self.createWorkspaceAction, "export"),
        ):
            action.setIcon(shell_icon(name, theme))
        self.overflow_btn.setIcon(shell_icon("menu", theme))