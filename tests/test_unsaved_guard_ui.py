"""Unsaved-edit guard: indicator, manual switch prompt, auto-switch pause."""

from PySide6.QtWidgets import QMessageBox

from audiolab.models.profile import EqualizerProfile
import audiolab.ui.main_window as main_window


def _window(qtbot, tmp_path, monkeypatch, profiles):
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    main_window.ProfileStore().save(profiles)
    window = main_window.AudioLabWindow()
    qtbot.addWidget(window)
    return window


def test_dirty_indicator_tracks_edits_and_clears_on_save_and_revert(qtbot, tmp_path, monkeypatch):
    window = _window(qtbot, tmp_path, monkeypatch, [
        EqualizerProfile("Listening", "arctis_nova_7", [0.0] * 10),
    ])
    assert not window._has_unsaved_changes()
    assert window.dirty_label.isHidden()

    window.sliders[0].setValue(15)  # +1.5 dB, not saved
    assert window._has_unsaved_changes()
    assert not window.dirty_label.isHidden()
    assert "Unsaved changes" in window.dirty_label.text()
    # The saved in-memory copy must not be mutated by unsaved slider edits.
    saved = next(p for p in window.profiles if p.name == "Listening")
    assert saved.graphic_gains[0] == 0.0

    window.revert_profile()
    assert not window._has_unsaved_changes()
    assert window.dirty_label.isHidden()
    assert window.profile.graphic_gains[0] == 0.0

    window.sliders[0].setValue(15)
    assert not window.dirty_label.isHidden()
    monkeypatch.setattr(main_window.QMessageBox, "information", lambda *a, **k: None)
    window.save_profile()
    assert not window._has_unsaved_changes()
    assert window.dirty_label.isHidden()
    saved = next(p for p in window.profiles if p.name == "Listening")
    assert saved.graphic_gains[0] == 1.5


def test_manual_profile_switch_prompts_for_unsaved_changes(qtbot, tmp_path, monkeypatch):
    window = _window(qtbot, tmp_path, monkeypatch, [
        EqualizerProfile("Listening", "arctis_nova_7", [0.0] * 10),
        EqualizerProfile("Other", "arctis_nova_7", [2.0] * 10),
    ])
    other_index = window.profile_choice.findText("Other")
    window.sliders[0].setValue(12)  # +1.2 dB unsaved on Listening
    assert window._has_unsaved_changes()

    # Cancel: stay on the edited profile, keep the combo showing it.
    monkeypatch.setattr(main_window.QMessageBox, "question", lambda *a, **k: QMessageBox.Cancel)
    window.profile_choice.setCurrentIndex(other_index)
    assert window.profile.name == "Listening"
    assert window.profile.graphic_gains[0] == 1.2
    assert window.profile_choice.currentText() == "Listening"
    assert not window.dirty_label.isHidden()

    # No (discard): switch without saving the edit.
    monkeypatch.setattr(main_window.QMessageBox, "question", lambda *a, **k: QMessageBox.No)
    window.profile_choice.setCurrentIndex(other_index)
    assert window.profile.name == "Other"
    assert window.profile.graphic_gains == [2.0] * 10
    assert not window._has_unsaved_changes()
    assert window.dirty_label.isHidden()
    listening = next(p for p in window.profiles if p.name == "Listening")
    assert listening.graphic_gains[0] == 0.0

    # Yes (save): save the edit first, then switch.
    window._select_profile_in_combo("Listening")
    window._profile_changed(window.profile_choice.findText("Listening"))
    window.sliders[0].setValue(12)
    monkeypatch.setattr(main_window.QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    monkeypatch.setattr(main_window.QMessageBox, "information", lambda *a, **k: None)
    window.profile_choice.setCurrentIndex(other_index)
    assert window.profile.name == "Other"
    listening = next(p for p in window.profiles if p.name == "Listening")
    assert listening.graphic_gains[0] == 1.2


def test_auto_game_switch_pauses_on_unsaved_edits_then_resumes(qtbot, tmp_path, monkeypatch):
    config = tmp_path / "config.txt"
    config.write_text("# user config\n", encoding="utf-8")
    base = EqualizerProfile("Listening", "arctis_nova_7", [0.0] * 10)
    game = EqualizerProfile("My RPG - Open World RPG", "arctis_nova_7", [1.0] * 10,
                            source="game_template", game_executable="demo.exe")
    window = _window(qtbot, tmp_path, monkeypatch, [base])
    # Install the legacy game profile after startup so it is not migrated
    # into a shared game rule (this test exercises the executable matcher).
    window.profiles = [base, game]
    window._refresh_profile_choices("Listening")
    assert window.profile.name == "Listening"
    monkeypatch.setattr(main_window, "running_process_names", lambda: {"demo.exe"})
    monkeypatch.setattr(main_window, "discover_apo_config", lambda: config)
    monkeypatch.setattr(main_window, "remember_config_path", lambda path: None)
    monkeypatch.setattr(main_window.QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    monkeypatch.setattr(main_window.QMessageBox, "information", lambda *a, **k: None)

    window.sliders[0].setValue(15)  # unsaved +1.5 dB on the base profile
    assert window._has_unsaved_changes()
    window.auto_game_switch.setChecked(True)

    # Game starts while the editor has unsaved edits: switching is paused and
    # the edits stay in the editor.
    assert window.profile.name == "Listening"
    assert window.profile.graphic_gains[0] == 1.5
    assert "paused" in window.game_status.text().lower()
    assert "unsaved changes" in window.game_status.text().lower()

    # Saving clears the pause; the next poll switches to the game profile.
    window.save_profile()
    assert not window._has_unsaved_changes()
    window._poll_game_profiles()
    assert window.profile.name == "My RPG - Open World RPG"
    assert "Active game profile" in window.game_status.text()

    # Game closes: restores the saved base profile including the saved edit.
    monkeypatch.setattr(main_window, "running_process_names", lambda: set())
    window._poll_game_profiles()
    assert window.profile.name == "Listening"
    assert window.profile.graphic_gains[0] == 1.5
    assert "Game closed" in window.game_status.text()
    window.game_timer.stop()
