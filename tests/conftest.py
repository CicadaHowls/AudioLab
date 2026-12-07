import pytest


@pytest.fixture(autouse=True)
def _isolate_app_settings(tmp_path, monkeypatch):
    """Keep tests from reading or writing the real %APPDATA%\\AudioLab settings."""
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
