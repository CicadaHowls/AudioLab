"""Measurement-based verification that Equalizer APO is affecting an output endpoint.

This is intentionally a diagnostic, not a normal playback path:
- Apply a very quiet 1 kHz profile to AudioLab's APO config.
- Play a 1 kHz test tone on the profile's target Windows endpoint and capture
  that same endpoint's render loopback.
- Repeat with a loud 1 kHz profile.
- Compare the measured 1 kHz level. A large difference means APO is in the path.

Both the tone and the capture are pinned to the same endpoint id, so the result
does not depend on which device happens to be the Windows default.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import wave

import numpy as np

from audiolab.integrations.equalizer_apo import (
    apply_profile_to_config,
    list_windows_playback_devices,
    managed_include_path,
    remember_config_path,
    resolve_device_pattern,
)
from audiolab.models.profile import EqualizerProfile, GRAPHIC_FREQUENCIES


TONE_HZ = 1000.0
TONE_SECONDS = 2.2
CAPTURE_SECONDS = 5.0
PASS_DIFFERENCE_DB = 8.0
QUIET_GAIN_DB = -12.0
LOUD_GAIN_DB = 12.0


@dataclass(frozen=True)
class VerificationResult:
    passed: bool
    quiet_db: float
    loud_db: float
    difference_db: float
    threshold_db: float
    capture_exe: Path
    tone_hz: float
    endpoint_label: str = "Windows default output"
    endpoint_id: str = ""
    profile_name: str = ""

    def summary(self) -> str:
        measured = (
            f"Measured on: {self.endpoint_label}\n"
            f"Quiet state: {self.quiet_db:.1f} dBFS\n"
            f"Loud state: {self.loud_db:.1f} dBFS\n"
            f"Difference: {self.difference_db:.1f} dB (needed {self.threshold_db:.1f} dB)\n"
        )
        if self.passed:
            direction = "louder" if self.difference_db > 0 else "quieter"
            return (
                "PASS: Equalizer APO is affecting this endpoint.\n\n"
                f"The {self.tone_hz:g} Hz test tone was {abs(self.difference_db):.1f} dB "
                f"{direction} in the loud state.\n"
                f"{measured}\n"
                "If you don't hear the EQ in Spotify or games, set this device as the "
                "Windows default output (Settings > System > Sound)."
            )
        return (
            "FAIL: no meaningful EQ change was measured.\n\n"
            f"{measured}\n"
            "Equalizer APO is probably not processing this output device. "
            "Open Equalizer APO Configurator, enable this device, then retry. "
            "If the headset is off or unplugged, turn it on first."
        )


def find_diag_executable(name: str, env_name: str) -> Path | None:
    """Find a native helper next to the app or in the repo build output."""
    candidates: list[Path] = []
    configured = os.environ.get(env_name, "").strip()
    if configured:
        candidates.append(Path(configured))
    if getattr(sys, "frozen", False):
        bundle_root = getattr(sys, "_MEIPASS", "")
        if bundle_root:
            candidates.append(Path(bundle_root) / "native" / f"{name}.exe")
        candidates.append(Path(sys.executable).resolve().parent / "native" / f"{name}.exe")
    repo = Path(__file__).resolve().parents[3]
    candidates.extend([
        repo / "build" / "native" / f"{name}.exe",
        repo / "build" / "native" / "Release" / f"{name}.exe",
        repo / "native" / "bin" / f"{name}.exe",
    ])
    return next((path for path in candidates if path.is_file()), None)


def find_capture_diag() -> Path | None:
    return find_diag_executable("audiolab_capture_diag", "AUDIOLAB_CAPTURE_DIAG")


def find_playback_diag() -> Path | None:
    return find_diag_executable("audiolab_wasapi_diag", "AUDIOLAB_PLAYBACK_DIAG")


_MEASUREMENT_SUFFIXES = ("[APO QUIET]", "[APO LOUD]")
_PROFILE_HEADER_RE = re.compile(r"^#\s*AudioLab profile:\s*(.+)$", re.MULTILINE)


def detect_stale_measurement(config_path: Path | None) -> str | None:
    """Return the leftover measurement profile name, if the managed file has one.

    A crash or forced close during measurement can leave the quiet/loud test
    profile in Equalizer APO. The managed file's profile header records it.
    """
    if config_path is None:
        return None
    managed = managed_include_path(Path(config_path))
    try:
        text = managed.read_text(encoding="utf-8-sig")
    except OSError:
        return None
    match = _PROFILE_HEADER_RE.search(text)
    if not match:
        return None
    name = match.group(1).strip()
    return name if name.endswith(_MEASUREMENT_SUFFIXES) else None


def resolve_measurement_endpoint(profile: EqualizerProfile) -> tuple[str | None, str]:
    """Return (endpoint id selector, human label) for this profile's APO target."""
    pattern = resolve_device_pattern(profile).strip()
    if not pattern or pattern.casefold() == "all":
        return "", "Windows default output"

    def matches(device: dict) -> bool:
        value = str(device.get("pattern") or device.get("name") or "").casefold()
        needle = pattern.casefold()
        return needle == value or needle in value or value in needle

    matched = [device for device in list_windows_playback_devices() if matches(device)]
    active = [device for device in matched if device.get("state") == 1]
    pool = active or matched
    if not pool:
        return None, f"{pattern} (not connected)"
    pool.sort(key=lambda device: (
        str(device.get("pattern", "")).casefold() != pattern.casefold(),
        device.get("state") != 1,
        str(device.get("label", "")).casefold(),
    ))
    best = pool[0]
    return str(best["id"]), str(best["label"])


