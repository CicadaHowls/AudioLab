# AudioLab

AudioLab is a Windows desktop equalizer for headphones, starting with the SteelSeries Arctis Nova 7 and Sennheiser MOMENTUM 5 Wireless. It uses its own floating-point DSP implementation and a PySide6 interface. Equalizer APO is an optional, temporary output bridge; AudioLab exports a configuration for review rather than silently changing system audio.

## Architecture

- `ui`: PySide6 window, simple graphic EQ and advanced parametric EQ.
- `models` and `services`: device/profile definitions, persistence, calibration, and game-profile recommendations.
- `dsp`: double-precision biquad filters and an EQ chain, independent of the interface.
- `integrations`: Equalizer APO configuration export. Native Windows audio routing is a later milestone.

The listening calibration plays each short tone at -3 dB, flat, and +3 dB for comparison. Your preference ratings create a conservative starting curve; this does not measure your hearing or produce a clinical audiogram. Choose the target headset as your Windows playback device before calibrating. The game helper creates editable starting profiles by category, including open-world RPG / story immersion. These are genre templates; automatic detection/analysis of a running game's audio is future work and requires per-application Windows capture/routing.

## Windows setup

Install Python 3.11 or newer, then in PowerShell from this folder:

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
python -m audiolab
```

Run the tests with `python -m pytest`.

To create a desktop shortcut you can pin to the taskbar:

```powershell
.\scripts\create_taskbar_shortcut.ps1
```

To build a standalone Windows folder app (requires dev deps + PyInstaller installed by script):

```powershell
.\packaging\build_windows.ps1
```

Output: `dist\AudioLab\AudioLab.exe`.

The shortcut launches the local `.venv` with `-m audiolab` and uses `assets\audiolab.ico`.

## Native system-wide plan

Phase 0 planning docs live in `docs/`:

- `docs/phase0-native-spike.md` - spike scope, candidates, test matrix, go/no-go gate.
- `docs/native-audio-decision.md` - decision record to fill during the spike.
- `docs/phase0-test-report.md` - headset/manual test evidence template.

The shipped v1 target is a self-contained Windows system-wide EQ with no Equalizer APO dependency. The current APO integration is a temporary bridge during migration.

## Current milestone

AudioLab provides the UI, EQ model, local profile persistence, profile recommendations, guided personalization wizard, DSP chain, and Equalizer APO export/application. Advanced EQ shows the combined frequency-response curve for the selected profile. The Apply action looks for the APO main `config.txt` automatically, remembers a path selected manually, creates a backup, changes only the AudioLab-marked section, and scopes the EQ to the selected headset's APO device-name pattern. Optional game switching matches saved profile executable names against running Windows processes and updates the APO config when a match starts; it restores the previous profile after the game closes. This matches process names only and does not analyze live game audio. AudioLab's own DSP engine is not yet inserted into the system audio path.

Settings live in `%APPDATA%\AudioLab\profiles.json` on Windows. Profiles are kept separate by headset and can be edited or saved as new profiles.

Game profiles layer their genre adjustment on the selected listening profile, preserving its preamp and parametric bands. To use automatic game switching, enter the game's executable name when creating a game profile, save the profile, and enable **Auto-switch game EQ**. Switching is opt-in because it can change the EQ on all outputs where Equalizer APO is enabled.
