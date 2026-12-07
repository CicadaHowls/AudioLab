from types import SimpleNamespace

from audiolab.models.profile import EqualizerProfile
from audiolab.services import headless_measure


def _profile(name, device="arctis_nova_7"):
    return EqualizerProfile(name, device, [0.0] * 10)


def test_select_profile_prefers_last_applied_name_and_device():
    profiles = [_profile("Music"), _profile("Game"), _profile("Momentum", "momentum_5")]
    settings = {"apo_last_applied_profile": "Game", "apo_last_device": "arctis_nova_7"}
    assert headless_measure._select_profile(profiles, settings).name == "Game"


def test_select_profile_falls_back_to_device_then_first():
    profiles = [_profile("Music", "momentum_5"), _profile("Game")]
    assert headless_measure._select_profile(
        profiles, {"apo_last_device": "arctis_nova_7"}).name == "Game"
    assert headless_measure._select_profile(profiles, {}).name == "Music"


def test_select_profile_has_default_when_store_is_empty():
    profile = headless_measure._select_profile([], {})
    assert profile.name == "Default"
    assert len(profile.graphic_gains) == 10


def test_run_measurement_writes_report_and_history(tmp_path, monkeypatch):
    config = tmp_path / "config.txt"
    config.write_text("", encoding="utf-8")
    result = SimpleNamespace(
        passed=True, profile_name="Music", endpoint_id="{ep}", endpoint_label="Headphones",
        quiet_db=-50.0, loud_db=-25.0, difference_db=25.0, threshold_db=8.0,
        tone_hz=1000.0, capture_exe=tmp_path / "capture.exe",
    )
    monkeypatch.setattr(headless_measure, "discover_apo_config", lambda: config)
    monkeypatch.setattr(headless_measure, "ProfileStore", lambda: SimpleNamespace(load=lambda: []))
    monkeypatch.setattr(headless_measure, "load_app_settings", lambda: {})
    monkeypatch.setattr(headless_measure, "verify_apo_effect",
                        lambda profile, config_path, progress=None: result)
    report_path = tmp_path / "report.json"
    report = headless_measure.run_measurement(report_path)
    assert report["passed"] is True
    assert report["difference_db"] == 25.0
    assert report_path.exists()
    assert headless_measure.history_path().exists()


def test_run_measurement_fails_without_apo(monkeypatch):
    monkeypatch.setattr(headless_measure, "discover_apo_config", lambda: None)
    try:
        headless_measure.run_measurement()
    except RuntimeError as error:
        assert "Equalizer APO" in str(error)
    else:
        raise AssertionError("expected RuntimeError")
