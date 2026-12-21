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
    gains: tuple[float, ...] | None = None  # optional established per-game 10-band offsets
    preamp_db: float | None = None


# Curated offline recommendations. These are transparent starting points, not "pro" tunings.
_GAME_CATALOG = (
    GameRecommendation(
        "fortnite",
        "Fortnite",
        ("fortnite",),
        ("fortniteclient-win64-shipping.exe", "fortniteclient-win64-shipping_eac_eos.exe",
         "fortnitelauncher.exe"),
        "competitive",
        "Fortnite (established starter): clearer footsteps/build/fight cues, less low-mid mud, controlled boom. Lower 4-8 kHz if it gets sharp.",
        gains=(-1.5, -0.5, -1.0, -2.0, -1.5, 0.5, 2.0, 3.5, 2.5, 0.5),
        preamp_db=-2.5,
    ),
    GameRecommendation(
        "world_of_warships",
        "World of Warships",
        ("world of warships", "wows"),
        ("worldofwarships64.exe", "worldofwarships.exe"),
        "cinematic",
        "World of Warships (established starter): keeps shell/engine weight but adds mid/high clarity for incoming cues, voice and UI. Tame 2-4 kHz if too forward.",
        gains=(3.0, 3.5, 1.5, 0.0, -0.5, 0.5, 1.5, 1.5, 0.5, -0.5),
        preamp_db=-2.5,
    ),
    GameRecommendation(
        "metro",
        "Metro series",
        ("metro", "metro exodus", "metro 2033", "metro last light", "metro redux"),
        ("metroexodus.exe", "metro.exe", "metroll.exe", "metro2033.exe"),
        "immersive_fps",
        "Metro series (established starter): preserves dark atmosphere/LFE impact while lifting footsteps/dialog/cues. Reduce 8 kHz if hissy.",
        gains=(2.0, 2.5, 1.0, -0.5, -1.0, 0.5, 1.5, 2.0, 1.0, 0.0),
        preamp_db=-2.0,
    ),
)

