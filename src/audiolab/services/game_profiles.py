"""Transparent, editable starting curves selected by game/audio goal."""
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
                      game_executable: str = "") -> EqualizerProfile:
    if goal not in _PRESETS:
        raise ValueError(f"Unknown listening goal: {goal}")
    return EqualizerProfile(f"{game_name} - {_LABELS[goal]}", device_id,
                            [float(x) for x in _PRESETS[goal]], source="game_template",
                            notes="Genre-based starting template; adjust by ear; not generated from live game audio.",
                            game_executable=game_executable.strip())
