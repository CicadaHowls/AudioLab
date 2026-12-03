# Native Audio Decision Record

**Date:** 2026-12-02  
**Status:** Draft - Phase 0 spike  
**Owners:** AudioLab

## Decision

**Chosen backend:** TBD (evaluate custom Windows APO first; virtual audio endpoint fallback)

## Context

AudioLab must become a Windows self-contained, system-wide EQ for all audio, with no shipped Equalizer APO dependency. The current app uses Equalizer APO as an output bridge via config export/apply.

## Candidates

### A. Custom Windows APO (not Equalizer APO product)

- **Summary:** 
- **Prototype result:** 
- **Latency/CPU:** 
- **Device/sample-rate/hotplug:** 
- **Install/signing:** 
- **Risks:** 
- **Verdict:** 

### B. Virtual audio endpoint/driver

- **Summary:** 
- **Prototype result:** 
- **Latency/CPU:** 
- **Routing UX:** 
- **Install/signing:** 
- **Risks:** 
- **Verdict:** 

### C. WASAPI loopback capture + render (diagnostic only)

- **Verdict:** Not acceptable for v1 system-wide target.

## Test evidence

Link to `docs/phase0-test-report.md` and per-headset notes.

| Headset | Modes tested | Result | Notes |
|---|---|---|---|
| SteelSeries Arctis Nova 7 |  |  |  |
| Sennheiser MOMENTUM 5 Wireless |  |  |  |

## Migration impact

- **Remove:** `src/audiolab/integrations/equalizer_apo.py`, APO UI/export/apply paths, APO-specific tests/docs after native ships.
- **Adapt:** profile storage schema versioning, UI apply flow, game auto-switch target.
- **Keep/port:** profile model, DSP math/spec, calibration/game-profile logic, tests for portable behavior.

## Go / No-Go

- [ ] System-wide processing works on target headsets.
- [ ] No persistent glitches/dropouts.
- [ ] Device/sample-rate changes recover.
- [ ] Safe profile updates during playback.
- [ ] Install/uninstall/recovery path clear.
- [ ] Signing/packaging path clear.

**Final decision:** TBD  
**Date:** TBD