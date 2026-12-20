"""Spotify Web API genre lookup (no network: HTTP and token calls are faked)."""

import base64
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


def _fake_api(monkeypatch, routes):
    calls = []
    monkeypatch.setattr(genres, "get_access_token", lambda credentials, timeout=6.0: "tok-1")

    def fake_request(credentials, token, path, timeout):
        calls.append((path, token, timeout))
        reply = routes[path]
        if isinstance(reply, Exception):
            raise reply
        return reply

    monkeypatch.setattr(genres, "_http_request", fake_request)
    return calls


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
    with pytest.raises(genres.SpotifyWebApiError, match=match):
        genres.load_credentials()
    assert genres.web_api_configured() is False


def test_lookup_requires_credentials():
    with pytest.raises(genres.SpotifyNotConfigured, match="not set up"):
        genres.lookup_track_genres("track-1")


def test_lookup_fetches_track_and_artists_and_caches(monkeypatch):
    _write_credentials()
    calls = _fake_api(monkeypatch, {
        "/tracks/track-1": {"artists": [{"id": "a1"}, {"id": "a2"}, {"name": "no id"}]},
        "/artists/a1": {"genres": ["Canadian Pop", "Dance Pop", "pop"]},
        "/artists/a2": {"genres": ["pop", "R&B"]},
    })

    result = genres.lookup_track_genres("track-1", timeout=3.0)

    assert result == ["canadian pop", "dance pop", "pop", "r&b"]
    assert [path for path, _, _ in calls] == ["/tracks/track-1", "/artists/a1", "/artists/a2"]
    assert all(token == "tok-1" and timeout == 3.0 for _, token, timeout in calls)
    cache_file = genres.cache_path()
    assert cache_file.exists()
    assert stat.S_IMODE(cache_file.stat().st_mode) == 0o600
    cache = json.loads(cache_file.read_text(encoding="utf-8"))
    assert cache["tracks"]["track-1"]["artists"] == ["a1", "a2"]
    assert cache["artists"]["a1"]["genres"] == ["canadian pop", "dance pop", "pop"]

    # Second lookup of the same track uses the cache only.
    calls.clear()
    assert genres.lookup_track_genres("track-1") == ["canadian pop", "dance pop", "pop", "r&b"]
    assert calls == []

    # A different track by an already-cached artist only fetches the new track.
    _fake_api(monkeypatch, {
        "/tracks/track-2": {"artists": [{"id": "a2"}]},
    })
    assert genres.lookup_track_genres("track-2") == ["pop", "r&b"]


def test_lookup_refreshes_stale_cache_entries(monkeypatch):
    _write_credentials()
    cache = {
        "tracks": {"t": {"artists": ["a1"], "fetched_at": 0}},
        "artists": {"a1": {"genres": ["old genre"], "fetched_at": 0}},
    }
    genres.cache_path().parent.mkdir(parents=True, exist_ok=True)
    genres.cache_path().write_text(json.dumps(cache), encoding="utf-8")
    calls = _fake_api(monkeypatch, {
        "/tracks/t": {"artists": [{"id": "a1"}]},
        "/artists/a1": {"genres": ["New Genre"]},
    })

    assert genres.lookup_track_genres("t") == ["new genre"]
    assert [path for path, _, _ in calls] == ["/tracks/t", "/artists/a1"]


def test_lookup_skips_artists_that_are_missing_on_spotify(monkeypatch):
    _write_credentials()
    _fake_api(monkeypatch, {
        "/tracks/t": {"artists": [{"id": "gone"}, {"id": "a2"}]},
        "/artists/gone": genres.SpotifyWebApiError("Not found on Spotify (404)."),
        "/artists/a2": {"genres": ["rock"]},
    })

    assert genres.lookup_track_genres("t") == ["rock"]


