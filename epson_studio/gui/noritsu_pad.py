# SPDX-License-Identifier: GPL-3.0-or-later
"""Reusable Noritsu-style CMY+D grading widgets & keyboard helpers for Tab 1 and Tab 2."""
from __future__ import annotations

from dataclasses import replace
from typing import Optional

from PyQt5.QtCore import QSignalBlocker, Qt, pyqtSignal
from PyQt5.QtGui import QFont
from PyQt5.QtWidgets import (
    QApplication, QComboBox, QDoubleSpinBox, QFrame, QGridLayout, QGroupBox,
    QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QPushButton, QSpinBox,
    QVBoxLayout, QWidget,
)

from ..processing import RenderParams
from .theme import MONO_FONT

NORITSU_MIN_STEP = -50
NORITSU_MAX_STEP = 50

# axis -> ((pos_bg, pos_border, pos_fg), (neg_bg, neg_border, neg_fg))
NORITSU_READOUT_STYLES: dict[str, tuple[tuple[str, str, str], tuple[str, str, str]]] = {
    "c": (("#083344", "#06b6d4", "#67e8f9"), ("#450a0a", "#ef4444", "#fca5a5")),
    "m": (("#500724", "#ec4899", "#f9a8d4"), ("#052e16", "#22c55e", "#86efac")),
    "y": (("#422006", "#eab308", "#fde047"), ("#172554", "#3b82f6", "#93c5fd")),
    "d": (("#090b10", "#64748b", "#cbd5e1"), ("#334155", "#cbd5e1", "#f8fafc")),
}

_KEY_MAP: dict[int, tuple[str, int]] = {
    Qt.Key_7: ("c", -1), Qt.Key_8: ("m", -1), Qt.Key_9: ("y", -1),
    Qt.Key_4: ("c", 1),  Qt.Key_5: ("m", 1),  Qt.Key_6: ("y", 1),
    Qt.Key_1: ("d", -1), Qt.Key_2: ("reset", 0), Qt.Key_3: ("d", 1),
}

_SHIFTED_KEY_MAP: dict[int, tuple[str, int]] = {
    Qt.Key_Ampersand: ("c", -1), Qt.Key_Asterisk: ("m", -1), Qt.Key_ParenLeft: ("y", -1),
    Qt.Key_Dollar: ("c", 1),     Qt.Key_Percent: ("m", 1),   Qt.Key_AsciiCircum: ("y", 1),
    Qt.Key_Exclam: ("d", -1),    Qt.Key_At: ("reset", 0),    Qt.Key_NumberSign: ("d", 1),
}

_TEXT_INPUT_TYPES = (QLineEdit, QSpinBox, QDoubleSpinBox, QPlainTextEdit, QComboBox)


def format_cmyd_compact(params: RenderParams, include_zeros: bool = False) -> str:
    """Format CMY+D step offsets compactly (e.g. 'C+2 D-1')."""
    parts: list[str] = []
    for label, val in (("C", int(params.cmy_c)), ("M", int(params.cmy_m)), ("Y", int(params.cmy_y)), ("D", int(params.cmy_d))):
        if val != 0:
            parts.append(f"{label}{val:+d}")
        elif include_zeros:
            parts.append(f"{label}0")
    return " ".join(parts)


def has_slider_adjustments(params: RenderParams) -> bool:
    """Return True if any non-CMY/non-rotation develop slider or flip differs from defaults."""
    base = RenderParams(film_type=params.film_type)
    return (
        abs(float(params.exposure_ev) - base.exposure_ev) > 1e-3
        or abs(float(params.contrast) - base.contrast) > 1e-3
        or abs(float(params.temperature) - base.temperature) > 1e-2
        or abs(float(params.tint) - base.tint) > 1e-2
        or abs(float(params.black_clip_pct) - base.black_clip_pct) > 1e-2
        or abs(float(params.white_clip_pct) - base.white_clip_pct) > 1e-2
        or abs(float(params.saturation) - base.saturation) > 1e-3
        or abs(float(params.sharpness) - base.sharpness) > 1e-3
        or bool(params.flip_horizontal)
    )


