import json
import os
from pathlib import Path
from audiolab.models.profile import EqualizerProfile


def config_path() -> Path:
    base = Path(os.environ.get("APPDATA", Path.home() / ".config"))
    return base / "AudioLab" / "profiles.json"


def settings_path() -> Path:
    return config_path().with_name("settings.json")


def load_app_settings() -> dict:
    path = settings_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def save_app_settings(settings: dict) -> None:
    path = settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(settings, indent=2), encoding="utf-8")
    temp.replace(path)


class ProfileStore:
    def __init__(self, path: Path | None = None):
        self.path = path or config_path()

    def load(self) -> list[EqualizerProfile]:
        if not self.path.exists():
            return []
        raw = json.loads(self.path.read_text(encoding="utf-8"))
        return [EqualizerProfile.from_dict(p) for p in raw]

    def stamp(self) -> tuple[int, int, int] | None:
        """Cheap fingerprint of profiles.json used to detect external edits."""
        try:
            info = self.path.stat()
        except OSError:
            return None
        return (info.st_mtime_ns, info.st_size, info.st_ino)

    def save(self, profiles: list[EqualizerProfile]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_suffix(".tmp")
        temp.write_text(json.dumps([p.to_dict() for p in profiles], indent=2), encoding="utf-8")
        temp.replace(self.path)
