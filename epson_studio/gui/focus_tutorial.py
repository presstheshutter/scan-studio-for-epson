# SPDX-License-Identifier: GPL-3.0-or-later
"""Guided tutorial prompt and step-by-step banner for FocusCalibrationDialog."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Optional

from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtWidgets import (
    QCheckBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..focus import FocusMeasurement, find_best_focus_measurement
from ..i18n import tr

SKIP_TUTORIAL_PROMPT_KEY = "focus_cal/skip_tutorial_prompt"

CHOICE_TUTORIAL = "tutorial"
CHOICE_NORMAL = "normal"
CHOICE_CANCEL = "cancel"

_DUPLICATE_HEIGHT_TOL_MM = 0.02


def should_skip_tutorial_prompt(settings: Optional[Any]) -> bool:
    """Return True when the user previously chose not to show the tutorial entry prompt."""
    if settings is None:
        return False
    raw = settings.value(SKIP_TUTORIAL_PROMPT_KEY, False)
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, (int, float)):
        return bool(raw)
    if isinstance(raw, str):
        return raw.strip().lower() in ("true", "1", "yes", "on")
    return False


def set_skip_tutorial_prompt(settings: Optional[Any], skip: bool) -> None:
    """Persist whether to skip the tutorial entry prompt and open normal mode directly."""
    if settings is None:
        return
    settings.setValue(SKIP_TUTORIAL_PROMPT_KEY, bool(skip))
    if hasattr(settings, "sync"):
        settings.sync()


@dataclass(frozen=True)
class FocusTutorialState:
    """Computed UI state for the guided focus-calibration tutorial banner."""

    step: int
    measurement_count: int
    distinct_height_count: int
    progress_badge: str
    title: str
    body: str
    highlight_best: Optional[str]
    duplicate_height_warning: Optional[str]
    can_complete: bool


def count_distinct_heights(measurements: list[FocusMeasurement]) -> int:
    """Count unique measured holder heights using _DUPLICATE_HEIGHT_TOL_MM clustering."""
    distinct: list[float] = []
    for h in sorted(float(m.height_mm) for m in measurements):
        if not distinct or abs(h - distinct[-1]) > _DUPLICATE_HEIGHT_TOL_MM:
            distinct.append(h)
    return len(distinct)


def compute_tutorial_state(
    measurements: list[FocusMeasurement],
    current_height_mm: Optional[float] = None,
) -> FocusTutorialState:
    """Compute step guidance (1..3), best-height callout, and duplicate-height hint."""
    count = len(measurements)
    distinct_count = count_distinct_heights(measurements)
    duplicate_warning: Optional[str] = None
    if count >= 1 and distinct_count < 3 and current_height_mm is not None:
        if any(abs(m.height_mm - current_height_mm) <= _DUPLICATE_HEIGHT_TOL_MM for m in measurements):
            duplicate_warning = tr("focus_tut.dup_warning", height=current_height_mm)

    if count == 0:
        return FocusTutorialState(
            step=1,
            measurement_count=0,
            distinct_height_count=0,
            progress_badge=tr("focus_tut.s1_badge"),
            title=tr("focus_tut.s1_title"),
            body=tr("focus_tut.s1_body"),
            highlight_best=None,
            duplicate_height_warning=None,
            can_complete=False,
        )

    if distinct_count < 3:
        remaining = 3 - distinct_count
        badge = (
            tr("focus_tut.s2_badge_same", distinct=distinct_count)
            if count == distinct_count
            else tr("focus_tut.s2_badge_dup", distinct=distinct_count, count=count)
        )
        return FocusTutorialState(
            step=2,
            measurement_count=count,
            distinct_height_count=distinct_count,
            progress_badge=badge,
            title=tr("focus_tut.s2_title"),
            body=tr("focus_tut.s2_body", remaining=remaining),
            highlight_best=None,
            duplicate_height_warning=duplicate_warning,
            can_complete=False,
        )

    badge = (
        tr("focus_tut.s3_badge", distinct=distinct_count)
        if distinct_count <= 5
        else tr("focus_tut.s3_badge_many", distinct=distinct_count)
    )
    best = find_best_focus_measurement(measurements)
    highlight_best: Optional[str] = None
    if best is not None:
        highlight_best = tr("focus_tut.best_callout", height=best.height_mm, score=best.laplacian_score)
    return FocusTutorialState(
        step=3,
        measurement_count=count,
        distinct_height_count=distinct_count,
        progress_badge=badge,
        title=tr("focus_tut.s3_title"),
        body=tr("focus_tut.s3_body"),
        highlight_best=highlight_best,
        duplicate_height_warning=duplicate_warning,
        can_complete=True,
    )


class FocusTutorialPromptDialog(QDialog):
    """Entry prompt asking whether to launch FocusCalibrationDialog in tutorial mode."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("focus_tut.prompt_title"))
        self.setModal(True)
        self.setMinimumWidth(420)
        self.choice: str = CHOICE_CANCEL

        root = QVBoxLayout(self)
        root.setSpacing(10)

        lbl_title = QLabel(tr("focus_tut.prompt_heading"))
        lbl_title.setStyleSheet("font-size: 14px; font-weight: bold; color: #e0e0e0;")
        lbl_title.setWordWrap(True)
        root.addWidget(lbl_title)

        lbl_desc = QLabel(tr("focus_tut.prompt_desc"))
        lbl_desc.setStyleSheet("color: #b4b4b4;")
        lbl_desc.setWordWrap(True)
        root.addWidget(lbl_desc)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        self.btn_yes = QPushButton(tr("focus_tut.btn_yes"))
        self.btn_yes.setObjectName("primaryBtn")
        self.btn_yes.clicked.connect(self._on_yes)

        self.btn_no = QPushButton(tr("focus_tut.btn_no"))
        self.btn_no.clicked.connect(self._on_no)

        self.btn_cancel = QPushButton(tr("common.cancel"))
        self.btn_cancel.clicked.connect(self._on_cancel)

        btn_row.addWidget(self.btn_yes)
        btn_row.addWidget(self.btn_no)
        btn_row.addStretch(1)
        btn_row.addWidget(self.btn_cancel)
        root.addLayout(btn_row)

        self.chk_skip = QCheckBox(tr("focus_tut.chk_skip"))
        self.chk_skip.setChecked(False)
        root.addWidget(self.chk_skip)

        self.btn_yes.setDefault(True)

    def dont_ask_again(self) -> bool:
        return bool(self.chk_skip.isChecked())

    def _on_yes(self) -> None:
        self.choice = CHOICE_TUTORIAL
        self.accept()

    def _on_no(self) -> None:
        self.choice = CHOICE_NORMAL
        self.accept()

    def _on_cancel(self) -> None:
        self.choice = CHOICE_CANCEL
        self.reject()


