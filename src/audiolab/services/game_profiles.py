"""Transparent, editable starting curves selected by game/audio goal."""
from copy import deepcopy
from dataclasses import dataclass
from audiolab.models.profile import EqualizerProfile


@dataclass(frozen=True)
class GameRecommendation:
    key: str
    label: str
    aliases: tuple[str, ...]
    exe_names: tuple[str, ...]
    goal: str
    note: str


# Curated offline recommendations. These are transparent starting points, not "pro" tunings.
_GAME_CATALOG = (
    GameRecommendation(
        "fortnite",
        "Fortnite",
        ("fortnite",),
        ("fortniteclient-win64-shipping.exe", "fortnitelauncher.exe"),
        "competitive",
        "Fortnite (competitive): clearer footsteps/gun cues and restrained boom so builds/fights stay readable.",
    ),
    GameRecommendation(
        "world_of_warships",
        "World of Warships",
        ("world of warships", "wows"),
        ("worldofwarships64.exe", "worldofwarships.exe"),
        "cinematic",
        "World of Warships: keep explosions/engine weight but add clarity for shell cues and UI/voice detail.",
    ),
    GameRecommendation(
        "metro",
        "Metro series",
        ("metro", "metro exodus", "metro 2033", "metro last light"),
        ("metroexodus.exe", "metro.exe", "metroll.exe", "metro2033.exe"),
        "immersive_fps",
        "Metro series: preserve dark atmosphere and LFE impact, but lift cues/dialog so threats are easier to place.",
    ),
)

_TYPE_PRESETS = {
    "competitive": {
        "label": "Competitive FPS / footsteps",
        "gains": (1.0, 1.5, 0.5, -1.0, -1.5, 0.0, 1.5, 3.0, 2.0, 0.5),
        "note": "Boosts footstep/cue detail and trims muddy low-mids. Can sound bright; lower 4-8 kHz if harsh.",
    },
    "cinematic": {
        "label": "Cinematic action / adventure",
        "gains": (2.0, 2.5, 1.0, 0.0, -0.5, 0.0, 0.5, 1.0, 1.5, 0.5),
        "note": "More impact and body with a gentle detail lift. Good for single-player action.",
    },
    "open_world_rpg": {
        "label": "Open-world RPG / story immersion",
        "gains": (1.5, 2.0, 1.0, 0.0, -0.5, 0.0, 0.5, 1.0, 1.0, 0.5),
        "note": "Keeps ambience/LFE weight while keeping voices and exploration cues clear.",
    },
    "immersive_fps": {
        "label": "Immersive FPS / survival (atmosphere + cues)",
        "gains": (1.5, 2.0, 0.5, -0.5, -1.0, 0.5, 1.5, 2.0, 1.5, 0.5),
        "note": "Balances atmosphere/impact with directional cues and dialog clarity (good for Metro-like games).",
    },
    "horror": {
        "label": "Horror / tension",
        "gains": (1.0, 1.5, 0.5, -0.5, -1.0, 0.0, 1.0, 2.0, 2.5, 1.0),
        "note": "Preserves rumble but lifts subtle cues and space. Reduce 8-16 kHz if hissy.",
    },
    "racing_sim": {
        "label": "Racing / sim",
        "gains": (2.0, 2.5, 1.0, -0.5, -1.0, 0.0, 0.5, 1.5, 1.0, 0.0),
        "note": "Emphasizes engine/body and tire/road detail without over-sharpening highs.",
    },
    "balanced": {
        "label": "Balanced",
        "gains": (0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0),
        "note": "No tilt; use as a clean starting point.",
    },
}

# Keep old keys working.
_ALIASES = {"competitive": "competitive", "cinematic": "cinematic", "open_world_rpg": "open_world_rpg", "balanced": "balanced"}


def list_game_types() -> list[tuple[str, str]]:
    return [(key, value["label"]) for key, value in _TYPE_PRESETS.items()]


def list_known_games() -> list[GameRecommendation]:
    return list(_GAME_CATALOG)


def recommend_for_game_name(name: str) -> GameRecommendation | None:
    needle = (name or "").casefold().strip()
    if not needle:
        return None
    for rec in _GAME_CATALOG:
        if needle == rec.key or needle in rec.aliases or any(alias in needle or needle in alias for alias in rec.aliases):
            return rec
        if rec.label.casefold() in needle or needle in rec.label.casefold():
            return rec
    return None


def recommend_for_executable(exe_name: str) -> GameRecommendation | None:
    needle = (exe_name or "").casefold().strip()
    if not needle:
        return None
    for rec in _GAME_CATALOG:
        if needle in rec.exe_names:
            return rec
    return None


def make_game_profile(device_id: str, game_name: str, goal: str = "competitive",
                      game_executable: str = "",
                      base_profile: EqualizerProfile | None = None) -> EqualizerProfile:
    goal = _ALIASES.get(goal, goal)
    if goal not in _TYPE_PRESETS:
        raise ValueError(f"Unknown listening goal: {goal}")
    preset = _TYPE_PRESETS[goal]
    offsets = preset["gains"]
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

    rec = recommend_for_game_name(game_name) or recommend_for_executable(game_executable)
    note = preset["note"]
    if rec and rec.goal == goal:
        note = rec.note + " " + note
    elif rec:
        note = f"Game match: {rec.label} (suggested: { _TYPE_PRESETS.get(rec.goal, preset)['label'] }). " + note
    return EqualizerProfile(
        f"{game_name} - {preset['label']}",
        device_id,
        gains,
        parametric_bands=parametric_bands,
        preamp_db=preamp_db,
        source="game_template",
        notes="Starter game EQ (not generated from live game audio). " + note + base_note,
        game_executable=game_executable.strip(),
    )
