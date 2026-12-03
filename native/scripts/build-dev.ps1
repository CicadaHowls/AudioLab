param(
  [string]$BuildDir = "build/native",
  [string]$Config = "Release",
  [string]$CMakeExe = ""
)

$ErrorActionPreference = "Stop"
$root = Resolve-Path (Join-Path $PSScriptRoot "..\..")
$build = Join-Path $root $BuildDir

if (-not $CMakeExe) {
  $cmd = Get-Command cmake -ErrorAction SilentlyContinue
  if ($cmd) { $CMakeExe = $cmd.Source }
}
if (-not $CMakeExe) {
  $vsCMake = "C:\Program Files\Microsoft Visual Studio\2022\Community\Common7\IDE\CommonExtensions\Microsoft\CMake\CMake\bin\cmake.exe"
  if (Test-Path $vsCMake) { $CMakeExe = $vsCMake }
}
if (-not $CMakeExe) { throw "cmake not found. Install CMake or pass -CMakeExe." }

Write-Host "Building native prototype..."
& $CMakeExe --build $build --config $Config
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }