# Linux PipeWire Backend (Phase 2, milestone 1)

**Status:** first usable backend milestone; CLI + library are working, PySide6 UI wiring is next.
**Engine:** PipeWire `libpipewire-module-filter-chain` (no EasyEffects dependency, no root daemon).
**Code:** [`src/audiolab/integrations/pipewire.py`](../src/audiolab/integrations/pipewire.py)
**Tests:** [`tests/test_pipewire.py`](../tests/test_pipewire.py)

## What this milestone does

- Converts an existing `EqualizerProfile` (10 graphic bands, enabled parametric
  peaking bands, preamp) into a validated `NativeEngineConfig`.
- Renders that config as a standalone PipeWire filter-chain configuration:
  - one `bq_peaking` built-in node per active band (graphic bands use Q 1.4,
    parametric bands use their own Q);
  - a `bq_raw` gain node for preamp (`b0 = 10^(preamp_db/20)`), so the graph
    stays one-input/one-output per channel and PipeWire duplicates it for stereo;
  - an `Audio/Sink` input named `audiolab.eq_input`, which applications play into;
  - a passive output stream named `audiolab.eq_output`, pinned to the sink that
    was default before applying (avoids a feedback loop when AudioLab's sink
    becomes default).
- Runs the graph as a normal user process: `pipewire -c <generated config>`.
- `apply_profile()` starts/replaces the engine, waits for both nodes, and (by
  default) makes `audiolab.eq_input` the default sink so new audio goes through it.
- `bypass_engine()` stops the engine and restores the previous default sink, but
  only if AudioLab's sink is still the active default.
- On any apply failure (early process exit, node timeout, default switch
  failure) the process is terminated, the default is restored if it was changed,
  and `PipeWireError` is raised with the engine log tail when useful.
- State is tracked in `~/.config/AudioLab/pipewire/state.json`; stale/orphan
  engine processes started from AudioLab's generated config are also found by
  scanning `/proc` on the next apply or bypass.
- Does not write to `~/.config/pipewire` or `/etc`; no root is required.

## Generated files

Paths follow AudioLab's existing config root (on Linux, `~/.config/AudioLab`):

| File | Purpose |
|---|---|
| `pipewire/audiolab-eq.conf` | Complete generated config passed to `pipewire -c`. Overwritten on each apply/bypass-safe apply. |
| `pipewire/state.json` | PID, profile, previous default sink, output target, apply time. Removed on bypass. |
| `pipewire/engine.log` | Engine process output/errors (header added by AudioLab). |

## Requirements

- Linux with PipeWire and WirePlumber (tested on PipeWire 1.6.12 / Fedora 45 KDE).
- `pipewire`, `pw-dump`, `wpctl` on `PATH` (`pw-cli`, `pw-link` are optional
  diagnostics). `pw-cli` is only used manually for troubleshooting, not by the
  backend.
- Python 3.11+; the backend module itself uses only the standard library.
  Running the existing test suite needs `numpy` and `pytest` (and PySide6 only
  for the UI/Qt tests).

## CLI usage

From the AudioLab repository:

```bash
# One-time dev setup for the backend (no PySide6 required for these tests):
python3 -m venv .venv
.venv/bin/pip install numpy pytest

# Check tools, version and whether the engine is running:
PYTHONPATH=src .venv/bin/python -m audiolab.integrations.pipewire diagnose

# Inspect the generated config without touching audio:
PYTHONPATH=src .venv/bin/python -m audiolab.integrations.pipewire render my-profile.json

# Apply an exported profile JSON (single profile object, or profiles.json with
# --profile-name "Profile Name"). This makes AudioLab's sink the default sink:
PYTHONPATH=src .venv/bin/python -m audiolab.integrations.pipewire apply my-profile.json

# Safety/testing options:
#   --no-default              start the engine but do not switch the default sink
#   --target-sink SINK_NAME   pin processed audio to a specific sink
#   --wait SECONDS            node wait timeout (default 5)

# Show status:
PYTHONPATH=src .venv/bin/python -m audiolab.integrations.pipewire status

# Stop the engine and restore the previous default sink:
PYTHONPATH=src .venv/bin/python -m audiolab.integrations.pipewire bypass
```

An exported AudioLab profile JSON looks like:

```json
{
  "name": "My Profile",
  "device_id": "arctis_nova_7",
  "graphic_gains": [0, 0, 0, 0, 0, 0, 0, 0, 0, 0],
  "parametric_bands": [],
  "preamp_db": -3.0
}
```

Apply notes:

- When `apply` makes AudioLab's sink default, apps that are already playing and
  follow the default target should move to `audiolab.eq_input`. Apps pinned to a
  specific sink (for example, Spotify explicitly routed to an EasyEffects sink)
  stay on that sink until moved or restarted — move their output to
  **AudioLab Equalizer** if you want them equalized.
- The engine output is pinned to the sink that was default before AudioLab was
  applied. If you later change hardware sinks in KDE, re-run `apply` so the
  engine picks up the new target.
- Applying a new profile replaces the engine process; expect a brief gap on
  AudioLab's virtual sink while it restarts.

## Python API

```python
from audiolab.integrations.pipewire import (
    PipeWireError,
    apply_profile,
    bypass_engine,
    diagnose_pipewire,
    get_pipewire_status,
    make_flat_profile,
    render_filter_chain,
)

status = apply_profile(profile)            # make AudioLab sink default
config = render_filter_chain(profile)      # pure rendering, no side effects
status = get_pipewire_status()
bypass_engine()                            # stop + restore previous default
```

For a flat/bypass profile while keeping the sink alive, pass
`make_flat_profile(profile)` to `apply_profile()`.

## Verification performed

- Unit tests: `PYTHONPATH=src .venv/bin/python -m pytest tests/test_pipewire.py -q`
  covers rendering, validation, preamp math, target pinning, default-sink
  parsing, apply/reapply/bypass lifecycle, failure rollback and missing-tool
  behavior (14 tests).
- Existing portable tests (`test_profiles`, `test_dsp`, `test_native_contract`,
  `test_native_bridge`, `test_apo`) still pass: 27 tests.
- Live smoke test on PipeWire 1.6.12 with a temporary null sink (default sink
  left untouched): profile preamp -6 dB + +6 dB peaking at 1 kHz, Q 1.
  - 1 kHz input amplitude 0.1 → measured output 0.1000 (≈ 0 dB net: -6 dB preamp + 6 dB band)
  - 100 Hz input amplitude 0.1 → measured output 0.0503 (≈ -6 dB preamp, band negligible)
  - `bypass` stopped the engine and removed both AudioLab nodes; default sink stayed unchanged.

## Not in this milestone / next steps

- **PySide6 UI integration:** the app still presents the Windows/Equalizer APO
  flow. Linux should show PipeWire status, Apply/Bypass, profile selection and
  target/default info without importing Windows-only paths.
- **Live profile updates** without restarting the filter-chain process.
- **Device picker** for output targets in the UI (CLI `--target-sink` exists).
- **Per-app routing / moving existing streams** to the AudioLab sink.
- **Linux measurement/loopback diagnostics** to replace the Windows WASAPI
  capture helper.
- **Autostart/restore on login** as a systemd user service (currently the
  engine is started on demand and does not survive a logout unless restarted).
- **Formats other than stereo** (currently fixed 2-channel `FL FR`).
