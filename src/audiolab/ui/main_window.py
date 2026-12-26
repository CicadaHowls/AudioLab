import json
import os
import shutil
import sys
import time
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from PySide6.QtCore import QProcess, Qt, QThread, QUrl, Signal
from PySide6.QtCore import QTimer
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtGui import QAction, QColor, QDesktopServices, QIcon, QKeySequence, QPainter, QPalette, QPixmap, QShortcut
from PySide6.QtMultimedia import QAudioOutput, QMediaDevices, QMediaPlayer
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout,
    QFrame, QGridLayout, QGroupBox, QHBoxLayout, QLabel, QMainWindow, QMenu, QMessageBox, QPlainTextEdit,
    QProgressDialog, QPushButton, QScrollArea, QSizePolicy, QSlider, QSystemTrayIcon,
    QTabBar, QVBoxLayout, QWidget, QLineEdit, QFileDialog, QInputDialog)
from audiolab.models.profile import EqualizerProfile, HEADPHONES, GRAPHIC_FREQUENCIES, PeakingBand
from audiolab.services.storage import ProfileStore, config_path, load_app_settings, save_app_settings
from audiolab.services.startup import is_startup_enabled, set_startup_enabled
from audiolab import __version__
from audiolab.services.calibration import QUESTIONS, RATING_OPTIONS, make_personal_profile, write_reference_clip, write_test_tone
from audiolab.services.game_profiles import list_game_types, make_game_profile, recommend_for_executable, recommend_for_game_name
from audiolab.services.game_rules import (
    GameRule, GameRuleStore, migrate_legacy_game_profiles, resolve_game_profile,
    rule_for_query, unique_rule_id,
)
from audiolab.services.installed_games import scan_installed_games
from audiolab.services.presets import list_preset_names, list_presets_for_device, make_preset_profile
from audiolab.services.game_detection import (
    detect_game, find_running_game_profile, get_focused_window, normalize_executable_name,
    running_process_names, scan_running_processes,
)
from audiolab.services.focus_bridge import start_focus_bridge
from audiolab.services.spotify_mpris import (
    SpotifyMprisError, get_spotify_playback, select_spotify_profile, split_artists,
)
from audiolab.integrations.equalizer_apo import (
    apply_profile_to_config, diagnose_profile, discover_apo_config, discover_apo_editor, export_config, get_apo_status,
    list_windows_playback_devices, remember_config_path, resolve_device_pattern,
)
from audiolab.services.native_bridge import (
    export_profile_for_native, native_bridge_enabled, native_config_path, set_native_bridge_enabled,
)
from audiolab.services.apo_verify import (
    detect_stale_measurement,
    find_capture_diag,
    find_playback_diag,
    resolve_measurement_endpoint,
    verify_apo_effect,
)
from audiolab.services.eq_import import EqImportError, profile_from_file
from audiolab.services.measurement_history import (
    append_measurement,
    history_path,
    latest_for_endpoint,
    load_history,
)
from audiolab.services.audio_backend import uses_pipewire
from audiolab.integrations import pipewire as pipewire_backend
from audiolab.ui.response_graph import ResponseGraph
from audiolab.ui.theme import mix_palette_colors as _mix_palette_colors
from audiolab.ui.theme import theme_colors as _theme_colors
from audiolab.ui.visualizer import VisualizerPage


# The 10-band sliders are integer widgets; each step is 0.1 dB so fractional
# profile gains (0.5, 0.3, ...) survive a round-trip and can be tuned precisely.
GAIN_STEPS_PER_DB = 10
GAIN_SLIDER_MIN = -12 * GAIN_STEPS_PER_DB
GAIN_SLIDER_MAX = 12 * GAIN_STEPS_PER_DB


def _gain_to_slider(gain: float) -> int:
    return int(round(float(gain) * GAIN_STEPS_PER_DB))


def _slider_to_gain(value: int) -> float:
    return round(int(value) / GAIN_STEPS_PER_DB, 1)


def _set_slider_gain(slider, gain: float) -> None:
    """Show ``gain`` on a band slider without triggering its change handler."""
    slider.blockSignals(True)
    slider.setValue(_gain_to_slider(gain))
    slider.blockSignals(False)


def _wrapped_label(text: str = "", *, muted: bool = False, bold: bool = False) -> QLabel:
    """Word-wrapped label that never forces a wide horizontal scroll area."""
    label = QLabel(text)
    label.setWordWrap(True)
    label.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
    styles = []
    if muted:
        styles.append(f"color: {_theme_colors()['muted']};")
    if bold:
        styles.append("font-weight: 600;")
    if styles:
        label.setStyleSheet(" ".join(styles))
    return label


def _compact_layout(layout, margins=(12, 8, 12, 8), spacing: int = 6):
    layout.setContentsMargins(*margins)
    layout.setSpacing(spacing)
    return layout


class _PageStack(QWidget):
    """Page container whose size hints, including height-for-width, follow the visible page.

    A plain QStackedWidget reports the largest page's layout height-for-width,
    which leaves a large blank gap under short pages inside a scroll area.
    """

    currentChanged = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._pages = []
        self._current = -1

    def addWidget(self, page):
        page.setParent(self)
        page.hide()
        self._pages.append(page)
        if self._current < 0:
            self.setCurrentIndex(0)
        return len(self._pages) - 1

    def count(self):
        return len(self._pages)

    def widget(self, index):
        return self._pages[index] if 0 <= index < len(self._pages) else None

    def indexOf(self, page):
        try:
            return self._pages.index(page)
        except ValueError:
            return -1

    def currentIndex(self):
        return self._current

    def currentWidget(self):
        return self.widget(self._current)

    def setCurrentWidget(self, page):
        self.setCurrentIndex(self.indexOf(page))

    def setCurrentIndex(self, index):
        if index < 0 or index >= len(self._pages) or index == self._current:
            return
        previous = self.currentWidget()
        if previous is not None:
            previous.hide()
        self._current = index
        current = self._pages[index]
        current.setGeometry(self.contentsRect())
        current.show()
        self.updateGeometry()
        ancestor = self.parentWidget()
        while ancestor is not None:
            if ancestor.layout() is not None:
                ancestor.layout().invalidate()
            ancestor.updateGeometry()
            ancestor = ancestor.parentWidget()
        self.currentChanged.emit(index)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        current = self.currentWidget()
        if current is not None:
            current.setGeometry(self.contentsRect())

    def sizeHint(self):
        current = self.currentWidget()
        return current.sizeHint() if current is not None else super().sizeHint()

    def minimumSizeHint(self):
        current = self.currentWidget()
        return current.minimumSizeHint() if current is not None else super().minimumSizeHint()

    def hasHeightForWidth(self):
        current = self.currentWidget()
        return current.hasHeightForWidth() if current is not None else False

    def heightForWidth(self, width):
        current = self.currentWidget()
        if current is None:
            return 0
        if current.hasHeightForWidth():
            return current.heightForWidth(width)
        return current.sizeHint().height()


class _ApoMeasurementWorker(QThread):
    progress = Signal(str, int)
    result_ready = Signal(object)
    failed = Signal(str)

    def __init__(self, profile, config_path):
        super().__init__()
        self.profile = profile
        self.config_path = config_path

    def run(self):
        try:
            result = verify_apo_effect(
                self.profile, self.config_path,
                progress=lambda message, value: self.progress.emit(message, value),
            )
        except Exception as error:
            self.failed.emit(str(error))
        else:
            self.result_ready.emit(result)


class _PipeWireMeasurementWorker(QThread):
    progress = Signal(str, int)
    result_ready = Signal(object)
    failed = Signal(str)

    def __init__(self, profile):
        super().__init__()
        self.profile = profile

    def run(self):
        try:
            result = pipewire_backend.verify_pipewire_effect(
                self.profile,
                progress=lambda message, value: self.progress.emit(message, int(value)),
            )
        except Exception as error:
            self.failed.emit(str(error))
        else:
            self.result_ready.emit(result)


