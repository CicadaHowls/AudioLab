import numpy as np
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication

import audiolab.ui.visualizer as visualizer
from audiolab.integrations.pipewire import ENGINE_INPUT_NODE
from audiolab.ui.theme import theme_colors
from audiolab.ui.visualizer import (
    BAND_COUNT,
    SAMPLE_RATE,
    WAVEFORM_POINTS,
    AudioVisualizerWidget,
    VisualizerPage,
    compute_visualizer_frame,
)


def test_compute_visualizer_frame_detects_tone():
    t = np.arange(4096) / SAMPLE_RATE
    signal = 0.5 * np.sin(2 * np.pi * 440 * t)
    bars, waveform, rms_db = compute_visualizer_frame(signal)
    assert len(bars) == BAND_COUNT
    peak_band = int(np.argmax(bars))
    assert 8 <= peak_band <= 26
    assert bars[peak_band] > 0.5
    assert -13.0 < rms_db < -6.0
    assert waveform.shape == (WAVEFORM_POINTS,)
    assert float(np.max(np.abs(waveform))) > 0.4


def test_compute_visualizer_frame_silence_and_empty():
    bars, waveform, rms_db = compute_visualizer_frame(np.zeros(4096))
    assert np.count_nonzero(bars > 0.05) == 0
    assert rms_db < -100.0
    assert waveform.shape == (WAVEFORM_POINTS,)

    empty_bars, empty_wave, empty_db = compute_visualizer_frame(np.array([]))
    assert len(empty_bars) == BAND_COUNT
    assert empty_wave.shape == (WAVEFORM_POINTS,)
    assert empty_db == -120.0


def test_visualizer_widget_paints_live_frame(qtbot):
    widget = AudioVisualizerWidget()
    qtbot.addWidget(widget)
    widget.resize(600, 300)
    bars = np.linspace(0.0, 1.0, BAND_COUNT)
    widget.set_frame(bars, bars, np.zeros(WAVEFORM_POINTS), -18.0)
    widget.show()
    pixmap = widget.grab()
    assert not pixmap.isNull()
    widget.reset()


def test_visualizer_page_disabled_without_pipewire(qtbot):
    page = VisualizerPage(pipewire_enabled=False)
    qtbot.addWidget(page)
    assert not page.is_available
    assert not page.start_btn.isEnabled()
    assert "unavailable" in page.status_label.text().lower()


def test_visualizer_helper_labels_follow_light_and_dark_palettes(qtbot):
    page = VisualizerPage(pipewire_enabled=False)
    qtbot.addWidget(page)
    light_muted = theme_colors(page.palette())["muted"]
    assert light_muted in page.intro.styleSheet()
    assert light_muted in page.hint.styleSheet()

    palette = QPalette()
    palette.setColor(QPalette.ColorRole.Window, QColor("#202326"))
    palette.setColor(QPalette.ColorRole.Text, QColor("#fcfcfc"))
    palette.setColor(QPalette.ColorRole.Button, QColor("#292c30"))
    palette.setColor(QPalette.ColorRole.Mid, QColor("#373b40"))
    palette.setColor(QPalette.ColorRole.Highlight, QColor("#3daee9"))
    page.setPalette(palette)
    QApplication.processEvents()
    dark_muted = theme_colors(palette)["muted"]
    assert dark_muted != "#5f6b7a"
    # Both helper labels (intro + hint) use the palette muted color, not the
    # hardcoded light-theme hex that was barely visible on Breeze Dark.
    assert "#5f6b7a" not in page.intro.styleSheet()
    assert dark_muted in page.intro.styleSheet()
    assert dark_muted in page.hint.styleSheet()


def test_visualizer_monitor_mode_selects_after_or_before_eq_target(qtbot, monkeypatch):
    monkeypatch.setattr(visualizer.shutil, "which", lambda name: "/usr/bin/pw-cat")
    running = [True]
    page = VisualizerPage(
        target_sink_getter=lambda: "bluez_output.80_C3_BA_B7_4E_FA.1",
        pipewire_enabled=True,
        engine_running_getter=lambda: running[0],
    )
    qtbot.addWidget(page)
    assert page.is_available
    assert page.monitor_mode() == "post"
    assert page._monitor_target() == "bluez_output.80_C3_BA_B7_4E_FA.1"

    assert page.set_monitor_mode("pre") is True
    assert page.monitor_mode() == "pre"
    assert page._monitor_target() == ENGINE_INPUT_NODE
    assert "Ready" in page.status_label.text()

    # Before-EQ capture needs the engine: without it, start() refuses with a hint.
    running[0] = False
    page.set_monitor_mode("post")
    page.set_monitor_mode("pre")
    assert "engine running" in page.status_label.text()
    page.start()
    assert page._process is None
    assert "engine running" in page.status_label.text()
    page._process = None


def test_visualizer_silence_hint_appears_and_clears(qtbot, monkeypatch):
    monkeypatch.setattr(visualizer.shutil, "which", lambda name: "/usr/bin/pw-cat")
    page = VisualizerPage(target_sink_getter=lambda: "bluez_output.X", pipewire_enabled=True,
                          engine_running_getter=lambda: True)
    qtbot.addWidget(page)
    clock = [100.0]
    monkeypatch.setattr(visualizer.time, "monotonic", lambda: clock[0])
    page._process = object()  # simulate a live capture without spawning pw-cat
    page._capture_display = "bluez_output.X (after EQ)"
    page.status_label.setText("Capturing bluez_output.X (after EQ)")

    page._update_silence_hint(-120.0)
    assert page._silence_hint_shown is False
    assert page.status_label.text().startswith("Capturing")
    clock[0] += 3.0
    page._update_silence_hint(-120.0)
    assert page._silence_hint_shown is True
    assert "No audio detected" in page.status_label.text()
    assert "idle or suspended" in page.status_label.text()

    page._update_silence_hint(-20.0)
    assert page._silence_hint_shown is False
    assert page.status_label.text() == "Capturing bluez_output.X (after EQ)"
    page._process = None


def test_visualizer_refresh_frame_leaves_buffer_clearable(qtbot, monkeypatch):
    """Stopping capture clears the byte buffer; a frame must not hold a live export."""
    monkeypatch.setattr(visualizer.shutil, "which", lambda name: "/usr/bin/pw-cat")
    page = VisualizerPage(pipewire_enabled=True)
    qtbot.addWidget(page)
    page._buffer.extend(b"\x00" * (4096 * 2 * 8))
    page._refresh_frame()
    page._buffer.clear()  # must not raise BufferError
    assert page._buffer == bytearray()


def test_visualizer_drains_pw_cat_stderr_for_capture_errors(qtbot, monkeypatch):
    class FakeProcess:
        def __init__(self, chunks):
            self.chunks = list(chunks)

        def readAllStandardError(self):
            return self.chunks.pop(0) if self.chunks else b""

    monkeypatch.setattr(visualizer.shutil, "which", lambda name: "/usr/bin/pw-cat")
    page = VisualizerPage(pipewire_enabled=True)
    qtbot.addWidget(page)
    page._process = FakeProcess([b"pw-cat: target node not found\n", b""])
    detail = page._drain_stderr()
    assert "target node not found" in detail
    page._process = None
