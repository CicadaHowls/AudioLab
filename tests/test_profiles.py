import pytest
from audiolab.models.profile import EqualizerProfile
from audiolab.services.calibration import make_personal_profile
from audiolab.services.game_profiles import make_game_profile


def test_profile_round_trip():
    profile = EqualizerProfile("x", "y", [1.0] * 10)
    assert EqualizerProfile.from_dict(profile.to_dict()) == profile


def test_calibration_creates_profile():
    result = make_personal_profile("headset", [1, 0, -1, 1, -1])
    assert result.device_id == "headset" and result.source == "guided_calibration"


def test_invalid_calibration_rejected():
    with pytest.raises(ValueError): make_personal_profile("headset", [0])


def test_game_profile_explains_limit():
    result = make_game_profile("headset", "Example", "competitive")
    assert "not generated from live game audio" in result.notes


def test_open_world_rpg_profile_is_available():
    result = make_game_profile("headset", "My RPG", "open_world_rpg", "game.exe")
    assert result.name == "My RPG - Open World RPG"
    assert result.source == "game_template"
    assert result.game_executable == "game.exe"
    assert EqualizerProfile.from_dict(result.to_dict()) == result
