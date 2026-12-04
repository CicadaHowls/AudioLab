param(
  [switch]$Clean
)
$ErrorActionPreference = "Stop"
$repo = Split-Path -Parent $PSScriptRoot
$venv = Join-Path $repo ".venv"
$py = Join-Path $venv "Scripts\python.exe"
if (-not (Test-Path $py)) { throw "Missing .venv. Run: python -m venv .venv; .\.venv\Scripts\pip install -e .[dev]" }
if ($Clean) {
  Remove-Item -Recurse -Force (Join-Path $repo "build\pyinstaller") -ErrorAction SilentlyContinue
  Remove-Item -Recurse -Force (Join-Path $repo "dist\AudioLab") -ErrorAction SilentlyContinue
}
& $py -m pip install --upgrade pyinstaller | Out-Host
$icon = Join-Path $repo "assets\audiolab.ico"
$args = @(
  "-m","PyInstaller",
  "--noconfirm","--clean",
  "--name","AudioLab",
  "--windowed",
  "--paths", (Join-Path $repo "src"),
  "--add-data", "$(Join-Path $repo 'assets');assets",
  (Join-Path $repo "src\audiolab\__main__.py")
)
if (Test-Path $icon) { $args += @("--icon", $icon) }
& $py @args | Out-Host
Write-Host "Built dist\AudioLab\AudioLab.exe"
