from audiolab.models.profile import EqualizerProfile
from audiolab.services.game_rules import (
    GameRule, GameRuleStore, migrate_legacy_game_profiles, resolve_game_profile,
)


def test_rule_store_round_trip(tmp_path):
    store = GameRuleStore(tmp_path / "game_rules.json")
    rule = GameRule(
        "fortnite", "Fortnite", goal="competitive",
        executables=[r"C:\Games\FortniteClient-Win64-Shipping.exe"],
        steam_appids=["1172470"],
        wm_classes=["steam_app_1172470"],
        title_patterns=["^Fortnite"],
        offsets_db=[1.0] * 10, preamp_trim_db=-2.0,
        device_curves={"arctis_nova_7": {"gains": [2.0] * 10, "preamp_db": -1.5}},
    )
    store.save([rule])
    loaded = store.load()
    assert len(loaded) == 1
    assert loaded[0].id == "fortnite"
    assert loaded[0].executables == ["fortniteclient-win64-shipping.exe"]
    assert loaded[0].steam_appids == ["1172470"]
    assert loaded[0].device_curves["arctis_nova_7"]["gains"] == [2.0] * 10


def test_saved_headset_curve_wins_over_generic_offsets():
    rule = GameRule("fortnite", "Fortnite", offsets_db=[1.0] * 10, preamp_trim_db=-3.0,
                    device_curves={"arctis_nova_7": {"gains": [2.0] * 10, "preamp_db": -1.5}})
    base = EqualizerProfile("Personal", "arctis_nova_7", [0.5] * 10, preamp_db=-1.0)
    result = resolve_game_profile(rule, base)
    assert result.name == "Fortnite"
    assert result.source == "game_auto"
    assert result.graphic_gains == [2.0] * 10
    assert result.preamp_db == -1.5
    assert "tuned game curve" in result.notes


def test_rule_layers_offsets_on_base_when_headset_has_no_curve():
    rule = GameRule("fortnite", "Fortnite", offsets_db=[1.0] * 10, preamp_trim_db=-2.0)
    base = EqualizerProfile("Personal", "momentum_5", [0.5] * 10, preamp_db=-1.0)
    result = resolve_game_profile(rule, base)
    assert result.graphic_gains == [1.5] * 10
    assert result.preamp_db == -3.0
    assert "Layered on Personal" in result.notes

    # Clamping keeps layered bands inside the editable +/-12 dB range.
    loud = GameRule("loud", "Loud", offsets_db=[12.0] * 10, preamp_trim_db=0.0)
    result = resolve_game_profile(loud, EqualizerProfile("P", "momentum_5", [6.0] * 10))
    assert result.graphic_gains == [12.0] * 10


def test_migration_groups_per_device_game_profiles_into_one_rule():
    arctis_game = EqualizerProfile(
        "My RPG - Open-world RPG / story immersion", "arctis_nova_7", [1.0] * 10,
        preamp_db=-1.5, source="game_template", game_executable="game.exe")
    momentum_game = EqualizerProfile(
        "My RPG - Open-world RPG / story immersion", "momentum_5", [2.0] * 10,
        preamp_db=-2.0, source="game_template", game_executable="game.exe")
    personal = EqualizerProfile("Personal", "arctis_nova_7", [0.0] * 10)
    spotify = EqualizerProfile("Spotify - Pop", "arctis_nova_7", [0.0] * 10,
                               spotify_profile=True)

    rules, remaining, migrated = migrate_legacy_game_profiles(
        [personal, arctis_game, momentum_game, spotify], [])

    assert migrated is True
    assert len(rules) == 1
    rule = rules[0]
    assert rule.name == "My RPG"
    assert "game.exe" in rule.executables
    assert rule.device_curves["arctis_nova_7"] == {"gains": [1.0] * 10, "preamp_db": -1.5}
    assert rule.device_curves["momentum_5"] == {"gains": [2.0] * 10, "preamp_db": -2.0}
    assert [p.name for p in remaining] == ["Personal", "Spotify - Pop"]

    # Second run is a no-op.
    rules_again, remaining_again, migrated_again = migrate_legacy_game_profiles(remaining, rules)
    assert migrated_again is False
    assert rules_again == rules and remaining_again == remaining
