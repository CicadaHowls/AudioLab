import json

from audiolab.services.installed_games import (
    InstalledGame, _pick_exe, _pick_linux_exe, scan_heroic_games, scan_steam_games,
)
from pathlib import Path


def test_pick_exe_prefers_shipping_exe(tmp_path: Path):
    (tmp_path / "Launcher.exe").write_text("", encoding="utf-8")
    (tmp_path / "FortniteClient-Win64-Shipping.exe").write_text("", encoding="utf-8")
    picked = _pick_exe(tmp_path, "Fortnite")
    assert picked is not None
    assert picked.name == "FortniteClient-Win64-Shipping.exe"


def _make_manifest(steamapps: Path, appid: str, name: str, installdir: str) -> None:
    (steamapps / f"appmanifest_{appid}.acf").write_text(
        f'"AppState"\n{{\n\t"appid"\t\t"{appid}"\n\t"name"\t\t"{name}"\n'
        f'\t"installdir"\t\t"{installdir}"\n}}\n',
        encoding="utf-8")


def test_scan_steam_games_reads_linux_library_and_appid(tmp_path: Path, monkeypatch):
    home = tmp_path / "home"
    steamapps = home / ".local" / "share" / "Steam" / "steamapps"
    common = steamapps / "common"
    common.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_DATA_HOME", str(home / ".local" / "share"))
    monkeypatch.delenv("STEAM_ROOT", raising=False)
    monkeypatch.setenv("PROGRAMFILES(X86)", str(tmp_path / "no-windows-steam"))

    metro = common / "Metro Exodus Enhanced Edition"
    (metro / "Benchmark").mkdir(parents=True)
    (metro / "MetroExodus.exe").write_text("", encoding="utf-8")
    (metro / "Benchmark" / "Benchmark.exe").write_text("", encoding="utf-8")
    _make_manifest(steamapps, "1449560", "Metro Exodus Enhanced Edition",
                   "Metro Exodus Enhanced Edition")

    bioshock = common / "BioShock Remastered" / "Build" / "Final"
    bioshock.mkdir(parents=True)
    (bioshock / "BioshockHD.exe").write_text("", encoding="utf-8")
    _make_manifest(steamapps, "409710", "BioShock Remastered", "BioShock Remastered")

    proton = common / "Proton - Experimental" / "files" / "share"
    proton.mkdir(parents=True)
    (proton / "wine.exe").write_text("", encoding="utf-8")
    _make_manifest(steamapps, "1493710", "Proton Experimental", "Proton - Experimental")
    _make_manifest(steamapps, "1391110", "Steam Linux Runtime 2.0 (soldier)",
                   "SteamLinuxRuntime_soldier")

    games = {g.appid: g for g in scan_steam_games()}

    assert set(games) == {"1449560", "409710"}
    assert games["1449560"].name == "Metro Exodus Enhanced Edition"
    assert games["1449560"].exe_name == "MetroExodus.exe"
    assert games["409710"].exe_name == "BioshockHD.exe"
    assert games["1449560"].source == "Steam"


def test_scan_steam_games_follows_extra_library_vdf(tmp_path: Path, monkeypatch):
    home = tmp_path / "home"
    primary = home / ".local" / "share" / "Steam" / "steamapps"
    primary.mkdir(parents=True)
    extra = tmp_path / "second-lib" / "steamapps"
    game_dir = extra / "common" / "Demo Game"
    game_dir.mkdir(parents=True)
    (game_dir / "Demo.exe").write_text("", encoding="utf-8")
    _make_manifest(extra, "123456", "Demo Game", "Demo Game")
    (primary / "libraryfolders.vdf").write_text(
        '"libraryfolders"\n{\n\t"0"\n\t{\n\t\t"path"\t\t"' + str(tmp_path / "second-lib") + '"\n\t}\n}\n',
        encoding="utf-8")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_DATA_HOME", str(home / ".local" / "share"))
    monkeypatch.delenv("STEAM_ROOT", raising=False)
    monkeypatch.setenv("PROGRAMFILES(X86)", str(tmp_path / "no-windows-steam"))

    games = scan_steam_games()

    assert [(g.appid, g.name, g.exe_name) for g in games] == [
        ("123456", "Demo Game", "Demo.exe")]


def test_pick_linux_exe_finds_native_binary(tmp_path: Path):
    (tmp_path / "runner.sh").write_text("#!/bin/sh\n", encoding="utf-8")
    (tmp_path / "runner.sh").chmod(0o755)
    native = tmp_path / "mygame"
    native.write_bytes(b"")
    native.chmod(0o755)
    picked = _pick_linux_exe(tmp_path, "My Game")
    assert picked == native


def test_installed_game_has_appid_default():
    game = InstalledGame("X", "x.exe", "Steam")
    assert game.appid == ""


