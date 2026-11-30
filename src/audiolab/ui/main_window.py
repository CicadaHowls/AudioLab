import sys
from pathlib import Path
from PySide6.QtCore import Qt, QUrl
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtWidgets import (QApplication, QComboBox, QDoubleSpinBox, QFormLayout,
    QHBoxLayout, QLabel, QMainWindow, QMessageBox, QPushButton, QSlider,
    QStackedWidget, QVBoxLayout, QWidget, QLineEdit, QFileDialog)
from audiolab.models.profile import EqualizerProfile, HEADPHONES, GRAPHIC_FREQUENCIES, PeakingBand
from audiolab.services.storage import ProfileStore, config_path
from audiolab.services.calibration import QUESTIONS, make_personal_profile, write_test_tone
from audiolab.services.game_profiles import make_game_profile
from audiolab.integrations.equalizer_apo import (
    apply_profile_to_config, discover_apo_config, export_config, remember_config_path,
)


class AudioLabWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("AudioLab Equalizer")
        self.resize(900, 650)
        self.store = ProfileStore()
        self.profiles = self.store.load()
        self.tone_dir = config_path().parent / "cache"
        self.tone_dir.mkdir(parents=True, exist_ok=True)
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
        layout.addWidget(self.stack, 1)
        save = QPushButton("Save profile")
        save.clicked.connect(self.save_profile)
        export = QPushButton("Export Equalizer APO config...")
        export.clicked.connect(self.export_apo)
        apply_apo = QPushButton("Apply to Equalizer APO")
        apply_apo.clicked.connect(self.apply_to_apo)
        actions = QHBoxLayout(); actions.addWidget(save); actions.addWidget(export); actions.addWidget(apply_apo)
        layout.addLayout(actions)
        self.setCentralWidget(root)

    def _current_profile(self):
        device_id = self.device.currentData() if hasattr(self, "device") else HEADPHONES[0].id
        return next((p for p in self.profiles if p.device_id == device_id), EqualizerProfile("Default", device_id))

    def _device_changed(self, _index):
        self.profile = self._current_profile()
        self._refresh_profile_choices(self.profile.name)
        for slider, gain in zip(self.sliders, self.profile.graphic_gains):
            slider.setValue(round(gain))
        if hasattr(self, "band_form"):
            self._reload_band_rows()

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
        self.band_form = QFormLayout(); layout.addLayout(self.band_form)
        self.band_controls = []
        self._reload_band_rows()
        add = QPushButton("Add parametric band"); add.clicked.connect(self.add_band); layout.addWidget(add)
        layout.addWidget(QLabel("Bands are processed by AudioLab's double-precision biquad engine.")); layout.addStretch(1)
        return page

    def _reload_band_rows(self):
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
        self.game_name = QLineEdit(); self.game_name.setPlaceholderText("Game name")
        self.game_goal = QComboBox()
        self.game_goal.addItem("Open-world RPG / story immersion", "open_world_rpg")
        self.game_goal.addItem("Cinematic immersion", "cinematic")
        self.game_goal.addItem("Competitive footsteps / detail", "competitive")
        self.game_goal.addItem("Balanced", "balanced")
        layout.addWidget(self.game_name); layout.addWidget(self.game_goal)
        game = QPushButton("Create game profile"); game.clicked.connect(self.create_game_profile); layout.addWidget(game)
        layout.addWidget(QLabel("Game profiles are editable genre starting curves. AudioLab does not inspect live game audio yet.")); layout.addStretch(1)
        return page

    def play_tone(self, frequency, gain_db=0.0):
        tone_path = self.tone_dir / f"tone-{frequency}-{gain_db:g}.wav"
        write_test_tone(tone_path, frequency, gain_db)
        self.player.stop()
        self.player.setSource(QUrl.fromLocalFile(str(tone_path)))
        self.player.play()

    def _set_gain(self, index, value):
        self.profile.graphic_gains[index] = float(value)

    def save_profile(self):
        found = next((i for i, p in enumerate(self.profiles) if p.device_id == self.profile.device_id and p.name == self.profile.name), None)
        if found is None: self.profiles.append(self.profile)
        else: self.profiles[found] = self.profile
        self.store.save(self.profiles)
        self._refresh_profile_choices(self.profile.name)
        QMessageBox.information(self, "Saved", "Profile saved on this PC.")

    def create_personal(self):
        self.profile = make_personal_profile(self.device.currentData(), [c.currentData() for c in self.ratings])
        self._reload_band_rows()
        for slider, gain in zip(self.sliders, self.profile.graphic_gains): slider.setValue(round(gain))
        self.stack.setCurrentIndex(0)

    def create_game_profile(self):
        name = self.game_name.text().strip() or "My game"
        self.profile = make_game_profile(self.device.currentData(), name, self.game_goal.currentData())
        self._reload_band_rows()
        for slider, gain in zip(self.sliders, self.profile.graphic_gains): slider.setValue(round(gain))
        self.stack.setCurrentIndex(0)

    def export_apo(self):
        path, _ = QFileDialog.getSaveFileName(self, "Export Equalizer APO config", "audiolab.txt", "Text files (*.txt)")
        if path:
            export_config(self.profile, Path(path))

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
            "Other APO settings will be preserved. The config may apply to every output "
            "where Equalizer APO is enabled. Continue?",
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
