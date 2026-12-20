"""Genre lookup (Spotify artist names + iTunes genres). No network: HTTP is faked."""

import base64
import io
import json
import stat
import urllib.error

import pytest

from audiolab.services import spotify_genres as genres
from audiolab.services.spotify_mpris import SpotifyPlayback


@pytest.fixture(autouse=True)
def _clean_genre_state(monkeypatch):
    genres.clear_token_cache()
    yield
    genres.clear_token_cache()


def _write_credentials(client_id="cid", client_secret="super-secret-value"):
    path = genres.credentials_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"client_id": client_id, "client_secret": client_secret}), encoding="utf-8")
    return path


def _fake_lookup(monkeypatch, tracks=None, itunes=None):
    """Fake the two HTTP indirection points; return the list of calls made."""
    calls = []
    tracks = tracks or {}
    itunes = itunes if itunes is not None else (lambda term: [])

    def fake_track(track_id, credentials, token, timeout):
        calls.append(("spotify-track", track_id, token))
        reply = tracks[track_id]
        if isinstance(reply, Exception):
            raise reply
        return reply

    def fake_itunes(term, timeout):
        calls.append(("itunes", term))
        reply = itunes(term) if callable(itunes) else itunes
        if isinstance(reply, Exception):
            raise reply
        return reply

    monkeypatch.setattr(genres, "_spotify_track", fake_track)
    monkeypatch.setattr(genres, "_itunes_search", fake_itunes)
    return calls


# --------------------------------------------------------------------------- credentials

def test_credentials_missing_returns_none_and_not_configured():
    assert genres.load_credentials() is None
    assert genres.web_api_configured() is False
    assert genres.credentials_path().name == "spotify_web_api.json"
    assert genres.credentials_path().parent.name == "AudioLab"


def test_credentials_load_and_repr_hides_secret():
    _write_credentials()
    credentials = genres.load_credentials()
    assert credentials.client_id == "cid"
    assert credentials.client_secret == "super-secret-value"
    assert genres.web_api_configured() is True
    assert "super-secret-value" not in repr(credentials)


@pytest.mark.parametrize("content, match", [
    ("not json", "Could not read spotify_web_api.json"),
    ("[]", "JSON object"),
    ('{"client_id": "only"}', "needs both client_id and client_secret"),
    ('{"client_id": "a", "client_secret": "  "}', "needs both client_id and client_secret"),
])
def test_bad_credentials_file_reports_readable_error(content, match):
    path = genres.credentials_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    with pytest.raises(genres.GenreLookupError, match=match):
        genres.load_credentials()
    assert genres.web_api_configured() is False


# --------------------------------------------------------------------------- Spotify artist names

def test_spotify_track_artists_requires_credentials():
    with pytest.raises(genres.SpotifyNotConfigured, match="not set up"):
        genres.spotify_track_artists("track-1")
    assert genres.spotify_track_artists("") == []


def test_spotify_track_artists_fetches_caches_and_reuses(monkeypatch):
    _write_credentials()
    monkeypatch.setattr(genres, "get_access_token", lambda credentials, timeout=6.0: "tok-1")
    calls = _fake_lookup(monkeypatch, tracks={
        "track-1": {"artists": [{"name": "The Weeknd"}, {"name": "Daft Punk"}, {"name": "Fourth"}, {"name": ""}, {"no": "name"}]},
    })

    assert genres.spotify_track_artists("track-1", timeout=3.0) == ["The Weeknd", "Daft Punk", "Fourth"]
    assert calls == [("spotify-track", "track-1", "tok-1")]
    cache_file = genres.cache_path()
    assert cache_file.exists() and cache_file.name == "genre_cache.json"
    assert stat.S_IMODE(cache_file.stat().st_mode) == 0o600
    cache = json.loads(cache_file.read_text(encoding="utf-8"))
    assert cache["tracks"]["track-1"]["artists"] == ["The Weeknd", "Daft Punk", "Fourth"]
    assert cache["tracks"]["track-1"]["source"] == "spotify"

    calls.clear()
    assert genres.spotify_track_artists("track-1") == ["The Weeknd", "Daft Punk", "Fourth"]
    assert calls == []  # cached


