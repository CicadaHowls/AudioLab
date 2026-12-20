"""Spotify playback state via MPRIS (D-Bus) and Spotify profile selection.

Spotify exposes the standard MPRIS interface on the session bus
(``org.mpris.MediaPlayer2.spotify``). This module reads its playback status,
artist and title with ``busctl`` (part of systemd, so it is present on Fedora and
most Linux desktops) and picks the saved EQ profile that should be used while
Spotify is playing:

1. a profile whose ``spotify_artists`` list matches the current artist, else
2. the profile tagged ``spotify_profile`` for the current device.

No network access and no Spotify account/API is involved (that is the optional
genre layer built on top of this).
"""

from dataclasses import dataclass
import json
import shutil
import subprocess

SPOTIFY_BUS_NAME = "org.mpris.MediaPlayer2.spotify"
MPRIS_OBJECT_PATH = "/org/mpris/MediaPlayer2"
MPRIS_PLAYER_INTERFACE = "org.mpris.MediaPlayer2.Player"


class SpotifyMprisError(RuntimeError):
    """Could not read Spotify's state from the session bus."""


@dataclass(frozen=True)
class SpotifyPlayback:
    status: str = "Stopped"
    artists: tuple[str, ...] = ()
    title: str = ""
    track_id: str = ""

    @property
    def playing(self) -> bool:
        return self.status == "Playing"

    @property
    def artist(self) -> str:
        return ", ".join(self.artists)


