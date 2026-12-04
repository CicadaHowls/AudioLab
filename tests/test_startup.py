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
