"""Headless APO measurement used to validate packaged builds.

Run with ``AudioLab.exe --measure`` or ``AudioLab.exe --measure=<path>``.
The windowed build has no console, so the report is written to a JSON file.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys

from audiolab.integrations.equalizer_apo import discover_apo_config
from audiolab.models.profile import EqualizerProfile, HEADPHONES
from audiolab.services.apo_verify import verify_apo_effect
from audiolab.services.measurement_history import append_measurement, history_path
from audiolab.services.storage import ProfileStore, load_app_settings


def _select_profile(profiles: list[EqualizerProfile], settings: dict) -> EqualizerProfile:
    """Pick the profile the UI would most likely measure right now."""
    last_name = str(settings.get("apo_last_applied_profile") or "").strip()
    last_device = str(settings.get("apo_last_device") or "").strip()
    if last_name:
        for profile in profiles:
            if profile.name == last_name and (
                not last_device or profile.device_id == last_device
            ):
                return profile
    if last_device:
        match = next((p for p in profiles if p.device_id == last_device), None)
        if match is not None:
            return match
    if profiles:
        return profiles[0]
    return EqualizerProfile("Default", HEADPHONES[0].id)


def run_measurement(report_path: Path | None = None, progress=None) -> dict:
    config = discover_apo_config()
    if config is None:
        raise RuntimeError(
            "Could not find Equalizer APO config.txt. Install/locate Equalizer APO first."
        )
    profiles = ProfileStore().load()
    settings = load_app_settings()
    profile = _select_profile(profiles, settings)
    result = verify_apo_effect(profile, config, progress=progress)
    append_measurement(result)
    report = {
        "passed": result.passed,
        "profile_name": result.profile_name,
        "endpoint_id": result.endpoint_id,
        "endpoint_label": result.endpoint_label,
        "quiet_db": result.quiet_db,
        "loud_db": result.loud_db,
        "difference_db": result.difference_db,
        "threshold_db": result.threshold_db,
        "tone_hz": result.tone_hz,
        "capture_exe": str(result.capture_exe),
        "history_path": str(history_path()),
    }
    if report_path is not None:
        target = Path(report_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report


def default_measure_report_path() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent / "audiolab-measure.json"
    return Path(os.environ.get("APPDATA", Path.home())) / "AudioLab" / "measure.json"
