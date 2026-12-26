"""Profile saves must merge external edits to profiles.json instead of clobbering them."""

from PySide6.QtWidgets import QMessageBox

from audiolab.models.profile import EqualizerProfile
from audiolab.services.storage import ProfileStore
import audiolab.ui.main_window as main_window


def _window(qtbot, monkeypatch, profiles):
    main_window.ProfileStore().save(profiles)
    window = main_window.AudioLabWindow()
    qtbot.addWidget(window)
    return window


def _disk():
    return {profile.name: profile for profile in ProfileStore().load()}


def test_save_profile_merges_external_edits(qtbot, monkeypatch):
    monkeypatch.setattr(main_window.QMessageBox, "information", lambda *a, **k: None)
    window = _window(qtbot, monkeypatch, [
        EqualizerProfile("Listening", "arctis_nova_7", [0.0] * 10),
        EqualizerProfile("Other", "arctis_nova_7", [1.0] * 10),
    ])
    store = ProfileStore()
    external = store.load()
    external[1].graphic_gains[0] = 4.0  # another window edits "Other"
    external.append(EqualizerProfile("From elsewhere", "arctis_nova_7", [2.0] * 10))
    store.save(external)

    window.sliders[0].setValue(15)  # +1.5 dB unsaved on "Listening"
    window.save_profile()

    disk = _disk()
    assert set(disk) == {"Listening", "Other", "From elsewhere"}
    assert disk["Listening"].graphic_gains[0] == 1.5  # our save
    assert disk["Other"].graphic_gains[0] == 4.0  # external edit kept
    assert disk["From elsewhere"].graphic_gains[0] == 2.0  # external addition kept
    assert {p.name for p in window.profiles} == {"Listening", "Other", "From elsewhere"}
    assert window.profile_choice.findText("From elsewhere") >= 0
    assert not window._has_unsaved_changes()


def test_save_profile_recreates_profile_deleted_externally(qtbot, monkeypatch):
    monkeypatch.setattr(main_window.QMessageBox, "information", lambda *a, **k: None)
    window = _window(qtbot, monkeypatch, [
        EqualizerProfile("Listening", "arctis_nova_7", [0.0] * 10),
    ])
    ProfileStore().save([])  # another window removed everything

    window.sliders[0].setValue(15)
    window.save_profile()

    disk = _disk()
    assert set(disk) == {"Listening"}
    assert disk["Listening"].graphic_gains[0] == 1.5


def test_rename_profile_keeps_external_changes_and_fields(qtbot, monkeypatch):
    window = _window(qtbot, monkeypatch, [
        EqualizerProfile("Listening", "arctis_nova_7", [0.0] * 10),
    ])
    store = ProfileStore()
    external = store.load()
    external[0].graphic_gains[0] = 3.0  # external field edit to the same profile
    external.append(EqualizerProfile("Added elsewhere", "arctis_nova_7", [2.0] * 10))
    store.save(external)

    monkeypatch.setattr(main_window.QInputDialog, "getText", lambda *a, **k: ("Renamed", True))
    window.rename_profile()

    disk = _disk()
    assert set(disk) == {"Renamed", "Added elsewhere"}
    assert disk["Renamed"].graphic_gains[0] == 3.0  # rename keeps external field edits
    assert window.profile.name == "Renamed"
    assert window.profile_choice.findText("Renamed") >= 0
    assert "Added elsewhere" in {p.name for p in window.profiles}


def test_delete_profile_keeps_external_changes(qtbot, monkeypatch):
    window = _window(qtbot, monkeypatch, [
        EqualizerProfile("Listening", "arctis_nova_7", [0.0] * 10),
        EqualizerProfile("Doomed", "arctis_nova_7", [1.0] * 10),
    ])
    window._select_profile_in_combo("Doomed")
    window._profile_changed(window.profile_choice.findText("Doomed"))
    assert window.profile.name == "Doomed"

    store = ProfileStore()
    external = store.load()
    external[0].graphic_gains[0] = 5.0
    external.append(EqualizerProfile("Added elsewhere", "arctis_nova_7", [2.0] * 10))
    store.save(external)

    monkeypatch.setattr(main_window.QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    window.delete_profile()

    disk = _disk()
    assert set(disk) == {"Listening", "Added elsewhere"}
    assert disk["Listening"].graphic_gains[0] == 5.0  # external edit kept
    assert "Doomed" not in disk
    assert "Added elsewhere" in {p.name for p in window.profiles}
