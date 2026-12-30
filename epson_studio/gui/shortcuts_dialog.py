# SPDX-License-Identifier: GPL-3.0-or-later
"""Shortcuts and hidden tips help dialog for Scan Studio for Epson."""
from __future__ import annotations

from typing import Optional

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QDialog, QHBoxLayout, QPushButton, QTextBrowser, QVBoxLayout, QWidget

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
    """Return dark-themed HTML documenting all keyboard shortcuts and non-obvious workflow tips."""
    common = _section(
        "1. 공통 단축키 (Tab 1 · Tab 2)",
        "".join([
            _row(_kbd("Tab"), "Zen 모드 토글 — 좌/우 패널을 접어 캔버스만 넓게 표시 (텍스트 입력 중 제외)"),
            _row(_kbd("1") + " ~ " + _kbd("9"), "노리츠 CMY·D 색상·농도 보정 (키패드/상단 숫자키 모두 지원)"),
            _row(_kbd("Shift") + " + " + _kbd("1~9"), "노리츠 CMY·D <b>±5스텝</b> 빠른 보정 (패드 버튼 Shift+클릭도 동일)"),
            _row(_kbd("2"), "현재 프레임의 노리츠 CMY·D 값 초기화 (<b>N</b>)"),
        ]),
    )
    tab1 = _section(
        "2. Tab 1 — 평판 TPU 프리뷰 & 프레임 지정",
        "".join([
            _row(_kbd("Ctrl") + " + 휠", "마우스 커서 위치를 기준으로 확대 / 축소 (외부에선 좌상단 기준)"),
            _row("빈 영역 드래그", "새 스캔 프레임 박스 직접 추가"),
            _row("프레임 우클릭", "해당 프레임 스캔 포함 / 제외 토글"),
            _row("빈 영역 우클릭", "현재 보기 기준(좌→우, 위→아래)으로 프레임 번호 다시 매기기"),
            _row(_kbd("Ctrl") + " + 클릭", "여러 프레임 다중 선택 (선택 후 일괄 이동·회전 가능)"),
            _row(_kbd("Delete") + " / " + _kbd("Backspace"), "선택된 프레임(들) 삭제 (Backspace는 캔버스/목록 포커스 시)"),
            _row("회전 손잡이 드래그", "프레임 자유 회전 · " + _kbd("Shift") + " 드래그: <b>15° 스냅</b> · 더블클릭: <b>0° 초기화</b>"),
            _row(_kbd("Shift") + " + 자동 맞춤 클릭", "<b>프레임 경계 자동 맞춤</b> 시 선택된 프레임만 맞춤 (기본: 전체)"),
        ]),
    )
    tab2 = _section(
        "3. Tab 2 — 프레임 현상 & IR 먼지 확인",
        "".join([
            _row(_kbd("Space") + " (누르고 있기)", "<b>BEFORE</b>(원본/보정 전) 즉시 비교 — 손을 떼면 AFTER 복귀"),
            _row(_kbd("J"), "암부(파랑) / 명부(빨강) 클리핑 경고 오버레이 토글"),
            _row(_kbd("Ctrl") + " + 휠 / 휠", "프리뷰 확대·축소 (확대 상태에서 좌클릭 드래그로 패닝)"),
            _row("프리뷰 더블클릭", "화면 맞춤(<b>Zoom Fit</b>)으로 즉시 복귀"),
            _row("슬라이더 더블클릭", "해당 현상·IR·미세회전 슬라이더를 기본값으로 개별 초기화"),
            _row("<b>SPLIT</b> 버튼", "사진 위 세로선을 좌우로 드래그해 BEFORE / AFTER 비교"),
            _row("<b>수평 보정</b> + " + _kbd("Esc"), "수평/수직 기준선 드래그로 미세 기울기 보정 (" + _kbd("Esc") + " 취소)"),
            _row("마우스 오버 HUD", "캔버스 위 포인터 위치의 실시간 X/Y 좌표 · RGB · L(명도) 표시"),
        ]),
    )
    tips = _section(
        "4. 기타 유용한 팁",
        "".join([
            _row(
                "저장 워크플로우",
                "<b>스캔 즉시 저장</b>(자동 내보내기) vs <b>Tab 2 현상 후 저장</b>(임시 디스크 큐 보관 후 현상·일괄 저장)",
            ),
            _row(
                "<b>현재 설정 전체 적용</b>",
                "Tab 2에서 현재 컷의 현상·CMY·D·IR 설정을 대기열의 모든 컷에 복사 (개별 회전/반전 제외)",
            ),
            _row(
                "<b>⇄ 좌우</b> (ANR 글래스)",
                "유제면이 위로 향한 8×10 글래스 스캔용 좌우 반전 (프리뷰·현상·저장 통합, 소스별 자동 기억)",
            ),
            _row(
                "<b>컬러·노출 잠금</b>",
                "홀더/스트립 전체의 필름 베이스·노출·화이트밸런스를 모든 컷에 동일 기준으로 고정",
            ),
            _row(
                "포커스 캘리브레이션",
                "결과 표에서 행 클릭 또는 " + _kbd("↑") + " / " + _kbd("↓") + " 방향키로 100% 크롭 즉시 비교",
            ),
            _row(
                "기본 저장 경로",
                "Windows·macOS 공통 <code>~/Pictures/ScanStudioForEpson</code> (폴더가 없으면 자동 생성)",
            ),
        ]),
    )
    return (
        f'<div style="background-color:{BG_WINDOW}; color:{TEXT_PRIMARY}; font-size:12px; line-height:1.55;">'
        f'<p style="color:{TEXT_SECONDARY}; margin-top:0px;">'
        "※ 텍스트/숫자 입력칸(접두어, 시작 번호, 여백 등)에 커서가 있을 때는 입력을 방해하지 않도록 단축키가 동작하지 않습니다."
        "</p>"
        f"{common}{tab1}{tab2}{tips}"
        "</div>"
    )


class ShortcutsHelpDialog(QDialog):
    """Resizable dark-themed dialog listing keyboard shortcuts and hidden workflow tips."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("단축키 및 사용 팁")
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
        self.btn_close = QPushButton("닫기")
        self.btn_close.setDefault(True)
        self.btn_close.clicked.connect(self.accept)
        btn_row.addWidget(self.btn_close)
        lay.addLayout(btn_row)


def show_shortcuts_dialog(parent: Optional[QWidget] = None) -> None:
    """Open the ShortcutsHelpDialog modally centered on parent."""
    dlg = ShortcutsHelpDialog(parent=parent)
    dlg.exec_()
