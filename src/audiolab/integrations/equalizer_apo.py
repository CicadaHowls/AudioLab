from datetime import datetime
import os
import time
from pathlib import Path
import shutil
from audiolab.models.profile import EqualizerProfile, GRAPHIC_FREQUENCIES, HEADPHONES
from audiolab.services.storage import load_app_settings, save_app_settings

BEGIN_MARKER = "# --- AudioLab managed EQ: START ---"
END_MARKER = "# --- AudioLab managed EQ: END ---"
INCLUDE_BEGIN_MARKER = "# --- AudioLab managed include: START ---"
INCLUDE_END_MARKER = "# --- AudioLab managed include: END ---"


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
                try:
                    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, f"{root}\\{guid}") as device_key:
                        state = int(winreg.QueryValueEx(device_key, "DeviceState")[0])
                except (OSError, ValueError):
                    state = 0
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
                devices.append({"id": guid, "name": name, "interface": iface, "label": label,
                                "pattern": pattern, "state": state})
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
    include_path = managed_include_path(config) if config else None
    status = {
        "config_path": config,
        "configured_path": configured,
        "config_exists": bool(config and config.is_file()),
        "block_present": False,
        "include_present": False,
        "managed_file_present": bool(include_path and include_path.is_file()),
        "managed_file_path": include_path,
        "backup_path": Path(settings["apo_last_backup"]) if settings.get("apo_last_backup") else None,
        "last_profile": settings.get("apo_last_applied_profile"),
        "last_device": settings.get("apo_last_applied_device"),
        "last_applied_at": settings.get("apo_last_applied_at"),
        "last_apply_status": settings.get("apo_last_apply_status"),
        "install_dir": install_dir,
        "editor_path": editor,
        "apo_installed": bool(install_dir or config),
    }
    if config and config.is_file():
        try:
            text = config.read_text(encoding="utf-8-sig")
            status["block_present"] = BEGIN_MARKER in text and END_MARKER in text
            status["include_present"] = INCLUDE_BEGIN_MARKER in text and INCLUDE_END_MARKER in text
        except OSError:
            status["block_present"] = False
            status["include_present"] = False
    return status


def diagnose_profile(profile: EqualizerProfile) -> dict:
    status = get_apo_status()
    pattern = resolve_device_pattern(profile)
    devices = list_windows_playback_devices()
    matches = []
    pat = pattern.casefold()
    for d in devices:
        hay = " ".join([d.get("name", ""), d.get("interface", ""), d.get("label", ""), d.get("pattern", "")]).casefold()
        if pat and pat != "all" and (pat in hay or hay in pat):
            matches.append(d)
    checks = []
    checks.append(("Equalizer APO installed/found", bool(status["apo_installed"]), "Install Equalizer APO and run Configurator for your device." if not status["apo_installed"] else ""))
    checks.append(("APO config found", bool(status["config_exists"]), "Click Apply/Locate config.txt." if not status["config_exists"] else str(status["config_path"])))
    checks.append(("AudioLab include present in config", bool(status["include_present"]), "Click Apply to Equalizer APO to insert the managed include block." if not status["include_present"] else ""))
    checks.append(("Managed EQ file present", bool(status["managed_file_present"]), "Click Apply to Equalizer APO to write the managed file." if not status["managed_file_present"] else str(status["managed_file_path"])))
    if pat == "all":
        checks.append(("Device target specific", False, "Target is 'all'. Select a specific output device to avoid unexpected changes."))
    else:
        checks.append(("Target matches a current playback device", bool(matches), f"No current playback device matched '{pattern}'. Pick the device from the dropdown or adjust the pattern." if not matches else ", ".join(m.get("label", m.get("name", "")) for m in matches[:3])))
    checks.append(("Last apply status", status.get("last_apply_status") in {"applied", "unchanged"}, f"Last status: {status.get('last_apply_status') or 'never applied'}. Click Apply to Equalizer APO."))
    ok = all(bool(c[1]) for c in checks)
    return {
        "ok": ok,
        "pattern": pattern,
        "status": status,
        "matches": matches,
        "checks": checks,
    }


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


def managed_include_path(config_path: Path) -> Path:
    return Path(config_path).parent / "AudioLab" / "audiolab-managed.txt"


def _path_for_apo_config(config_path: Path, target: Path) -> str:
    try:
        rel = target.resolve().relative_to(Path(config_path).resolve().parent)
        return rel.as_posix()
    except Exception:
        return str(target.resolve())


