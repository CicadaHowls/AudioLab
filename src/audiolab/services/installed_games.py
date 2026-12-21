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
    appid: str = ""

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
    # Linux Steam installs (native and Flatpak) plus an explicit override.
    home = Path.home()
    steam_root = os.environ.get("STEAM_ROOT", "").strip()
    if steam_root:
        roots.append(Path(steam_root))
    xdg_data = Path(os.environ.get("XDG_DATA_HOME", home / ".local" / "share"))
    roots.extend([
        xdg_data / "Steam",
        home / ".local" / "share" / "Steam",
        home / ".steam" / "steam",
        home / ".steam" / "root",
        home / ".var" / "app" / "com.valvesoftware.Steam" / ".local" / "share" / "Steam",
        home / ".var" / "app" / "com.valvesoftware.Steam" / ".steam" / "steam",
    ])
    libs: list[Path] = []
    seen = set()
    for root in roots:
        for lib in (root, root / "steamapps"):
            steamapps = lib if lib.name == "steamapps" else lib / "steamapps"
            if not steamapps.exists():
                continue
            resolved = str(steamapps.resolve()).casefold()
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
                    cres = str(candidate.resolve()).casefold()
                    if candidate.exists() and cres not in seen:
                        seen.add(cres)
                        libs.append(candidate)
    return libs


# Steam libraries contain runtimes/tools (Proton, Steam Linux Runtime,
# redistributables) that are not games; keep them out of the picker.
_STEAM_TOOL_PREFIXES = (
    "proton ",
    "proton-",
    "steam linux runtime",
    "steamworks common redistributables",
    "steamvr",
    "wallpaper engine",
)


def _is_steam_tool(name: str, install_dir: str = "") -> bool:
    lowered = (name or "").casefold().strip()
    if any(lowered.startswith(prefix) for prefix in _STEAM_TOOL_PREFIXES):
        return True
    return (install_dir or "").casefold().startswith(("proton ", "steamlinuxruntime"))


def _manifest_appid(manifest: Path) -> str:
    stem = manifest.stem
    if "_" in stem:
        candidate = stem.split("_", 1)[1]
        if candidate.isdigit():
            return candidate
    return ""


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
            install_dir_name = dir_m.group(1).strip()
            if _is_steam_tool(name, install_dir_name):
                continue
            install_dir = steamapps / "common" / install_dir_name
            exe = _pick_exe(install_dir, name) or _pick_linux_exe(install_dir, name)
            if not exe:
                continue
            games.append(InstalledGame(
                name=name, exe_name=exe.name, source="Steam", path=str(exe),
                appid=_manifest_appid(manifest),
            ))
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


def _pick_linux_exe(folder: Path, game_name: str) -> Path | None:
    """Find a native Linux game binary when there is no Windows ``.exe``."""
    if not folder.exists():
        return None
    candidates: list[Path] = []
    for base in (folder, folder / "bin", folder / "game"):
        if not base.is_dir():
            continue
        try:
            children = list(base.iterdir())
        except OSError:
            continue
        for item in children:
            if not item.is_file() or item.suffix.casefold() in {".so", ".sh", ".py", ".desktop", ".txt", ".json"}:
                continue
            if item.name.casefold().startswith(("unins", "crash", "report", "setup", "launcher")):
                continue
            if os.access(item, os.X_OK):
                candidates.append(item)
    if not candidates:
        return None
    name_hint = re.sub(r"[^a-z0-9]+", "", game_name.casefold())
    def score(item: Path):
        stem = re.sub(r"[^a-z0-9]+", "", item.stem.casefold())
        points = 0
        if name_hint and (stem in name_hint or name_hint in stem):
            points += 20
        if item.parent == folder:
            points += 2
        return (-points, len(str(item)))
    candidates.sort(key=score)
    return candidates[0]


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


def _heroic_config_dirs() -> list[Path]:
    home = Path.home()
    dirs: list[Path] = []
    override = os.environ.get("HEROIC_CONFIG_DIR", "").strip()
    if override:
        dirs.append(Path(override))
    xdg_config = Path(os.environ.get("XDG_CONFIG_HOME", home / ".config"))
    dirs.extend([
        xdg_config / "heroic",
        home / ".config" / "heroic",
        home / ".var" / "app" / "com.heroicgameslauncher.hgl" / "config" / "heroic",
        home / ".var" / "app" / "com.heroicgameslauncher.hgl" / "data" / "heroic",
    ])
    unique: list[Path] = []
    seen = set()
    for directory in dirs:
        resolved = str(directory).casefold()
        if resolved in seen:
            continue
        seen.add(resolved)
        unique.append(directory)
    return unique


def _heroic_installed_files(config_dir: Path) -> list[Path]:
    candidates = [
        config_dir / "legendaryConfig" / "legendary" / "installed.json",
        config_dir / "legendary" / "installed.json",
        config_dir / "store" / "legendary" / "installed.json",
    ]
    return [candidate for candidate in candidates if candidate.is_file()]


def _heroic_exe(install_dir: Path, executable: str, game_name: str) -> Path | None:
    raw = (executable or "").strip().strip('"')
    if raw:
        candidate = Path(raw).expanduser()
        if not candidate.is_absolute():
            candidate = install_dir / raw.replace("\\", "/").lstrip("/")
        try:
            if candidate.is_file():
                return candidate
        except OSError:
            pass
    picked = _pick_exe(install_dir, game_name)
    if picked:
        return picked
    return _pick_linux_exe(install_dir, game_name)


def scan_heroic_games() -> list[InstalledGame]:
    """Detect Epic/GOG games installed through Heroic (Flatpak or native)."""
    games: list[InstalledGame] = []
    seen = set()
    for config_dir in _heroic_config_dirs():
        for installed_file in _heroic_installed_files(config_dir):
            try:
                data = __import__("json").loads(installed_file.read_text(encoding="utf-8", errors="ignore"))
            except Exception:
                continue
            if not isinstance(data, dict):
                continue
            for app_name, entry in data.items():
                if not isinstance(entry, dict):
                    continue
                name = str(entry.get("title") or entry.get("app_title") or app_name or "").strip()
                install = str(entry.get("install_path") or "").strip()
                if not name or not install:
                    continue
                install_dir = Path(install).expanduser()
                if not install_dir.is_dir():
                    continue
                exe = _heroic_exe(install_dir, str(entry.get("executable") or ""), name)
                if not exe:
                    continue
                game = InstalledGame(name=name, exe_name=exe.name, source="Heroic", path=str(exe))
                if game.key in seen:
                    continue
                seen.add(game.key)
                games.append(game)
    return games


def scan_installed_games() -> list[InstalledGame]:
    found: list[InstalledGame] = []
    seen = set()
    for game in [*scan_steam_games(), *scan_epic_games(), *scan_heroic_games()]:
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
