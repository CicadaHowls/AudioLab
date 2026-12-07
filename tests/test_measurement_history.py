from types import SimpleNamespace

from audiolab.services.measurement_history import (
    MAX_RECORDS,
    append_measurement,
    latest_for_endpoint,
    load_history,
    save_history,
)


def make_result(profile="Music", endpoint_id="{endpoint}", difference=24.0, passed=True):
    return SimpleNamespace(
        profile_name=profile,
        endpoint_id=endpoint_id,
        endpoint_label="Headphones",
        quiet_db=-56.1,
        loud_db=-32.1,
        difference_db=difference,
        threshold_db=8.0,
        passed=passed,
    )


def test_append_and_load_round_trip(tmp_path):
    path = tmp_path / "measurements.json"
    records = append_measurement(make_result(), measured_at="2026-12-07T12:00:00", path=path)
    assert len(records) == 1
    record = records[0]
    assert record.measured_at == "2026-12-07T12:00:00"
    assert record.profile_name == "Music"
    assert record.endpoint_id == "{endpoint}"
    assert record.difference_db == 24.0
    assert record.passed is True
    assert record.verdict() == "PASS"
    assert "PASS +24.0 dB" in record.short_line()
    assert load_history(path) == records


def test_history_is_newest_first_and_capped(tmp_path):
    path = tmp_path / "measurements.json"
    for index in range(MAX_RECORDS + 3):
        append_measurement(make_result(profile=f"P{index}"), measured_at=f"2026-12-07T12:{index:02d}:00", path=path)
    records = load_history(path)
    assert len(records) == MAX_RECORDS
    assert records[0].profile_name == f"P{MAX_RECORDS + 2}"
    assert records[-1].profile_name == "P3"


def test_latest_for_endpoint_matches_exact_id(tmp_path):
    path = tmp_path / "measurements.json"
    append_measurement(make_result(endpoint_id="{old}", difference=10.0), path=path)
    append_measurement(make_result(endpoint_id="{new}", difference=20.0), path=path)
    records = load_history(path)
    assert latest_for_endpoint(records, "{new}").difference_db == 20.0
    assert latest_for_endpoint(records, "{missing}") is None
    assert latest_for_endpoint(records, "") is None


def test_load_history_tolerates_bad_json_and_entries(tmp_path):
    path = tmp_path / "measurements.json"
    path.write_text("not json", encoding="utf-8")
    assert load_history(path) == []
    path.write_text('[{"bad": true}, {"measured_at": "x"}]', encoding="utf-8")
    assert load_history(path) == []


def test_save_history_writes_only_cap(tmp_path):
    path = tmp_path / "measurements.json"
    records = load_history(path)
    assert records == []
    result = append_measurement(make_result(), path=path)
    assert save_history(result * (MAX_RECORDS + 5), path) == path
    assert len(load_history(path)) == MAX_RECORDS
