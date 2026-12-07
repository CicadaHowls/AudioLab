import json

from audiolab.services import self_check


def test_collect_reports_native_helper_paths(tmp_path, monkeypatch):
    capture = tmp_path / "capture.exe"
    playback = tmp_path / "playback.exe"
    capture.write_bytes(b"stub")
    playback.write_bytes(b"stub")
    monkeypatch.setenv("AUDIOLAB_CAPTURE_DIAG", str(capture))
    monkeypatch.setenv("AUDIOLAB_PLAYBACK_DIAG", str(playback))
    monkeypatch.setattr(self_check, "discover_apo_config", lambda: None)
    monkeypatch.setattr(self_check, "get_apo_status", lambda: {"config_path": None})
    report = self_check.collect()
    assert report["native_helpers_ready"] is True
    assert report["capture_diag"] == str(capture)
    assert report["playback_diag"] == str(playback)
    assert report["config_path"] is None


def test_write_self_check_creates_json(tmp_path, monkeypatch):
    monkeypatch.setattr(self_check, "collect", lambda: {"version": "test", "ok": True})
    target = tmp_path / "nested" / "self-check.json"
    assert self_check.write_self_check(target) == target
    assert json.loads(target.read_text(encoding="utf-8")) == {"version": "test", "ok": True}
