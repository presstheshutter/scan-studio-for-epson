# SPDX-License-Identifier: GPL-3.0-or-later
"""Reusable Neutral Grey + 2px color underline Noritsu CMY+D grading widgets & key helpers."""
from __future__ import annotations

from dataclasses import replace
from typing import Optional

from PyQt5.QtCore import QSignalBlocker, Qt, pyqtSignal
from PyQt5.QtGui import QFont
from PyQt5.QtWidgets import (
    QAbstractSpinBox, QApplication, QComboBox, QDoubleSpinBox, QFrame, QGridLayout,
    QGroupBox, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QPushButton,
    QSpinBox, QTextEdit, QVBoxLayout, QWidget,
)

from ..i18n import tr
from ..processing import RenderParams
from .theme import (
    BG_CONTROL,
    BG_CONTROL_ACTIVE,
    BG_CONTROL_HOVER,
    BG_PANEL,
    BORDER_CONTROL,
    BORDER_HAIRLINE,
    MONO_FONT,
    TEXT_DISABLED,
    TEXT_PRIMARY,
    TEXT_SECONDARY,
)

NORITSU_MIN_STEP = -50
NORITSU_MAX_STEP = 50

# axis -> ((pos_bg, pos_border, pos_fg), (neg_bg, neg_border, neg_fg))
# Neutral dark surface with chromatic bottom-underline accent.
NORITSU_READOUT_STYLES: dict[str, tuple[tuple[str, str, str], tuple[str, str, str]]] = {
    "c": (("#191919", "#06b6d4", "#ffffff"), ("#191919", "#ef4444", "#ffffff")),
    "m": (("#191919", "#ec4899", "#ffffff"), ("#191919", "#22c55e", "#ffffff")),
    "y": (("#191919", "#eab308", "#ffffff"), ("#191919", "#3b82f6", "#ffffff")),
    "d": (("#191919", "#e0e0e0", "#ffffff"), ("#191919", "#8c8c8c", "#ffffff")),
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

# (row, col, label, underline_hex, axis, delta, tooltip_key)
_NORITSU_KEYS: tuple[tuple[int, int, str, str, str, int, str], ...] = (
    (0, 0, "-C  7", "#ef4444", "c", -1, "noritsu.tip_c_neg"),
    (0, 1, "-M  8", "#22c55e", "m", -1, "noritsu.tip_m_neg"),
    (0, 2, "-Y  9", "#3b82f6", "y", -1, "noritsu.tip_y_neg"),
    (1, 0, "+C  4", "#06b6d4", "c", 1, "noritsu.tip_c_pos"),
    (1, 1, "+M  5", "#ec4899", "m", 1, "noritsu.tip_m_pos"),
    (1, 2, "+Y  6", "#eab308", "y", 1, "noritsu.tip_y_pos"),
    (2, 0, "-D  1", "#9a9a9a", "d", -1, "noritsu.tip_d_neg"),
    (2, 1, "N   2", "#5c5c5c", "reset", 0, "noritsu.tip_reset"),
    (2, 2, "+D  3", "#e0e0e0", "d", 1, "noritsu.tip_d_pos"),
)


def _underline_key_css(underline_hex: str) -> str:
    return (
        f"QPushButton {{ background-color: {BG_CONTROL}; color: {TEXT_PRIMARY}; "
        f"border: 1px solid {BORDER_CONTROL}; border-bottom: 2px solid {underline_hex}; "
        f"border-radius: 3px; font-family: '{MONO_FONT}'; font-weight: bold; "
        f"font-size: 11px; padding: 2px 4px; }}"
        f"QPushButton:hover {{ background-color: {BG_CONTROL_HOVER}; border-color: #4f4f4f; "
        f"border-bottom: 2px solid {underline_hex}; }}"
        f"QPushButton:pressed {{ background-color: {BG_CONTROL_ACTIVE}; "
        f"border-bottom: 2px solid {underline_hex}; }}"
    )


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
    """Human-readable localized tooltip summarizing non-default slider adjustments."""
    base = RenderParams(film_type=params.film_type)
    checks = [
        (abs(params.exposure_ev - base.exposure_ev) > 1e-3, tr("noritsu.sld_exp", val=params.exposure_ev)),
        (abs(params.contrast - base.contrast) > 1e-3, tr("noritsu.sld_con", val=params.contrast)),
        (abs(params.temperature - base.temperature) > 1e-2, tr("noritsu.sld_temp", val=params.temperature)),
        (abs(params.tint - base.tint) > 1e-2, tr("noritsu.sld_tint", val=params.tint)),
        (abs(params.black_clip_pct - base.black_clip_pct) > 1e-2, tr("noritsu.sld_black", val=params.black_clip_pct)),
        (abs(params.white_clip_pct - base.white_clip_pct) > 1e-2, tr("noritsu.sld_white", val=params.white_clip_pct)),
        (abs(params.saturation - base.saturation) > 1e-3, tr("noritsu.sld_sat", val=params.saturation)),
        (abs(params.sharpness - base.sharpness) > 1e-3, tr("noritsu.sld_sharp", val=params.sharpness)),
        (bool(params.flip_horizontal), tr("noritsu.sld_flip")),
    ]
    items = [text for cond, text in checks if cond]
    return tr("noritsu.sld_applied", items=" · ".join(items)) if items else tr("noritsu.sld_none_default")


def is_text_input_widget(widget: Optional[QWidget]) -> bool:
    """Return True only when widget accepts live text/numeric editing (not read-only boxes or closed combos)."""
    if widget is None:
        return False
    if isinstance(widget, (QLineEdit, QPlainTextEdit, QTextEdit)):
        return not widget.isReadOnly()
    if isinstance(widget, QAbstractSpinBox):
        return not widget.isReadOnly()
    if isinstance(widget, QComboBox):
        return bool(widget.isEditable())
    return False


def parse_noritsu_key_event(event, check_focus: bool = True) -> Optional[tuple[str, int]]:
    """Map numeric keys 1..9 (+ Shift for 5-step jumps) to (axis, delta) or ('reset', 0)."""
    mods = event.modifiers()
    if mods & (Qt.ControlModifier | Qt.AltModifier | Qt.MetaModifier):
        return None
    if check_focus and is_text_input_widget(QApplication.focusWidget()):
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


def _pill_css(bg: str, bd: str, fg: str, pad: str = "2px 4px", bottom_bd: Optional[str] = None) -> str:
    extra = f" border-bottom: 2px solid {bottom_bd};" if bottom_bd else ""
    return (
        f"background-color: {bg}; border: 1px solid {bd};{extra} color: {fg}; "
        f"border-radius: 3px; padding: {pad}; font-weight: bold;"
    )


def _style_cmyd_readout(lbl: QLabel, axis: str, val: int, muted: bool = False) -> None:
    lbl.setText(f"{axis.upper()} {val:+d}" if val != 0 else f"{axis.upper()} 0")
    if muted:
        lbl.setStyleSheet(_pill_css("#191919", BORDER_HAIRLINE, TEXT_DISABLED, "2px 3px"))
    elif val > 0:
        bg, accent, fg = NORITSU_READOUT_STYLES[axis][0]
        lbl.setStyleSheet(_pill_css(bg, BORDER_HAIRLINE, fg, "2px 3px", bottom_bd=accent))
    elif val < 0:
        bg, accent, fg = NORITSU_READOUT_STYLES[axis][1]
        lbl.setStyleSheet(_pill_css(bg, BORDER_HAIRLINE, fg, "2px 3px", bottom_bd=accent))
    else:
        lbl.setStyleSheet(_pill_css("#191919", BORDER_HAIRLINE, TEXT_SECONDARY, "2px 3px"))


class NoritsuKeypadWidget(QGroupBox):
    """Tab 2 Neutral Grey 3x3 Noritsu CMY+D keypad with 2px chromatic bottom underlines."""

    adjusted = pyqtSignal(str, int)
    resetRequested = pyqtSignal()

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(tr("noritsu.group_title"), parent)
        self._readouts: dict[str, QLabel] = {}
        self.key_buttons: dict[str, QPushButton] = {}
        self._key_tip_map: dict[str, str] = {}
        self._build_ui()
        self.set_values(0, 0, 0, 0)

    def _build_ui(self) -> None:
        v = QVBoxLayout(self)
        v.setContentsMargins(6, 6, 6, 6)
        v.setSpacing(5)

        readout_row = QHBoxLayout()
        readout_row.setSpacing(3)
        for key in ("c", "m", "y", "d"):
            lbl = QLabel(f"{key.upper()} 0")
            lbl.setAlignment(Qt.AlignCenter)
            lbl.setFont(QFont(MONO_FONT, 9, QFont.Bold))
            lbl.setMinimumHeight(22)
            readout_row.addWidget(lbl, stretch=1)
            self._readouts[key] = lbl
        v.addLayout(readout_row)

        grid = QGridLayout()
        grid.setSpacing(4)
        for r, c, label, underline, axis, delta, tip_key in _NORITSU_KEYS:
            btn = QPushButton(label)
            btn.setFixedHeight(32)
            btn.setToolTip(tr(tip_key))
            btn.setStyleSheet(_underline_key_css(underline))
            if axis == "reset":
                btn.clicked.connect(self.resetRequested.emit)
                self.key_buttons["reset"] = btn
                self._key_tip_map["reset"] = tip_key
            else:
                btn.clicked.connect(lambda _=False, ax=axis, dl=delta: self._emit_step(ax, dl))
                btn_id = f"{axis}{'+' if delta > 0 else '-'}"
                self.key_buttons[btn_id] = btn
                self._key_tip_map[btn_id] = tip_key
            grid.addWidget(btn, r, c)
        v.addLayout(grid)

        self._lbl_hint = QLabel(tr("noritsu.hint"))
        self._lbl_hint.setAlignment(Qt.AlignCenter)
        self._lbl_hint.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 10px;")
        v.addWidget(self._lbl_hint)

    def retranslate_ui(self) -> None:
        self.setTitle(tr("noritsu.group_title"))
        for btn_id, tip_key in self._key_tip_map.items():
            btn = self.key_buttons.get(btn_id)
            if btn is not None:
                btn.setToolTip(tr(tip_key))
        self._lbl_hint.setText(tr("noritsu.hint"))

    def _emit_step(self, axis: str, delta: int) -> None:
        step = 5 if (QApplication.keyboardModifiers() & Qt.ShiftModifier) else 1
        self.adjusted.emit(axis, delta * step)

    def set_values(self, c: int, m: int, y: int, d: int) -> None:
        for axis, val in (("c", int(c)), ("m", int(m)), ("y", int(y)), ("d", int(d))):
            _style_cmyd_readout(self._readouts[axis], axis, val)


COLOR_LOCK_BTN_STYLE = (
    f"QPushButton {{ background-color: {BG_CONTROL}; border: 1px solid {BORDER_CONTROL}; color: {TEXT_PRIMARY}; "
    "padding: 3px 8px; font-size: 11px; font-weight: bold; border-radius: 3px; }"
    f"QPushButton:hover {{ background-color: {BG_CONTROL_HOVER}; border-color: #555555; }}"
    f"QPushButton:checked {{ background-color: {BG_CONTROL_ACTIVE}; border: 1px solid #e0e0e0; color: #ffffff; }}"
)


def format_color_lock_label(locked: bool) -> str:
    """Return unmistakable lock button label reflecting current locked_calibration state."""
    return tr("noritsu.lock_on") if locked else tr("noritsu.lock_off")


class FlatbedGradeBarWidget(QFrame):
    """Tab 1 right-rail vertical Neutral Grey CMY+D console, quick rotation, and holder color-lock."""

    adjusted = pyqtSignal(str, int)
    resetRequested = pyqtSignal()
    rotateDeltaRequested = pyqtSignal(int)
    lockToggled = pyqtSignal(bool)

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setObjectName("flatbedGradeBar")
        self.setStyleSheet(
            f"QFrame#flatbedGradeBar {{ background-color: {BG_PANEL}; "
            f"border: 1px solid {BORDER_HAIRLINE}; border-radius: 3px; }}"
        )
        self._readouts: dict[str, QLabel] = {}
        self.key_buttons: dict[str, QPushButton] = {}
        self._key_tip_map: dict[str, str] = {}
        self._rot_buttons: list[tuple[QPushButton, str]] = []
        self._last_state: tuple[Optional[str], Optional[RenderParams], bool, bool] = ("", None, False, False)
        self._build_ui()
        self.set_frame_state("", None, locked=False, is_slide=False)

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(6, 6, 6, 6)
        outer.setSpacing(5)

        # Row 1: Frame badge + rotation/slider pills + color lock toggle
        row1 = QHBoxLayout()
        row1.setSpacing(4)
        self._lbl_frame = QLabel(tr("noritsu.unselected"))
        self._lbl_frame.setMinimumWidth(40)
        self._lbl_frame.setAlignment(Qt.AlignCenter)
        self._lbl_frame.setFont(QFont(MONO_FONT, 9, QFont.Bold))
        row1.addWidget(self._lbl_frame)

        self._lbl_rot = QLabel("0°")
        self._lbl_rot.setAlignment(Qt.AlignCenter)
        self._lbl_rot.setMinimumWidth(40)
        self._lbl_rot.setFont(QFont(MONO_FONT, 8, QFont.Bold))
        row1.addWidget(self._lbl_rot)

        self._lbl_sld = QLabel("SLD")
        self._lbl_sld.setAlignment(Qt.AlignCenter)
        self._lbl_sld.setMinimumWidth(36)
        self._lbl_sld.setFont(QFont(MONO_FONT, 8, QFont.Bold))
        row1.addWidget(self._lbl_sld)
        row1.addStretch(1)

        self._btn_lock = QPushButton(format_color_lock_label(False))
        self._btn_lock.setCheckable(True)
        self._btn_lock.setStyleSheet(COLOR_LOCK_BTN_STYLE)
        self._btn_lock.toggled.connect(self.lockToggled.emit)
        row1.addWidget(self._btn_lock)
        outer.addLayout(row1)

        # Row 2: C/M/Y/D readouts
        ro_row = QHBoxLayout()
        ro_row.setSpacing(3)
        for key in ("c", "m", "y", "d"):
            lbl = QLabel(f"{key.upper()} 0")
            lbl.setAlignment(Qt.AlignCenter)
            lbl.setMinimumHeight(21)
            lbl.setFont(QFont(MONO_FONT, 9, QFont.Bold))
            ro_row.addWidget(lbl, stretch=1)
            self._readouts[key] = lbl
        outer.addLayout(ro_row)

        # Row 3: 3x3 Neutral Grey + 2px Underline keypad
        grid = QGridLayout()
        grid.setSpacing(4)
        for r, c, label, underline, axis, delta, tip_key in _NORITSU_KEYS:
            btn = QPushButton(label)
            btn.setFixedHeight(29)
            btn.setToolTip(tr(tip_key))
            btn.setStyleSheet(_underline_key_css(underline))
            if axis == "reset":
                btn.clicked.connect(self.resetRequested.emit)
                self.key_buttons["reset"] = btn
                self._key_tip_map["reset"] = tip_key
            else:
                btn.clicked.connect(lambda _=False, ax=axis, dl=delta: self._emit_step(ax, dl))
                btn_id = f"{axis}{'+' if delta > 0 else '-'}"
                self.key_buttons[btn_id] = btn
                self._key_tip_map[btn_id] = tip_key
            grid.addWidget(btn, r, c)
        outer.addLayout(grid)

        # Row 4: Quick 90/180 rotation buttons
        rot_row = QHBoxLayout()
        rot_row.setSpacing(4)
        for r_txt, r_deg, r_tip_key in (
            ("↺ 90°", -90, "noritsu.rot_ccw_tip"),
            ("↻ 90°", 90, "noritsu.rot_cw_tip"),
            ("180°", 180, "noritsu.rot_180_tip"),
        ):
            rbtn = QPushButton(r_txt)
            rbtn.setToolTip(tr(r_tip_key))
            rbtn.setStyleSheet("padding: 3px 5px; font-size: 11px;")
            rbtn.clicked.connect(lambda _=False, dg=r_deg: self.rotateDeltaRequested.emit(dg))
            rot_row.addWidget(rbtn, stretch=1)
            self._rot_buttons.append((rbtn, r_tip_key))
        outer.addLayout(rot_row)

        self._lbl_hint = QLabel(tr("noritsu.hint_bar"))
        self._lbl_hint.setAlignment(Qt.AlignCenter)
        self._lbl_hint.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 10px; border: none;")
        outer.addWidget(self._lbl_hint)

    def retranslate_ui(self) -> None:
        for btn_id, tip_key in self._key_tip_map.items():
            btn = self.key_buttons.get(btn_id)
            if btn is not None:
                btn.setToolTip(tr(tip_key))
        for rbtn, tip_key in self._rot_buttons:
            rbtn.setToolTip(tr(tip_key))
        self._lbl_hint.setText(tr("noritsu.hint_bar"))
        lbl, params, locked, is_slide = self._last_state
        self.set_frame_state(lbl, params, locked=locked, is_slide=is_slide)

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
        self._last_state = (label, params, bool(locked), bool(is_slide))
        with QSignalBlocker(self._btn_lock):
            self._btn_lock.setChecked(bool(locked))
            self._btn_lock.setText(format_color_lock_label(bool(locked)))
        self._btn_lock.setToolTip(
            tr("noritsu.lock_tip_slide")
            if is_slide
            else tr("noritsu.lock_tip_neg")
        )

        if not label or params is None:
            self._lbl_frame.setText(tr("noritsu.unselected"))
            self._lbl_frame.setStyleSheet(_pill_css("#2d2d2d", BORDER_HAIRLINE, TEXT_SECONDARY, "2px 6px"))
            for axis in ("c", "m", "y", "d"):
                _style_cmyd_readout(self._readouts[axis], axis, 0, muted=True)
            self._lbl_rot.setText("0°")
            self._lbl_rot.setStyleSheet(_pill_css("#191919", BORDER_HAIRLINE, TEXT_DISABLED))
            self._lbl_sld.setText("SLD")
            self._lbl_sld.setToolTip(tr("noritsu.sld_none"))
            self._lbl_sld.setStyleSheet(_pill_css("#191919", BORDER_HAIRLINE, TEXT_DISABLED))
            return

        self._lbl_frame.setText(str(label))
        self._lbl_frame.setStyleSheet(_pill_css("#e0e0e0", "#e0e0e0", "#141414", "2px 6px"))
        for axis, val in (("c", int(params.cmy_c)), ("m", int(params.cmy_m)), ("y", int(params.cmy_y)), ("d", int(params.cmy_d))):
            _style_cmyd_readout(self._readouts[axis], axis, val)

        rot = int(params.rotation_deg) % 360
        fine = float(getattr(params, "fine_rotation_deg", 0.0) or 0.0)
        self._lbl_rot.setText(f"{rot}° {fine:+.1f}°" if abs(fine) >= 0.05 else f"{rot}°")
        self._lbl_rot.setStyleSheet(
            _pill_css("#383838", "#707070", "#ffffff")
            if (rot != 0 or abs(fine) >= 0.05)
            else _pill_css("#191919", BORDER_HAIRLINE, TEXT_SECONDARY)
        )

        has_sld = has_slider_adjustments(params)
        self._lbl_sld.setText("SLD●" if has_sld else "SLD")
        self._lbl_sld.setToolTip(slider_summary_tooltip(params))
        self._lbl_sld.setStyleSheet(
            _pill_css("#383838", "#e0e0e0", "#ffffff", "2px 5px")
            if has_sld
            else _pill_css("#191919", BORDER_HAIRLINE, TEXT_DISABLED, "2px 5px")
        )
