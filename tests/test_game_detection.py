from audiolab.models.profile import EqualizerProfile
from audiolab.services.game_detection import (
    find_running_game_profile, normalize_executable_name, normalize_process_names,
)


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