def prompt_focus_tutorial_mode(
    settings: Optional[Any] = None,
    parent: Optional[QWidget] = None,
    dialog_factory: Optional[Callable[[Optional[QWidget]], FocusTutorialPromptDialog]] = None,
) -> Optional[bool]:
    """Return True (tutorial), False (normal), or None (cancelled)."""
    if should_skip_tutorial_prompt(settings):
        return False

    factory = dialog_factory if dialog_factory is not None else FocusTutorialPromptDialog
    dlg = factory(parent)
    result = dlg.exec_()
    if result != QDialog.Accepted or dlg.choice == CHOICE_CANCEL:
        return None

    if dlg.dont_ask_again():
        set_skip_tutorial_prompt(settings, True)

    return dlg.choice == CHOICE_TUTORIAL


class FocusTutorialBannerWidget(QFrame):
    """Collapsible top guide banner displaying the current tutorial step inside FocusCalibrationDialog."""

    closeRequested = pyqtSignal()
    completeRequested = pyqtSignal()

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("focusTutorialBanner")
        self.current_state: Optional[FocusTutorialState] = None

        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 10)
        root.setSpacing(6)

        header = QHBoxLayout()
        header.setSpacing(8)
        self._lbl_badge = QLabel()
        self._lbl_badge.setAlignment(Qt.AlignCenter)
        self._lbl_title = QLabel()
        self._lbl_title.setStyleSheet("font-weight: bold; font-size: 13px; color: #e0e0e0; background: transparent; border: none;")

        self._btn_complete = QPushButton(tr("focus_tut.btn_complete"))
        self._btn_complete.setObjectName("primaryBtn")
        self._btn_complete.setAutoDefault(False)
        self._btn_complete.setDefault(False)
        self._btn_complete.clicked.connect(self.completeRequested.emit)
        self._btn_complete.setVisible(False)

        self._btn_exit = QPushButton(tr("focus_tut.btn_exit"))
        self._btn_exit.setAutoDefault(False)
        self._btn_exit.setDefault(False)
        self._btn_exit.clicked.connect(self.closeRequested.emit)

        header.addWidget(self._lbl_badge)
        header.addWidget(self._lbl_title)
        header.addStretch(1)
        header.addWidget(self._btn_complete)
        header.addWidget(self._btn_exit)
        root.addLayout(header)

        self._lbl_body = QLabel()
        self._lbl_body.setWordWrap(True)
        self._lbl_body.setStyleSheet("color: #d4d4d4; background: transparent; border: none;")
        root.addWidget(self._lbl_body)

        self._lbl_best = QLabel()
        self._lbl_best.setWordWrap(True)
        self._lbl_best.setStyleSheet(
            "color: #86efac; font-weight: bold; background-color: #052e16; "
            "border: 1px solid #16a34a; border-radius: 4px; padding: 5px 8px;"
        )
        self._lbl_best.setVisible(False)
        root.addWidget(self._lbl_best)

        self._lbl_warn = QLabel()
        self._lbl_warn.setWordWrap(True)
        self._lbl_warn.setStyleSheet(
            "color: #fde68a; background-color: #451a03; "
            "border: 1px solid #d97706; border-radius: 4px; padding: 4px 8px;"
        )
        self._lbl_warn.setVisible(False)
        root.addWidget(self._lbl_warn)

        self.update_state([], current_height_mm=None)

    def set_busy(self, busy: bool) -> None:
        self._btn_complete.setEnabled(not busy)
        self._btn_exit.setEnabled(not busy)

    def update_state(
        self,
        measurements: list[FocusMeasurement],
        current_height_mm: Optional[float] = None,
    ) -> FocusTutorialState:
        state = compute_tutorial_state(measurements, current_height_mm=current_height_mm)
        self.current_state = state

        accent = "#78c68a" if state.step == 3 else "#5c5c5c"
        bg = "#1f2621" if state.step == 3 else "#242424"
        badge_bg = "#2e5437" if state.step == 3 else "#3a3a3a"
        self.setStyleSheet(
            f"QFrame#focusTutorialBanner {{ background-color: {bg}; border: 1px solid {accent}; border-radius: 3px; }}"
        )
        self._lbl_badge.setText(state.progress_badge)
        self._lbl_badge.setStyleSheet(
            f"background-color: {badge_bg}; color: #e0e0e0; border: none; border-radius: 3px; "
            "padding: 2px 8px; font-weight: bold; font-size: 11px;"
        )
        self._lbl_title.setText(state.title)
        self._lbl_body.setText(state.body)

        self._btn_complete.setVisible(state.can_complete)
        if state.highlight_best:
            self._lbl_best.setText(state.highlight_best)
            self._lbl_best.setVisible(True)
        else:
            self._lbl_best.setVisible(False)

        if state.duplicate_height_warning:
            self._lbl_warn.setText(state.duplicate_height_warning)
            self._lbl_warn.setVisible(True)
        else:
            self._lbl_warn.setVisible(False)

        return state
