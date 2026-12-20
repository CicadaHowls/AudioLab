"""Spotify MPRIS reader and profile selection (no D-Bus needed)."""

import json
import subprocess

import pytest

from audiolab.models.profile import EqualizerProfile
from audiolab.services import spotify_mpris as spotify


PLAYING = json.dumps({"type": "s", "data": "Playing"})
PAUSED = json.dumps({"type": "s", "data": "Paused"})
METADATA = json.dumps({
    "type": "a{sv}",
    "data": {
        "mpris:trackid": {"type": "s", "data": "/com/spotify/track/abc"},
        "xesam:album": {"type": "s", "data": "After Hours"},
        "xesam:artist": {"type": "as", "data": ["The Weeknd", "Daft Punk"]},
        "xesam:title": {"type": "s", "data": "Blinding Lights"},
    },
})


def _fake_busctl(monkeypatch, responses):
    calls = []
    monkeypatch.setattr(spotify.shutil, "which", lambda name: "/usr/bin/busctl")

    def fake_run(command, **kwargs):
        calls.append(tuple(command))
        prop = command[-1]
        reply = responses[prop]
        if isinstance(reply, Exception):
            raise reply
        stdout, returncode, stderr = reply
        return subprocess.CompletedProcess(command, returncode, stdout, stderr)

    monkeypatch.setattr(spotify.subprocess, "run", fake_run)
    return calls


def test_parse_playback_status_and_metadata():
    assert spotify.parse_playback_status(json.loads(PLAYING)) == "Playing"
    assert spotify.parse_playback_status({"type": "s", "data": "paused"}) == "Paused"
    assert spotify.parse_playback_status(None) == "Stopped"
    artists, title = spotify.parse_metadata(json.loads(METADATA))
    assert artists == ("The Weeknd", "Daft Punk")
    assert title == "Blinding Lights"
    assert spotify.parse_metadata(None) == ((), "")


def test_get_spotify_playback_while_playing_reads_metadata(monkeypatch):
    calls = _fake_busctl(monkeypatch, {
        "PlaybackStatus": (PLAYING, 0, ""),
        "Metadata": (METADATA, 0, ""),
    })

    playback = spotify.get_spotify_playback()

    assert playback == spotify.SpotifyPlayback(
        status="Playing", artists=("The Weeknd", "Daft Punk"), title="Blinding Lights")
    assert playback.playing is True
    assert playback.artist == "The Weeknd, Daft Punk"
    assert [call[-1] for call in calls] == ["PlaybackStatus", "Metadata"]
    assert calls[0][:3] == ("/usr/bin/busctl", "--user", "--json=short")
    assert spotify.SPOTIFY_BUS_NAME in calls[0]


def test_get_spotify_playback_while_paused_skips_metadata(monkeypatch):
    calls = _fake_busctl(monkeypatch, {"PlaybackStatus": (PAUSED, 0, "")})

    playback = spotify.get_spotify_playback()

    assert playback == spotify.SpotifyPlayback(status="Paused")
    assert playback.playing is False
    assert [call[-1] for call in calls] == ["PlaybackStatus"]


def test_get_spotify_playback_returns_none_when_spotify_is_not_running(monkeypatch):
    _fake_busctl(monkeypatch, {
        "PlaybackStatus": ("", 1, "Failed to get property PlaybackStatus on interface "
                                   "org.mpris.MediaPlayer2.Player: The name is not activatable"),
    })

    assert spotify.get_spotify_playback() is None


def test_get_spotify_playback_raises_on_other_busctl_errors(monkeypatch):
    _fake_busctl(monkeypatch, {"PlaybackStatus": ("", 1, "Failed to connect to bus: No medium found")})

    with pytest.raises(spotify.SpotifyMprisError, match="Failed to connect"):
        spotify.get_spotify_playback()


def test_get_spotify_playback_raises_when_busctl_is_missing(monkeypatch):
    monkeypatch.setattr(spotify.shutil, "which", lambda name: None)

    with pytest.raises(spotify.SpotifyMprisError, match="busctl is not installed"):
        spotify.get_spotify_playback()


