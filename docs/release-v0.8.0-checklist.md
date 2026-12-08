# AudioLab v0.8.0 (APO bridge) - Release checklist

## Build / verify
- [x] .\.venv\Scripts\python.exe -m pytest -q (85 passed)
- [x] powershell -NoProfile -ExecutionPolicy Bypass -File .\packaging\build_windows.ps1
- [x] .\dist\AudioLab\AudioLab.exe --self-check=.\dist\AudioLab\self-check.json (pass)
- [x] Manual smoke: self-check/measure command worked (user confirmed)
- [ ] Manual QA on Arctis Nova 7 (2.4 GHz USB endpoint)
- [ ] Manual QA on Sennheiser MOMENTUM 5 Wireless

## Manual QA checklist
- [ ] Apply to Equalizer APO on correct endpoint; confirm status shows expected target.
- [ ] Measure APO effect (PASS) and confirm profile restores after.
- [ ] Bypass / Restore EQ (including tray action).
- [ ] Personalize (9 questions) with own music -> Create personal profile -> Live A/B start/stop/restore -> Save.
- [ ] Game: Scan installed games / pick Fortnite, World of Warships, or Metro -> prefill -> Create game profile (explicit) -> confirm appears in profile picker/tray -> optional auto-switch test.
- [ ] Tray: Profiles/Presets checkmarks, Apply, diagnostics copy/export, Open Windows sound settings.
- [ ] Startup toggle works; diagnostics export JSON opens/saves.

## Package / publish
- [ ] Confirm dist\AudioLab\AudioLab.exe launches cleanly.
- [ ] Zip dist\AudioLab\ as AudioLab-v0.8.0-win64-bridge.zip (include _internal/).
- [ ] Create/publish release for tag 0.8.0.
- [ ] Attach zip + release notes.

## Release notes (copy/paste)

AudioLab v0.8.0 (Windows APO bridge)

This bridge release improves day-to-day tuning and game-profile setup. System-wide EQ is applied through Equalizer APO (temporary bridge; native self-contained engine is planned).

Highlights:
- Granular music-first Personalize flow (9 questions, 7 levels) with conservative starting EQ.
- Live A/B (your music): toggle YOUR EQ vs flat while music plays, with stop/restore.
- Game profile starter with curated offline recommendations (Fortnite, World of Warships, Metro series, plus genre presets).
- Steam/Epic installed-game scan to prefill game/exe; manual process picker and Browse .exe fallback. Auto-switch is opt-in and process-name only.
- Diagnostics export (JSON), tray Profiles/Presets quick switching with checkmarks, headroom/clipping warning.

Limits:
- Requires Equalizer APO (bridge build).
- Game recommendations are curated/metadata-based; no live game-audio analysis.
- Personalize is preference-based guidance, not a hearing test/audiogram.
