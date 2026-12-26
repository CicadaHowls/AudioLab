"""Palette-aware style colors shared by AudioLab's widgets."""
from __future__ import annotations

from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication


def mix_palette_colors(first: QColor, second: QColor, first_weight: float) -> QColor:
    weight = max(0.0, min(1.0, float(first_weight)))
    return QColor(
        round(first.red() * weight + second.red() * (1.0 - weight)),
        round(first.green() * weight + second.green() * (1.0 - weight)),
        round(first.blue() * weight + second.blue() * (1.0 - weight)),
    )


def theme_colors(palette: QPalette | None = None) -> dict[str, str]:
    """Stylesheet colors that follow the active Qt palette.

    Light-theme values are the original fixed colors. Dark palettes (Breeze
    Dark on KDE) get palette-derived surfaces and readable muted text instead
    of light-only hex values painted onto a dark window.
    """
    if palette is None:
        app = QApplication.instance()
        palette = app.palette() if app is not None else None
    if palette is None or palette.color(QPalette.ColorRole.Window).lightness() >= 128:
        return {
            "group_border": "#d8dee8",
            "nav_text": "#4a5568",
            "nav_hover_bg": "#eef3fa",
            "nav_hover_text": "#1f4e79",
            "nav_checked": "#0b65c2",
            "card_bg": "#f7f9fc",
            "card_border": "#e1e6ee",
            "muted": "#5f6b7a",
            "badge_bg": "#eef3fa",
            "badge_text": "#35506f",
            "warning": "#8a5a00",
        }
    window = palette.color(QPalette.ColorRole.Window)
    text = palette.color(QPalette.ColorRole.Text)
    button = palette.color(QPalette.ColorRole.Button)
    mid = palette.color(QPalette.ColorRole.Mid)
    highlight = palette.color(QPalette.ColorRole.Highlight)
    muted = mix_palette_colors(text, window, 0.68).name()
    return {
        "group_border": mid.name(),
        "nav_text": muted,
        "nav_hover_bg": button.name(),
        "nav_hover_text": text.name(),
        "nav_checked": highlight.name(),
        "card_bg": button.name(),
        "card_border": mid.name(),
        "muted": muted,
        "badge_bg": button.name(),
        "badge_text": muted,
        "warning": mix_palette_colors(QColor("#f0b357"), window, 0.85).name(),
    }
