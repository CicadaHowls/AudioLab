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
        status="Playing", artists=("The Weeknd", "Daft Punk"), title="Blinding Lights", track_id="abc")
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


def test_parse_track_id_supports_spotify_formats():
    def meta(**data):
        return {"type": "a{sv}", "data": data}

    assert spotify.parse_track_id(meta(**{"mpris:trackid": {"type": "s", "data": "/com/spotify/track/0VjIjW4GlUZAMYd2vXMi3b"}})) == "0VjIjW4GlUZAMYd2vXMi3b"
    assert spotify.parse_track_id(meta(**{"xesam:url": {"type": "s", "data": "https://open.spotify.com/track/abc123XYZ?si=foo"}})) == "abc123XYZ"
    assert spotify.parse_track_id(meta(**{"mpris:trackid": {"type": "s", "data": "spotify:track:xyz"}})) == "xyz"
    assert spotify.parse_track_id(meta(**{"mpris:trackid": {"type": "s", "data": "/com/spotify/track/../bad path"}})) == ""
    assert spotify.parse_track_id(meta(**{"xesam:title": {"type": "s", "data": "No id"}})) == ""
    assert spotify.parse_track_id(None) == ""


def test_matches_genre_whole_word_and_normalized():
    profile = EqualizerProfile("Rap", "arctis_nova_7", [0.0] * 10, spotify_genres=["rap"])
    assert spotify.matched_genre_for_profile(profile, ["pop rap"]) == "rap"
    # "rap" must not match "trap" (word boundaries, not substrings).
    assert spotify.matched_genre_for_profile(profile, ["trap", "edm trap"]) is None

    rock = EqualizerProfile("Rock", "arctis_nova_7", [0.0] * 10, spotify_genres=["Rock"])
    assert spotify.matched_genre_for_profile(rock, ["hard rock", "classic rock"]) == "rock"
    assert spotify.matched_genre_for_profile(rock, ["rock and roll"]) == "rock"

    hiphop = EqualizerProfile("HipHop", "arctis_nova_7", [0.0] * 10, spotify_genres=["hip hop"])
    assert spotify.matched_genre_for_profile(hiphop, ["Hip-Hop", "hip-hop"]) == "hip hop"

    rb = EqualizerProfile("RnB", "arctis_nova_7", [0.0] * 10, spotify_genres=["r&b"])
    assert spotify.matched_genre_for_profile(rb, ["R&B", "r&b"]) == "r&b"

    assert spotify.matched_genre_for_profile(rock, []) is None
    assert spotify.matched_genre_for_profile(EqualizerProfile("Plain", "arctis_nova_7", [0.0] * 10), ["rock"]) is None


def test_select_spotify_profile_priority_artist_then_genre_then_plain_tag():
    base = EqualizerProfile("Listening", "arctis_nova_7", [0.0] * 10)
    plain = EqualizerProfile("Spotify Pop", "arctis_nova_7", [1.0] * 10, spotify_profile=True)
    genre = EqualizerProfile("Spotify Rock", "arctis_nova_7", [2.0] * 10, spotify_genres=["rock"])
    artist = EqualizerProfile("Spotify Queen", "arctis_nova_7", [3.0] * 10, spotify_artists=["Queen"])
    profiles = [base, plain, genre, artist]
    playing = spotify.SpotifyPlayback("Playing", ("Somebody Else",), "Track", "track1")
    queen = spotify.SpotifyPlayback("Playing", ("Queen",), "Bohemian Rhapsody", "track2")

    # No genres: plain tag.
    assert spotify.select_spotify_profile(profiles, playing, "arctis_nova_7") is plain
    # Genre match beats plain tag...
    assert spotify.select_spotify_profile(profiles, playing, "arctis_nova_7", genres=["hard rock"]) is genre
    # ...but an artist mapping still beats a genre match.
    assert spotify.select_spotify_profile(profiles, queen, "arctis_nova_7", genres=["hard rock"]) is artist
    # Paused/stopped never matches, even with genres.
    assert spotify.select_spotify_profile(profiles, spotify.SpotifyPlayback("Paused", ("Queen",), "X"), "arctis_nova_7", genres=["rock"]) is None
    # Genre mapping respects the device.
    assert spotify.select_spotify_profile([base, genre], playing, "momentum_5", genres=["rock"]) is None


def test_profile_spotify_genres_round_trip_and_normalization():
    profile = EqualizerProfile("Rock", "arctis_nova_7", spotify_genres=["Rock", "Metal"])
    again = EqualizerProfile.from_dict(profile.to_dict())
    assert again.spotify_genres == ["rock", "metal"]
    assert EqualizerProfile.from_dict({"name": "x", "device_id": "y"}).spotify_genres == []
    assert EqualizerProfile.from_dict({"name": "x", "device_id": "y", "spotify_genres": "Jazz, Blues"}).spotify_genres == ["jazz", "blues"]


def test_split_terms_handles_genres_and_artists():
    assert spotify.split_terms(" Rock ,  Alternative Rock;rock ") == ["Rock", "Alternative Rock", "rock"]
    assert spotify.split_artists(" Queen, AC/DC ") == ["Queen", "AC/DC"]
    assert spotify.split_terms("") == []
