# SPDX-License-Identifier: GPL-3.0-or-later
"""Shared Neutral Grey flat studio theme tokens, QSS, and font helpers for Scan Studio for Epson."""
from __future__ import annotations

import sys

UI_FONT = "Apple SD Gothic Neo" if sys.platform == "darwin" else "Malgun Gothic"
MONO_FONT = "Menlo" if sys.platform == "darwin" else "Consolas"
_CSS_UI_FONT = (
    '"Apple SD Gothic Neo"'
    if sys.platform == "darwin"
    else '"Malgun Gothic", "Segoe UI", sans-serif'
)

# Neutral Grey palette (zero blue tint for accurate film color judgment)
BG_WINDOW = "#1e1e1e"
BG_TITLEBAR = "#1b1b1b"
BG_CANVAS = "#171717"
BG_BED = "#222222"
BG_PANEL = "#242424"
BG_INPUT = "#1b1b1b"
BG_CONTROL = "#2d2d2d"
BG_CONTROL_HOVER = "#383838"
BG_CONTROL_ACTIVE = "#4a4a4a"
BORDER_HAIRLINE = "#333333"
BORDER_CONTROL = "#3a3a3a"
TEXT_PRIMARY = "#e0e0e0"
TEXT_SECONDARY = "#9a9a9a"
TEXT_DISABLED = "#5c5c5c"
ACCENT_WHITE = "#e0e0e0"
STATUS_OK = "#78c68a"
STATUS_WARN = "#d9a04b"
STATUS_ERR = "#d96b6b"

