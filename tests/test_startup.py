import subprocess

from audiolab.services import startup


def test_startup_shortcut_path_uses_appdata(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    path = startup.startup_shortcut_path()
    assert path.name == "AudioLab.lnk"
    assert "Startup" in str(path)


def test_set_startup_disabled_removes_file(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    path = startup.startup_shortcut_path()
    path.parent.mkdir(parents=True)
    path.write_text("x", encoding="utf-8")
    result = startup.set_startup_enabled(False)
    assert result == path
    assert not path.exists()


def test_frozen_startup_shortcut_targets_packaged_exe(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    exe = tmp_path / "AudioLab.exe"
    exe.write_bytes(b"")
    monkeypatch.setattr(startup.sys, "frozen", True, raising=False)
    monkeypatch.setattr(startup.sys, "executable", str(exe), raising=False)
    calls = []
    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: calls.append(args))
    startup.set_startup_enabled(True)
    script = calls[0][0][-1]
    assert str(exe) in script
    assert "-m audiolab" not in script
