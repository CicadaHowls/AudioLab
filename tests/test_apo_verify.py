import pytest
from audiolab.models.profile import EqualizerProfile
from audiolab.services import apo_verify
from audiolab.services.apo_verify import (
    find_capture_diag,
    find_playback_diag,
    make_measurement_profile,
    measure_tone_level_db,
    resolve_measurement_endpoint,
)
from audiolab.services.calibration import write_test_tone


def test_make_measurement_profile_sets_only_the_tone_band():
    base = EqualizerProfile("base", "arctis_nova_7", [1.0] * 10, preamp_db=-2.0)
    quiet = make_measurement_profile(base, -12.0, "quiet")
    loud = make_measurement_profile(base, 12.0, "loud")
    assert quiet.source == "apo_measurement"
    assert quiet.graphic_gains.count(0.0) == 9
    assert quiet.graphic_gains[5] == -12.0
    assert loud.graphic_gains[5] == 12.0
    assert quiet.parametric_bands == []


def test_measure_tone_level_reflects_level_difference(tmp_path):
    quiet = tmp_path / "quiet.wav"
    loud = tmp_path / "loud.wav"
    write_test_tone(quiet, 1000, gain_db=-18.0, seconds=0.5, sample_rate=16000)
    write_test_tone(loud, 1000, gain_db=-6.0, seconds=0.5, sample_rate=16000)
    quiet_db = measure_tone_level_db(quiet)
    loud_db = measure_tone_level_db(loud)
    assert loud_db - quiet_db == pytest.approx(12.0, abs=0.5)


def test_find_capture_diag_respects_environment_override(tmp_path, monkeypatch):
    exe = tmp_path / "audiolab_capture_diag.exe"
    exe.write_bytes(b"stub")
    monkeypatch.setenv("AUDIOLAB_CAPTURE_DIAG", str(exe))
    assert find_capture_diag() == exe


def test_find_playback_diag_respects_environment_override(tmp_path, monkeypatch):
    exe = tmp_path / "audiolab_wasapi_diag.exe"
    exe.write_bytes(b"stub")
    monkeypatch.setenv("AUDIOLAB_PLAYBACK_DIAG", str(exe))
    assert find_playback_diag() == exe


def test_resolve_measurement_endpoint_prefers_active_match(monkeypatch):
    devices = [
        {"id": "{inactive}", "pattern": "Arctis Nova 7", "label": "inactive", "state": 4},
        {"id": "{active}", "pattern": "Arctis Nova 7", "label": "active", "state": 1},
        {"id": "{monitor}", "pattern": "NVIDIA High Definition Audio", "label": "monitor", "state": 1},
    ]
    monkeypatch.setattr(apo_verify, "list_windows_playback_devices", lambda: devices)
    endpoint, label = resolve_measurement_endpoint(EqualizerProfile("test", "arctis_nova_7"))
    assert endpoint == "{active}"
    assert "active" in label


def test_resolve_measurement_endpoint_reports_disconnected_target(monkeypatch):
    monkeypatch.setattr(apo_verify, "list_windows_playback_devices", lambda: [])
    endpoint, label = resolve_measurement_endpoint(EqualizerProfile("test", "arctis_nova_7"))
    assert endpoint is None
    assert "not connected" in label


def test_resolve_measurement_endpoint_uses_default_for_all(monkeypatch):
    monkeypatch.setattr(apo_verify, "list_windows_playback_devices", lambda: [])
    profile = EqualizerProfile("test", "arctis_nova_7", apo_device_pattern="all")
    assert resolve_measurement_endpoint(profile) == ("", "Windows default output")
