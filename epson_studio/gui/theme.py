# SPDX-License-Identifier: GPL-3.0-or-later
"""Shared dark studio theme and cross-platform font helpers for Scan Studio for Epson."""
from __future__ import annotations

import sys

UI_FONT = "Apple SD Gothic Neo" if sys.platform == "darwin" else "Malgun Gothic"
MONO_FONT = "Menlo" if sys.platform == "darwin" else "Consolas"
_CSS_UI_FONT = (
    '"Apple SD Gothic Neo"'
    if sys.platform == "darwin"
    else '"Malgun Gothic", "Segoe UI", sans-serif'
)

DARK_STYLESHEET = (
    """
QMainWindow, QWidget {
    background-color: #161920;
    color: #e6ebf2;
    font-family: """
    + _CSS_UI_FONT
    + """;
    font-size: 12px;
}
QGroupBox {
    border: 1px solid #2b3240;
    border-radius: 6px;
    margin-top: 10px;
    padding: 8px;
    font-weight: bold;
    color: #cbd5e1;
}
QGroupBox::title {
    subcontrol-origin: margin;
    left: 10px;
    padding: 0 5px;
}
QPushButton {
    background-color: #252c38;
    border: 1px solid #394354;
    border-radius: 5px;
    padding: 5px 10px;
    color: #f1f5f9;
}
QPushButton:hover {
    background-color: #313a4a;
    border-color: #4f5d75;
}
QPushButton:disabled {
    background-color: #1b2029;
    color: #64748b;
    border-color: #252c38;
}
QPushButton#primaryBtn {
    background-color: #0284c7;
    border-color: #38bdf8;
    font-weight: bold;
}
QPushButton#primaryBtn:hover {
    background-color: #0369a1;
}
QComboBox, QSpinBox, QDoubleSpinBox, QLineEdit, QPlainTextEdit, QListWidget, QTableWidget {
    background-color: #101319;
    border: 1px solid #2e3645;
    border-radius: 4px;
    padding: 3px 6px;
    color: #f8fafc;
}
QTabWidget::pane {
    border: 1px solid #2b3240;
    border-radius: 6px;
}
QTabBar::tab {
    background-color: #1c2029;
    border: 1px solid #2b3240;
    padding: 7px 14px;
    border-top-left-radius: 5px;
    border-top-right-radius: 5px;
    color: #94a3b8;
}
QTabBar::tab:selected {
    background-color: #252c38;
    color: #f8fafc;
    font-weight: bold;
}
QProgressBar {
    background-color: #101319;
    border: 1px solid #2b3240;
    border-radius: 4px;
    text-align: center;
}
QProgressBar::chunk {
    background-color: #0ea5e9;
}
QSlider:horizontal {
    min-height: 18px;
}
QSlider::groove:horizontal {
    height: 4px;
    background: #2b3240;
    border-radius: 2px;
}
QSlider::groove:horizontal:disabled {
    background: #1f2430;
}
QSlider::sub-page:horizontal,
QSlider::add-page:horizontal {
    background: transparent;
    border-radius: 2px;
}
QSlider::handle:horizontal {
    background: #cbd5e1;
    border: 1px solid #475569;
    width: 12px;
    height: 12px;
    margin: -5px 0;
    border-radius: 6px;
}
QSlider::handle:horizontal:hover {
    background: #f8fafc;
    border-color: #94a3b8;
}
QSlider::handle:horizontal:disabled {
    background: #475569;
    border-color: #334155;
}
"""
)
