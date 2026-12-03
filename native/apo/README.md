# AudioLab Custom Windows APO (scaffold)

This is a **Phase 0 scaffold** for the target system-wide engine. It is not a finished, installable APO yet.

## What exists

- `CMakeLists.txt` target `audiolab_apo` (shared DLL) behind `-DAUDIOLAB_BUILD_WINDOWS_APO=ON`.
- `src/` contains a minimal COM/APO skeleton wired to `audiolab_native_core`.
- `AudioLabApo.inf` and scripts are placeholders for package/sign/install work.

## What is missing (required for real system-wide use)

- Correct APO registration/INF for the chosen endpoint type (SFX/MFX/EFX), CLSIDs, capability/category registration, and device/driver packaging.
- Proper `IAudioProcessingObject`/`IAudioSystemEffects*` behavior for target Windows versions and format negotiation.
- Real-time safe config reload (no locks/allocations in APOProcess), sample-rate-aware processing, channel mapping, and bypass/fail-safe behavior.
- Signing/catalog: test cert for dev, production signing for release. `inf2cat.exe` is available at `C:\Program Files (x86)\Windows Kits\10\bin\10.0.22621.0\x86\Inf2Cat.exe` on this machine.
- Admin install/uninstall, reboot handling, rollback, and headset QA matrix (Nova 7, Momentum 5).

## Build (developer machine)

```powershell
# From repo root, in VS dev environment or after vcvarsall x64
cmake -S native -B build/native-apo -G Ninja -DAUDIOLAB_BUILD_WINDOWS_APO=ON -DCMAKE_BUILD_TYPE=Release
cmake --build build/native-apo --config Release
```

## Safety

- Do **not** enable test signing or install this driver package on a non-dev machine.
- Keep a rollback path: uninstall package, remove APO registration, reboot if required.
- Current scaffold should be treated as compile/integration work only until validated.