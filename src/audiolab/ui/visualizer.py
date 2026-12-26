"""Live output spectrum and waveform visualizer for the PipeWire backend."""
from __future__ import annotations

import math
import shutil
import time

import numpy as np
from PySide6.QtCore import QEvent, QProcess, QRectF, QTimer, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPalette, QPen
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QVBoxLayout, QWidget

from audiolab.integrations.pipewire import ENGINE_INPUT_NODE
from audiolab.ui.theme import theme_colors

SAMPLE_RATE = 48000
CHANNELS = 2
BAND_COUNT = 48
MIN_FREQ = 60.0
MAX_FREQ = 16000.0
FFT_SIZE = 4096
WAVEFORM_POINTS = 256
FRAME_BYTES = 4 * CHANNELS  # float32 stereo
SILENCE_DB = -95.0
SILENCE_HINT_SECONDS = 2.5


def compute_visualizer_frame(mono, sample_rate: int = SAMPLE_RATE, band_count: int = BAND_COUNT):
    """Return ``(bars, waveform, rms_db)`` for a mono float signal.

    ``bars`` are 0..1 log-spaced frequency levels (60 Hz - 16 kHz),
    ``waveform`` is the latest 256 samples clipped to -1..1, and ``rms_db``
    is a dBFS level for the most recent second.
    """
    signal = np.asarray(mono, dtype=np.float64).ravel()
    if signal.size == 0:
        return np.zeros(band_count), np.zeros(WAVEFORM_POINTS), -120.0

    segment = signal[-FFT_SIZE:]
    if segment.size < FFT_SIZE:
        segment = np.pad(segment, (0, FFT_SIZE - segment.size))
    window = np.hanning(FFT_SIZE)
    spectrum = np.abs(np.fft.rfft(segment * window)) / (np.sum(window) / 2.0)
    frequencies = np.fft.rfftfreq(FFT_SIZE, 1.0 / sample_rate)
    edges = np.geomspace(MIN_FREQ, MAX_FREQ, band_count + 1)
    bars = np.zeros(band_count, dtype=np.float64)
    last_bin = len(frequencies) - 1
    for index in range(band_count):
        low = int(np.searchsorted(frequencies, edges[index], side="left"))
        high = int(np.searchsorted(frequencies, edges[index + 1], side="right"))
        low = max(1, min(low, last_bin))
        high = max(low + 1, min(high, last_bin + 1))
        magnitude = float(np.max(spectrum[low:high])) if high > low else 0.0
        db = 20.0 * math.log10(magnitude + 1e-9)
        bars[index] = min(1.0, max(0.0, (db + 75.0) / 70.0))

    waveform = signal[-WAVEFORM_POINTS:]
    if waveform.size < WAVEFORM_POINTS:
        waveform = np.pad(waveform, (WAVEFORM_POINTS - waveform.size, 0))
    recent = signal[-sample_rate:]
    rms = float(np.sqrt(np.mean(recent * recent))) if recent.size else 0.0
    rms_db = 20.0 * math.log10(rms + 1e-9)
    return bars, np.clip(waveform, -1.0, 1.0), rms_db


