"""Device-independent game EQ rules, with optional per-headset curves.

A game rule is stored once and shared by every headset:

* ``executables`` / ``steam_appids`` / ``wm_classes`` / ``title_patterns``
  describe how to recognise the game's process or focused window.
* ``device_curves[device_id]`` holds an absolute curve tuned for one headset
  (the same idea as the per-headset Spotify profiles).
* When a headset has no tuned curve for the rule, ``offsets_db`` is layered on
  top of that headset's Personal/base curve and ``preamp_trim_db`` adds
  headroom.

Rules are applied as transient profiles; they are not saved as per-device
profile copies.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
import json
import ntpath
from pathlib import Path
import re

from audiolab.models.profile import EqualizerProfile


def normalize_rule_executable(value: str) -> str:
    raw = str(value or "").strip().strip('"')
    if not raw:
        return ""
    name = ntpath.basename(raw.replace("/", "\\")).casefold()
    if name and not name.endswith(".exe"):
        name += ".exe"
    return name


def slugify_rule_id(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", str(value or "").casefold()).strip("-")
    return slug or "game"


@dataclass
class GameRule:
    id: str
    name: str
    goal: str = "competitive"
    executables: list[str] = field(default_factory=list)
    steam_appids: list[str] = field(default_factory=list)
    wm_classes: list[str] = field(default_factory=list)
    title_patterns: list[str] = field(default_factory=list)
    offsets_db: list[float] = field(default_factory=lambda: [0.0] * 10)
    preamp_trim_db: float = 0.0
    notes: str = ""
    # device_id -> {"gains": [10 floats], "preamp_db": float}
    device_curves: dict[str, dict] = field(default_factory=dict)

    def __post_init__(self):
        self.id = str(self.id or "")
        self.name = str(self.name or "").strip() or "Game"
        cleaned_exes = []
        for exe in self.executables or []:
            normalized = normalize_rule_executable(exe)
            if normalized and normalized not in cleaned_exes:
                cleaned_exes.append(normalized)
        self.executables = cleaned_exes
        self.steam_appids = [str(a).strip() for a in (self.steam_appids or []) if str(a).strip()]
        self.wm_classes = [str(c).strip() for c in (self.wm_classes or []) if str(c).strip()]
        self.title_patterns = [str(p) for p in (self.title_patterns or []) if str(p)]
        self.offsets_db = [float(v) for v in (self.offsets_db or [0.0] * 10)]
        if len(self.offsets_db) != 10:
            self.offsets_db = (self.offsets_db + [0.0] * 10)[:10]
        self.preamp_trim_db = float(self.preamp_trim_db or 0.0)
        curves: dict[str, dict] = {}
        for device_id, curve in (self.device_curves or {}).items():
            if not isinstance(curve, dict):
                continue
            gains = [float(v) for v in (curve.get("gains") or [])]
            if len(gains) != 10:
                continue
            entry = {"gains": gains}
            if curve.get("preamp_db") is not None:
                entry["preamp_db"] = float(curve["preamp_db"])
            if isinstance(curve.get("parametric_bands"), list):
                entry["parametric_bands"] = deepcopy(curve["parametric_bands"])
            curves[str(device_id)] = entry
        self.device_curves = curves

    def has_matchers(self) -> bool:
        return bool(self.executables or self.steam_appids or self.wm_classes or self.title_patterns)

    def matcher_summary(self) -> str:
        parts = []
        if self.executables:
            parts.append(", ".join(self.executables))
        if self.steam_appids:
            parts.append("SteamID " + ", ".join(self.steam_appids))
        if self.wm_classes:
            parts.append("class " + ", ".join(self.wm_classes))
        if self.title_patterns:
            parts.append("title " + ", ".join(self.title_patterns))
        return "; ".join(parts) or "no matchers"

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "goal": self.goal,
            "executables": list(self.executables),
            "steam_appids": list(self.steam_appids),
            "wm_classes": list(self.wm_classes),
            "title_patterns": list(self.title_patterns),
            "offsets_db": list(self.offsets_db),
            "preamp_trim_db": self.preamp_trim_db,
            "notes": self.notes,
            "device_curves": deepcopy(self.device_curves),
        }

    @classmethod
    def from_dict(cls, data: dict) -> "GameRule":
        raw_curves = data.get("device_curves") or {}
        return cls(
            id=str(data.get("id") or ""),
            name=str(data.get("name") or "Game"),
            goal=str(data.get("goal") or "competitive"),
            executables=list(data.get("executables") or []),
            steam_appids=list(data.get("steam_appids") or []),
            wm_classes=list(data.get("wm_classes") or []),
            title_patterns=list(data.get("title_patterns") or []),
            offsets_db=list(data.get("offsets_db") or [0.0] * 10),
            preamp_trim_db=float(data.get("preamp_trim_db", 0.0)),
            notes=str(data.get("notes") or ""),
            device_curves=raw_curves if isinstance(raw_curves, dict) else {},
        )


class GameRuleStore:
    def __init__(self, path: Path | None = None):
        base = Path(__import__("os").environ.get("APPDATA", Path.home() / ".config"))
        self.path = path or (base / "AudioLab" / "game_rules.json")

    def load(self) -> list[GameRule]:
        if not self.path.exists():
            return []
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return []
        if not isinstance(raw, list):
            return []
        rules = []
        for item in raw:
            if isinstance(item, dict):
                try:
                    rules.append(GameRule.from_dict(item))
                except (KeyError, TypeError, ValueError):
                    continue
        return rules

    def save(self, rules: list[GameRule]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_suffix(".tmp")
        temp.write_text(json.dumps([r.to_dict() for r in rules], indent=2, ensure_ascii=False) + "\n",
                        encoding="utf-8")
        temp.replace(self.path)


def _clamp(value: float, low: float = -12.0, high: float = 12.0) -> float:
    return max(low, min(high, float(value)))


def rule_has_device_curve(rule: GameRule, device_id: str) -> bool:
    return device_id in rule.device_curves


def resolve_game_profile(rule: GameRule, base_profile: EqualizerProfile) -> EqualizerProfile:
    """Build the transient profile for ``rule`` on ``base_profile``'s headset."""
    curve = rule.device_curves.get(base_profile.device_id)
    if curve and len(curve.get("gains") or []) == 10:
        gains = [float(v) for v in curve["gains"]]
        preamp_db = float(curve.get("preamp_db", base_profile.preamp_db))
        parametric_bands = deepcopy(base_profile.parametric_bands)
        curve_note = "Using this headset's tuned game curve."
    else:
        base_gains = list(base_profile.graphic_gains)
        while len(base_gains) < len(rule.offsets_db):
            base_gains.append(0.0)
        gains = [_clamp(base + offset)
                 for base, offset in zip(base_gains, rule.offsets_db)]
        preamp_db = float(base_profile.preamp_db) + float(rule.preamp_trim_db)
        parametric_bands = deepcopy(base_profile.parametric_bands)
        curve_note = f"Layered {rule.offsets_db} on {base_profile.name}."
        _ = curve_note
    notes = ("Game rule applied automatically (not generated from live game audio). "
             + (rule.notes + " " if rule.notes else "")
             + ("Using this headset's tuned game curve." if curve else
                f"Layered on {base_profile.name} with preamp trim {rule.preamp_trim_db:+.1f} dB."))
    return EqualizerProfile(
        rule.name,
        base_profile.device_id,
        gains,
        parametric_bands=parametric_bands,
        preamp_db=preamp_db,
        source="game_auto",
        notes=notes,
        game_executable=rule.executables[0] if rule.executables else "",
        spotify_profile=False,
        spotify_artists=[],
    )


