# Changelog

## 0.9.1 - 2026-12-21 (Linux hotfix: cold-boot startup race)

### Fixed
- `audiolab-eq.service` now runs a non-fatal `ExecStartPre` readiness wait (up to ~8 s) for the session PipeWire and WirePlumber daemons (`pw-cli info 0` + `wpctl status`) before launching its own `pipewire -c` filter-chain instance. On a cold boot the engine, `pipewire.service` and `wireplumber.service` started in the same second; the session graph wedged (all nodes stayed `suspended`, streams never negotiated, `wpctl status` stopped answering) and the desktop was silent until the PipeWire stack and the engine were restarted. The guard is written on the next Apply / in-place update; existing installs can also regenerate the unit with `render_service_unit`.
- Docs: "No sound after login" troubleshooting steps in `docs/linux-pipewire-backend.md`.

## 0.9.0 - 2026-12-20 (Linux Phase 2: native PipeWire engine)

### Added
- Native PipeWire EQ backend (`audiolab.integrations.pipewire`) for Linux: renders AudioLab profiles (graphic/parametric bands + preamp) as a standalone `libpipewire-module-filter-chain` config, publishes the "AudioLab Equalizer" sink and pins the engine output to the real device. No root daemon, no Equalizer APO, no EasyEffects dependency.
- systemd user service (`audiolab-eq.service`) hosts the engine: enabled on Apply so EQ survives logout/login, `Restart=on-failure`, and a `poststart` hook that restores AudioLab's sink as default after login or a crash restart.
- Linux UI path: **Apply to PipeWire**, Bypass/Restore through the engine, A/B tests through the engine, auto-apply, game auto-switch using `/proc` process names, periodic status refresh, diagnostics/export, and a Troubleshooting engine box (open engine folder, re-apply current profile, output device picker, move playing apps).
- **Output device picker** in the engine box: pick the device AudioLab plays to (description shown, sink name in the tooltip) with a Refresh button; choosing a device while the engine is running moves the EQ output there immediately, otherwise the choice is used at the next Apply.
- **USB replug auto-recovery**: when the running engine's output device disappears (e.g. the Arctis dongle is unplugged) Status warns and nothing is re-applied; when the device comes back, AudioLab automatically re-applies the engine's running profile to it (retrying on later status checks if that fails).
- **Move playing apps to AudioLab Equalizer**: re-routes streams still linked to another sink (an old Easy Effects sink, HDMI, ...) through AudioLab's EQ sink via `pactl move-sink-input` (with a `pw-link` fallback for PipeWire-native streams) and confirms each move actually took effect before reporting it.
- **Seamless Apply in place**: normal Apply / profile changes update the running engine's band gains with `pw-cli` (and compensate preamp changes through the playback stream volume) instead of restarting the service, when the output target and band layout are the same. All 10 graphic bands are now always rendered (including 0 dB) so the layout is stable; changes that need a different layout (e.g. enabling a parametric band) still restart the engine.
- **Startup sync**: opening AudioLab while the engine is running loads the engine's actual profile into the editor instead of a flat default.
- **Measured-check history on Linux**: "Measure effect (tone)" results are saved to the measurement history, the "Measurement history" button is available on Linux, and the Status line shows the last result for the current output device.
- **Spotify auto-switch (Linux, MPRIS)**: "Auto-switch EQ for Spotify" (Options) applies the profile tagged as the Spotify profile while Spotify is playing and restores the previous profile when it stops. Profiles can also list `spotify_artists` so an artist match wins over the plain tag. Tags are edited in Troubleshooting > AudioLab PipeWire engine and saved with the profile. Playback is read over the session D-Bus with `busctl` (no playerctl/network/account); game profiles keep priority and switching pauses during A/B, measurement, bypass or device recovery, using the same in-place apply path as normal Apply.
- **0.1 dB band sliders**: the 10-band graphic EQ sliders now move in 0.1 dB steps (Page Up/Down = 1 dB) and show profile gains to one decimal, so fractional gains (e.g. 0.5, 0.3 dB) load and save exactly instead of being rounded to whole dB by the UI. Loading a profile into the sliders no longer fires the change handler (so no spurious auto-apply). Tests: 188 (added a fractional-gain slider test).
- Linux **A/B tests that actually change the sound**: "A/B test sound (obvious)" plays 3 s 1 kHz tones through the engine alternating LOUD (+12 dB @ 1 kHz) and QUIET (-12 dB @ 1 kHz) test profiles for 4 rounds; "Live A/B (your music)" alternates the running engine between YOUR EQ and FLAT every 5 s. Both show their state in a banner in the Status box (visible on every tab) and in the Status pill, restore the engine's previously applied profile when stopped or finished, and require the engine to be running.
- Live A/B switches the running engine **in place** (`set_running_eq`, via `pw-cli` control params on the live sink: `band_N:Gain`), so the music keeps playing with no restart and no gap; the engine preamp is cancelled for FLAT by scaling the playback stream volume, so YOUR EQ and FLAT are loudness-matched. Falls back to a restarting apply when `pw-cli`/controls are unavailable.
- Linux **measured check** ("Measure effect (tone)" in the Status box and Troubleshooting): plays a 1 kHz tone through the engine with quiet and loud test profiles, captures the output device's monitor with `pw-cat`, measures the 1 kHz level (Goertzel) and reports PASS when loud − quiet is at least 8 dB, then restores the running profile. Result is shown in the Status pill, under Troubleshooting > Status details (scrolled into view) and in a dialog. CLI: `pipewire verify`.
- Engine state now stores the full applied profile (`profile_dict`), exposed in `get_pipewire_status()`; A/B restores what the engine is actually running.
- Backend selector: `AUDIOLAB_BACKEND=apo|pipewire` (default `pipewire` on Linux, `apo` elsewhere).
- CLI: `python -m audiolab.integrations.pipewire {status,diagnose,render,apply,bypass,poststart,verify,devices,move-streams}`.
- Game rules (`game_rules.py`): device-independent shared rules in `~/.config/AudioLab/game_rules.json` with executable, Steam app ID, WM class and window-title matchers, optional per-headset tuned curves, focus-first priority (focused game > Spotify > background game > base profile), migration of legacy game profiles, and a shared rules editor in Personalize. The World of Warships rule matches the game executables (`WorldOfWarships.exe`, `WorldOfWarships64.exe`, `World_of_Warships.exe`), the exact focused window title `World of Warships` and Wine window classes, with Steam app ID 552990 / class `steam_app_552990` as fallbacks — verified for Lutris/Wargaming Game Center and non-game titles (browser tabs, launcher-only `wgc.exe`).
- Tests: 220 (incl. `tests/test_game_rules.py`, `tests/test_focus_bridge.py`, `tests/test_spotify_mpris.py`).