def managed_include_block(config_path: Path, include_path: Path | None = None) -> str:
    include_path = include_path or managed_include_path(config_path)
    include_ref = _path_for_apo_config(config_path, include_path)
    return f"{INCLUDE_BEGIN_MARKER}\nInclude: {include_ref}\n{INCLUDE_END_MARKER}"


def merge_managed_include(config_text: str, config_path: Path, include_path: Path | None = None) -> str:
    start = config_text.find(INCLUDE_BEGIN_MARKER)
    end = config_text.find(INCLUDE_END_MARKER)
    if (start == -1) != (end == -1):
        raise ValueError("The config has an incomplete AudioLab include marker block; edit it manually before applying.")
    block = managed_include_block(config_path, include_path)
    if start == -1:
        separator = "" if not config_text or config_text.endswith(("\n", "\r")) else "\n"
        return f"{config_text}{separator}{block}\n"
    if end < start:
        raise ValueError("AudioLab include markers are out of order; edit them manually before applying.")
    end += len(INCLUDE_END_MARKER)
    return f"{config_text[:start]}{block}{config_text[end:]}"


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


def _atomic_write_text(path: Path, content: str, *, encoding: str = "utf-8", newline: str = "", attempts: int = 6, delay: float = 0.08) -> None:
    path = Path(path)
    last_error: Exception | None = None
    for attempt in range(attempts):
        tmp = path.with_name(f"{path.name}.{os.getpid()}.{attempt}.tmp")
        try:
            tmp.write_text(content, encoding=encoding, newline=newline)
            os.replace(tmp, path)
            return
        except PermissionError as error:
            last_error = error
            try:
                if tmp.exists():
                    tmp.unlink()
            except OSError:
                pass
            if attempt < attempts - 1:
                time.sleep(delay * (attempt + 1))
        finally:
            try:
                if tmp.exists():
                    tmp.unlink()
            except OSError:
                pass
    if last_error is not None:
        raise last_error


def apply_profile_to_config(profile: EqualizerProfile, config_path: Path) -> Path | None:
    """Back up APO config once, write AudioLab-managed include file, and update only AudioLab markers.

    Returns backup path when config or managed include file changed, or None when already up to date.
    """
    config_path = Path(config_path)
    if config_path.name.casefold() != "config.txt":
        raise ValueError("Select Equalizer APO's main config.txt file, not a standalone exported profile.")
    original_bytes = config_path.read_bytes()
    has_bom = original_bytes.startswith(b"\xef\xbb\xbf")
    text = original_bytes.decode("utf-8-sig")

    include_path = managed_include_path(config_path)
    block = managed_block(profile)
    include_path.parent.mkdir(parents=True, exist_ok=True)
    existing_block = include_path.read_text(encoding="utf-8-sig") if include_path.is_file() else None

    # Migrate legacy inline block to include-based layout while preserving other config.
    updated = text
    if BEGIN_MARKER in updated or END_MARKER in updated:
        # Remove old inline managed block; merge_managed_block handles validation.
        start = updated.find(BEGIN_MARKER)
        end = updated.find(END_MARKER)
        if (start == -1) != (end == -1):
            raise ValueError("The config has an incomplete AudioLab marker block; edit it manually before applying.")
        if start != -1:
            if end < start:
                raise ValueError("AudioLab config markers are out of order; edit them manually before applying.")
            end += len(END_MARKER)
            updated = f"{updated[:start].rstrip()}\n{updated[end:].lstrip()}" if updated[:start].strip() or updated[end:].strip() else ""
    updated = merge_managed_include(updated, config_path, include_path)

    config_changed = updated != text
    include_changed = existing_block != block + "\n"
    if not config_changed and not include_changed:
        record_apply(config_path, profile, status="unchanged")
        return None

    backup_path = config_path.with_name(config_path.name + ".audiolab-backup")
    had_managed_markers = BEGIN_MARKER in text or END_MARKER in text or INCLUDE_BEGIN_MARKER in text or INCLUDE_END_MARKER in text
    if not had_managed_markers and backup_path.exists():
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        backup_path = config_path.with_name(config_path.name + f".audiolab-backup-{stamp}")
    if config_changed and not backup_path.exists():
        shutil.copy2(config_path, backup_path)

    if include_changed:
        _atomic_write_text(include_path, block + "\n", encoding="utf-8", newline="")

    # Touch config when include changes too; some APO setups reload more reliably on config.txt changes.
    if config_changed or include_changed:
        _atomic_write_text(config_path, ("\ufeff" + updated) if has_bom else updated, encoding="utf-8", newline="")

    record_apply(config_path, profile, backup_path if backup_path.exists() else None, status="applied")
    return backup_path if backup_path.exists() else config_path