class AudioVisualizerWidget(QWidget):
    """Paints a spectrum with peak-hold markers plus a small waveform."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(300)
        self._bars = np.zeros(BAND_COUNT)
        self._peaks = np.zeros(BAND_COUNT)
        self._waveform = np.zeros(WAVEFORM_POINTS)
        self._rms_db = -120.0
        self._live = False

    def set_frame(self, bars, peaks, waveform, rms_db):
        self._bars = np.asarray(bars, dtype=np.float64)
        self._peaks = np.asarray(peaks, dtype=np.float64)
        self._waveform = np.asarray(waveform, dtype=np.float64)
        self._rms_db = float(rms_db)
        self._live = True
        self.update()

    def reset(self):
        self._bars = np.zeros(BAND_COUNT)
        self._peaks = np.zeros(BAND_COUNT)
        self._waveform = np.zeros(WAVEFORM_POINTS)
        self._rms_db = -120.0
        self._live = False
        self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        outer = QRectF(self.rect()).adjusted(2, 2, -2, -2)
        palette = self.palette()
        dark = palette.color(QPalette.ColorRole.Window).lightness() < 128
        background = QColor(18, 21, 27) if dark else QColor(247, 249, 252)
        border = QColor(70, 78, 92) if dark else QColor(205, 212, 222)
        text = QColor(215, 222, 232) if dark else QColor(60, 68, 80)
        faint = QColor(120, 130, 145, 90)
        painter.setPen(QPen(border, 1))
        painter.setBrush(background)
        painter.drawRoundedRect(outer, 8, 8)

        plot = outer.adjusted(18, 18, -18, -34)
        if plot.width() <= 0 or plot.height() <= 0:
            return
        spectrum = QRectF(plot.left(), plot.top(), plot.width(), plot.height() * 0.70)
        waveform = QRectF(plot.left(), spectrum.bottom() + 12,
                          plot.width(), plot.bottom() - spectrum.bottom() - 12)

        # Subtle grid in the spectrum area.
        painter.setPen(QPen(faint, 1))
        for step in range(1, 5):
            y = spectrum.top() + spectrum.height() * step / 5.0
            painter.drawLine(int(spectrum.left()), int(y), int(spectrum.right()), int(y))
        for fraction in (0.0, 0.25, 0.5, 0.75, 1.0):
            x = spectrum.left() + spectrum.width() * fraction
            painter.drawLine(int(x), int(spectrum.top()), int(x), int(spectrum.bottom()))

        count = len(self._bars)
        if count:
            slot = spectrum.width() / count
            gap = max(1.0, slot * 0.22)
            bar_color = QColor(75, 180, 255)
            peak_color = QColor(255, 196, 84)
            painter.setPen(Qt.PenStyle.NoPen)
            for index, value in enumerate(self._bars):
                value = min(1.0, max(0.0, float(value)))
                x = spectrum.left() + index * slot + gap / 2.0
                width = max(1.0, slot - gap)
                height = max(1.0, value * spectrum.height())
                painter.setBrush(bar_color)
                painter.drawRoundedRect(
                    QRectF(x, spectrum.bottom() - height, width, height), 1.5, 1.5)
                peak = min(1.0, max(0.0, float(self._peaks[index])))
                if peak > 0.01:
                    y = spectrum.bottom() - peak * spectrum.height()
                    painter.setPen(QPen(peak_color, 1.4))
                    painter.drawLine(int(x), int(y), int(x + width), int(y))
                    painter.setPen(Qt.PenStyle.NoPen)

        # Waveform strip.
        painter.setPen(QPen(faint, 1))
        mid_y = waveform.center().y()
        painter.drawLine(int(waveform.left()), int(mid_y), int(waveform.right()), int(mid_y))
        if self._live and self._waveform.size:
            points = self._waveform
            path = QPainterPath()
            half = waveform.height() * 0.45
            for index, sample in enumerate(points):
                x = waveform.left() + waveform.width() * index / max(1, len(points) - 1)
                y = mid_y - float(sample) * half
                if index == 0:
                    path.moveTo(x, y)
                else:
                    path.lineTo(x, y)
            painter.setPen(QPen(QColor(120, 220, 160), 1.5))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(path)

        painter.setPen(text)
        if not self._live:
            painter.drawText(outer, Qt.AlignmentFlag.AlignCenter, "Start capture to view live output")
        else:
            rms_text = f"{self._rms_db:5.1f} dBFS" if self._rms_db > -110.0 else "silence"
            painter.drawText(QRectF(plot.right() - 110, plot.top() - 14, 110, 16),
                             Qt.AlignmentFlag.AlignRight, rms_text)
            ticks = (60, 250, 1000, 4000, 16000)
            for frequency in ticks:
                ratio = math.log(frequency / MIN_FREQ) / math.log(MAX_FREQ / MIN_FREQ)
                x = plot.left() + ratio * plot.width()
                label = f"{frequency // 1000}k" if frequency >= 1000 else str(frequency)
                painter.drawText(QRectF(x - 22, plot.bottom() + 8, 44, 16),
                                 Qt.AlignmentFlag.AlignCenter, label)


class VisualizerPage(QWidget):
    """Captures a PipeWire monitor (after or before the EQ) and drives the widget."""

    def __init__(self, target_sink_getter=None, pipewire_enabled: bool = True,
                 engine_running_getter=None, parent=None):
        super().__init__(parent)
        self._target_sink_getter = target_sink_getter
        self._engine_running_getter = engine_running_getter
        self._pipewire_enabled = bool(pipewire_enabled)
        self._available = self._pipewire_enabled and bool(shutil.which("pw-cat"))
        self._process = None
        self._buffer = bytearray()
        self._stderr: list[str] = []
        self._bars = np.zeros(BAND_COUNT)
        self._peaks = np.zeros(BAND_COUNT)
        self._user_stopped = False
        self._resume_on_show = False
        self._capture_display = ""
        self._silent_since: float | None = None
        self._silence_hint_shown = False
        self._theme_style: str | None = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 4, 0, 0)
        layout.setSpacing(8)
        self.intro = QLabel(
            "Live output visualizer. 'After EQ' shows the audio reaching the selected output device "
            "through AudioLab's EQ; 'Before EQ' shows what apps send into AudioLab before the EQ is "
            "applied. Log-spaced spectrum (60 Hz - 16 kHz) with peak-hold, plus a waveform strip."
        )
        self.intro.setWordWrap(True)
        self.intro.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
        layout.addWidget(self.intro)

        controls = QHBoxLayout()
        controls.setSpacing(6)
        self.start_btn = QPushButton("Start capture")
        self.stop_btn = QPushButton("Stop")
        self.monitor_combo = QComboBox()
        self.monitor_combo.addItem("After EQ (output device)", "post")
        self.monitor_combo.addItem("Before EQ (into AudioLab)", "pre")
        self.monitor_combo.setToolTip(
            "After EQ: what reaches the selected output device through AudioLab's EQ.\n"
            "Before EQ: what apps send into AudioLab before the EQ is applied.")
        self.monitor_combo.currentIndexChanged.connect(self._monitor_mode_changed)
        self.status_label = QLabel("")
        self.status_label.setWordWrap(True)
        self.start_btn.clicked.connect(self.start)
        self.stop_btn.clicked.connect(self.stop)
        controls.addWidget(self.start_btn)
        controls.addWidget(self.stop_btn)
        controls.addWidget(QLabel("Monitor:"))
        controls.addWidget(self.monitor_combo)
        controls.addWidget(self.status_label, 1)
        layout.addLayout(controls)

        self.visualizer = AudioVisualizerWidget(self)
        layout.addWidget(self.visualizer, 1)

        self.hint = QLabel(
            "Uses PipeWire's output monitor (pw-cat). Capture pauses automatically when you leave "
            "this page or hide the window. Bars show frequency energy; peaks decay slowly. If the "
            "selected output is idle or suspended (for example an inactive Bluetooth headset), the "
            "spectrum stays flat and a no-audio hint appears."
        )
        self.hint.setWordWrap(True)
        self.hint.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
        layout.addWidget(self.hint)
        self._apply_theme()

        self._timer = QTimer(self)
        self._timer.setInterval(33)
        self._timer.timeout.connect(self._refresh_frame)

        if self._available:
            self.start_btn.setEnabled(True)
            self.stop_btn.setEnabled(False)
            self._update_ready_status()
        else:
            self.start_btn.setEnabled(False)
            self.stop_btn.setEnabled(False)
            self.monitor_combo.setEnabled(False)
            if not self._pipewire_enabled:
                self.status_label.setText(
                    "Visualizer is unavailable: live output capture currently requires the PipeWire backend.")
            else:
                self.status_label.setText(
                    "Visualizer is unavailable: PipeWire's pw-cat tool was not found.")

    def _apply_theme(self):
        """Color the helper labels from the palette so dark themes stay readable."""
        style = f"color: {theme_colors(self.palette())['muted']};"
        if style == self._theme_style:
            return
        self._theme_style = style
        self.intro.setStyleSheet(style)
        self.hint.setStyleSheet(style)

    def changeEvent(self, event):
        if event.type() in (QEvent.Type.PaletteChange, QEvent.Type.StyleChange):
            self._apply_theme()
        super().changeEvent(event)

    @property
    def is_available(self) -> bool:
        return self._available

    def monitor_mode(self) -> str:
        return str(self.monitor_combo.currentData() or "post")

    def set_monitor_mode(self, mode: str) -> bool:
        index = self.monitor_combo.findData(mode)
        if index < 0:
            return False
        if index != self.monitor_combo.currentIndex():
            self.monitor_combo.setCurrentIndex(index)
        return True

    def _monitor_mode_changed(self, _index):
        if self._process is not None:
            # Restart on the newly selected monitor without flipping to user-stopped.
            self._stop_capture()
            self.start()
            return
        if self._available and not self._user_stopped:
            self._update_ready_status()

    def _update_ready_status(self):
        if self.monitor_mode() == "pre" and not self._engine_running():
            self.status_label.setText(
                "Before-EQ capture needs the AudioLab EQ engine running. Start the EQ first, or choose After EQ.")
        else:
            self.status_label.setText("Ready - capture starts when this page is shown.")

    def _target_sink(self):
        if callable(self._target_sink_getter):
            try:
                sink = self._target_sink_getter()
            except Exception:
                sink = None
            return str(sink) if sink else None
        return None

    def _engine_running(self) -> bool:
        if callable(self._engine_running_getter):
            try:
                return bool(self._engine_running_getter())
            except Exception:
                return True
        return True

    def _monitor_target(self):
        if self.monitor_mode() == "pre":
            return ENGINE_INPUT_NODE
        return self._target_sink()

    def _describe_target(self, mode: str, target) -> str:
        if mode == "pre":
            return f"AudioLab input (before EQ, {ENGINE_INPUT_NODE})"
        if target:
            return f"{target} (after EQ)"
        return "default output (after EQ)"

    def start(self):
        if not self._available:
            return
        self._user_stopped = False
        self._resume_on_show = False
        if self._process is not None:
            return
        mode = self.monitor_mode()
        if mode == "pre" and not self._engine_running():
            self.status_label.setText(
                "Before-EQ capture needs the AudioLab EQ engine running. Start the EQ first, or choose After EQ.")
            return
        target = self._monitor_target()
        command = [
            "--record", "--raw", "--format", "f32",
            "--rate", str(SAMPLE_RATE), "--channels", str(CHANNELS),
            "-P", "{ stream.capture.sink=true }",
        ]
        if target:
            command += ["--target", target]
        command += ["-"]

        process = QProcess(self)
        process.setProcessChannelMode(QProcess.ProcessChannelMode.SeparateChannels)
        process.readyReadStandardOutput.connect(self._read_stdout)
        process.readyReadStandardError.connect(self._read_stderr)
        process.finished.connect(self._on_finished)
        process.errorOccurred.connect(self._on_error)
        process.started.connect(self._on_started)
        self._process = process
        self._capture_display = self._describe_target(mode, target)
        self._buffer.clear()
        self._stderr = []
        self._silent_since = None
        self._silence_hint_shown = False
        self._bars = np.zeros(BAND_COUNT)
        self._peaks = np.zeros(BAND_COUNT)
        self.visualizer.reset()
        self.start_btn.setEnabled(False)
        self.stop_btn.setEnabled(True)
        self.status_label.setText(f"Starting capture on {self._capture_display}...")
        process.start("pw-cat", command)

    def _on_started(self):
        if self._process is None:
            return
        self.status_label.setText(f"Capturing {self._capture_display}")
        self._timer.start()

    def _on_error(self, _error):
        process = self._process
        detail = process.errorString() if process is not None else "unknown error"
        self._stop_capture()
        self.status_label.setText(f"Could not start capture: {detail}")

    def _on_finished(self, exit_code, _exit_status):
        if self._process is None:
            return
        detail = self._drain_stderr()
        self._stop_capture()
        if detail:
            self.status_label.setText(f"Capture stopped: {detail[-240:]}")
        elif exit_code not in (0, None):
            self.status_label.setText(f"Capture stopped unexpectedly (exit code {exit_code}).")
        else:
            self.status_label.setText("Capture stopped.")

    def _read_stdout(self):
        process = self._process
        if process is None:
            return
        data = bytes(process.readAllStandardOutput())
        if not data:
            return
        self._buffer.extend(data)
        limit = SAMPLE_RATE * FRAME_BYTES  # about one second
        if len(self._buffer) > limit:
            trim = len(self._buffer) - limit
            trim -= trim % FRAME_BYTES
            if trim > 0:
                del self._buffer[:trim]

    def _read_stderr(self):
        if self._process is not None:
            self._drain_stderr()

    def _drain_stderr(self) -> str:
        """Read pending pw-cat stderr and return the collected message text."""
        process = self._process
        text = ""
        if process is not None:
            try:
                text = bytes(process.readAllStandardError()).decode("utf-8", "replace")
            except Exception:
                text = ""
        if text.strip():
            self._stderr.append(text.strip())
            self._stderr = self._stderr[-4:]
        parts = [" ".join(chunk.split()) for chunk in self._stderr if chunk.strip()]
        return " | ".join(parts)

    def _refresh_frame(self):
        frame_bytes = FRAME_BYTES
        if len(self._buffer) < FFT_SIZE * frame_bytes // 4:
            return
        usable = len(self._buffer) - (len(self._buffer) % frame_bytes)
        if usable <= 0:
            return
        raw = bytes(self._buffer[:usable])
        samples = np.frombuffer(raw, dtype=np.float32)
        if samples.size % CHANNELS:
            samples = samples[: samples.size - (samples.size % CHANNELS)]
        if samples.size == 0:
            return
        mono = samples.reshape(-1, CHANNELS).mean(axis=1)
        bars, waveform, rms_db = compute_visualizer_frame(mono)
        self._bars = np.maximum(bars, self._bars * 0.82)
        self._peaks = np.maximum(self._bars, self._peaks - 0.015)
        self.visualizer.set_frame(self._bars, self._peaks, waveform, rms_db)
        self._update_silence_hint(rms_db)
        keep = FFT_SIZE * 2 * frame_bytes
        if len(self._buffer) > keep:
            trim = len(self._buffer) - keep
            trim -= trim % frame_bytes
            if trim > 0:
                del self._buffer[:trim]

    def _update_silence_hint(self, rms_db: float):
        """Tell the user when capture is live but the monitor has been silent."""
        if self._process is None:
            return
        now = time.monotonic()
        if rms_db < SILENCE_DB:
            if self._silent_since is None:
                self._silent_since = now
            elif not self._silence_hint_shown and now - self._silent_since >= SILENCE_HINT_SECONDS:
                self._silence_hint_shown = True
                self.status_label.setText(
                    f"No audio detected on {self._capture_display}. Nothing may be playing, or "
                    "the output device is idle or suspended.")
            return
        if self._silence_hint_shown:
            self._silence_hint_shown = False
            self.status_label.setText(f"Capturing {self._capture_display}")
        self._silent_since = None

    def _stop_capture(self):
        self._timer.stop()
        process = self._process
        self._process = None
        if process is not None:
            for signal, slot in (
                (process.readyReadStandardOutput, self._read_stdout),
                (process.readyReadStandardError, self._read_stderr),
                (process.finished, self._on_finished),
                (process.errorOccurred, self._on_error),
                (process.started, self._on_started),
            ):
                try:
                    signal.disconnect(slot)
                except Exception:
                    pass
            if process.state() != QProcess.ProcessState.NotRunning:
                process.terminate()
                if not process.waitForFinished(300):
                    process.kill()
                    process.waitForFinished(300)
            process.deleteLater()
        self._buffer.clear()
        self._bars = np.zeros(BAND_COUNT)
        self._peaks = np.zeros(BAND_COUNT)
        self._silent_since = None
        self._silence_hint_shown = False
        self.visualizer.reset()
        self.start_btn.setEnabled(self._available)
        self.stop_btn.setEnabled(False)

    def stop(self):
        self._user_stopped = True
        self._resume_on_show = False
        self._stop_capture()
        if self._available:
            self.status_label.setText("Stopped.")

    def shutdown(self):
        self._resume_on_show = False
        self._stop_capture()

    def showEvent(self, event):
        super().showEvent(event)
        if not self._available or self._user_stopped or self._process is not None:
            return
        if self._resume_on_show or not self._user_stopped:
            self._resume_on_show = False
            QTimer.singleShot(0, self.start)

    def hideEvent(self, event):
        if self._process is not None:
            self._resume_on_show = not self._user_stopped
            self._stop_capture()
            self.status_label.setText("Capture paused while this page is hidden.")
        super().hideEvent(event)