def slider_summary_tooltip(params: RenderParams) -> str:
    """Human-readable Korean tooltip summarizing non-default slider adjustments."""
    base = RenderParams(film_type=params.film_type)
    checks = [
        (abs(params.exposure_ev - base.exposure_ev) > 1e-3, f"노출 {params.exposure_ev:+.2f} EV"),
        (abs(params.contrast - base.contrast) > 1e-3, f"대비 {params.contrast:.2f}"),
        (abs(params.temperature - base.temperature) > 1e-2, f"색온도 {params.temperature:+.1f}"),
        (abs(params.tint - base.tint) > 1e-2, f"틴트 {params.tint:+.1f}"),
        (abs(params.black_clip_pct - base.black_clip_pct) > 1e-2, f"암부 {params.black_clip_pct:.1f}%"),
        (abs(params.white_clip_pct - base.white_clip_pct) > 1e-2, f"명부 {params.white_clip_pct:.1f}%"),
        (abs(params.saturation - base.saturation) > 1e-3, f"채도 {params.saturation:.2f}"),
        (abs(params.sharpness - base.sharpness) > 1e-3, f"선명도 {params.sharpness:.2f}"),
        (bool(params.flip_horizontal), "좌우반전"),
    ]
    items = [text for cond, text in checks if cond]
    return "슬라이더 보정 적용됨: " + " · ".join(items) if items else "슬라이더 보정 없음 (기본값)"


def parse_noritsu_key_event(event, check_focus: bool = True) -> Optional[tuple[str, int]]:
    """Map numeric keys 1..9 (+ Shift for 5-step jumps) to (axis, delta) or ('reset', 0)."""
    mods = event.modifiers()
    if mods & (Qt.ControlModifier | Qt.AltModifier | Qt.MetaModifier):
        return None
    if check_focus and isinstance(QApplication.focusWidget(), _TEXT_INPUT_TYPES):
        return None
    key = event.key()
    is_shift = bool(mods & Qt.ShiftModifier)
    is_keypad = bool(mods & Qt.KeypadModifier)
    hit = _KEY_MAP.get(key)
    if hit is None and is_shift and not is_keypad:
        hit = _SHIFTED_KEY_MAP.get(key)
    if hit is None:
        return None
    axis, delta = hit
    return ("reset", 0) if axis == "reset" else (axis, delta * (5 if is_shift else 1))


def apply_cmyd_delta(params: RenderParams, axis: str, delta: int) -> RenderParams:
    """Apply a clamped CMY+D step delta (or reset when axis == 'reset') to RenderParams."""
    ax = str(axis).strip().lower()
    if ax in ("reset", "n"):
        return replace(params, cmy_c=0, cmy_m=0, cmy_y=0, cmy_d=0)
    if ax not in ("c", "m", "y", "d"):
        return params
    field = f"cmy_{ax}"
    cur = int(getattr(params, field, 0))
    nxt = max(NORITSU_MIN_STEP, min(NORITSU_MAX_STEP, cur + int(delta)))
    return params if nxt == cur else replace(params, **{field: nxt})


def _pill_css(bg: str, bd: str, fg: str, pad: str = "2px 4px") -> str:
    return f"background-color: {bg}; border: 1px solid {bd}; color: {fg}; border-radius: 4px; padding: {pad}; font-weight: bold;"


def _style_cmyd_readout(lbl: QLabel, axis: str, val: int, muted: bool = False) -> None:
    lbl.setText(f"{axis.upper()} {val:+d}" if val != 0 else f"{axis.upper()} 0")
    if muted:
        bg, bd, fg = "#111419", "#2e3645", "#64748b"
    elif val > 0:
        bg, bd, fg = NORITSU_READOUT_STYLES[axis][0]
    elif val < 0:
        bg, bd, fg = NORITSU_READOUT_STYLES[axis][1]
    else:
        bg, bd, fg = "#111419", "#2e3645", "#94a3b8"
    lbl.setStyleSheet(_pill_css(bg, bd, fg, "2px 3px"))


