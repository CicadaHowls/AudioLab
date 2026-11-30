from audiolab.integrations.equalizer_apo import render_config
from audiolab.models.profile import EqualizerProfile


def test_apo_config_contains_preamp_and_filter():
    profile = EqualizerProfile("test", "device", [3.0] + [0.0] * 9, preamp_db=-3)
    text = render_config(profile)
    assert "Preamp: -3.00 dB" in text
    assert "Fc 31 Hz Gain 3.00 dB" in text
