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
            duplicate_warning = (
                f"안내: {current_height_mm:.2f} mm는 이미 측정했습니다. "
                "홀더 높이를 바꿨다면 '현재 홀더 높이(mm)' 입력값도 함께 수정해 주세요."
            )

    if count == 0:
        return FocusTutorialState(
            step=1,
            measurement_count=0,
            distinct_height_count=0,
            progress_badge="1단계 / 3 · 측정 0 / 3~5회",
            title="1단계: 준비 및 기준 높이 측정",
            body=(
                "1) 메인 화면에서 프리뷰 후 피사체(글자·입자·윤곽선)가 있는 프레임을 선택했는지"
                "(또는 중심 X/Y가 필름 위인지) 확인하세요. 첫 측정 후 중심 X/Y와 DPI는 자동 고정됩니다.\n"
                "2) 기본 홀더 높이(예: 2.50 mm)로 장착하고 아래 '100% 크롭 스캔 & 선예도 측정'을 눌러 "
                "기준 측정을 시작하세요."
            ),
            highlight_best=None,
            duplicate_height_warning=None,
            can_complete=False,
        )

    if distinct_count < 3:
        remaining = 3 - distinct_count
        badge = (
            f"2단계 / 3 · 측정 {distinct_count} / 3~5회"
            if count == distinct_count
            else f"2단계 / 3 · 고유 높이 {distinct_count}곳 / 최소 3곳 (총 {count}회)"
        )
        return FocusTutorialState(
            step=2,
            measurement_count=count,
            distinct_height_count=distinct_count,
            progress_badge=badge,
            title="2단계: 홀더 높이 변경 및 반복 측정",
            body=(
                "물리적 필름 홀더 높이(조절기/스페이서)를 한 단계씩 변경하세요"
                "(예: +0.50 mm / -0.50 mm, V700·V850 기준 2.0~4.0 mm 구간).\n"
                "반드시 창 상단의 '현재 홀더 높이(mm)' 입력값도 변경된 높이에 맞춰 수정한 뒤 스캔을 반복하세요 "
                f"(결과 비교까지 서로 다른 높이 {remaining}곳 더 측정)."
            ),
            highlight_best=None,
            duplicate_height_warning=duplicate_warning,
            can_complete=False,
        )

    badge = (
        f"3단계 / 3 · 측정 {distinct_count} / 3~5회 (완료 가능)"
        if distinct_count <= 5
        else f"3단계 / 3 · 측정 {distinct_count}곳 (완료 가능)"
    )
    best = find_best_focus_measurement(measurements)
    highlight_best: Optional[str] = None
    if best is not None:
        highlight_best = (
            f"★ 추천 최적 높이: {best.height_mm:.2f} mm (선예도 {best.laplacian_score:.2f}) — "
            f"필름 홀더 높이 조절기를 {best.height_mm:.2f} mm로 최종 고정하고 스캔을 시작하세요."
        )
    return FocusTutorialState(
        step=3,
        measurement_count=count,
        distinct_height_count=distinct_count,
        progress_badge=badge,
        title="3단계: 결과 비교 및 최적 높이 확정",
        body=(
            "그래프와 하단 측정 표(행 클릭 또는 ↑/↓ 방향키로 100% 크롭 비교)에서 가장 선명한 높이를 확인하세요.\n"
            "원하면 최고 점수 주변(±0.25 mm)에서 4~5회차 미세 측정을 이어갈 수 있습니다."
        ),
        highlight_best=highlight_best,
        duplicate_height_warning=duplicate_warning,
        can_complete=True,
    )


class FocusTutorialPromptDialog(QDialog):
    """Entry prompt asking whether to launch FocusCalibrationDialog in tutorial mode."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("포커스 캘리브레이션 — 튜토리얼 안내")
        self.setModal(True)
        self.setMinimumWidth(420)
        self.choice: str = CHOICE_CANCEL

        root = QVBoxLayout(self)
        root.setSpacing(10)

        lbl_title = QLabel("튜토리얼 모드로 진행하시겠습니까?")
        lbl_title.setStyleSheet("font-size: 14px; font-weight: bold; color: #f8fafc;")
        lbl_title.setWordWrap(True)
        root.addWidget(lbl_title)

        lbl_desc = QLabel(
            "단계별 안내에 따라 홀더 높이를 바꿔가며 3~5회 측정하면 "
            "최적의 홀더 높이를 손쉽게 찾을 수 있습니다."
        )
        lbl_desc.setStyleSheet("color: #cbd5e1;")
        lbl_desc.setWordWrap(True)
        root.addWidget(lbl_desc)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        self.btn_yes = QPushButton("예 (튜토리얼 시작)")
        self.btn_yes.setObjectName("primaryBtn")
        self.btn_yes.clicked.connect(self._on_yes)

        self.btn_no = QPushButton("아니오 (일반 모드)")
        self.btn_no.clicked.connect(self._on_no)

        self.btn_cancel = QPushButton("취소")
        self.btn_cancel.clicked.connect(self._on_cancel)

        btn_row.addWidget(self.btn_yes)
        btn_row.addWidget(self.btn_no)
        btn_row.addStretch(1)
        btn_row.addWidget(self.btn_cancel)
        root.addLayout(btn_row)

        self.chk_skip = QCheckBox("다음부터 묻지 않고 바로 일반 모드로 열기")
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
        self._lbl_title.setStyleSheet("font-weight: bold; font-size: 13px; color: #f8fafc; background: transparent; border: none;")

        self._btn_complete = QPushButton("튜토리얼 완료")
        self._btn_complete.setObjectName("primaryBtn")
        self._btn_complete.setAutoDefault(False)
        self._btn_complete.setDefault(False)
        self._btn_complete.clicked.connect(self.completeRequested.emit)
        self._btn_complete.setVisible(False)

        self._btn_exit = QPushButton("일반 모드로 전환")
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
        self._lbl_body.setStyleSheet("color: #dbeafe; background: transparent; border: none;")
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

        accent = "#22c55e" if state.step == 3 else "#38bdf8"
        bg = "#13221c" if state.step == 3 else "#162235"
        badge_bg = "#166534" if state.step == 3 else "#0369a1"
        self.setStyleSheet(
            f"QFrame#focusTutorialBanner {{ background-color: {bg}; border: 1px solid {accent}; border-radius: 6px; }}"
        )
        self._lbl_badge.setText(state.progress_badge)
        self._lbl_badge.setStyleSheet(
            f"background-color: {badge_bg}; color: #f8fafc; border: none; border-radius: 4px; "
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