def _busctl_json(arguments: list[str], timeout: float) -> object:
    busctl = shutil.which("busctl")
    if not busctl:
        raise SpotifyMprisError("busctl is not installed (needed to read Spotify over MPRIS).")
    try:
        completed = subprocess.run(
            [busctl, "--user", "--json=short", *arguments],
            capture_output=True, text=True, timeout=timeout, check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise SpotifyMprisError(f"Could not run busctl: {error}") from error
    if completed.returncode != 0:
        message = (completed.stderr or completed.stdout or "").strip()
        raise SpotifyMprisError(message or "busctl could not read Spotify's MPRIS properties.")
    try:
        return json.loads(completed.stdout)
    except json.JSONDecodeError as error:
        raise SpotifyMprisError(f"Unexpected busctl output: {completed.stdout!r}") from error


def parse_playback_status(payload: object) -> str:
    if not isinstance(payload, dict):
        return "Stopped"
    value = str(payload.get("data") or "").strip()
    for status in ("Playing", "Paused", "Stopped"):
        if value.casefold() == status.casefold():
            return status
    return value or "Stopped"


def parse_metadata(payload: object) -> tuple[tuple[str, ...], str]:
    """Return (artists, title) from busctl's JSON for the MPRIS Metadata property."""
    if not isinstance(payload, dict):
        return (), ""
    data = payload.get("data")
    if not isinstance(data, dict):
        return (), ""

    def value(key):
        entry = data.get(key)
        return entry.get("data") if isinstance(entry, dict) else entry

    raw_artists = value("xesam:artist")
    if isinstance(raw_artists, str):
        raw_artists = [raw_artists]
    artists = tuple(str(a).strip() for a in (raw_artists or []) if str(a).strip())
    title = str(value("xesam:title") or "").strip()
    return artists, title


def parse_track_id(payload: object) -> str:
    """Extract Spotify's track id from MPRIS ``mpris:trackid`` or ``xesam:url``.

    Spotify reports ``mpris:trackid`` as ``/com/spotify/track/<id>`` and
    ``xesam:url`` as ``https://open.spotify.com/track/<id>``; the id is what
    the Web API needs for the optional genre lookup.
    """
    if not isinstance(payload, dict):
        return ""
    data = payload.get("data")
    if not isinstance(data, dict):
        return ""
    for key in ("mpris:trackid", "xesam:url"):
        entry = data.get(key)
        value = entry.get("data") if isinstance(entry, dict) else entry
        if not isinstance(value, str):
            continue
        text = value.strip()
        marker = "/track/"
        if "spotify:track:" in text:
            candidate = text.rsplit("spotify:track:", 1)[-1]
        elif marker in text:
            candidate = text.split(marker, 1)[-1]
        else:
            continue
        candidate = candidate.split("?", 1)[0].split("#", 1)[0].split("/", 1)[0].strip()
        if candidate and candidate.replace("-", "").replace("_", "").isalnum():
            return candidate
    return ""


def _looks_like_missing_player(message: str) -> bool:
    lower = message.casefold()
    return any(marker in lower for marker in (
        "not activatable", "unknown object", "no such", "does not exist",
        "not provided by any .service files", "name has no owner",
    ))


def get_spotify_playback(timeout: float = 2.0) -> SpotifyPlayback | None:
    """Read Spotify's MPRIS state; return ``None`` when Spotify is not running."""
    try:
        status_payload = _busctl_json(
            ["get-property", SPOTIFY_BUS_NAME, MPRIS_OBJECT_PATH, MPRIS_PLAYER_INTERFACE, "PlaybackStatus"],
            timeout,
        )
    except SpotifyMprisError as error:
        if _looks_like_missing_player(str(error)):
            return None
        raise
    status = parse_playback_status(status_payload)
    artists: tuple[str, ...] = ()
    title = ""
    track_id = ""
    if status == "Playing":
        try:
            metadata = _busctl_json(
                ["get-property", SPOTIFY_BUS_NAME, MPRIS_OBJECT_PATH, MPRIS_PLAYER_INTERFACE, "Metadata"],
                timeout,
            )
        except SpotifyMprisError:
            metadata = None
        artists, title = parse_metadata(metadata)
        track_id = parse_track_id(metadata)
    return SpotifyPlayback(status=status, artists=artists, title=title, track_id=track_id)


def normalize_artist(value: str) -> str:
    return " ".join(str(value).casefold().split())


def profile_spotify_artists(profile) -> list[str]:
    raw = getattr(profile, "spotify_artists", None) or []
    if isinstance(raw, str):
        raw = raw.split(",")
    return [normalize_artist(item) for item in raw if normalize_artist(item)]


def _matches_artist(profile, playback: SpotifyPlayback) -> bool:
    wanted = profile_spotify_artists(profile)
    if not wanted:
        return False
    current = {normalize_artist(artist) for artist in playback.artists if normalize_artist(artist)}
    if playback.artist:
        current.add(normalize_artist(playback.artist))
    return any(name in current for name in wanted)


def profile_spotify_genres(profile) -> list[str]:
    raw = getattr(profile, "spotify_genres", None) or []
    if isinstance(raw, str):
        raw = raw.split(",")
    return [normalize_artist(item) for item in raw if normalize_artist(item)]


def normalize_genre(value: str) -> str:
    """Lowercase and replace punctuation with spaces so "Hip-Hop" and "hip hop" compare equal."""
    cleaned = "".join(ch if ch.isalnum() else " " for ch in str(value).casefold())
    return " ".join(cleaned.split())


def split_terms(text: str) -> list[str]:
    """Parse a comma/semicolon-separated box into a clean, de-duplicated list."""
    terms = []
    for part in str(text or "").replace(";", ",").split(","):
        cleaned = " ".join(part.split())
        if cleaned and cleaned not in terms:
            terms.append(cleaned)
    return terms


split_artists = split_terms


def matched_genre_for_profile(profile, genres) -> str | None:
    """Return the first profile genre token that appears in ``genres``.

    Matching is whole-word based on normalized text, so "rock" matches
    "hard rock" and "classic rock", "pop" matches "dance pop", but "rap" does
    not match "trap".
    """
    wanted = profile_spotify_genres(profile)
    if not wanted or not genres:
        return None
    normalized = [normalize_genre(genre) for genre in genres if str(genre).strip()]
    for token in wanted:
        padded = f" {normalize_genre(token)} "
        if padded.strip() and any(padded in f" {genre} " for genre in normalized):
            return token
    return None


def _matches_genre(profile, genres) -> bool:
    return matched_genre_for_profile(profile, genres) is not None


def select_spotify_profile(profiles, playback: SpotifyPlayback | None, device_id: str, genres=None):
    """Pick the profile for Spotify's current playback, or ``None``.

    Precedence: an artist mapping (``spotify_artists``) wins over a genre
    mapping (``spotify_genres`` against the genres from the optional Spotify
    Web API lookup), which wins over the plain "Spotify profile" tag. When
    several profiles match, the first one saved for the device wins. Nothing
    is returned unless Spotify is actually playing.
    """
    if playback is None or not playback.playing:
        return None
    candidates = [p for p in profiles if getattr(p, "device_id", None) == device_id]
    for profile in candidates:
        if _matches_artist(profile, playback):
            return profile
    for profile in candidates:
        if _matches_genre(profile, genres):
            return profile
    for profile in candidates:
        if getattr(profile, "spotify_profile", False):
            return profile
    return None