class AudioLabWindow(QMainWindow):
    AB_TONE_ROUNDS = 4
    AB_TONE_SECONDS = 3.0
    AB_LIVE_INTERVAL_MS = 5000
    AB_LIVE_MAX_SWITCHES = 24

    def __init__(self):
        super().__init__()
        self.setWindowTitle("AudioLab Equalizer")
        # Colors follow the active palette so Breeze Dark gets dark cards with
        # readable text instead of light-only panels (light theme stays as-is).
        self._theme = _theme_colors(self.palette())
        self.setStyleSheet(f"""
            QGroupBox {{
                font-weight: 600;
                border: 1px solid {self._theme['group_border']};
                border-radius: 8px;
                margin-top: 10px;
                padding: 8px 10px 8px 10px;
            }}
            QGroupBox::title {{
                subcontrol-origin: margin;
                subcontrol-position: top left;
                left: 10px;
                padding: 0 4px;
            }}
            QPushButton {{ padding: 5px 10px; }}
            QPushButton#navButton {{
                background: transparent;
                border: none;
                border-bottom: 2px solid transparent;
                border-radius: 0;
                padding: 6px 10px;
                font-weight: 600;
                color: {self._theme['nav_text']};
            }}
            QPushButton#navButton:hover {{ background: {self._theme['nav_hover_bg']}; color: {self._theme['nav_hover_text']}; }}
            QPushButton#navButton:checked {{ color: {self._theme['nav_checked']}; border-bottom: 2px solid {self._theme['nav_checked']}; }}
            QComboBox, QLineEdit, QDoubleSpinBox {{ padding: 3px 6px; min-height: 22px; }}
            QCheckBox {{ spacing: 6px; }}
            QFrame#questionCard {{
                background: {self._theme['card_bg']};
                border: 1px solid {self._theme['card_border']};
                border-radius: 6px;
            }}
        """)
        self._fit_to_screen()
        # Windows drives Equalizer APO; Linux drives the native PipeWire
        # filter-chain engine (systemd user service when available).
        self._pipewire = uses_pipewire()
        self._backend_name = "PipeWire" if self._pipewire else "Equalizer APO"
        self._last_pipewire_status: dict | None = None
        self.store = ProfileStore()
        self.profiles = self.store.load()
        self._profiles_stamp = self.store.stamp()
        self.rule_store = GameRuleStore()
        self.game_rules = self.rule_store.load()
        self._migrate_legacy_game_rules()
        self.settings = load_app_settings()
        self.focus_bridge = start_focus_bridge()
        self.tone_dir = config_path().parent / "cache"
        self.tone_dir.mkdir(parents=True, exist_ok=True)
        self._return_profile = None
        self._active_game_profile = None
        self._active_game_rule = None
        self._active_game_focused = False
        self._spotify_return_profile = None
        self._active_spotify_profile = None
        self.audio_output = QAudioOutput(self)
        self.player = QMediaPlayer(self)
        self.player.setAudioOutput(self.audio_output)
        self._ab_test_active = False
        self._ab_test_restore_profile = None
        self._ab_test_ticks = 0
        self._ab_test_mode = "tone"
        self._ab_test_phase = None
        self._ab_live_inplace = False
        self._ab_tone_proc = None
        self._ab_next_switch = None
        self._ab_switch_label = ""
        self._ab_test_timer = QTimer(self)
        self._ab_test_timer.setSingleShot(True)
        self._ab_test_timer.timeout.connect(self._on_ab_timer)
        self._ab_countdown_timer = QTimer(self)
        self._ab_countdown_timer.setInterval(250)
        self._ab_countdown_timer.timeout.connect(self._update_ab_countdown)
        # Persistent verdict shown in the Status pill after a check/measurement;
        # cleared as soon as the user performs another action.
        self._status_sticky: tuple[str, str] | None = None
        # Linux output picker / replug recovery state.
        self._pw_user_target: str | None = None
        self._pw_device_signature = None
        self._pw_target_missing = False
        self._pw_recovering = False
        self._measure_worker = None
        self._measure_dialog = None
        self._measurement_history = load_history()
        self._bypass_restore_profile = None
        self.device = QComboBox()
        for headset in HEADPHONES:
            self.device.addItem(headset.name, headset.id)
        # Keep the editor's profile independent from the saved list so value
        # comparisons can detect unsaved slider/settings edits, and so editing
        # never mutates a saved profile in memory before Save is clicked.
        self.profile = deepcopy(self._current_profile())
        self._temporary_baseline: dict | None = self.profile.to_dict()
        self.device.currentIndexChanged.connect(self._device_changed)
        self.profile_choice = QComboBox()
        self._refresh_profile_choices(self.profile.name)
        self.profile_choice.currentIndexChanged.connect(self._profile_changed)
        self.stack = _PageStack()
        self.stack.addWidget(self._simple_page())
        self.stack.addWidget(self._advanced_page())
        self.stack.addWidget(self._tools_page())
        self.stack.addWidget(self._troubleshooting_page())
        self.stack.addWidget(self._visualizer_page())
        root = QWidget()
        layout = _compact_layout(QVBoxLayout(root), (8, 10, 8, 10), 6)

        top = QHBoxLayout()
        top.setSpacing(10)
        identity = QVBoxLayout()
        identity.setSpacing(2)
        title = QLabel("AudioLab")
        title.setStyleSheet("font-size: 22px; font-weight: 700;")
        subtitle = QLabel("System-wide EQ (PipeWire)" if self._pipewire else "System-wide EQ (Equalizer APO bridge)")
        subtitle.setStyleSheet(f"color: {self._theme['muted']};")
        identity.addWidget(title)
        identity.addWidget(subtitle)
        top.addLayout(identity, 1)
        backend_badge = QLabel("PipeWire" if self._pipewire else "Equalizer APO")
        backend_badge.setStyleSheet(
            f"padding: 3px 9px; border-radius: 10px; background: {self._theme['badge_bg']}; "
            f"color: {self._theme['badge_text']}; font-weight: 600;")
        top.addWidget(backend_badge, 0, Qt.AlignTop)
        layout.addLayout(top)

        nav_row = QHBoxLayout()
        nav_row.setSpacing(2)
        self.nav_buttons = []
        for text, index in (("EQ", 0), ("Advanced EQ", 1), ("Personalize", 2),
                            ("Troubleshooting", 3), ("Visualizer", 4)):
            button = QPushButton(text)
            button.setObjectName("navButton")
            button.setCheckable(True)
            button.clicked.connect(lambda checked=False, i=index: self.stack.setCurrentIndex(i))
            nav_row.addWidget(button)
            self.nav_buttons.append((button, index))
        nav_row.addStretch(1)
        layout.addLayout(nav_row)
        self.stack.currentChanged.connect(self._sync_nav_buttons)
        self._sync_nav_buttons()

        setup = QGroupBox("Setup")
        setup_layout = _compact_layout(QGridLayout(setup), (12, 10, 12, 8), 6)
        self.device.setToolTip("Which headset/profile family you are editing.")
        setup_layout.addWidget(QLabel("Headset"), 0, 0)
        setup_layout.addWidget(self.device, 0, 1)
        setup_layout.addWidget(QLabel("Profile"), 0, 2)
        setup_layout.addWidget(self.profile_choice, 0, 3)
        setup_layout.setColumnStretch(1, 1)
        setup_layout.setColumnStretch(3, 2)
        profile_row = QHBoxLayout()
        profile_row.setSpacing(6)
        profile_row.addStretch(1)
        for label, tip, handler in (
            ("New", "Create a new empty profile for this headset.", self.new_profile),
            ("Rename", "Rename the selected profile.", self.rename_profile),
            ("Duplicate", "Duplicate the selected profile.", self.duplicate_profile),
            ("Delete", "Delete the selected saved profile from this PC.", self.delete_profile),
        ):
            button = QPushButton(label)
            button.setToolTip(tip)
            button.clicked.connect(handler)
            profile_row.addWidget(button)
        setup_layout.addLayout(profile_row, 1, 1, 1, 3)
        layout.addWidget(setup)

        status_box = QGroupBox("Status")
        status_layout = _compact_layout(QVBoxLayout(status_box), (8, 8, 8, 8), 6)
        self.apo_status = QLabel()
        self.apo_status.setWordWrap(True)
        self.apo_status.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
        self.apo_status.setStyleSheet("padding: 6px 8px; border-radius: 4px;")
        status_layout.addWidget(self.apo_status)

        status_actions = QHBoxLayout()
        status_actions.setSpacing(4)
        apply_apo = QPushButton(f"Apply to {self._backend_name}")
        apply_apo.setToolTip(
            "Start the PipeWire EQ engine with the current profile now." if self._pipewire
            else "Write the current profile to Equalizer APO now.")
        apply_apo.clicked.connect(self.apply_to_apo)
        self.apply_btn = apply_apo
        self.bypass_btn = QPushButton("Bypass EQ")
        self.bypass_btn.setToolTip(
            "Stop the EQ engine and return audio straight to your device. Click again to restore your profile."
            if self._pipewire
            else "Apply a flat profile temporarily without deleting your saved profile. Click again to restore.")
        self.bypass_btn.clicked.connect(self._toggle_bypass)
        if self._pipewire:
            self.measure_btn = QPushButton("Measure effect (tone)")
            self.measure_btn.setToolTip(
                "Play a 1 kHz tone and measure whether AudioLab's PipeWire engine changes it. Shows PASS/FAIL (about 8 seconds).")
        else:
            self.measure_btn = QPushButton("Measure APO effect")
            self.measure_btn.setToolTip("Play a test tone and measure whether Equalizer APO changes it. Shows PASS/FAIL.")
        self.measure_btn.clicked.connect(self._measure_effect)
        troubleshoot = QPushButton("Troubleshooting...")
        troubleshoot.setToolTip("Open device targeting, diagnostics, logs, and config tools.")
        troubleshoot.clicked.connect(lambda: self.stack.setCurrentIndex(3))
        for w in (apply_apo, self.bypass_btn, self.measure_btn, troubleshoot):
            status_actions.addWidget(w)
        self._measure_buttons = [self.measure_btn]
        status_actions.addStretch(1)
        status_layout.addLayout(status_actions)
        # Always-visible A/B test banner (the Status box stays on screen on every
        # tab, unlike the A/B label that lives on the Troubleshooting page).
        self.ab_banner = QLabel("")
        self.ab_banner.setWordWrap(True)
        self.ab_banner.setStyleSheet(
            "padding: 6px 8px; border-radius: 4px; background: #fff8e1; color: #7a4a00;"
            " border: 1px solid #b26a00; font-weight: 600;")
        self.ab_banner.setVisible(False)
        status_layout.addWidget(self.ab_banner)
        layout.addWidget(status_box)

        options = QGroupBox("Options")
        options_row = _compact_layout(QHBoxLayout(options), (8, 8, 8, 8), 8)
        self.auto_apply_apo = QCheckBox("Auto-apply changes")
        self.auto_apply_apo.setToolTip(
            "After changes, automatically re-apply the profile to the PipeWire EQ engine (debounced)." if self._pipewire
            else "After changes, automatically write AudioLab's managed include/config for Equalizer APO (debounced).")
        self.auto_apply_apo.setChecked(bool(self.settings.get("auto_apply_apo", False)))
        self.auto_apply_apo.toggled.connect(self._auto_apply_apo_changed)
        self.auto_game_switch = QCheckBox("Auto-switch game EQ")
        self.auto_game_switch.setToolTip(
            "Apply shared game rules when a matching game window is focused (or a game process is running "
            "in the background) through the PipeWire EQ engine; focused game > Spotify > background game."
            if self._pipewire
            else "Apply shared game rules when a matching game process is running through Equalizer APO.")
        self.auto_game_switch.setChecked(bool(self.settings.get("auto_switch_game_profiles", False)))
        self.auto_game_switch.toggled.connect(self._auto_game_switch_changed)
        self.auto_spotify_switch = QCheckBox("Auto-switch EQ for Spotify")
        self.auto_spotify_switch.setToolTip(
            "While Spotify is playing, apply the profile tagged as the Spotify profile (or one whose "
            "Spotify artists list matches the current artist) and restore the previous profile when it stops.")
        self.auto_spotify_switch.setChecked(bool(self.settings.get("auto_switch_spotify", False)))
        self.auto_spotify_switch.toggled.connect(self._auto_spotify_switch_changed)
        self.start_with_windows = QCheckBox("Start with Windows")
        self.start_with_windows.setToolTip("Create/remove a Startup shortcut so AudioLab opens when you sign in.")
        self.start_with_windows.setChecked(is_startup_enabled())
        self.start_with_windows.toggled.connect(self._start_with_windows_changed)
        self.native_bridge = QCheckBox("Native engine export (dev)")
        self.native_bridge.setToolTip("Write the validated native-engine.json contract for the in-development native Windows engine.")
        self.native_bridge.setChecked(native_bridge_enabled(self.settings))
        self.native_bridge.toggled.connect(self._native_bridge_changed)
        for w in (self.auto_apply_apo, self.auto_game_switch, self.auto_spotify_switch,
                  self.start_with_windows, self.native_bridge):
            options_row.addWidget(w)
        if self._pipewire:
            # Windows-only options: the engine itself autostarts as a systemd
            # user service, and the native-engine JSON contract is for Windows.
            self.start_with_windows.setVisible(False)
            self.native_bridge.setVisible(False)
        else:
            # Spotify switching reads MPRIS over the session D-Bus (Linux only).
            self.auto_spotify_switch.setVisible(False)
        options_row.addStretch(1)
        layout.addWidget(options)

        automation = QFrame()
        automation_layout = _compact_layout(QVBoxLayout(automation), (4, 0, 4, 0), 2)
        self.game_status = _wrapped_label("Automatic game switching is off.", muted=True)
        self.game_status.setStyleSheet(f"color: {self._theme['muted']}; font-size: 12px;")
        automation_layout.addWidget(self.game_status)

        self.game_profiles_status = _wrapped_label("", muted=True)
        self.game_profiles_status.setStyleSheet(f"color: {self._theme['muted']}; font-size: 12px;")
        automation_layout.addWidget(self.game_profiles_status)
        self._refresh_game_profiles_status()

        self.spotify_status = _wrapped_label("Automatic Spotify switching is off.", muted=True)
        self.spotify_status.setStyleSheet(f"color: {self._theme['muted']}; font-size: 12px;")
        self.spotify_status.setVisible(self._pipewire)
        automation_layout.addWidget(self.spotify_status)
        layout.addWidget(automation)

        layout.addWidget(self.stack, 1)

        actions = QHBoxLayout()
        actions.setSpacing(4)
        save = QPushButton("Save profile")
        save.clicked.connect(self.save_profile)
        revert = QPushButton("Revert unsaved changes")
        revert.setToolTip("Reload this profile from the last saved copy on this PC.")
        revert.clicked.connect(self.revert_profile)
        export_profile = QPushButton("Export profile...")
        export_profile.setToolTip("Save this profile as a JSON file you can back up or share.")
        export_profile.clicked.connect(self.export_profile_json)
        import_profile = QPushButton("Import profile...")
        import_profile.setToolTip("Load a profile JSON file exported by AudioLab.")
        import_profile.clicked.connect(self.import_profile_json)
        export = QPushButton("Export APO config...")
        export.clicked.connect(self.export_apo)
        if self._pipewire:
            export.setVisible(False)
        export_native = QPushButton("Export native config")
        export_native.clicked.connect(self.export_native_config)
        about = QPushButton("About")
        about.clicked.connect(self._show_about)
        self.dirty_label = QLabel("Unsaved changes")
        self.dirty_label.setVisible(False)
        self.dirty_label.setToolTip(
            "This profile has slider or setting changes that are not saved yet. Click Save profile "
            "(Ctrl+S) to keep them; automatic game/Spotify switching pauses until you save or revert.")
        actions.addWidget(self.dirty_label)
        actions.addWidget(save)
        actions.addWidget(export_profile)
        actions.addWidget(import_profile)
        actions.addWidget(export)
        actions.addWidget(export_native)
        actions.addStretch(1)
        actions.addWidget(about)
        layout.addLayout(actions)
        self._update_dirty_indicator()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        scroll.setWidget(root)
        self.scroll = scroll
        self.setCentralWidget(scroll)
        self.apo_apply_timer = QTimer(self)
        self.apo_apply_timer.setSingleShot(True)
        self.apo_apply_timer.setInterval(500)
        self.apo_apply_timer.timeout.connect(self._apply_pending_auto_apo)
        self.game_timer = QTimer(self)
        self.game_timer.setInterval(3000)
        self.game_timer.timeout.connect(self._poll_game_profiles)
        self.spotify_timer = QTimer(self)
        self.spotify_timer.setInterval(3000)
        self.spotify_timer.timeout.connect(self._poll_spotify_profile)
        self._setup_tray()
        self._setup_shortcuts()
        self._refresh_apo_devices()
        if self.auto_game_switch.isChecked():
            self.game_timer.start()
            self.game_status.setText("Watching for saved game profiles...")
        if self._pipewire and self.auto_spotify_switch.isChecked():
            self.spotify_timer.start()
            self.spotify_status.setText("Watching Spotify playback...")
        self.status_timer = QTimer(self)
        self.status_timer.setInterval(5000)
        self.status_timer.timeout.connect(self._refresh_apo_status)
        self.status_timer.start()
        self._refresh_apo_status()
        if self._pipewire:
            # AudioLab can be closed/restarted while the engine keeps running on a
            # profile: show what the engine is actually running, not a flat default.
            self._sync_editor_with_engine()
        QTimer.singleShot(1200, self._check_stale_measurement)

    def _sync_nav_buttons(self, _index=None):
        if not hasattr(self, "nav_buttons"):
            return
        current = self.stack.currentIndex()
        for button, index in self.nav_buttons:
            button.blockSignals(True)
            button.setChecked(index == current)
            button.blockSignals(False)

    def _migrate_legacy_game_rules(self):
        """One-time move of saved per-headset game profiles into shared rules."""
        rules, remaining, migrated = migrate_legacy_game_profiles(self.profiles, self.game_rules)
        if not migrated:
            return
        try:
            backup = self.store.path.with_name("profiles-pre-game-rules.json")
            if self.store.path.exists() and not backup.exists():
                shutil.copy2(self.store.path, backup)
        except OSError:
            pass
        self.profiles = remaining
        self.game_rules = rules
        try:
            self.store.save(self.profiles)
            self._profiles_stamp = self.store.stamp()
            self.rule_store.save(self.game_rules)
        except OSError:
            pass

    def _current_profile(self):
        device_id = self.device.currentData() if hasattr(self, "device") else HEADPHONES[0].id
        return next((p for p in self.profiles if p.device_id == device_id), EqualizerProfile("Default", device_id))

    def _device_changed(self, _index):
        old_device = getattr(self.profile, "device_id", None) if getattr(self, "profile", None) else None
        new_device = self.device.currentData()
        if (old_device and new_device and new_device != old_device
                and self._has_unsaved_changes()
                and not self._confirm_leave_unsaved("switch headsets")):
            index = self.device.findData(old_device)
            if index >= 0:
                self.device.blockSignals(True)
                self.device.setCurrentIndex(index)
                self.device.blockSignals(False)
            return
        self._return_profile = None
        self._active_game_profile = None
        self._active_game_rule = None
        self._active_game_focused = False
        self._spotify_return_profile = None
        self._active_spotify_profile = None
        self._bypass_restore_profile = None
        if hasattr(self, "bypass_btn"):
            self.bypass_btn.setText("Bypass EQ")
        self.profile = self._current_profile()
        self._refresh_profile_choices(self.profile.name)
        if hasattr(self, "preset_pick"):
            self._refresh_preset_choices()
        self._load_profile_into_ui(self.profile)
        self._sync_pipewire_output_to_device(self.device.currentData())
        if hasattr(self, "game_timer") and self.game_timer.isActive():
            self._poll_game_profiles()

    def _matching_output_device(self, device_id: str | None) -> dict | None:
        headphone = next((h for h in HEADPHONES if h.id == device_id), None)
        if headphone is None:
            return None
        try:
            devices = pipewire_backend.list_output_devices()
        except Exception:
            return None
        for device in devices or []:
            if not isinstance(device, dict) or not device.get("name"):
                continue
            if headphone.output_matches(str(device.get("description") or ""), str(device["name"])):
                return device
        return None

    def _sync_pipewire_output_to_device(self, device_id: str | None):
        """Point AudioLab's output at the sink that belongs to the selected headset."""
        if not self._pipewire:
            return
        device = self._matching_output_device(device_id)
        if device is None:
            name = next((h.name for h in HEADPHONES if h.id == device_id), str(device_id))
            self._refresh_pipewire_status(
                f"No output device found for {name} - connect it, then click Apply")
            return
        sink = str(device["name"])
        label = str(device.get("description") or sink)
        self._pw_user_target = sink
        self._pw_device_signature = None
        status = self._last_pipewire_status or {}
        if status.get("running"):
            if hasattr(self, "_cancel_ab_test_for_user_action"):
                self._cancel_ab_test_for_user_action()
            self._apply_pipewire(
                announce=False, profile=self.profile, target_sink=sink,
                message=f"Output switched to {label}")
        else:
            self._refresh_pipewire_status(f"Output device set to {label} - click Apply to use it")

    def _refresh_profile_choices(self, selected_name):
        self.profile_choice.blockSignals(True)
        self.profile_choice.clear()
        choices = [p for p in self.profiles if p.device_id == self.device.currentData()]
        if not choices:
            choices = [self.profile]
        for profile in choices:
            self.profile_choice.addItem(profile.name, profile)
        index = next((i for i in range(self.profile_choice.count())
                      if self.profile_choice.itemText(i) == selected_name), 0)
        self.profile_choice.setCurrentIndex(index)
        self.profile_choice.blockSignals(False)
        self._refresh_game_profiles_status()

    def _refresh_preset_choices(self, selected: str | None = None):
        if not hasattr(self, "preset_pick"):
            return
        previous = selected or self.preset_pick.currentData()
        self.preset_pick.blockSignals(True)
        self.preset_pick.clear()
        for preset_id, label in list_preset_names(self.device.currentData()):
            self.preset_pick.addItem(label, preset_id)
        index = self.preset_pick.findData(previous)
        self.preset_pick.setCurrentIndex(index if index >= 0 else 0)
        self.preset_pick.blockSignals(False)

    def _profile_changed(self, index):
        profile = self.profile_choice.itemData(index)
        if profile is None:
            return
        if (self._is_same_profile(profile, self.profile)
                and profile.to_dict() == self.profile.to_dict()):
            return
        if self._has_unsaved_changes() and not self._confirm_leave_unsaved("switch profiles"):
            self._select_profile_in_combo(self.profile.name)
            return
        if self._bypass_restore_profile is not None:
            self._bypass_restore_profile = None
            if hasattr(self, "bypass_btn"):
                self.bypass_btn.setText("Bypass EQ")
        self._load_profile_into_ui(profile, status=f"Profile selected: {profile.name}")

    def _make_status_icon(self, color: str) -> QIcon:
        pixmap = QPixmap(32, 32)
        pixmap.fill(Qt.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setBrush(QColor(color))
        painter.setPen(Qt.NoPen)
        painter.drawEllipse(4, 4, 24, 24)
        painter.end()
        return QIcon(pixmap)

    def _set_status_indicator(self, level: str, text: str):
        colors = {
            "ready": ("#1f7a1f", "#e8f5e9", "#1b5e20"),
            "warn": ("#b26a00", "#fff8e1", "#7a4a00"),
            "error": ("#b3261e", "#fdecea", "#7f1d1d"),
        }
        dot, bg, fg = colors.get(level, colors["warn"])
        self.apo_status.setText(text)
        self.apo_status.setStyleSheet(
            f"padding: 6px 8px; border-radius: 4px; background: {bg}; color: {fg}; border: 1px solid {dot};")
        if hasattr(self, "troubleshoot_status"):
            self.troubleshoot_status.setText(text)
        icon = self._make_status_icon(dot)
        if hasattr(self, "tray") and self.tray is not None:
            self.tray.setIcon(icon)
            self.tray.setToolTip(f"AudioLab - {text}")
        # Keep the branded window icon; status is visible in the status bar and tray tooltip.
        app_icon = self._app_icon_path()
        self.setWindowIcon(QIcon(str(app_icon)) if app_icon else icon)

    def _fit_to_screen(self):
        """Size the window to the available screen; the scroll area handles overflow."""
        screen = QApplication.primaryScreen()
        if screen is None:
            self.resize(900, 650)
            return
        available = screen.availableGeometry()
        width = max(520, min(1040, available.width() - 80))
        height = max(420, min(780, available.height() - 80))
        self.resize(width, height)
        self.setMinimumSize(min(560, width), min(420, height))

    def _app_icon_path(self) -> Path | None:
        candidates = []
        bundle_root = getattr(sys, "_MEIPASS", "")
        if getattr(sys, "frozen", False) and bundle_root:
            candidates.append(Path(bundle_root) / "assets" / "audiolab.ico")
        candidates.extend([
            Path(__file__).resolve().parents[3] / "assets" / "audiolab.ico",
            Path.cwd() / "assets" / "audiolab.ico",
        ])
        if getattr(sys, "frozen", False):
            candidates.append(Path(sys.executable).resolve().parent / "assets" / "audiolab.ico")
        for candidate in candidates:
            if candidate.exists():
                return candidate
        return None

    def _setup_shortcuts(self):
        QShortcut(QKeySequence('Ctrl+B'), self, activated=self._toggle_bypass)
        QShortcut(QKeySequence('Ctrl+S'), self, activated=self.save_profile)
        QShortcut(QKeySequence('Ctrl+M'), self, activated=self._measure_apo_effect)

    def _troubleshooting_page(self):
        page = QWidget()
        layout = _compact_layout(QVBoxLayout(page), (0, 4, 0, 0), 8)
        layout.addWidget(_wrapped_label(
            "Use these tools when AudioLab looks connected but you cannot hear a difference, "
            + ("or when PipeWire is sending audio to a different output device." if self._pipewire
               else "or when Windows is using a different output device."),
            muted=True,
        ))

        if self._pipewire:
            # APO device patterns do not exist on Linux; show the PipeWire
            # engine files instead (and never create the APO-only widgets).
            layout.addWidget(self._pipewire_engine_box())
        else:
            target_box = QGroupBox("Output device targeting")
            target_layout = _compact_layout(QVBoxLayout(target_box), (12, 8, 12, 8), 6)
            target_layout.addWidget(_wrapped_label(
                "AudioLab writes its EQ for a specific APO device pattern. Pick the actual Windows output "
                "you listen to. Leave blank only when you intentionally want the headset default pattern.",
                muted=True,
            ))
            target_row = QHBoxLayout()
            target_row.setSpacing(6)
            target_row.addWidget(QLabel("APO target device pattern"))
            self.apo_target_pattern = QLineEdit()
            self.apo_target_pattern.setPlaceholderText("Blank = headset default. Pick the actual output device for best accuracy.")
            self.apo_target_pattern.setText(getattr(self.profile, "apo_device_pattern", ""))
            self.apo_target_pattern.editingFinished.connect(self._apo_target_pattern_changed)
            target_row.addWidget(self.apo_target_pattern, 2)
            target_layout.addLayout(target_row)
            pick_row = QHBoxLayout()
            pick_row.setSpacing(6)
            self.apo_device_pick = QComboBox()
            self.apo_device_pick.setMinimumWidth(200)
            self.apo_device_pick.currentIndexChanged.connect(self._apo_device_pick_changed)
            refresh_devices = QPushButton("Refresh devices")
            refresh_devices.clicked.connect(self._refresh_apo_devices)
            sound_settings = QPushButton("Windows sound settings")
            sound_settings.setToolTip("Open Windows Sound settings to choose the device you actually listen on.")
            sound_settings.clicked.connect(self._open_sound_settings)
            pick_row.addWidget(self.apo_device_pick, 2)
            pick_row.addWidget(refresh_devices)
            pick_row.addWidget(sound_settings)
            target_layout.addLayout(pick_row)
            layout.addWidget(target_box)

        verify_box = QGroupBox("Verify / diagnostics")
        verify_layout = _compact_layout(QVBoxLayout(verify_box), (12, 8, 12, 8), 6)
        verify_actions = QGridLayout()
        verify_actions.setHorizontalSpacing(6)
        verify_actions.setVerticalSpacing(6)
        if self._pipewire:
            measure_item = (
                "Measure effect (tone)",
                "Play a 1 kHz tone and measure whether AudioLab's engine changes it. Shows PASS/FAIL (about 8 seconds).",
                self._measure_pipewire_effect,
            )
        else:
            measure_item = (
                "Measure APO effect",
                "Play a 1 kHz tone and capture loopback to measure PASS/FAIL.",
                self._measure_apo_effect,
            )
        verify_items = [
            ("Check audio is affected", "Run connection/config checks for the current profile.", self._show_diagnostics),
            ("A/B test sound (obvious)", "Play a loud/quiet 1 kHz test tone through the EQ engine, then click again to restore.", self._toggle_ab_test),
            measure_item,
        ]
        verify_items += [
            ("Measurement history", "Show saved measurement results for this PC.", self._show_measurement_history),
            ("Copy diagnostics", "Copy detailed diagnostics to the clipboard.", self._copy_diagnostics),
            ("Export diagnostics report...", "Save diagnostics + status + recent measurements as a JSON report.", self._export_diagnostics_report),
            ("Refresh status", f"Refresh {self._backend_name} status and device information.", lambda: self._refresh_apo_status()),
        ]
        for position, (text, tip, handler) in enumerate(verify_items):
            button = QPushButton(text)
            button.setToolTip(tip)
            button.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            button.clicked.connect(handler)
            verify_actions.addWidget(button, position // 2, position % 2)
            if text == "A/B test sound (obvious)":
                self.ab_test_btn = button
            if text.startswith("Measure "):
                self.measure_btn_trouble = button
            if text == "Measurement history":
                self.history_btn = button
        verify_actions.setColumnStretch(0, 1)
        verify_actions.setColumnStretch(1, 1)
        if hasattr(self, '_measure_buttons') and hasattr(self, "measure_btn_trouble"):
            self._measure_buttons.append(self.measure_btn_trouble)
        verify_layout.addLayout(verify_actions)
        self.ab_test_label = _wrapped_label("")
        self.ab_test_label.setStyleSheet("color: #8a2b00; font-weight: 600;")
        verify_layout.addWidget(self.ab_test_label)
        layout.addWidget(verify_box)

        if not self._pipewire:
            config_box = QGroupBox("Equalizer APO files")
            config_layout = _compact_layout(QHBoxLayout(config_box), (12, 8, 12, 8), 6)
            open_config = QPushButton("Open APO config")
            open_config.clicked.connect(self._open_apo_config)
            open_editor = QPushButton("Open APO Editor")
            open_editor.clicked.connect(self._open_apo_editor)
            config_layout.addWidget(open_config)
            config_layout.addWidget(open_editor)
            config_layout.addStretch(1)
            layout.addWidget(config_box)

        details_box = QGroupBox("Status details")
        details_layout = _compact_layout(QVBoxLayout(details_box), (12, 8, 12, 8), 6)
        self.troubleshoot_status = _wrapped_label("", muted=True)
        details_layout.addWidget(self.troubleshoot_status)
        self.diag_details = QPlainTextEdit()
        self.diag_details.setReadOnly(True)
        self.diag_details.setMinimumHeight(190)
        self.diag_details.setPlaceholderText(
            "Click 'Check audio is affected' for connection checks, or 'Measure effect (tone)' to play a 1 kHz "
            "tone and get a measured PASS/FAIL. The latest result is also shown in the Status box at the top.")
        details_layout.addWidget(self.diag_details)
        layout.addWidget(details_box)
        layout.addStretch(1)
        return page

    def _pipewire_engine_box(self) -> QGroupBox:
        box = QGroupBox("AudioLab PipeWire engine")
        box_layout = _compact_layout(QVBoxLayout(box), (12, 8, 12, 8), 6)
        info = _wrapped_label(
            "AudioLab runs its EQ as a PipeWire filter-chain engine inside a systemd user service "
            f"({pipewire_backend.ENGINE_UNIT_NAME}). Applying a profile makes 'AudioLab Equalizer' "
            f"({pipewire_backend.ENGINE_INPUT_NODE}) the default output; Bypass EQ stops the engine, "
            "disables the service, and returns audio straight to your device.",
            muted=True,
        )
        box_layout.addWidget(info)
        device_row = QHBoxLayout()
        device_row.setSpacing(6)
        device_row.addWidget(QLabel("Output device:"))
        self.pw_output_combo = QComboBox()
        self.pw_output_combo.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        self.pw_output_combo.setMinimumContentsLength(24)
        self.pw_output_combo.setToolTip(
            "The device AudioLab's EQ plays to (normally your headset). Changing it while the engine is "
            "running moves the EQ output to that device immediately.")
        self.pw_output_combo.currentIndexChanged.connect(self._pw_output_selected)
        self.pw_output_refresh = QPushButton("Refresh devices")
        self.pw_output_refresh.setToolTip("Re-scan the output devices visible to PipeWire.")
        self.pw_output_refresh.clicked.connect(self._refresh_pw_output_devices_now)
        device_row.addWidget(self.pw_output_combo, 1)
        device_row.addWidget(self.pw_output_refresh)
        box_layout.addLayout(device_row)
        self.pw_paths_label = _wrapped_label("")
        self.pw_paths_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        box_layout.addWidget(self.pw_paths_label)
        # Shows when the running engine drifted from the expected audio path
        # (missing nodes, wrong output link, default sink changed, ...).
        self.pw_drift_label = _wrapped_label("")
        self.pw_drift_label.setStyleSheet(f"color: {self._theme['warning']}; font-weight: 600;")
        self.pw_drift_label.setVisible(False)
        box_layout.addWidget(self.pw_drift_label)
        row = QGridLayout()
        row.setHorizontalSpacing(6)
        row.setVerticalSpacing(6)
        open_folder = QPushButton("Open engine folder")
        open_folder.setToolTip("Open the folder with the generated filter-chain config, state and engine log.")
        open_folder.clicked.connect(self._open_engine_folder)
        reapply = QPushButton("Re-apply current profile")
        reapply.setToolTip(
            "Repair a drifted audio path: reapply the current profile and restore the expected routing.")
        reapply.clicked.connect(self.apply_to_apo)
        self.pw_reapply_btn = reapply
        move_apps = QPushButton("Move playing apps to AudioLab Equalizer")
        move_apps.setToolTip(
            "Re-route apps that are still playing to another output device (for example an old Easy Effects "
            "sink or HDMI) so they go through AudioLab's Equalizer sink.")
        move_apps.clicked.connect(self._move_streams_to_audiolab)
        row.addWidget(open_folder, 0, 0)
        row.addWidget(reapply, 0, 1)
        row.addWidget(move_apps, 1, 0, 1, 2)
        row.setColumnStretch(0, 1)
        row.setColumnStretch(1, 1)
        box_layout.addLayout(row)

        spotify_box = QGroupBox("Spotify auto-switch profile tags")
        spotify_layout = _compact_layout(QVBoxLayout(spotify_box), (12, 8, 12, 8), 6)
        spotify_hint = _wrapped_label(
            "While Spotify plays, the profile tagged below is applied automatically; an artist match wins "
            "over the plain Spotify tag. Tags belong to the current profile - click Save profile after changing them.",
            muted=True,
        )
        spotify_layout.addWidget(spotify_hint)
        self.spotify_profile_check = QCheckBox("Use the current EQ profile while Spotify plays")
        self.spotify_profile_check.toggled.connect(self._spotify_tag_changed)
        spotify_layout.addWidget(self.spotify_profile_check)
        self.spotify_artists_edit = QLineEdit()
        self.spotify_artists_edit.setPlaceholderText("Artists for this profile (comma-separated, optional), e.g. The Weeknd, Daft Punk")
        self.spotify_artists_edit.textEdited.connect(self._spotify_artists_changed)
        spotify_layout.addWidget(self.spotify_artists_edit)
        box_layout.addWidget(spotify_box)
        self._sync_spotify_controls()
        return box

    def _sync_spotify_controls(self):
        if not hasattr(self, "spotify_profile_check"):
            return
        self.spotify_profile_check.blockSignals(True)
        self.spotify_profile_check.setChecked(bool(getattr(self.profile, "spotify_profile", False)))
        self.spotify_profile_check.blockSignals(False)
        self.spotify_artists_edit.blockSignals(True)
        self.spotify_artists_edit.setText(", ".join(getattr(self.profile, "spotify_artists", []) or []))
        self.spotify_artists_edit.blockSignals(False)

    def _spotify_tag_changed(self, checked):
        self.profile.spotify_profile = bool(checked)
        self._update_dirty_indicator()

    def _spotify_artists_changed(self, text):
        self.profile.spotify_artists = split_artists(text)
        self._update_dirty_indicator()

    def _open_engine_folder(self):
        folder = pipewire_backend.engine_config_path().parent
        folder.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))
        self._refresh_pipewire_status(f"Opened engine folder: {folder}")

    def _pw_selected_output(self) -> str | None:
        combo = getattr(self, "pw_output_combo", None)
        if combo is None or combo.count() == 0:
            return None
        data = combo.currentData()
        return str(data) if data else None

    def _refresh_pw_output_devices_now(self):
        try:
            status = pipewire_backend.get_pipewire_status()
        except Exception:
            status = self._last_pipewire_status or {}
        self._refresh_pipewire_devices(status)
        self._refresh_pipewire_status()

    def _refresh_pipewire_devices(self, status: dict | None = None):
        """Keep the output-device picker in sync with PipeWire's sinks."""
        combo = getattr(self, "pw_output_combo", None)
        if combo is None:
            return
        status = status if status is not None else (self._last_pipewire_status or {})
        try:
            raw_devices = pipewire_backend.list_output_devices()
        except Exception:
            raw_devices = []
        devices = [d for d in (raw_devices or []) if isinstance(d, dict) and d.get("name")]
        names = [str(d["name"]) for d in devices]
        running = bool(status.get("running"))
        target = status.get("target_sink") if running else None
        if not target and self._pw_user_target:
            # Keep showing the previously chosen target even if it is
            # disconnected; never silently fall back to whichever sink is first
            # in PipeWire's list (that could apply EQ to the wrong device).
            target = self._pw_user_target
        if not target:
            target = next((str(d["name"]) for d in devices if d.get("is_default")), None)
        if not target and names:
            target = names[0]
        signature = (
            tuple((str(d["name"]), str(d.get("description") or d["name"])) for d in devices),
            target,
        )
        if signature != self._pw_device_signature:
            self._pw_device_signature = signature
            combo.blockSignals(True)
            combo.clear()
            for device in devices:
                name = str(device["name"])
                combo.addItem(str(device.get("description") or name), name)
                combo.setItemData(combo.count() - 1, name, Qt.ToolTipRole)
            if target and target not in names:
                combo.addItem(f"(not connected) {target}", target)
            index = combo.findData(target) if target else -1
            combo.setCurrentIndex(index if index >= 0 else (0 if combo.count() else -1))
            combo.blockSignals(False)
        if target:
            self._pw_user_target = target

    def _pw_output_selected(self, index: int):
        combo = getattr(self, "pw_output_combo", None)
        if combo is None:
            return
        name = combo.itemData(index)
        if not name:
            return
        name = str(name)
        label = combo.itemText(index)
        self._pw_user_target = name
        self._pw_device_signature = None
        status = self._last_pipewire_status or {}
        if status.get("running"):
            # Move the running engine's output to the chosen device right away.
            self._cancel_ab_test_for_user_action()
            self._apply_pipewire(announce=False, target_sink=name, message=f"Output device set to {label}")
        else:
            self._refresh_pipewire_status(f"Output device set to {label} - click Apply to use it")

    def _move_streams_to_audiolab(self):
        """Re-route apps that still play to another sink through AudioLab's EQ."""
        try:
            result = pipewire_backend.move_streams_to_audiolab()
        except Exception as error:
            self._refresh_pipewire_status()
            self._set_persistent_status("error", f"Move apps failed: {error}")
            return
        moved = [str(name) for name in (result.get("moved") or [])]
        failed = [item for item in (result.get("failed") or []) if isinstance(item, dict)]
        problems = "; ".join(
            f"{item.get('name', 'stream')} ({item.get('error', 'failed')})" for item in failed
        )
        self._refresh_pipewire_status()
        if moved:
            summary = "Moved through AudioLab Equalizer: " + ", ".join(moved)
            if problems:
                summary += f" | could not move: {problems}"
            self._set_persistent_status("warn" if problems else "ready", summary)
        elif problems:
            self._set_persistent_status("error", f"Move apps failed: {problems}")
        else:
            self._set_persistent_status(
                "ready", "No playing apps needed moving - playback is already going through AudioLab Equalizer.")

    def _recover_pipewire_output(self):
        """Re-apply the running profile after its output device (e.g. USB dongle) returned."""
        if self._pw_recovering:
            return
        status = self._last_pipewire_status or {}
        target = status.get("target_sink")
        if not target:
            return
        profile = None
        profile_dict = status.get("profile_dict")
        if isinstance(profile_dict, dict):
            try:
                profile = EqualizerProfile.from_dict(profile_dict)
            except (KeyError, TypeError, ValueError):
                profile = None
        profile = profile or self.profile
        self._pw_recovering = True
        ok = False
        try:
            ok = self._apply_pipewire(
                announce=False, profile=profile, target_sink=str(target),
                message=f"Output device reconnected - re-applied {profile.name}",
            )
        finally:
            self._pw_recovering = False
        if not ok:
            # Try again on the next status check (the device may still be settling).
            self._pw_target_missing = True

    def _sync_editor_with_engine(self):
        """Load the profile the engine is actually running into the editor (startup)."""
        status = self._last_pipewire_status or {}
        if not status.get("running"):
            return
        profile = None
        profile_dict = status.get("profile_dict")
        if isinstance(profile_dict, dict):
            try:
                profile = EqualizerProfile.from_dict(profile_dict)
            except (KeyError, TypeError, ValueError):
                profile = None
        if profile is None and status.get("profile"):
            profile = next((p for p in self.profiles if p.name == status["profile"]), None)
        if profile is None:
            return
        device_index = self.device.findData(profile.device_id)
        if device_index >= 0:
            self.device.blockSignals(True)
            self.device.setCurrentIndex(device_index)
            self.device.blockSignals(False)
        self._bypass_restore_profile = None
        if hasattr(self, "bypass_btn"):
            self.bypass_btn.setText("Bypass EQ")
        self._return_profile = None
        self._active_game_profile = None
        self._active_game_rule = None
        self._active_game_focused = False
        self._spotify_return_profile = None
        self._active_spotify_profile = None
        if hasattr(self, "preset_pick"):
            self._refresh_preset_choices()
        self._load_profile_into_ui(profile)

    def _setup_tray(self):
        self.tray = None
        icon_path = self._app_icon_path()
        if icon_path:
            self.setWindowIcon(QIcon(str(icon_path)))
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        icon = QIcon(str(icon_path)) if icon_path else self._make_status_icon("#b26a00")
        self.tray = QSystemTrayIcon(icon, self)
        self.tray.setToolTip("AudioLab")
        menu = QMenu(self)
        show_action = QAction("Show AudioLab", self)
        show_action.triggered.connect(self._show_from_tray)
        apply_action = QAction(f"Apply to {self._backend_name}", self)
        apply_action.triggered.connect(self.apply_to_apo)
        self.tray_bypass_action = QAction("Bypass / Restore EQ", self)
        self.tray_bypass_action.triggered.connect(self._toggle_bypass)
        refresh_action = QAction(f"Refresh {self._backend_name} status", self)
        refresh_action.triggered.connect(lambda: self._refresh_apo_status())
        copy_diag_action = QAction("Copy diagnostics", self)
        copy_diag_action.triggered.connect(self._copy_diagnostics)
        export_diag_action = QAction("Export diagnostics report...", self)
        export_diag_action.triggered.connect(self._export_diagnostics_report)
        open_sound_action = QAction("Open Windows sound settings", self)
        open_sound_action.triggered.connect(self._open_sound_settings)
        open_config_action = QAction("Open APO config folder", self)
        open_config_action.triggered.connect(self._open_apo_config)
        open_editor_action = QAction("Open APO Editor/Configurator", self)
        open_editor_action.triggered.connect(self._open_apo_editor)
        quit_action = QAction("Quit", self)
        quit_action.triggered.connect(QApplication.instance().quit)

        self.tray_profiles_menu = menu.addMenu("Profiles")
        self.tray_presets_menu = menu.addMenu("Presets")
        menu.addSeparator()
        menu.addAction(show_action)
        menu.addAction(apply_action)
        menu.addAction(self.tray_bypass_action)
        menu.addAction(refresh_action)
        menu.addAction(copy_diag_action)
        menu.addAction(export_diag_action)
        if not self._pipewire:
            menu.addSeparator()
            menu.addAction(open_sound_action)
            menu.addAction(open_config_action)
            menu.addAction(open_editor_action)
        menu.addSeparator()
        menu.addAction(quit_action)
        self.tray.setContextMenu(menu)
        menu.aboutToShow.connect(self._refresh_tray_profile_menu)
        self.tray.activated.connect(self._tray_activated)
        self.tray.show()

    def bring_to_front(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()
        try:
            self.setWindowState((self.windowState() & ~Qt.WindowMinimized) | Qt.WindowActive)
        except Exception:
            pass

    def _on_instance_connection(self):
        server = getattr(self, "_instance_server", None)
        if server is None:
            return
        while server.hasPendingConnections():
            sock = server.nextPendingConnection()
            if sock is None:
                continue
            self.bring_to_front()
            try:
                sock.disconnectFromServer()
            except Exception:
                pass
            sock.deleteLater()

    def _show_from_tray(self):
        self.bring_to_front()

    def _refresh_tray_profile_menu(self):
        if not hasattr(self, "tray_profiles_menu"):
            return
        self.tray_profiles_menu.clear()
        device_id = self.device.currentData() if hasattr(self, "device") else getattr(self.profile, "device_id", None)
        device_name = self.device.currentText() if hasattr(self, "device") else str(device_id)
        header = self.tray_profiles_menu.addAction(f"Device: {device_name}")
        header.setEnabled(False)
        active = self.tray_profiles_menu.addAction(f"Active: {self.profile.name}")
        active.setEnabled(False)
        self.tray_profiles_menu.addSeparator()
        profiles = [p for p in self.profiles if p.device_id == device_id]
        if not profiles:
            empty = self.tray_profiles_menu.addAction("No saved profiles for this device")
            empty.setEnabled(False)
        else:
            shown = profiles[:25]
            for profile in shown:
                action = self.tray_profiles_menu.addAction(profile.name)
                action.setCheckable(True)
                action.setChecked(self._is_same_profile(profile, self.profile))
                action.triggered.connect(lambda checked=False, p=profile: self._tray_apply_profile(p))
            if len(profiles) > len(shown):
                more = self.tray_profiles_menu.addAction(f"... {len(profiles) - len(shown)} more (use app Profiles list)")
                more.setEnabled(False)
        self.tray_profiles_menu.addSeparator()
        save_action = self.tray_profiles_menu.addAction("Save current profile")
        save_action.triggered.connect(self.save_profile)

        self.tray_presets_menu.clear()
        presets = list_presets_for_device(device_id)
        pheader = self.tray_presets_menu.addAction(f"Device: {device_name}")
        pheader.setEnabled(False)
        if not presets:
            empty = self.tray_presets_menu.addAction("No presets for this device")
            empty.setEnabled(False)
            return
        shown_presets = presets[:25]
        for preset in shown_presets:
            action = self.tray_presets_menu.addAction(preset.name)
            action.setCheckable(True)
            action.setChecked(self.profile.name == preset.name and self.profile.source == preset.source)
            action.triggered.connect(lambda checked=False, p=preset: self._tray_apply_preset(p))
        if len(presets) > len(shown_presets):
            more = self.tray_presets_menu.addAction(f"... {len(presets) - len(shown_presets)} more")
            more.setEnabled(False)

    def _tray_apply_profile(self, profile):
        self._bypass_restore_profile = None
        if hasattr(self, "bypass_btn"):
            self.bypass_btn.setText("Bypass EQ")
        self._load_profile_into_ui(deepcopy(profile), status=f"Profile selected: {profile.name}")
        self.apply_to_apo()

    def _tray_apply_preset(self, preset):
        profile = deepcopy(preset)
        profile.apo_device_pattern = getattr(self.profile, "apo_device_pattern", "")
        self._bypass_restore_profile = None
        if hasattr(self, "bypass_btn"):
            self.bypass_btn.setText("Bypass EQ")
        self._load_profile_into_ui(profile, status=f"Preset loaded: {profile.name}")
        self.apply_to_apo()

    def _tray_activated(self, reason):
        if reason == QSystemTrayIcon.Trigger:
            self._show_from_tray()

    def closeEvent(self, event):
        if hasattr(self, "visualizer_page"):
            self.visualizer_page.shutdown()
        if hasattr(self, "tray") and self.tray is not None and self.tray.isVisible():
            self.hide()
            self.tray.showMessage("AudioLab", "AudioLab is still running in the system tray.",
                                  QSystemTrayIcon.Information, 2500)
            event.ignore()
            return
        super().closeEvent(event)

    def _show_about(self):
        if self._pipewire:
            status = pipewire_backend.get_pipewire_status()
            QMessageBox.information(
                self,
                "About AudioLab",
                f"AudioLab {__version__}\n\n"
                f"Backend: PipeWire filter-chain engine ({'running' if status.get('running') else 'stopped'})\n"
                f"Mode: {'systemd user service' if status.get('mode') == 'service' else 'child process'}\n"
                f"EQ sink: {pipewire_backend.ENGINE_INPUT_NODE} (\"AudioLab Equalizer\")\n"
                f"Config: {status.get('config_path')}\n\n"
                "The engine runs system-wide without root: apps play into AudioLab Equalizer, the engine "
                "applies your EQ and sends the result to your output device.\n\n"
                "Use Bypass EQ / Restore EQ to compare with and without processing."
            )
            return
        status = get_apo_status()
        cfg = status.get("config_path") or "not found"
        managed = status.get("managed_file_path") or "n/a"
        QMessageBox.information(
            self,
            "About AudioLab",
            f"AudioLab {__version__}\n\n"
            f"APO config: {cfg}\n"
            f"Managed include: {managed}\n\n"
            "Equalizer APO bridge is active for personal-use mode. Custom native APO/engine is the long-term path.\n\n"
            "Use 'Measure APO effect' to prove the bridge is working: it plays a 1 kHz tone, "
            "captures the target endpoint's loopback, and compares quiet vs. loud EQ."
        )

    def _pipewire_diagnostics_text(self) -> tuple[str, bool]:
        diag = pipewire_backend.diagnose_pipewire()
        status = diag["status"]
        version_text = " ".join(str(diag.get("pipewire_version") or "version unknown").split())
        lines = [
            f"Version: {__version__}",
            f"Backend: PipeWire ({version_text})",
            f"Profile: {self.profile.name} ({self.profile.device_id})",
            f"Engine: {'running' if status.get('running') else 'stopped'} | mode: {status.get('mode')} | pid: {status.get('pid')}",
            f"User service: available={status.get('service_available')} active={status.get('service_active')} enabled={status.get('service_enabled')}",
            f"Default output: {status.get('default_sink') or 'unknown'}",
            f"Engine output target: {status.get('target_sink') or 'n/a'}",
            f"AudioLab sink is default: {status.get('is_default_sink')}",
            f"Config: {status.get('config_path')}",
            f"Log: {status.get('log_path')}",
            f"Unit: {status.get('unit_path')}",
        ]
        if status.get("error"):
            lines.append(f"Error: {status['error']}")
        lines.append("")
        for name, path in diag["tools"].items():
            lines.append(f"[{'OK' if path else 'MISSING'}] {name}: {path or 'not found'}")
        ok = bool(diag["ok"] and status.get("available"))
        lines.append("")
        conflicting = diag.get("conflicting_filters") or []
        if conflicting:
            ok = False
            lines.append(
                f"[CHECK] {', '.join(conflicting)} is running and may intercept AudioLab's engine output."
            )
            lines.append(
                "        Quit EasyEffects before applying the EQ; it is not needed with the PipeWire backend."
            )
        if not status.get("available"):
            lines.append("[CHECK] PipeWire backend unavailable (pipewire/pw-dump/wpctl missing or PipeWire is not running).")
        elif status.get("running"):
            if status.get("is_default_sink"):
                lines.append("[OK] Engine is running and AudioLab Equalizer is the default output.")
            else:
                ok = False
                lines.append("[CHECK] Engine is running but AudioLab Equalizer is NOT the default output.")
                lines.append("        Pick 'AudioLab Equalizer' in your system audio settings, or click Apply to PipeWire.")
            if status.get("mode") == "service" and not status.get("service_enabled"):
                ok = False
                lines.append("[CHECK] The systemd user service is not enabled; EQ will not restart at login.")
                lines.append("        Click Apply to PipeWire to re-enable it.")
        else:
            ok = False
            lines.append("[CHECK] EQ engine is not running (bypassed or never applied).")
            lines.append("        Click Apply to PipeWire to start it. Bypass stops the engine and returns audio straight to your device.")
            log_path = Path(status.get("log_path") or "")
            if log_path.is_file():
                try:
                    tail = log_path.read_text(encoding="utf-8", errors="replace").splitlines()[-8:]
                except OSError:
                    tail = []
                if tail:
                    lines.append("")
                    lines.append("Recent engine log:")
                    lines.extend(f"    {line}" for line in tail)
        lines.append("")
        lines.append("How to verify audio is affected:")
        lines.append("1. Click 'Measure effect (tone)' for a measured PASS/FAIL: it plays a 1 kHz tone through the")
        lines.append("   engine with a quiet and a loud test EQ and checks that the output changes.")
        lines.append("2. Click 'A/B test sound (obvious)' to hear loud vs quiet 1 kHz tones through the engine.")
        lines.append("3. Or use Bypass EQ / Restore EQ to compare your music with and without the EQ.")
        lines.append("4. 'AudioLab Equalizer' must be the default output; apps pinned to another sink (e.g. an old")
        lines.append("   Easy Effects sink) stay flat until moved to AudioLab Equalizer.")
        lines.append("5. If the engine failed, the log path above is in the output and audio stays on your normal device.")
        return "\n".join(lines), ok

    def _diagnostics_text(self) -> str:
        if self._pipewire:
            return self._pipewire_diagnostics_text()
        diag = diagnose_profile(self.profile)
        peak = max([0.0] + [float(v) for v in self.profile.graphic_gains]
                   + [float(b.gain_db) for b in self.profile.parametric_bands if b.enabled])
        preamp = float(getattr(self.profile, "preamp_db", 0.0))
        lines = [
            f"Version: {__version__}",
            f"Profile: {self.profile.name} ({self.profile.device_id})",
            f"Target pattern: {diag['pattern']}",
            f"Peak boost: +{peak:.1f} dB | Preamp: {preamp:+.1f} dB | Effective max: {peak + preamp:+.1f} dB",
            "",
        ]
        for label, ok, detail in diag["checks"]:
            mark = "OK" if ok else "CHECK"
            lines.append(f"[{mark}] {label}")
            if detail:
                lines.append(f"      {detail}")
        lines.append("")
        lines.append("How to verify audio is affected:")
        lines.append("1. Click Apply to Equalizer APO (or enable Auto-apply).")
        lines.append("2. In Equalizer APO Configurator, confirm your output device is checked/enabled.")
        lines.append("3. Click 'Measure APO effect' for a measured PASS/FAIL (recommended), or 'A/B test sound (obvious)' to listen.")
        lines.append("4. During A/B, you should hear a very obvious change. Click again to restore.")
        lines.append("5. If no change, confirm target matches the actual output device and no other app (GG/Sonar/Dolby/etc.) is overriding that endpoint.")
        stale = detect_stale_measurement(diag["status"].get("config_path"))
        if stale:
            diag["ok"] = False
            lines.append("")
            lines.append(f"[CHECK] Leftover measurement profile is still applied: {stale}")
            lines.append("        Click Apply to Equalizer APO to restore your saved profile.")
        return "\n".join(lines), bool(diag["ok"])

    def _set_persistent_status(self, level: str, text: str):
        """Show a verdict in the Status pill that survives the 5 s status refresh."""
        self._status_sticky = (level, text)
        self._set_status_indicator(level, text)

    def _scroll_to_widget(self, widget):
        scroll = getattr(self, "scroll", None)
        if scroll is None or widget is None:
            return
        QTimer.singleShot(0, lambda: scroll.ensureWidgetVisible(widget, 20, 20))

    def _show_diagnostics(self):
        text, ok = self._diagnostics_text()
        if hasattr(self, "diag_details"):
            self.diag_details.setPlainText(text)
        if hasattr(self, "stack"):
            self.stack.setCurrentIndex(3)
        self._scroll_to_widget(getattr(self, "diag_details", None))
        if ok:
            summary = ("Audio check PASS: the EQ engine is running and AudioLab Equalizer is the default output. "
                       "Full checks are shown below under 'Status details'.")
        else:
            first_check = next((line.strip() for line in text.splitlines() if line.strip().startswith("[CHECK]")),
                               "see the checks")
            summary = (f"Audio check NEEDS ATTENTION: {first_check} "
                       "Full checks are shown below under 'Status details'.")
        self._set_persistent_status("ready" if ok else "warn", summary)

    def _copy_diagnostics(self):
        text, ok = self._diagnostics_text()
        QApplication.clipboard().setText(text)
        if hasattr(self, "diag_details"):
            self.diag_details.setPlainText(text)
        self._set_persistent_status("ready" if ok else "warn", "Diagnostics copied to clipboard.")

    def _export_diagnostics_report(self):
        text, ok = self._diagnostics_text()
        if self._pipewire:
            raw_status = pipewire_backend.get_pipewire_status()
            status_key = "pipewire_status"
        else:
            raw_status = get_apo_status()
            status_key = "apo_status"
        status = {k: (str(v) if isinstance(v, Path) else v) for k, v in raw_status.items()}
        report = {
            "version": __version__,
            "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "profile": self.profile.to_dict(),
            status_key: status,
            "settings": self.settings,
            "active_game_profile": self._active_game_profile.name if self._active_game_profile else None,
            "diagnostics_ok": ok,
            "diagnostics_text": text,
            "recent_measurements": [r.to_dict() for r in self._measurement_history[:10]],
        }
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        default = Path(os.environ.get("APPDATA", Path.home())) / "AudioLab" / f"audiolab-diagnostics-{stamp}.json"
        selected, _ = QFileDialog.getSaveFileName(self, "Export diagnostics report", str(default), "JSON files (*.json)")
        if not selected:
            return
        path = Path(selected)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(report, indent=2), encoding="utf-8")
        self._set_status_indicator("ready" if ok else "warn", f"Diagnostics report exported: {path}")

    def _toggle_ab_test(self):
        if self._pipewire:
            self._toggle_pipewire_ab_test("tone")
            return
        if self._ab_test_active:
            self._stop_ab_test()
            return
        self._start_ab_test()

    def _toggle_live_ab_test(self):
        """Start/stop live A/B using the user's own music (no test tone)."""
        if self._pipewire:
            self._toggle_pipewire_ab_test("live")
            return
        if self._ab_test_active:
            self._stop_ab_test()
            return
        self._start_ab_test(mode="live")

    def _toggle_pipewire_ab_test(self, mode: str):
        if self._ab_test_active:
            if self._ab_test_mode == mode:
                self._stop_pipewire_ab_test()
                return
            # Switching mode mid-test: end the current test cleanly (restores
            # the engine and the profile) before starting the other mode.
            self._stop_pipewire_ab_test()
        self._start_pipewire_ab_test(mode)

    def _set_ab_message(self, text: str, level: str = "warn"):
        """Update the A/B banner (visible on every tab) and the Troubleshooting label."""
        if hasattr(self, "ab_banner"):
            self.ab_banner.setText(text)
            self.ab_banner.setVisible(bool(text))
            if hasattr(self, "ab_test_label"):
                self.ab_test_label.setText(text)
            if text:
                if level == "error":
                    self.ab_banner.setStyleSheet(
                        "padding: 6px 8px; border-radius: 4px; background: #fdecea; color: #7f1d1d;"
                        " border: 1px solid #b3261e; font-weight: 600;")
                elif level == "done":
                    self.ab_banner.setStyleSheet(
                        "padding: 6px 8px; border-radius: 4px; background: #e8f5e9; color: #1b5e20;"
                        " border: 1px solid #1f7a1f; font-weight: 600;")
                else:
                    self.ab_banner.setStyleSheet(
                        "padding: 6px 8px; border-radius: 4px; background: #fff8e1; color: #7a4a00;"
                        " border: 1px solid #b26a00; font-weight: 600;")
            if text and level == "active":
                self._status_sticky = None
                self._set_status_indicator("warn", text)
        elif hasattr(self, "ab_test_label"):
            self.ab_test_label.setText(text)

    def _hide_ab_message_if_idle(self):
        if not self._ab_test_active and hasattr(self, "ab_banner"):
            text = self.ab_banner.text()
            if text.startswith("A/B test ended"):
                self._set_ab_message("")

    def _ab_restore_base(self):
        """Return the profile that was running before the A/B test.

        Prefer the profile saved by the engine in its state file so the test
        restores what is actually running, even when the editor shows another
        profile; fall back to the editor profile.
        """
        try:
            status = pipewire_backend.get_pipewire_status()
        except Exception:
            status = {}
        engine_profile = status.get("profile_dict") if isinstance(status, dict) else None
        if isinstance(engine_profile, dict):
            try:
                return EqualizerProfile.from_dict(engine_profile)
            except (KeyError, TypeError, ValueError):
                pass
        return deepcopy(self.profile)

    def _cancel_ab_test_runtime(self):
        """Stop timers/processes and reset A/B widgets without touching the engine."""
        self._ab_test_active = False
        self._ab_test_timer.stop()
        self._ab_countdown_timer.stop()
        self._ab_next_switch = None
        self._ab_test_phase = None
        self._ab_live_inplace = False
        if self._ab_tone_proc is not None:
            proc = self._ab_tone_proc
            self._ab_tone_proc = None
            try:
                proc.kill()
                proc.waitForFinished(500)
            except Exception:
                pass
            try:
                proc.deleteLater()
            except Exception:
                pass
        if hasattr(self, "ab_test_btn"):
            self.ab_test_btn.setText("A/B test sound (obvious)")
        if hasattr(self, "live_ab_btn"):
            self.live_ab_btn.setText("Live A/B (your music)")

    def _cancel_ab_test_for_user_action(self):
        """An explicit Apply/Bypass click replaces an A/B test; drop it silently."""
        if not self._ab_test_active and self._ab_test_restore_profile is None:
            return
        was_active = self._ab_test_active
        self._cancel_ab_test_runtime()
        self._ab_test_restore_profile = None
        if was_active or (hasattr(self, "ab_banner") and self.ab_banner.isVisible()):
            self._set_ab_message("")

    def _start_pipewire_ab_test(self, mode: str = "tone"):
        """Linux A/B: actually change the sound through the PipeWire engine.

        ``tone`` plays loud/quiet 1 kHz test tones through the engine;
        ``live`` alternates your music between your EQ and flat every 5 s.
        Both show their state in the Status box banner and restore the
        engine's previous profile when stopped.
        """
        if self._ab_test_active:
            return
        if self._ab_test_restore_profile is None:
            try:
                status = pipewire_backend.get_pipewire_status()
            except Exception:
                status = {}
            if not status.get("running"):
                message = ("A/B test needs the EQ engine running. Click 'Apply to PipeWire' first, "
                           "then start the A/B test.")
                self._set_ab_message(message, "error")
                self._set_persistent_status("warn", message)
                return
            self._ab_test_restore_profile = self._ab_restore_base()
        self._ab_test_mode = "live" if mode == "live" else "tone"
        self._ab_test_active = True
        self._ab_test_ticks = 0
        self._ab_test_phase = None
        self._ab_live_inplace = False
        self._ab_next_switch = None
        if hasattr(self, "ab_test_btn"):
            self.ab_test_btn.setText("Stop A/B test (restore)")
        if hasattr(self, "live_ab_btn"):
            self.live_ab_btn.setText("Stop live A/B (restore)")
        if self._ab_test_mode == "live":
            self._ab_test_phase = "eq"
            self._pw_ab_live_step()
        else:
            self._pw_ab_tone_step()

    def _play_ab_tone(self):
        tone_path = self.tone_dir / "ab-test-1000hz.wav"
        try:
            write_test_tone(tone_path, 1000, 3.0, seconds=self.AB_TONE_SECONDS)
        except Exception as error:
            self._abort_pipewire_ab_test(f"A/B test could not create the test tone: {error}")
            return
        if not shutil.which("pw-play"):
            self._abort_pipewire_ab_test("A/B test needs 'pw-play' (PipeWire tools) to play the test tone.")
            return
        proc = QProcess(self)
        self._ab_tone_proc = proc
        proc.finished.connect(self._on_ab_tone_finished)
        proc.errorOccurred.connect(self._on_ab_tone_error)
        proc.start("pw-play", ["--target", pipewire_backend.ENGINE_INPUT_NODE, str(tone_path)])

    def _on_ab_tone_error(self, error):
        if error == QProcess.ProcessError.FailedToStart and self._ab_tone_proc is not None:
            self._on_ab_tone_finished(-1, None)

    def _on_ab_tone_finished(self, exit_code, exit_status):
        if not self._ab_test_active or self._ab_test_mode != "tone":
            return
        proc = self._ab_tone_proc
        self._ab_tone_proc = None
        if proc is not None:
            try:
                proc.deleteLater()
            except Exception:
                pass
        self._ab_test_ticks += 1
        if self._ab_test_ticks >= self.AB_TONE_ROUNDS:
            self._set_ab_message("A/B test finished - restoring your profile...", "active")
            QTimer.singleShot(0, self._stop_pipewire_ab_test)
            return
        QTimer.singleShot(350, self._pw_ab_tone_step)

    def _pw_ab_tone_step(self):
        """Apply the next loud/quiet test profile, then play the 1 kHz tone through it."""
        if not self._ab_test_active or self._ab_test_mode != "tone":
            return
        loud = (self._ab_test_ticks % 2 == 0)
        self._ab_test_phase = "loud" if loud else "quiet"
        candidate = self._ab_test_profile(loud)
        if not self._apply_pipewire(announce=False, profile=candidate):
            self._abort_pipewire_ab_test("A/B test could not apply the test profile to the PipeWire engine.")
            return
        state = "LOUD (+12 dB @ 1 kHz)" if loud else "QUIET (-12 dB @ 1 kHz)"
        self._set_ab_message(
            f"A/B TEST RUNNING (round {min(self._ab_test_ticks + 1, self.AB_TONE_ROUNDS)} of {self.AB_TONE_ROUNDS}): "
            f"playing a 1 kHz tone through {state}. Click 'Stop A/B test' to restore your profile.", "active")
        self._play_ab_tone()

    def _pw_ab_apply_live(self, flat: bool) -> str | None:
        """Switch the running engine between YOUR EQ and FLAT; return the mode used.

        Preferred: update the running engine's band gains in place (no restart,
        so the music keeps playing without a gap). If PipeWire controls are
        unavailable, fall back to applying a test profile (restarts the engine).
        """
        base = self._ab_test_restore_profile or self.profile
        try:
            pipewire_backend.set_running_eq(base, flat=flat)
            self._ab_live_inplace = True
            return "in_place"
        except Exception:
            pass
        candidate = self._ab_test_profile(not flat)
        if not self._apply_pipewire(announce=False, profile=candidate):
            return None
        self._ab_live_inplace = False
        return "restart"

    def _pw_ab_live_step(self):
        """Apply the next live phase (your EQ <-> flat) and schedule the next switch."""
        if not self._ab_test_active or self._ab_test_mode != "live":
            return
        phase = self._ab_test_phase or "eq"
        obvious = phase == "eq"
        mode = self._pw_ab_apply_live(phase != "eq")
        if mode is None:
            self._abort_pipewire_ab_test("A/B test could not apply the test profile to the PipeWire engine.")
            return
        self._ab_test_ticks += 1
        if self._ab_test_ticks >= self.AB_LIVE_MAX_SWITCHES:
            self._set_ab_message("A/B test finished - restoring your profile...", "active")
            QTimer.singleShot(0, self._stop_pipewire_ab_test)
            return
        self._ab_test_phase = "flat" if obvious else "eq"
        self._ab_switch_label = "FLAT (no EQ)" if obvious else "YOUR EQ"
        self._ab_next_switch = time.monotonic() + self.AB_LIVE_INTERVAL_MS / 1000.0
        self._update_ab_countdown(mode)
        self._ab_countdown_timer.start()
        self._ab_test_timer.start(self.AB_LIVE_INTERVAL_MS)

    def _update_ab_countdown(self, mode: str | None = None):
        if not self._ab_test_active or self._ab_test_mode != "live" or self._ab_next_switch is None:
            self._ab_countdown_timer.stop()
            return
        remaining = max(0, int(round(self._ab_next_switch - time.monotonic())))
        current = "FLAT (no EQ)" if self._ab_test_phase == "eq" else "YOUR EQ"
        if mode is None:
            mode = "in_place" if self._ab_live_inplace else "restart"
        seamless = " (no restart)" if mode == "in_place" else ""
        self._set_ab_message(
            f"A/B TEST RUNNING (live): now playing your music with {current} - switching to "
            f"{self._ab_switch_label} in {remaining} s{seamless}. Click 'Stop live A/B' to restore your profile.", "active")

    def _on_ab_timer(self):
        if self._pipewire:
            self._pw_ab_live_step()
        else:
            self._ab_test_tick()

    def _abort_pipewire_ab_test(self, message: str):
        self._stop_pipewire_ab_test()
        restored = self._ab_test_restore_profile is None
        tail = (" Your previous profile was restored." if restored
                else " Restoring your previous profile failed - click 'Apply to PipeWire' to recover.")
        self._set_ab_message(message + tail, "error")
        self._set_persistent_status("error" if not restored else "warn", message + tail)

    def _stop_pipewire_ab_test(self):
        in_place = self._ab_live_inplace
        self._cancel_ab_test_runtime()
        restore = self._ab_test_restore_profile
        self._ab_test_restore_profile = None
        if restore is None:
            self._set_ab_message("")
            return
        restored_ok = False
        if in_place:
            # Live A/B changed the running engine in place; undo that without
            # restarting it (and without interrupting the music).
            try:
                pipewire_backend.set_running_eq(restore, flat=False)
                restored_ok = True
            except Exception:
                restored_ok = False
        if restored_ok or self._apply_pipewire(announce=False, profile=restore):
            self._set_ab_message(f"A/B test ended - restored '{restore.name}'.", "done")
            self._refresh_pipewire_status("A/B test ended; profile restored")
            QTimer.singleShot(8000, self._hide_ab_message_if_idle)
        else:
            # Keep the restore profile so the user can retry with Apply.
            self._ab_test_restore_profile = restore
            self._set_ab_message(
                "A/B test ended but restoring your profile failed. Click 'Apply to PipeWire' to recover.", "error")
            self._refresh_pipewire_status("A/B test restore failed")

    def _start_ab_test(self, mode: str | None = None):
        config = discover_apo_config()
        if config is None:
            QMessageBox.warning(self, "Equalizer APO not found", "Could not find Equalizer APO config.txt. Install/locate Equalizer APO first.")
            return
        if mode is None:
            modes = ["Live listen A/B (uses your own music, no test tone)", "Obvious test tone (alternating loud/quiet)"]
            picked, ok = QInputDialog.getItem(self, "A/B test mode", "Choose A/B mode:", modes, 0, False)
            if not ok:
                return
            mode = "live" if picked.startswith("Live") else "tone"
        self._ab_test_restore_profile = deepcopy(self.profile)
        self._ab_test_mode = mode
        self._ab_test_state = "normal"
        self._ab_test_ticks = 0
        self._ab_test_active = True
        self.ab_test_btn.setText("Stop A/B test (restore)")
        if hasattr(self, "live_ab_btn"):
            self.live_ab_btn.setText("Stop live A/B (restore)")
        if self._ab_test_mode == "live":
            self.ab_test_label.setText("A/B TEST ACTIVE (live): switching between YOUR EQ and FLAT every 5s while your own music plays. Click Stop/Live A/B again to restore.")
        else:
            self.ab_test_label.setText("A/B TEST ACTIVE: alternating QUIET and LOUD 1kHz EQ every 4s. Listen for a clear volume/tone change.")
        self._refresh_apo_status("A/B test active")
        self._ab_test_tick()

    def _ab_test_profile(self, obvious: bool) -> EqualizerProfile:
        base = deepcopy(self._ab_test_restore_profile or self.profile)
        if getattr(self, "_ab_test_mode", "tone") == "live":
            if not obvious:
                base.name = f"{base.name} [A/B FLAT]"
                base.graphic_gains = [0.0] * len(GRAPHIC_FREQUENCIES)
                base.parametric_bands = []
                base.preamp_db = 0.0
                return base
            base.name = f"{base.name} [A/B YOUR EQ]"
            return base
        base.parametric_bands = []
        base.preamp_db = -3.0
        if not obvious:
            base.name = f"{base.name} [A/B QUIET]"
            base.graphic_gains = [0, 0, 0, 0, -2, -12, -2, 0, 0, 0]
            return base
        base.name = f"{base.name} [A/B LOUD]"
        base.graphic_gains = [0, 0, 0, 0, 2, 12, 2, 0, 0, 0]
        return base

    def _ab_test_tick(self):
        if not self._ab_test_active:
            return
        config = discover_apo_config()
        if config is None:
            self.ab_test_label.setText("A/B test stopped: Equalizer APO config not found.")
            self._stop_ab_test()
            return
        obvious = self._ab_test_state != "obvious"
        self._ab_test_state = "obvious" if obvious else "normal"
        try:
            apply_profile_to_config(self._ab_test_profile(obvious), config)
            remember_config_path(config)
        except Exception as error:
            self.ab_test_label.setText(f"A/B test error: {error}")
            self._stop_ab_test()
            return
        self._ab_test_ticks += 1
        if getattr(self, "_ab_test_mode", "tone") == "live":
            state = "YOUR EQ" if obvious else "FLAT (no EQ)"
            self.ab_test_label.setText(f"A/B TEST ACTIVE (live): {state}. Switching every 5s while your music plays. Click Stop to restore.")
            self._refresh_apo_status(f"A/B test live: {'your EQ' if obvious else 'flat'}")
            interval = 5000
            max_ticks = 24
        else:
            state = "LOUD (+12 dB @ 1 kHz)" if obvious else "QUIET (-12 dB @ 1 kHz)"
            self.ab_test_label.setText(f"A/B TEST ACTIVE: {state}. Alternating every 4s. Click Stop to restore.")
            self._refresh_apo_status(f"A/B test: {'loud' if obvious else 'quiet'}")
            QTimer.singleShot(800, lambda o=obvious: self._ab_test_active and self._ab_test_state == ("obvious" if o else "normal") and self.play_tone(1000, 0.0, seconds=5.0))
            interval = 4000
            max_ticks = 8
        if self._ab_test_ticks >= max_ticks:
            self.ab_test_label.setText(f"A/B TEST ACTIVE: {state}. Finishing and restoring...")
            QTimer.singleShot(3500, self._stop_ab_test)
            return
        self._ab_test_timer.start(interval)

    def _stop_ab_test(self):
        self._ab_test_timer.stop()
        if not self._ab_test_active:
            self.ab_test_btn.setText("A/B test sound (obvious)")
            if hasattr(self, "live_ab_btn"):
                self.live_ab_btn.setText("Live A/B (your music)")
            self.ab_test_label.setText("")
            return
        restore = self._ab_test_restore_profile
        self._ab_test_active = False
        self._ab_test_state = "normal"
        self.ab_test_btn.setText("A/B test sound (obvious)")
        if hasattr(self, "live_ab_btn"):
            self.live_ab_btn.setText("Live A/B (your music)")
        self.ab_test_label.setText("")
        self.player.stop()
        if restore is None:
            self._ab_test_restore_profile = None
            return
        config = discover_apo_config()
        if config is None:
            # Keep restore profile for manual recovery.
            self._ab_test_restore_profile = restore
            self._refresh_apo_status("A/B stopped but APO config not found; restore your profile")
            QMessageBox.warning(self, "Could not restore", "Could not find Equalizer APO config to restore your profile. Click Apply to Equalizer APO after locating config.txt.")
            return
        try:
            apply_profile_to_config(restore, config)
            remember_config_path(config)
            self._ab_test_restore_profile = None
            self._refresh_apo_status("A/B test restored")
        except Exception as error:
            # Keep restore profile for manual recovery.
            self._ab_test_restore_profile = restore
            self._refresh_apo_status("A/B stopped but restore failed")
            QMessageBox.warning(self, "Could not restore profile", f"A/B test ended but restore failed: {error}\n\nYour previous profile was not restored. Click Apply to Equalizer APO to reapply it.")

    def _measure_effect(self):
        if self._pipewire:
            self._measure_pipewire_effect()
        else:
            self._measure_apo_effect()

    def _measure_pipewire_effect(self):
        """Linux measured check: play a 1 kHz tone through the engine and capture the output device."""
        if self._measure_worker is not None and self._measure_worker.isRunning():
            return
        if self._ab_test_active:
            self._stop_pipewire_ab_test()
        try:
            status = pipewire_backend.get_pipewire_status()
        except Exception as error:
            status = {"running": False, "error": str(error)}
        if not status.get("running"):
            message = ("Measured check needs the EQ engine running. Click 'Apply to PipeWire' first, "
                       "then click 'Measure effect (tone)'.")
            self._set_persistent_status("warn", message)
            if hasattr(self, "diag_details"):
                self.diag_details.setPlainText("Measured check cannot run: AudioLab's PipeWire engine is not running.\n" + message)
                self.stack.setCurrentIndex(3)
                self._scroll_to_widget(self.diag_details)
            return
        for button in getattr(self, "_measure_buttons", [self.measure_btn]):
            button.setEnabled(False)
        self._measure_dialog = QProgressDialog("Preparing measured check...", None, 0, 100, self)
        self._measure_dialog.setWindowTitle("Measure effect (tone)")
        self._measure_dialog.setWindowModality(Qt.WindowModal)
        self._measure_dialog.setMinimumDuration(0)
        self._measure_dialog.setAutoClose(False)
        self._measure_dialog.setAutoReset(False)
        self._measure_dialog.show()
        self._measure_worker = _PipeWireMeasurementWorker(deepcopy(self.profile))
        self._measure_worker.progress.connect(self._measurement_progress)
        self._measure_worker.result_ready.connect(self._pipewire_measurement_finished)
        self._measure_worker.failed.connect(self._pipewire_measurement_failed)
        self._measure_worker.finished.connect(self._measurement_thread_done)
        self._measure_worker.start()

    def _pipewire_measurement_finished(self, result):
        self._close_measure_dialog()
        try:
            record = SimpleNamespace(
                profile_name=str(result.get("profile") or self.profile.name),
                endpoint_id=str(result.get("target_sink") or ""),
                endpoint_label=str(result.get("target_sink") or ""),
                quiet_db=float(result.get("quiet_db", 0.0)),
                loud_db=float(result.get("loud_db", 0.0)),
                difference_db=float(result.get("difference_db", 0.0)),
                threshold_db=float(result.get("threshold_db", pipewire_backend.MEASURE_PASS_DIFFERENCE_DB)),
                passed=bool(result.get("passed")),
            )
            self._measurement_history = append_measurement(record)
            history_note = "Saved to measurement history."
        except OSError as error:
            history_note = f"Result could not be saved to history: {error}"
        self._refresh_pipewire_status()
        passed = bool(result.get("passed"))
        difference = float(result.get("difference_db", 0.0))
        threshold = result.get("threshold_db", pipewire_backend.MEASURE_PASS_DIFFERENCE_DB)
        lines = [
            f"Measured check (PipeWire engine): {'PASS' if passed else 'FAIL'}",
            "A 1 kHz tone was played through AudioLab Equalizer and captured at the output device"
            f" ({result.get('target_sink')}), once with a quiet (-12 dB @ 1 kHz) and once with a loud"
            " (+12 dB @ 1 kHz) test EQ.",
            f"  Quiet test profile: {float(result.get('quiet_db', 0.0)):+.1f} dBFS at 1 kHz",
            f"  Loud test profile:  {float(result.get('loud_db', 0.0)):+.1f} dBFS at 1 kHz",
            f"  Difference: {difference:.1f} dB (PASS needs at least {threshold} dB)",
            ("The engine is clearly changing the audio reaching your device. Your profile was restored."
             if passed else
             "The engine did not change the test tone as expected. Check that AudioLab Equalizer is the "
             "default output and that EasyEffects or another filter is not intercepting audio."),
            history_note,
            "",
        ]
        text = "\n".join(lines)
        if hasattr(self, "diag_details"):
            previous = self.diag_details.toPlainText()
            if previous.startswith("Measured check"):
                previous = ""
            self.diag_details.setPlainText(text + ("\n" + previous if previous else ""))
            self.stack.setCurrentIndex(3)
            self._scroll_to_widget(self.diag_details)
        summary = (f"Measured check {'PASS' if passed else 'FAIL'}: a 1 kHz tone changed by {difference:.1f} dB "
                   f"through the engine (needs {threshold} dB). Full result is below under 'Status details'.")
        self._set_persistent_status("ready" if passed else "warn", summary)
        QMessageBox.information(
            self, "Measured check result",
            f"{'PASS' if passed else 'FAIL'}: a 1 kHz test tone changed by {difference:.1f} dB through "
            f"AudioLab's PipeWire engine (PASS needs {threshold} dB).\n\n"
            "The same result is shown in the Status box and under Troubleshooting > Status details. "
            f"Your profile was restored. {history_note}")

    def _pipewire_measurement_failed(self, message):
        self._close_measure_dialog()
        self._refresh_pipewire_status()
        lowered = str(message).lower()
        if "restore" in lowered:
            summary = f"Measured check failed and restore may not have completed: {message} Click 'Apply to PipeWire'."
        else:
            summary = f"Measured check failed: {message}"
        if hasattr(self, "diag_details"):
            previous = self.diag_details.toPlainText()
            if previous.startswith("Measured check"):
                previous = ""
            self.diag_details.setPlainText(summary + "\n\n" + previous)
            self.stack.setCurrentIndex(3)
            self._scroll_to_widget(self.diag_details)
        self._set_persistent_status("error", summary)
        QMessageBox.warning(self, "Measured check failed", str(message))

    def _measure_apo_effect(self):
        if self._measure_worker is not None and self._measure_worker.isRunning():
            return
        if self._ab_test_active:
            self._stop_ab_test()
        config = discover_apo_config()
        if config is None:
            QMessageBox.warning(self, "Equalizer APO not found", "Could not find Equalizer APO config.txt. Install/locate Equalizer APO first.")
            return
        if find_capture_diag() is None or find_playback_diag() is None:
            QMessageBox.warning(
                self,
                "Measurement helper missing",
                "The native audio helpers are not built.\n\n"
                "Run:\n"
                "  .\\native\\scripts\\configure-dev.ps1\n"
                "  .\\native\\scripts\\build-dev.ps1\n\n"
                "Expected:\n"
                "  build\\native\\audiolab_capture_diag.exe\n"
                "  build\\native\\audiolab_wasapi_diag.exe",
            )
            return
        for button in getattr(self, '_measure_buttons', [self.measure_btn]):
            button.setEnabled(False)
        self._measure_dialog = QProgressDialog("Preparing APO measurement...", None, 0, 100, self)
        self._measure_dialog.setWindowTitle("Measure APO effect")
        self._measure_dialog.setWindowModality(Qt.WindowModal)
        self._measure_dialog.setMinimumDuration(0)
        self._measure_dialog.setAutoClose(False)
        self._measure_dialog.setAutoReset(False)
        self._measure_dialog.show()
        self._measure_worker = _ApoMeasurementWorker(deepcopy(self.profile), config)
        self._measure_worker.progress.connect(self._measurement_progress)
        self._measure_worker.result_ready.connect(self._measurement_finished)
        self._measure_worker.failed.connect(self._measurement_failed)
        self._measure_worker.finished.connect(self._measurement_thread_done)
        self._measure_worker.start()

    def _measurement_progress(self, message, value):
        if self._measure_dialog is not None:
            self._measure_dialog.setLabelText(message)
            self._measure_dialog.setValue(int(value))

    def _measurement_finished(self, result):
        self._close_measure_dialog()
        try:
            self._measurement_history = append_measurement(result)
        except OSError as error:
            note = f"\n\n(Result could not be saved: {error})"
        else:
            note = "\n\nSaved to measurement history."
        self._refresh_apo_status()
        QMessageBox.information(self, "APO measurement result", result.summary() + note)

    def _show_measurement_history(self):
        if not self._measurement_history:
            measure_name = "Measure effect (tone)" if self._pipewire else "Measure APO effect"
            QMessageBox.information(
                self, "Measurement history",
                f"No saved measurements yet. Click {measure_name} to create one.")
            return
        lines = [record.short_line() for record in self._measurement_history[:50]]
        msg = QMessageBox(self)
        msg.setWindowTitle("Measurement history")
        msg.setIcon(QMessageBox.Information)
        msg.setText(f"{len(self._measurement_history)} saved measurement(s), newest first.")
        msg.setInformativeText(f"Stored in {history_path()}")
        msg.setDetailedText("\n".join(lines))
        msg.exec()

    def _measurement_failed(self, message):
        self._close_measure_dialog()
        # Measurement restores the user's profile in the worker, but if that restore
        # failed the managed file may still contain a test profile. Warn loudly.
        lowered = str(message).lower()
        if "restore" in lowered or "failed to restore" in lowered:
            self._set_status_indicator("warn", "Measurement failed and restore may not have completed. Click Apply to Equalizer APO.")
        QMessageBox.warning(self, "APO measurement failed", message)

    def _measurement_thread_done(self):
        self._close_measure_dialog()
        for button in getattr(self, '_measure_buttons', [self.measure_btn]):
            button.setEnabled(True)
        worker = self._measure_worker
        self._measure_worker = None
        if worker is not None:
            worker.deleteLater()

    def _close_measure_dialog(self):
        if self._measure_dialog is not None:
            self._measure_dialog.close()
            self._measure_dialog = None

    def _toggle_pipewire_bypass(self):
        """Linux bypass: stop the engine and return audio to the normal device."""
        self._cancel_ab_test_for_user_action()
        if self._bypass_restore_profile is None:
            self._bypass_restore_profile = deepcopy(self.profile)
            try:
                result = pipewire_backend.bypass_engine()
            except Exception as error:  # keep the UI usable even if PipeWire misbehaves
                result = {"ok": False, "error": str(error)}
            flat = EqualizerProfile(
                name=f"{self.profile.name} (bypass)",
                device_id=self.profile.device_id,
                graphic_gains=[0.0] * len(GRAPHIC_FREQUENCIES),
                parametric_bands=[],
                preamp_db=0.0,
                source="bypass",
                notes="Temporary bypass: the PipeWire EQ engine is stopped.",
                apo_device_pattern=getattr(self.profile, "apo_device_pattern", ""),
            )
            self._load_profile_into_ui(flat, status="EQ bypassed (engine stopped)")
            self.bypass_btn.setText("Restore EQ")
            restored_to = (result or {}).get("restored_default_sink")
            detail = f" Audio returned to '{restored_to}'." if restored_to else ""
            if result and result.get("ok"):
                self._refresh_pipewire_status("EQ bypassed - engine stopped")
                self._set_status_indicator(
                    "warn", f"EQ bypass is active.{detail} Click Restore EQ to return to your profile.")
            else:
                self._set_status_indicator(
                    "error", f"Bypass reported a problem: {(result or {}).get('error', 'unknown error')}")
            return

        restored = self._bypass_restore_profile
        if self._apply_pipewire(announce=True, profile=restored):
            self._bypass_restore_profile = None
            self.bypass_btn.setText("Bypass EQ")
            self._load_profile_into_ui(restored, status=f"Restored profile: {restored.name}")
        else:
            # Stay in "Restore EQ" state so the click can be retried.
            self.bypass_btn.setText("Restore EQ")

    def _toggle_bypass(self):
        if self._pipewire:
            self._toggle_pipewire_bypass()
            return
        if self._bypass_restore_profile is None:
            self._bypass_restore_profile = deepcopy(self.profile)
            flat = EqualizerProfile(
                name=f"{self.profile.name} (bypass)",
                device_id=self.profile.device_id,
                graphic_gains=[0.0] * len(GRAPHIC_FREQUENCIES),
                parametric_bands=[],
                preamp_db=0.0,
                source="bypass",
                notes="Temporary bypass profile (flat).",
                apo_device_pattern=getattr(self.profile, "apo_device_pattern", ""),
            )
            self._load_profile_into_ui(flat, status="EQ bypassed (flat)")
            self.bypass_btn.setText("Restore EQ")
            self._set_status_indicator("warn", "EQ bypass is active. Click Restore EQ to return to your profile.")
            return

        restored = self._bypass_restore_profile
        self._bypass_restore_profile = None
        self._load_profile_into_ui(restored, status=f"Restored profile: {restored.name}")
        self.bypass_btn.setText("Bypass EQ")

    def export_profile_json(self):
        default = f"{self.profile.name}.audiolab-profile.json".replace(" ", "-")
        path, _ = QFileDialog.getSaveFileName(
            self, "Export AudioLab profile", default, "AudioLab profile (*.json)")
        if not path:
            return
        Path(path).write_text(json.dumps(self.profile.to_dict(), indent=2), encoding="utf-8")
        self._set_status_indicator("ready", f"Exported profile to {path}")

    def import_profile_json(self):
        selected, _ = QFileDialog.getOpenFileName(
            self, "Import AudioLab profile", "", "AudioLab profile (*.json);;JSON files (*.json)")
        if not selected:
            return
        try:
            raw = json.loads(Path(selected).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            QMessageBox.warning(self, "Could not import profile", f"Could not read profile JSON:\n{error}")
            return

        candidates = raw if isinstance(raw, list) else [raw]
        profiles: list[EqualizerProfile] = []
        for item in candidates:
            if not isinstance(item, dict):
                continue
            try:
                profiles.append(EqualizerProfile.from_dict(item))
            except Exception:
                continue
        if not profiles:
            QMessageBox.warning(self, "Could not import profile",
                                "No valid AudioLab profile objects were found in that file.")
            return

        device_id = self.device.currentData()
        profile = next((p for p in profiles if p.device_id == device_id), profiles[0])
        profile = deepcopy(profile)
        if profile.device_id != device_id:
            profile.device_id = device_id
        profile.name = self._unique_profile_name(profile.name, profile.device_id)
        profile.apo_device_pattern = profile.apo_device_pattern or getattr(self.profile, "apo_device_pattern", "")

        self._bypass_restore_profile = None
        self.bypass_btn.setText("Bypass EQ")
        self._load_profile_into_ui(profile, status=f"Imported profile: {profile.name}")
        self.stack.setCurrentIndex(0)
        QMessageBox.information(
            self, "Profile imported",
            f"Loaded '{profile.name}'.\n\nReview it, then click Save profile to keep it.")

    def _check_stale_measurement(self):
        """Offer to restore a profile left behind by an interrupted measurement."""
        if self._pipewire:
            return  # APO loopback measurements do not exist on the PipeWire backend
        if self._ab_test_active or (self._measure_worker is not None and self._measure_worker.isRunning()):
            return
        config = discover_apo_config()
        if config is None:
            return
        stale = detect_stale_measurement(config)
        if not stale:
            return
        target_name = str(self.settings.get("apo_last_applied_profile") or "").strip()
        candidates = [p for p in self.profiles if p.name == target_name] if target_name else []
        target = next((p for p in candidates if p.device_id == self.profile.device_id), None)
        target = target or (candidates[0] if candidates else self.profile)
        answer = QMessageBox.question(
            self,
            "Leftover measurement profile",
            f"Equalizer APO is still using the test profile from an interrupted measurement:\n"
            f"  {stale}\n\n"
            f"Restore '{target.name}' now?",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.Yes,
        )
        if answer != QMessageBox.Yes:
            self._set_status_indicator(
                "warn",
                f"APO is still using the measurement test profile '{stale}'. "
                "Click Apply to Equalizer APO to restore your profile.",
            )
            return
        try:
            apply_profile_to_config(target, config)
            remember_config_path(config)
        except Exception as error:
            QMessageBox.warning(
                self, "Could not restore profile",
                f"AudioLab could not restore '{target.name}': {error}\n\n"
                "Click Apply to Equalizer APO to try again.",
            )
            return
        if target.device_id == self.profile.device_id:
            self.profile = deepcopy(target)
            self._temporary_baseline = None
            self._refresh_profile_choices(target.name)
            for slider, gain in zip(self.sliders, target.graphic_gains):
                _set_slider_gain(slider, gain)
            self._sync_slider_labels()
            self._reload_band_rows()
            self._update_dirty_indicator()
        self._refresh_apo_status(f"Restored leftover measurement profile to {target.name}")

    def _open_sound_settings(self):
        if self._pipewire:
            return  # Windows-only button; PipeWire output is chosen in system audio settings
        QDesktopServices.openUrl(QUrl("ms-settings:sound"))
        self._refresh_apo_status("Choose your headset as the Windows output device, then click Measure APO effect.")

    def _open_apo_config(self):
        if self._pipewire:
            self._open_engine_folder()
            return
        status = get_apo_status()
        config = status["config_path"]
        if config and config.exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(config.parent)))
            self._refresh_apo_status(f"Opened APO config folder: {config.parent}")
            return
        if status["install_dir"] and status["install_dir"].exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(status["install_dir"])))
            self._refresh_apo_status(f"Opened APO install folder: {status['install_dir']}")
            return
        self._refresh_apo_status("APO config not found")

    def _open_apo_editor(self):
        if self._pipewire:
            return  # Equalizer APO Editor is Windows-only
        editor = discover_apo_editor()
        if editor and editor.exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(editor)))
            self._refresh_apo_status(f"Opened {editor.name}")
            return
        status = get_apo_status()
        if status["install_dir"] and status["install_dir"].exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(status["install_dir"])))
            self._refresh_apo_status("APO Editor/Configurator not found; opened install folder")
            return
        self._refresh_apo_status("APO Editor/Configurator not found")

    def _refresh_apo_devices(self):
        if self._pipewire or not hasattr(self, "apo_device_pick"):
            return
        self.apo_device_pick.blockSignals(True)
        self.apo_device_pick.clear()
        self.apo_device_pick.addItem("Use headset default / custom pattern", "")
        current = getattr(self.profile, "apo_device_pattern", "").strip()
        for device in list_windows_playback_devices():
            self.apo_device_pick.addItem(device["label"], device.get("pattern") or device["name"])
        index = 0
        if current:
            for i in range(self.apo_device_pick.count()):
                data = str(self.apo_device_pick.itemData(i) or "")
                if data.casefold() == current.casefold() or current.casefold() in self.apo_device_pick.itemText(i).casefold():
                    index = i
                    break
        self.apo_device_pick.setCurrentIndex(index)
        self.apo_device_pick.blockSignals(False)

    def _apo_device_pick_changed(self, index):
        pattern = self.apo_device_pick.itemData(index)
        if pattern:
            self.apo_target_pattern.setText(pattern)
            self._apply_apo_target_pattern(pattern, "APO target set from device")

    def _apo_target_pattern_changed(self):
        pattern = self.apo_target_pattern.text().strip()
        self._apply_apo_target_pattern(pattern, "APO target updated")

    def _apply_apo_target_pattern(self, pattern: str, reason: str):
        self.profile.apo_device_pattern = pattern
        self._refresh_apo_devices()
        self._refresh_apo_status(reason)
        self._schedule_auto_apply(reason)

    def _refresh_pipewire_status(self, message: str | None = None):
        try:
            status = pipewire_backend.get_pipewire_status()
        except Exception as error:  # never let a status refresh crash the UI
            status = {"available": False, "running": False, "error": str(error)}
        self._last_pipewire_status = status
        level = "warn"
        if not status.get("available"):
            detail = f" | {status['error']}" if status.get("error") else " (pipewire/pw-dump/wpctl not found)"
            text = f"PipeWire: backend unavailable{detail}"
            level = "error"
        elif status.get("running"):
            mode = "user service" if status.get("mode") == "service" else "child process"
            text = f"PipeWire EQ: running ({mode})"
            if status.get("profile"):
                text += f" | profile: {status['profile']}"
            text += f" | output: {status.get('target_sink') or 'default device'}"
            if status.get("is_default_sink"):
                level = "ready"
                text += " | AudioLab sink is the default output"
            else:
                text += (f" | default output is '{status.get('default_sink') or 'unknown'}' - "
                         "select 'AudioLab Equalizer' as your output to hear the EQ")
            if status.get("target_present") is False:
                text += (" | output device is NOT connected - plug it back in; "
                         "AudioLab will re-apply automatically")
                level = "warn"
            if status.get("target_sink"):
                latest = latest_for_endpoint(self._measurement_history, str(status["target_sink"]))
                if latest:
                    text += f" | last measured: {latest.verdict()} {latest.difference_db:+.1f} dB"
            if status.get("mode") == "service" and not status.get("service_enabled"):
                text += " | warning: service not enabled (won't start at login)"
                if level == "ready":
                    level = "warn"
        elif status.get("service_active"):
            text = "PipeWire EQ: service is active but the engine process was not recognised"
        else:
            text = "PipeWire EQ: bypassed (no EQ processing) - click Apply to enable"
            level = "warn"
        if message:
            self._status_sticky = None
            text = f"{message} | {text}"
            lower = message.lower()
            if any(word in lower for word in ("fail", "error", "problem")):
                level = "error"
        elif self._ab_test_active and hasattr(self, "ab_banner") and self.ab_banner.text().strip():
            # Keep the A/B state visible in the always-on Status pill while a test runs.
            text = self.ab_banner.text().strip()
            level = "warn"
        elif self._status_sticky is not None:
            level, text = self._status_sticky
        self._set_status_indicator(level, text)
        if hasattr(self, "pw_paths_label"):
            lines = [f"Config: {status.get('config_path')}", f"Log: {status.get('log_path')}"]
            if status.get("unit_path"):
                lines.append(f"Service unit: {status.get('unit_path')}")
            if status.get("pid"):
                lines.append(f"Engine PID: {status.get('pid')}")
            self.pw_paths_label.setText("\n".join(lines))
        if hasattr(self, "pw_drift_label"):
            try:
                issues = pipewire_backend.detect_engine_drift(status)
            except Exception:
                issues = []
            self.pw_drift_label.setVisible(bool(issues))
            if issues:
                self.pw_drift_label.setText(
                    "Engine check: " + " ".join(issues)
                    + " Click 'Re-apply current profile' to repair.")
        self._refresh_pipewire_devices(status)
        if status.get("running") and status.get("target_sink"):
            if status.get("target_present") is False:
                self._pw_target_missing = True
            elif self._pw_target_missing and not self._pw_recovering:
                self._pw_target_missing = False
                if not self._ab_test_active:
                    self._recover_pipewire_output()
        else:
            self._pw_target_missing = False

    def _apply_pipewire(self, *, announce: bool = True, profile=None, target_sink: str | None = None,
                        message: str | None = None) -> bool:
        """Apply a profile through the native PipeWire engine; never raises."""
        target = profile or self.profile
        if target_sink is None:
            target_sink = self._pw_selected_output()
        kwargs = {"target_sink": target_sink} if target_sink else {}
        try:
            status = pipewire_backend.apply_profile(target, **kwargs)
        except Exception as error:
            self._refresh_pipewire_status()
            self._set_status_indicator("error", f"PipeWire apply failed: {error}")
            if announce:
                QMessageBox.critical(
                    self, "Could not apply profile",
                    f"AudioLab could not start the PipeWire EQ engine:\n\n{error}\n\n"
                    "Audio stays on (or is returned to) your previous output device.")
            return False
        in_place = bool(status.get("in_place"))
        if message:
            applied_message = message
        elif in_place:
            applied_message = f"Applied {target.name} (no restart)"
        else:
            applied_message = f"Applied {target.name}"
        self._refresh_pipewire_status(applied_message)
        if announce:
            mode = "systemd user service" if status.get("mode") == "service" else "child process"
            if in_place:
                heading = (f"'{target.name}' was applied to the running PipeWire engine in place - "
                           "no restart, playback kept going.\n\n")
            else:
                heading = f"'{target.name}' is applied through the PipeWire engine ({mode}).\n\n"
            QMessageBox.information(
                self, "Profile applied",
                heading +
                f"Output device: {status.get('target_sink') or 'default device'}\n"
                f"EQ sink: AudioLab Equalizer ({pipewire_backend.ENGINE_INPUT_NODE})\n\n"
                "If an app is still playing to another device (for example an old Easy Effects sink), "
                "use 'Move playing apps to AudioLab Equalizer' in Troubleshooting.")
        return True

    def _refresh_apo_status(self, message: str | None = None):
        if self._pipewire:
            self._refresh_pipewire_status(message)
            return
        status = get_apo_status()
        config = status["config_path"]
        level = "warn"
        pattern = resolve_device_pattern(self.profile)
        if config and status["config_exists"]:
            if status.get("include_present") and status.get("managed_file_present"):
                level = "ready"
                state = "ready"
            elif status.get("include_present"):
                level = "warn"
                state = "include present, managed EQ file missing"
            elif status.get("block_present"):
                level = "warn"
                state = "legacy AudioLab block found - click Apply to migrate"
            else:
                level = "warn"
                state = "config found, AudioLab include missing"
            text = f"APO: {state} | {config}"
        elif status["configured_path"]:
            level = "error"
            text = f"APO: configured path missing | {status['configured_path']}"
        else:
            level = "warn"
            text = "APO: not found (click Apply to Equalizer APO to locate config.txt)"
        text += f" | target: {pattern}"
        if status.get("managed_file_path"):
            mf = status["managed_file_path"]
            text += f" | managed file: {'ok' if status.get('managed_file_present') else 'missing'}"
        if status.get("include_present"):
            text += " | include: ok"
        elif status["config_exists"]:
            text += " | include: missing"
        devices = [d.get("pattern", "") for d in list_windows_playback_devices()]
        if pattern and pattern.lower() != "all" and devices and not any(pattern.casefold() in str(d).casefold() or str(d).casefold() in pattern.casefold() for d in devices):
            text += " | warning: target not seen in current playback devices (plugged in/renamed?)"
            if level == "ready":
                level = "warn"
        endpoint, endpoint_label = resolve_measurement_endpoint(self.profile)
        if endpoint:
            default_device = QMediaDevices.defaultAudioOutput()
            default_id = bytes(default_device.id()).decode("utf-8", "ignore") if not default_device.isNull() else ""
            if default_id and endpoint.casefold() not in default_id.casefold():
                text += (f" | Windows default is '{default_device.description()}', not '{endpoint_label}'"
                         " - set the target as default to hear the EQ everywhere")
                if level == "ready":
                    level = "warn"
            latest = latest_for_endpoint(self._measurement_history, endpoint)
            if latest:
                text += f" | last measured: {latest.verdict()} {latest.difference_db:+.1f} dB"
        stale = detect_stale_measurement(config)
        if stale:
            text += f" | warning: measurement test profile still applied ({stale})"
            if level == "ready":
                level = "warn"
        if status["last_profile"] and status["last_applied_at"]:
            extra = f"{status['last_profile']} @ {status['last_applied_at']}"
            if status.get("last_apply_status"):
                extra += f" ({status['last_apply_status']})"
            text += f" | last applied: {extra}"
        if message:
            text = f"{message} | {text}"
            lower = message.lower()
            if "failed" in lower or "missing" in lower or "denied" in lower:
                level = "error"
            elif "waiting" in lower or "not found" in lower or "disabled" in lower or "off" in lower:
                level = "warn"
            elif "no changes needed" in lower:
                level = "ready" if status["config_exists"] else "warn"
            elif "applied" in lower or "enabled" in lower or "ready" in lower or "target" in lower:
                level = "ready" if status["config_exists"] else "warn"
        self._set_status_indicator(level, text)

    def _auto_apply_apo_changed(self, enabled):
        self.settings = load_app_settings()
        self.settings["auto_apply_apo"] = bool(enabled)
        save_app_settings(self.settings)
        self.settings = load_app_settings()
        if enabled:
            self._schedule_auto_apply("Auto-apply enabled")
        else:
            self._refresh_apo_status("Auto-apply off")

    def _start_with_windows_changed(self, enabled):
        try:
            path = set_startup_enabled(enabled)
            self.settings = load_app_settings()
            self.settings["start_with_windows"] = bool(enabled)
            save_app_settings(self.settings)
            self.settings = load_app_settings()
            state = "enabled" if enabled else "disabled"
            self.game_status.setText(f"Start with Windows {state}: {path}")
        except Exception as error:
            self.start_with_windows.blockSignals(True)
            self.start_with_windows.setChecked(is_startup_enabled())
            self.start_with_windows.blockSignals(False)
            self.game_status.setText(f"Could not change startup setting: {error}")

    def _schedule_auto_apply(self, reason: str | None = None):
        self._update_dirty_indicator()
        if reason:
            self._refresh_apo_status(reason)
        if hasattr(self, "auto_apply_apo") and self.auto_apply_apo.isChecked():
            self.apo_apply_timer.start()

    def _apply_pending_auto_apo(self):
        if self._pipewire:
            if self._bypass_restore_profile is not None or self._ab_test_active:
                self._refresh_pipewire_status("Auto-apply paused while bypass or A/B test is active")
                return
            self._apply_pipewire(announce=False)
            return
        config = discover_apo_config()
        if config is None:
            self._refresh_apo_status("Auto-apply waiting: APO config not found")
            return
        try:
            backup = apply_profile_to_config(self.profile, config)
            remember_config_path(config)
            self._sync_native_bridge()
            self.settings = load_app_settings()
            if backup is None:
                self._refresh_apo_status(f"No changes needed for {self.profile.name}")
            else:
                self._refresh_apo_status(f"Auto-applied {self.profile.name}")
        except (OSError, UnicodeError, ValueError) as error:
            self._refresh_apo_status(f"Auto-apply failed: {error}")

    def _native_bridge_changed(self, enabled):
        self.settings = set_native_bridge_enabled(enabled)
        if enabled:
            path = export_profile_for_native(self.profile)
            self.game_status.setText(f"Native bridge config written: {path}")
        else:
            self.game_status.setText("Native bridge export disabled.")

    def _game_rules_present(self) -> bool:
        return any(getattr(rule, "has_matchers", lambda: True)() for rule in self.game_rules)

    def _return_base_profile(self, device_id):
        current = self.profile
        if (current.device_id == device_id
                and current.source not in {"game_auto", "game_template", "bypass"}
                and not getattr(current, "spotify_profile", False)
                and not getattr(current, "spotify_artists", None)):
            # Snapshot the editor profile: later edits/reverts replace the
            # editor object, and the restore target must stay what was active.
            return deepcopy(current)
        return next(
            (deepcopy(p) for p in self.profiles
             if p.device_id == device_id
             and p.source not in {"game_auto", "game_template", "bypass"}
             and not getattr(p, "spotify_profile", False)
             and not getattr(p, "spotify_artists", None)),
            EqualizerProfile("Default", device_id))

    def _auto_game_switch_changed(self, enabled):
        if enabled and not self._game_rules_present() and not any(
            p.game_executable.strip() and p.device_id == self.device.currentData()
            for p in self.profiles
        ):
            QMessageBox.information(
                self, "Create a game rule first",
                "Create a game rule in Personalize with at least one executable, Steam app ID, "
                "window class or title pattern before enabling automatic switching.")
            self.auto_game_switch.blockSignals(True)
            self.auto_game_switch.setChecked(False)
            self.auto_game_switch.blockSignals(False)
            return
        if enabled:
            answer = QMessageBox.question(
                self, "Enable automatic game EQ?",
                f"AudioLab will watch the focused window and running processes, apply matching "
                f"game rules through {self._backend_name} for the selected headset, and restore "
                "the previous profile when the game is no longer active. Continue?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if answer != QMessageBox.Yes:
                self.auto_game_switch.blockSignals(True)
                self.auto_game_switch.setChecked(False)
                self.auto_game_switch.blockSignals(False)
                return
            self.game_timer.start()
            self.game_status.setText("Watching for game rules...")
        else:
            if (self._active_game_profile is not None and self._return_profile is not None
                    and self._has_unsaved_changes()
                    and not self._confirm_leave_unsaved("turn off automatic game switching")):
                self.auto_game_switch.blockSignals(True)
                self.auto_game_switch.setChecked(True)
                self.auto_game_switch.blockSignals(False)
                return
            self.game_timer.stop()
            if self._active_game_profile is not None and self._return_profile is not None:
                self._activate_profile(self._return_profile, apply_to_apo=True, force=True)
            self._active_game_profile = None
            self._active_game_rule = None
            self._active_game_focused = False
            self._return_profile = None
            self.game_status.setText("Automatic game switching is off.")
        self.settings = load_app_settings()
        self.settings["auto_switch_game_profiles"] = enabled
        save_app_settings(self.settings)
        if enabled:
            self._poll_game_profiles()

    def _clear_active_game(self):
        self._return_profile = None
        self._active_game_profile = None
        self._active_game_rule = None
        self._active_game_focused = False

    def _clear_active_spotify(self):
        self._spotify_return_profile = None
        self._active_spotify_profile = None

    def _resolve_auto_context(self, *, include_games=True, include_spotify=True):
        """Resolve the highest-priority automatic EQ context.

        Priority: focused game rule > Spotify playing > background game or
        legacy game profile > base profile. Resolution has no side effects so
        the game and Spotify timers can both act on the same answer.
        """
        device_id = self.device.currentData()
        ctx = {
            "device_id": device_id,
            "focused_rule": None,
            "background_rule": None,
            "legacy_match": None,
            "process_error": None,
            "detection_error": None,
            "spotify_checked": False,
            "spotify_playback": None,
            "spotify_match": None,
            "spotify_error": None,
            "winner": "base",
            "target_rule": None,
            "target_profile": None,
            "target_focused": False,
        }
        if include_games:
            process_names = None
            try:
                process_names = running_process_names()
            except (OSError, RuntimeError) as error:
                ctx["process_error"] = error
            if process_names is not None:
                if self._game_rules_present():
                    try:
                        detection = detect_game(
                            self.game_rules, scan_running_processes(), get_focused_window())
                    except Exception as error:  # never let detection crash the UI
                        ctx["detection_error"] = error
                    else:
                        ctx["focused_rule"] = detection.focused_rule
                        ctx["background_rule"] = detection.background_rule
                ctx["legacy_match"] = find_running_game_profile(
                    self.profiles, process_names, device_id=device_id)
        if include_spotify and self._pipewire and self.auto_spotify_switch.isChecked():
            ctx["spotify_checked"] = True
            try:
                ctx["spotify_playback"] = get_spotify_playback()
            except SpotifyMprisError as error:
                ctx["spotify_error"] = error
            else:
                ctx["spotify_match"] = select_spotify_profile(
                    self.profiles, ctx["spotify_playback"], device_id=device_id)

        focused_rule = ctx["focused_rule"]
        if focused_rule is not None:
            ctx.update(winner="focused_game", target_rule=focused_rule,
                       target_focused=True)
        elif (self._active_game_profile is not None and self._active_game_focused
              and not self._game_rules_present()):
            # Legacy game profiles have no shared rule focus matching; keep an
            # already-focused selection focused until game switching is changed.
            ctx.update(winner="focused_game", target_rule=self._active_game_rule,
                       target_profile=self._active_game_profile,
                       target_focused=True)
        elif ctx["spotify_match"] is not None:
            ctx["winner"] = "spotify"
        elif ctx["background_rule"] is not None:
            ctx.update(winner="game", target_rule=ctx["background_rule"])
        elif ctx["legacy_match"] is not None:
            ctx.update(winner="game", target_profile=ctx["legacy_match"])
        return ctx

    def _game_target_active(self, target_profile, target_rule, target_focused) -> bool:
        if target_rule is not None:
            same = self._active_game_rule is target_rule
        else:
            same = self._active_game_rule is None and self._active_game_profile == target_profile
        if not same or self._active_game_focused != target_focused:
            return False
        if self._pipewire:
            status = self._last_pipewire_status or {}
            if status.get("running") and status.get("profile") != target_profile.name:
                return False
            if self._active_spotify_profile is not None and not target_focused:
                return False
        return True

    def _poll_game_profiles(self):
        if not self.auto_game_switch.isChecked():
            self._refresh_game_profiles_status()
            return
        # Don't fight active measurement/A/B/bypass flows.
        if self._ab_test_active or (self._measure_worker is not None and self._measure_worker.isRunning()) or self._bypass_restore_profile is not None:
            self.game_status.setText("Automatic game switching paused while A/B, measurement, or bypass is active.")
            self._refresh_game_profiles_status()
            return
        ctx = self._resolve_auto_context(
            include_games=True,
            include_spotify=bool(self._pipewire and self.auto_spotify_switch.isChecked()))
        if ctx["process_error"] is not None:
            self.game_status.setText(f"Could not check running games: {ctx['process_error']}")
            self._refresh_game_profiles_status()
            return
        if ctx["detection_error"] is not None:
            self.game_status.setText(f"Could not check running games: {ctx['detection_error']}")
            self._refresh_game_profiles_status()
            return

        device_id = ctx["device_id"]
        winner = ctx["winner"]
        if winner == "spotify":
            had_game = self._active_game_profile is not None
            if had_game:
                # A game that lost focus yields to Spotify; clear game
                # ownership instead of leaving it marked focused.
                self._clear_active_game()
                if (ctx["spotify_error"] is None
                        and (self._last_pipewire_status or {}).get("running")):
                    self._apply_spotify_context(ctx)
            self.game_status.setText("Game running in background; Spotify has priority.")
            self._refresh_game_profiles_status(active=None)
            return

        if winner in {"focused_game", "game"}:
            target_rule = ctx["target_rule"]
            target_focused = ctx["target_focused"]
            target_profile = ctx["target_profile"]
            if self._active_game_profile is None:
                self._return_profile = (self._spotify_return_profile
                                        or self._return_base_profile(device_id))
            elif self._return_profile is None:
                self._return_profile = self._return_base_profile(device_id)
            base = self._return_profile or self._return_base_profile(device_id)
            if target_rule is not None:
                target_profile = resolve_game_profile(target_rule, base)

            if self._game_target_active(target_profile, target_rule, target_focused):
                self._active_game_profile = target_profile
                self._refresh_game_profiles_status(active=target_profile)
                if target_profile is not None:
                    context = "focused" if target_focused else "background"
                    self.game_status.setText(
                        f"Active game profile: {target_profile.name} ({context})")
                return

            if not self._activate_profile(target_profile, apply_to_apo=True):
                # Unsaved editor edits: keep them and retry on a later poll.
                self._refresh_game_profiles_status(active=None)
                return
            # A game taking over from Spotify owns the engine now; forget the
            # Spotify return state so a later pause cannot restore over the game.
            if self._active_spotify_profile is not None or self._spotify_return_profile is not None:
                self._clear_active_spotify()
            self._active_game_rule = target_rule
            self._active_game_focused = target_focused
            self._active_game_profile = target_profile
            context = "focused" if target_focused else "background"
            if self._pipewire:
                self.game_status.setText(
                    f"Active game profile: {target_profile.name} ({context})")
            self._refresh_game_profiles_status(active=target_profile)
            return

        # Base context: restore the profile that was active before the game.
        if self._active_game_profile is None:
            self.game_status.setText("No game rule is currently active.")
            self._refresh_game_profiles_status()
            return
        previous = self._return_profile
        if previous is not None:
            if not self._activate_profile(previous, apply_to_apo=True):
                # Unsaved editor edits: stay on the game state and retry later.
                self._refresh_game_profiles_status()
                return
            self._clear_active_game()
            self.game_status.setText("Game closed; restored the previous profile.")
        else:
            self._clear_active_game()
            self.game_status.setText("Game closed.")
        self._refresh_game_profiles_status()

    def _auto_spotify_switch_changed(self, enabled):
        if not self._pipewire:
            return
        device_id = self.device.currentData()
        tagged = any(
            p.device_id == device_id and (getattr(p, "spotify_profile", False) or getattr(p, "spotify_artists", None))
            for p in self.profiles
        )
        if enabled and not tagged:
            QMessageBox.information(
                self, "Tag a Spotify profile first",
                "In Troubleshooting > AudioLab PipeWire engine, tick 'Use the current EQ profile while Spotify plays' "
                "(and/or list artists) on a saved profile before enabling automatic Spotify switching.")
            self.auto_spotify_switch.blockSignals(True)
            self.auto_spotify_switch.setChecked(False)
            self.auto_spotify_switch.blockSignals(False)
            return
        self.settings = load_app_settings()
        self.settings["auto_switch_spotify"] = enabled
        save_app_settings(self.settings)
        if enabled:
            self.spotify_timer.start()
            self.spotify_status.setText("Watching Spotify playback...")
            self._poll_spotify_profile()
        else:
            if (self._active_spotify_profile is not None and self._spotify_return_profile is not None
                    and self._active_game_profile is None
                    and self._has_unsaved_changes()
                    and not self._confirm_leave_unsaved("turn off automatic Spotify switching")):
                self.auto_spotify_switch.blockSignals(True)
                self.auto_spotify_switch.setChecked(True)
                self.auto_spotify_switch.blockSignals(False)
                return
            self.spotify_timer.stop()
            if (self._active_spotify_profile is not None and self._spotify_return_profile is not None
                    and self._active_game_profile is None):
                self._activate_profile(self._spotify_return_profile, apply_to_apo=True,
                                       status_target="spotify", force=True)
            self._clear_active_spotify()
            self.spotify_status.setText("Automatic Spotify switching is off.")

    def _poll_spotify_profile(self):
        """Apply the Spotify-tagged / artist-mapped profile while Spotify plays."""
        if not self._pipewire or not self.auto_spotify_switch.isChecked():
            return
        # Don't fight active measurement/A/B/bypass/device recovery flows.
        if (self._ab_test_active or (self._measure_worker is not None and self._measure_worker.isRunning())
                or self._bypass_restore_profile is not None or self._pw_recovering):
            self.spotify_status.setText(
                "Spotify switching paused while A/B, measurement, bypass or output-device recovery is active.")
            return
        if not (self._last_pipewire_status or {}).get("running"):
            self.spotify_status.setText("Spotify switching paused while the EQ engine is off.")
            return
        ctx = self._resolve_auto_context(
            include_games=bool(self.auto_game_switch.isChecked()
                               or (self._active_game_profile is not None
                                   and self._active_game_focused)),
            include_spotify=True)
        self._apply_spotify_context(ctx)

    def _apply_spotify_context(self, ctx):
        """Apply or restore Spotify state from an already-resolved context."""
        if ctx["spotify_error"] is not None:
            self.spotify_status.setText(f"Could not read Spotify playback: {ctx['spotify_error']}")
            return
        # Context priority: a focused game wins over Spotify; a background
        # game is lower priority and Spotify may take over while it plays.
        if ctx["winner"] == "focused_game":
            game_name = None
            if ctx["target_rule"] is not None:
                game_name = ctx["target_rule"].name
            if ctx["target_profile"] is not None:
                game_name = ctx["target_profile"].name
            if self._active_game_profile is not None:
                game_name = self._active_game_profile.name
            game_name = game_name or "game"
            self.spotify_status.setText(
                f"Spotify switching paused while game profile '{game_name}' is active.")
            return
        if ctx["winner"] == "spotify" and self._active_game_profile is not None:
            # Spotify outranks a background game (including a focused game that
            # just lost focus): clear game ownership and keep its base profile
            # as the profile to restore when Spotify stops.
            game_return = self._return_profile
            self._clear_active_game()
            if self._spotify_return_profile is None and game_return is not None:
                self._spotify_return_profile = game_return
        if not (self._last_pipewire_status or {}).get("running"):
            self.spotify_status.setText("Spotify switching paused while the EQ engine is off.")
            return
        playback = ctx["spotify_playback"]
        if playback is None:
            playback_text = "Spotify is not running."
        elif playback.playing:
            playback_text = (f"Spotify: {playback.title} - {playback.artist}" if playback.title and playback.artist
                             else f"Spotify: {playback.title or playback.artist}" if (playback.title or playback.artist)
                             else "Spotify is playing.")
        else:
            playback_text = f"Spotify {playback.status.lower()}."
        matched = ctx["spotify_match"]
        if matched is None:
            if self._active_spotify_profile is None:
                if playback is not None and playback.playing:
                    self.spotify_status.setText(
                        f"{playback_text} No saved profile is tagged for Spotify on this headset.")
                else:
                    self.spotify_status.setText(playback_text)
                return
            if self._spotify_return_profile is not None:
                if not self._activate_profile(self._spotify_return_profile, apply_to_apo=True,
                                              status_target="spotify"):
                    # Unsaved editor edits: keep them and retry on a later poll.
                    return
            self._active_spotify_profile = None
            self._spotify_return_profile = None
            if playback is not None and playback.playing:
                self.spotify_status.setText(f"{playback_text} No saved profile is tagged for Spotify on this headset.")
            else:
                self.spotify_status.setText("Spotify stopped; restored the previous profile.")
            return
        if matched == self._active_spotify_profile:
            # If something else changed the engine meanwhile, re-apply below.
            if (self._last_pipewire_status or {}).get("profile") == matched.name:
                self.spotify_status.setText(f"Active Spotify profile: {matched.name} | {playback_text}")
                return
        if self._active_spotify_profile is None:
            if self._spotify_return_profile is not None:
                return_profile = self._spotify_return_profile
            else:
                return_profile = self.profile
                if (getattr(return_profile, "game_executable", "").strip()
                        or return_profile.source in {"game_auto", "game_template"}
                        or return_profile == matched):
                    return_profile = self._return_base_profile(ctx["device_id"])
        else:
            return_profile = self._spotify_return_profile
        if not self._activate_profile(matched, apply_to_apo=True, status_target="spotify"):
            # Unsaved editor edits: keep them and retry on a later poll.
            return
        if self._spotify_return_profile is None and return_profile is not None:
            self._spotify_return_profile = return_profile
        self._active_spotify_profile = matched
        status = self._last_pipewire_status or {}
        if status.get("running") and status.get("profile") == matched.name:
            self.spotify_status.setText(f"Active Spotify profile: {matched.name} | {playback_text}")
        else:
            # Apply failed: forget the active match so the next poll retries.
            self._active_spotify_profile = None

    def _activate_profile(self, profile, apply_to_apo=False, status_target="game", *, force=False):
        if (not force and self._has_unsaved_changes()
                and profile.to_dict() != self.profile.to_dict()):
            label = self.spotify_status if status_target == "spotify" else self.game_status
            label.setText(
                f"Automatic switching paused: '{self.profile.name}' has unsaved changes. "
                "Save or revert them to resume automatic switching.")
            self._update_dirty_indicator()
            return False
        # Editor gets its own copy so later slider edits cannot mutate the
        # saved list object before Save is clicked.
        self.profile = deepcopy(profile)
        self._temporary_baseline = self.profile.to_dict()
        self._update_dirty_indicator()
        self.profile_choice.blockSignals(True)
        index = next((i for i in range(self.profile_choice.count())
                      if self.profile_choice.itemData(i) == self.profile), -1)
        if index < 0:
            # Startup sync builds the editor profile from engine state, so the
            # restored profile may be a value copy rather than the dropdown's
            # object; fall back to matching by name so the dropdown still updates.
            index = next((i for i in range(self.profile_choice.count())
                          if self.profile_choice.itemText(i) == self.profile.name), -1)
        self.profile_choice.blockSignals(False)
        if index >= 0:
            self.profile_choice.setCurrentIndex(index)
        for slider, gain in zip(self.sliders, self.profile.graphic_gains):
            _set_slider_gain(slider, gain)
        self._sync_slider_labels()
        self._sync_preamp_control()
        self._reload_band_rows()
        self._sync_spotify_controls()
        if hasattr(self, "apo_target_pattern"):
            self.apo_target_pattern.setText(getattr(self.profile, "apo_device_pattern", ""))
            self._refresh_apo_devices()
        if not apply_to_apo:
            self._refresh_game_profiles_status(active=self._active_game_profile)
            return True
        if self._pipewire:
            label = self.spotify_status if status_target == "spotify" else self.game_status
            label_name = "Active Spotify profile" if status_target == "spotify" else "Active game profile"
            if self._apply_pipewire(announce=False, profile=profile):
                label.setText(f"{label_name}: {profile.name}")
            else:
                label.setText(f"Could not apply {profile.name} through PipeWire")
            self._refresh_game_profiles_status(active=self._active_game_profile)
            return True
        config = discover_apo_config()
        if config is None:
            self.game_status.setText("Game profile selected; apply APO once to set its config path.")
            self._refresh_game_profiles_status(active=self._active_game_profile)
            return True
        try:
            backup = apply_profile_to_config(profile, config)
            remember_config_path(config)
            self._sync_native_bridge()
            if backup is None:
                self.game_status.setText(f"Active game profile already applied: {profile.name}")
            else:
                self.game_status.setText(f"Active game profile: {profile.name}")
        except (OSError, UnicodeError, ValueError) as error:
            self.game_status.setText(f"Could not apply {profile.name}: {error}")
        self._refresh_game_profiles_status(active=self._active_game_profile)
        return True

    def _refresh_game_profiles_status(self, active=None):
        if not hasattr(self, "game_profiles_status"):
            return
        device_id = self.device.currentData()
        rules = [r for r in self.game_rules if r.has_matchers()]
        legacy = [p for p in self.profiles
                  if p.device_id == device_id and p.game_executable.strip()]
        if not rules and not legacy:
            self.game_profiles_status.setText(
                "Game rules: none. Create one in Personalize with an executable or Steam app ID; "
                "rules are shared across headset profiles.")
            return
        active = active or self._active_game_profile
        parts = []
        for rule in rules[:6]:
            marker = "*" if (self._active_game_rule is rule
                             or (active is not None and active.name == rule.name)) else "-"
            curve = "this headset curve" if device_id in rule.device_curves else "layered on Personal"
            parts.append(f"{marker} {rule.name} [{rule.matcher_summary()}] ({curve})")
        for p in legacy[:6]:
            marker = "*" if active is not None and p.name == active.name else "-"
            parts.append(f"{marker} {p.name} [{p.game_executable}]")
        extra = "" if len(rules) + len(legacy) <= 12 else f" (+{len(rules) + len(legacy) - 12} more)"
        prefix = ""
        if active is not None:
            prefix = f"Active game profile: {active.name}"
            prefix += " (focused)" if self._active_game_focused else " (background)"
            prefix += ". "
        self.game_profiles_status.setText(prefix + "Game rules: " + "; ".join(parts) + extra)

    def _refresh_game_rule_choices(self, selected_id=None):
        if not hasattr(self, "game_rule_pick"):
            return
        current = selected_id or self.game_rule_pick.currentData()
        self.game_rule_pick.blockSignals(True)
        self.game_rule_pick.clear()
        self.game_rule_pick.addItem("New / select a rule...", None)
        for rule in self.game_rules:
            self.game_rule_pick.addItem(f"{rule.name} [{rule.matcher_summary()}]", rule.id)
        index = self.game_rule_pick.findData(current)
        self.game_rule_pick.setCurrentIndex(index if index >= 0 else 0)
        self.game_rule_pick.blockSignals(False)

    def _game_rule_selected(self, _index):
        rule_id = self.game_rule_pick.currentData() if hasattr(self, "game_rule_pick") else None
        if not rule_id:
            return
        rule = next((r for r in self.game_rules if r.id == rule_id), None)
        if rule is None:
            return
        self.game_name.setText(rule.name)
        self.game_executable.setText(rule.executables[0] if rule.executables else "")
        self.game_steam_appid.setText(", ".join(rule.steam_appids))
        idx = self.game_goal.findData(rule.goal)
        if idx >= 0:
            self.game_goal.setCurrentIndex(idx)
        self.game_use_current_curve.setChecked(self.device.currentData() in rule.device_curves)
        self.game_recommendation.setText(
            f"Editing rule '{rule.name}' ({rule.matcher_summary()}). "
            "Change the matchers, goal or curve option, then click 'Create / update game rule'.")

    def _delete_game_rule(self):
        rule_id = self.game_rule_pick.currentData() if hasattr(self, "game_rule_pick") else None
        if not rule_id:
            QMessageBox.information(self, "No rule selected", "Select a saved game rule to delete.")
            return
        rule = next((r for r in self.game_rules if r.id == rule_id), None)
        if rule is None:
            return
        answer = QMessageBox.question(
            self, "Delete game rule?",
            f"Delete the game rule '{rule.name}' for every headset?",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if answer != QMessageBox.Yes:
            return
        self.game_rules = [r for r in self.game_rules if r.id != rule_id]
        self.rule_store.save(self.game_rules)
        if self._active_game_rule is rule:
            self._active_game_rule = None
        self._refresh_game_rule_choices()
        self._refresh_game_profiles_status()
        self.game_status.setText(f"Deleted game rule: {rule.name}")

    def _simple_page(self):
        page = QWidget()
        layout = _compact_layout(QVBoxLayout(page), (0, 4, 0, 0), 8)
        intro = _wrapped_label(
            "10-band graphic equalizer (+/-12 dB). Adjust sliders, then Save profile. "
            "Use Troubleshooting if you don't hear a change.",
            muted=True,
        )
        layout.addWidget(intro)
        row = QHBoxLayout()
        row.setSpacing(4)
        self.sliders = []
        self.slider_value_labels = []
        for i, freq in enumerate(GRAPHIC_FREQUENCIES):
            col = QVBoxLayout()
            label = QLabel(f"{freq} Hz"); label.setAlignment(Qt.AlignCenter)
            slider = QSlider(Qt.Vertical); slider.setRange(GAIN_SLIDER_MIN, GAIN_SLIDER_MAX)
            slider.setSingleStep(1); slider.setPageStep(GAIN_STEPS_PER_DB)
            slider.setToolTip("0.1 dB steps (Page Up / Page Down = 1 dB; mouse wheel = 0.1 dB)")
            slider.setValue(_gain_to_slider(self.profile.graphic_gains[i]))
            slider.valueChanged.connect(lambda v, n=i: self._set_gain(n, v))
            value = QLabel(self._format_db(self.profile.graphic_gains[i])); value.setAlignment(Qt.AlignCenter)
            col.addWidget(label); col.addWidget(slider, 1); col.addWidget(value)
            row.addLayout(col); self.sliders.append(slider); self.slider_value_labels.append(value)
        layout.addLayout(row)
        quick = QHBoxLayout()
        quick.setSpacing(6)
        for text, delta in (("Bass +1 dB", (1, [0,1,2])), ("Bass -1 dB", (-1, [0,1,2])), ("Treble +1 dB", (1, [7,8,9])), ("Treble -1 dB", (-1, [7,8,9]))):
            b = QPushButton(text)
            b.clicked.connect(lambda checked=False, d=delta[0], idxs=delta[1]: self._nudge_bands(idxs, d))
            quick.addWidget(b)
        reset = QPushButton("Reset flat")
        reset.clicked.connect(self._reset_flat)
        quick.addWidget(reset)
        quick.addStretch(1)
        layout.addLayout(quick)

        preamp_row = QHBoxLayout()
        preamp_row.setSpacing(6)
        preamp_row.addWidget(QLabel("Output gain (preamp)"))
        self.preamp_spin = QDoubleSpinBox()
        self.preamp_spin.setRange(-24.0, 12.0)
        self.preamp_spin.setDecimals(1)
        self.preamp_spin.setSingleStep(0.5)
        self.preamp_spin.setSuffix(" dB")
        self.preamp_spin.setToolTip("Overall output level written to Equalizer APO. Use negative values to prevent clipping when boosting bands.")
        self.preamp_spin.setValue(float(self.profile.preamp_db))
        self.preamp_spin.valueChanged.connect(self._preamp_changed)
        preamp_row.addWidget(self.preamp_spin)
        auto_headroom = QPushButton("Auto headroom")
        auto_headroom.setToolTip("Set preamp to the negative peak boost so boosted EQ is less likely to clip.")
        auto_headroom.clicked.connect(self._auto_headroom)
        zero_preamp = QPushButton("0 dB")
        zero_preamp.clicked.connect(lambda: self.preamp_spin.setValue(0.0))
        preamp_row.addWidget(auto_headroom)
        preamp_row.addWidget(zero_preamp)
        preamp_row.addStretch(1)
        layout.addLayout(preamp_row)
        warning_row = QHBoxLayout()
        warning_row.setSpacing(6)
        self.headroom_warning = QLabel("")
        self.headroom_warning.setWordWrap(True)
        self.headroom_warning.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
        self.headroom_warning.setStyleSheet(f"color: {self._theme['warning']};")
        self.apply_headroom_btn = QPushButton("Apply recommended headroom")
        self.apply_headroom_btn.setToolTip("Set preamp to the suggested headroom value.")
        self.apply_headroom_btn.clicked.connect(self._auto_headroom)
        self.apply_headroom_btn.setVisible(False)
        warning_row.addWidget(self.headroom_warning, 1)
        warning_row.addWidget(self.apply_headroom_btn)
        layout.addLayout(warning_row)
        self._update_headroom_warning()
        layout.addStretch(1)
        return page

    def _format_db(self, value: float) -> str:
        v = round(float(value), 1)
        return f"{v:+.1f} dB"

    def _sync_slider_labels(self):
        if not hasattr(self, "slider_value_labels"):
            return
        for i, label in enumerate(self.slider_value_labels):
            if i < len(self.profile.graphic_gains):
                label.setText(self._format_db(self.profile.graphic_gains[i]))

    def _sync_preamp_control(self):
        if not hasattr(self, "preamp_spin"):
            return
        self.preamp_spin.blockSignals(True)
        self.preamp_spin.setValue(float(getattr(self.profile, "preamp_db", 0.0)))
        self.preamp_spin.blockSignals(False)
        self._update_headroom_warning()

    def _update_headroom_warning(self):
        if not hasattr(self, "headroom_warning"):
            return
        peak = max([0.0] + [float(v) for v in self.profile.graphic_gains]
                   + [float(b.gain_db) for b in self.profile.parametric_bands if b.enabled])
        preamp = float(getattr(self.profile, "preamp_db", 0.0))
        headroom = preamp + peak
        recommended = -peak
        show_apply = False
        if headroom > 0.5:
            self.headroom_warning.setText(
                f"Clipping risk: peak boost +{peak:.1f} dB with preamp {preamp:+.1f} dB (effective +{headroom:+.1f} dB). "
                f"Recommended headroom: {recommended:.1f} dB.")
            show_apply = abs(preamp - recommended) > 0.05
        elif peak > 0 and preamp == 0.0:
            self.headroom_warning.setText(
                f"Tip: boosts peak at +{peak:.1f} dB (preamp 0.0 dB). Apply headroom ({recommended:.1f} dB) if you hear distortion.")
            show_apply = True
        elif peak > 0:
            self.headroom_warning.setText(
                f"Headroom OK: peak boost +{peak:.1f} dB, preamp {preamp:+.1f} dB (effective {headroom:+.1f} dB).")
        else:
            self.headroom_warning.setText("")
        if hasattr(self, "apply_headroom_btn"):
            self.apply_headroom_btn.setVisible(show_apply)
            if show_apply:
                self.apply_headroom_btn.setText(f"Apply recommended headroom ({recommended:.1f} dB)")

    def _load_profile_into_ui(self, profile: EqualizerProfile, *, status: str | None = None):
        # Editor works on its own copy; saved profiles in self.profiles are not
        # mutated by slider edits until save_profile() is clicked.
        self.profile = deepcopy(profile)
        self._temporary_baseline = None
        if (profile.source in {"game_template", "game_auto", "bypass"}
                and not any(self._is_same_profile(p, profile) for p in self.profiles)):
            self._temporary_baseline = self.profile.to_dict()
        self._refresh_profile_choices(profile.name)
        self._reload_band_rows()
        for slider, gain in zip(self.sliders, profile.graphic_gains):
            _set_slider_gain(slider, gain)
        self._sync_slider_labels()
        self._sync_preamp_control()
        self._sync_spotify_controls()
        if hasattr(self, "apo_target_pattern"):
            self.apo_target_pattern.setText(getattr(profile, "apo_device_pattern", ""))
            self._refresh_apo_devices()
        self._update_dirty_indicator()
        if status:
            self._schedule_auto_apply(status)

    def _nudge_bands(self, indexes, delta: float):
        for i in indexes:
            self.profile.graphic_gains[i] = max(-12.0, min(12.0, self.profile.graphic_gains[i] + delta))
            _set_slider_gain(self.sliders[i], self.profile.graphic_gains[i])
        self._sync_slider_labels()
        if hasattr(self, "response_graph"):
            self.response_graph.update()
        self._update_headroom_warning()
        self._schedule_auto_apply("Quick EQ adjustment")

    def _preamp_changed(self, value):
        self.profile.preamp_db = float(value)
        if hasattr(self, "response_graph"):
            self.response_graph.update()
        self._update_headroom_warning()
        self._schedule_auto_apply("Output gain changed")

    def _auto_headroom(self):
        peak = max([0.0] + [float(v) for v in self.profile.graphic_gains]
                   + [float(b.gain_db) for b in self.profile.parametric_bands if b.enabled])
        target = -peak
        self.preamp_spin.setValue(float(target))
        self._set_status_indicator("ready", f"Preamp set to {target:+.1f} dB for headroom")

    def _reset_flat(self):
        for i in range(len(self.profile.graphic_gains)):
            self.profile.graphic_gains[i] = 0.0
            self.sliders[i].setValue(0)
        self.profile.preamp_db = 0.0
        self._sync_slider_labels()
        self._sync_preamp_control()
        if hasattr(self, "response_graph"):
            self.response_graph.update()
        self._update_headroom_warning()
        self._schedule_auto_apply("Reset to flat")

    def _visualizer_page(self):
        self.visualizer_page = VisualizerPage(
            target_sink_getter=self._pw_selected_output,
            pipewire_enabled=self._pipewire,
            engine_running_getter=lambda: bool((self._last_pipewire_status or {}).get("running")),
        )
        return self.visualizer_page

    def _advanced_page(self):
        page = QWidget()
        layout = _compact_layout(QVBoxLayout(page), (0, 4, 0, 0), 8)
        layout.addWidget(QLabel("Parametric EQ bands"))
        self.response_graph = ResponseGraph(self.profile)
        layout.addWidget(self.response_graph)
        self.band_form = QFormLayout()
        self.band_form.setHorizontalSpacing(10)
        self.band_form.setVerticalSpacing(6)
        layout.addLayout(self.band_form)
        self.band_controls = []
        self._reload_band_rows()
        add = QPushButton("Add parametric band")
        add.clicked.connect(self.add_band)
        add_row = QHBoxLayout()
        add_row.addWidget(add)
        add_row.addStretch(1)
        layout.addLayout(add_row)
        layout.addWidget(_wrapped_label(
            "Bands are processed by AudioLab's double-precision biquad engine.", muted=True))
        layout.addStretch(1)
        return page

    def _reload_band_rows(self):
        self.response_graph.set_profile(self.profile)
        while self.band_form.rowCount():
            self.band_form.removeRow(0)
        self.band_controls = []
        for index, band in enumerate(self.profile.parametric_bands):
            self._add_band_row(index, band)

    def _add_band_row(self, index, band):
        freq = QDoubleSpinBox(); freq.setRange(20, 20000); freq.setValue(band.frequency); freq.setSuffix(" Hz")
        gain = QDoubleSpinBox(); gain.setRange(-12, 12); gain.setValue(band.gain_db); gain.setSuffix(" dB")
        q = QDoubleSpinBox(); q.setRange(0.1, 10); q.setSingleStep(0.1); q.setValue(band.q)
        self.band_form.addRow(f"Band {index + 1} - Fc / Gain / Q", self._triple(freq, gain, q))
        self.band_controls.append((freq, gain, q))
        for widget, attr in ((freq, "frequency"), (gain, "gain_db"), (q, "q")):
            widget.valueChanged.connect(lambda value, ix=index, a=attr: self._band_changed(ix, a, value))

    def _triple(self, *widgets):
        box = QWidget(); row = QHBoxLayout(box); row.setContentsMargins(0, 0, 0, 0)
        for widget in widgets: row.addWidget(widget)
        return box

    def add_band(self):
        band = PeakingBand(1000)
        self.profile.parametric_bands.append(band)
        self._add_band_row(len(self.profile.parametric_bands) - 1, band)
        self._schedule_auto_apply("Band added")

    def _band_changed(self, index, attr, value):
        setattr(self.profile.parametric_bands[index], attr, value)
        self.response_graph.update()
        self._schedule_auto_apply("Parametric EQ changed")

    def _tools_page(self):
        page = QWidget()
        layout = _compact_layout(QVBoxLayout(page), (0, 0, 0, 0), 6)
        tabs = QTabBar()
        tabs.setExpanding(False)
        tab_stack = _PageStack()
        tabs.currentChanged.connect(tab_stack.setCurrentIndex)
        tab_stack.currentChanged.connect(tabs.setCurrentIndex)

        # --- Guided personalization tab ---
        guided = QWidget()
        g_layout = _compact_layout(QVBoxLayout(guided), (8, 8, 8, 8), 8)
        help_label = _wrapped_label(
            "Answer a few listening questions to build a starting EQ. This is not a hearing test.\n"
            "Best way: play a song you know well in Spotify/YouTube/your game at a comfortable volume, "
            "then answer below. Use 'Play reference sample' if you want a built-in sample. Tone previews "
            "are optional and softer than before. When you're done, click Create personal profile, "
            "then fine-tune with the sliders."
        )
        g_layout.addWidget(help_label)

        sample_row = QHBoxLayout()
        sample_row.setSpacing(6)
        play_sample = QPushButton("Play reference sample")
        play_sample.setToolTip("Play a gentle built-in audio sample (not your own music). For best results, use your own music instead.")
        play_sample.clicked.connect(self.play_reference_sample)
        stop_sample = QPushButton("Stop sample")
        stop_sample.clicked.connect(self.player.stop)
        sample_row.addWidget(play_sample)
        sample_row.addWidget(stop_sample)
        sample_row.addStretch(1)
        g_layout.addLayout(sample_row)

        self.ratings = []
        for question in QUESTIONS:
            card = QFrame()
            card.setObjectName("questionCard")
            card_layout = _compact_layout(QHBoxLayout(card), (10, 6, 10, 6), 10)
            text_col = QVBoxLayout()
            text_col.setSpacing(1)
            prompt = _wrapped_label(question.prompt, bold=True)
            detail = _wrapped_label(question.help_text, muted=True)
            text_col.addWidget(prompt)
            text_col.addWidget(detail)
            card_layout.addLayout(text_col, 1)

            controls = QVBoxLayout()
            controls.setSpacing(4)
            choice = QComboBox()
            for value, label in RATING_OPTIONS:
                choice.addItem(label, value)
            choice.setCurrentIndex(5)  # Sounds good (11-level scale)
            choice.setMinimumWidth(180)
            choice.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
            controls.addWidget(choice)
            if question.frequency:
                preview = QPushButton(f"Preview {question.frequency} Hz tone")
                preview.setToolTip("Optional: play a short, gentle tone for this range. Use your own music when possible.")
                preview.clicked.connect(lambda checked=False, f=question.frequency: self.play_tone(f, 0.0, seconds=1.4))
                controls.addWidget(preview)
            card_layout.addLayout(controls, 0)
            self.ratings.append(choice)
            g_layout.addWidget(card)

        action_row = QHBoxLayout()
        action_row.setSpacing(6)
        make = QPushButton("Create personal profile")
        make.clicked.connect(self.create_personal)
        self.live_ab_btn = QPushButton("Live A/B (your music)")
        self.live_ab_btn.setToolTip("Switch between your current EQ and flat while your own music plays. Click again to stop and restore.")
        self.live_ab_btn.clicked.connect(self._toggle_live_ab_test)
        action_row.addWidget(make)
        action_row.addWidget(self.live_ab_btn)
        action_row.addStretch(1)
        g_layout.addLayout(action_row)
        g_layout.addStretch(1)
        tabs.addTab("Guided personalization")
        tab_stack.addWidget(guided)

        # --- Starter presets tab ---
        presets_tab = QWidget()
        pv_layout = _compact_layout(QVBoxLayout(presets_tab), (8, 8, 8, 8), 8)
        presets_box = QGroupBox("Starter presets (not your saved personal profiles)")
        pr_layout = _compact_layout(QVBoxLayout(presets_box), (12, 10, 12, 8), 6)
        preset_pick_row = QHBoxLayout()
        preset_pick_row.setSpacing(6)
        preset_pick_row.addWidget(QLabel("Load starter preset:"))
        self.preset_pick = QComboBox()
        self.preset_pick.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.preset_pick.setMinimumContentsLength(12)
        self.preset_pick.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._refresh_preset_choices()
        preset_pick_row.addWidget(self.preset_pick, 1)
        pr_layout.addLayout(preset_pick_row)
        preset_buttons = QHBoxLayout()
        preset_buttons.setSpacing(6)
        apply_preset = QPushButton("Load starter preset")
        apply_preset.setToolTip("Loads a starter preset into the editor. It does NOT overwrite your saved profiles until you Save.")
        apply_preset.clicked.connect(self.apply_preset_profile)
        import_preset = QPushButton("Import AutoEQ...")
        import_preset.setToolTip("Import an AutoEQ GraphicEQ.txt or ParametricEQ.txt file for your headset.")
        import_preset.clicked.connect(self.import_eq_file)
        preset_buttons.addWidget(apply_preset)
        preset_buttons.addWidget(import_preset)
        preset_buttons.addStretch(1)
        pr_layout.addLayout(preset_buttons)
        pv_layout.addWidget(presets_box)
        pv_layout.addWidget(_wrapped_label(
            "Starter presets load into the editor only. Fine-tune the curve, then click Save profile to keep it.",
            muted=True,
        ))
        pv_layout.addStretch(1)
        tabs.addTab("Starter presets")
        tab_stack.addWidget(presets_tab)

        # --- Game EQ rules tab ---
        rules_tab = QWidget()
        r_layout = _compact_layout(QVBoxLayout(rules_tab), (8, 8, 8, 8), 8)
        game_box = QGroupBox("Game EQ rules (shared across headsets)")
        g_layout = _compact_layout(QVBoxLayout(game_box), (12, 10, 12, 8), 8)
        g_layout.addWidget(_wrapped_label(
            "Game rules are stored once for all headsets and match the focused game window or running "
            "processes. Each headset can keep its own tuned curve for a rule; otherwise the rule's "
            "offsets are layered onto that headset's Personal profile. No live game-audio analysis.",
            muted=True,
        ))

        form = QFormLayout()
        form.setHorizontalSpacing(10)
        form.setVerticalSpacing(6)
        saved_rule_row = QHBoxLayout()
        saved_rule_row.setSpacing(6)
        self.game_rule_pick = QComboBox()
        self.game_rule_pick.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.game_rule_pick.setMinimumContentsLength(12)
        self.game_rule_pick.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.game_rule_pick.currentIndexChanged.connect(self._game_rule_selected)
        delete_rule = QPushButton("Delete selected rule")
        delete_rule.clicked.connect(self._delete_game_rule)
        saved_rule_row.addWidget(self.game_rule_pick, 1)
        saved_rule_row.addWidget(delete_rule)
        form.addRow("Saved rule", saved_rule_row)

        installed_row = QHBoxLayout()
        installed_row.setSpacing(6)
        self.installed_game_pick = QComboBox()
        self.installed_game_pick.addItem("Select a detected game (optional)", None)
        self.installed_game_pick.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.installed_game_pick.setMinimumContentsLength(10)
        self.installed_game_pick.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        scan_games = QPushButton("Scan installed games")
        scan_games.setToolTip("Scan common Steam/Epic/Heroic locations for installed games (files/folders only).")
        scan_games.clicked.connect(self._scan_installed_games)
        use_game = QPushButton("Use selected")
        use_game.clicked.connect(self._use_installed_game)
        installed_row.addWidget(self.installed_game_pick, 1)
        installed_row.addWidget(scan_games)
        installed_row.addWidget(use_game)
        form.addRow("Installed game", installed_row)

        self.game_name = QLineEdit()
        self.game_name.setPlaceholderText("Game name (e.g. Fortnite, World of Warships, Metro Exodus)")
        form.addRow("Game name", self.game_name)

        self.game_goal = QComboBox()
        self.game_goal.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.game_goal.setMinimumContentsLength(12)
        self.game_goal.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        for key, label in list_game_types():
            self.game_goal.addItem(label, key)
        idx = self.game_goal.findData("open_world_rpg")
        if idx >= 0:
            self.game_goal.setCurrentIndex(idx)
        form.addRow("Game type", self.game_goal)

        exe_row = QHBoxLayout()
        exe_row.setSpacing(6)
        self.game_executable = QLineEdit()
        self.game_executable.setPlaceholderText("Executable for auto-switch, e.g. FortniteClient-Win64-Shipping.exe")
        pick_exe = QPushButton("Pick running process")
        pick_exe.clicked.connect(self._pick_game_executable)
        exe_row.addWidget(self.game_executable, 1)
        exe_row.addWidget(pick_exe)
        form.addRow("Executable", exe_row)

        self.game_steam_appid = QLineEdit()
        self.game_steam_appid.setPlaceholderText("Optional Steam app ID(s), comma-separated, e.g. 1172470")
        form.addRow("Steam app IDs", self.game_steam_appid)

        self.game_use_current_curve = QCheckBox("Use the current curve for this headset")
        self.game_use_current_curve.setChecked(True)
        self.game_use_current_curve.setToolTip(
            "Store this headset's current EQ curve on the rule. Unchecked: only store the generic rule "
            "offsets so every headset layers them on its own Personal profile.")
        form.addRow(self.game_use_current_curve)
        g_layout.addLayout(form)

        game_row = QHBoxLayout()
        game = QPushButton("Create / update game rule")
        game.clicked.connect(self.create_game_rule)
        game_row.addWidget(game)
        game_row.addStretch(1)
        g_layout.addLayout(game_row)

        self.game_recommendation = _wrapped_label(
            "Tip: enter a game name to get a recommended type (Fortnite, World of Warships, Metro series supported).",
            muted=True,
        )
        g_layout.addWidget(self.game_recommendation)
        self.game_name.textChanged.connect(self._update_game_recommendation)
        self.game_executable.textChanged.connect(self._update_game_recommendation)
        self._refresh_game_rule_choices()
        r_layout.addWidget(game_box)
        r_layout.addStretch(1)
        tabs.addTab("Game EQ rules")
        tab_stack.addWidget(rules_tab)

        layout.addWidget(tabs)
        layout.addWidget(tab_stack)
        return page

    def _target_audio_device(self):
        """Route test tones to the headset endpoint AudioLab is equalizing."""
        endpoint, _ = resolve_measurement_endpoint(self.profile)
        if not endpoint:
            return QMediaDevices.defaultAudioOutput()
        for device in QMediaDevices.audioOutputs():
            device_id = bytes(device.id()).decode("utf-8", "ignore")
            if endpoint.casefold() in device_id.casefold():
                return device
        return None

    def play_tone(self, frequency, gain_db=0.0, seconds=2.0):
        tone_path = self.tone_dir / f"tone-{frequency}-{gain_db:g}-{seconds:g}s.wav"
        write_test_tone(tone_path, frequency, gain_db, seconds=seconds)
        self._play_audio_file(tone_path)

    def play_reference_sample(self):
        sample_path = self.tone_dir / "reference-sample.wav"
        if not sample_path.exists():
            write_reference_clip(sample_path)
        self._play_audio_file(sample_path)

    def _play_audio_file(self, path: Path):
        target = self._target_audio_device()
        if target is not None:
            self.audio_output.setDevice(target)
        self.player.stop()
        self.player.setSource(QUrl.fromLocalFile(str(path)))
        self.player.play()

    def _set_gain(self, index, value):
        gain = _slider_to_gain(value)
        self.profile.graphic_gains[index] = gain
        if hasattr(self, "slider_value_labels") and index < len(self.slider_value_labels):
            self.slider_value_labels[index].setText(self._format_db(gain))
        if hasattr(self, "response_graph"):
            self.response_graph.update()
        self._update_headroom_warning()
        self._schedule_auto_apply("EQ changed")

    def _sync_native_bridge(self):
        if native_bridge_enabled(self.settings):
            export_profile_for_native(self.profile)

    def _is_same_profile(self, left: EqualizerProfile, right: EqualizerProfile) -> bool:
        return left.device_id == right.device_id and left.name == right.name

    def _has_unsaved_changes(self) -> bool:
        """True when the editor holds edits that are not in self.profiles."""
        profile = getattr(self, "profile", None)
        if profile is None:
            return False
        if (getattr(profile, "source", "") == "bypass"
                or getattr(self, "_bypass_restore_profile", None) is not None):
            return False
        current = profile.to_dict()
        if self._temporary_baseline is not None and current == self._temporary_baseline:
            return False
        saved = next((p for p in self.profiles if self._is_same_profile(p, profile)), None)
        if saved is not None and saved.to_dict() == current:
            return False
        return True

    def _update_dirty_indicator(self):
        label = getattr(self, "dirty_label", None)
        if label is None:
            return
        dirty = self._has_unsaved_changes()
        label.setVisible(dirty)
        if dirty:
            label.setText("Unsaved changes")
            label.setStyleSheet(f"color: {self._theme['warning']}; font-weight: 600;")

    def _confirm_leave_unsaved(self, action_text: str) -> bool:
        """Ask whether to save or discard unsaved edits before they are replaced."""
        if not self._has_unsaved_changes():
            return True
        answer = QMessageBox.question(
            self, "Unsaved changes",
            f"'{self.profile.name}' has unsaved changes.\n\n"
            f"Do you want to save them before you {action_text}?\n\n"
            "Yes: save and continue\nNo: discard the changes and continue\nCancel: stay here",
            QMessageBox.Yes | QMessageBox.No | QMessageBox.Cancel,
            QMessageBox.Cancel)
        if answer == QMessageBox.Cancel:
            return False
        if answer == QMessageBox.Yes:
            self.save_profile(show_confirmation=False)
        return True

    def _select_profile_in_combo(self, name: str):
        combo = getattr(self, "profile_choice", None)
        if combo is None:
            return
        index = next((i for i in range(combo.count()) if combo.itemText(i) == name), -1)
        if index >= 0:
            combo.blockSignals(True)
            combo.setCurrentIndex(index)
            combo.blockSignals(False)

    def _unique_profile_name(self, desired: str, device_id: str) -> str:
        existing = {p.name.casefold() for p in self.profiles if p.device_id == device_id}
        if desired.casefold() not in existing:
            return desired
        suffix = 2
        while True:
            candidate = f"{desired} ({suffix})"
            if candidate.casefold() not in existing:
                return candidate
            suffix += 1

    def _save_profiles_merged(self, mutate=None) -> list[EqualizerProfile]:
        """Save profiles.json without clobbering edits made by another process.

        If the file changed on disk since our last load/save (another AudioLab
        window, a hand edit or a sync tool), reload it first and apply only the
        requested single-profile change to the latest copy.
        """
        base = [deepcopy(p) for p in self.profiles]
        if self.store.stamp() != self._profiles_stamp:
            try:
                on_disk = self.store.load()
            except (OSError, ValueError, KeyError, TypeError):
                on_disk = None
            if on_disk is not None:
                base = on_disk
        if mutate is not None:
            base = mutate(base)
        self.store.save(base)
        self._profiles_stamp = self.store.stamp()
        return base

    def save_profile(self, *_args, show_confirmation: bool = True):
        target = deepcopy(self.profile)

        def apply_change(profiles):
            found = next((i for i, p in enumerate(profiles)
                          if self._is_same_profile(p, target)), None)
            if found is None:
                profiles.append(deepcopy(target))
            else:
                profiles[found] = deepcopy(target)
            return profiles

        self.profiles = self._save_profiles_merged(apply_change)
        self._temporary_baseline = self.profile.to_dict()
        self._refresh_profile_choices(self.profile.name)
        self._sync_native_bridge()
        self._schedule_auto_apply("Profile saved")
        self._update_dirty_indicator()
        if show_confirmation:
            QMessageBox.information(self, "Saved", "Profile saved on this PC.")

    def new_profile(self):
        name, ok = QInputDialog.getText(self, "New profile", "Profile name:", text="New profile")
        if not ok or not name.strip():
            return
        profile = EqualizerProfile(
            self._unique_profile_name(name.strip(), self.device.currentData()),
            self.device.currentData(),
            [0.0] * len(GRAPHIC_FREQUENCIES),
            source="manual",
            notes="Blank profile.",
            apo_device_pattern=getattr(self.profile, "apo_device_pattern", ""),
        )
        self._bypass_restore_profile = None
        if hasattr(self, "bypass_btn"):
            self.bypass_btn.setText("Bypass EQ")
        self._load_profile_into_ui(profile, status=f"New profile: {profile.name}")
        self.stack.setCurrentIndex(0)

    def rename_profile(self):
        current = self.profile
        name, ok = QInputDialog.getText(self, "Rename profile", "New name:", text=current.name)
        if not ok or not name.strip():
            return
        new_name = name.strip()
        if new_name.casefold() != current.name.casefold():
            new_name = self._unique_profile_name(new_name, current.device_id)
        old_device, old_name = current.device_id, current.name

        def apply_rename(profiles):
            # Only the name changes; any external field edits to the same
            # profile on disk are preserved.
            for profile in profiles:
                if profile.device_id == old_device and profile.name == old_name:
                    profile.name = new_name
            return profiles

        self.profiles = self._save_profiles_merged(apply_rename)
        current.name = new_name
        if self._bypass_restore_profile is not None:
            self._bypass_restore_profile.name = new_name
        if self._temporary_baseline is not None:
            self._temporary_baseline["name"] = new_name
        self._refresh_profile_choices(new_name)
        self._sync_native_bridge()
        self._schedule_auto_apply(f"Profile renamed: {new_name}")

    def duplicate_profile(self):
        source = deepcopy(self.profile)
        source.name = self._unique_profile_name(f"{self.profile.name} copy", self.profile.device_id)
        source.source = "manual"
        self._bypass_restore_profile = None
        if hasattr(self, "bypass_btn"):
            self.bypass_btn.setText("Bypass EQ")
        self._load_profile_into_ui(source, status=f"Duplicated profile: {source.name}")
        self.stack.setCurrentIndex(0)

    def delete_profile(self):
        matches = [p for p in self.profiles if self._is_same_profile(p, self.profile)]
        if not matches:
            QMessageBox.information(self, "Profile not saved", "This profile is not saved yet. Nothing to delete.")
            return
        answer = QMessageBox.question(
            self, "Delete profile?",
            f"Delete '{self.profile.name}' from this PC?\n\nThis does not change the current APO config until you apply another profile.",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if answer != QMessageBox.Yes:
            return
        target = deepcopy(self.profile)
        self.profiles = self._save_profiles_merged(
            lambda profiles: [p for p in profiles if not self._is_same_profile(p, target)])
        replacement = next((p for p in self.profiles if p.device_id == self.device.currentData()),
                           EqualizerProfile("Default", self.device.currentData()))
        self._bypass_restore_profile = None
        if hasattr(self, "bypass_btn"):
            self.bypass_btn.setText("Bypass EQ")
        self._load_profile_into_ui(replacement)
        self._set_status_indicator("warn", f"Deleted profile. Loaded '{replacement.name}' (not applied).")

    def revert_profile(self):
        saved = next((p for p in self.profiles if self._is_same_profile(p, self.profile)), None)
        if saved is None:
            QMessageBox.information(self, "No saved copy", "This profile has not been saved yet. Save it first, or make a new profile.")
            return
        self._bypass_restore_profile = None
        if hasattr(self, "bypass_btn"):
            self.bypass_btn.setText("Bypass EQ")
        self._load_profile_into_ui(deepcopy(saved), status=f"Reverted to saved profile: {saved.name}")

    def create_personal(self):
        profile = make_personal_profile(self.device.currentData(), [c.currentData() for c in self.ratings])
        profile.apo_device_pattern = getattr(self.profile, "apo_device_pattern", "")
        self._bypass_restore_profile = None
        if hasattr(self, "bypass_btn"):
            self.bypass_btn.setText("Bypass EQ")
        self._load_profile_into_ui(profile, status="Personal profile created")
        self.stack.setCurrentIndex(0)

    def apply_preset_profile(self):
        preset_id = self.preset_pick.currentData()
        base = self.profile if self.profile and self.profile.source not in {"game_template", "bypass"} else None
        profile = make_preset_profile(self.device.currentData(), preset_id, base_profile=base)
        self._bypass_restore_profile = None
        if hasattr(self, "bypass_btn"):
            self.bypass_btn.setText("Bypass EQ")
        self._load_profile_into_ui(profile, status=f"Preset loaded: {profile.name}")
        self.stack.setCurrentIndex(0)

    def import_eq_file(self):
        selected, _ = QFileDialog.getOpenFileName(
            self, "Import AutoEQ / Equalizer APO preset", "",
            "EQ text files (*.txt *.csv);;All files (*)")
        if not selected:
            return
        base = self.profile if self.profile and self.profile.source not in {"game_template", "bypass"} else None
        try:
            profile = profile_from_file(Path(selected), self.device.currentData(),
                                        base_profile=base)
        except EqImportError as error:
            QMessageBox.warning(self, "Could not import EQ", str(error))
            return
        self._bypass_restore_profile = None
        if hasattr(self, "bypass_btn"):
            self.bypass_btn.setText("Bypass EQ")
        self._load_profile_into_ui(profile, status=f"Imported EQ: {profile.name}")
        self.stack.setCurrentIndex(0)
        QMessageBox.information(
            self, "EQ imported",
            f"Loaded '{profile.name}'.\n\n{profile.notes}\n\n"
            "Review the curve, then click Save profile to keep it.")

    def _scan_installed_games(self):
        self._set_status_indicator("warn", "Scanning installed games (Steam/Epic/Heroic)...")
        QApplication.processEvents()
        try:
            games = scan_installed_games()
        except Exception as error:
            QMessageBox.warning(self, "Game scan failed", f"Could not scan installed games:\n{error}")
            self._refresh_apo_status()
            return
        self.installed_game_pick.blockSignals(True)
        self.installed_game_pick.clear()
        self.installed_game_pick.addItem("Select a detected game (optional)", None)
        for game in games:
            appid = getattr(game, "appid", "")
            label = (f"{game.name} ({game.source}"
                     + (f" {appid}" if appid else "") + ")"
                     + (f" - {game.exe_name}" if game.exe_name else ""))
            self.installed_game_pick.addItem(label, game)
        self.installed_game_pick.blockSignals(False)
        self._set_status_indicator("ready", f"Found {len(games)} installed game(s). Select one to prefill a profile.")

    def _use_installed_game(self):
        game = self.installed_game_pick.currentData() if hasattr(self, "installed_game_pick") else None
        if game is None:
            return
        self.game_name.setText(game.name)
        self.game_executable.setText(game.exe_name)
        if hasattr(self, "game_steam_appid"):
            self.game_steam_appid.setText(getattr(game, "appid", "") or "")
        rec = recommend_for_executable(game.exe_name) or recommend_for_game_name(game.name)
        if rec:
            idx = self.game_goal.findData(rec.goal)
            if idx >= 0:
                self.game_goal.blockSignals(True)
                self.game_goal.setCurrentIndex(idx)
                self.game_goal.blockSignals(False)
            self.game_recommendation.setText(
                f"Recommendation for {rec.label}: {self.game_goal.currentText()}. {rec.note} "
                f"Review the type, then click 'Create game profile' (explicit).")
        else:
            self.game_recommendation.setText(
                f"Detected {game.name}. Pick the closest game type, then click 'Create game profile'.")

    def _update_game_recommendation(self):
        if not hasattr(self, "game_recommendation"):
            return
        name = self.game_name.text().strip() if hasattr(self, "game_name") else ""
        exe = self.game_executable.text().strip() if hasattr(self, "game_executable") else ""
        rec = recommend_for_game_name(name) or recommend_for_executable(exe)
        if rec:
            goal_label = self.game_goal.itemText(self.game_goal.findData(rec.goal)) if self.game_goal.findData(rec.goal) >= 0 else rec.goal
            self.game_recommendation.setText(f"Suggested for {rec.label}: {goal_label}. {rec.note}")
        elif name or exe:
            self.game_recommendation.setText("No exact game match. Pick the closest type (competitive, action/platformer, strategy/sim, survival, horror, puzzle/story, etc.) and fine-tune by ear.")
        else:
            self.game_recommendation.setText("Tip: enter a game name to get a recommended type (Fortnite, World of Warships, Metro series supported).")

    def create_game_rule(self):
        name = self.game_name.text().strip() or "My game"
        device_id = self.device.currentData()
        executable = self.game_executable.text().strip()
        steam_ids = [token.strip() for token in self.game_steam_appid.text().replace(";", ",").split(",")
                     if token.strip().isdigit()]
        rec = recommend_for_game_name(name) or recommend_for_executable(executable)
        goal = self.game_goal.currentData() or "competitive"
        existing = rule_for_query(self.game_rules, name, executable)
        if existing is None:
            template = make_game_profile(device_id, name, goal, executable)
            rule = GameRule(
                unique_rule_id(self.game_rules, name),
                name,
                goal=goal,
                offsets_db=[float(v) for v in template.graphic_gains],
                preamp_trim_db=float(template.preamp_db),
                notes=template.notes.replace("Starter game EQ (not generated from live game audio).", "").strip(),
            )
            self.game_rules.append(rule)
        else:
            rule = existing
            rule.goal = goal
            if name and name != rule.name:
                rule.name = name
        rule.__post_init__()
        if executable:
            normalized = normalize_executable_name(executable)
            if normalized and normalized not in rule.executables:
                rule.executables.append(normalized)
        if rec:
            for alias in rec.exe_names:
                normalized = normalize_executable_name(alias)
                if normalized and normalized not in rule.executables:
                    rule.executables.append(normalized)
        for appid in steam_ids:
            if appid not in rule.steam_appids:
                rule.steam_appids.append(appid)
        if self.game_use_current_curve.isChecked():
            current = self.profile
            if (current.device_id == device_id
                    and current.source not in {"game_auto", "game_template", "bypass"}):
                curve = {"gains": [float(v) for v in current.graphic_gains],
                         "preamp_db": float(current.preamp_db)}
                if current.parametric_bands:
                    curve["parametric_bands"] = [b.__dict__.copy() for b in current.parametric_bands]
                rule.device_curves[device_id] = curve
        else:
            rule.device_curves.pop(device_id, None)
        self.rule_store.save(self.game_rules)
        self._refresh_game_rule_choices(rule.id)
        self._refresh_game_profiles_status()
        curve_note = (
            "saved this headset's current curve on it" if device_id in rule.device_curves
            else "uses the generic rule offsets layered on each headset's Personal profile")
        self.game_status.setText(f"Game rule saved: {rule.name} ({curve_note}).")
        self.game_recommendation.setText(
            f"Saved rule '{rule.name}' matching {rule.matcher_summary()}. "
            "Enable 'Auto-switch game EQ' to apply it automatically.")

    def _pick_game_executable(self):
        try:
            names = sorted(running_process_names())
        except Exception as error:
            QMessageBox.warning(self, "Could not list processes", str(error))
            return
        if not names:
            QMessageBox.information(self, "No processes found", "No running processes were detected.")
            return
        common = {"svchost.exe","explorer.exe","dwm.exe","conhost.exe","runtimebroker.exe","searchhost.exe","taskhostw.exe","ctfmon.exe","sihost.exe"}
        filtered = [n for n in names if n.casefold() not in common]
        shown = filtered or names
        item, ok = QInputDialog.getItem(self, "Pick running process", "Select game executable:", shown, 0, False)
        if ok and item:
            self.game_executable.setText(item)

    def _browse_game_executable(self):
        selected, _ = QFileDialog.getOpenFileName(
            self, "Select game executable", "", "Game executable (*.exe);;All files (*.*)")
        if not selected:
            return
        path = Path(selected)
        self.game_executable.setText(path.name)
        if hasattr(self, "game_name") and not self.game_name.text().strip():
            self.game_name.setText(path.stem.replace("_", " ").replace("-", " ").strip())

    def export_apo(self):
        path, _ = QFileDialog.getSaveFileName(self, "Export Equalizer APO config", "audiolab.txt", "Text files (*.txt)")
        if path:
            export_config(self.profile, Path(path))

    def export_native_config(self):
        path, _ = QFileDialog.getSaveFileName(self, "Export native engine config", "native-engine.json", "JSON files (*.json)")
        if path:
            export_profile_for_native(self.profile, Path(path))
            QMessageBox.information(self, "Native config exported", f"Wrote {path}")

    def apply_to_apo(self):
        if self._pipewire:
            self._cancel_ab_test_for_user_action()
            self._apply_pipewire(announce=True)
            return
        config_path = discover_apo_config()
        if config_path is None:
            selected, _ = QFileDialog.getOpenFileName(
                self, "Locate Equalizer APO's main config.txt", "",
                "Equalizer APO main config (config.txt);;Text files (*.txt)")
            if not selected:
                return
            config_path = Path(selected)
        pattern = resolve_device_pattern(self.profile)
        answer = QMessageBox.question(
            self, "Apply profile to Equalizer APO?",
            f"AudioLab will update this config:\n{config_path}\n\n"
            f"Target device pattern: {pattern}\n\n"
            "It will back up config.txt and replace only AudioLab's own managed section/include. "
            "Other APO settings are preserved. Continue?",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if answer != QMessageBox.Yes:
            return
        try:
            backup = apply_profile_to_config(self.profile, config_path)
            remember_config_path(config_path)
            self.settings = load_app_settings()
            if backup is None:
                self._refresh_apo_status(f"No changes needed for {self.profile.name}")
                QMessageBox.information(self, "No changes needed",
                                        f"{self.profile.name} is already applied to:\n{config_path}")
                return
            self._refresh_apo_status(f"Applied {self.profile.name}")
        except (OSError, UnicodeError, ValueError) as error:
            self._refresh_apo_status(f"Apply failed: {error}")
            QMessageBox.critical(self, "Could not apply profile",
                                 f"{error}\n\nYour APO config was not updated by this apply attempt. "
                                 "If Windows denied access, restart AudioLab as administrator.")
            return
        QMessageBox.information(
            self, "Profile applied",
            f"AudioLab updated the APO config. Backup: {backup}\n\n"
            "Equalizer APO should reload its main config when saved. If you hear no change, click Measure APO effect "
            "and confirm the target endpoint is the one you are listening on.")


def main():
    app = QApplication(sys.argv)
    # Match the desktop entry (audiolab.desktop) so the taskbar/window manager
    # groups the window with AudioLab's pinned icon instead of a second entry.
    app.setApplicationName("audiolab")
    app.setDesktopFileName("audiolab")
    app.setQuitOnLastWindowClosed(False)

    # Single-instance guard: focus existing window instead of spawning another tray icon.
    server_name = "AudioLab.SingleInstance"
    socket = QLocalSocket()
    socket.connectToServer(server_name)
    if socket.waitForConnected(250):
        try:
            socket.write(b"show")
            socket.flush()
            socket.waitForBytesWritten(250)
        finally:
            socket.disconnectFromServer()
        return

    QLocalServer.removeServer(server_name)
    server = QLocalServer(app)
    server.listen(server_name)

    window = AudioLabWindow()
    server.newConnection.connect(window._on_instance_connection)
    window._instance_server = server
    window.show()
    sys.exit(app.exec())

