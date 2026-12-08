from audiolab.services.installed_games import _pick_exe
from pathlib import Path


def test_pick_exe_prefers_shipping_exe(tmp_path: Path):
    (tmp_path / "Launcher.exe").write_text("", encoding="utf-8")
    (tmp_path / "FortniteClient-Win64-Shipping.exe").write_text("", encoding="utf-8")
    picked = _pick_exe(tmp_path, "Fortnite")
    assert picked is not None
    assert picked.name == "FortniteClient-Win64-Shipping.exe"