### Changed
- Apply now waits for the engine output to be linked to the target sink before making AudioLab's sink default. If WirePlumber reroutes the output to another filter (for example EasyEffects with "Process all outputs"), Apply fails, rolls back, restores the previous default and explains the interception instead of creating a feedback loop.
- Diagnostics report a running EasyEffects sink as a conflict.
- "Check audio is affected" now scrolls to the Status details and shows a one-line PASS/NEEDS ATTENTION verdict in the Status box that is no longer overwritten by the 5 s status refresh (it clears on the next explicit action).

### Fixed
- Linux A/B test no longer only applies a static test profile with no tone and no alternation: it now plays tones / switches your music and shows clearly what it is doing.
- Live A/B no longer pauses the music while switching: EQ/flat changes are applied to the running PipeWire filter-chain in place (engine PID, service and stream links stay untouched).
- "Check audio is affected" result was hidden below the fold on the Troubleshooting tab; it is now scrolled into view and summarised in the Status box.
- Export diagnostics report referenced `os` without importing it.

### Notes / limits
- Validated on the Arctis Nova 7: measured tone response matches the analytic filter curve, profile change while playing (in place), bypass/restore, crash recovery (systemd restart restores the default sink and output link), the measured check (24.0 dB loud-vs-quiet difference, PASS), both A/B modes through the real UI code path, game-rule auto-switch (Fortnite/WoWs), Discord/Spotify/browser listening checks, USB dongle replug auto-recovery and logout/login restart via `audiolab-eq.service`. EasyEffects is retired.
- Linux engine limits: stereo only (2 channels FL/FR); normal profile Apply and Live A/B update in place, but tone A/B phases and the measured check restart the engine between quiet/loud phases (brief gap); stream targets are not moved automatically on Apply (use **Move playing apps**), and the output device is picked at Apply time (or via USB replug recovery).
- Useful follow-ups after 0.9.0: non-stereo/multi-channel formats, restart-free tone A/B and measurement, Spotify genre lookup live validation, MOMENTUM 5 Personal calibration, native Windows engine.

## 0.8.1 - 2026-12-08 (bridge)

Post-0.8.0 polish based on QA feedback.

### Changed
- Personalize is more granular (11-level answers with smaller steps) for finer, safer tuning.
- Starter presets are labeled clearly as presets (not saved personal profiles); loading a preset does not overwrite saved profiles until Save.
- Game starters reworked: established Fortnite / World of Warships / Metro series curves are explicit curated starting points with suggested preamp; genre presets also include suggested preamp.

### Fixed
- Hardened A/B/measurement restore handling and clearer apply/endpoint/missing-target warnings.
- Tray profile/preset menus show active device/profile context and cap long lists.
- Diagnostics export includes settings/active game/headroom details and timestamped filename.

## 0.8.0 - 2026-12-07 (bridge)

Bridge release (Equalizer APO required). Focus: easier personal tuning, game-profile starters, and daily-use polish.

### Added
- Granular guided Personalize flow (9 music-first questions, 7-level answers) that builds a conservative starting EQ profile (not a hearing test).
- Live A/B (your music): toggle YOUR EQ vs flat while your own music plays, with stop/restore.
- Game profile starter with curated offline recommendations (Competitive FPS, Cinematic, Open-world RPG, Immersive FPS/survival, Horror, Racing/sim, Balanced) including Fortnite, World of Warships, and Metro series.
- Installed-game scan (Steam/Epic manifests/folders) to prefill game name/exe; manual running-process picker and Browse .exe fallback. Auto-switch remains opt-in and process-name based.
- Diagnostics export (JSON report), tray Profiles/Presets quick-apply menus with active checkmarks, and tray Open Windows sound settings.
- Headroom/clipping warning details (effective peak/headroom) plus existing Auto headroom/preamp controls.

### Changed
- Troubleshooting moved to its own tab; main layout streamlined.
- README updated for 0.8.0 bridge workflow and limits.

### Fixed
- Live A/B can be stopped/restored from the Personalize button (and restores cleanly).
- Created game profiles are saved immediately and appear in profile/auto-switch lists.
- Auto game switching pauses during active A/B, measurement, or bypass to avoid conflicts.
- Packaged build guards/bundled native helper checks retained for measurement support.

### Notes / limits
- System-wide EQ uses the Equalizer APO bridge (temporary). Native self-contained Windows engine is the v2 track.
- Game recommendations use curated metadata/exe-name matching only; no live game-audio analysis.
- Personalize is preference-based guidance, not a hearing test/audiogram.
