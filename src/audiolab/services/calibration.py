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
    CalibrationQuestion(60, "Sub-bass", "Kick/rumble weight: too light or too heavy?"),
    CalibrationQuestion(120, "Bass punch", "Bass impact: thin or boomy?"),
    CalibrationQuestion(250, "Warmth/body", "Lower mids: muddy or clean?"),
    CalibrationQuestion(1000, "Vocals/presence", "Vocals/dialog: recessed or forward?"),
    CalibrationQuestion(3000, "Clarity/edge", "Detail: dull or harsh?"),
    CalibrationQuestion(6000, "Sibilance", "S/sharp sounds: soft or piercing?"),
    CalibrationQuestion(12000, "Air/sparkle", "High detail: dark or too bright?"),
)

RATING_OPTIONS = (
    (-3, "Much less"),
    (-2, "Less"),
    (-1, "Slightly less"),
    (0, "Balanced"),
    (1, "Slightly more"),
    (2, "More"),
    (3, "Much more"),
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
    """Ratings span -3 (reduce) to +3 (boost); returns a conservative starting curve."""
    if len(ratings) != len(QUESTIONS) or any(not -3 <= int(v) <= 3 for v in ratings):
        raise ValueError(f"Provide {len(QUESTIONS)} preference ratings from -3 through +3")
    # Map 7-question ratings to 10 graphic bands (31,62,125,250,500,1k,2k,4k,8k,16k)
    r = [int(v) for v in ratings]
    anchors = (
        r[0],                 # 31
        (r[0] + r[1]) / 2,    # 62
        r[1],                 # 125
        r[2],                 # 250
        (r[2] + r[3]) / 2,    # 500
        r[3],                 # 1k
        (r[3] + r[4]) / 2,    # 2k
        r[4],                 # 4k
        (r[4] + r[5]) / 2,    # 8k
        r[6],                 # 16k
    )
    gains = [max(-6.0, min(6.0, round(float(value) * 0.9, 1))) for value in anchors]
    return EqualizerProfile("Personal listening profile", device_id, gains,
                            source="guided_calibration",
                            notes="Preference-based starting point from 7-band guided tuning; adjust to taste.")
