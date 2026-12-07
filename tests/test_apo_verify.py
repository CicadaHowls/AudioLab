import pytest
from audiolab.models.profile import EqualizerProfile
from audiolab.services import apo_verify
from audiolab.services.apo_verify import (
    detect_stale_measurement,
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


def test_find_capture_diag_prefers_frozen_bundle(tmp_path, monkeypatch):
    bundled = tmp_path / "native" / "audiolab_capture_diag.exe"
    bundled.parent.mkdir(parents=True)
    bundled.write_bytes(b"stub")
    monkeypatch.delenv("AUDIOLAB_CAPTURE_DIAG", raising=False)
    monkeypatch.setattr(apo_verify.sys, "frozen", True, raising=False)
    monkeypatch.setattr(apo_verify.sys, "_MEIPASS", str(tmp_path), raising=False)
    assert find_capture_diag() == bundled


def _write_managed(tmp_path, profile_name):
    config = tmp_path / "config.txt"
    config.write_text("", encoding="utf-8")
    managed = tmp_path / "AudioLab" / "audiolab-managed.txt"
    managed.parent.mkdir(parents=True)
    managed.write_text(
        "# --- AudioLab managed EQ: START ---\n"
        "Device: Arctis Nova 7\n"
        f"# AudioLab profile: {profile_name}\n"
        "# --- AudioLab managed EQ: END ---\n",
        encoding="utf-8",
    )
    return config


def test_detect_stale_measurement_flags_leftover_test_profile(tmp_path):
    config = _write_managed(tmp_path, "Personal listening profile [APO QUIET]")
    assert detect_stale_measurement(config) == "Personal listening profile [APO QUIET]"


def test_detect_stale_measurement_ignores_normal_profile(tmp_path):
    config = _write_managed(tmp_path, "Personal listening profile")
    assert detect_stale_measurement(config) is None


def test_detect_stale_measurement_handles_missing_managed_file(tmp_path):
    config = tmp_path / "config.txt"
    config.write_text("", encoding="utf-8")
    assert detect_stale_measurement(config) is None
    assert detect_stale_measurement(None) is None