class NoritsuKeypadWidget(QGroupBox):
    """Tab 2 3x3 Noritsu-style numeric CMY+D keypad matching Coolscan's layout."""

    adjusted = pyqtSignal(str, int)
    resetRequested = pyqtSignal()

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__("노리츠 컬러 키패드 (CMY · D)", parent)
        self._readouts: dict[str, QLabel] = {}
        self._build_ui()
        self.set_values(0, 0, 0, 0)

    def _build_ui(self) -> None:
        v = QVBoxLayout(self)
        v.setContentsMargins(6, 6, 6, 6)
        v.setSpacing(6)

        readout_row = QHBoxLayout()
        readout_row.setSpacing(4)
        for key in ("c", "m", "y", "d"):
            lbl = QLabel(f"{key.upper()} 0")
            lbl.setAlignment(Qt.AlignCenter)
            lbl.setFont(QFont(MONO_FONT, 10, QFont.Bold))
            lbl.setMinimumHeight(24)
            readout_row.addWidget(lbl, stretch=1)
            self._readouts[key] = lbl
        v.addLayout(readout_row)

        grid = QGridLayout()
        grid.setSpacing(4)
        keys = [
            (0, 0, "-C\n7", "#dc2626", "#ef4444", "#ffffff", "c", -1, "Cyan 감소 / Red 증가 (-C · 키 7)"),
            (0, 1, "-M\n8", "#16a34a", "#22c55e", "#ffffff", "m", -1, "Magenta 감소 / Green 증가 (-M · 키 8)"),
            (0, 2, "-Y\n9", "#2563eb", "#3b82f6", "#ffffff", "y", -1, "Yellow 감소 / Blue 증가 (-Y · 키 9)"),
            (1, 0, "+C\n4", "#0891b2", "#06b6d4", "#ffffff", "c", 1, "Cyan 증가 (+C · 키 4)"),
            (1, 1, "+M\n5", "#db2777", "#ec4899", "#ffffff", "m", 1, "Magenta 증가 (+M · 키 5)"),
            (1, 2, "+Y\n6", "#eab308", "#facc15", "#111827", "y", 1, "Yellow 증가 (+Y · 키 6)"),
            (2, 0, "-D\n1", "#475569", "#64748b", "#f8fafc", "d", -1, "농도 감소 / 밝게 (-D · 키 1)"),
            (2, 1, "N\n2", "#262d3b", "#384254", "#e2e8f0", "reset", 0, "노리츠 CMY · D 초기화 (N · 키 2)"),
            (2, 2, "+D\n3", "#1e293b", "#334155", "#cbd5e1", "d", 1, "농도 증가 / 어둡게 (+D · 키 3)"),
        ]
        for r, c, label, bg, hover, fg, axis, delta, tip in keys:
            btn = QPushButton(label)
            btn.setFixedHeight(40)
            btn.setToolTip(tip)
            btn.setStyleSheet(
                f"QPushButton {{ background-color: {bg}; color: {fg}; border: 1px solid rgba(255,255,255,0.18); "
                f"border-radius: 5px; font-weight: bold; font-size: 11px; padding: 2px; }}"
                f"QPushButton:hover {{ background-color: {hover}; }}"
                f"QPushButton:pressed {{ border: 2px solid #f8fafc; }}"
            )
            if axis == "reset":
                btn.clicked.connect(self.resetRequested.emit)
            else:
                btn.clicked.connect(lambda _=False, ax=axis, dl=delta: self._emit_step(ax, dl))
            grid.addWidget(btn, r, c)
        v.addLayout(grid)

        hint = QLabel("숫자키 1~9 보정 · Shift+클릭/키: 5스텝")
        hint.setAlignment(Qt.AlignCenter)
        hint.setStyleSheet("color: #94a3b8; font-size: 10px;")
        v.addWidget(hint)

    def _emit_step(self, axis: str, delta: int) -> None:
        step = 5 if (QApplication.keyboardModifiers() & Qt.ShiftModifier) else 1
        self.adjusted.emit(axis, delta * step)

    def set_values(self, c: int, m: int, y: int, d: int) -> None:
        for axis, val in (("c", int(c)), ("m", int(m)), ("y", int(y)), ("d", int(d))):
            _style_cmyd_readout(self._readouts[axis], axis, val)


COLOR_LOCK_BTN_STYLE = (
    "QPushButton { background-color: #1e293b; border: 1px solid #38bdf8; color: #bae6fd; "
    "padding: 3px 9px; font-size: 11px; font-weight: bold; border-radius: 4px; }"
    "QPushButton:hover { background-color: #27374d; border-color: #7dd3fc; }"
    "QPushButton:checked { background-color: #0284c7; border: 1.5px solid #7dd3fc; color: #ffffff; }"
)


def format_color_lock_label(locked: bool) -> str:
    """Return unmistakable lock button label reflecting current locked_calibration state."""
    return "● 홀더 컬러·노출 잠금 ON" if locked else "○ 홀더 컬러·노출 잠금"


