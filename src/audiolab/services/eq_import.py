"""Import AutoEQ / Equalizer APO text presets into AudioLab profiles.

AutoEQ publishes two useful text formats:

- ``GraphicEQ: 20 -8.8; 21 -9.0; ...`` - sampled curve, interpolated here onto
  AudioLab's ten fixed graphic bands. This is the most faithful import.
- ``Filter 1: ON PK Fc 142 Hz Gain -5.7 dB Q 0.93`` - parametric filters.
  Peaking filters import directly. Low/high shelf filters are approximated as
  wide peaking filters because AudioLab's portable profile model only stores
  peaking bands; the import notes call this out.
"""
from __future__ import annotations

from bisect import bisect_left
from dataclasses import dataclass
import math
from pathlib import Path
import re

from audiolab.models.profile import EqualizerProfile, GRAPHIC_FREQUENCIES, PeakingBand

MAX_BAND_GAIN_DB = 24.0
MAX_PREAMP_DB = 12.0
MIN_PREAMP_DB = -60.0

_PREAMP_RE = re.compile(r"^\s*Preamp\s*:\s*(-?\d+(?:\.\d+)?)\s*dB", re.IGNORECASE)
_GRAPHIC_RE = re.compile(r"^\s*GraphicEQ\s*:\s*(.+)$", re.IGNORECASE)
_PAIR_RE = re.compile(r"(-?\d+(?:\.\d+)?)\s+(-?\d+(?:\.\d+)?)")
_FILTER_RE = re.compile(
    r"^\s*Filter\s*\d*\s*:\s*(ON|OFF)\s+([A-Za-z]+)\s+Fc\s+([\d.]+)\s*Hz"
    r"\s+Gain\s+(-?[\d.]+)\s*dB(?:\s+Q\s+([\d.]+))?",
    re.IGNORECASE,
)

_PEAKING_TYPES = {"PK", "PEAK", "PEAKING"}
_LOW_SHELF_TYPES = {"LS", "LSC", "LOWSHELF", "LOW_SHELF"}
_HIGH_SHELF_TYPES = {"HS", "HSC", "HIGHSHELF", "HIGH_SHELF"}


class EqImportError(ValueError):
    """Raised when a file has no usable GraphicEQ or parametric filters."""


@dataclass(frozen=True)
class ImportedEq:
    format: str
    preamp_db: float
    graphic_gains: tuple[float, ...] = ()
    bands: tuple[PeakingBand, ...] = ()
    notes: str = ""


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _interpolate(points: list[tuple[float, float]],
                 frequencies=GRAPHIC_FREQUENCIES) -> list[float]:
    if not points:
        raise EqImportError("GraphicEQ data contained no frequency/gain pairs")
    points = sorted((float(freq), float(gain)) for freq, gain in points if freq > 0)
    if not points:
        raise EqImportError("GraphicEQ data contained no positive frequencies")
    if len(points) == 1:
        return [_clamp(points[0][1], -MAX_BAND_GAIN_DB, MAX_BAND_GAIN_DB)
                for _ in frequencies]
    xs = [math.log10(freq) for freq, _ in points]
    ys = [gain for _, gain in points]
    sampled: list[float] = []
    for frequency in frequencies:
        position = bisect_left(xs, math.log10(float(frequency)))
        if position <= 0:
            value = ys[0]
        elif position >= len(xs):
            value = ys[-1]
        else:
            left, right = position - 1, position
            span = xs[right] - xs[left]
            ratio = (math.log10(float(frequency)) - xs[left]) / span if span else 0.0
            value = ys[left] + (ys[right] - ys[left]) * ratio
        sampled.append(_clamp(value, -MAX_BAND_GAIN_DB, MAX_BAND_GAIN_DB))
    return sampled


