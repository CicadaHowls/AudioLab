"""Genre lookup for Spotify profile switching (plan B on top of MPRIS).

While Spotify plays a track, profiles tagged with ``spotify_genres`` can match
on the artist's genres. Sources:

1. **Artist/track names** come from Spotify's MPRIS metadata, and - when the
   user's own free Spotify developer app credentials are saved locally
   (``~/.config/AudioLab/spotify_web_api.json``, client-credentials flow, no
   user login) - from ``GET /v1/tracks/{id}`` for the playing track id, which
   is more reliable for collaboration tracks. The secret is never logged,
   shown in status text or committed. Without credentials this step is
   skipped (no Spotify network call at all).
2. **Genres** come from the iTunes Search API (``itunes.apple.com/search``,
   no account or key) because Spotify no longer returns artist genres to new
   Web API apps. The track's primary genre (e.g. "Rock", "Hip-Hop/Rap",
   "R&B/Soul") is used.

Results are cached locally (``genre_cache.json``, mode 600; artists 30 days,
track artist names 7 days) so repeated plays need no network. The token is
kept in memory only. Failures raise ``GenreLookupError`` with a readable
message; callers fall back to artist mappings / the plain Spotify tag.
"""

import base64
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import time
import urllib.error
import urllib.parse
import urllib.request

from audiolab.services.storage import config_path
from audiolab.services.spotify_mpris import normalize_artist

CONFIG_FILENAME = "spotify_web_api.json"
CACHE_FILENAME = "genre_cache.json"
TOKEN_URL = "https://accounts.spotify.com/api/token"
API_BASE = "https://api.spotify.com/v1"
ITUNES_SEARCH_URL = "https://itunes.apple.com/search"
ITUNES_COUNTRY = "US"

TOKEN_SAFETY_MARGIN = 60.0            # refresh the token this many seconds early
TRACK_CACHE_SECONDS = 7 * 24 * 3600   # artist names per track id
ARTIST_CACHE_SECONDS = 30 * 24 * 3600  # genres per artist
MAX_ARTISTS_PER_TRACK = 3
DEFAULT_TIMEOUT = 6.0
USER_AGENT = "AudioLab/0.1 (linux PipeWire EQ)"


class GenreLookupError(RuntimeError):
    """A genre lookup request failed (network, auth, rate limit, ...)."""


class SpotifyNotConfigured(GenreLookupError):
    """Spotify Web API credentials are not saved locally."""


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
        raise GenreLookupError(
            f"Could not read {path.name}: {error}. It should be JSON with client_id and client_secret."
        ) from error
    if not isinstance(raw, dict):
        raise GenreLookupError(f"{path.name} should be a JSON object with client_id and client_secret.")
    client_id = str(raw.get("client_id") or "").strip()
    client_secret = str(raw.get("client_secret") or "").strip()
    if not client_id or not client_secret:
        raise GenreLookupError(f"{path.name} needs both client_id and client_secret.")
    return SpotifyCredentials(client_id=client_id, client_secret=client_secret)


def web_api_configured() -> bool:
    """True when a usable local Spotify developer app credential file exists."""
    try:
        return load_credentials() is not None
    except GenreLookupError:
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

def _http_json(request: urllib.request.Request, timeout: float, *, service: str):
    """Fetch JSON, turning failures into readable ``GenreLookupError`` messages."""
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
        if error.code in (400, 401) and service == "Spotify":
            raise GenreLookupError(
                f"{service} rejected the request/credentials (check client_id and client_secret in "
                f"{credentials_path()})." + (f" [{detail}]" if detail else "")
            ) from error
        if error.code == 429:
            raise GenreLookupError(f"{service} rate limit reached - try again shortly.") from error
        if error.code == 404 and service == "Spotify":
            raise GenreLookupError("Not found on Spotify (404).") from error
        raise GenreLookupError(
            f"{service} returned HTTP {error.code}" + (f": {detail}" if detail else "")
        ) from error
    except urllib.error.URLError as error:
        raise GenreLookupError(f"Could not reach {service} (network problem?): {error.reason}") from error
    except (OSError, TimeoutError) as error:
        raise GenreLookupError(f"{service} request failed: {error}") from error
    try:
        return json.loads(body)
    except json.JSONDecodeError as error:
        raise GenreLookupError(f"{service} returned an unexpected response.") from error


# --------------------------------------------------------------------------- Spotify (artist names)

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
        headers={"Authorization": f"Basic {basic}", "Content-Type": "application/x-www-form-urlencoded",
                 "User-Agent": USER_AGENT},
        method="POST",
    )
    payload = _http_json(request, timeout, service="Spotify")
    token = str(payload.get("access_token") or "") if isinstance(payload, dict) else ""
    if not token:
        raise GenreLookupError("Spotify token response did not include an access token.")
    try:
        expires_in = float(payload.get("expires_in", 3600))
    except (TypeError, ValueError):
        expires_in = 3600.0
    _token = (token, now + expires_in)
    return token


