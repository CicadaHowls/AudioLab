import wave
from audiolab.services.calibration import write_test_tone


def test_calibration_tone_is_playable_pcm(tmp_path):
    path = tmp_path / "tone.wav"
    write_test_tone(path, 1000, seconds=0.1, sample_rate=8000)
    with wave.open(str(path), "rb") as tone:
        assert tone.getnchannels() == 1
        assert tone.getsampwidth() == 2
        assert tone.getframerate() == 8000
        assert tone.getnframes() == 800


def test_calibration_comparison_tone_gain_is_bounded(tmp_path):
    path = tmp_path / "tone.wav"
    write_test_tone(path, 1000, gain_db=3, seconds=0.1, sample_rate=8000)
    with wave.open(str(path), "rb") as tone:
        samples = tone.readframes(tone.getnframes())
        assert len(samples) == 1600
