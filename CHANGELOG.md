# Changelog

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
