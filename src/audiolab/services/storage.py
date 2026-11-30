import json
import os
from pathlib import Path
from audiolab.models.profile import EqualizerProfile


def config_path() -> Path:
    base = Path(os.environ.get("APPDATA", Path.home() / ".config"))
    return base / "AudioLab" / "profiles.json"


class ProfileStore:
    def __init__(self, path: Path | None = None):
        self.path = path or config_path()

    def load(self) -> list[EqualizerProfile]:
        if not self.path.exists():
            return []
        raw = json.loads(self.path.read_text(encoding="utf-8"))
        return [EqualizerProfile.from_dict(p) for p in raw]

    def save(self, profiles: list[EqualizerProfile]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_suffix(".tmp")
        temp.write_text(json.dumps([p.to_dict() for p in profiles], indent=2), encoding="utf-8")
        temp.replace(self.path)
