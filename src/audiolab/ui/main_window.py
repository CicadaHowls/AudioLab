import sys
from pathlib import Path
from PySide6.QtCore import Qt, QUrl
from PySide6.QtCore import QTimer
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout,
    QHBoxLayout, QLabel, QMainWindow, QMessageBox, QPushButton, QSlider,
    QStackedWidget, QVBoxLayout, QWidget, QLineEdit, QFileDialog)
from audiolab.models.profile import EqualizerProfile, HEADPHONES, GRAPHIC_FREQUENCIES, PeakingBand
from audiolab.services.storage import ProfileStore, config_path, load_app_settings, save_app_settings
from audiolab.services.calibration import QUESTIONS, make_personal_profile, write_test_tone
from audiolab.services.game_profiles import make_game_profile
from audiolab.services.game_detection import find_running_game_profile, running_process_names
from audiolab.integrations.equalizer_apo import (
    apply_profile_to_config, discover_apo_config, export_config, remember_config_path,
)
from audiolab.services.native_bridge import (
    export_profile_for_native, native_bridge_enabled, native_config_path, set_native_bridge_enabled,
)
from audiolab.ui.response_graph import ResponseGraph


class AudioLabWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("AudioLab Equalizer")
        self.resize(900, 650)
        self.store = ProfileStore()
        self.profiles = self.store.load()
        self.settings = load_app_settings()
        self.tone_dir = config_path().parent / "cache"
        self.tone_dir.mkdir(parents=True, exist_ok=True)
        self._return_profile = None
        self._active_game_profile = None
        self.audio_output = QAudioOutput(self)
        self.player = QMediaPlayer(self)
        self.player.setAudioOutput(self.audio_output)
        self.device = QComboBox()
        for headset in HEADPHONES:
            self.device.addItem(headset.name, headset.id)
        self.profile = self._current_profile()
        self.device.currentIndexChanged.connect(self._device_changed)
        self.profile_choice = QComboBox()
        self._refresh_profile_choices(self.profile.name)
        self.profile_choice.currentIndexChanged.connect(self._profile_changed)
        self.stack = QStackedWidget()
        self.stack.addWidget(self._simple_page())
        self.stack.addWidget(self._advanced_page())
        self.stack.addWidget(self._tools_page())
        root = QWidget()
        layout = QVBoxLayout(root)
        header = QHBoxLayout()
        header.addWidget(QLabel("Headset")); header.addWidget(self.device, 1)
        header.addWidget(QLabel("Profile")); header.addWidget(self.profile_choice, 1)
        for text, index in (("Simple EQ", 0), ("Advanced EQ", 1), ("Personalize", 2)):
            button = QPushButton(text); button.clicked.connect(lambda checked=False, i=index: self.stack.setCurrentIndex(i)); header.addWidget(button)
        layout.addLayout(header)
        game_row = QHBoxLayout()
        self.auto_game_switch = QCheckBox("Auto-switch game EQ")
        self.auto_game_switch.setToolTip("Match saved profiles to running game executable names and apply them through Equalizer APO.")
        self.auto_game_switch.setChecked(bool(self.settings.get("auto_switch_game_profiles", False)))
        self.auto_game_switch.toggled.connect(self._auto_game_switch_changed)
        self.native_bridge = QCheckBox("Export native engine config (dev)")
        self.native_bridge.setToolTip("Write the validated native-engine.json contract for the in-development native Windows engine.")
        self.native_bridge.setChecked(native_bridge_enabled(self.settings))
        self.native_bridge.toggled.connect(self._native_bridge_changed)
        self.game_status = QLabel("Automatic game switching is off.")
        game_row.addWidget(self.auto_game_switch)
        game_row.addWidget(self.native_bridge)
        game_row.addWidget(self.game_status, 1)
        layout.addLayout(game_row)
        layout.addWidget(self.stack, 1)
        save = QPushButton("Save profile")
        save.clicked.connect(self.save_profile)
        export = QPushButton("Export Equalizer APO config...")
        export.clicked.connect(self.export_apo)
        apply_apo = QPushButton("Apply to Equalizer APO")
        apply_apo.clicked.connect(self.apply_to_apo)
        export_native = QPushButton("Export native config")
        export_native.clicked.connect(self.export_native_config)
        actions = QHBoxLayout(); actions.addWidget(save); actions.addWidget(export); actions.addWidget(apply_apo); actions.addWidget(export_native)
        layout.addLayout(actions)
        self.setCentralWidget(root)
        self.game_timer = QTimer(self)
        self.game_timer.setInterval(3000)
        self.game_timer.timeout.connect(self._poll_game_profiles)
        if self.auto_game_switch.isChecked():
            self.game_timer.start()
            self.game_status.setText("Watching for saved game profiles...")

    def _current_profile(self):
        device_id = self.device.currentData() if hasattr(self, "device") else HEADPHONES[0].id
        return next((p for p in self.profiles if p.device_id == device_id), EqualizerProfile("Default", device_id))

    def _device_changed(self, _index):
        self._return_profile = None
        self._active_game_profile = None
        self.profile = self._current_profile()
        self._refresh_profile_choices(self.profile.name)
        for slider, gain in zip(self.sliders, self.profile.graphic_gains):
            slider.setValue(round(gain))
        if hasattr(self, "band_form"):
            self._reload_band_rows()
        if hasattr(self, "game_timer") and self.game_timer.isActive():
            self._poll_game_profiles()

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

    def _profile_changed(self, index):
        profile = self.profile_choice.itemData(index)
        if profile is None:
            return
        self.profile = profile
        for slider, gain in zip(self.sliders, self.profile.graphic_gains):
            slider.setValue(round(gain))
        self._reload_band_rows()

    def _native_bridge_changed(self, enabled):
        self.settings = set_native_bridge_enabled(enabled)
        if enabled:
            path = export_profile_for_native(self.profile)
            self.game_status.setText(f"Native bridge config written: {path}")
        else:
            self.game_status.setText("Native bridge export disabled.")

    def _auto_game_switch_changed(self, enabled):
        if enabled and not any(
            p.game_executable.strip() and p.device_id == self.device.currentData()
            for p in self.profiles
        ):
            QMessageBox.information(
                self, "Save a game profile first",
                "Create a game profile, enter its executable name (for example, Game.exe), "
                "and save it before enabling automatic switching.")
            self.auto_game_switch.blockSignals(True)
            self.auto_game_switch.setChecked(False)
            self.auto_game_switch.blockSignals(False)
            return
        if enabled:
            answer = QMessageBox.question(
                self, "Enable automatic game EQ?",
                "AudioLab will detect saved game executables and update Equalizer APO "
                "for the selected headset when one is running, then restore the previous "
                "profile when it closes. Continue?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if answer != QMessageBox.Yes:
                self.auto_game_switch.blockSignals(True)
                self.auto_game_switch.setChecked(False)
                self.auto_game_switch.blockSignals(False)
                return
            self.game_timer.start()
            self.game_status.setText("Watching for saved game profiles...")
        else:
            self.game_timer.stop()
            if self._active_game_profile is not None and self._return_profile is not None:
                self._activate_profile(self._return_profile, apply_to_apo=True)
            self._active_game_profile = None
            self._return_profile = None
            self.game_status.setText("Automatic game switching is off.")
        self.settings = load_app_settings()
        self.settings["auto_switch_game_profiles"] = enabled
        save_app_settings(self.settings)
        if enabled:
            self._poll_game_profiles()

    def _poll_game_profiles(self):
        if not self.auto_game_switch.isChecked():
            return
        try:
            process_names = running_process_names()
        except (OSError, RuntimeError) as error:
            self.game_status.setText(f"Could not check running games: {error}")
            return
        matched = find_running_game_profile(
            self.profiles, process_names, device_id=self.device.currentData())
        if matched is None:
            if self._active_game_profile is None:
                self.game_status.setText("No saved game profile is currently running.")
                return
            if self._return_profile is not None:
                self._activate_profile(self._return_profile, apply_to_apo=True)
            self._active_game_profile = None
            self._return_profile = None
            self.game_status.setText("Game closed; restored the previous profile.")
            return
        if matched == self._active_game_profile:
            return
        if self._active_game_profile is None:
            if self.profile.game_executable:
                self._return_profile = next(
                    (p for p in self.profiles
                     if p.device_id == self.device.currentData() and not p.game_executable),
                    EqualizerProfile("Default", self.device.currentData()))
            else:
                self._return_profile = self.profile
        self._active_game_profile = matched
        self._activate_profile(matched, apply_to_apo=True)

    def _activate_profile(self, profile, apply_to_apo=False):
        self.profile = profile
        self.profile_choice.blockSignals(True)
        index = next((i for i in range(self.profile_choice.count())
                      if self.profile_choice.itemData(i) == profile), -1)
        self.profile_choice.blockSignals(False)
        if index >= 0:
            self.profile_choice.setCurrentIndex(index)
        for slider, gain in zip(self.sliders, profile.graphic_gains):
            slider.setValue(round(gain))
        self._reload_band_rows()
        if not apply_to_apo:
            return
        config = discover_apo_config()
        if config is None:
            self.game_status.setText("Game profile selected; apply APO once to set its config path.")
            return
        try:
            apply_profile_to_config(profile, config)
            remember_config_path(config)
            self._sync_native_bridge()
            self.game_status.setText(f"Active game profile: {profile.name}")
        except (OSError, UnicodeError, ValueError) as error:
            self.game_status.setText(f"Could not apply {profile.name}: {error}")

    def _simple_page(self):
        page = QWidget(); layout = QVBoxLayout(page)
        layout.addWidget(QLabel("10-band graphic equalizer - +/-12 dB"))
        row = QHBoxLayout(); self.sliders = []
        for i, freq in enumerate(GRAPHIC_FREQUENCIES):
            col = QVBoxLayout(); label = QLabel(f"{freq} Hz"); label.setAlignment(Qt.AlignCenter)
            slider = QSlider(Qt.Vertical); slider.setRange(-12, 12); slider.setValue(round(self.profile.graphic_gains[i])); slider.valueChanged.connect(lambda v, n=i: self._set_gain(n, v))
            col.addWidget(label); col.addWidget(slider, 1); col.addWidget(QLabel("0 dB")); row.addLayout(col); self.sliders.append(slider)
        layout.addLayout(row); layout.addStretch(1)
        return page

    def _advanced_page(self):
        page = QWidget(); layout = QVBoxLayout(page)
        layout.addWidget(QLabel("Parametric EQ bands"))
        self.response_graph = ResponseGraph(self.profile)
        layout.addWidget(self.response_graph)
        self.band_form = QFormLayout(); layout.addLayout(self.band_form)
        self.band_controls = []
        self._reload_band_rows()
        add = QPushButton("Add parametric band"); add.clicked.connect(self.add_band); layout.addWidget(add)
        layout.addWidget(QLabel("Bands are processed by AudioLab's double-precision biquad engine.")); layout.addStretch(1)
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

    def _band_changed(self, index, attr, value):
        setattr(self.profile.parametric_bands[index], attr, value)
        self.response_graph.update()

    def _tools_page(self):
        page = QWidget(); layout = QVBoxLayout(page)
        layout.addWidget(QLabel("Build a personal profile"))
        layout.addWidget(QLabel("Set a comfortable volume first. Compare the same test tone at -3 dB, flat, and +3 dB, then choose how much change you prefer for that range. Stop if a tone is uncomfortable. This is not a medical hearing test."))
        self.ratings = []
        for question in QUESTIONS:
            row = QHBoxLayout(); row.addWidget(QLabel(f"{question.label}: {question.prompt}"), 1)
            for gain, label in ((-3.0, "Play -3 dB"), (0.0, "Play flat"), (3.0, "Play +3 dB")):
                play = QPushButton(label)
                play.clicked.connect(lambda checked=False, f=question.frequency, g=gain: self.play_tone(f, g))
                row.addWidget(play)
            choice = QComboBox()
            for value, label in ((-2, "Much less"), (-1, "A little less"), (0, "Balanced"), (1, "A little more"), (2, "Much more")):
                choice.addItem(label, value)
            row.addWidget(choice); layout.addLayout(row); self.ratings.append(choice)
        make = QPushButton("Create personal profile"); make.clicked.connect(self.create_personal); layout.addWidget(make)
        layout.addSpacing(20); layout.addWidget(QLabel("Game profile starter"))
        layout.addWidget(QLabel("Uses your selected listening profile as its starting point."))
        self.game_name = QLineEdit(); self.game_name.setPlaceholderText("Game name")
        self.game_goal = QComboBox()
        self.game_goal.addItem("Open-world RPG / story immersion", "open_world_rpg")
        self.game_goal.addItem("Cinematic immersion", "cinematic")
        self.game_goal.addItem("Competitive footsteps / detail", "competitive")
        self.game_goal.addItem("Balanced", "balanced")
        self.game_executable = QLineEdit(); self.game_executable.setPlaceholderText("Optional process name, e.g. Game.exe")
        layout.addWidget(self.game_name); layout.addWidget(self.game_goal)
        layout.addWidget(QLabel("Optional game .exe name for automatic profile switching"))
        layout.addWidget(self.game_executable)
        game = QPushButton("Create game profile"); game.clicked.connect(self.create_game_profile); layout.addWidget(game)
        layout.addWidget(QLabel("Game profiles use editable genre curves and optional process-name matching; they do not analyze live game audio.")); layout.addStretch(1)
        return page

    def play_tone(self, frequency, gain_db=0.0):
        tone_path = self.tone_dir / f"tone-{frequency}-{gain_db:g}.wav"
        write_test_tone(tone_path, frequency, gain_db)
        self.player.stop()
        self.player.setSource(QUrl.fromLocalFile(str(tone_path)))
        self.player.play()

    def _set_gain(self, index, value):
        self.profile.graphic_gains[index] = float(value)
        if hasattr(self, "response_graph"):
            self.response_graph.update()

    def _sync_native_bridge(self):
        if native_bridge_enabled(self.settings):
            export_profile_for_native(self.profile)

    def save_profile(self):
        found = next((i for i, p in enumerate(self.profiles) if p.device_id == self.profile.device_id and p.name == self.profile.name), None)
        if found is None: self.profiles.append(self.profile)
        else: self.profiles[found] = self.profile
        self.store.save(self.profiles)
        self._refresh_profile_choices(self.profile.name)
        self._sync_native_bridge()
        QMessageBox.information(self, "Saved", "Profile saved on this PC.")

    def create_personal(self):
        self.profile = make_personal_profile(self.device.currentData(), [c.currentData() for c in self.ratings])
        self._reload_band_rows()
        for slider, gain in zip(self.sliders, self.profile.graphic_gains): slider.setValue(round(gain))
        self.stack.setCurrentIndex(0)

    def create_game_profile(self):
        name = self.game_name.text().strip() or "My game"
        device_id = self.device.currentData()
        base_profile = self.profile if self.profile.source != "game_template" else next(
            (p for p in self.profiles
             if p.device_id == device_id and p.source != "game_template"), None)
        self.profile = make_game_profile(
            device_id, name, self.game_goal.currentData(),
            self.game_executable.text().strip(), base_profile)
        self._reload_band_rows()
        for slider, gain in zip(self.sliders, self.profile.graphic_gains): slider.setValue(round(gain))
        self.stack.setCurrentIndex(0)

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
        config_path = discover_apo_config()
        if config_path is None:
            selected, _ = QFileDialog.getOpenFileName(
                self, "Locate Equalizer APO's main config.txt", "",
                "Equalizer APO main config (config.txt);;Text files (*.txt)")
            if not selected:
                return
            config_path = Path(selected)
        answer = QMessageBox.question(
            self, "Apply profile to Equalizer APO?",
            f"AudioLab found this config:\n{config_path}\n\n"
            "It will back up the file and replace only its own marked section. "
            "Other APO settings will be preserved. The profile is scoped to the selected "
            "headset using its Windows device name. Continue?",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if answer != QMessageBox.Yes:
            return
        try:
            backup = apply_profile_to_config(self.profile, config_path)
            remember_config_path(config_path)
        except (OSError, UnicodeError, ValueError) as error:
            QMessageBox.critical(self, "Could not apply profile", str(error))
            return
        QMessageBox.information(
            self, "Profile applied",
            f"AudioLab updated the APO config. Backup: {backup}\n\n"
            "Equalizer APO should reload its main config when saved. If Windows denied access, "
            "restart AudioLab with administrator access and try again.")


def main():
    app = QApplication(sys.argv)
    window = AudioLabWindow(); window.show()
    sys.exit(app.exec())
