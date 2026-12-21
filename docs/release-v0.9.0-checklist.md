# AudioLab v0.9.0 (Linux Phase 2: native PipeWire engine) - Release checklist

## Build / verify
- [x] `PYTHONPATH=src .venv/bin/python -m pytest -q` (220 passed)
- [x] Version bumped to `0.9.0` (`pyproject.toml`, `src/audiolab/__init__.py`)
- [x] CHANGELOG "Linux Phase 2" moved to `0.9.0 - 2026-12-20`
- [x] Git tag `v0.9.0` pushed to `origin/main`

## Live validation (Arctis Nova 7, Fedora 45 KDE / PipeWire 1.6.12)
- [x] Engine runs as `audiolab-eq.service` (enabled + active), default sink `audiolab.eq_input` -> `audiolab.eq_output` -> Arctis Nova 7
- [x] Measured tone check PASS (analytic curve match; 24.0 dB loud-vs-quiet)
- [x] Seamless in-place Apply; Live A/B in place; Bypass/Restore
- [x] Output device picker, move playing apps to AudioLab's sink, output-link rollback on conflict
- [x] USB dongle unplug/replug auto-recovery
- [x] Logout/login restart via `audiolab-eq.service`
- [x] Listening checks: Fortnite/WoWs game-rule auto-switch, Discord, Spotify, browser audio audible and clean
- [x] WoWs rule matches executable + exact window title + Wine classes (Steam app ID fallback); ignores browser wiki tabs and launcher-only `wgc.exe`
- [x] EasyEffects retired: RPM removed, `~/.config/easyeffects` removed, `config/easyeffects/` removed from linux-os, docs/scripts/package list references cleaned

## Known limits / post-0.9.0 follow-ups
- Stereo only (2 channels FL/FR).
- Tone A/B phases and the measured check restart the engine between quiet/loud phases; normal Apply and Live A/B update in place.
- Stream targets are not moved automatically on Apply (use "Move playing apps"); output device is picked at Apply time.
- Spotify genre lookup live check pending local developer credentials; artist matching is exact (no word/region normalization).
- MOMENTUM 5 Personal calibration still flat; native self-contained Windows engine is the v2 track.
