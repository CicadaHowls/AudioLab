# Phase 0 - Native Windows System-Wide Audio Spike

**Date:** 2026-12-02  
**Status:** Planned  
**Target:** Windows-first, self-contained/native system-wide EQ for all Windows audio. Equalizer APO (the product) is removed from the shipped v1; a custom Windows audio component replaces it.

## 1. Goal

Prove a viable path for AudioLab to process **all Windows output audio** without depending on Equalizer APO, while keeping the existing Python/PySide6 app as the control plane and preserving portable DSP/profile concepts.

This phase is a **go/no-go gate**. Do not start full productization until the spike passes on both target headsets.

## 2. Confirmed decisions

| Decision | Value |
|---|---|
| Repo | This repo (`audiolab`) is the base. |
| Platform | Windows first; phone later as separate track. |
| Audio scope | System-wide, all Windows audio. |
| Engine | Self-contained/native audio engine. |
| Equalizer APO | Temporary during migration only if needed for dev; **not shipped in v1**. |
| Install | Admin install / driver signing / cert flow acceptable. |
| Interface meaning | Music curation/personalization + game profiles/auto-switch in the app. |
| Game switching | Keep process-name auto-switch unless it causes major native-path issues. |
| Test hardware | SteelSeries Arctis Nova 7, Sennheiser MOMENTUM 5 Wireless. |

## 3. Architecture candidates to evaluate

> “Custom Windows APO” below means a Windows Audio Processing Object we build/register ourselves. It is **not** the Equalizer APO product.

| Candidate | System-wide all audio | Fit | Main risks | Spike verdict criteria |
|---|---|---|---|---|
| **A. Custom Windows APO (SFX/MFX/EFX as supported)** | Yes, endpoint-level | Best if supported on target Windows versions/devices | COM/C++/WDK complexity, APO registration, OS signing/policy constraints, capture/exclusive-mode edge cases, difficult debugging | Can install/register, process audio on target endpoints, survive device/sample-rate changes, acceptable latency/CPU |
| **B. Virtual audio endpoint/driver** | Yes, when user routes output through it | Acceptable fallback if APO constraints block A | Driver signing, routing UX, added latency, default-device/app-routing confusion | Stable virtual endpoint, clear routing, acceptable latency, no major app incompatibilities |
| **C. WASAPI loopback capture + render** | Not truly transparent system-wide | Reject for v1 target | Latency, routing complexity, DRM/exclusive-mode gaps, not all-audio | Only use as diagnostic/prototype tool |

**Recommendation:** evaluate A first; keep B as fallback; use C only for quick diagnostics.

## 4. Spike deliverables

1. **Decision record** - `docs/native-audio-decision.md` (created during spike) with chosen backend, rejected options, signing/install requirements, and risks.
2. **Minimal native prototype** - passthrough + preamp + one peaking band controllable outside the DAW/player. No full UI polish required.
3. **Control-plane contract** - JSON/IPC schema for profile/config updates from Python UI to native engine (file + reload, named pipe, or local RPC; pick simplest reliable option).
4. **Measurement report** - latency, CPU, glitches/dropouts, device behavior, install steps, failure cases.
5. **Migration map** - what current modules stay, adapt, or are removed when APO bridge is deleted.

## 5. Proposed v1 architecture (target)

```text
PySide6 UI (existing)
  - profile editing, music/game curation, calibration, settings
        |
        | profile/config IPC (versioned JSON)
        v
AudioLab Control Service / Host
  - profile store, device mapping, game-process watcher, validation
        |
        v
Native Windows Audio Engine (C++ preferred for realtime)
  - biquad/peaking EQ, preamp, headroom/clipping protection
  - sample-rate/channel aware processing
  - endpoint/device change handling
        |
        v
Windows audio path (custom APO or virtual endpoint)
  - all system audio
```

**Portability rule:** keep profile format and DSP math/spec portable. Realtime Windows integration is native; UI/control can remain Python initially. Phone later reuses profile/DSP concepts, not Windows audio plumbing.

## 6. Test matrix

Run every P0 case on both headsets before go/no-go.

### Hardware / modes