def make_measurement_profile(base: EqualizerProfile, gain_db: float, label: str) -> EqualizerProfile:
    profile = deepcopy(base)
    profile.name = f"{base.name} [{label}]"
    profile.graphic_gains = [0.0] * len(GRAPHIC_FREQUENCIES)
    try:
        index = GRAPHIC_FREQUENCIES.index(int(TONE_HZ))
    except ValueError:
        index = min(range(len(GRAPHIC_FREQUENCIES)),
                    key=lambda i: abs(GRAPHIC_FREQUENCIES[i] - TONE_HZ))
    profile.graphic_gains[index] = float(gain_db)
    profile.parametric_bands = []
    profile.preamp_db = -6.0
    profile.source = "apo_measurement"
    return profile


def measure_tone_level_db(wav_path: Path, frequency: float = TONE_HZ) -> float:
    """Return the strongest channel's narrow-band level at frequency, in dBFS."""
    with wave.open(str(wav_path), "rb") as source:
        channels = source.getnchannels()
        sample_width = source.getsampwidth()
        sample_rate = source.getframerate()
        frame_count = source.getnframes()
        raw = source.readframes(frame_count)
    if frame_count == 0 or sample_rate <= 0:
        raise ValueError("Capture contains no audio frames")
    if sample_width == 4:
        data = np.frombuffer(raw, dtype="<f4").astype(np.float64)
    elif sample_width == 2:
        data = np.frombuffer(raw, dtype="<i2").astype(np.float64) / 32768.0
    elif sample_width == 8:
        data = np.frombuffer(raw, dtype="<f8").astype(np.float64)
    else:
        raise ValueError(f"Unsupported capture sample width: {sample_width * 8} bits")

    if channels > 1:
        data = data.reshape(-1, channels)
    else:
        data = data.reshape(-1, 1)

    levels: list[float] = []
    for channel in range(data.shape[1]):
        samples = data[:, channel]
        if samples.size < 32:
            continue
        samples = samples - float(np.mean(samples))
        window = np.hanning(samples.size)
        spectrum = np.abs(np.fft.rfft(samples * window))
        freqs = np.fft.rfftfreq(samples.size, 1.0 / sample_rate)
        index = int(np.argmin(np.abs(freqs - frequency)))
        amplitude = float(spectrum[index]) / max(1.0, samples.size * 0.5)
        levels.append(20.0 * math.log10(max(amplitude, 1e-12)))
    if not levels:
        raise ValueError("Capture is too short to measure")
    return max(levels)


def _identity_config(path: Path) -> None:
    path.write_text(
        '{\n'
        '  "version": 1,\n'
        '  "profile_name": "AudioLab APO verification (identity)",\n'
        '  "device_id": "diagnostic",\n'
        '  "preamp_db": 0.0,\n'
        '  "bands": [],\n'
        '  "source": "diagnostic",\n'
        '  "game_executable": ""\n'
        '}\n',
        encoding="utf-8",
    )


