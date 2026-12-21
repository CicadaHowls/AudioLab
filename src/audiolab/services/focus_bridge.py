"""Receive focused-window changes from KWin (Wayland) over the session bus.

KWin's public D-Bus API does not expose the active window to unprivileged
clients on Wayland, so AudioLab registers a tiny service and a KWin script
(``config/kwin/audiolab-focus``) calls ``Update`` whenever the active window
changes and periodically as a heartbeat. The latest focus is also persisted to
``focus.json`` so restarting AudioLab keeps the current focus immediately.
"""
from __future__ import annotations

import json
from pathlib import Path
import time

SERVICE_NAME = "org.audiolab.Focus"
OBJECT_PATH = "/Focus"
INTERFACE = "org.audiolab.Focus"

_latest: dict | None = None
_latest_monotonic: float = 0.0
_bridge = None


def focus_path() -> Path:
    from audiolab.services.storage import config_path
    return config_path().with_name("focus.json")


def _store(payload: dict) -> None:
    global _latest, _latest_monotonic
    _latest = payload
    _latest_monotonic = time.monotonic()
    try:
        path = focus_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix(".tmp")
        temp.write_text(json.dumps(payload), encoding="utf-8")
        temp.replace(path)
    except OSError:
        pass


def _read_file() -> dict | None:
    try:
        path = focus_path()
        stat = path.stat()
        if time.time() - stat.st_mtime > 15.0:
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    return data


def get_latest_focus(max_age: float = 10.0) -> dict | None:
    """Return the most recent focus payload if it is fresh, else ``None``."""
    if _latest is not None and (time.monotonic() - _latest_monotonic) <= max_age:
        return dict(_latest)
    data = _read_file()
    if data is None:
        return None
    updated = float(data.get("updated", 0.0) or 0.0)
    if updated and abs(time.time() - updated) > max_age:
        return None
    return data


def publish_focus(pid: int, wm_class: str = "", title: str = "") -> None:
    """Handle one focus update (also used by tests)."""
    try:
        pid_value = int(pid)
    except (TypeError, ValueError):
        pid_value = 0
    _store({
        "pid": pid_value,
        "wm_class": str(wm_class or ""),
        "title": str(title or ""),
        "updated": time.time(),
    })


def start_focus_bridge():
    """Register the D-Bus focus receiver; returns the bridge object or ``None``."""
    global _bridge
    if _bridge is not None:
        return _bridge
    try:
        from PySide6.QtCore import QObject, Slot
        from PySide6.QtDBus import QDBusConnection
    except Exception:
        return None

    class FocusBridge(QObject):
        @Slot(int, str, str)
        def Update(self, pid, wm_class, title):
            publish_focus(pid, wm_class, title)

    bus = QDBusConnection.sessionBus()
    if not bus.isConnected():
        return None
    if not bus.registerService(SERVICE_NAME):
        # Another AudioLab instance already owns the bridge; reuse its file.
        return None
    bridge = FocusBridge()
    if not bus.registerObject(OBJECT_PATH, INTERFACE, bridge, QDBusConnection.ExportAllSlots):
        bus.unregisterService(SERVICE_NAME)
        return None
    _bridge = bridge
    return bridge


def stop_focus_bridge() -> None:
    global _bridge
    if _bridge is None:
        return
    try:
        from PySide6.QtDBus import QDBusConnection
        bus = QDBusConnection.sessionBus()
        bus.unregisterObject(OBJECT_PATH)
        bus.unregisterService(SERVICE_NAME)
    except Exception:
        pass
    _bridge = None
