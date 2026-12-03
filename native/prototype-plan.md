# Native Prototype Plan

## Minimal vertical slice

1. **Config loader** - read JSON config, validate version/ranges, keep last-known-good config.
2. **DSP core** - double-precision or carefully validated float biquad peaking filter; preamp; hard clip guard as safety net.
3. **Host integration** - Windows APO or virtual endpoint prototype; start with passthrough.
4. **Control plane** - Python writes config via `native_bridge`; native side polls/reloads or receives reload signal.
5. **Telemetry** - log sample rate, channel count, buffer size, underruns/glitches, config reload success/failure.

## Do not do in spike

- Full parametric editor parity.
- Auto-update/signing pipeline.
- Phone support.
- Removing APO bridge from dev workflows before native pass.

## Open implementation questions

- APO target: SFX/MFX/EFX and supported endpoint formats on Windows 11.
- Process/threading model for safe config reload.
- Float32 vs float64 in realtime path; confirm CPU on target devices.
- Whether to bundle native engine as separate service/process or in-APO component.