import pytest
from audiolab.services.game_profiles import list_game_types, make_game_profile, recommend_for_executable, recommend_for_game_name


def test_game_types_include_new_categories():
    keys = [k for k, _ in list_game_types()]
    assert "immersive_fps" in keys
    assert "horror" in keys
    assert "racing_sim" in keys
    assert "survival_crafting" in keys
    assert "action_platformer" in keys
    assert "fighting" in keys
    assert "rhythm" in keys
    assert "strategy_sim" in keys
    assert "mmo_coop" in keys
    assert "party_social" in keys
    assert "narrative_puzzle" in keys


def test_recommendations_for_requested_games():
    assert recommend_for_game_name("Fortnite").goal == "competitive"
    assert recommend_for_game_name("World of Warships").goal == "cinematic"
    assert recommend_for_game_name("Metro Exodus").goal == "immersive_fps"
    assert recommend_for_executable("FortniteClient-Win64-Shipping.exe").key == "fortnite"
    assert recommend_for_executable("FortniteClient-Win64-Shipping_EAC_EOS.exe").key == "fortnite"


def test_game_profile_note_mentions_game_recommendation():
    profile = make_game_profile("headset", "Fortnite", "competitive", "FortniteClient-Win64-Shipping.exe")
    assert "Fortnite" in profile.notes
    assert "established starter" in profile.notes.lower()
    assert "not generated from live game audio" in profile.notes.lower()