DARK_STYLESHEET = (
    f"""
QMainWindow, QWidget {{
    background-color: {BG_WINDOW};
    color: {TEXT_PRIMARY};
    font-family: {_CSS_UI_FONT};
    font-size: 12px;
}}
QDialog {{
    background-color: {BG_WINDOW};
    color: {TEXT_PRIMARY};
}}
QSplitter::handle {{
    background-color: {BORDER_HAIRLINE};
}}
QSplitter::handle:horizontal {{
    width: 1px;
}}
QSplitter::handle:vertical {{
    height: 1px;
}}
QSplitter::handle:hover {{
    background-color: #5a5a5a;
}}
QGroupBox {{
    background-color: transparent;
    border: 1px solid {BORDER_HAIRLINE};
    border-radius: 3px;
    margin-top: 9px;
    padding: 6px;
    font-weight: bold;
    color: #cfcfcf;
}}
QGroupBox::title {{
    subcontrol-origin: margin;
    left: 8px;
    padding: 0 4px;
    color: {TEXT_SECONDARY};
    font-size: 11px;
}}
QPushButton {{
    background-color: {BG_CONTROL};
    border: 1px solid {BORDER_CONTROL};
    border-radius: 3px;
    padding: 4px 9px;
    color: {TEXT_PRIMARY};
}}
QPushButton:hover {{
    background-color: {BG_CONTROL_HOVER};
    border-color: #4f4f4f;
}}
QPushButton:pressed {{
    background-color: {BG_CONTROL_ACTIVE};
}}
QPushButton:checked {{
    background-color: {BG_CONTROL_ACTIVE};
    border-color: #707070;
    color: #ffffff;
    font-weight: bold;
}}
QPushButton:disabled {{
    background-color: #212121;
    color: {TEXT_DISABLED};
    border-color: #2d2d2d;
}}
QPushButton#primaryBtn {{
    background-color: {ACCENT_WHITE};
    border: 1px solid {ACCENT_WHITE};
    color: #161616;
    font-weight: bold;
}}
QPushButton#primaryBtn:hover {{
    background-color: #f5f5f5;
    border-color: #f5f5f5;
}}
QPushButton#primaryBtn:pressed {{
    background-color: #c8c8c8;
}}
QPushButton#primaryBtn:disabled {{
    background-color: #2b2b2b;
    border-color: #333333;
    color: {TEXT_DISABLED};
}}
QComboBox, QSpinBox, QDoubleSpinBox, QLineEdit, QPlainTextEdit, QListWidget, QTableWidget {{
    background-color: {BG_INPUT};
    border: 1px solid {BORDER_HAIRLINE};
    border-radius: 3px;
    padding: 3px 5px;
    color: {TEXT_PRIMARY};
    selection-background-color: {BG_CONTROL_ACTIVE};
    selection-color: #ffffff;
}}
QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QLineEdit:focus, QPlainTextEdit:focus {{
    border-color: #666666;
}}
QComboBox::drop-down {{
    border: none;
    width: 18px;
}}
QComboBox QAbstractItemView {{
    background-color: #202020;
    border: 1px solid {BORDER_CONTROL};
    color: {TEXT_PRIMARY};
    selection-background-color: {BG_CONTROL_ACTIVE};
    selection-color: #ffffff;
}}
QListWidget::item {{
    padding: 2px 4px;
    border-bottom: 1px solid #232323;
}}
QListWidget::item:selected {{
    background-color: #353535;
    color: #ffffff;
}}
QCheckBox {{
    spacing: 5px;
    color: {TEXT_PRIMARY};
}}
QCheckBox:disabled {{
    color: {TEXT_DISABLED};
}}
QTabWidget::pane {{
    border: none;
    background-color: {BG_WINDOW};
}}
QTabBar::tab {{
    background-color: #1f1f1f;
    border: 1px solid {BORDER_HAIRLINE};
    border-bottom: none;
    padding: 5px 12px;
    border-top-left-radius: 3px;
    border-top-right-radius: 3px;
    color: {TEXT_SECONDARY};
}}
QTabBar::tab:selected {{
    background-color: {BG_PANEL};
    color: #ffffff;
    font-weight: bold;
}}
QProgressBar {{
    background-color: {BG_INPUT};
    border: 1px solid {BORDER_HAIRLINE};
    border-radius: 2px;
    text-align: center;
    color: {TEXT_PRIMARY};
    font-size: 10px;
    max-height: 14px;
}}
QProgressBar::chunk {{
    background-color: {ACCENT_WHITE};
}}
QSlider:horizontal {{
    min-height: 18px;
}}
QSlider::groove:horizontal {{
    height: 2px;
    background: #383838;
    border-radius: 1px;
}}
QSlider::groove:horizontal:disabled {{
    background: #282828;
}}
QSlider::sub-page:horizontal,
QSlider::add-page:horizontal {{
    background: transparent;
    border-radius: 1px;
}}
QSlider::handle:horizontal {{
    background: #d0d0d0;
    border: 1px solid #1e1e1e;
    width: 10px;
    height: 10px;
    margin: -4px 0;
    border-radius: 5px;
}}
QSlider::handle:horizontal:hover {{
    background: #ffffff;
}}
QSlider::handle:horizontal:disabled {{
    background: {TEXT_DISABLED};
    border-color: #2b2b2b;
}}
QScrollArea {{
    border: none;
    background-color: transparent;
}}
QScrollBar:vertical {{
    background: transparent;
    width: 6px;
    margin: 0;
}}
QScrollBar::handle:vertical {{
    background: #3a3a3a;
    border-radius: 3px;
    min-height: 24px;
}}
QScrollBar::handle:vertical:hover {{
    background: #555555;
}}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
    height: 0;
}}
QScrollBar:horizontal {{
    background: transparent;
    height: 6px;
    margin: 0;
}}
QScrollBar::handle:horizontal {{
    background: #3a3a3a;
    border-radius: 3px;
    min-width: 24px;
}}
QScrollBar::handle:horizontal:hover {{
    background: #555555;
}}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{
    width: 0;
}}
QToolTip {{
    background-color: #2a2a2a;
    color: {TEXT_PRIMARY};
    border: 1px solid #4a4a4a;
    padding: 3px 6px;
}}
"""
)
