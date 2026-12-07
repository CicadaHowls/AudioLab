from PySide6.QtWidgets import QApplication, QScrollArea

import audiolab.ui.main_window as main_window


def test_window_fits_screen_and_scrolls_when_content_overflows(qtbot, tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    window = main_window.AudioLabWindow()
    qtbot.addWidget(window)
    screen = QApplication.primaryScreen()
    available = screen.availableGeometry()
    assert window.width() <= available.width()
    assert window.height() <= available.height()

    scroll = window.centralWidget()
    assert isinstance(scroll, QScrollArea)
    assert scroll.widgetResizable()

    window.resize(window.minimumWidth(), window.minimumHeight())
    window.show()
    qtbot.wait(50)
    assert scroll.verticalScrollBar().maximum() > 0
