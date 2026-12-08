"""Guided preference-based personalization (not a hearing test/audiogram)."""
from dataclasses import dataclass
import math
import random
import struct
import wave
from audiolab.models.profile import EqualizerProfile


@dataclass(frozen=True)
class CalibrationQuestion:
    key: str
    label: str
    prompt: str
    help_text: str
    frequency: int = 0  # optional tone preview frequency


QUESTIONS = (
    CalibrationQuestion(
        "bass",
        "Bass",
        "How does bass feel in your music?",
        "Think kick drums, bass guitar, and rumble. If it booms or muddies vocals, choose Less.",
        80,
    ),
    CalibrationQuestion(
        "warmth",
        "Warmth / body",
        "How do voices and instruments sound in the middle?",
        "If vocals sound thin, add a little. If they sound boxy or muddy, choose Less.",
        250,
    ),
    CalibrationQuestion(
        "vocals",
        "Vocals / presence",
        "Can you hear voices and lead instruments clearly?",
        "This affects lyrics, dialog, and the main instrument sitting in front of the mix.",
        2000,
    ),
    CalibrationQuestion(
        "treble",
        "Treble / detail",
        "How are cymbals, consonants, and detail?",
        "If S/T sounds are sharp or tiring, choose Less. If details are dull, choose More.",
        6000,
    ),
    CalibrationQuestion(
        "air",
        "Air / sparkle",
        "How much top-end sparkle do you want?",
        "This is subtle 'air'. Too much can sound hissy; too little can sound closed-in.",
        10000,
    ),
)

RATING_OPTIONS = (
    (-2, "Too much / reduce"),
    (-1, "A little too much"),
    (0, "Sounds good"),
    (1, "A little too little"),
    (2, "Too little / boost"),
)


def write_test_tone(path, frequency: int, gain_db: float = 0.0,
                    seconds: float = 1.6, sample_rate: int = 48000) -> None:
    """Write a gentle comparison tone, with fades to avoid clicks."""
    frame_count = int(seconds * sample_rate)
    fade = int(0.12 * sample_rate)
    # Softer than before; pure tones can feel sharp, especially high up.
    base = 0.045 if frequency < 2000 else 0.03 if frequency < 6000 else 0.018
    amplitude = base * 10.0 ** (gain_db / 20.0)
    if amplitude > 0.2:
        raise ValueError("Comparison tone gain is too high")
    with wave.open(str(path), "wb") as output:
        output.setnchannels(2)
        output.setsampwidth(2)
        output.setframerate(sample_rate)
        frames = bytearray()
        for i in range(frame_count):
            envelope = min(1.0, i / max(1, fade), (frame_count - i) / max(1, fade))
            # Add a quiet harmonic so it feels less piercing than a pure sine.
            t = i / sample_rate
            fundamental = math.sin(2 * math.pi * frequency * t)
            harmonic = 0.12 * math.sin(2 * math.pi * frequency * 2 * t)
            sample = int(32767 * amplitude * envelope * (fundamental + harmonic))
            packed = struct.pack("<h", sample)
            frames.extend(packed + packed)
        output.writeframes(frames)


def write_reference_clip(path, seconds: float = 12.0, sample_rate: int = 48000,
                         seed: int = 7) -> None:
    """Write a gentle, royalty-free synthetic reference clip.

    This is not real music; it's a soft chord/arpeggio texture meant to be less
    annoying than pure tones while giving the user something to EQ against.
    """
    rng = random.Random(seed)
    frame_count = int(seconds * sample_rate)
    fade = int(0.25 * sample_rate)
    # C minor-ish chord progression, low-passed by simple one-pole filter.
    chords = [
        [130.81, 196.00, 261.63, 311.13],  # C3 G3 C4 Eb4
        [116.54, 174.61, 233.08, 293.66],  # Bb2 F3 Bb3 D4
        [98.00, 155.56, 196.00, 261.63],   # G2 Eb3 G3 C4
        [103.83, 155.56, 207.65, 311.13],  # Ab2 Eb3 Ab3 Eb4
    ]
    note_ms = 420
    note_frames = int(sample_rate * note_ms / 1000)
    low = 0.0
    with wave.open(str(path), "wb") as output:
        output.setnchannels(2)
        output.setsampwidth(2)
        output.setframerate(sample_rate)
        frames = bytearray()
        for i in range(frame_count):
            t = i / sample_rate
            chord = chords[(i // (note_frames * 2)) % len(chords)]
            note_index = (i // note_frames) % len(chord)
            root = chord[0] / 2
            note = chord[note_index]
            # Soft arpeggio + pad.
            env_pos = (i % note_frames) / max(1, note_frames)
            pluck = math.exp(-5.5 * env_pos) * (1 - math.exp(-70 * env_pos))
            pad = 0.35 + 0.08 * math.sin(2 * math.pi * 0.25 * t)
            value = (
                0.20 * math.sin(2 * math.pi * root * t)
                + 0.16 * pluck * math.sin(2 * math.pi * note * t)
                + 0.05 * pad * math.sin(2 * math.pi * chord[2] * t)
                + 0.03 * pad * math.sin(2 * math.pi * chord[3] * t)
            )
            # A tiny deterministic noise shimmer, heavily filtered.
            noise = (rng.random() * 2 - 1) * 0.01
            value += noise
            # Simple low-pass to keep it gentle.
            low += 0.08 * (value - low)
            sample_value = low
            # Global fade and gentle level.
            envelope = min(1.0, i / max(1, fade), (frame_count - i) / max(1, fade))
            sample = int(32767 * 0.28 * envelope * sample_value)
            sample = max(-32767, min(32767, sample))
            packed = struct.pack("<h", sample)
            frames.extend(packed + packed)
        output.writeframes(frames)


def make_personal_profile(device_id: str, ratings: list[int]) -> EqualizerProfile:
    """Ratings span -2 (reduce) to +2 (boost); returns a conservative starting curve."""
    if len(ratings) != len(QUESTIONS) or any(not -2 <= int(v) <= 2 for v in ratings):
        raise ValueError(f"Provide {len(QUESTIONS)} preference ratings from -2 through +2")
    bass, warmth, vocals, treble, air = [int(v) for v in ratings]
    # Map 5 intuitive questions to 10 graphic bands (31,62,125,250,500,1k,2k,4k,8k,16k Hz).
    anchors = (
        bass * 1.2,                        # 31
        bass * 1.0,                        # 62
        (bass * 0.3 + warmth * 0.8),       # 125
        warmth * 1.0,                      # 250
        (warmth * 0.4 + vocals * 0.4),     # 500
        vocals * 1.0,                      # 1k
        (vocals * 0.8 + treble * 0.2),     # 2k
        treble * 1.0,                      # 4k
        (treble * 0.7 + air * 0.5),        # 8k
        air * 1.0,                         # 16k
    )
    gains = [max(-5.0, min(5.0, round(float(value), 1))) for value in anchors]
    return EqualizerProfile(
        "Personal listening profile",
        device_id,
        gains,
        source="guided_calibration",
        notes="Preference-based starting point from guided listening questions; fine-tune by ear.",
    )