def rule_from_legacy_profile(profile: EqualizerProfile) -> GameRule:
    """Turn one saved ``game_template`` profile into a rule with a device curve."""
    from audiolab.services.game_profiles import _TYPE_PRESETS, recommend_for_executable, recommend_for_game_name

    exe = profile.game_executable.strip()
    display = profile.name.split(" - ")[0].strip() or profile.name.strip() or "Game"
    rec = recommend_for_game_name(display) or recommend_for_executable(exe)
    goal = rec.goal if rec else "competitive"
    preset = _TYPE_PRESETS.get(goal, _TYPE_PRESETS["balanced"])
    if rec and rec.gains is not None and len(rec.gains) == 10 and rec.goal == goal:
        offsets = list(rec.gains)
        trim = float(rec.preamp_db if rec.preamp_db is not None else preset["preamp_db"])
    else:
        offsets = [float(v) for v in preset["gains"]]
        trim = float(preset.get("preamp_db", 0.0))
    executables = [exe] if exe else []
    if rec:
        for alias in rec.exe_names:
            if alias and alias not in executables:
                executables.append(alias)
    rule = GameRule(
        id=slugify_rule_id(display),
        name=display,
        goal=goal,
        executables=executables,
        offsets_db=offsets,
        preamp_trim_db=trim,
        notes=(profile.notes or "").replace(
            "Starter game EQ (not generated from live game audio).", "").strip(),
    )
    curve = {"gains": [float(v) for v in profile.graphic_gains],
             "preamp_db": float(profile.preamp_db)}
    if profile.parametric_bands:
        curve["parametric_bands"] = [b.__dict__.copy() for b in profile.parametric_bands]
    rule.device_curves[profile.device_id] = curve
    return rule