def _spotify_track(track_id: str, credentials: SpotifyCredentials, token: str, timeout: float) -> dict:
    """Indirection point for tests: fetch a Spotify track object."""
    request = urllib.request.Request(
        f"{API_BASE}/tracks/{urllib.parse.quote(track_id)}",
        headers={"Authorization": f"Bearer {token}", "Accept": "application/json", "User-Agent": USER_AGENT},
        method="GET",
    )
    payload = _http_json(request, timeout, service="Spotify")
    if not isinstance(payload, dict):
        raise GenreLookupError("Spotify returned an unexpected response.")
    return payload


def spotify_track_artists(track_id: str, *, timeout: float = DEFAULT_TIMEOUT, use_cache: bool = True) -> list[str]:
    """Artist names for a Spotify track id using the local developer app.

    Raises ``SpotifyNotConfigured`` without credentials and ``GenreLookupError``
    on failure. This only supplies canonical artist names; Spotify no longer
    returns artist genres to new Web API apps, so genres come from iTunes.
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
    entry = cache["tracks"].get(track_id)
    if (isinstance(entry, dict) and entry.get("source") == "spotify"
            and _fresh(entry, TRACK_CACHE_SECONDS, now) and isinstance(entry.get("artists"), list)):
        return [str(name) for name in entry["artists"] if str(name).strip()]
    token = get_access_token(credentials, timeout)
    track = _spotify_track(track_id, credentials, token, timeout)
    names = []
    for artist in track.get("artists") or []:
        if isinstance(artist, dict) and str(artist.get("name") or "").strip():
            names.append(str(artist["name"]).strip())
    names = names[:MAX_ARTISTS_PER_TRACK]
    if use_cache:
        cache["tracks"][track_id] = {"artists": names, "source": "spotify", "fetched_at": now}
        save_cache(cache)
    return names


# --------------------------------------------------------------------------- iTunes (genres)

def _itunes_search(term: str, timeout: float) -> list[dict]:
    """Indirection point for tests: search iTunes songs and return the result list."""
    query = urllib.parse.urlencode({
        "term": term, "media": "music", "entity": "song", "limit": 10, "country": ITUNES_COUNTRY,
    })
    request = urllib.request.Request(
        f"{ITUNES_SEARCH_URL}?{query}",
        headers={"Accept": "application/json", "User-Agent": USER_AGENT},
        method="GET",
    )
    payload = _http_json(request, timeout, service="iTunes Search")
    results = payload.get("results") if isinstance(payload, dict) else None
    return [item for item in (results or []) if isinstance(item, dict)]


def _pick_itunes_genres(results: list[dict], artist: str, title: str) -> list[str]:
    """Genres from iTunes results that actually match the requested artist (and title)."""
    wanted_artist = normalize_artist(artist)
    wanted_title = normalize_artist(title)

    def matches_artist(item) -> bool:
        name = normalize_artist(str(item.get("artistName") or ""))
        return bool(name) and bool(wanted_artist) and (wanted_artist in name or name in wanted_artist)

    matched = [item for item in results if matches_artist(item)]
    if wanted_title and matched:
        exact = [item for item in matched if normalize_artist(str(item.get("trackName") or "")) == wanted_title]
        started = [item for item in matched
                   if normalize_artist(str(item.get("trackName") or "")).startswith(wanted_title)]
        titled = exact or started
        if titled:
            matched = titled + [item for item in matched if item not in titled]
        # If none of the artist's results share the title (live/remix/covers vary
        # a lot), still accept the artist match: the genre is usually the same.
    genres = []
    for item in matched[:3]:
        genre = str(item.get("primaryGenreName") or "").strip()
        if genre and genre.casefold() not in {g.casefold() for g in genres}:
            genres.append(genre)
    return genres


def lookup_artist_genres(artist: str, title: str = "", *, timeout: float = DEFAULT_TIMEOUT,
                         use_cache: bool = True) -> list[str]:
    """Genres for an artist/title via iTunes Search (cached per artist for 30 days).

    Cached entries are keyed by the normalized artist name (and stored with
    source "itunes"); a cached result is reused regardless of the track title
    because an artist's primary genre rarely changes between songs.
    """
    artist = " ".join(str(artist or "").split())
    title = " ".join(str(title or "").split())
    if not artist:
        return []
    key = normalize_artist(artist)
    now = time.time()
    cache = load_cache() if use_cache else _empty_cache()
    entry = cache["artists"].get(key)
    if (isinstance(entry, dict) and entry.get("source") == "itunes"
            and _fresh(entry, ARTIST_CACHE_SECONDS, now) and isinstance(entry.get("genres"), list)):
        return [str(g) for g in entry["genres"]]

    term = f"{artist} {title}".strip()
    results = _itunes_search(term, timeout)
    genres = _pick_itunes_genres(results, artist, title)
    if not genres and title:
        # Retry without the title: soundtracks/remixes/featurings often miss by title.
        genres = _pick_itunes_genres(_itunes_search(artist, timeout), artist, "")
    if use_cache:
        cache["artists"][key] = {
            "genres": [g.casefold() for g in genres], "source": "itunes", "fetched_at": now,
        }
        save_cache(cache)
    return [g.casefold() for g in genres]


def lookup_genres(playback, *, timeout: float = DEFAULT_TIMEOUT) -> list[str]:
    """Genres for a playing ``SpotifyPlayback`` (lowercased, unique, sorted).

    - Not playing / no artist or track id → ``[]``.
    - Artist names: MPRIS ``artist`` list, enriched by the Spotify Web API track
      lookup when local credentials exist (best effort: failure falls back to
      the MPRIS names).
    - Genres: iTunes Search per artist (cached). Raises ``GenreLookupError``
      when a required iTunes request fails; callers fall back to artist
      mappings / the plain Spotify tag.
    """
    if playback is None or not getattr(playback, "playing", False):
        return []
    artists = [str(a) for a in (getattr(playback, "artists", ()) or ()) if str(a).strip()]
    if not artists and getattr(playback, "artist", ""):
        artists = [str(playback.artist)]
    track_id = str(getattr(playback, "track_id", "") or "").strip()
    if track_id and web_api_configured():
        try:
            spotify_names = spotify_track_artists(track_id, timeout=timeout)
        except SpotifyNotConfigured:
            spotify_names = []
        except GenreLookupError:
            spotify_names = []  # best effort: the MPRIS artist names still work
        if spotify_names:
            artists = spotify_names
    artists = artists[:MAX_ARTISTS_PER_TRACK]
    title = str(getattr(playback, "title", "") or "").strip()
    if not artists:
        return []
    genres: set[str] = set()
    for artist in artists:
        genres.update(g.casefold() for g in lookup_artist_genres(artist, title, timeout=timeout))
    return sorted(genres)


def lookup_spotify_genres(playback, *, timeout: float = DEFAULT_TIMEOUT) -> list[str]:
    """Backwards-compatible name for the watcher's genre lookup."""
    return lookup_genres(playback, timeout=timeout)