def _run_capture_with_tone(capture_exe: Path, playback_exe: Path, identity_config: Path,
                           endpoint: str, wav_path: Path, progress=None) -> None:
    capture = subprocess.Popen(
        [str(capture_exe), str(identity_config), str(wav_path), str(CAPTURE_SECONDS), endpoint],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    # Let the loopback client start before audio begins.
    time.sleep(0.8)
    if progress:
        progress("Playing 1 kHz test tone...", 55)
    playback = subprocess.Popen(
        [str(playback_exe), str(identity_config), str(TONE_SECONDS), str(TONE_HZ), endpoint],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        play_out, play_err = playback.communicate(timeout=15)
        cap_out, cap_err = capture.communicate(timeout=15)
    except subprocess.TimeoutExpired as error:
        for process in (playback, capture):
            if process.poll() is None:
                process.kill()
        playback.communicate()
        capture.communicate()
        raise RuntimeError("Audio measurement timed out") from error
    if playback.returncode != 0:
        detail = (play_err or play_out or "").strip()
        raise RuntimeError(f"Test tone playback failed: {detail or playback.returncode}")
    if capture.returncode != 0:
        detail = (cap_err or cap_out or "").strip()
        raise RuntimeError(f"Loopback capture failed: {detail or capture.returncode}")
    if not wav_path.is_file():
        raise RuntimeError("Loopback capture did not produce a WAV file")


def verify_apo_effect(profile: EqualizerProfile, config_path: Path, progress=None) -> VerificationResult:
    """Measure whether APO changes a 1 kHz tone on the profile's target endpoint."""
    if os.name != "nt":
        raise RuntimeError("APO verification is Windows-only")
    capture_exe = find_capture_diag()
    playback_exe = find_playback_diag()
    missing = [
        str(path) for path, found in (
            ("build\\native\\audiolab_capture_diag.exe", capture_exe),
            ("build\\native\\audiolab_wasapi_diag.exe", playback_exe),
        ) if found is None
    ]
    if missing:
        raise RuntimeError(
            "Native measurement helper not found:\n  " + "\n  ".join(missing) + "\n\n"
            "Build both with:\n"
            "  .\\native\\scripts\\configure-dev.ps1\n"
            "  .\\native\\scripts\\build-dev.ps1"
        )

    endpoint, endpoint_label = resolve_measurement_endpoint(profile)
    if endpoint is None:
        raise RuntimeError(
            f"Could not find an active Windows playback device matching "
            f"'{resolve_device_pattern(profile)}'.\n\n"
            "Turn the headset on / plug in its 2.4 GHz adapter, then retry."
        )

    original = deepcopy(profile)
    quiet = make_measurement_profile(profile, QUIET_GAIN_DB, "APO QUIET")
    loud = make_measurement_profile(profile, LOUD_GAIN_DB, "APO LOUD")
    config_path = Path(config_path)

    with tempfile.TemporaryDirectory(prefix="audiolab-verify-") as temp:
        work = Path(temp)
        identity = work / "identity.json"
        _identity_config(identity)

        try:
            results: dict[str, float] = {}
            for index, (label, test_profile) in enumerate((("quiet", quiet), ("loud", loud))):
                base = 10 + index * 35
                if progress:
                    progress(f"Applying {label} profile...", base)
                apply_profile_to_config(test_profile, config_path)
                remember_config_path(config_path)
                time.sleep(0.8)
                if progress:
                    progress(f"Capturing {label} state on {endpoint_label}...", base + 10)
                wav = work / f"{label}.wav"
                _run_capture_with_tone(capture_exe, playback_exe, identity, endpoint, wav, progress)
                if progress:
                    progress(f"Measuring {label} state...", base + 25)
                try:
                    results[label] = measure_tone_level_db(wav)
                except ValueError as error:
                    raise RuntimeError(
                        f"Could not measure audio on {endpoint_label}: {error}.\n\n"
                        "Make sure the device is connected, powered on, and not muted."
                    ) from error
            difference = results["loud"] - results["quiet"]
            return VerificationResult(
                passed=abs(difference) >= PASS_DIFFERENCE_DB,
                quiet_db=results["quiet"],
                loud_db=results["loud"],
                difference_db=difference,
                threshold_db=PASS_DIFFERENCE_DB,
                capture_exe=capture_exe,
                tone_hz=TONE_HZ,
                endpoint_label=endpoint_label,
                endpoint_id=endpoint,
                profile_name=profile.name,
            )
        finally:
            if progress:
                progress("Restoring original profile...", 95)
            try:
                apply_profile_to_config(original, config_path)
                remember_config_path(config_path)
            except Exception:
                # Preserve the measurement error/result; caller can re-apply manually.
                pass
