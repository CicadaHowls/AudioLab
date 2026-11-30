import numpy as np
from audiolab.dsp.response import profile_response
from audiolab.models.profile import EqualizerProfile, PeakingBand


def test_flat_profile_has_flat_response():
    profile = EqualizerProfile("flat", "headset")
    frequencies, response = profile_response(profile, np.array([50.0, 1000.0, 12000.0]))
    np.testing.assert_array_equal(frequencies, [50.0, 1000.0, 12000.0])
    np.testing.assert_allclose(response, 0.0, atol=1e-12)


def test_parametric_peak_appears_in_response_curve():
    profile = EqualizerProfile(
        "peak", "headset", parametric_bands=[PeakingBand(1000, 6.0, q=1.0)])
    _, response = profile_response(profile, np.array([100.0, 1000.0, 10000.0]))
    assert response[1] > 5.9
    assert response[1] > response[0]
    assert response[1] > response[2]


def test_preamp_shifts_entire_curve():
    profile = EqualizerProfile("preamp", "headset", preamp_db=-4.0)
    _, response = profile_response(profile, np.array([100.0, 1000.0, 10000.0]))
    np.testing.assert_allclose(response, -4.0, atol=1e-12)
