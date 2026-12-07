from audiolab.models.profile import EqualizerProfile
from audiolab.services.presets import list_preset_names, make_preset_profile


def test_list_preset_names_has_expected_entries():
    names = dict(list_preset_names())
    assert "flat" in names
    assert "music_pop" in names
    assert "fps" in names


def test_device_specific_presets_only_appear_for_that_headset():
    arctis = dict(list_preset_names("arctis_nova_7"))
    momentum = dict(list_preset_names("momentum_5"))
    assert "arctis_nova_7_autoeq" in arctis
    assert "arctis_nova_7_autoeq" not in momentum
    assert "music_pop" in momentum


def test_arctis_autoeq_preset_uses_fixed_band_correction():
    profile = make_preset_profile("arctis_nova_7", "arctis_nova_7_autoeq")
    assert profile.preamp_db == -5.2
    assert profile.graphic_gains[2] == -7.2
    assert profile.graphic_gains[9] == 5.3
    assert "AutoEQ" in profile.notes


def test_make_preset_profile_preserves_apo_device_pattern():
    base = EqualizerProfile("Base", "arctis_nova_7", apo_device_pattern="Arctis Nova 7")
    profile = make_preset_profile("arctis_nova_7", "flat", base_profile=base)
    assert profile.apo_device_pattern == "Arctis Nova 7"


def test_make_preset_profile():
    profile = make_preset_profile("arctis_nova_7", "bass_boost")
    assert profile.device_id == "arctis_nova_7"
    assert profile.source == "preset"
    assert profile.preamp_db <= 0
    assert len(profile.graphic_gains) == 10