def test_scan_heroic_games_reads_flatpak_legendary_installed_json(tmp_path: Path, monkeypatch):
    home = tmp_path / "home"
    legendary = home / ".var" / "app" / "com.heroicgameslauncher.hgl" / "config" / "heroic" / "legendaryConfig" / "legendary"
    legendary.mkdir(parents=True)
    install = home / "Games" / "Heroic" / "Fortnite"
    exe = install / "FortniteGame" / "Binaries" / "Win64" / "FortniteClient-Win64-Shipping_EAC_EOS.exe"
    exe.parent.mkdir(parents=True)
    exe.write_text("", encoding="utf-8")
    (install / "Engine").mkdir()
    (install / "Engine" / "FortniteBootstrapper.exe").write_text("", encoding="utf-8")
    (legendary / "installed.json").write_text(json.dumps({
        "Fortnite": {
            "app_name": "Fortnite",
            "title": "Fortnite",
            "install_path": str(install),
            "executable": r"FortniteGame\Binaries\Win64\FortniteClient-Win64-Shipping_EAC_EOS.exe",
            "platform": "Windows",
        },
    }), encoding="utf-8")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    monkeypatch.delenv("HEROIC_CONFIG_DIR", raising=False)

    games = scan_heroic_games()

    assert [(g.name, g.exe_name, g.source, g.appid) for g in games] == [
        ("Fortnite", "FortniteClient-Win64-Shipping_EAC_EOS.exe", "Heroic", "")]
    assert games[0].path == str(exe)


def test_scan_heroic_games_falls_back_to_pick_exe_when_manifest_path_missing(tmp_path: Path, monkeypatch):
    home = tmp_path / "home"
    legendary = home / ".var" / "app" / "com.heroicgameslauncher.hgl" / "config" / "heroic" / "legendaryConfig" / "legendary"
    legendary.mkdir(parents=True)
    install = home / "Games" / "Heroic" / "Fortnite"
    exe = install / "FortniteGame" / "Binaries" / "Win64" / "FortniteClient-Win64-Shipping.exe"
    exe.parent.mkdir(parents=True)
    exe.write_text("", encoding="utf-8")
    (legendary / "installed.json").write_text(json.dumps({
        "Fortnite": {
            "app_name": "Fortnite",
            "title": "Fortnite",
            "install_path": str(install),
            "executable": r"FortniteGame\Binaries\Win64\Removed.exe",
        },
    }), encoding="utf-8")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home / ".config"))
    monkeypatch.delenv("HEROIC_CONFIG_DIR", raising=False)

    games = scan_heroic_games()

    assert [(g.name, g.exe_name, g.source) for g in games] == [
        ("Fortnite", "FortniteClient-Win64-Shipping.exe", "Heroic")]


def test_scan_heroic_games_skips_missing_install_and_uses_config_override(tmp_path: Path, monkeypatch):
    config = tmp_path / "heroic-config"
    legendary = config / "legendaryConfig" / "legendary"
    legendary.mkdir(parents=True)
    install = tmp_path / "sideload"
    install.mkdir()
    (install / "Demo.exe").write_text("", encoding="utf-8")
    (legendary / "installed.json").write_text(json.dumps({
        "Demo": {"title": "Demo", "install_path": str(install), "executable": "Demo.exe"},
        "Gone": {"title": "Gone", "install_path": str(tmp_path / "missing"), "executable": "Gone.exe"},
    }), encoding="utf-8")
    monkeypatch.setenv("HEROIC_CONFIG_DIR", str(config))
    monkeypatch.setenv("HOME", str(tmp_path / "empty-home"))

    games = scan_heroic_games()

    assert [(g.name, g.exe_name, g.source) for g in games] == [("Demo", "Demo.exe", "Heroic")]


def test_scan_steam_games_does_not_duplicate_symlinked_steam_roots(tmp_path: Path, monkeypatch):
    home = tmp_path / "home"
    steamapps = home / ".local" / "share" / "Steam" / "steamapps"
    game_dir = steamapps / "common" / "Demo Game"
    game_dir.mkdir(parents=True)
    (game_dir / "Demo.exe").write_text("", encoding="utf-8")
    _make_manifest(steamapps, "123456", "Demo Game", "Demo Game")
    steam_dir = home / ".steam"
    steam_dir.mkdir()
    (steam_dir / "steam").symlink_to(home / ".local" / "share" / "Steam")
    (steam_dir / "root").symlink_to(home / ".local" / "share" / "Steam")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_DATA_HOME", str(home / ".local" / "share"))
    monkeypatch.delenv("STEAM_ROOT", raising=False)
    monkeypatch.setenv("PROGRAMFILES(X86)", str(tmp_path / "no-windows-steam"))

    games = scan_steam_games()

    assert [(g.appid, g.name) for g in games] == [("123456", "Demo Game")]
