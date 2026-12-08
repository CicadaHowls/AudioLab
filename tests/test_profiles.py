import pytest
from audiolab.models.profile import EqualizerProfile, PeakingBand
from audiolab.services.calibration import make_personal_profile
from audiolab.services.game_profiles import make_game_profile


def test_profile_round_trip():
    profile = EqualizerProfile("x", "y", [1.0] * 10)
    assert EqualizerProfile.from_dict(profile.to_dict()) == profile


def test_calibration_creates_profile():
    result = make_personal_profile("headset", [1, 0, -1, 1, -1, 0, 2, -1, 0])
    assert result.device_id == "headset" and result.source == "guided_calibration"
    assert len(result.graphic_gains) == 10


def test_invalid_calibration_rejected():
    with pytest.raises(ValueError): make_personal_profile("headset", [0])
    with pytest.raises(ValueError): make_personal_profile("headset", [0,0,0,0,0,0,0,0,4])


def test_game_profile_explains_limit():
    result = make_game_profile("headset", "Example", "competitive")
    assert "not generated from live game audio" in result.notes


def test_open_world_rpg_profile_is_available():
    result = make_game_profile("headset", "My RPG", "open_world_rpg", "game.exe")
    assert result.name == "My RPG - Open-world RPG / story immersion"
    assert result.source == "game_template"
    assert result.game_executable == "game.exe"
    assert EqualizerProfile.from_dict(result.to_dict()) == result


def test_game_profile_layers_genre_tilt_on_personal_profile():
    base = EqualizerProfile("Personal", "headset", [1.0] * 10,
                            parametric_bands=[PeakingBand(900, 2.0)],
                            preamp_db=-2.0)
    result = make_game_profile("headset", "RPG", "open_world_rpg", base_profile=base)
    assert result.graphic_gains[0] == 2.5
    assert result.preamp_db == -2.0
    assert result.parametric_bands == base.parametric_bands
    assert result.parametric_bands[0] is not base.parametric_bands[0]
    assert "Layered onto Personal" in result.notes
