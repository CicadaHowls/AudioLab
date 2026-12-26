from PySide6.QtGui import QColor, QPalette

from audiolab.ui.main_window import _theme_colors


def _palette(window_hex, text_hex, button_hex, mid_hex, highlight_hex):
    palette = QPalette()
    palette.setColor(QPalette.ColorRole.Window, QColor(window_hex))
    palette.setColor(QPalette.ColorRole.Text, QColor(text_hex))
    palette.setColor(QPalette.ColorRole.Button, QColor(button_hex))
    palette.setColor(QPalette.ColorRole.Mid, QColor(mid_hex))
    palette.setColor(QPalette.ColorRole.Highlight, QColor(highlight_hex))
    return palette


def test_light_palette_keeps_original_light_colors():
    colors = _theme_colors(_palette("#efefef", "#000000", "#efefef", "#808080", "#308cc6"))
    assert colors["card_bg"] == "#f7f9fc"
    assert colors["card_border"] == "#e1e6ee"
    assert colors["muted"] == "#5f6b7a"
    assert colors["nav_checked"] == "#0b65c2"


def test_dark_palette_uses_dark_cards_and_readable_muted_text():
    # Breeze Dark values as reported by Qt on the reference KDE session.
    colors = _theme_colors(_palette("#202326", "#fcfcfc", "#292c30", "#373b40", "#3daee9"))
    card = QColor(colors["card_bg"])
    muted = QColor(colors["muted"])
    # The Personalize question cards must not be light panels on a dark window,
    # and the muted answer text must stay readable on the dark card.
    assert card.lightness() < 128
    assert colors["card_bg"] == "#292c30"
    assert colors["card_border"] == "#373b40"
    assert colors["nav_checked"] == "#3daee9"
    assert muted.lightness() > card.lightness() + 80
