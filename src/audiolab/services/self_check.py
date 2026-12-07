"""Headless self-check used to validate packaged builds and support setups.

Run with ``AudioLab.exe --self-check`` or ``AudioLab.exe --self-check=<path>``.
The windowed build has no console, so the report is written to a JSON file.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys

from audiolab import __version__
from audiolab.integrations.equalizer_apo import discover_apo_config, get_apo_status
from audiolab.services.apo_verify import (
    detect_stale_measurement,
    find_capture_diag,
    find_playback_diag,
)


def _safe_status() -> dict:
    try:
        status = get_apo_status()
    except Exception as error:
        return {"error": str(error)}
    result = {}
    for key, value in status.items():
        result[key] = str(value) if isinstance(value, Path) else value
    return result


def collect() -> dict:
    config = discover_apo_config()
    capture = find_capture_diag()
    playback = find_playback_diag()
    return {
        "version": __version__,
        "frozen": bool(getattr(sys, "frozen", False)),
        "executable": sys.executable,
        "capture_diag": str(capture) if capture else None,
        "playback_diag": str(playback) if playback else None,
        "native_helpers_ready": bool(capture and playback),
        "config_path": str(config) if config else None,
        "stale_measurement": detect_stale_measurement(config),
        "apo_status": _safe_status(),
    }


def default_report_path() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent / "audiolab-self-check.json"
    return Path(os.environ.get("APPDATA", Path.home())) / "AudioLab" / "self-check.json"


def write_self_check(path: Path | None = None) -> Path:
    target = Path(path) if path else default_report_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(collect(), indent=2), encoding="utf-8")
    return target
