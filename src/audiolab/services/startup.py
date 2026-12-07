import os
import sys
from pathlib import Path


def _runtime_root() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[3]


def _bundle_asset(name: str) -> Path | None:
    candidates: list[Path] = []
    bundle_root = getattr(sys, "_MEIPASS", "")
    if getattr(sys, "frozen", False) and bundle_root:
        candidates.append(Path(bundle_root) / "assets" / name)
    candidates.append(_runtime_root() / "assets" / name)
    candidates.append(Path(__file__).resolve().parents[3] / "assets" / name)
    return next((path for path in candidates if path.exists()), None)


def startup_shortcut_path() -> Path:
    appdata = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    return appdata / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" / "AudioLab.lnk"


def is_startup_enabled() -> bool:
    return startup_shortcut_path().exists()


def set_startup_enabled(enabled: bool) -> Path:
    path = startup_shortcut_path()
    if not enabled:
        path.unlink(missing_ok=True)
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    frozen = getattr(sys, "frozen", False)
    if frozen:
        target = Path(sys.executable)
        arguments = ""
    else:
        pythonw = Path(sys.executable).with_name("pythonw.exe")
        target = pythonw if pythonw.exists() else Path(sys.executable)
        arguments = "-m audiolab"
    root = _runtime_root()
    icon = _bundle_asset("audiolab.ico")
    # Use PowerShell + WScript.Shell to avoid extra dependencies.
    import subprocess
    script = f"""
$WshShell = New-Object -ComObject WScript.Shell
$Shortcut = $WshShell.CreateShortcut('{str(path).replace("'", "''")}')
$Shortcut.TargetPath = '{str(target).replace("'", "''")}'
$Shortcut.Arguments = '{arguments}'
$Shortcut.WorkingDirectory = '{str(root).replace("'", "''")}'
$Shortcut.Description = 'AudioLab Equalizer'
{f"$Shortcut.IconLocation = '{str(icon).replace("'", "''")}'" if icon else ''}
$Shortcut.Save()
"""
    subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script], check=True, capture_output=True, text=True)
    return path