def test_spotify_track_artists_ignores_stale_cache_and_old_cache_format(monkeypatch):
    _write_credentials()
    monkeypatch.setattr(genres, "get_access_token", lambda credentials, timeout=6.0: "tok-1")
    cache = {
        "tracks": {
            "old": {"artists": ["artist-id-not-a-name"], "fetched_at": 9e12},  # pre-genre-cache format
            "stale": {"artists": ["Old Name"], "source": "spotify", "fetched_at": 0},
        },
        "artists": {},
    }
    genres.cache_path().parent.mkdir(parents=True, exist_ok=True)
    genres.cache_path().write_text(json.dumps(cache), encoding="utf-8")
    calls = _fake_lookup(monkeypatch, tracks={
        "old": {"artists": [{"name": "New Name"}]},
        "stale": {"artists": [{"name": "Fresh Name"}]},
    })

    assert genres.spotify_track_artists("old") == ["New Name"]
    assert genres.spotify_track_artists("stale") == ["Fresh Name"]
    assert [c[1] for c in calls] == ["old", "stale"]


def test_spotify_track_artists_without_cache_does_not_write(monkeypatch):
    _write_credentials()
    monkeypatch.setattr(genres, "get_access_token", lambda credentials, timeout=6.0: "tok-1")
    _fake_lookup(monkeypatch, tracks={"t": {"artists": [{"name": "A"}]}})

    assert genres.spotify_track_artists("t", use_cache=False) == ["A"]
    assert not genres.cache_path().exists()


# --------------------------------------------------------------------------- iTunes genres

def _song(artist, title, genre):
    return {"artistName": artist, "trackName": title, "primaryGenreName": genre}


def test_pick_itunes_genres_prefers_artist_and_title_matches():
    results = [
        _song("The Weeknd & ROSALÍA", "Blinding Lights (Remix)", "R&B/Soul"),
        _song("Some Cover Band", "Blinding Lights", "Rock"),
        _song("The Weeknd", "Blinding Lights", "R&B/Soul"),
        _song("The Weeknd", "Blinding Lights", "Pop"),
        _song("The Weeknd", "Blinding Lights", "R&B/Soul"),
    ]
    picked = genres._pick_itunes_genres(results, "The Weeknd", "Blinding Lights")
    assert picked == ["R&B/Soul", "Pop"]
    # No artist match at all: never guess a genre from an unrelated result.
    assert genres._pick_itunes_genres([_song("Some Cover Band", "Blinding Lights", "Rock")],
                                      "The Weeknd", "Blinding Lights") == []
    # Artist match with a different title is still accepted (live/remix titles vary).
    assert genres._pick_itunes_genres([_song("Queen", "Bohemian Rhapsody - Remastered 2011", "Rock")],
                                      "Queen", "Bohemian Rhapsody") == ["Rock"]
    # Partial artist names match both ways ("Queen" vs "Queen & David Bowie").
    assert genres._pick_itunes_genres([_song("Queen & David Bowie", "Under Pressure", "Rock")],
                                      "Queen", "Under Pressure") == ["Rock"]
    assert genres._pick_itunes_genres([], "Queen", "X") == []


def test_lookup_artist_genres_queries_itunes_caches_and_reuses(monkeypatch):
    calls = _fake_lookup(monkeypatch, itunes=[
        _song("Queen", "Bohemian Rhapsody", "Rock"),
        _song("Queen", "Bohemian Rhapsody (2011 Mix)", "Rock"),
    ])

    assert genres.lookup_artist_genres("  Queen ", "Bohemian Rhapsody") == ["rock"]
    assert calls == [("itunes", "Queen Bohemian Rhapsody")]
    entry = genres.load_cache()["artists"]["queen"]
    assert entry["genres"] == ["rock"] and entry["source"] == "itunes" and entry["fetched_at"] > 0
    assert stat.S_IMODE(genres.cache_path().stat().st_mode) == 0o600

    # A different song by a cached artist needs no request.
    calls.clear()
    assert genres.lookup_artist_genres("queen", "Don't Stop Me Now") == ["rock"]
    assert calls == []


def test_lookup_artist_genres_retries_without_title_when_nothing_matched(monkeypatch):
    calls = _fake_lookup(monkeypatch, itunes=lambda term: (
        [] if " " in term and term != "Queen" and "Bohemian" in term
        else [_song("Queen", "Some Other Title", "Rock")]))

    assert genres.lookup_artist_genres("Queen", "Bohemian Rhapsody") == ["rock"]
    assert calls == [("itunes", "Queen Bohemian Rhapsody"), ("itunes", "Queen")]


