import os
import sys
from pathlib import Path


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
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    target = pythonw if pythonw.exists() else Path(sys.executable)
    repo = Path(__file__).resolve().parents[3]
    icon = repo / "assets" / "audiolab.ico"
    # Use PowerShell + WScript.Shell to avoid extra dependencies.
    import subprocess
    script = f"""
$WshShell = New-Object -ComObject WScript.Shell
$Shortcut = $WshShell.CreateShortcut('{str(path).replace("'", "''")}')
$Shortcut.TargetPath = '{str(target).replace("'", "''")}'
$Shortcut.Arguments = '-m audiolab'
$Shortcut.WorkingDirectory = '{str(repo).replace("'", "''")}'
$Shortcut.Description = 'AudioLab Equalizer'
{f"$Shortcut.IconLocation = '{str(icon).replace("'", "''")}'" if icon.exists() else ''}
$Shortcut.Save()
"""
    subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script], check=True, capture_output=True, text=True)
    return path
