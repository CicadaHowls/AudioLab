import pytest

from audiolab.models.profile import EqualizerProfile, GRAPHIC_FREQUENCIES
from audiolab.services.eq_import import (
    EqImportError,
    make_imported_profile,
    parse_eq_text,
    profile_from_file,
)


def test_graphic_eq_is_interpolated_onto_graphic_bands():
    imported = parse_eq_text("GraphicEQ: 20 -10; 20000 10")
    assert imported.format == "graphic"
    assert imported.graphic_gains[0] == pytest.approx(-8.73, abs=0.05)
    assert imported.graphic_gains[5] == pytest.approx(1.33, abs=0.05)
    assert imported.graphic_gains[-1] == pytest.approx(9.35, abs=0.05)
    assert len(imported.graphic_gains) == len(GRAPHIC_FREQUENCIES)


def test_parametric_eq_imports_peaking_and_approximates_shelves():
    imported = parse_eq_text(
        "Preamp: -4.9 dB\n"
        "Filter 1: ON LSC Fc 105 Hz Gain -3.0 dB Q 0.70\n"
        "Filter 2: ON PK Fc 142 Hz Gain -5.7 dB Q 0.93\n"
        "Filter 3: ON NOTCH Fc 500 Hz Gain -2.0 dB Q 1.0\n"
    )
    assert imported.format == "parametric"
    assert imported.preamp_db == pytest.approx(-4.9)
    assert len(imported.bands) == 2
    assert imported.bands[0].frequency == 105
    assert imported.bands[0].q == pytest.approx(0.70)
    assert imported.bands[1].frequency == 142
    assert "1 shelf filter(s) approximated" in imported.notes
    assert "NOTCH" in imported.notes


def test_missing_preamp_adds_headroom_for_positive_gains():
    imported = parse_eq_text("Filter 1: ON PK Fc 1000 Hz Gain 6.0 dB Q 1.0")
    assert imported.preamp_db == pytest.approx(-6.0)
    assert "headroom" in imported.notes


def test_graphic_eq_wins_when_file_has_both_formats():
    imported = parse_eq_text(
        "Preamp: -2 dB\n"
        "Filter 1: ON PK Fc 1000 Hz Gain 3.0 dB Q 1.0\n"
        "GraphicEQ: 20 0; 20000 0\n"
    )
    assert imported.format == "graphic"
    assert imported.bands == ()
    assert imported.preamp_db == pytest.approx(-2.0)
    assert "ignored" in imported.notes


def test_empty_file_is_rejected():
    with pytest.raises(EqImportError):
        parse_eq_text("Preamp: -3 dB\n# nothing else\n")


def test_make_imported_profile_keeps_device_pattern():
    imported = parse_eq_text("GraphicEQ: 20 -2; 20000 -2")
    base = EqualizerProfile("Base", "arctis_nova_7", apo_device_pattern="Arctis Nova 7")
    profile = make_imported_profile(imported, "arctis_nova_7", "Imported", base)
    assert profile.source == "import"
    assert profile.name == "Imported"
    assert profile.apo_device_pattern == "Arctis Nova 7"
    assert len(profile.graphic_gains) == len(GRAPHIC_FREQUENCIES)


def test_profile_from_file_cleans_autoeq_name(tmp_path):
    path = tmp_path / "SteelSeries Arctis Nova 7 GraphicEQ.txt"
    path.write_text("GraphicEQ: 20 -1; 20000 -1", encoding="utf-8")
    profile = profile_from_file(path, "arctis_nova_7")
    assert profile.name == "SteelSeries Arctis Nova 7 (imported)"
    assert profile.preamp_db == pytest.approx(0.0)
