"""Small Qt response plot used by the advanced equalizer page."""
import math
from PySide6.QtCore import Qt, QPointF
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QPalette
from PySide6.QtWidgets import QWidget
from audiolab.dsp.response import profile_response


class ResponseGraph(QWidget):
    def __init__(self, profile, parent=None):
        super().__init__(parent)
        self.profile = profile
        self.setMinimumHeight(220)
        self.setMaximumHeight(270)

    def set_profile(self, profile):
        self.profile = profile
        self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        rect = self.rect().adjusted(54, 26, -18, -34)
        if rect.width() <= 0 or rect.height() <= 0:
            return

        palette = self.palette()
        text_color = palette.color(QPalette.ColorRole.WindowText)
        grid_color = QColor(text_color)
        grid_color.setAlpha(55)
        border = QPen(grid_color, 1)
        painter.setPen(text_color)
        painter.drawText(10, 19, "Combined response (dB)")

        low_db, high_db = -18.0, 18.0
        left, top, width, height = rect.x(), rect.y(), rect.width(), rect.height()
        for db in range(-18, 19, 6):
            y = top + (high_db - db) / (high_db - low_db) * height
            painter.setPen(border)
            painter.drawLine(int(left), int(y), int(left + width), int(y))
            painter.setPen(text_color)
            painter.drawText(8, int(y + 4), f"{db}")

        min_freq, max_freq = 20.0, 20000.0
        ticks = (20, 50, 100, 250, 500, 1000, 2500, 5000, 10000, 20000)
        for frequency in ticks:
            ratio = math.log10(frequency / min_freq) / math.log10(max_freq / min_freq)
            x = left + ratio * width
            painter.setPen(border)
            painter.drawLine(int(x), int(top), int(x), int(top + height))
            painter.setPen(text_color)
            label = f"{frequency // 1000}k" if frequency >= 1000 else str(frequency)
            painter.drawText(QPointF(x - 12, top + height + 20), label)

        frequencies, response = profile_response(self.profile)
        path = QPainterPath()
        started = False
        for frequency, db in zip(frequencies, response):
            ratio_x = math.log10(float(frequency) / min_freq) / math.log10(max_freq / min_freq)
            ratio_y = (high_db - float(db)) / (high_db - low_db)
            x = left + ratio_x * width
            y = top + ratio_y * height
            if not started:
                path.moveTo(x, y)
                started = True
            else:
                path.lineTo(x, y)
        line = QPen(QColor(75, 180, 255), 2.2)
        painter.setPen(line)
        painter.setClipRect(rect)
        painter.drawPath(path)
