from audiolab.models.profile import EqualizerProfile, PeakingBand
from audiolab.services.native_bridge import (
    export_profile_for_native,
    load_native_config,
    native_bridge_enabled,
    set_native_bridge_enabled,
)


def test_export_profile_for_native_round_trip(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    profile = EqualizerProfile(
        "Music", "arctis_nova_7", [0.0] * 10,
        parametric_bands=[PeakingBand(1000, -2.0, 1.0, True)],
        preamp_db=-1.0,
    )
    path = export_profile_for_native(profile)
    assert path.exists()
    config = load_native_config(path)
    assert config.profile_name == "Music"
    assert config.preamp_db == -1.0
    assert len(config.active_bands()) == 1


def test_native_bridge_enabled_env_overrides_settings(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    set_native_bridge_enabled(False)
    assert native_bridge_enabled() is False
    monkeypatch.setenv("AUDIOLAB_NATIVE_BRIDGE", "1")
    assert native_bridge_enabled() is True
