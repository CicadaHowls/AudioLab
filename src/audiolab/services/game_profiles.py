"""Transparent, editable starting curves selected by game/audio goal."""
from copy import deepcopy
from audiolab.models.profile import EqualizerProfile

_PRESETS = {
    "competitive": (2, 1, 0, -1, -1, 0, 2, 3, 2, 0),
    "cinematic": (2, 2, 1, 0, 0, 0, 0, 1, 1, 0),
    "open_world_rpg": (1.5, 1.5, 1, 0, 0, 0, 0, 0.5, 1, 0),
    "balanced": (0, 0, 0, 0, 0, 0, 0, 0, 0, 0),
}

_LABELS = {
    "competitive": "Competitive",
    "cinematic": "Cinematic",
    "open_world_rpg": "Open World RPG",
    "balanced": "Balanced",
}

def make_game_profile(device_id: str, game_name: str, goal: str = "competitive",
                      game_executable: str = "",
                      base_profile: EqualizerProfile | None = None) -> EqualizerProfile:
    if goal not in _PRESETS:
        raise ValueError(f"Unknown listening goal: {goal}")
    offsets = _PRESETS[goal]
    if base_profile is None:
        gains = [float(x) for x in offsets]
        preamp_db = 0.0
        parametric_bands = []
        base_note = ""
    else:
        gains = [max(-12.0, min(12.0, float(base) + float(offset)))
                 for base, offset in zip(base_profile.graphic_gains, offsets)]
        preamp_db = base_profile.preamp_db
        parametric_bands = deepcopy(base_profile.parametric_bands)
        base_note = f" Layered onto {base_profile.name}."
    return EqualizerProfile(f"{game_name} - {_LABELS[goal]}", device_id,
                            gains, parametric_bands=parametric_bands,
                            preamp_db=preamp_db, source="game_template",
                            notes="Genre EQ adjustment; refine by ear; not generated from live game audio." + base_note,
                            game_executable=game_executable.strip())
