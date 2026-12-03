"""Dev-only bridge between the Python control plane and a future native engine.

The native Windows audio engine is not implemented yet. This bridge defines the
file-based handoff contract: AudioLab writes a validated JSON config that a
native prototype can read/reload.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from audiolab.models.native_contract import NativeEngineConfig
from audiolab.models.profile import EqualizerProfile
from audiolab.services.storage import config_path, load_app_settings, save_app_settings

NATIVE_CONFIG_FILENAME = "native-engine.json"
NATIVE_BRIDGE_ENABLED_ENV = "AUDIOLAB_NATIVE_BRIDGE"


def native_config_path() -> Path:
    return config_path().with_name(NATIVE_CONFIG_FILENAME)


def native_bridge_enabled(settings: dict | None = None) -> bool:
    env = os.environ.get(NATIVE_BRIDGE_ENABLED_ENV)
    if env is not None:
        return env.strip().lower() in {"1", "true", "yes", "on"}
    settings = load_app_settings() if settings is None else settings
    return bool(settings.get("native_bridge_enabled", False))


def set_native_bridge_enabled(enabled: bool) -> dict:
    settings = load_app_settings()
    settings["native_bridge_enabled"] = bool(enabled)
    save_app_settings(settings)
    return settings


def write_native_config(config: NativeEngineConfig, path: Path | None = None) -> Path:
    path = path or native_config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(config.to_dict(), indent=2), encoding="utf-8")
    temp.replace(path)
    return path


def load_native_config(path: Path | None = None) -> NativeEngineConfig:
    path = path or native_config_path()
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("native config must be a JSON object")
    return NativeEngineConfig.from_dict(data)


def export_profile_for_native(profile: EqualizerProfile, path: Path | None = None) -> Path:
    return write_native_config(NativeEngineConfig.from_profile(profile), path)