import json

from PySide6.QtWidgets import QMessageBox
import audiolab.ui.main_window as main_window


def _window(qtbot, tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    window = main_window.AudioLabWindow()
    qtbot.addWidget(window)
    return window


def test_preamp_control_updates_profile_and_can_auto_headroom(qtbot, tmp_path, monkeypatch):
    window = _window(qtbot, tmp_path, monkeypatch)
    window.sliders[2].setValue(60)
    assert window.profile.graphic_gains[2] == 6.0

    window.preamp_spin.setValue(-3.5)
    assert window.profile.preamp_db == -3.5

    window._auto_headroom()
    assert window.preamp_spin.value() == -6.0
    assert window.profile.preamp_db == -6.0


def test_bypass_toggles_and_restores_profile(qtbot, tmp_path, monkeypatch):
    window = _window(qtbot, tmp_path, monkeypatch)
    window.profile.name = "Music"
    window.sliders[0].setValue(40)
    window.preamp_spin.setValue(-2.0)
    original = window.profile.graphic_gains[:]
    original_preamp = window.profile.preamp_db

    window._toggle_bypass()
    assert window.profile.source == "bypass"
    assert window.profile.graphic_gains == [0.0] * 10
    assert window.profile.preamp_db == 0.0
    assert window.bypass_btn.text() == "Restore EQ"

    window._toggle_bypass()
    assert window.profile.name == "Music"
    assert window.profile.graphic_gains == original
    assert window.profile.preamp_db == original_preamp
    assert window.bypass_btn.text() == "Bypass EQ"


def test_rename_duplicate_delete_saved_profile(qtbot, tmp_path, monkeypatch):
    window = _window(qtbot, tmp_path, monkeypatch)
    window.profile.name = "Original"
    window.save_profile()
    assert any(p.name == "Original" for p in window.profiles)

    monkeypatch.setattr(main_window.QInputDialog, "getText", lambda *a, **k: ("Renamed", True))
    window.rename_profile()
    assert window.profile.name == "Renamed"
    assert any(p.name == "Renamed" for p in window.profiles)
    assert not any(p.name == "Original" for p in window.profiles)

    window.duplicate_profile()
    assert window.profile.name.startswith("Renamed copy")
    assert window.profile.name != "Renamed"

    window.save_profile()
    saved_name = window.profile.name
    monkeypatch.setattr(main_window.QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    window.delete_profile()
    assert not any(p.name == saved_name and p.device_id == window.device.currentData() for p in window.profiles)
    assert window.profile.name != saved_name


def test_import_export_profile_json_round_trip(qtbot, tmp_path, monkeypatch):
    window = _window(qtbot, tmp_path, monkeypatch)
    window.profile.name = "Export Me"
    window.profile.graphic_gains = [1.0] * 10
    window.profile.preamp_db = -1.5
    export_path = tmp_path / "profile.json"
    monkeypatch.setattr(main_window.QFileDialog, "getSaveFileName", lambda *a, **k: (str(export_path), "json"))
    monkeypatch.setattr(main_window.QMessageBox, "information", lambda *a, **k: None)
    window.export_profile_json()
    data = json.loads(export_path.read_text(encoding="utf-8"))
    assert data["name"] == "Export Me"
    assert data["preamp_db"] == -1.5

    monkeypatch.setattr(main_window.QFileDialog, "getOpenFileName", lambda *a, **k: (str(export_path), "json"))
    window.profile.name = "Something else"
    window.import_profile_json()
    assert window.profile.name.startswith("Export Me")
    assert window.profile.graphic_gains == [1.0] * 10
    assert window.profile.preamp_db == -1.5
