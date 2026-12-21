# AudioLab

AudioLab is a Windows desktop equalizer for headphones (starting with SteelSeries Arctis Nova 7 and Sennheiser MOMENTUM 5 Wireless). It uses its own floating-point DSP implementation and a PySide6 interface.

**Current mode (v0.8.1 bridge):** system-wide EQ is applied through an **Equalizer APO** bridge (temporary). The long-term goal is a self-contained native Windows system-wide EQ with no Equalizer APO dependency.

**Linux (Phase 2, in progress):** a native **PipeWire filter-chain backend** is wired into the Linux UI and runs as a systemd user service (`audiolab-eq.service`), with Apply/Bypass, diagnostics, a measured effect check (1 kHz tone through the engine, PASS/FAIL), tone A/B and Live A/B (your EQ vs flat on your own music, switched in place without restarting the engine), seamless in-place Apply, an output device picker with automatic re-apply after a USB replug, "Move playing apps to AudioLab Equalizer", measurement history for the measured check, output-link verification (rolls back if another filter such as EasyEffects intercepts audio) game auto-switch, and Spotify auto-switch (MPRIS: apply a Spotify-tagged or artist-mapped profile while Spotify plays and restore when it stops). The engine response and checks were validated on the Arctis Nova 7; the remaining steps before EasyEffects is retired are listening checks with game/Discord/Spotify/browser, USB replug and logout/login. See [`docs/linux-pipewire-backend.md`](docs/linux-pipewire-backend.md).

## What it does

- **10-band graphic EQ** (+/-12 dB in 0.1 dB steps) with preamp/output gain, Auto headroom, clipping-risk warning, and Bypass/Restore.
- **Advanced parametric EQ** (peaking bands) and a response graph.
- **Live output visualizer (Linux/PipeWire):** a Visualizer page captures the selected output monitor and shows a log-spaced spectrum (60 Hz–16 kHz) with peak hold plus a waveform strip; it pauses automatically when the page or window is hidden.
- **Guided Personalize flow (music-first, not a hearing test):** 9 plain-language questions (sub-bass, bass punch, warmth, vocals, presence, S/T harshness, treble detail, air, overall brightness) with 7-level answers. Creates a conservative starting profile you can fine-tune. Optional gentle tone previews and a built-in reference sample; **Live A/B (your music)** switches YOUR EQ vs flat while your own music plays.
- **Game profile starter (transparent, no live game-audio analysis):** curated offline game/genre recommendations (Competitive FPS, Cinematic, Open-world RPG, Immersive FPS, Horror, Racing/vehicle sim, Survival/sandbox, Action/platformer, Fighting, Rhythm, Strategy/management/sim, MMO/co-op, Party/social, Puzzle/narrative, Balanced). Built-in recommendations include **Fortnite**, **World of Warships**, and **Metro series**. Can scan installed Steam/Epic/Heroic games (files/folders only) to prefill name/exe, or you can pick/browse an exe. Auto-switch is opt-in and matches process name only.
- **Presets / import:** headset presets (including Arctis Nova 7 AutoEQ starting curve) and AutoEQ GraphicEQ.txt / ParametricEQ.txt import.
- **Verification & diagnostics:** Apply to Equalizer APO, measured PASS/FAIL APO effect check (1 kHz tone + loopback), A/B test, measurement history, diagnostics copy/export, stale-test-profile detection/restore.
- **Convenience:** profile save/rename/duplicate/delete/revert, JSON export/import, tray quick actions (profiles/presets/bypass/diagnostics/sound settings), Start with Windows option.

## Windows setup

Install Python 3.11 or newer, then in PowerShell from this folder:

``powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
python -m audiolab
``

Run the tests with python -m pytest.

## Build / shortcut

Create a desktop shortcut (uses packaged exe when present, else .venv):

``powershell
.\scripts\create_taskbar_shortcut.ps1
``

Build native measurement helpers (needed for APO measurement), then build the Windows app:

``powershell
.\native\scripts\configure-dev.ps1
.\native\scripts\build-dev.ps1
.\packaging\build_windows.ps1
``

Output: dist\AudioLab\AudioLab.exe. The build bundles udiolab_capture_diag.exe and udiolab_wasapi_diag.exe into dist\AudioLab\_internal\native.

Headless checks:

``powershell
.\dist\AudioLab\AudioLab.exe --self-check=.\dist\AudioLab\self-check.json
.\dist\AudioLab\AudioLab.exe --measure=.\dist\AudioLab\measure.json
``

## Verify equalization is working

Equalizer APO only affects the output device it is enabled on.

1. In **Equalizer APO Configurator**, enable the exact playback device you use (Arctis Nova 7: 2.4 GHz USB adapter endpoint, not Bluetooth).
2. In Windows **Settings > System > Sound**, set that same device as default output.
3. In AudioLab, pick the correct APO target device, click **Apply to Equalizer APO**, then **Measure APO effect**.

Measurement results are saved to %APPDATA%\AudioLab\measurements.json. If a test is interrupted and a loud/quiet test profile is left active, AudioLab warns and offers restore.

## Notes / limits

- **Game profiles** are starting recommendations based on genre/game name/exe (and optional Steam/Epic/Heroic install detection). They are not generated from live game audio.
- **Auto-switch** matches saved profile executable names against running Windows processes (opt-in). It restores the previous profile when the game closes.
- **Personalize** creates a preference-based starting curve; it is not a hearing test or audiogram.
- Settings/profiles are stored in %APPDATA%\AudioLab\profiles.json.
- Native APO/driver engine is future work (v2 track).
