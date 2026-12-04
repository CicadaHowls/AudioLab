from audiolab.integrations.equalizer_apo import (
    END_MARKER, BEGIN_MARKER, apply_profile_to_config, discover_apo_config,
    get_apo_status, merge_managed_block, record_apply, remember_config_path, render_config, resolve_device_pattern,
)
from audiolab.models.profile import EqualizerProfile
import pytest


def test_apo_config_contains_preamp_and_filter():
    profile = EqualizerProfile("test", "device", [3.0] + [0.0] * 9, preamp_db=-3)
    text = render_config(profile)
    assert "Preamp: -3.00 dB" in text
    assert "Fc 31 Hz Gain 3.00 dB" in text


def test_merge_preserves_unmanaged_config_and_replaces_audio_lab_block():
    original = "Preamp: 0 dB\nInclude: other.txt\n"
    first = merge_managed_block(original, EqualizerProfile("one", "device"))
    changed = merge_managed_block(first, EqualizerProfile("two", "device", preamp_db=-2))
    assert changed.startswith(original)
    assert changed.count(BEGIN_MARKER) == changed.count(END_MARKER) == 1
    assert "AudioLab profile: two" in changed
    assert "AudioLab profile: one" not in changed
    assert "Device: all\nStage: post-mix\nChannel: all" in changed


def test_managed_block_is_scoped_to_selected_headset():
    arctis = merge_managed_block("", EqualizerProfile("nova", "arctis_nova_7"))
    momentum = merge_managed_block("", EqualizerProfile("momentum", "momentum_5"))
    assert "Device: Arctis Nova 7" in arctis
    assert "Device: MOMENTUM 5" in momentum
    assert "Device: all" not in arctis + momentum


def test_incomplete_audio_lab_markers_are_rejected():
    with pytest.raises(ValueError, match="incomplete AudioLab marker"):
        merge_managed_block(f"{BEGIN_MARKER}\n", EqualizerProfile("test", "device"))


def test_apply_makes_backup_and_updates_only_managed_section(tmp_path):
    config = tmp_path / "config.txt"
    original = "# Existing APO config\nInclude: other.txt\n"
    config.write_text(original, encoding="utf-8")
    backup = apply_profile_to_config(EqualizerProfile("first", "device"), config)
    assert backup.read_text(encoding="utf-8") == original
    apply_profile_to_config(EqualizerProfile("second", "device"), config)
    assert backup.read_text(encoding="utf-8") == original
    cfg = config.read_text(encoding="utf-8")
    managed = (tmp_path / "AudioLab" / "audiolab-managed.txt").read_text(encoding="utf-8")
    assert "AudioLab profile: second" in managed
    assert "Include: AudioLab/audiolab-managed.txt" in cfg
    assert "Include: other.txt" in cfg


def test_apply_rejects_standalone_export_file(tmp_path):
    config = tmp_path / "audiolab.txt"
    config.write_text("Preamp: 0 dB\n", encoding="utf-8")
    with pytest.raises(ValueError, match="main config.txt"):
        apply_profile_to_config(EqualizerProfile("test", "device"), config)


def test_discovered_config_path_is_remembered(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    config = tmp_path / "EqualizerAPO" / "config" / "config.txt"
    config.parent.mkdir(parents=True)
    config.write_text("Preamp: 0 dB\n", encoding="utf-8")
    remember_config_path(config)
    assert discover_apo_config() == config

def test_apply_records_status(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    config = tmp_path / "config.txt"
    config.write_text("# user config\n", encoding="utf-8")
    profile = EqualizerProfile("Nova profile", "arctis_nova_7")
    apply_profile_to_config(profile, config)
    status = get_apo_status()
    assert status["config_path"] == config
    assert status["config_exists"] is True
    assert status["include_present"] is True
    assert status["managed_file_present"] is True
    assert status["last_profile"] == "Nova profile"


def test_get_apo_status_reports_missing_config(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setattr("audiolab.integrations.equalizer_apo.discover_apo_config", lambda: None)
    status = get_apo_status()
    assert status["config_path"] is None
    assert status["block_present"] is False


def test_profile_specific_device_pattern_overrides_headset_default():
    profile = EqualizerProfile("nova", "arctis_nova_7", apo_device_pattern="My Custom Output")
    merged = merge_managed_block("", profile)
    assert "Device: My Custom Output" in merged
    assert resolve_device_pattern(profile) == "My Custom Output"


def test_apply_skips_unchanged_managed_block(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    config = tmp_path / "config.txt"
    config.write_text("# user config\n", encoding="utf-8")
    profile = EqualizerProfile("Nova profile", "arctis_nova_7")
    backup = apply_profile_to_config(profile, config)
    assert backup is not None
    mtime = config.stat().st_mtime_ns
    result = apply_profile_to_config(profile, config)
    assert result is None
    assert config.stat().st_mtime_ns == mtime
    status = get_apo_status()
    assert status["last_apply_status"] == "unchanged"


def test_apply_migrates_inline_block_to_include_file(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    config = tmp_path / "config.txt"
    config.write_text(
        "Preamp: 0 dB\n" + merge_managed_block("", EqualizerProfile("old", "arctis_nova_7")),
        encoding="utf-8",
    )
    backup = apply_profile_to_config(EqualizerProfile("new", "arctis_nova_7"), config)
    assert backup is not None
    cfg = config.read_text(encoding="utf-8")
    managed = (tmp_path / "AudioLab" / "audiolab-managed.txt").read_text(encoding="utf-8")
    assert "# --- AudioLab managed include: START ---" in cfg
    assert "Include: AudioLab/audiolab-managed.txt" in cfg
    assert "# --- AudioLab managed EQ: START ---" not in cfg
    assert "AudioLab profile: new" in managed