def test_lookup_artist_genres_caches_empty_results_and_skips_blank_names(monkeypatch):
    calls = _fake_lookup(monkeypatch, itunes=[])
    assert genres.lookup_artist_genres("Nobody", "Nothing") == []
    # Tried with the title, then with the artist alone, then cached the empty result.
    assert calls == [("itunes", "Nobody Nothing"), ("itunes", "Nobody")]
    calls.clear()
    assert genres.lookup_artist_genres("Nobody", "Nothing") == []  # cached empty result
    assert calls == []
    assert genres.lookup_artist_genres("", "Title") == []
    assert genres.lookup_artist_genres("   ", "") == []


def test_lookup_artist_genres_ignores_stale_and_foreign_cache_entries(monkeypatch):
    cache = {
        "tracks": {},
        "artists": {
            "queen": {"genres": ["old"], "source": "itunes", "fetched_at": 0},
            "ac dc": {"genres": ["old"], "fetched_at": 9e12},  # no source: pre-iTunes cache
        },
    }
    genres.cache_path().parent.mkdir(parents=True, exist_ok=True)
    genres.cache_path().write_text(json.dumps(cache), encoding="utf-8")
    calls = _fake_lookup(monkeypatch, itunes=lambda term: [_song("Queen", "X", "Rock")] if term.startswith("Queen") else [_song("AC/DC", "Y", "Hard Rock")])

    assert genres.lookup_artist_genres("Queen", "X") == ["rock"]
    assert genres.lookup_artist_genres("AC/DC", "Y") == ["hard rock"]
    assert [c[0] for c in calls] == ["itunes", "itunes"]


def test_lookup_artist_genres_without_cache_does_not_read_or_write(monkeypatch):
    _fake_lookup(monkeypatch, itunes=[_song("Queen", "X", "Rock")])
    assert genres.lookup_artist_genres("Queen", "X", use_cache=False) == ["rock"]
    assert not genres.cache_path().exists()


# --------------------------------------------------------------------------- lookup_genres (watcher entry)

def test_lookup_genres_uses_mpris_artists_without_spotify_credentials(monkeypatch):
    calls = _fake_lookup(monkeypatch, itunes=lambda term: [_song(term.split()[0], "x", "Rock")])
    playback = SpotifyPlayback("Playing", ("Queen", "David Bowie"), "Under Pressure", "track-1")

    assert genres.lookup_genres(playback) == ["rock"]
    # No Spotify track request without credentials, two artists queried (cached after first).
    assert [c[0] for c in calls] == ["itunes", "itunes"]
    assert calls[0][1].startswith("Queen Under Pressure")


def test_lookup_genres_with_spotify_credentials_prefers_track_artist_names(monkeypatch):
    _write_credentials()
    monkeypatch.setattr(genres, "get_access_token", lambda credentials, timeout=6.0: "tok-1")
    calls = _fake_lookup(
        monkeypatch,
        tracks={"track-1": {"artists": [{"name": "The Weeknd"}]}},
        itunes=lambda term: [_song("The Weeknd", "Blinding Lights", "R&B/Soul")])
    playback = SpotifyPlayback("Playing", ("Wknd",), "Blinding Lights", "track-1")

    assert genres.lookup_genres(playback) == ["r&b/soul"]
    assert calls[0] == ("spotify-track", "track-1", "tok-1")
    assert calls[1] == ("itunes", "The Weeknd Blinding Lights")


def test_lookup_genres_spotify_failure_falls_back_to_mpris_artists(monkeypatch):
    _write_credentials()
    monkeypatch.setattr(genres, "get_access_token", lambda credentials, timeout=6.0: "tok-1")
    calls = _fake_lookup(
        monkeypatch,
        tracks={"track-1": genres.GenreLookupError("Spotify returned HTTP 500: boom")},
        itunes=lambda term: [_song("The Weeknd", "Blinding Lights", "R&B/Soul")])
    playback = SpotifyPlayback("Playing", ("The Weeknd",), "Blinding Lights", "track-1")

    assert genres.lookup_genres(playback) == ["r&b/soul"]
    assert calls[0][0] == "spotify-track" and calls[1] == ("itunes", "The Weeknd Blinding Lights")


