from datetime import datetime
import json
import os
from pathlib import Path
import shutil
from audiolab.models.profile import EqualizerProfile, GRAPHIC_FREQUENCIES

BEGIN_MARKER = "# --- AudioLab managed EQ: START ---"
END_MARKER = "# --- AudioLab managed EQ: END ---"


def _settings_path() -> Path:
    appdata = Path(os.environ.get("APPDATA", Path.home() / ".config"))
    return appdata / "AudioLab" / "settings.json"


def remember_config_path(config_path: Path) -> None:
    config_path = Path(config_path)
    settings_path = _settings_path()
    try:
        settings = json.loads(settings_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        settings = {}
    if not isinstance(settings, dict):
        settings = {}
    settings["equalizer_apo_config"] = str(config_path)
    settings_path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = settings_path.with_suffix(".tmp")
    temp_path.write_text(json.dumps(settings, indent=2), encoding="utf-8")
    os.replace(temp_path, settings_path)


def _valid_config(path: Path) -> bool:
    return path.name.casefold() == "config.txt" and path.is_file()


def discover_apo_config() -> Path | None:
    """Find the APO main config from saved preference, registry, or standard installs."""
    settings_path = _settings_path()
    try:
        settings = json.loads(settings_path.read_text(encoding="utf-8"))
        if isinstance(settings, dict):
            saved = Path(settings.get("equalizer_apo_config", ""))
            if _valid_config(saved):
                return saved
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        pass

    candidates: list[Path] = []
    if os.name == "nt":
        try:
            import winreg
            registry_keys = (
                r"SOFTWARE\EqualizerAPO",
                r"SOFTWARE\WOW6432Node\EqualizerAPO",
            )
            for key_name in registry_keys:
                try:
                    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key_name) as key:
                        value, _ = winreg.QueryValueEx(key, "ConfigPath")
                    location = Path(value)
                    candidates.append(location if location.name.casefold() == "config.txt"
                                      else location / "config.txt")
                except OSError:
                    continue
        except ImportError:
            pass
        for program_files in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)")):
            if program_files:
                candidates.append(Path(program_files) / "EqualizerAPO" / "config" / "config.txt")
    return next((path for path in candidates if _valid_config(path)), None)


def render_config(profile: EqualizerProfile) -> str:
    lines = [f"# AudioLab profile: {profile.name}", "# Review before importing into Equalizer APO.",
             f"Preamp: {profile.preamp_db:.2f} dB"]
    for frequency, gain in zip(GRAPHIC_FREQUENCIES, profile.graphic_gains):
        if gain:
            lines.append(f"Filter: ON PK Fc {frequency} Hz Gain {gain:.2f} dB Q 1.4")
    for band in profile.parametric_bands:
        if band.enabled and band.gain_db:
            lines.append(f"Filter: ON PK Fc {band.frequency:g} Hz Gain {band.gain_db:.2f} dB Q {band.q:g}")
    return "\n".join(lines) + "\n"


def export_config(profile: EqualizerProfile, path: Path) -> None:
    path.write_text(render_config(profile), encoding="utf-8")


def managed_block(profile: EqualizerProfile) -> str:
    scope = "Device: all\nStage: post-mix\nChannel: all\n"
    return f"{BEGIN_MARKER}\n{scope}{render_config(profile).rstrip()}\n{END_MARKER}"


def merge_managed_block(config_text: str, profile: EqualizerProfile) -> str:
    """Replace AudioLab's block while preserving all other APO configuration."""
    start = config_text.find(BEGIN_MARKER)
    end = config_text.find(END_MARKER)
    if (start == -1) != (end == -1):
        raise ValueError("The config has an incomplete AudioLab marker block; edit it manually before applying.")
    block = managed_block(profile)
    if start == -1:
        separator = "" if not config_text or config_text.endswith(("\n", "\r")) else "\n"
        return f"{config_text}{separator}{block}\n"
    if end < start:
        raise ValueError("AudioLab config markers are out of order; edit them manually before applying.")
    end += len(END_MARKER)
    return f"{config_text[:start]}{block}{config_text[end:]}"


def apply_profile_to_config(profile: EqualizerProfile, config_path: Path) -> Path:
    """Back up the APO config once, then atomically update AudioLab's marked block."""
    config_path = Path(config_path)
    if config_path.name.casefold() != "config.txt":
        raise ValueError("Select Equalizer APO's main config.txt file, not a standalone exported profile.")
    original_bytes = config_path.read_bytes()
    has_bom = original_bytes.startswith(b"\xef\xbb\xbf")
    text = original_bytes.decode("utf-8-sig")
    updated = merge_managed_block(text, profile)

    backup_path = config_path.with_name(config_path.name + ".audiolab-backup")
    if BEGIN_MARKER not in text and backup_path.exists():
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        backup_path = config_path.with_name(config_path.name + f".audiolab-backup-{stamp}")
    if not backup_path.exists():
        shutil.copy2(config_path, backup_path)

    if has_bom:
        updated = "\ufeff" + updated
    temp_path = config_path.with_name(config_path.name + ".audiolab.tmp")
    try:
        temp_path.write_text(updated, encoding="utf-8", newline="")
        os.replace(temp_path, config_path)
    finally:
        if temp_path.exists():
            temp_path.unlink()
    return backup_path
