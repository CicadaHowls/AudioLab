import numpy as np
from audiolab.dsp.biquad import Biquad
from audiolab.dsp.engine import EqualizerEngine
from audiolab.models.profile import EqualizerProfile


def test_zero_gain_is_transparent():
    samples = np.array([0.0, 0.1, -0.3, 0.8])
    result = Biquad.peaking(48000, 1000, 0).process(samples)
    np.testing.assert_allclose(result, samples, atol=1e-12)


def test_engine_applies_preamp():
    profile = EqualizerProfile("test", "device", preamp_db=6.0)
    result = EqualizerEngine(profile).process(np.array([1.0]))
    assert result[0] > 1.9


def test_stereo_filter_state_is_independent():
    samples = np.zeros((128, 2))
    samples[0, 0] = 1.0
    result = Biquad.peaking(48000, 1000, 6).process(samples)
    assert np.any(result[:, 0] != 0)
    np.testing.assert_array_equal(result[:, 1], np.zeros(128))