def test_get_spotify_playback_still_reports_playing_if_metadata_fails(monkeypatch):
    _fake_busctl(monkeypatch, {
        "PlaybackStatus": (PLAYING, 0, ""),
        "Metadata": ("", 1, "Metadata is not available"),
    })

    playback = spotify.get_spotify_playback()

    assert playback == spotify.SpotifyPlayback(status="Playing")


def _profiles():
    base = EqualizerProfile("Listening", "arctis_nova_7", [0.0] * 10)
    tagged = EqualizerProfile("Spotify Chill", "arctis_nova_7", [1.0] * 10, spotify_profile=True)
    mapped = EqualizerProfile("Daft Punk", "arctis_nova_7", [-1.0] * 10, spotify_artists=["daft punk"])
    other_device = EqualizerProfile("Other headset", "momentum_5", [2.0] * 10, spotify_artists=["Daft Punk"])
    return base, tagged, mapped, other_device


def test_select_spotify_profile_prefers_artist_mapping_over_plain_tag():
    base, tagged, mapped, other = _profiles()
    playback = spotify.SpotifyPlayback("Playing", ("Daft Punk", "The Weeknd"), "One More Time")

    selected = spotify.select_spotify_profile([base, tagged, mapped, other], playback, "arctis_nova_7")

    assert selected is mapped


def test_select_spotify_profile_falls_back_to_plain_spotify_tag():
    base, tagged, mapped, other = _profiles()
    playback = spotify.SpotifyPlayback("Playing", ("Somebody Else",), "Track")

    assert spotify.select_spotify_profile([base, tagged, mapped, other], playback, "arctis_nova_7") is tagged


def test_select_spotify_profile_matches_artist_case_and_spacing():
    base, tagged, mapped, other = _profiles()
    mapped.spotify_artists = ["  THE  weeknd "]
    playback = spotify.SpotifyPlayback("Playing", ("The Weeknd",), "Blinding Lights")

    assert spotify.select_spotify_profile([base, tagged, mapped], playback, "arctis_nova_7") is mapped


def test_select_spotify_profile_returns_none_unless_playing():
    base, tagged, mapped, other = _profiles()
    artist = spotify.SpotifyPlayback("Paused", ("Daft Punk",), "One More Time")

    assert spotify.select_spotify_profile([base, tagged, mapped], artist, "arctis_nova_7") is None
    assert spotify.select_spotify_profile([base, tagged, mapped], None, "arctis_nova_7") is None


def test_select_spotify_profile_ignores_profiles_for_other_devices():
    base, tagged, mapped, other = _profiles()
    playback = spotify.SpotifyPlayback("Playing", ("Daft Punk",), "One More Time")

    assert spotify.select_spotify_profile([base, mapped, other], playback, "momentum_5") is other
    assert spotify.select_spotify_profile([base, other], playback, "arctis_nova_7") is None


def test_split_artists_cleans_and_deduplicates():
    assert spotify.split_artists(" The Weeknd,  Daft  Punk; the weeknd ,, ") == ["The Weeknd", "Daft Punk", "the weeknd"]
    assert spotify.split_artists("") == []


def test_profile_spotify_fields_round_trip_with_defaults():
    legacy = {"name": "Old", "device_id": "arctis_nova_7", "graphic_gains": [0.0] * 10}
    loaded = EqualizerProfile.from_dict(legacy)
    assert loaded.spotify_profile is False
    assert loaded.spotify_artists == []

    profile = EqualizerProfile("Spotify", "arctis_nova_7", spotify_profile=True,
                               spotify_artists=["The Weeknd", "Daft Punk"])
    again = EqualizerProfile.from_dict(profile.to_dict())
    assert again.spotify_profile is True
    assert again.spotify_artists == ["The Weeknd", "Daft Punk"]
    assert EqualizerProfile.from_dict({"name": "x", "device_id": "y", "spotify_artists": "A, B"}).spotify_artists == ["A", "B"]
