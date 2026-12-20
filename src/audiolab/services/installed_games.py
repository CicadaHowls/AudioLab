"""Detect installed games from common launchers (files/folders only; no audio analysis)."""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

try:
    import winreg
except ImportError:  # non-Windows: registry lookups are skipped
    winreg = None

from .game_profiles import recommend_for_executable, recommend_for_game_name


@dataclass(frozen=True)
class InstalledGame:
    name: str
    exe_name: str
    source: str
    path: str = ""

    @property
    def key(self) -> str:
        return f"{self.source}|{self.exe_name.casefold()}|{self.name.casefold()}"


def _read_reg_str(key, value_name: str) -> str | None:
    try:
        value, _ = winreg.QueryValueEx(key, value_name)
    except (OSError, AttributeError):
        return None
    return str(value) if value else None


def _steam_libraries() -> list[Path]:
    roots: list[Path] = []
    reg_paths = []
    if winreg is not None:
        reg_paths = [
            (winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", "SteamPath"),
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam", "InstallPath"),
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Valve\Steam", "InstallPath"),
        ]
    for hive, subkey, name in reg_paths:
        try:
            with winreg.OpenKey(hive, subkey) as key:
                value = _read_reg_str(key, name)
        except OSError:
            value = None
        if value:
            roots.append(Path(value))
    # Common default
    roots.append(Path(os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")) / "Steam")
    libs: list[Path] = []
    seen = set()
    for root in roots:
        for lib in (root, root / "steamapps"):
            steamapps = lib if lib.name == "steamapps" else lib / "steamapps"
            if not steamapps.exists():
                continue
            resolved = str(steamapps).casefold()
            if resolved in seen:
                continue
            seen.add(resolved)
            libs.append(steamapps)
            vdf = steamapps / "libraryfolders.vdf"
            if vdf.exists():
                try:
                    text = vdf.read_text(encoding="utf-8", errors="ignore")
                except OSError:
                    text = ""
                for match in re.finditer(r'"path"\s*"([^"]+)"', text, flags=re.IGNORECASE):
                    raw = match.group(1).replace("\\\\", "\\")
                    candidate = Path(raw) / "steamapps"
                    cres = str(candidate).casefold()
                    if candidate.exists() and cres not in seen:
                        seen.add(cres)
                        libs.append(candidate)
    return libs


def scan_steam_games() -> list[InstalledGame]:
    games: list[InstalledGame] = []
    for steamapps in _steam_libraries():
        for manifest in steamapps.glob("appmanifest_*.acf"):
            try:
                text = manifest.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            name_m = re.search(r'"name"\s*"([^"]+)"', text)
            dir_m = re.search(r'"installdir"\s*"([^"]+)"', text)
            if not name_m or not dir_m:
                continue
            name = name_m.group(1).strip()
            install_dir = steamapps / "common" / dir_m.group(1)
            exe = _pick_exe(install_dir, name)
            if not exe:
                continue
            games.append(InstalledGame(name=name, exe_name=exe.name, source="Steam", path=str(exe)))
    return games


def _pick_exe(folder: Path, game_name: str) -> Path | None:
    if not folder.exists():
        return None
    try:
        exes = [p for p in folder.rglob("*.exe") if p.is_file()]
    except OSError:
        return None
    if not exes:
        return None
    bad = ("unins", "crash", "report", "setup", "launcher", "redistrib", "vc_redist", "dxsetup", "unitycrash", "dotnet", "directx", "vcredist", "installer")
    preferred = []
    fallback = []
    name_hint = re.sub(r"[^a-z0-9]+", "", game_name.casefold())
    for exe in exes:
        low = exe.name.casefold()
        if any(token in low for token in bad):
            continue
        score = 0
        rec = recommend_for_executable(exe.name) or recommend_for_game_name(game_name)
        if rec and exe.name.casefold() in rec.exe_names:
            score += 100
        stem = re.sub(r"[^a-z0-9]+", "", exe.stem.casefold())
        if name_hint and (stem in name_hint or name_hint in stem):
            score += 20
        if "win64" in low or "x64" in low:
            score += 5
        if "shipping" in low:
            score += 5
        depth = len(exe.relative_to(folder).parts)
        score -= depth
        (preferred if score > 0 else fallback).append((score, exe))
    candidates = preferred or fallback or [(0, exes[0])]
    candidates.sort(key=lambda item: (-item[0], len(str(item[1]))))
    return candidates[0][1]


def scan_epic_games() -> list[InstalledGame]:
    games: list[InstalledGame] = []
    manifest_dir = Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData")) / "Epic" / "EpicGamesLauncher" / "Data" / "Manifests"
    if not manifest_dir.exists():
        return games
    for item in manifest_dir.glob("*.item"):
        try:
            data = __import__("json").loads(item.read_text(encoding="utf-8", errors="ignore"))
        except Exception:
            continue
        name = str(data.get("DisplayName") or "").strip()
        launch_exe = str(data.get("LaunchExecutable") or "").strip()
        install = str(data.get("InstallLocation") or "").strip()
        if not name:
            continue
        exe_name = Path(launch_exe).name if launch_exe else ""
        path = str(Path(install) / launch_exe) if install and launch_exe else ""
        # Epic manifests sometimes point at a bootstrapper/launcher; prefer a real game exe.
        if install and (not exe_name or any(t in exe_name.casefold() for t in ("bootstrap", "launcher", "handler"))):
            picked = _pick_exe(Path(install), name)
            if picked:
                exe_name = picked.name
                path = str(picked)
        if exe_name:
            games.append(InstalledGame(name=name, exe_name=exe_name, source="Epic", path=path))
    return games


def scan_installed_games() -> list[InstalledGame]:
    found: list[InstalledGame] = []
    seen = set()
    for game in [*scan_steam_games(), *scan_epic_games()]:
        if game.key in seen:
            continue
        seen.add(game.key)
        found.append(game)
    # Prefer known/recommended games first, then name.
    def sort_key(g: InstalledGame):
        rec = recommend_for_executable(g.exe_name) or recommend_for_game_name(g.name)
        return (0 if rec else 1, g.name.casefold())
    found.sort(key=sort_key)
    return found