def test_lookup_genres_track_id_without_artist_uses_spotify_lookup(monkeypatch):
    _write_credentials()
    monkeypatch.setattr(genres, "get_access_token", lambda credentials, timeout=6.0: "tok-1")
    calls = _fake_lookup(
        monkeypatch,
        tracks={"track-9": {"artists": [{"name": "Daft Punk"}]}},
        itunes=lambda term: [_song("Daft Punk", "Get Lucky", "Electronic")])
    playback = SpotifyPlayback("Playing", (), "", "track-9")

    assert genres.lookup_genres(playback) == ["electronic"]
    assert [c[0] for c in calls] == ["spotify-track", "itunes"]


def test_lookup_genres_raises_when_itunes_fails(monkeypatch):
    _fake_lookup(monkeypatch, itunes=genres.GenreLookupError("iTunes Search rate limit reached - try again shortly."))
    playback = SpotifyPlayback("Playing", ("Somebody",), "Song", "track-1")
    with pytest.raises(genres.GenreLookupError, match="rate limit"):
        genres.lookup_genres(playback)


def test_lookup_genres_skips_non_playing_and_empty_metadata(monkeypatch):
    calls = _fake_lookup(monkeypatch, itunes=[])
    assert genres.lookup_genres(None) == []
    assert genres.lookup_genres(SpotifyPlayback("Paused", ("A",), "T", "id1")) == []
    assert genres.lookup_genres(SpotifyPlayback("Playing", (), "", "")) == []
    assert calls == []
    assert genres.lookup_spotify_genres is not None and genres.lookup_spotify_genres(SpotifyPlayback("Paused")) == []


# --------------------------------------------------------------------------- HTTP / token

def _http_error(url, code, payload):
    return urllib.error.HTTPError(url, code, "error", {}, io.BytesIO(json.dumps(payload).encode()))


@pytest.mark.parametrize("code, payload, match", [
    (400, {"error": "invalid_client", "error_description": "Invalid client"}, "rejected the request/credentials"),
    (401, {"error": {"status": 401, "message": "Invalid access token"}}, "rejected the request/credentials"),
    (429, {"error": {"status": 429, "message": "Too many requests"}}, "rate limit"),
    (500, {"error": {"status": 500, "message": "Server error"}}, "HTTP 500: Server error"),
])
def test_http_errors_become_readable_lookup_errors(monkeypatch, code, payload, match):
    monkeypatch.setattr(genres.urllib.request, "urlopen",
                        lambda request, timeout=None: (_ for _ in ()).throw(_http_error(genres.TOKEN_URL, code, payload)))
    request = genres.urllib.request.Request(genres.TOKEN_URL)
    with pytest.raises(genres.GenreLookupError, match=match) as caught:
        genres._http_json(request, 2.0, service="Spotify")
    assert "super-secret" not in str(caught.value)


def test_itunes_http_errors_are_generic_and_never_mention_credentials(monkeypatch):
    monkeypatch.setattr(genres.urllib.request, "urlopen",
                        lambda request, timeout=None: (_ for _ in ()).throw(
                            _http_error(genres.ITUNES_SEARCH_URL, 403, {})))
    request = genres.urllib.request.Request(genres.ITUNES_SEARCH_URL)
    with pytest.raises(genres.GenreLookupError, match="iTunes Search returned HTTP 403"):
        genres._http_json(request, 2.0, service="iTunes Search")


def test_network_error_becomes_readable_lookup_error(monkeypatch):
    monkeypatch.setattr(genres.urllib.request, "urlopen",
                        lambda request, timeout=None: (_ for _ in ()).throw(
                            urllib.error.URLError("Name or service not known")))
    request = genres.urllib.request.Request(genres.TOKEN_URL)
    with pytest.raises(genres.GenreLookupError, match="Could not reach Spotify"):
        genres._http_json(request, 2.0, service="Spotify")


def test_token_request_uses_client_credentials_basic_auth_and_is_cached(monkeypatch):
    credentials = genres.SpotifyCredentials("my-id", "my-secret")
    requests = []

    def fake_http_json(request, timeout, *, service):
        requests.append((request, service))
        return {"access_token": "tok-abc", "expires_in": 3600, "token_type": "Bearer"}

    monkeypatch.setattr(genres, "_http_json", fake_http_json)

    assert genres.get_access_token(credentials, 4.0) == "tok-abc"
    assert genres.get_access_token(credentials, 4.0) == "tok-abc"
    assert len(requests) == 1
    request, service = requests[0]
    assert service == "Spotify"
    assert request.full_url == genres.TOKEN_URL
    assert request.get_method() == "POST"
    assert request.data == b"grant_type=client_credentials"
    expected = base64.b64encode(b"my-id:my-secret").decode("ascii")
    assert request.get_header("Authorization") == f"Basic {expected}"
    assert request.get_header("Content-type") == "application/x-www-form-urlencoded"


