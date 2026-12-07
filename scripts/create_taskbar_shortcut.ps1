param(
  [string]$Name = "AudioLab",
  [ValidateSet("auto", "packaged", "dev")]
  [string]$Target = "auto"
)
$ErrorActionPreference = "Stop"
$repo = Split-Path -Parent $PSScriptRoot
$packaged = Join-Path $repo "dist\AudioLab\AudioLab.exe"
$usePackaged = $Target -eq "packaged" -or ($Target -eq "auto" -and (Test-Path $packaged))

if ($usePackaged) {
  if (-not (Test-Path $packaged)) {
    throw "Packaged app not found at $packaged. Run: .\packaging\build_windows.ps1"
  }
  $targetPath = $packaged
  $arguments = ""
  $workingDirectory = Split-Path $packaged
} else {
  $pythonw = Join-Path $repo ".venv\Scripts\pythonw.exe"
  $python = Join-Path $repo ".venv\Scripts\python.exe"
  $targetPath = if (Test-Path $pythonw) { $pythonw } else { $python }
  if (-not (Test-Path $targetPath)) { throw "Python not found in .venv. Run: python -m pip install -e .[dev]" }
  $arguments = "-m audiolab"
  $workingDirectory = $repo
}

$icon = Join-Path $repo "assets\audiolab.ico"
$desktop = [Environment]::GetFolderPath("Desktop")
$lnk = Join-Path $desktop "$Name.lnk"
$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut($lnk)
$shortcut.TargetPath = $targetPath
$shortcut.Arguments = $arguments
$shortcut.WorkingDirectory = $workingDirectory
if (Test-Path $icon) { $shortcut.IconLocation = $icon }
$shortcut.Description = "AudioLab Equalizer"
$shortcut.Save()
Write-Host "Created $lnk"
Write-Host "Target: $targetPath $arguments"
Write-Host "You can pin it by right-clicking the shortcut and choosing Pin to taskbar (or Pin to Start, then taskbar depending on Windows version)."
