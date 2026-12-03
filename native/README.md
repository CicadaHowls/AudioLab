# Native Prototype (Phase 0 / Task C)

This directory contains **scaffolding** for the future Windows system-wide audio engine. It is not a working driver/APO yet.

## Goal

Build the smallest possible native prototype that can:

1. Pass audio through.
2. Apply preamp.
3. Apply one peaking EQ band.
4. Reload a validated JSON config written by the Python control plane.

## Current contract

Python writes `%APPDATA%\AudioLab\native-engine.json` via `audiolab.services.native_bridge.export_profile_for_native(...)` or `NativeEngineConfig`.

Example shape:

```json
{
  "version": 1,
  "profile_name": "Default",
  "device_id": "arctis_nova_7",
  "preamp_db": -1.5,
  "bands": [
    {
      "kind": "peaking",
      "frequency_hz": 1000.0,
      "gain_db": -2.0,
      "q": 1.0,
      "enabled": true
    }
  ],
  "source": "manual",
  "game_executable": ""
}
```

## Candidate order

1. **Custom Windows APO** - preferred for true system-wide integration.
2. **Virtual audio endpoint/driver** - fallback if APO constraints are blocking.
3. **WASAPI loopback** - diagnostics only, not the v1 target.

## Expected layout (to be filled during spike)

```text
native/
  README.md
  CMakeLists.txt              # planned
  src/
    main.cpp / apo entry      # planned
    biquad.h/.cpp             # planned
    config_loader.h/.cpp      # planned
  scripts/
    install-dev.ps1           # planned
    uninstall-dev.ps1         # planned
```

## Safety rules

- No shipped Equalizer APO dependency in v1.
- No realtime allocations/locks in the audio callback path once implemented.
- Clamp/validate all config values before applying.
- Keep a bypass/failsafe path so bad config cannot silently destroy audio.