_TYPE_PRESETS = {
    "competitive": {
        "label": "Competitive FPS / footsteps",
        "gains": (1.0, 1.5, 0.5, -1.0, -1.5, 0.0, 1.5, 3.0, 2.0, 0.5),
        "preamp_db": -2.0,
        "note": "Boosts footstep/cue detail and trims muddy low-mids. Can sound bright; lower 4-8 kHz if harsh.",
    },
    "cinematic": {
        "label": "Cinematic action / adventure",
        "gains": (2.0, 2.5, 1.0, 0.0, -0.5, 0.0, 0.5, 1.0, 1.5, 0.5),
        "preamp_db": -1.5,
        "note": "More impact and body with a gentle detail lift. Good for single-player action.",
    },
    "open_world_rpg": {
        "label": "Open-world RPG / story immersion",
        "gains": (1.5, 2.0, 1.0, 0.0, -0.5, 0.0, 0.5, 1.0, 1.0, 0.5),
        "preamp_db": -1.0,
        "note": "Keeps ambience/LFE weight while keeping voices and exploration cues clear.",
    },
    "immersive_fps": {
        "label": "Immersive FPS / atmospheric shooter",
        "gains": (1.5, 2.0, 0.5, -0.5, -1.0, 0.5, 1.5, 2.0, 1.5, 0.5),
        "preamp_db": -1.5,
        "note": "Balances atmosphere/impact with directional cues and dialog clarity (good for Metro-like games).",
    },
    "horror": {
        "label": "Horror / tension",
        "gains": (1.0, 1.5, 0.5, -0.5, -1.0, 0.0, 1.0, 2.0, 2.5, 1.0),
        "preamp_db": -1.5,
        "note": "Preserves rumble but lifts subtle cues and space. Reduce 8-16 kHz if hissy.",
    },
    "racing_sim": {
        "label": "Racing / vehicle sim",
        "gains": (2.0, 2.5, 1.0, -0.5, -1.0, 0.0, 0.5, 1.5, 1.0, 0.0),
        "preamp_db": -1.5,
        "note": "Emphasizes engine/body and tire/road detail without over-sharpening highs.",
    },
    "survival_crafting": {
        "label": "Survival / sandbox crafting",
        "gains": (1.5, 2.0, 1.0, -0.5, -0.5, 0.5, 1.0, 1.5, 1.0, 0.5),
        "preamp_db": -1.5,
        "note": "Keeps world ambience and impact while lifting voices, resource cues and exploration detail.",
    },
    "action_platformer": {
        "label": "Action / platformer / arcade",
        "gains": (1.0, 1.5, 0.5, -0.5, 0.0, 0.5, 1.5, 2.0, 1.5, 0.5),
        "preamp_db": -1.5,
        "note": "Crisp transients and upper-mid clarity for hazards, music and movement cues with controlled bass.",
    },
    "fighting": {
        "label": "Fighting / arena brawler",
        "gains": (1.5, 2.0, 1.0, 0.0, 0.0, 1.0, 1.5, 1.5, 1.0, 0.5),
        "preamp_db": -1.5,
        "note": "Punchy impacts with clear voices and announcers; lower 2-4 kHz if effects feel forward or shouty.",
    },
    "rhythm": {
        "label": "Rhythm / music",
        "gains": (1.5, 2.0, 0.5, 0.0, -0.5, 0.5, 1.0, 1.5, 1.5, 1.0),
        "preamp_db": -1.5,
        "note": "Adds beat weight and crisp highs for rhythm/music games; reduce 8-16 kHz if cymbals or highs get harsh.",
    },
    "strategy_sim": {
        "label": "Strategy / management / sim",
        "gains": (0.5, 1.0, 0.5, -0.5, 0.0, 0.5, 1.0, 1.5, 1.0, 0.0),
        "preamp_db": -1.0,
        "note": "Moderate lows with clear mids/highs for alerts, voices and UI over long strategy or management sessions.",
    },
    "mmo_coop": {
        "label": "MMO / co-op / live-service",
        "gains": (1.0, 1.5, 0.5, 0.0, 0.0, 0.5, 1.0, 1.5, 1.0, 0.5),
        "preamp_db": -1.5,
        "note": "Comfortable long-session balance with voice/ability cues kept clear and bass controlled.",
    },
    "party_social": {
        "label": "Party / social multiplayer",
        "gains": (1.0, 1.5, 0.5, 0.0, 0.5, 1.0, 1.5, 1.5, 1.0, 0.5),
        "preamp_db": -1.5,
        "note": "Prioritizes voice/chat clarity and punchy effects; reduce 2-4 kHz if voices or effects get shouty.",
    },
    "narrative_puzzle": {
        "label": "Puzzle / narrative / casual",
        "gains": (0.5, 0.5, 0.5, 0.0, 0.5, 1.0, 1.0, 0.5, 0.0, 0.0),
        "preamp_db": -0.5,
        "note": "Voice-forward, gentle balance for story, puzzle and casual games with low listening fatigue.",
    },
    "balanced": {
        "label": "Balanced",
        "gains": (0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0),
        "preamp_db": 0.0,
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


def _curve_for(goal: str, rec: GameRecommendation | None) -> tuple[tuple[float, ...], float, str, str]:
    goal = _ALIASES.get(goal, goal)
    preset = _TYPE_PRESETS.get(goal, _TYPE_PRESETS["balanced"])
    # Use an established per-game curve when the recommendation matches the selected goal.
    if rec and rec.goal == goal and rec.gains is not None and len(rec.gains) == 10:
        gains = tuple(float(x) for x in rec.gains)
        preamp_db = float(rec.preamp_db if rec.preamp_db is not None else preset.get("preamp_db", 0.0))
        note = rec.note + " " + preset["note"]
        label = f"{preset['label']} (established: {rec.label})"
        return gains, preamp_db, note, label
    gains = tuple(float(x) for x in preset["gains"])
    preamp_db = float(preset.get("preamp_db", 0.0))
    note = preset["note"]
    if rec:
        suggested = _TYPE_PRESETS.get(rec.goal, preset)["label"]
        note = f"Game match: {rec.label} (suggested: {suggested}). " + note
    return gains, preamp_db, note, preset["label"]


def make_game_profile(device_id: str, game_name: str, goal: str = "competitive",
                      game_executable: str = "",
                      base_profile: EqualizerProfile | None = None) -> EqualizerProfile:
    goal = _ALIASES.get(goal, goal)
    if goal not in _TYPE_PRESETS:
        raise ValueError(f"Unknown listening goal: {goal}")

    rec = recommend_for_game_name(game_name) or recommend_for_executable(game_executable)
    offsets, suggested_preamp, note, label = _curve_for(goal, rec)

    if base_profile is None:
        gains = [float(x) for x in offsets]
        preamp_db = float(suggested_preamp)
        parametric_bands = []
        base_note = ""
    else:
        gains = [max(-12.0, min(12.0, float(base) + float(offset)))
                 for base, offset in zip(base_profile.graphic_gains, offsets)]
        # Keep user's base preamp if they already set one; otherwise use suggestion.
        preamp_db = float(base_profile.preamp_db) if abs(float(base_profile.preamp_db)) > 0.01 else float(suggested_preamp)
        parametric_bands = deepcopy(base_profile.parametric_bands)
        base_note = f" Layered onto {base_profile.name}."

    return EqualizerProfile(
        f"{game_name} - {label}",
        device_id,
        gains,
        parametric_bands=parametric_bands,
        preamp_db=preamp_db,
        source="game_template",
        notes="Starter game EQ (not generated from live game audio). " + note + base_note,
        game_executable=game_executable.strip(),
    )
