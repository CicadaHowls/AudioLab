from PySide6.QtWidgets import QMessageBox
from audiolab.models.profile import EqualizerProfile
import audiolab.ui.main_window as main_window


def test_auto_switch_applies_game_profile_then_restores_previous(
    qtbot, tmp_path, monkeypatch
):
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    config = tmp_path / "config.txt"
    config.write_text("# user config\n", encoding="utf-8")
    window = main_window.AudioLabWindow()
    qtbot.addWidget(window)

    base = EqualizerProfile("My listening profile", "arctis_nova_7", [0.0] * 10)
    game = EqualizerProfile(
        "My RPG - Open World RPG", "arctis_nova_7", [1.0] * 10,
        source="game_template", game_executable="demo.exe")
    window.profiles = [base, game]
    window.profile = base
    window._refresh_profile_choices(base.name)
    monkeypatch.setattr(main_window, "running_process_names", lambda: {"demo.exe"})
    monkeypatch.setattr(main_window, "discover_apo_config", lambda: config)
    monkeypatch.setattr(main_window, "remember_config_path", lambda path: None)
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.Yes)

    window.auto_game_switch.setChecked(True)
    assert window.profile == game
    assert "Active game profile" in window.game_status.text()
    managed = config.parent / "AudioLab" / "audiolab-managed.txt"
    assert "AudioLab profile: My RPG - Open World RPG" in managed.read_text(encoding="utf-8")

    monkeypatch.setattr(main_window, "running_process_names", lambda: set())
    window._poll_game_profiles()
    assert window.profile == base
    assert "Game closed" in window.game_status.text()
    assert "AudioLab profile: My listening profile" in managed.read_text(encoding="utf-8")
    window.game_timer.stop()
