"""Double-precision RBJ peaking EQ filter using transposed direct form II."""
import math
import numpy as np


class Biquad:
    def __init__(self, b0: float, b1: float, b2: float, a0: float, a1: float, a2: float):
        if a0 == 0:
            raise ValueError("a0 must not be zero")
        self.b0, self.b1, self.b2 = b0 / a0, b1 / a0, b2 / a0
        self.a1, self.a2 = a1 / a0, a2 / a0
        self.z1 = self.z2 = None

    @classmethod
    def peaking(cls, sample_rate: float, frequency: float, gain_db: float, q: float = 1.0):
        if sample_rate <= 0 or not 0 < frequency < sample_rate / 2 or q <= 0:
            raise ValueError("Require positive sample rate/Q and frequency below Nyquist")
        a = 10.0 ** (gain_db / 40.0)
        w = 2.0 * math.pi * frequency / sample_rate
        alpha = math.sin(w) / (2.0 * q)
        c = math.cos(w)
        return cls(1 + alpha * a, -2 * c, 1 - alpha * a,
                   1 + alpha / a, -2 * c, 1 - alpha / a)

    def process(self, samples: np.ndarray) -> np.ndarray:
        x = np.asarray(samples, dtype=np.float64)
        if x.ndim not in (1, 2):
            raise ValueError("Audio samples must have shape (frames,) or (frames, channels)")
        was_mono = x.ndim == 1
        if was_mono:
            x = x[:, None]
        if self.z1 is None:
            self.z1 = np.zeros(x.shape[1], dtype=np.float64)
            self.z2 = np.zeros(x.shape[1], dtype=np.float64)
        elif len(self.z1) != x.shape[1]:
            raise ValueError("Channel count cannot change while a filter is processing")
        y = np.empty_like(x)
        for channel in range(x.shape[1]):
            z1, z2 = self.z1[channel], self.z2[channel]
            for frame, value in enumerate(x[:, channel]):
                out = self.b0 * value + z1
                z1 = self.b1 * value - self.a1 * out + z2
                z2 = self.b2 * value - self.a2 * out
                y[frame, channel] = out
            self.z1[channel], self.z2[channel] = z1, z2
        return y[:, 0] if was_mono else y
