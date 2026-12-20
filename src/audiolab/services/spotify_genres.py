"""Optional Spotify Web API genre lookup for Spotify profile switching.

Plan B on top of the MPRIS reader: while Spotify plays a track, look up the
artists' genres through the Spotify Web API (client-credentials flow, no user
login, no browser redirect) and let profiles tagged with ``spotify_genres``
match on genre when no artist mapping applies.

Credentials are the user's own free Spotify developer app (Client ID + Client
Secret), stored only in a local file (mode 600):

    ~/.config/AudioLab/spotify_web_api.json
    {"client_id": "...", "client_secret": "..."}

The secret is never logged, shown in status text or committed to the repo.
Artist genres are cached locally (``spotify_web_cache.json``, mode 600) so the
API is only asked once per artist; the access token is kept in memory only.
When no credentials are configured the lookup is skipped (``SpotifyNotConfigured``)
and selection falls back to artist mappings and the plain Spotify tag.
"""

from dataclasses import dataclass, field
import base64
import json
import os
from pathlib import Path
import time
import urllib.error
import urllib.request

from audiolab.services.storage import config_path

CONFIG_FILENAME = "spotify_web_api.json"
CACHE_FILENAME = "spotify_web_cache.json"
TOKEN_URL = "https://accounts.spotify.com/api/token"
API_BASE = "https://api.spotify.com/v1"

TOKEN_SAFETY_MARGIN = 60.0          # refresh the token this many seconds early
TRACK_CACHE_SECONDS = 7 * 24 * 3600  # artist ids per track
ARTIST_CACHE_SECONDS = 30 * 24 * 3600  # genres per artist
MAX_ARTISTS_PER_TRACK = 4
DEFAULT_TIMEOUT = 6.0


class SpotifyWebApiError(RuntimeError):
    """The Spotify Web API request failed (network, auth, rate limit, ...)."""


class SpotifyNotConfigured(SpotifyWebApiError):
    """No local client_id/client_secret file exists yet."""


@dataclass(frozen=True)
class SpotifyCredentials:
    client_id: str
    client_secret: str = field(repr=False)


def credentials_path() -> Path:
    return config_path().parent / CONFIG_FILENAME


def cache_path() -> Path:
    return config_path().parent / CACHE_FILENAME


def load_credentials() -> SpotifyCredentials | None:
    """Read the local Web API credentials; return ``None`` when not set up."""
    path = credentials_path()
    if not path.exists():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise SpotifyWebApiError(
            f"Could not read {path.name}: {error}. It should be JSON with client_id and client_secret."
        ) from error
    if not isinstance(raw, dict):
        raise SpotifyWebApiError(f"{path.name} should be a JSON object with client_id and client_secret.")
    client_id = str(raw.get("client_id") or "").strip()
    client_secret = str(raw.get("client_secret") or "").strip()
    if not client_id or not client_secret:
        raise SpotifyWebApiError(f"{path.name} needs both client_id and client_secret.")
    return SpotifyCredentials(client_id=client_id, client_secret=client_secret)


def web_api_configured() -> bool:
    try:
        return load_credentials() is not None
    except SpotifyWebApiError:
        return False


# --------------------------------------------------------------------------- cache

def _empty_cache() -> dict:
    return {"tracks": {}, "artists": {}}


def load_cache() -> dict:
    path = cache_path()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return _empty_cache()
    if not isinstance(raw, dict):
        return _empty_cache()
    cache = _empty_cache()
    for section in ("tracks", "artists"):
        entries = raw.get(section)
        if isinstance(entries, dict):
            cache[section] = {str(key): value for key, value in entries.items() if isinstance(value, dict)}
    return cache


