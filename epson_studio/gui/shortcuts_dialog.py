# SPDX-License-Identifier: GPL-3.0-or-later
"""Shortcuts and hidden tips help dialog for Scan Studio for Epson."""
from __future__ import annotations

from typing import Optional

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QDialog, QHBoxLayout, QPushButton, QTextBrowser, QVBoxLayout, QWidget

from ..i18n import tr
from .theme import (
    BG_CONTROL,
    BG_PANEL,
    BG_WINDOW,
    BORDER_HAIRLINE,
    DARK_STYLESHEET,
    TEXT_PRIMARY,
    TEXT_SECONDARY,
)


def _kbd(label: str) -> str:
    return (
        f'<span style="background-color:{BG_CONTROL}; color:{TEXT_PRIMARY}; '
        f'border:1px solid #4a4a4a; padding:1px 5px; font-family:monospace; '
        f'font-size:11px; font-weight:bold;">{label}</span>'
    )


def _row(keys_html: str, desc: str) -> str:
    return (
        f'<tr>'
        f'<td style="padding:5px 10px 5px 0px; white-space:nowrap; vertical-align:top;">{keys_html}</td>'
        f'<td style="padding:5px 0px; color:{TEXT_PRIMARY}; vertical-align:top;">{desc}</td>'
        f'</tr>'
    )


def _section(title: str, rows_html: str) -> str:
    return (
        f'<h3 style="color:#ffffff; margin:14px 0px 6px 0px; padding-bottom:3px; '
        f'border-bottom:1px solid {BORDER_HAIRLINE}; font-size:13px;">{title}</h3>'
        f'<table cellspacing="0" cellpadding="0" width="100%">{rows_html}</table>'
    )


def build_shortcuts_help_html() -> str:
    """Return dark-themed localized HTML documenting keyboard shortcuts and workflow tips."""
    common = _section(
        tr("shortcuts.sec_common"),
        "".join([
            _row(_kbd("Tab"), tr("shortcuts.common_tab")),
            _row(_kbd("1") + " ~ " + _kbd("9"), tr("shortcuts.common_1_9")),
            _row(_kbd("Shift") + " + " + _kbd("1~9"), tr("shortcuts.common_shift_1_9")),
            _row(_kbd("2"), tr("shortcuts.common_2")),
        ]),
    )
    tab1 = _section(
        tr("shortcuts.sec_tab1"),
        "".join([
            _row(_kbd("Ctrl") + " + " + tr("shortcuts.tab1_wheel_key"), tr("shortcuts.tab1_wheel")),
            _row(tr("shortcuts.tab1_drag_key"), tr("shortcuts.tab1_drag")),
            _row(tr("shortcuts.tab1_rclick_frame_key"), tr("shortcuts.tab1_rclick_frame")),
            _row(tr("shortcuts.tab1_rclick_empty_key"), tr("shortcuts.tab1_rclick_empty")),
            _row(_kbd("Ctrl") + " + " + tr("shortcuts.tab1_ctrl_click_key"), tr("shortcuts.tab1_ctrl_click")),
            _row(_kbd("Delete") + " / " + _kbd("Backspace"), tr("shortcuts.tab1_del")),
            _row(tr("shortcuts.tab1_rot_key"), tr("shortcuts.tab1_rot", shift=_kbd("Shift"))),
            _row(_kbd("Shift") + " " + tr("shortcuts.tab1_autofit_key"), tr("shortcuts.tab1_autofit")),
        ]),
    )
    tab2 = _section(
        tr("shortcuts.sec_tab2"),
        "".join([
            _row(_kbd("Space") + " " + tr("shortcuts.tab2_space_key"), tr("shortcuts.tab2_space")),
            _row(_kbd("J"), tr("shortcuts.tab2_j")),
            _row(_kbd("Ctrl") + " + " + tr("shortcuts.tab2_wheel_key"), tr("shortcuts.tab2_wheel")),
            _row(tr("shortcuts.tab2_dclick_key"), tr("shortcuts.tab2_dclick")),
            _row(tr("shortcuts.tab2_sld_key"), tr("shortcuts.tab2_sld")),
            _row("<b>SPLIT</b>", tr("shortcuts.tab2_split")),
            _row(tr("shortcuts.tab2_straighten_key", esc=_kbd("Esc")), tr("shortcuts.tab2_straighten", esc=_kbd("Esc"))),
            _row(tr("shortcuts.tab2_hud_key"), tr("shortcuts.tab2_hud")),
        ]),
    )
    tips = _section(
        tr("shortcuts.sec_tips"),
        "".join([
            _row(tr("shortcuts.tip_wf_key"), tr("shortcuts.tip_wf")),
            _row(tr("shortcuts.tip_apply_all_key"), tr("shortcuts.tip_apply_all")),
            _row(tr("shortcuts.tip_flip_key"), tr("shortcuts.tip_flip")),
            _row(tr("shortcuts.tip_lock_key"), tr("shortcuts.tip_lock")),
            _row(tr("shortcuts.tip_focus_key"), tr("shortcuts.tip_focus", up=_kbd("↑"), down=_kbd("↓"))),
            _row(tr("shortcuts.tip_save_dir_key"), tr("shortcuts.tip_save_dir")),
        ]),
    )
    return (
        f'<div style="background-color:{BG_WINDOW}; color:{TEXT_PRIMARY}; font-size:12px; line-height:1.55;">'
        f'<p style="color:{TEXT_SECONDARY}; margin-top:0px;">{tr("shortcuts.intro")}</p>'
        f"{common}{tab1}{tab2}{tips}"
        "</div>"
    )


class ShortcutsHelpDialog(QDialog):
    """Resizable dark-themed dialog listing keyboard shortcuts and hidden workflow tips."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("shortcuts.title"))
        self.resize(640, 580)
        self.setStyleSheet(DARK_STYLESHEET)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 12, 12, 10)
        lay.setSpacing(8)

        self._browser = QTextBrowser(self)
        self._browser.setOpenExternalLinks(False)
        self._browser.setStyleSheet(
            f"QTextBrowser {{ background-color: {BG_PANEL}; color: {TEXT_PRIMARY}; "
            f"border: 1px solid {BORDER_HAIRLINE}; border-radius: 3px; padding: 10px; }}"
        )
        self._browser.setHtml(build_shortcuts_help_html())
        lay.addWidget(self._browser, stretch=1)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        self.btn_close = QPushButton(tr("common.close"))
        self.btn_close.setDefault(True)
        self.btn_close.clicked.connect(self.accept)
        btn_row.addWidget(self.btn_close)
        lay.addLayout(btn_row)


def show_shortcuts_dialog(parent: Optional[QWidget] = None) -> None:
    """Open the ShortcutsHelpDialog modally centered on parent."""
    dlg = ShortcutsHelpDialog(parent=parent)
    dlg.exec_()
