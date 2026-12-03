param(
  [string]$BuildDir = "build/native",
  [string]$Generator = "",
  [string]$CMakeExe = "",
  [string]$NinjaExe = ""
)

$ErrorActionPreference = "Stop"
$root = Resolve-Path (Join-Path $PSScriptRoot "..\..")
$native = Join-Path $root "native"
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

if (-not $NinjaExe) {
  $vsNinja = "C:\Program Files\Microsoft Visual Studio\2022\Community\Common7\IDE\CommonExtensions\Microsoft\CMake\Ninja\ninja.exe"
  if (Test-Path $vsNinja) { $NinjaExe = $vsNinja }
}

$args = @("-S", $native, "-B", $build)
if ($Generator) {
  $args += @("-G", $Generator)
  if ($Generator -eq "Ninja" -and $NinjaExe) { $args += "-DCMAKE_MAKE_PROGRAM=$NinjaExe" }
}

Write-Host "Configuring native prototype with $CMakeExe..."
& $CMakeExe @args
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
Write-Host "Build with: $CMakeExe --build $build --config Release"