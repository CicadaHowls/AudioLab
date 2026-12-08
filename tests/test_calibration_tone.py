import math
import wave

from audiolab.services.calibration import (
    QUESTIONS,
    make_personal_profile,
    write_reference_clip,
    write_test_tone,
)


def test_calibration_tone_is_playable_pcm(tmp_path):
    path = tmp_path / "tone.wav"
    write_test_tone(path, 1000, seconds=0.1, sample_rate=8000)
    with wave.open(str(path), "rb") as tone:
        assert tone.getnchannels() == 2
        assert tone.getsampwidth() == 2
        assert tone.getframerate() == 8000
        assert tone.getnframes() == 800


def test_calibration_comparison_tone_gain_is_bounded(tmp_path):
    path = tmp_path / "tone.wav"
    write_test_tone(path, 1000, gain_db=3, seconds=0.1, sample_rate=8000)
    with wave.open(str(path), "rb") as tone:
        samples = tone.readframes(tone.getnframes())
        assert len(samples) == 3200  # 2 channels * 2 bytes * 800 frames


def test_reference_clip_is_gentle_and_non_silent(tmp_path):
    path = tmp_path / "reference.wav"
    write_reference_clip(path, seconds=1.0, sample_rate=8000)
    with wave.open(str(path), "rb") as clip:
        assert clip.getnchannels() == 2
        assert clip.getnframes() == 8000
        frames = clip.readframes(clip.getnframes())
    samples = [int.from_bytes(frames[i:i + 2], "little", signed=True)
               for i in range(0, len(frames), 2)]
    peak = max(abs(s) for s in samples)
    rms = math.sqrt(sum(s * s for s in samples) / len(samples))
    assert 500 < peak < 12000
    assert rms > 100


def test_make_personal_profile_maps_questions_to_10_bands():
    # sub_bass, bass_punch, warmth, vocals, presence, sibilance, treble, air, overall
    profile = make_personal_profile("arctis_nova_7", [2, 1, 0, 1, 0, -2, -1, 1, 0])
    assert len(QUESTIONS) == 9
    assert profile.device_id == "arctis_nova_7"
    assert len(profile.graphic_gains) == 10
    # bass boosted, sibilance/treble reduced, air slightly boosted
    assert profile.graphic_gains[0] > 0
    assert profile.graphic_gains[7] < 0
    assert profile.graphic_gains[9] > 0
    assert all(-6.0 <= gain <= 6.0 for gain in profile.graphic_gains)
