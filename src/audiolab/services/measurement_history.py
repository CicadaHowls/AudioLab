"""Persistent history of measurement-based APO verifications."""
from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime
import json
from pathlib import Path

from audiolab.services.storage import settings_path

MAX_RECORDS = 100


@dataclass(frozen=True)
class MeasurementRecord:
    measured_at: str
    profile_name: str
    endpoint_id: str
    endpoint_label: str
    quiet_db: float
    loud_db: float
    difference_db: float
    threshold_db: float
    passed: bool

    def verdict(self) -> str:
        return "PASS" if self.passed else "FAIL"

    def short_line(self) -> str:
        stamp = self.measured_at.replace("T", " ")[:16]
        return (
            f"{stamp} | {self.verdict()} {self.difference_db:+.1f} dB | "
            f"{self.endpoint_label or self.endpoint_id or 'unknown endpoint'} | "
            f"{self.profile_name}"
        )


def history_path() -> Path:
    return settings_path().with_name("measurements.json")


def load_history(path: Path | None = None) -> list[MeasurementRecord]:
    path = path or history_path()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    if not isinstance(raw, list):
        return []
    records: list[MeasurementRecord] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        try:
            records.append(MeasurementRecord(
                measured_at=str(item["measured_at"]),
                profile_name=str(item["profile_name"]),
                endpoint_id=str(item.get("endpoint_id", "")),
                endpoint_label=str(item.get("endpoint_label", "")),
                quiet_db=float(item["quiet_db"]),
                loud_db=float(item["loud_db"]),
                difference_db=float(item["difference_db"]),
                threshold_db=float(item["threshold_db"]),
                passed=bool(item["passed"]),
            ))
        except (KeyError, TypeError, ValueError):
            continue
    return records


def save_history(records: list[MeasurementRecord], path: Path | None = None) -> Path:
    path = path or history_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(
        json.dumps([asdict(record) for record in records[:MAX_RECORDS]], indent=2),
        encoding="utf-8",
    )
    temp.replace(path)
    return path


def append_measurement(result, measured_at: str | None = None,
                       path: Path | None = None) -> list[MeasurementRecord]:
    """Add a VerificationResult to the history, newest first."""
    record = MeasurementRecord(
        measured_at=measured_at or datetime.now().isoformat(timespec="seconds"),
        profile_name=str(getattr(result, "profile_name", "") or ""),
        endpoint_id=str(getattr(result, "endpoint_id", "") or ""),
        endpoint_label=str(getattr(result, "endpoint_label", "") or ""),
        quiet_db=float(result.quiet_db),
        loud_db=float(result.loud_db),
        difference_db=float(result.difference_db),
        threshold_db=float(result.threshold_db),
        passed=bool(result.passed),
    )
    records = [record] + load_history(path)
    save_history(records, path)
    return records[:MAX_RECORDS]


def latest_for_endpoint(records: list[MeasurementRecord], endpoint_id: str) -> MeasurementRecord | None:
    if not endpoint_id:
        return None
    needle = endpoint_id.casefold()
    return next((record for record in records
                 if record.endpoint_id.casefold() == needle), None)
