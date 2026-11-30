import numpy as np
from audiolab.dsp.biquad import Biquad
from audiolab.models.profile import EqualizerProfile, GRAPHIC_FREQUENCIES


class EqualizerEngine:
    """Offline/block DSP runner. Keeps filter state across consecutive blocks."""
    def __init__(self, profile: EqualizerProfile, sample_rate: int = 48000):
        self.sample_rate = sample_rate
        self.preamp = 10.0 ** (profile.preamp_db / 20.0)
        bands = [Biquad.peaking(sample_rate, f, g, 1.4)
                 for f, g in zip(GRAPHIC_FREQUENCIES, profile.graphic_gains) if g]
        bands += [Biquad.peaking(sample_rate, b.frequency, b.gain_db, b.q)
                  for b in profile.parametric_bands if b.enabled and b.gain_db]
        self.filters = bands

    def process(self, samples: np.ndarray) -> np.ndarray:
        result = np.asarray(samples, dtype=np.float64) * self.preamp
        for band in self.filters:
            result = band.process(result)
        return result
