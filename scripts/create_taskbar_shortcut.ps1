param(
  [string]$Name = "AudioLab"
)
$ErrorActionPreference = "Stop"
$repo = Split-Path -Parent $PSScriptRoot
$pythonw = Join-Path $repo ".venv\Scripts\pythonw.exe"
$python = Join-Path $repo ".venv\Scripts\python.exe"
$target = if (Test-Path $pythonw) { $pythonw } else { $python }
if (-not (Test-Path $target)) { throw "Python not found in .venv. Run: python -m pip install -e .[dev]" }
$icon = Join-Path $repo "assets\audiolab.ico"
$desktop = [Environment]::GetFolderPath("Desktop")
$lnk = Join-Path $desktop "$Name.lnk"
$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut($lnk)
$shortcut.TargetPath = $target
$shortcut.Arguments = "-m audiolab"
$shortcut.WorkingDirectory = $repo
if (Test-Path $icon) { $shortcut.IconLocation = $icon }
$shortcut.Description = "AudioLab Equalizer"
$shortcut.Save()
Write-Host "Created $lnk"
Write-Host "You can pin it by right-clicking the shortcut and choosing Pin to taskbar (or Pin to Start, then taskbar depending on Windows version)."
