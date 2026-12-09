"""Built-in EQ presets for testing and quick starting points."""
from copy import deepcopy
from audiolab.models.profile import EqualizerProfile, PeakingBand


PRESETS = {
    "flat": {
        "label": "Preset: Flat / Reference (baseline)",
        "gains": [0, 0, 0, 0, 0, 0, 0, 0, 0, 0],
        "preamp_db": 0.0,
        "notes": "No EQ. Use as baseline for A/B testing. (Starter preset; Save as profile if you want to keep it.)",
    },
    "bass_boost": {
        "label": "Preset: Bass Boost (noticeable)",
        "gains": [4, 3.5, 2.5, 1, 0, 0, 0, 0, 0, 0],
        "preamp_db": -2.0,
        "notes": "More low-end impact. Preamp reduced to avoid clipping. (Starter preset.)",
    },
    "treble_boost": {
        "label": "Preset: Treble / Detail Boost (noticeable)",
        "gains": [0, 0, 0, 0, 0, 0, 1, 2, 3, 3],
        "preamp_db": -1.5,
        "notes": "More sparkle and detail. Can sound sharp on bright headphones. (Starter preset.)",
    },
    "vocal_clarity": {
        "label": "Preset: Vocal Clarity / Podcast (moderate)",
        "gains": [-1, -1, 0, 1, 2, 2.5, 2, 1, 0, -1],
        "preamp_db": -1.0,
        "notes": "Brings voices forward and reduces rumble/hiss. (Starter preset.)",
    },
    "music_pop": {
        "label": "Preset: Music - Pop (moderate V-shape)",
        "gains": [2, 1.5, 0.5, 0, 0.5, 1, 1.5, 2, 2, 1.5],
        "preamp_db": -1.5,
        "notes": "Slight V-shape for punch and sparkle. (Starter preset.)",
    },
    "music_rock": {
        "label": "Preset: Music - Rock (moderate)",
        "gains": [2.5, 2, 1, 0, -0.5, 0, 1, 2, 2.5, 2],
        "preamp_db": -1.5,
        "notes": "Energy in bass and cymbals; keeps mids present. (Starter preset.)",
    },
    "music_classical": {
        "label": "Preset: Music - Classical (subtle)",
        "gains": [0, 0, 0, 0, 0, 0, 0, 0.5, 1, 1.5],
        "preamp_db": 0.0,
        "notes": "Mostly neutral with a touch of air. (Starter preset.)",
    },
    "music_electronic": {
        "label": "Preset: Music - Electronic (noticeable)",
        "gains": [4, 3, 1.5, 0, -1, 0, 1, 2, 3, 2],
        "preamp_db": -2.0,
        "notes": "Deep bass and crisp highs for EDM/electronic. (Starter preset.)",
    },
    "movie": {
        "label": "Preset: Movie / Cinematic (moderate)",
        "gains": [3, 2, 1, 0, 0, 0, 0.5, 1.5, 2, 1],
        "preamp_db": -1.5,
        "notes": "Impact and clarity without drowning dialog. (Starter preset.)",
    },
    "fps": {
        "label": "Preset: Gaming - FPS / Footsteps (noticeable)",
        "gains": [1, 0, -1, -1.5, -1, 0.5, 2, 3, 2.5, 1],
        "preamp_db": -1.5,
        "notes": "Reduces boom; emphasizes footsteps/detail cues. (Starter preset.)",
    },
    "rpg": {
        "label": "Preset: Gaming - RPG / Immersion (mild)",
        "gains": [2, 1.5, 1, 0, 0, 0, 0.5, 1, 1.5, 1],
        "preamp_db": -1.0,
        "notes": "Warm immersion with mild clarity lift. (Starter preset.)",
    },
    "arctis_nova_7_autoeq": {
        "label": "Preset: Arctis Nova 7 - AutoEQ (Rtings, measured)",
        "gains": [-3.8, -1.6, -7.2, 2.5, 1.8, -0.5, 0, 3.9, -4.9, 5.3],
        "preamp_db": -5.2,
        "notes": "AutoEQ fixed-band correction measured by Rtings (B&K 5128). "
                 "Source: jaakkopasanen/AutoEq (MIT). Import the matching GraphicEQ.txt for finer detail. (Starter preset.)",
        "device": "arctis_nova_7",
    },
}


def list_preset_names(device_id: str | None = None) -> list[tuple[str, str]]:
    return [(key, value["label"]) for key, value in PRESETS.items()
            if device_id is None or not value.get("device") or value.get("device") == device_id]


def list_presets_for_device(device_id: str | None = None):
    """Return preset profiles for tray/UI menus."""
    presets = []
    for preset_id, preset in PRESETS.items():
        if device_id is not None and preset.get("device") and preset.get("device") != device_id:
            continue
        presets.append(make_preset_profile(device_id or (preset.get("device") or "arctis_nova_7"), preset_id))
    return presets


def make_preset_profile(device_id: str, preset_id: str, base_profile: EqualizerProfile | None = None) -> EqualizerProfile:
    if preset_id not in PRESETS:
        raise ValueError(f"Unknown preset: {preset_id}")
    preset = PRESETS[preset_id]
    gains = [float(g) for g in preset["gains"]]
    preamp_db = float(preset["preamp_db"])
    parametric_bands = deepcopy(base_profile.parametric_bands) if base_profile else []
    return EqualizerProfile(
        preset["label"], device_id, gains, parametric_bands=parametric_bands,
        preamp_db=preamp_db, source="preset", notes=preset["notes"],
        apo_device_pattern=base_profile.apo_device_pattern if base_profile else "",
    )
