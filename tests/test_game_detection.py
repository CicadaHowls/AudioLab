from audiolab.models.profile import EqualizerProfile
from audiolab.services.game_detection import (
    FocusedWindow, RunningProcess, _extract_pid_names_and_appids, detect_game,
    find_running_game_profile, normalize_executable_name, normalize_process_names,
)
from audiolab.services.game_rules import GameRule


def test_normalize_executable_accepts_windows_path_and_extensionless_name():
    assert normalize_executable_name(r"C:\Games\ExampleGame") == "examplegame.exe"


def test_normalize_process_names_for_matching():
    assert normalize_process_names([r"C:\Games\Game.exe", "explorer"]) == {
        "game.exe", "explorer.exe"}


def test_finds_only_matching_game_profile_for_selected_headset():
    game = EqualizerProfile("RPG", "nova", source="game_template", game_executable="game.exe")
    other_device = EqualizerProfile("RPG other", "momentum", source="game_template", game_executable="game.exe")
    manual = EqualizerProfile("Manual", "nova", game_executable="game.exe")
    assert find_running_game_profile([manual, other_device, game], {"GAME.EXE"}, "nova") == game
    assert find_running_game_profile([game], {"other.exe"}, "nova") is None


def test_proton_process_extracts_game_exe_and_steam_appid():
    env = b"SteamAppId=1172470\0WINEPREFIX=/home/user/.wine\0"
    names, appids, wine = _extract_pid_names_and_appids(
        42, "wine64-preloader",
        ["Z:\\home\\user\\Steam\\steamapps\\common\\Game\\Game.exe", "-applaunch", "1172470"],
        env)
    assert "game.exe" in names
    assert "1172470" in appids
    assert wine is True


def test_proton_fortnite_eac_launch_matches_rule():
    names, appids, wine = _extract_pid_names_and_appids(
        42, "FortniteClient-",
        [r"Z:\home\user\Games\Heroic\Fortnite\FortniteGame\Binaries\Win64\FortniteClient-Win64-Shipping_EAC_EOS.exe",
         "-epicapp=Fortnite"],
        b"WINEPREFIX=/home/user/Games/Heroic/Prefixes/Fortnite\0")
    assert "fortniteclient-win64-shipping_eac_eos.exe" in names
    assert wine is True
    rule = GameRule("fortnite", "Fortnite",
                    executables=["FortniteClient-Win64-Shipping.exe",
                                 "FortniteClient-Win64-Shipping_EAC_EOS.exe"])
    process = RunningProcess(pid=42, comm="FortniteClient-",
                             exe_names=frozenset(names), native_wine=wine)
    result = detect_game([rule], [process], None)
    assert result.background_rule is rule


def test_detection_prefers_focused_rule_over_background_rule():
    rpg = GameRule("rpg", "RPG", executables=["rpg.exe"])
    shooter = GameRule("fps", "Shooter", executables=["fps.exe"])
    processes = [
        RunningProcess(pid=10, comm="rpg.exe", exe_names=frozenset({"rpg.exe"})),
        RunningProcess(pid=20, comm="fps.exe", exe_names=frozenset({"fps.exe"})),
    ]
    result = detect_game([rpg, shooter], processes, FocusedWindow(pid=20))
    assert result.focused_rule is shooter
    assert result.background_rule is rpg
    assert result.focused is True

    # No focus information: only the background fallback matches.
    result = detect_game([rpg, shooter], processes, None)
    assert result.focused_rule is None
    assert result.background_rule is rpg
    assert result.focused is False


def test_window_class_match_is_token_exact_not_substring():
    tfc = GameRule("team-fortress-classic", "Team Fortress Classic",
                   wm_classes=["steam_app_20"])
    re4 = GameRule("resident-evil-4", "Resident Evil 4", executables=["re4.exe"],
                   steam_appids=["2050650"], wm_classes=["steam_app_2050650"])
    re4_proc = RunningProcess(pid=30, comm="re4.exe", exe_names=frozenset({"re4.exe"}))
    focus = FocusedWindow(pid=30, wm_class="steam_app_2050650", title="Resident Evil 4")
    result = detect_game([tfc, re4], [re4_proc], focus)
    assert result.focused_rule is re4

    # Multi-token classes (xprop joins both WM_CLASS strings) and exact classes still match.
    assert detect_game([tfc], [], FocusedWindow(
        pid=1, wm_class="steam_app_20 steam_app_20", title="")).focused_rule is tfc
    wows = GameRule("world-of-warships", "World of Warships",
                    wm_classes=["steam_app_552990", "world of warships"])
    assert detect_game([wows], [], FocusedWindow(
        pid=1, wm_class="World of Warships", title="")).focused_rule is wows
    assert detect_game([wows], [], FocusedWindow(
        pid=1, wm_class="steam_app_552990", title="")).focused_rule is wows
    assert detect_game([wows], [], FocusedWindow(
        pid=1, wm_class="steam_app_5529900", title="")).focused_rule is None


def test_detection_matches_steam_appid_and_window_class():
    rule = GameRule("fortnite", "Fortnite", executables=["unrelated.exe"],
                    steam_appids=["1172470"], wm_classes=["steam_app_1172470"],
                    title_patterns=["^Fortnite"])
    processes = [RunningProcess(pid=7, comm="wine64-preloader",
                                exe_names=frozenset(),
                                steam_appids=frozenset({"1172470"}))]
    assert detect_game([rule], processes, None).background_rule is rule
    focus = FocusedWindow(pid=99, wm_class="steam_app_1172470", title="Fortnite")
    assert detect_game([rule], processes, focus).focused_rule is rule
