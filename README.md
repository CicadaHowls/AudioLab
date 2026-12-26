# AudioLab

AudioLab is a desktop equalizer for headphones (starting with SteelSeries Arctis Nova 7 and Sennheiser MOMENTUM 5 Wireless). It uses its own floating-point DSP implementation and a PySide6 interface. It runs on Windows (Equalizer APO bridge today) and on Linux (native PipeWire engine, v0.9.0).

**Windows mode (bridge):** system-wide EQ is applied through an **Equalizer APO** bridge (temporary). The long-term goal is a self-contained native Windows system-wide EQ with no Equalizer APO dependency.

**Linux (Phase 2 complete, v0.9.0):** a native **PipeWire filter-chain backend** is wired into the Linux UI and runs as a systemd user service (`audiolab-eq.service`), with Apply/Bypass, diagnostics, a measured effect check (1 kHz tone through the engine, PASS/FAIL), tone A/B and Live A/B (your EQ vs flat on your own music, switched in place without restarting the engine), seamless in-place Apply, an output device picker with automatic re-apply after a USB replug, "Move playing apps to AudioLab Equalizer", measurement history for the measured check, output-link verification (rolls back if another filter such as EasyEffects intercepts audio), game auto-switch with focus-first shared rules, and Spotify auto-switch (MPRIS: apply a Spotify-tagged or artist-mapped profile while Spotify plays and restore when it stops). Validated on the Arctis Nova 7: measured response, Live A/B, game/Discord/Spotify/browser listening checks, USB dongle replug and logout/login restart; EasyEffects is retired. See [`docs/linux-pipewire-backend.md`](docs/linux-pipewire-backend.md).

## What it does

