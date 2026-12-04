from audiolab.services.presets import list_preset_names, make_preset_profile


def test_list_preset_names_has_expected_entries():
    names = dict(list_preset_names())
    assert "flat" in names
    assert "music_pop" in names
    assert "fps" in names


def test_make_preset_profile():
    profile = make_preset_profile("arctis_nova_7", "bass_boost")
    assert profile.device_id == "arctis_nova_7"
    assert profile.source == "preset"
    assert profile.preamp_db <= 0
    assert len(profile.graphic_gains) == 10
