import numpy as np
import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication

import audiolab.ui.visualizer as visualizer
from audiolab.integrations.pipewire import ENGINE_INPUT_NODE
from audiolab.ui.theme import theme_colors
from audiolab.ui.visualizer import (
    BAND_COUNT,
    SAMPLE_RATE,
    SPECTRUM_MAX_DB,
    SPECTRUM_MIN_DB,
    WAVEFORM_POINTS,
    AudioVisualizerWidget,
    VisualizerPage,
    advance_levels,
    bar_to_db,
    compute_visualizer_frame,
    db_to_bar,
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


def test_spectrum_db_scale_maps_bars_to_dbfs_axis():
    assert db_to_bar(SPECTRUM_MIN_DB) == 0.0
    assert db_to_bar(SPECTRUM_MAX_DB) == 1.0
    assert db_to_bar(-1000.0) == 0.0 and db_to_bar(0.0) == 1.0
    for db in (-70, -40, -20, -5):
        assert bar_to_db(db_to_bar(db)) == pytest.approx(db, abs=1e-9)
    assert bar_to_db(0.0) == SPECTRUM_MIN_DB
    assert bar_to_db(1.0) == SPECTRUM_MAX_DB

    # A full-scale 440 Hz tone peaks near the top of the dBFS scale, not at 0 dB.
    t = np.arange(4096) / SAMPLE_RATE
    bars, _, _ = compute_visualizer_frame(0.99 * np.sin(2 * np.pi * 440 * t))
    peak = float(np.max(bars))
    assert peak > db_to_bar(-10.0)
    assert bar_to_db(peak) > -12.0

    # The painted axis labels render without errors.
    widget = AudioVisualizerWidget()
    widget.resize(640, 320)
    bars = np.linspace(0.0, 1.0, BAND_COUNT)
    widget.set_frame(bars, bars, np.zeros(WAVEFORM_POINTS), -18.0)
    widget.show()
    assert not widget.grab().isNull()
    widget.reset()
    widget.deleteLater()


def test_advance_levels_is_frame_rate_independent():
    ones = np.ones(4)
    zeros = np.zeros(4)
    # One 66 ms step vs two 33 ms steps decays the bars to the same level.
    once, _ = advance_levels(zeros, ones, zeros, 0.066)
    step1, _ = advance_levels(zeros, ones, zeros, 0.033)
    step2, _ = advance_levels(zeros, step1, zeros, 0.033)
    assert np.allclose(once, step2, rtol=1e-9)
    # 33 ms ticks land on the old per-frame ~0.82 decay factor.
    assert float(step1[0]) == pytest.approx(0.82, abs=0.005)

    # Peaks hold above the bars and fall proportionally to elapsed time.
    _, peaks_short = advance_levels(zeros, zeros, ones, 0.033)
    _, peaks_long = advance_levels(zeros, zeros, ones, 0.066)
    assert float(peaks_short[0]) == pytest.approx(1.0 - 0.015, abs=1e-3)
    fall_short = 1.0 - float(peaks_short[0])
    fall_long = 1.0 - float(peaks_long[0])
    assert fall_long == pytest.approx(2.0 * fall_short, rel=1e-9)
    assert not np.array_equal(peaks_short, step1)  # peak hold stays above decayed bars

    # Attack is immediate; zero/negative dt leaves levels untouched.
    attacked, peaks = advance_levels(ones, zeros, zeros, 0.033)
    assert np.array_equal(attacked, ones) and np.array_equal(peaks, ones)
    same, same_peaks = advance_levels(zeros, ones, ones, 0.0)
    assert np.array_equal(same, ones) and np.array_equal(same_peaks, ones)


def test_visualizer_float_window_is_always_on_top_and_mirrors_frames(qtbot, monkeypatch):
    monkeypatch.setattr(visualizer.shutil, "which", lambda name: "/usr/bin/pw-cat")
    page = VisualizerPage(pipewire_enabled=True)
    qtbot.addWidget(page)
    assert page.float_btn.isEnabled()

    page.float_btn.click()
    QApplication.processEvents()
    float_window = page._float_window
    assert float_window is not None and float_window.isVisible()
    assert bool(float_window.windowFlags() & Qt.WindowType.WindowStaysOnTopHint)
    assert page.float_btn.text() == "Hide floating view"

    bars = np.linspace(0.0, 1.0, BAND_COUNT)
    page._bars = bars
    page._peaks = bars
    page._waveform = np.zeros(WAVEFORM_POINTS)
    page._rms_db = -12.0
    page._push_frame()
    assert float_window.visualizer._live is True
    assert float_window.visualizer._rms_db == -12.0
    assert np.allclose(float_window.visualizer._bars, bars)

    # Closing the floating view restores the button and drops the reference.
    float_window.close()
    QApplication.processEvents()
    assert page._float_window is None
    assert page.float_btn.text() == "Float on top"

    # The toggle button also closes an open floating window.
    page.float_btn.click()
    QApplication.processEvents()
    assert page._float_window is not None
    page.float_btn.click()
    QApplication.processEvents()
    assert page._float_window is None


def test_visualizer_keeps_capturing_when_page_hidden_but_floating(qtbot, monkeypatch):
    monkeypatch.setattr(visualizer.shutil, "which", lambda name: "/usr/bin/pw-cat")
    page = VisualizerPage(pipewire_enabled=True)
    qtbot.addWidget(page)
    stops = []
    monkeypatch.setattr(page, "_stop_capture", lambda: stops.append(True))
    page._process = object()  # simulate live capture without spawning pw-cat
    page.show_float_window()
    QApplication.processEvents()
    assert page._float_window is not None and page._float_window.isVisible()

    page.hide()
    QApplication.processEvents()
    assert stops == []  # the floating view keeps the capture alive

    page._float_window.close()
    QApplication.processEvents()
    assert page._float_window is None
    assert stops == [True]  # closing the float while hidden stops capture
    page._process = None
    page.shutdown()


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
