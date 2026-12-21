import numpy as np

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