# --------------------------------------------------------------------------- CLI

def _track_id_from_argument(value: str) -> str:
    """Accept a bare track id, a spotify:track:... URI or an open.spotify.com/track/... URL."""
    text = str(value or "").strip()
    if "spotify:track:" in text:
        text = text.rsplit("spotify:track:", 1)[-1]
    elif "/track/" in text:
        text = text.split("/track/", 1)[-1]
    return text.split("?", 1)[0].split("#", 1)[0].split("/", 1)[0].strip()


def main(argv=None) -> int:
    """CLI: print the genres for a Spotify track id/link or the playing track (never prints secrets)."""
    import argparse
    from audiolab.services.spotify_mpris import SpotifyMprisError, SpotifyPlayback, get_spotify_playback

    parser = argparse.ArgumentParser(
        prog="python -m audiolab.services.spotify_genres",
        description="Look up the genres AudioLab uses for Spotify profile switching "
                    "(artist names: Spotify Web API if set up, otherwise MPRIS; genres: iTunes Search).")
    parser.add_argument("track", nargs="?", help="Spotify track id or open.spotify.com track link; "
                                                "defaults to the track Spotify is playing now")
    args = parser.parse_args(argv)
    try:
        playback = None
        if args.track:
            track_id = _track_id_from_argument(args.track)
            if not track_id:
                print("That does not look like a Spotify track id or link.")
                return 2
            artists = spotify_track_artists(track_id)
            playback = SpotifyPlayback("Playing", tuple(artists), "", track_id)
        else:
            try:
                playback = get_spotify_playback()
            except SpotifyMprisError as error:
                print(f"Could not read Spotify playback: {error}")
                return 1
            if playback is None or not playback.playing:
                print("Spotify is not playing. Pass a track id or link as an argument, or start playback first.")
                return 1
            print(f"Playing: {playback.title} - {playback.artist} (track {playback.track_id or 'unknown'})")
            if not playback.track_id and not playback.artists:
                print("Spotify did not report enough metadata for the playing track.")
                return 1
        found = lookup_genres(playback)
    except SpotifyNotConfigured as error:
        print(f"Spotify Web API is not set up: {error}")
        print("Artist and title from Spotify's MPRIS metadata are used instead when a track is playing.")
        return 2
    except GenreLookupError as error:
        print(f"Genre lookup failed: {error}")
        return 1
    print("Genres: " + (", ".join(found) if found else "(no genre found for this artist/track)"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