def test_token_is_refreshed_near_expiry(monkeypatch):
    credentials = genres.SpotifyCredentials("id", "secret")
    responses = iter([{"access_token": "first", "expires_in": 3600}, {"access_token": "second", "expires_in": 3600}])
    monkeypatch.setattr(genres, "_http_json", lambda request, timeout, *, service: next(responses))

    assert genres.get_access_token(credentials) == "first"
    real_time = genres.time.time
    monkeypatch.setattr(genres.time, "time", lambda: real_time() + 3600)
    assert genres.get_access_token(credentials) == "second"


def test_token_response_without_access_token_is_an_error(monkeypatch):
    monkeypatch.setattr(genres, "_http_json", lambda request, timeout, *, service: {})
    with pytest.raises(genres.GenreLookupError, match="did not include an access token"):
        genres.get_access_token(genres.SpotifyCredentials("id", "secret"))


# --------------------------------------------------------------------------- CLI

def test_track_id_from_argument_accepts_ids_uris_and_links():
    assert genres._track_id_from_argument("0VjIjW4GlUZAMYd2vXMi3b") == "0VjIjW4GlUZAMYd2vXMi3b"
    assert genres._track_id_from_argument("spotify:track:abc") == "abc"
    assert genres._track_id_from_argument("https://open.spotify.com/track/abc?si=xyz") == "abc"
    assert genres._track_id_from_argument("https://open.spotify.com/intl-en/track/abc") == "abc"


def test_main_reports_missing_setup_for_a_track_link(monkeypatch, capsys):
    monkeypatch.setattr(genres, "lookup_genres", lambda *a, **k: pytest.fail("must not look up"))
    assert genres.main(["https://open.spotify.com/track/abc"]) == 2
    out = capsys.readouterr().out
    assert "Spotify Web API is not set up" in out and "MPRIS" in out


def test_main_prints_genres_for_a_given_track(monkeypatch, capsys):
    _write_credentials()
    monkeypatch.setattr(genres, "spotify_track_artists", lambda track_id, **k: ["Queen"])
    seen = []
    monkeypatch.setattr(genres, "lookup_genres", lambda playback, **k: seen.append(playback) or ["rock", "pop"])
    assert genres.main(["https://open.spotify.com/track/track-9?si=1"]) == 0
    assert seen[0].track_id == "track-9" and seen[0].artists == ("Queen",) and seen[0].playing is True
    out = capsys.readouterr().out
    assert "Genres: rock, pop" in out
    assert "super-secret-value" not in out


def test_main_uses_the_playing_track_when_no_argument(monkeypatch, capsys):
    from audiolab.services import spotify_mpris
    monkeypatch.setattr(spotify_mpris, "get_spotify_playback",
                        lambda: SpotifyPlayback("Playing", ("Band",), "Song", "track-live"))
    seen = []
    monkeypatch.setattr(genres, "lookup_genres", lambda playback, **k: seen.append(playback) or [])
    assert genres.main([]) == 0
    assert seen[0].track_id == "track-live"
    out = capsys.readouterr().out
    assert "Playing: Song - Band" in out
    assert "(no genre found for this artist/track)" in out


def test_main_reports_lookup_errors_and_stops_when_paused(monkeypatch, capsys):
    from audiolab.services import spotify_mpris

    def fail(playback, **k):
        raise genres.GenreLookupError("iTunes Search rate limit reached - try again shortly.")

    monkeypatch.setattr(genres, "lookup_genres", fail)
    monkeypatch.setattr(spotify_mpris, "get_spotify_playback", lambda: SpotifyPlayback("Playing", ("A",), "B", "t"))
    assert genres.main([]) == 1
    assert "Genre lookup failed: iTunes Search rate limit reached" in capsys.readouterr().out

    monkeypatch.setattr(spotify_mpris, "get_spotify_playback", lambda: SpotifyPlayback("Paused"))
    assert genres.main([]) == 1
    assert "Spotify is not playing" in capsys.readouterr().out
