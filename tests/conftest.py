import pytest


@pytest.fixture(autouse=True)
def _isolate_app_settings(tmp_path, monkeypatch):
    """Keep tests from reading or writing the real user config/state directories."""
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg-config"))
    # Windows Equalizer APO tests run on Linux dev machines; the Linux UI
    # suite opts in to the PipeWire backend explicitly where relevant.
    monkeypatch.setenv("AUDIOLAB_BACKEND", "apo")


@pytest.fixture(autouse=True)
def _no_blocking_message_boxes(monkeypatch):
    """Headless runs must never block on informational message boxes.

    Tests that need a specific answer patch ``question`` themselves; here we
    only neutralise the fire-and-forget dialogs (information/warning/critical)
    that would otherwise wait forever for a click under ``QT_QPA_PLATFORM=offscreen``.
    """
    try:
        from PySide6.QtWidgets import QMessageBox
    except Exception:
        return
    for name in ("information", "warning", "critical", "about"):
        monkeypatch.setattr(QMessageBox, name, staticmethod(lambda *args, _n=name, **kwargs: QMessageBox.Ok))