- **10-band graphic EQ** (+/-12 dB in 0.1 dB steps) with preamp/output gain, Auto headroom, clipping-risk warning, and Bypass/Restore.
- **Advanced parametric EQ** (peaking bands) and a response graph.
- **Live output visualizer (Linux/PipeWire):** a Visualizer page captures the selected output monitor (After EQ, or Before EQ at AudioLab's input) and shows a log-spaced spectrum (60 Hz–16 kHz) with a dBFS axis, peak hold, time-based smoothing/decay that looks the same at any frame rate, and a waveform strip. **Float on top** opens a small always-on-top copy so the spectrum stays visible over other apps; capture pauses automatically when both the page and the floating view are hidden.
- **Guided Personalize flow (music-first, not a hearing test):** 9 plain-language questions (sub-bass, bass punch, warmth, vocals, presence, S/T harshness, treble detail, air, overall brightness) with 7-level answers. Creates a conservative starting profile you can fine-tune. Optional gentle tone previews and a built-in reference sample; **Live A/B (your music)** switches YOUR EQ vs flat while your own music plays.
- **Game profile starter (transparent, no live game-audio analysis):** curated offline game/genre recommendations (Competitive FPS, Cinematic, Open-world RPG, Immersive FPS, Horror, Racing/vehicle sim, Survival/sandbox, Action/platformer, Fighting, Rhythm, Strategy/management/sim, MMO/co-op, Party/social, Puzzle/narrative, Balanced). Built-in recommendations include **Fortnite**, **World of Warships**, and **Metro series**. Can scan installed Steam/Epic/Heroic games (files/folders only) to prefill name/exe, or you can pick/browse an exe. Auto-switch is opt-in and matches process name only.
- **Presets / import:** headset presets (including Arctis Nova 7 AutoEQ starting curve) and AutoEQ GraphicEQ.txt / ParametricEQ.txt import.
- **Verification & diagnostics:** Apply to Equalizer APO, measured PASS/FAIL APO effect check (1 kHz tone + loopback), A/B test, measurement history, diagnostics copy/export, stale-test-profile detection/restore.
- **Convenience:** profile save/rename/duplicate/delete/revert, JSON export/import, tray quick actions (profiles/presets/bypass/diagnostics/sound settings), Start with Windows option.

## Linux setup (native PipeWire engine)

AudioLab's Linux backend renders profiles as a PipeWire filter-chain engine hosted by the systemd **user** service `audiolab-eq.service` (no root daemon, no EasyEffects). Tested on Fedora 45 KDE (PipeWire 1.6.12). Needs `pipewire`, `wpctl`, `systemctl`, Python 3.11+ and PySide6.

```bash
git clone https://github.com/CicadaHowls/AudioLab.git ~/Projects/AudioLab
cd ~/Projects/AudioLab
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
PYTHONPATH=src .venv/bin/python -m audiolab
```

1. Pick your headset and a profile, then click **Apply to PipeWire**. This starts the engine, makes AudioLab's sink the default and enables `audiolab-eq.service` so the EQ survives logout/login. **Bypass** stops the engine and restores the previous default sink.
2. Optional desktop entry: create `~/.local/share/applications/audiolab.desktop` with `Type=Application`, `Name=AudioLab`, `Icon=audiolab` and `Exec=env PYTHONPATH=/path/to/AudioLab/src /path/to/AudioLab/.venv/bin/python -m audiolab` (add `StartupWMClass=audiolab`).
3. KDE Wayland focus bridge for game rules:
   ```bash
   bash scripts/install_audiolab_focus_kwin.sh --apply
   ```
   This installs and enables the KWin script that feeds the focused window (PID, class, title) to AudioLab's `org.audiolab.Focus` D-Bus service; AudioLab writes the fresh cache to `~/.config/AudioLab/focus.json`.
4. Verify: `systemctl --user is-active audiolab-eq.service`, `wpctl status | grep audiolab` (default sink is `audiolab.eq_input`, output `audiolab.eq_output` feeds the headset), and AudioLab's **Measure effect (tone)** should report PASS.
5. CLI: `PYTHONPATH=src .venv/bin/python -m audiolab.integrations.pipewire {status,diagnose,apply,bypass,verify,devices,move-streams}`.

### Update (Linux)

```bash
bash scripts/upgrade_audiolab.sh --dry-run   # preview
bash scripts/upgrade_audiolab.sh
```

The script fast-forwards the checkout (`git pull --ff-only`; refuses to pull when you have uncommitted changes), refreshes `.venv` only when `pyproject.toml` changed (or with `--install`), runs the offscreen test suite, and restarts the running AudioLab UI with a clean desktop-session environment. It never uses sudo and never stops the EQ engine (`audiolab-eq.service`); if tests fail the running UI is left alone. Options: `--skip-pull`, `--skip-tests`, `--no-restart`; the UI log is written to `~/.local/state/audiolab/ui.log`.

Config lives in `~/.config/AudioLab/` (`profiles.json`, `game_rules.json`, `focus.json`, `pipewire/`). If another AudioLab window or an editor changes `profiles.json` while this window is open, saving still merges only the profile you changed instead of overwriting the rest of the file. The engine keeps its log bounded by rotating a large `engine.log` to `engine.log.1` / `.2`, and Troubleshooting shows an **Engine check** warning (with the existing **Re-apply current profile** button as the repair action) when the running engine's nodes, output link, default sink or service state drift from what was applied. The World of Warships game rule matches the game executable (`WorldOfWarships.exe`, `WorldOfWarships64.exe`), the exact window title `World of Warships` and Wine window classes, with Steam app ID 552990 as a fallback, so it works whether WoWs is launched through Lutris/Wargaming Game Center or Steam.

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
- **Auto-switch** is opt-in. On Windows it matches saved profile executable names against running processes and restores the previous profile when the game closes. On Linux game rules match the focused window (title/WM class) and/or running executable/Steam app ID, with priority: focused game > Spotify playing > background game > base profile.
- **Personalize** creates a preference-based starting curve; it is not a hearing test or audiogram.
- Settings/profiles are stored in %APPDATA%\AudioLab\profiles.json on Windows and `~/.config/AudioLab/` on Linux.
- Native APO/driver engine is future work (v2 track).
- Linux engine limits: stereo only (2 channels, FL/FR); tone A/B and the measured check restart the engine between phases; stream targets are not moved automatically on Apply (use **Move playing apps**); Spotify artist matching is exact and not word/region-aware.