def test_lookup_propagates_api_errors_and_saves_nothing_broken(monkeypatch):
    _write_credentials()
    _fake_api(monkeypatch, {"/tracks/t": genres.SpotifyWebApiError("Spotify Web API rate limit reached - try again shortly.")})

    with pytest.raises(genres.SpotifyWebApiError, match="rate limit"):
        genres.lookup_track_genres("t")
    cache = genres.load_cache()
    assert "t" not in cache["tracks"]


def test_empty_track_id_returns_no_genres_without_credentials():
    assert genres.lookup_track_genres("") == []
    assert genres.lookup_track_genres("   ") == []


def test_lookup_without_cache_does_not_read_or_write_cache(monkeypatch):
    _write_credentials()
    _fake_api(monkeypatch, {
        "/tracks/t": {"artists": [{"id": "a1"}]},
        "/artists/a1": {"genres": ["jazz"]},
    })
    assert genres.lookup_track_genres("t", use_cache=False) == ["jazz"]
    assert not genres.cache_path().exists()


def _http_error(code, payload):
    import io
    error = urllib.error.HTTPError(genres.TOKEN_URL, code, "error", {}, io.BytesIO(json.dumps(payload).encode()))
    return error


@pytest.mark.parametrize("code, payload, match", [
    (400, {"error": "invalid_client", "error_description": "Invalid client"}, "rejected the credentials"),
    (401, {"error": {"status": 401, "message": "Invalid access token"}}, "rejected the credentials"),
    (429, {"error": {"status": 429, "message": "Too many requests"}}, "rate limit"),
    (500, {"error": {"status": 500, "message": "Server error"}}, "HTTP 500: Server error"),
])
def test_http_errors_become_readable_api_errors(monkeypatch, code, payload, match):
    monkeypatch.setattr(genres.urllib.request, "urlopen",
                        lambda request, timeout=None: (_ for _ in ()).throw(_http_error(code, payload)))
    request = genres.urllib.request.Request(genres.TOKEN_URL)
    with pytest.raises(genres.SpotifyWebApiError, match=match) as caught:
        genres._http_json(request, 2.0)
    assert "super-secret" not in str(caught.value)


def test_network_error_becomes_readable_api_error(monkeypatch):
    monkeypatch.setattr(genres.urllib.request, "urlopen",
                        lambda request, timeout=None: (_ for _ in ()).throw(
                            urllib.error.URLError("Name or service not known")))
    request = genres.urllib.request.Request(genres.TOKEN_URL)
    with pytest.raises(genres.SpotifyWebApiError, match="Could not reach the Spotify Web API"):
        genres._http_json(request, 2.0)


def test_token_request_uses_client_credentials_basic_auth_and_is_cached(monkeypatch):
    credentials = genres.SpotifyCredentials("my-id", "my-secret")
    requests = []

    def fake_http_json(request, timeout):
        requests.append(request)
        return {"access_token": "tok-abc", "expires_in": 3600, "token_type": "Bearer"}

    monkeypatch.setattr(genres, "_http_json", fake_http_json)

    assert genres.get_access_token(credentials, 4.0) == "tok-abc"
    assert genres.get_access_token(credentials, 4.0) == "tok-abc"
    assert len(requests) == 1
    request = requests[0]
    assert request.full_url == genres.TOKEN_URL
    assert request.get_method() == "POST"
    assert request.data == b"grant_type=client_credentials"
    expected = base64.b64encode(b"my-id:my-secret").decode("ascii")
    assert request.get_header("Authorization") == f"Basic {expected}"
    assert request.get_header("Content-type") == "application/x-www-form-urlencoded"


def test_token_is_refreshed_near_expiry(monkeypatch):
    credentials = genres.SpotifyCredentials("id", "secret")
    responses = iter([{"access_token": "first", "expires_in": 3600}, {"access_token": "second", "expires_in": 3600}])
    monkeypatch.setattr(genres, "_http_json", lambda request, timeout: next(responses))

    assert genres.get_access_token(credentials) == "first"
    # Jump past expiry (minus the safety margin).
    real_time = genres.time.time
    monkeypatch.setattr(genres.time, "time", lambda: real_time() + 3600)
    assert genres.get_access_token(credentials) == "second"


