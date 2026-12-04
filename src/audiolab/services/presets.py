"""Built-in EQ presets for testing and quick starting points."""
from copy import deepcopy
from audiolab.models.profile import EqualizerProfile, PeakingBand


PRESETS = {
    "flat": {
        "label": "Flat / Reference",
        "gains": [0, 0, 0, 0, 0, 0, 0, 0, 0, 0],
        "preamp_db": 0.0,
        "notes": "No EQ. Use as baseline for A/B testing.",
    },
    "bass_boost": {
        "label": "Bass Boost",
        "gains": [4, 3.5, 2.5, 1, 0, 0, 0, 0, 0, 0],
        "preamp_db": -2.0,
        "notes": "More low-end impact. Preamp reduced to avoid clipping.",
    },
    "treble_boost": {
        "label": "Treble / Detail Boost",
        "gains": [0, 0, 0, 0, 0, 0, 1, 2, 3, 3],
        "preamp_db": -1.5,
        "notes": "More sparkle and detail. Can sound sharp on bright headphones.",
    },
    "vocal_clarity": {
        "label": "Vocal Clarity / Podcast",
        "gains": [-1, -1, 0, 1, 2, 2.5, 2, 1, 0, -1],
        "preamp_db": -1.0,
        "notes": "Brings voices forward and reduces rumble/hiss.",
    },
    "music_pop": {
        "label": "Music - Pop",
        "gains": [2, 1.5, 0.5, 0, 0.5, 1, 1.5, 2, 2, 1.5],
        "preamp_db": -1.5,
        "notes": "Slight V-shape for punch and sparkle.",
    },
    "music_rock": {
        "label": "Music - Rock",
        "gains": [2.5, 2, 1, 0, -0.5, 0, 1, 2, 2.5, 2],
        "preamp_db": -1.5,
        "notes": "Energy in bass and cymbals; keeps mids present.",
    },
    "music_classical": {
        "label": "Music - Classical",
        "gains": [0, 0, 0, 0, 0, 0, 0, 0.5, 1, 1.5],
        "preamp_db": 0.0,
        "notes": "Mostly neutral with a touch of air.",
    },
    "music_electronic": {
        "label": "Music - Electronic",
        "gains": [4, 3, 1.5, 0, -1, 0, 1, 2, 3, 2],
        "preamp_db": -2.0,
        "notes": "Deep bass and crisp highs for EDM/electronic.",
    },
    "movie": {
        "label": "Movie / Cinematic",
        "gains": [3, 2, 1, 0, 0, 0, 0.5, 1.5, 2, 1],
        "preamp_db": -1.5,
        "notes": "Impact and clarity without drowning dialog.",
    },
    "fps": {
        "label": "Gaming - FPS / Footsteps",
        "gains": [1, 0, -1, -1.5, -1, 0.5, 2, 3, 2.5, 1],
        "preamp_db": -1.5,
        "notes": "Reduces boom; emphasizes footsteps/detail cues.",
    },
    "rpg": {
        "label": "Gaming - RPG / Immersion",
        "gains": [2, 1.5, 1, 0, 0, 0, 0.5, 1, 1.5, 1],
        "preamp_db": -1.0,
        "notes": "Warm immersion with mild clarity lift.",
    },
}


def list_preset_names() -> list[tuple[str, str]]:
    return [(k, v["label"]) for k, v in PRESETS.items()]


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
    )
