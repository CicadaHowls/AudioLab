import json
import os
import time

import pytest

from audiolab.services import focus_bridge
from audiolab.services import game_detection


@pytest.fixture(autouse=True)
def _reset_bridge(monkeypatch):
    monkeypatch.setattr(focus_bridge, "_latest", None)
    monkeypatch.setattr(focus_bridge, "_latest_monotonic", 0.0)
    monkeypatch.setattr(focus_bridge, "_bridge", None)


def test_publish_focus_persists_fresh_payload():
    focus_bridge.publish_focus(1234, "steam_app_1172470", "Fortnite")

    payload = focus_bridge.get_latest_focus(max_age=10.0)
    assert payload["pid"] == 1234
    assert payload["wm_class"] == "steam_app_1172470"
    assert payload["title"] == "Fortnite"
    assert focus_bridge.focus_path().exists()
    stored = json.loads(focus_bridge.focus_path().read_text(encoding="utf-8"))
    assert stored["pid"] == 1234


def test_stale_focus_file_is_ignored(tmp_path, monkeypatch):
    old = {
        "pid": 42,
        "wm_class": "old",
        "title": "Old window",
        "updated": time.time() - 60,
    }
    path = focus_bridge.focus_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(old), encoding="utf-8")
    old_time = time.time() - 60
    os.utime(path, (old_time, old_time))

    assert focus_bridge.get_latest_focus(max_age=10.0) is None


def test_get_focused_window_prefers_fresh_bridge_over_xprop(monkeypatch):
    focus_bridge.publish_focus(77, "steam_app_1172470", "Fortnite")
    monkeypatch.setattr(game_detection, "_xprop_focus",
                        lambda: game_detection.FocusedWindow(pid=1, wm_class="xprop", title="wrong"))

    focus = game_detection.get_focused_window()

    assert focus.pid == 77
    assert focus.wm_class == "steam_app_1172470"
    assert focus.title == "Fortnite"


def test_get_focused_window_falls_back_when_bridge_stale(monkeypatch):
    monkeypatch.setattr(focus_bridge, "get_latest_focus", lambda max_age=10.0: None)
    monkeypatch.setattr(game_detection, "_xprop_focus",
                        lambda: game_detection.FocusedWindow(pid=9, wm_class="x11game", title="Fallback"))

    focus = game_detection.get_focused_window()

    assert focus.pid == 9
    assert focus.wm_class == "x11game"
