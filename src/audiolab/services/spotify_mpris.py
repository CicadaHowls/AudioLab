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
    if status == "Playing":
        try:
            metadata = _busctl_json(
                ["get-property", SPOTIFY_BUS_NAME, MPRIS_OBJECT_PATH, MPRIS_PLAYER_INTERFACE, "Metadata"],
                timeout,
            )
        except SpotifyMprisError:
            metadata = None
        artists, title = parse_metadata(metadata)
    return SpotifyPlayback(status=status, artists=artists, title=title)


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


def select_spotify_profile(profiles, playback: SpotifyPlayback | None, device_id: str):
    """Pick the profile for Spotify's current playback, or ``None``.

    Artist mappings win over the plain "Spotify profile" tag; when several
    profiles match, the first one saved for the device wins. Nothing is
    returned unless Spotify is actually playing.
    """
    if playback is None or not playback.playing:
        return None
    candidates = [p for p in profiles if getattr(p, "device_id", None) == device_id]
    for profile in candidates:
        if _matches_artist(profile, playback):
            return profile
    for profile in candidates:
        if getattr(profile, "spotify_profile", False):
            return profile
    return None


def split_artists(text: str) -> list[str]:
    """Parse the comma-separated artist box into a clean list."""
    artists = []
    for part in str(text or "").replace(";", ",").split(","):
        cleaned = " ".join(part.split())
        if cleaned and cleaned not in artists:
            artists.append(cleaned)
    return artists