def unique_rule_id(rules: list[GameRule], desired: str) -> str:
    existing = {r.id.casefold() for r in rules}
    base = slugify_rule_id(desired)
    if base.casefold() not in existing:
        return base
    suffix = 2
    while f"{base}-{suffix}".casefold() in existing:
        suffix += 1
    return f"{base}-{suffix}"


def migrate_legacy_game_profiles(
    profiles: list[EqualizerProfile], rules: list[GameRule]
) -> tuple[list[GameRule], list[EqualizerProfile], bool]:
    """Move saved ``game_template`` profiles into shared rules.

    Returns ``(rules, remaining_profiles, migrated)``. Each legacy profile's
    exact curve is stored as that headset's ``device_curves`` entry, so the
    headset keeps sounding the same while the rule's matching metadata is
    shared across devices.
    """
    legacy = [p for p in profiles if p.source == "game_template" and p.game_executable.strip()]
    if not legacy:
        return rules, profiles, False
    migrated_rules = list(rules)

    def find_rule(exe: str) -> GameRule | None:
        normalized = normalize_rule_executable(exe)
        for rule in migrated_rules:
            if normalized and normalized in rule.executables:
                return rule
        return None

    moved_ids = set()
    for profile in legacy:
        exe = profile.game_executable.strip()
        rule = find_rule(exe)
        if rule is None:
            candidate = rule_from_legacy_profile(profile)
            rule = candidate
            migrated_rules.append(rule)
        else:
            # Preserve this headset's exact saved curve on the existing rule.
            curve = {"gains": [float(v) for v in profile.graphic_gains],
                     "preamp_db": float(profile.preamp_db)}
            if profile.parametric_bands:
                curve["parametric_bands"] = [b.__dict__.copy() for b in profile.parametric_bands]
            rule.device_curves[profile.device_id] = curve
            normalized = normalize_rule_executable(exe)
            if normalized and normalized not in rule.executables:
                rule.executables.append(normalized)
        moved_ids.add((profile.name, profile.device_id))
    remaining = [p for p in profiles
                 if (p.name, p.device_id) not in moved_ids
                 or not (p.source == "game_template" and p.game_executable.strip())]
    return migrated_rules, remaining, True


def rule_for_query(rules: list[GameRule], name: str, executable: str = "") -> GameRule | None:
    """Find an existing rule by name or executable for create/update flows."""
    needle = (name or "").strip().casefold()
    exe = normalize_rule_executable(executable)
    for rule in rules:
        if exe and exe in rule.executables:
            return rule
    for rule in rules:
        if needle and rule.name.strip().casefold() == needle:
            return rule
    return None