def _write_private_json(path: Path, payload: dict) -> None:
    """Write JSON readable only by the owner (best effort chmod)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    try:
        os.chmod(temp, 0o600)
    except OSError:
        pass
    temp.replace(path)


def save_cache(cache: dict) -> None:
    try:
        _write_private_json(cache_path(), cache)
    except OSError:
        pass  # a cache write failure must never break switching


def _fresh(entry: dict, ttl: float, now: float) -> bool:
    try:
        fetched_at = float(entry.get("fetched_at", 0))
    except (TypeError, ValueError):
        return False
    return now - fetched_at <= ttl


# --------------------------------------------------------------------------- HTTP

def _http_json(request: urllib.request.Request, timeout: float):
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as error:
        detail = ""
        try:
            payload = json.loads(error.read().decode("utf-8", "replace"))
            raw_error = payload.get("error")
            if isinstance(raw_error, dict):
                detail = str(raw_error.get("message") or "")
            elif raw_error:
                detail = str(payload.get("error_description") or raw_error)
        except Exception:
            detail = ""
        if error.code in (400, 401):
            raise SpotifyWebApiError(
                "Spotify Web API rejected the credentials or request (check client_id and "
                f"client_secret in {credentials_path()})." + (f" [{detail}]" if detail else "")
            ) from error
        if error.code == 429:
            raise SpotifyWebApiError("Spotify Web API rate limit reached - try again shortly.") from error
        if error.code == 404:
            raise SpotifyWebApiError("Not found on Spotify (404).") from error
        raise SpotifyWebApiError(
            f"Spotify Web API returned HTTP {error.code}" + (f": {detail}" if detail else "")
        ) from error
    except urllib.error.URLError as error:
        raise SpotifyWebApiError(f"Could not reach the Spotify Web API (network problem?): {error.reason}") from error
    except (OSError, TimeoutError) as error:
        raise SpotifyWebApiError(f"Spotify Web API request failed: {error}") from error
    try:
        return json.loads(body)
    except json.JSONDecodeError as error:
        raise SpotifyWebApiError("Spotify Web API returned an unexpected response.") from error


_token: tuple[str, float] | None = None


def clear_token_cache() -> None:
    global _token
    _token = None


def get_access_token(credentials: SpotifyCredentials, timeout: float = DEFAULT_TIMEOUT) -> str:
    """Client-credentials token, cached in memory until shortly before expiry."""
    global _token
    now = time.time()
    if _token is not None and _token[1] - TOKEN_SAFETY_MARGIN > now:
        return _token[0]
    basic = base64.b64encode(
        f"{credentials.client_id}:{credentials.client_secret}".encode("utf-8")).decode("ascii")
    request = urllib.request.Request(
        TOKEN_URL,
        data=b"grant_type=client_credentials",
        headers={"Authorization": f"Basic {basic}", "Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    payload = _http_json(request, timeout)
    token = str(payload.get("access_token") or "") if isinstance(payload, dict) else ""
    if not token:
        raise SpotifyWebApiError("Spotify Web API token response did not include an access token.")
    try:
        expires_in = float(payload.get("expires_in", 3600))
    except (TypeError, ValueError):
        expires_in = 3600.0
    _token = (token, now + expires_in)
    return token


def _api_get(token: str, path: str, timeout: float) -> dict:
    request = urllib.request.Request(
        API_BASE + path,
        headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
        method="GET",
    )
    payload = _http_json(request, timeout)
    if not isinstance(payload, dict):
        raise SpotifyWebApiError("Spotify Web API returned an unexpected response.")
    return payload


def _http_request(credentials: SpotifyCredentials, token: str, path: str, timeout: float) -> dict:
    """Indirection point for tests: (credentials, token, path, timeout) -> JSON."""
    return _api_get(token, path, timeout)


def lookup_track_genres(track_id: str, *, timeout: float = DEFAULT_TIMEOUT, use_cache: bool = True) -> list[str]:
    """Return the artist genres for a Spotify track id (lowercased, unique, sorted).

    Raises ``SpotifyNotConfigured`` when no credentials are saved and
    ``SpotifyWebApiError`` on failures; cached results are used when fresh so
    repeated plays of the same track/artist need no network at all.
    """
    track_id = str(track_id or "").strip()
    if not track_id:
        return []
    credentials = load_credentials()
    if credentials is None:
        raise SpotifyNotConfigured(
            f"Spotify Web API is not set up (save client_id and client_secret in {credentials_path()})."
        )
    now = time.time()
    cache = load_cache() if use_cache else _empty_cache()
    changed = False
    token: str | None = None

    def access_token() -> str:
        nonlocal token
        if token is None:
            token = get_access_token(credentials, timeout)
        return token

    track_entry = cache["tracks"].get(track_id)
    if not (isinstance(track_entry, dict) and _fresh(track_entry, TRACK_CACHE_SECONDS, now)
            and isinstance(track_entry.get("artists"), list)):
        track = _http_request(credentials, access_token(), f"/tracks/{track_id}", timeout)
        artist_ids = []
        for artist in track.get("artists") or []:
            if isinstance(artist, dict) and artist.get("id"):
                artist_ids.append(str(artist["id"]))
        track_entry = {"artists": artist_ids[:MAX_ARTISTS_PER_TRACK], "fetched_at": now}
        cache["tracks"][track_id] = track_entry
        changed = True

    genres: set[str] = set()
    for artist_id in track_entry.get("artists") or []:
        artist_entry = cache["artists"].get(artist_id)
        if not (isinstance(artist_entry, dict) and _fresh(artist_entry, ARTIST_CACHE_SECONDS, now)
                and isinstance(artist_entry.get("genres"), list)):
            try:
                artist = _http_request(credentials, access_token(), f"/artists/{artist_id}", timeout)
            except SpotifyWebApiError as error:
                if "404" not in str(error):
                    raise
                artist = {}
            artist_entry = {
                "genres": [str(g).strip().casefold() for g in (artist.get("genres") or []) if str(g).strip()],
                "fetched_at": now,
            }
            cache["artists"][artist_id] = artist_entry
            changed = True
        genres.update(str(g).strip().casefold() for g in artist_entry["genres"] if str(g).strip())

    if changed and use_cache:
        save_cache(cache)
    return sorted(genres)


def lookup_spotify_genres(playback, *, timeout: float = DEFAULT_TIMEOUT) -> list[str]:
    """Convenience wrapper for the watcher: genres for a playing SpotifyPlayback."""
    if playback is None or not getattr(playback, "playing", False):
        return []
    track_id = getattr(playback, "track_id", "")
    if not track_id:
        return []
    return lookup_track_genres(track_id, timeout=timeout)


def _track_id_from_argument(value: str) -> str:
    """Accept a bare track id, a spotify:track:... URI or an open.spotify.com/track/... URL."""
    text = str(value or "").strip()
    if "spotify:track:" in text:
        text = text.rsplit("spotify:track:", 1)[-1]
    elif "/track/" in text:
        text = text.split("/track/", 1)[-1]
    return text.split("?", 1)[0].split("#", 1)[0].split("/", 1)[0].strip()


def main(argv=None) -> int:
    """CLI: check the local Web API setup and print genres for a track (or the playing one)."""
    import argparse
    from audiolab.services.spotify_mpris import SpotifyMprisError, get_spotify_playback

    parser = argparse.ArgumentParser(
        prog="python -m audiolab.services.spotify_genres",
        description="Look up Spotify artist genres with the local Spotify Web API credentials "
                    "(never prints the client secret).")
    parser.add_argument("track", nargs="?", help="Spotify track id or open.spotify.com track link; "
                                                "defaults to the track Spotify is playing now")
    args = parser.parse_args(argv)
    try:
        if load_credentials() is None:
            print(f"Spotify Web API is not set up. Save your free developer app's client_id and "
                  f"client_secret in {credentials_path()} (JSON: {{\"client_id\": \"...\", \"client_secret\": \"...\"}}).")
            return 2
        track_id = _track_id_from_argument(args.track) if args.track else ""
        if not track_id:
            try:
                playback = get_spotify_playback()
            except SpotifyMprisError as error:
                print(f"Could not read Spotify playback: {error}")
                return 1
            if playback is None or not playback.playing:
                print("Spotify is not playing. Pass a track id, a track link or a spotify:track: URI as an argument.")
                return 1
            print(f"Playing: {playback.title} - {playback.artist} (track {playback.track_id or 'unknown'})")
            track_id = playback.track_id
            if not track_id:
                print("Spotify did not report a track id for the playing track.")
                return 1
        found = lookup_track_genres(track_id)
    except SpotifyNotConfigured as error:
        print(error)
        return 2
    except SpotifyWebApiError as error:
        print(f"Genre lookup failed: {error}")
        return 1
    print("Genres: " + (", ".join(found) if found else "(Spotify returned no genres for these artists)"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