class FlatbedGradeBarWidget(QFrame):
    """Tab 1 compact 2-row CMY+D, quick rotation, SLD indicator, and holder color-lock bar."""

    adjusted = pyqtSignal(str, int)
    resetRequested = pyqtSignal()
    rotateDeltaRequested = pyqtSignal(int)
    lockToggled = pyqtSignal(bool)

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setStyleSheet("QFrame { background-color: #1c2029; border: 1px solid #2b3240; border-radius: 6px; }")
        self._readouts: dict[str, QLabel] = {}
        self._build_ui()
        self.set_frame_state("", None, locked=False, is_slide=False)

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(6, 4, 6, 4)
        outer.setSpacing(4)

        row1 = QHBoxLayout()
        row1.setSpacing(4)
        self._lbl_frame = QLabel("미선택")
        self._lbl_frame.setMinimumWidth(36)
        self._lbl_frame.setAlignment(Qt.AlignCenter)
        self._lbl_frame.setFont(QFont(MONO_FONT, 10, QFont.Bold))
        row1.addWidget(self._lbl_frame)

        for key in ("c", "m", "y", "d"):
            lbl = QLabel(f"{key.upper()} 0")
            lbl.setAlignment(Qt.AlignCenter)
            lbl.setMinimumWidth(38)
            lbl.setFont(QFont(MONO_FONT, 9, QFont.Bold))
            row1.addWidget(lbl)
            self._readouts[key] = lbl

        row1.addSpacing(6)
        for r_txt, r_deg, r_tip in (
            ("↺ 90°", -90, "선택 프레임 반시계 90° 회전 (-90°)"),
            ("↻ 90°", 90, "선택 프레임 시계 90° 회전 (+90°)"),
            ("180°", 180, "선택 프레임 180° 회전"),
        ):
            rbtn = QPushButton(r_txt)
            rbtn.setToolTip(r_tip)
            rbtn.setStyleSheet("padding: 3px 6px; font-size: 11px; font-weight: bold;")
            rbtn.clicked.connect(lambda _=False, dg=r_deg: self.rotateDeltaRequested.emit(dg))
            row1.addWidget(rbtn)

        self._lbl_rot = QLabel("0°")
        self._lbl_rot.setAlignment(Qt.AlignCenter)
        self._lbl_rot.setMinimumWidth(44)
        self._lbl_rot.setFont(QFont(MONO_FONT, 9, QFont.Bold))
        row1.addWidget(self._lbl_rot)

        self._lbl_sld = QLabel("SLD")
        self._lbl_sld.setAlignment(Qt.AlignCenter)
        self._lbl_sld.setMinimumWidth(38)
        self._lbl_sld.setFont(QFont(MONO_FONT, 9, QFont.Bold))
        row1.addWidget(self._lbl_sld)

        row1.addStretch(1)
        self._btn_lock = QPushButton(format_color_lock_label(False))
        self._btn_lock.setCheckable(True)
        self._btn_lock.setStyleSheet(COLOR_LOCK_BTN_STYLE)
        self._btn_lock.toggled.connect(self.lockToggled.emit)
        row1.addWidget(self._btn_lock)
        outer.addLayout(row1)

        row2 = QHBoxLayout()
        row2.setSpacing(4)
        lbl_cmy = QLabel("노리츠 CMY·D:")
        lbl_cmy.setStyleSheet("color: #94a3b8; font-size: 11px; font-weight: bold; border: none;")
        row2.addWidget(lbl_cmy)

        btn_specs = [
            ("-C", "#dc2626", "#ef4444", "#ffffff", "c", -1, "Cyan 감소 / Red 증가 (-C · 키 7 · Shift: 5스텝)"),
            ("+C", "#0891b2", "#06b6d4", "#ffffff", "c", 1, "Cyan 증가 (+C · 키 4 · Shift: 5스텝)"),
            ("-M", "#16a34a", "#22c55e", "#ffffff", "m", -1, "Magenta 감소 / Green 증가 (-M · 키 8 · Shift: 5스텝)"),
            ("+M", "#db2777", "#ec4899", "#ffffff", "m", 1, "Magenta 증가 (+M · 키 5 · Shift: 5스텝)"),
            ("-Y", "#2563eb", "#3b82f6", "#ffffff", "y", -1, "Yellow 감소 / Blue 증가 (-Y · 키 9 · Shift: 5스텝)"),
            ("+Y", "#eab308", "#facc15", "#111827", "y", 1, "Yellow 증가 (+Y · 키 6 · Shift: 5스텝)"),
            ("-D", "#475569", "#64748b", "#f8fafc", "d", -1, "농도 감소 / 밝게 (-D · 키 1 · Shift: 5스텝)"),
            ("+D", "#1e293b", "#334155", "#cbd5e1", "d", 1, "농도 증가 / 어둡게 (+D · 키 3 · Shift: 5스텝)"),
            ("N", "#262d3b", "#384254", "#e2e8f0", "reset", 0, "선택 컷 CMY·D 초기화 (N · 키 2)"),
        ]
        for txt, bg, hover, fg, axis, delta, tip in btn_specs:
            btn = QPushButton(txt)
            btn.setToolTip(tip)
            btn.setStyleSheet(
                f"QPushButton {{ background-color: {bg}; color: {fg}; border: 1px solid rgba(255,255,255,0.16); "
                f"border-radius: 4px; font-weight: bold; font-size: 11px; padding: 3px 7px; min-width: 24px; }}"
                f"QPushButton:hover {{ background-color: {hover}; }}"
                f"QPushButton:pressed {{ border: 1px solid #f8fafc; }}"
            )
            if axis == "reset":
                btn.clicked.connect(self.resetRequested.emit)
            else:
                btn.clicked.connect(lambda _=False, ax=axis, dl=delta: self._emit_step(ax, dl))
            row2.addWidget(btn)

        row2.addStretch(1)
        hint = QLabel("숫자키 1~9 보정 · Shift: ±5스텝")
        hint.setStyleSheet("color: #64748b; font-size: 10px; border: none;")
        row2.addWidget(hint)
        outer.addLayout(row2)

    def _emit_step(self, axis: str, delta: int) -> None:
        step = 5 if (QApplication.keyboardModifiers() & Qt.ShiftModifier) else 1
        self.adjusted.emit(axis, delta * step)

    def set_frame_state(
        self,
        label: Optional[str],
        params: Optional[RenderParams],
        locked: bool = False,
        is_slide: bool = False,
    ) -> None:
        with QSignalBlocker(self._btn_lock):
            self._btn_lock.setChecked(bool(locked))
            self._btn_lock.setText(format_color_lock_label(bool(locked)))
        self._btn_lock.setToolTip(
            "슬라이드 홀더 전체의 기준 노출·레벨을 잠가 모든 컷에 동일 적용합니다."
            if is_slide
            else "홀더 전체 프리뷰의 필름 베이스·농도·화이트밸런스 기준을 모든 컷에 동일 적용합니다."
        )

        if not label or params is None:
            self._lbl_frame.setText("미선택")
            self._lbl_frame.setStyleSheet(_pill_css("#334155", "#334155", "#94a3b8", "2px 6px"))
            for axis in ("c", "m", "y", "d"):
                _style_cmyd_readout(self._readouts[axis], axis, 0, muted=True)
            self._lbl_rot.setText("0°")
            self._lbl_rot.setStyleSheet(_pill_css("#111419", "#2e3645", "#64748b"))
            self._lbl_sld.setText("SLD")
            self._lbl_sld.setToolTip("슬라이더 보정 없음")
            self._lbl_sld.setStyleSheet(_pill_css("#111419", "#2e3645", "#475569"))
            return

        self._lbl_frame.setText(str(label))
        self._lbl_frame.setStyleSheet(_pill_css("#ffb703", "#ffb703", "#0b0f14", "2px 6px"))
        for axis, val in (("c", int(params.cmy_c)), ("m", int(params.cmy_m)), ("y", int(params.cmy_y)), ("d", int(params.cmy_d))):
            _style_cmyd_readout(self._readouts[axis], axis, val)

        rot = int(params.rotation_deg) % 360
        fine = float(getattr(params, "fine_rotation_deg", 0.0) or 0.0)
        self._lbl_rot.setText(f"{rot}° {fine:+.1f}°" if abs(fine) >= 0.05 else f"{rot}°")
        self._lbl_rot.setStyleSheet(
            _pill_css("#0c4a6e", "#38bdf8", "#e0f2fe")
            if (rot != 0 or abs(fine) >= 0.05)
            else _pill_css("#111419", "#2e3645", "#94a3b8")
        )

        has_sld = has_slider_adjustments(params)
        self._lbl_sld.setText("SLD●" if has_sld else "SLD")
        self._lbl_sld.setToolTip(slider_summary_tooltip(params))
        self._lbl_sld.setStyleSheet(
            _pill_css("#0284c7", "#38bdf8", "#f0f9ff", "2px 5px")
            if has_sld
            else _pill_css("#111419", "#2e3645", "#475569", "2px 5px")
        )