| Headset | Modes to test (as available) | Priority |
|---|---|---|
| SteelSeries Arctis Nova 7 | USB wireless dongle; 3.5mm wired; Bluetooth if used by owner | P0 |
| Sennheiser MOMENTUM 5 Wireless | Bluetooth; wired/USB audio mode as available | P0 |

### Cases

| ID | Case | Expected | Priority |
|---|---|---|---|
| T1 | Install/register native component | Admin install completes; component visible/active; clean uninstall path identified | P0 |
| T2 | Passthrough audio | No audible corruption when EQ flat | P0 |
| T3 | Preamp/gain safety | +dB boosts do not clip unexpectedly; headroom/preamp strategy defined | P0 |
| T4 | Peaking EQ audible | Band change is audible and stable | P0 |
| T5 | Music playback | Sustained playback has no pops/clicks/dropouts | P0 |
| T6 | Game audio | Real game audio stable; game auto-switch does not glitch audio path | P0 |
| T7 | Device switch/hotplug | Switching default device/headset recovers cleanly | P0 |
| T8 | Sample rate/channel change | Shared-mode format changes handled; no crash/silence | P0 |
| T9 | Sleep/wake or app restart | Engine recovers without manual repair | P1 |
| T10 | CPU/latency sanity | Idle/active CPU acceptable; no obvious latency regression for games | P0 |
| T11 | Config update while playing | Profile change applies safely; no race/crash | P0 |
| T12 | Uninstall/rollback | System audio returns to normal state | P0 |

## 7. First implementation tasks (this repo)

### Task A - Baseline and cleanup

- [ ] Document current dev run/test commands; fix stale editable install so tests run without `PYTHONPATH=src`.
- [ ] Move/ignore generated `work/pytest-run` artifacts; keep repo clean.
- [ ] Add `docs/native-audio-decision.md` template during spike.

**Files:** `README.md`, `pyproject.toml` (if needed), `.gitignore` (already ignores work; verify), dev docs.

### Task B - Isolate portable core

- [ ] Identify portable modules: `models/profile.py`, DSP math/response, profile serialization/migration.
- [ ] Define versioned profile/config schema for native engine consumption.
- [ ] Add tests for schema round-trip and bounds (gain, Q, freq, preamp).

**Files:** `src/audiolab/models/*`, `src/audiolab/dsp/*`, `src/audiolab/services/storage.py`, `tests/`.

### Task C - Spike scaffolding

- [ ] Create `native/` (or `engine/`) spike area with build notes, minimal C++ prototype, and install/uninstall scripts.
- [ ] Add a tiny control contract: Python writes config, native component reads/applies.
- [ ] Keep APO integration code untouched until native path passes; gate with feature flag only for development.

**Files:** new `native/` or `engine/`, `docs/`, possibly `src/audiolab/services/native_bridge.py` (later).

### Task D - Measurement harness

- [ ] Add a manual test checklist/script for T1-T12.
- [ ] Capture CPU/latency observations and device-mode notes per headset.
- [ ] Record go/no-go in decision doc.

**Files:** `docs/phase0-test-report.md`, `docs/native-audio-decision.md`.

## 8. Go / No-Go gate

**Go** if all are true:

- System-wide processing works on Nova 7 and Momentum 5 in the modes actually used.
- No persistent glitches/dropouts in normal music/game playback.
- Device/sample-rate changes recover reliably.
- Profile updates are safe during playback.
- Install/uninstall is understandable and recoverable.
- A clear path exists for signing/packaging.

**No-Go / re-scope** if any are true:

- Windows policy/signing makes chosen APO approach impractical for intended users.
- Endpoint compatibility is too fragile across target devices.
- Latency/glitches are unacceptable for games.

If No-Go, record why and evaluate fallback B (virtual endpoint) before changing product scope.

## 9. Out of scope for Phase 0

- Full native rewrite of all UI logic.
- Phone app.
- Advanced room correction / FIR / convolution.
- Cloud sync/accounts.
- Deleting APO bridge before native replacement passes.
- Perfect auto-detection of game audio content (keep process-name matching).

## 10. Immediate next action

Start Task A + B in parallel: clean dev baseline, then define the portable profile/config contract the native engine will consume. After that, build the smallest possible native prototype for candidate A.