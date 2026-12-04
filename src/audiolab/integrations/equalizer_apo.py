from datetime import datetime
import os
from pathlib import Path
import shutil
from audiolab.models.profile import EqualizerProfile, GRAPHIC_FREQUENCIES, HEADPHONES
from audiolab.services.storage import load_app_settings, save_app_settings

BEGIN_MARKER = "# --- AudioLab managed EQ: START ---"
END_MARKER = "# --- AudioLab managed EQ: END ---"


def remember_config_path(config_path: Path) -> None:
    config_path = Path(config_path)
    settings = load_app_settings()
    settings["equalizer_apo_config"] = str(config_path)
    save_app_settings(settings)


def record_apply(config_path: Path, profile: EqualizerProfile, backup_path: Path | None = None, status: str = "applied") -> dict:
    settings = load_app_settings()
    settings["equalizer_apo_config"] = str(config_path)
    settings["apo_last_applied_profile"] = profile.name
    settings["apo_last_applied_device"] = profile.device_id
    settings["apo_last_applied_at"] = datetime.now().isoformat(timespec="seconds")
    settings["apo_last_apply_status"] = status
    if backup_path is not None:
        settings["apo_last_backup"] = str(backup_path)
    save_app_settings(settings)
    return settings


def discover_apo_install_dir() -> Path | None:
    if os.name != "nt":
        return None
    candidates: list[Path] = []
    try:
        import winreg
        for key_name in (r"SOFTWARE\EqualizerAPO", r"SOFTWARE\WOW6432Node\EqualizerAPO"):
            try:
                with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key_name) as key:
                    for value_name in ("InstallPath", "ConfigPath"):
                        try:
                            value, _ = winreg.QueryValueEx(key, value_name)
                        except OSError:
                            continue
                        p = Path(value)
                        candidates.append(p if p.is_dir() else p.parent)
            except OSError:
                continue
    except ImportError:
        pass
    for env in ("ProgramFiles", "ProgramFiles(x86)"):
        base = os.environ.get(env)
        if base:
            candidates.append(Path(base) / "EqualizerAPO")
    for candidate in candidates:
        if candidate and candidate.exists():
            return candidate
    return None


def discover_apo_editor() -> Path | None:
    install_dir = discover_apo_install_dir()
    if install_dir is None:
        return None
    for name in ("Editor.exe", "Configurator.exe"):
        path = install_dir / name
        if path.is_file():
            return path
    return None


def list_windows_playback_devices() -> list[dict]:
    if os.name != "nt":
        return []
    devices = []
    try:
        import winreg
        root = r"SOFTWARE\Microsoft\Windows\CurrentVersion\MMDevices\Audio\Render"
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, root) as render:
            count = winreg.QueryInfoKey(render)[0]
            for i in range(count):
                try:
                    guid = winreg.EnumKey(render, i)
                except OSError:
                    continue
                props_path = f"{root}\\{guid}\\Properties"
                try:
                    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, props_path) as props:
                        def read(name):
                            try:
                                value, _ = winreg.QueryValueEx(props, name)
                                return str(value).strip()
                            except OSError:
                                return ""
                        friendly = read("{a45c254e-df1c-4efd-8020-67d146a850e0},14")
                        desc = read("{a45c254e-df1c-4efd-8020-67d146a850e0},2")
                        iface = read("{b3f8fa53-0004-438e-9003-51a46e139bfc},6")
                except OSError:
                    continue
                name = friendly or desc or iface
                if not name:
                    continue
                generic = {
                    "headphones", "speakers", "digital audio (hdmi)", "digital audio",
                    "digital output", "digitaloutput", "line", "microphone",
                    "internal aux jack", "nvidia output",
                }
                pattern = ""
                for candidate in (friendly, iface, desc):
                    c = candidate.strip()
                    if c and c.casefold() not in generic:
                        pattern = c
                        break
                if not pattern:
                    pattern = (iface or friendly or desc).strip()
                label = name
                details = [p for p in (desc, iface) if p and p.casefold() != name.casefold()]
                if details:
                    label = f"{name} [{ ' / '.join(dict.fromkeys(details)) }]"
                devices.append({"id": guid, "name": name, "interface": iface, "label": label, "pattern": pattern})
    except Exception:
        return []
    devices.sort(key=lambda d: d["label"].casefold())
    return devices


def get_apo_status() -> dict:
    settings = load_app_settings()
    config = discover_apo_config()
    configured = Path(settings.get("equalizer_apo_config", "")) if settings.get("equalizer_apo_config") else None
    install_dir = discover_apo_install_dir()
    editor = discover_apo_editor()
    status = {
        "config_path": config,
        "configured_path": configured,
        "config_exists": bool(config and config.is_file()),
        "block_present": False,
        "backup_path": Path(settings["apo_last_backup"]) if settings.get("apo_last_backup") else None,
        "last_profile": settings.get("apo_last_applied_profile"),
        "last_device": settings.get("apo_last_applied_device"),
        "last_applied_at": settings.get("apo_last_applied_at"),
        "last_apply_status": settings.get("apo_last_apply_status"),
        "install_dir": install_dir,
        "editor_path": editor,
    }
    if config and config.is_file():
        try:
            text = config.read_text(encoding="utf-8-sig")
            status["block_present"] = BEGIN_MARKER in text and END_MARKER in text
        except OSError:
            status["block_present"] = False
    return status


def _valid_config(path: Path) -> bool:
    return path.name.casefold() == "config.txt" and path.is_file()


def discover_apo_config() -> Path | None:
    """Find the APO main config from saved preference, registry, or standard installs."""
    saved = Path(load_app_settings().get("equalizer_apo_config", ""))
    if _valid_config(saved):
        return saved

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


def resolve_device_pattern(profile: EqualizerProfile) -> str:
    if profile.apo_device_pattern.strip():
        return profile.apo_device_pattern.strip()
    return next((headphone.apo_device_pattern for headphone in HEADPHONES
                 if headphone.id == profile.device_id), "all")


def managed_block(profile: EqualizerProfile) -> str:
    pattern = resolve_device_pattern(profile)
    scope = f"Device: {pattern}\nStage: post-mix\nChannel: all\n"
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


def apply_profile_to_config(profile: EqualizerProfile, config_path: Path) -> Path | None:
    """Back up the APO config once, then atomically update AudioLab's marked block.

    Returns backup path when config was written, or None when the managed block was already up to date.
    """
    config_path = Path(config_path)
    if config_path.name.casefold() != "config.txt":
        raise ValueError("Select Equalizer APO's main config.txt file, not a standalone exported profile.")
    original_bytes = config_path.read_bytes()
    has_bom = original_bytes.startswith(b"\xef\xbb\xbf")
    text = original_bytes.decode("utf-8-sig")
    updated = merge_managed_block(text, profile)
    target = ("\ufeff" + updated) if has_bom else updated
    if target == text if not has_bom else target == original_bytes.decode("utf-8-sig"):
        # Compare normalized text content; BOM presence preserved above.
        pass
    existing_normalized = original_bytes.decode("utf-8-sig")
    if updated == existing_normalized:
        record_apply(config_path, profile, status="unchanged")
        return None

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
    record_apply(config_path, profile, backup_path, status="applied")
    return backup_path