def test_token_response_without_access_token_is_an_error(monkeypatch):
    monkeypatch.setattr(genres, "_http_json", lambda request, timeout: {})
    with pytest.raises(genres.SpotifyWebApiError, match="did not include an access token"):
        genres.get_access_token(genres.SpotifyCredentials("id", "secret"))


def test_lookup_spotify_genres_wrapper_skips_non_playing_and_idless(monkeypatch):
    calls = []
    monkeypatch.setattr(genres, "lookup_track_genres", lambda track_id, timeout=6.0: calls.append(track_id) or ["pop"])

    assert genres.lookup_spotify_genres(None) == []
    assert genres.lookup_spotify_genres(SpotifyPlayback("Paused", ("A",), "T", "id1")) == []
    assert genres.lookup_spotify_genres(SpotifyPlayback("Playing", ("A",), "T")) == []
    assert calls == []
    assert genres.lookup_spotify_genres(SpotifyPlayback("Playing", ("A",), "T", "id1")) == ["pop"]
    assert calls == ["id1"]


def test_track_id_from_argument_accepts_ids_uris_and_links():
    assert genres._track_id_from_argument("0VjIjW4GlUZAMYd2vXMi3b") == "0VjIjW4GlUZAMYd2vXMi3b"
    assert genres._track_id_from_argument("spotify:track:abc") == "abc"
    assert genres._track_id_from_argument("https://open.spotify.com/track/abc?si=xyz") == "abc"
    assert genres._track_id_from_argument("https://open.spotify.com/intl-en/track/abc") == "abc"


def test_main_reports_missing_setup_without_network(monkeypatch, capsys):
    monkeypatch.setattr(genres, "lookup_track_genres", lambda *a, **k: pytest.fail("must not call the API"))
    assert genres.main([]) == 2
    out = capsys.readouterr().out
    assert "not set up" in out and "spotify_web_api.json" in out


def test_main_prints_genres_for_a_given_track(monkeypatch, capsys):
    _write_credentials()
    calls = []
    monkeypatch.setattr(genres, "lookup_track_genres", lambda track_id, **k: calls.append(track_id) or ["rock", "pop"])
    assert genres.main(["https://open.spotify.com/track/track-9?si=1"]) == 0
    assert calls == ["track-9"]
    out = capsys.readouterr().out
    assert "Genres: rock, pop" in out
    assert "super-secret-value" not in out


def test_main_uses_the_playing_track_when_no_argument(monkeypatch, capsys):
    _write_credentials()
    from audiolab.services import spotify_mpris
    monkeypatch.setattr(spotify_mpris, "get_spotify_playback",
                        lambda: SpotifyPlayback("Playing", ("Band",), "Song", "track-live"))
    seen = []
    monkeypatch.setattr(genres, "lookup_track_genres", lambda track_id, **k: seen.append(track_id) or [])
    assert genres.main([]) == 0
    assert seen == ["track-live"]
    out = capsys.readouterr().out
    assert "Playing: Song - Band" in out
    assert "(Spotify returned no genres" in out


def test_main_reports_lookup_errors_and_stops_when_paused(monkeypatch, capsys):
    _write_credentials()
    from audiolab.services import spotify_mpris

    def fail(track_id, **k):
        raise genres.SpotifyWebApiError("Spotify Web API rate limit reached - try again shortly.")

    monkeypatch.setattr(genres, "lookup_track_genres", fail)
    assert genres.main(["track-1"]) == 1
    assert "Genre lookup failed: Spotify Web API rate limit reached" in capsys.readouterr().out

    monkeypatch.setattr(spotify_mpris, "get_spotify_playback", lambda: SpotifyPlayback("Paused"))
    assert genres.main([]) == 1
    assert "Spotify is not playing" in capsys.readouterr().out
