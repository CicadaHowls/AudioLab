"""Versioned portable contract for the future native Windows audio engine.

This module does not implement native audio processing. It defines the stable,
validated payload AudioLab control plane can hand to a native engine.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict, dataclass
from typing import Any

from audiolab.models.profile import EqualizerProfile, GRAPHIC_FREQUENCIES

NATIVE_CONFIG_VERSION = 1
MAX_GAIN_DB = 12.0
MIN_GAIN_DB = -12.0
MAX_PREAMP_DB = 12.0
MIN_PREAMP_DB = -60.0
MIN_FREQUENCY_HZ = 20.0
MAX_FREQUENCY_HZ = 20000.0
MIN_Q = 0.1
MAX_Q = 10.0


def _as_float(value: Any, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{field} must be a number")
    return float(value)


def _as_bool(value: Any, field: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"{field} must be a boolean")
    return value


def _check_range(value: float, field: str, low: float, high: float) -> float:
    if not low <= value <= high:
        raise ValueError(f"{field} must be between {low} and {high}")
    return value


@dataclass(frozen=True)
class NativeFilterBand:
    kind: str
    frequency_hz: float
    gain_db: float
    q: float
    enabled: bool = True

    def __post_init__(self) -> None:
        if self.kind != "peaking":
            raise ValueError("kind must be 'peaking'")
        freq = _check_range(_as_float(self.frequency_hz, "frequency_hz"), "frequency_hz", MIN_FREQUENCY_HZ, MAX_FREQUENCY_HZ)
        gain = _check_range(_as_float(self.gain_db, "gain_db"), "gain_db", MIN_GAIN_DB, MAX_GAIN_DB)
        q = _check_range(_as_float(self.q, "q"), "q", MIN_Q, MAX_Q)
        enabled = _as_bool(self.enabled, "enabled")
        object.__setattr__(self, "frequency_hz", freq)
        object.__setattr__(self, "gain_db", gain)
        object.__setattr__(self, "q", q)
        object.__setattr__(self, "enabled", enabled)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "NativeFilterBand":
        if not isinstance(data, dict):
            raise ValueError("band must be an object")
        return cls(
            kind=str(data.get("kind", "peaking")),
            frequency_hz=_as_float(data.get("frequency_hz"), "frequency_hz"),
            gain_db=_as_float(data.get("gain_db", 0.0), "gain_db"),
            q=_as_float(data.get("q", 1.0), "q"),
            enabled=_as_bool(data.get("enabled", True), "enabled"),
        )


@dataclass(frozen=True)
class NativeEngineConfig:
    version: int
    profile_name: str
    device_id: str
    preamp_db: float
    bands: tuple[NativeFilterBand, ...]
    source: str = "manual"
    game_executable: str = ""

    def __post_init__(self) -> None:
        if not isinstance(self.version, int) or isinstance(self.version, bool) or self.version != NATIVE_CONFIG_VERSION:
            raise ValueError(f"version must be {NATIVE_CONFIG_VERSION}")
        if not isinstance(self.profile_name, str) or not self.profile_name.strip():
            raise ValueError("profile_name must be a non-empty string")
        if not isinstance(self.device_id, str) or not self.device_id.strip():
            raise ValueError("device_id must be a non-empty string")
        preamp = _check_range(_as_float(self.preamp_db, "preamp_db"), "preamp_db", MIN_PREAMP_DB, MAX_PREAMP_DB)
        object.__setattr__(self, "preamp_db", preamp)
        if not isinstance(self.bands, tuple):
            object.__setattr__(self, "bands", tuple(self.bands))
        for band in self.bands:
            if not isinstance(band, NativeFilterBand):
                raise ValueError("bands must contain NativeFilterBand values")
        if not isinstance(self.source, str):
            raise ValueError("source must be a string")
        if not isinstance(self.game_executable, str):
            raise ValueError("game_executable must be a string")

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["bands"] = [band.to_dict() for band in self.bands]
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "NativeEngineConfig":
        if not isinstance(data, dict):
            raise ValueError("config must be an object")
        raw_bands = data.get("bands", [])
        if not isinstance(raw_bands, list):
            raise ValueError("bands must be a list")
        return cls(
            version=int(data.get("version", NATIVE_CONFIG_VERSION)),
            profile_name=str(data.get("profile_name", "")),
            device_id=str(data.get("device_id", "")),
            preamp_db=_as_float(data.get("preamp_db", 0.0), "preamp_db"),
            bands=tuple(NativeFilterBand.from_dict(band) for band in raw_bands),
            source=str(data.get("source", "manual")),
            game_executable=str(data.get("game_executable", "")),
        )

    @classmethod
    def from_profile(cls, profile: EqualizerProfile) -> "NativeEngineConfig":
        if len(profile.graphic_gains) != len(GRAPHIC_FREQUENCIES):
            raise ValueError("graphic_gains must match GRAPHIC_FREQUENCIES")
        bands: list[NativeFilterBand] = []
        for frequency, gain in zip(GRAPHIC_FREQUENCIES, profile.graphic_gains):
            gain_db = _check_range(_as_float(gain, "graphic gain"), "graphic gain", MIN_GAIN_DB, MAX_GAIN_DB)
            bands.append(NativeFilterBand("peaking", float(frequency), gain_db, 1.4, enabled=gain_db != 0.0))
        for i, band in enumerate(profile.parametric_bands):
            bands.append(
                NativeFilterBand(
                    kind="peaking",
                    frequency_hz=_as_float(band.frequency, f"parametric_bands[{i}].frequency"),
                    gain_db=_as_float(band.gain_db, f"parametric_bands[{i}].gain_db"),
                    q=_as_float(band.q, f"parametric_bands[{i}].q"),
                    enabled=_as_bool(band.enabled, f"parametric_bands[{i}].enabled"),
                )
            )
        return cls(
            version=NATIVE_CONFIG_VERSION,
            profile_name=profile.name,
            device_id=profile.device_id,
            preamp_db=_as_float(profile.preamp_db, "preamp_db"),
            bands=tuple(bands),
            source=profile.source,
            game_executable=profile.game_executable,
        )

    def active_bands(self) -> tuple[NativeFilterBand, ...]:
        return tuple(band for band in self.bands if band.enabled and band.gain_db != 0.0)

    def rendered_bands(self) -> tuple[NativeFilterBand, ...]:
        """Bands that become filter nodes in the rendered engine graph.

        All graphic bands are always rendered (even at 0 dB gain) so the
        engine's filter layout is stable and band gains can be updated in
        place at runtime; parametric bands are rendered when enabled.
        """
        graphic_count = len(GRAPHIC_FREQUENCIES)
        graphic = self.bands[:graphic_count]
        parametric = self.bands[graphic_count:]
        return tuple(graphic) + tuple(band for band in parametric if band.enabled)

    def band_layout(self) -> tuple[tuple[float, float], ...]:
        """Frequency/Q signature of the rendered filter nodes (for in-place updates)."""
        return tuple((float(band.frequency_hz), float(band.q)) for band in self.rendered_bands())

    def clone(self) -> "NativeEngineConfig":
        return NativeEngineConfig.from_dict(deepcopy(self.to_dict()))