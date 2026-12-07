param(
  [switch]$Clean
)
$ErrorActionPreference = "Stop"
$repo = Split-Path -Parent $PSScriptRoot
$venv = Join-Path $repo ".venv"
$py = Join-Path $venv "Scripts\python.exe"
if (-not (Test-Path $py)) { throw "Missing .venv. Run: python -m venv .venv; .\.venv\Scripts\pip install -e .[dev]" }

$nativeNames = @("audiolab_capture_diag", "audiolab_wasapi_diag")
$nativeBins = @()
foreach ($name in $nativeNames) {
  $bin = Join-Path $repo "build\native\$name.exe"
  if (-not (Test-Path $bin)) {
    throw "Missing native helper: $bin`n`nBuild the helpers first:`n  .\native\scripts\configure-dev.ps1`n  .\native\scripts\build-dev.ps1"
  }
  $nativeBins += $bin
}

$running = Get-Process -Name "AudioLab" -ErrorAction SilentlyContinue | Where-Object {
  $_.Path -and $_.Path.StartsWith((Join-Path $repo "dist"), [StringComparison]::OrdinalIgnoreCase)
}
if ($running) {
  $ids = ($running | ForEach-Object { $_.Id }) -join ', '
  throw "Close the packaged AudioLab before rebuilding so its files are not locked.`nRunning: $ids"
}

if ($Clean) {
  Remove-Item -Recurse -Force (Join-Path $repo "build\pyinstaller") -ErrorAction SilentlyContinue
  Remove-Item -Recurse -Force (Join-Path $repo "dist\AudioLab") -ErrorAction SilentlyContinue
}
& $py -m pip install --upgrade pyinstaller | Out-Host
$icon = Join-Path $repo "assets\audiolab.ico"
$pyInstallerArgs = @(
  "-m","PyInstaller",
  "--noconfirm","--clean",
  "--name","AudioLab",
  "--windowed",
  "--paths", (Join-Path $repo "src"),
  "--add-data", "$(Join-Path $repo 'assets');assets"
)
foreach ($bin in $nativeBins) {
  $pyInstallerArgs += @("--add-binary", "$bin;native")
}
$pyInstallerArgs += (Join-Path $repo "src\audiolab\__main__.py")
if (Test-Path $icon) { $pyInstallerArgs += @("--icon", $icon) }
& $py @pyInstallerArgs | Out-Host
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed with exit code $LASTEXITCODE. See the output above." }

$bundleCandidates = @(
  (Join-Path $repo "dist\AudioLab\_internal\native"),
  (Join-Path $repo "dist\AudioLab\native")
)
$bundleNative = $bundleCandidates | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $bundleNative) { throw "Build finished but the native helper folder was not bundled." }
foreach ($name in $nativeNames) {
  $bundled = Join-Path $bundleNative "$name.exe"
  if (-not (Test-Path $bundled)) { throw "Build finished but $bundled is missing." }
}
Write-Host "Built dist\AudioLab\AudioLab.exe"
Write-Host "Bundled native helpers: $bundleNative"
