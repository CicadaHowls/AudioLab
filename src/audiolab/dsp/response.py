"""Frequency-response calculation for profile preview and inspection."""
import cmath
import math
import numpy as np
from audiolab.dsp.biquad import Biquad
from audiolab.models.profile import EqualizerProfile, GRAPHIC_FREQUENCIES


def profile_response(
    profile: EqualizerProfile,
    frequencies: np.ndarray | None = None,
    sample_rate: int = 48000,
) -> tuple[np.ndarray, np.ndarray]:
    """Return frequency points and the cascade response in dB, including preamp."""
    if sample_rate <= 0:
        raise ValueError("sample_rate must be positive")
    if frequencies is None:
        frequencies = np.geomspace(20.0, min(20000.0, sample_rate / 2 - 1), 360)
    else:
        frequencies = np.asarray(frequencies, dtype=np.float64)

    filters = [Biquad.peaking(sample_rate, float(freq), float(gain), 1.4)
               for freq, gain in zip(GRAPHIC_FREQUENCIES, profile.graphic_gains) if gain]
    filters.extend(
        Biquad.peaking(sample_rate, band.frequency, band.gain_db, band.q)
        for band in profile.parametric_bands if band.enabled and band.gain_db
    )

    response = np.full(frequencies.shape, profile.preamp_db, dtype=np.float64)
    for index, frequency in np.ndenumerate(frequencies):
        omega = 2.0 * math.pi * float(frequency) / sample_rate
        z1 = cmath.exp(-1j * omega)
        z2 = z1 * z1
        for band in filters:
            numerator = band.b0 + band.b1 * z1 + band.b2 * z2
            denominator = 1.0 + band.a1 * z1 + band.a2 * z2
            magnitude = max(abs(numerator / denominator), 1e-15)
            response[index] += 20.0 * math.log10(magnitude)
    return frequencies, response
