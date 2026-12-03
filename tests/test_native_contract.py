import pytest

from audiolab.models.native_contract import NATIVE_CONFIG_VERSION, NativeEngineConfig
from audiolab.models.profile import EqualizerProfile, PeakingBand


def test_native_config_from_profile_round_trip():
    profile = EqualizerProfile(
        "Music", "arctis_nova_7", [0, 1.5, 0, 0, -1, 0, 0, 2, 0, 0],
        parametric_bands=[PeakingBand(900, -2.0, 1.2, True)],
        preamp_db=-1.5, source="guided_calibration", game_executable="",
    )
    config = NativeEngineConfig.from_profile(profile)
    assert config.version == NATIVE_CONFIG_VERSION
    assert config.profile_name == "Music"
    assert config.device_id == "arctis_nova_7"
    assert config.preamp_db == -1.5
    assert len(config.bands) == 11
    assert NativeEngineConfig.from_dict(config.to_dict()) == config


def test_native_config_rejects_out_of_range_values():
    with pytest.raises(ValueError):
        NativeEngineConfig.from_dict({
            "version": 1, "profile_name": "Bad", "device_id": "d", "preamp_db": 0.0,
            "bands": [{"kind": "peaking", "frequency_hz": 1000, "gain_db": 99, "q": 1.0, "enabled": True}],
        })


def test_native_config_rejects_unknown_version():
    with pytest.raises(ValueError):
        NativeEngineConfig.from_dict({
            "version": 999, "profile_name": "Bad", "device_id": "d", "preamp_db": 0.0, "bands": [],
        })


def test_active_bands_excludes_disabled_or_zero_gain():
    profile = EqualizerProfile(
        "Test", "device", [0.0] * 10,
        parametric_bands=[PeakingBand(1000, 0.0, 1.0, True), PeakingBand(2000, 2.0, 1.0, False), PeakingBand(3000, 2.0, 1.0, True)],
    )
    config = NativeEngineConfig.from_profile(profile)
    active = config.active_bands()
    assert len(active) == 1
    assert active[0].frequency_hz == 3000.0