def parse_eq_text(text: str) -> ImportedEq:
    text = text.lstrip("\ufeff")
    preamp: float | None = None
    graphic_points: list[tuple[float, float]] = []
    bands: list[PeakingBand] = []
    approximated_shelves = 0
    skipped_types: set[str] = set()

    for line in text.splitlines():
        preamp_match = _PREAMP_RE.match(line)
        if preamp_match:
            if preamp is not None:
                continue
            preamp = float(preamp_match.group(1))
            continue

        graphic_match = _GRAPHIC_RE.match(line)
        if graphic_match:
            for pair in _PAIR_RE.findall(graphic_match.group(1)):
                frequency, gain = float(pair[0]), float(pair[1])
                if frequency > 0:
                    graphic_points.append((frequency, gain))
            continue

        filter_match = _FILTER_RE.match(line)
        if filter_match:
            state, kind, frequency, gain, q = filter_match.groups()
            kind_upper = kind.upper()
            frequency_value = float(frequency)
            gain_value = _clamp(float(gain), -MAX_BAND_GAIN_DB, MAX_BAND_GAIN_DB)
            q_value = float(q) if q else 0.7
            enabled = state.upper() == "ON"
            if kind_upper in _PEAKING_TYPES:
                bands.append(PeakingBand(frequency_value, gain_value, q_value, enabled))
            elif kind_upper in _LOW_SHELF_TYPES or kind_upper in _HIGH_SHELF_TYPES:
                bands.append(PeakingBand(frequency_value, gain_value, q_value, enabled))
                approximated_shelves += 1
            else:
                skipped_types.add(kind_upper)

    notes: list[str] = []
    if graphic_points:
        graphic_gains = tuple(_interpolate(graphic_points))
        format_name = "graphic"
        if bands:
            notes.append("Used the GraphicEQ curve; parametric filters in the file were ignored.")
        notes.append("GraphicEQ curve interpolated onto AudioLab's 10 bands.")
        bands = []
    elif bands:
        graphic_gains = ()
        format_name = "parametric"
        if approximated_shelves:
            notes.append(
                f"{approximated_shelves} shelf filter(s) approximated as wide peaking filters.")
        notes.append(f"Imported {len(bands)} parametric band(s).")
    else:
        raise EqImportError(
            "No GraphicEQ curve or parametric Filter lines were found. "
            "Use an AutoEQ GraphicEQ.txt or ParametricEQ.txt file.")

    gains = list(graphic_gains) if graphic_gains else [band.gain_db for band in bands]
    if preamp is None:
        positive = max((gain for gain in gains if gain > 0), default=0.0)
        preamp = -positive
        if positive:
            notes.append(f"No Preamp line found; added {preamp:.1f} dB of headroom.")
    preamp = _clamp(preamp, MIN_PREAMP_DB, MAX_PREAMP_DB)

    if skipped_types:
        notes.append("Skipped unsupported filter type(s): " + ", ".join(sorted(skipped_types)) + ".")

    return ImportedEq(
        format=format_name,
        preamp_db=preamp,
        graphic_gains=graphic_gains,
        bands=tuple(bands),
        notes=" ".join(notes),
    )


def make_imported_profile(imported: ImportedEq, device_id: str, name: str,
                          base_profile: EqualizerProfile | None = None) -> EqualizerProfile:
    return EqualizerProfile(
        name=name,
        device_id=device_id,
        graphic_gains=list(imported.graphic_gains) or [0.0] * len(GRAPHIC_FREQUENCIES),
        parametric_bands=list(imported.bands),
        preamp_db=imported.preamp_db,
        source="import",
        notes=imported.notes,
        apo_device_pattern=base_profile.apo_device_pattern if base_profile else "",
    )


def _clean_name(stem: str) -> str:
    stem = re.sub(r"\s+(ParametricEQ|GraphicEQ)$", "", stem, flags=re.IGNORECASE).strip()
    return stem or "Imported EQ"


def profile_from_file(path: Path, device_id: str, name: str | None = None,
                      base_profile: EqualizerProfile | None = None) -> EqualizerProfile:
    path = Path(path)
    try:
        text = path.read_text(encoding="utf-8-sig")
    except OSError as error:
        raise EqImportError(f"Could not read {path}: {error}") from error
    imported = parse_eq_text(text)
    profile_name = name or f"{_clean_name(path.stem)} (imported)"
    return make_imported_profile(imported, device_id, profile_name, base_profile)
