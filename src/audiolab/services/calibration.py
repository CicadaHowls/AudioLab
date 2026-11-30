"""Guided preference-based personalization (not a hearing test/audiogram)."""
from dataclasses import dataclass
import math
import struct
import wave
from audiolab.models.profile import EqualizerProfile


@dataclass(frozen=True)
class CalibrationQuestion:
    frequency: int
    label: str
    prompt: str


QUESTIONS = (
    CalibrationQuestion(80, "Bass", "Does this low tone feel too weak or too strong?"),
    CalibrationQuestion(250, "Warmth", "Does this tone sound muddy, thin, or balanced?"),
    CalibrationQuestion(1000, "Presence", "Does this mid tone sound recessed, forward, or balanced?"),
    CalibrationQuestion(4000, "Clarity", "Does this upper-mid tone feel harsh, dull, or balanced?"),
    CalibrationQuestion(10000, "Treble", "Does this high tone feel too soft or too sharp?"),
)


def write_test_tone(path, frequency: int, gain_db: float = 0.0,
                    seconds: float = 2.0, sample_rate: int = 48000) -> None:
    """Write a low-level tone at a chosen EQ comparison gain, with short fades."""
    frame_count = int(seconds * sample_rate)
    fade = int(0.08 * sample_rate)
    amplitude = 0.08 * 10.0 ** (gain_db / 20.0)
    if amplitude > 0.25:
        raise ValueError("Comparison tone gain is too high")
    with wave.open(str(path), "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(sample_rate)
        frames = bytearray()
        for i in range(frame_count):
            envelope = min(1.0, i / max(1, fade), (frame_count - i) / max(1, fade))
            sample = int(32767 * amplitude * envelope * math.sin(2 * math.pi * frequency * i / sample_rate))
            frames.extend(struct.pack("<h", sample))
        output.writeframes(frames)


def make_personal_profile(device_id: str, ratings: list[int]) -> EqualizerProfile:
    """Ratings span -2 (reduce) to +2 (boost); returns a conservative starting curve."""
    if len(ratings) != len(QUESTIONS) or any(not -2 <= int(v) <= 2 for v in ratings):
        raise ValueError("Provide five preference ratings from -2 through +2")
    anchors = (ratings[0], ratings[0], ratings[0], ratings[1], 0,
               ratings[2], ratings[2], ratings[3], ratings[4], ratings[4])
    gains = [max(-6.0, min(6.0, float(value * 1.5))) for value in anchors]
    return EqualizerProfile("Personal listening profile", device_id, gains,
                            source="guided_calibration",
                            notes="Preference-based starting point; adjust to taste.")
