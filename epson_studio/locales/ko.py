# SPDX-License-Identifier: GPL-3.0-or-later
"""Korean string catalog for Scan Studio for Epson."""
from __future__ import annotations

STRINGS: dict[str, str] = {
    # Common
    "common.idle": "대기 중",
    "common.close": "닫기",
    "common.cancel": "취소",
    "common.none": "없음",
    "common.error_prefix": "오류: {err}",
    "common.log_mirror_title": "최근 상태 / 로그",
    "common.ir_badge_focus": "{lens} · 초점 {focus_mm:.1f}mm",

    # Toolbar
    "toolbar.status_disconnected": "● 미연결",
    "toolbar.status_simulation": "● 시뮬레이션",
    "toolbar.status_connected": "● {status}",
    "toolbar.no_scanner": "연결된 Epson 스캐너 없음",
    "toolbar.refresh": "새로고침",
    "toolbar.simulation": "시뮬레이션",
    "toolbar.tab1_short": "1. 평판 TPU",
    "toolbar.tab2_short": "2. 프레임 현상",
    "toolbar.tab1_full": "1. 평판 TPU 프리뷰 && 프레임 지정",
    "toolbar.tab2_full": "2. 프레임 현상 && IR 먼지 확인",
    "toolbar.zen": "Zen (Tab)",
    "toolbar.zen_tip": "좌/우 패널을 모두 접어 캔버스만 표시합니다 (Tab)",
    "toolbar.connect": "연결 / 진단",
    "toolbar.about": "정보",
    "toolbar.help_tip": "단축키 및 숨은 사용 팁 보기",
    "toolbar.lang_tip": "표시 언어 전환 (한글 / English)",

    # Tab 1 Action Bar
    "action.overview": "평판 전체 프리뷰",
    "action.overview_tip": "선택한 해상도로 평판 전체 프리뷰를 스캔합니다.",
    "action.ov_dpi_150": "150 DPI (빠름)",
    "action.ov_dpi_300": "300 DPI (정밀)",
    "action.ov_dpi_600": "600 DPI (초정밀)",
    "action.ov_dpi_tip": "프리뷰 스캔 해상도 (150: 빠름 · 300: 정밀 · 600: 초정밀)",
    "action.focus_cal": "포커스 캘리브레이션",
    "action.focus_cal_tip_tpu1": "TPU1 필름 홀더(6400 DPI 렌즈)의 최적 초점 높이를 측정합니다.",
    "action.focus_cal_tip_unsupported": "홀더 높이 포커스 캘리브레이션은 TPU1 필름 홀더 모드(6400 DPI 렌즈)에서만 지원됩니다.",
    "action.auto_fit": "프레임 경계 자동 맞춤",
    "action.auto_fit_tip": (
        "프리뷰의 어두운 홀더/필름 경계를 감지해 프레임 크기를 자동으로 맞춥니다.\n"
        "기본: 전체 프레임(다중 선택 시 선택 프레임만) · Shift+클릭: 선택 프레임만 맞춤"
    ),
    "action.inset_label": "여백:",
    "action.inset_tip": "감지된 경계에서 안쪽으로 들어와 맞추는 안전 여백(mm)",
    "action.landscape": "가로 보기",
    "action.portrait": "세로 보기",
    "action.rot_ccw_tip": "현재 보기 기준으로 반시계 90° 회전 (프레임 번호 유지)",
    "action.rot_cw_tip": "현재 보기 기준으로 시계 90° 회전 (프레임 번호 유지)",
    "action.flip_h": "⇄ 좌우",
    "action.flip_h_tip": "유제면이 위로 향하게 ANR 글라스로 눌러 스캔할 때 프리뷰·현상·자동 저장 결과를 좌우 반전합니다. (소스별 기억)",
    "action.flip_v": "⇅ 상하",
    "action.flip_v_tip": "현재 보기 기준으로 상하 반전 (180° + 좌우 반전으로 환원, 프레임 번호 유지)",
    "action.rot_ccw_tip_cur": "반시계 90° 회전 · 현재: {summary}",
    "action.rot_cw_tip_cur": "시계 90° 회전 · 현재: {summary}",
    "action.flip_h_tip_cur": "좌우 반전 (소스별 기억) · 현재: {summary}",
    "action.flip_v_tip_cur": "상하 반전 (180° + 좌우반전) · 현재: {summary}",
    "action.overview_dev": "네거티브 반전 프리뷰",
    "action.zoom_out_tip": "축소 (Ctrl+휠)",
    "action.zoom_reset_tip": "원래 크기로 맞추기",
    "action.zoom_in_tip": "확대 (Ctrl+휠)",
    "action.preset_label": "홀더 프리셋:",
    "action.preset_tip_holder": "{label} 홀더 프레임 배치 불러오기",
    "action.preset_tip_wide": "{label} 광폭 2열 프레임 배치 불러오기",
    "action.custom_grid": "커스텀 격자...",
    "action.custom_grid_tip": "필름 규격과 열×행 수량을 지정해 커스텀 프레임 격자를 일괄 생성합니다.",
    "action.auto_fit_after_overview": "프리뷰 후 자동 맞춤",
    "action.auto_fit_after_overview_tip": "평판 전체 프리뷰 스캔 완료 직후 현재 프레임들의 경계를 자동으로 맞춥니다.",

    # Holder presets
    "preset.narrow.v700_35mm_12": "35mm 12컷",
    "preset.narrow.v700_120_6x45": "120 6×4.5",
    "preset.narrow.v700_120_6x6": "120 6×6",
    "preset.narrow.v700_120_6x7": "120 6×7",
    "preset.narrow.v700_120_6x9": "120 6×9",
    "preset.narrow.v700_120_6x10": "120 6×10",
    "preset.narrow.v700_4x5_2": "4×5 2매",
    "preset.narrow.v700_slide_12": "슬라이드 12컷",
    "preset.wide.v700_35mm_12": "35mm 24컷",
    "preset.wide.v700_120_6x45": "6×4.5 ×8",
    "preset.wide.v700_120_6x6": "6×6 ×6",
    "preset.wide.v700_120_6x7": "6×7 ×6",
    "preset.wide.v700_120_6x9": "6×9 ×4",
    "preset.wide.v700_120_6x10": "6×10 ×4",
    "preset.wide.v700_4x5_2": "4×5 2매",
    "preset.wide.v700_slide_12": "슬라이드 12컷",

    # View orientation summary
    "view.landscape_270": "270° (가로)",
    "view.portrait_0": "0° (세로)",
    "view.flip_h_suffix": "{base} · 좌우반전",

    # Tab 1 Left Rail: Scan Controls
    "scan.group_title": "스캔 설정",
    "scan.source_label": "스캔 소스:",
    "scan.source_tpu": "TPU1 필름 홀더 (6400 DPI · 초점 ~3.0mm)",
    "scan.source_tpu2": "TPU2 8×10 글래스 (4800 DPI · 초점 0.0mm)",
    "scan.source_flatbed": "평판 반사 원고 (4800 DPI · 초점 0.0mm)",
    "scan.film_label": "필름 종류:",
    "scan.film_color_neg": "컬러 네거티브 (C-41)",
    "scan.film_bw_neg": "흑백 네거티브 (B&W)",
    "scan.film_positive": "포지티브 슬라이드 (E-6)",
    "scan.dpi_label": "해상도:",
    "scan.dpi_max_optical": "{dpi} DPI (최대 광학)",
    "scan.chk_ir": "IR 적외선 동시 스캔 (먼지·스크래치 복원)",
    "scan.ir_tip_supported": "TPU1 하드웨어 적외선(IR) 패스로 먼지·스크래치를 탐지·복원합니다. (은염 흑백 필름 제외)",
    "scan.ir_tip_unsupported": "하드웨어 IR 먼지·스크래치 복원은 TPU1 필름 홀더 모드(6400 DPI 렌즈)에서만 지원됩니다.",
    "scan.wf_immediate": "스캔 즉시 저장",
    "scan.wf_develop_first": "Tab 2 현상 후 저장",
    "scan.wf_tip": (
        "스캔 즉시 저장: 스캔 직후 출력 폴더에 바로 저장\n"
        "Tab 2 현상 후 저장: 임시 디스크 큐에 원본 보관 후 Tab 2에서 현상·일괄 저장"
    ),
    "scan.btn_single": "선택 프레임 스캔",
    "scan.btn_batch": "체크된 프레임 일괄 스캔",
    "scan.btn_cancel": "작업 중단",

    # Export Settings Group
    "export.group_title": "저장 설정",
    "export.fmt_label": "출력 포맷:",
    "export.fmt_tif": "16-bit TIFF (현상본)",
    "export.fmt_jpg": "8-bit JPEG (현상본)",
    "export.fmt_both": "16-bit TIFF + JPEG",
    "export.fmt_linear_tif": "16-bit Linear Raw TIFF (무보정 선형)",
    "export.fmt_linear_both": "16-bit Linear Raw + 현상 TIFF",
    "export.jpg_quality_label": "JPEG 화질:",
    "export.jpg_quality_tip": "JPEG 저장 시 화질 (1~100%, 기본 100%)",
    "export.prefix_label": "파일 접두어:",
    "export.start_label": "시작 번호:",
    "export.start_tip": "이 번호부터 순차 저장됩니다. 스캔 완료 시 다음 번호로 자동 증가합니다.",
    "export.dir_label": "저장 경로:",
    "export.btn_dir": "폴더",
    "export.btn_dir_tip": "스캔 파일 저장 폴더 변경",
    "export.btn_open_dir": "열기",
    "export.btn_open_dir_tip": "현재 저장 폴더를 탐색기/Finder로 열기",
    "export.dir_placeholder": "저장 폴더 경로",
    "export.chk_overwrite": "기존 파일 덮어쓰기 방지 (_2, _3 자동 부여)",
    "export.chk_dump_raw_ir": "무보정 Raw RGB+IR 덤프 함께 저장",
    "export.chk_dump_raw_ir_tip": "저장 폴더 하위 ir_raw_dumps/에 무보정 16-bit RGB/IR TIFF 및 진단 JSON을 함께 기록합니다.",
    "export.dlg_choose_dir": "저장 폴더 선택",
    "export.dlg_open_fail_title": "저장 폴더 열기 실패",
    "export.dlg_open_fail_body": "저장 폴더를 생성하거나 열 수 없습니다:\n{target}\n\n{exc}",
    "export.counter_log": "[카운터] 다음 시작 번호 자동 증가: {start} → {next_num} ({count}프레임)",

    # Tab 1 Frame List
    "frame_list.group_title": "프레임 목록",
    "frame_list.tooltip": "Ctrl+클릭 다중 선택 · 드래그로 새 박스 추가 · 우클릭 포함/제외 · Del 삭제 · 숫자 1~9 CMY·D 보정",
    "frame_list.btn_add": "+ 추가",
    "frame_list.btn_add_tip": "새 스캔 프레임을 수동 추가합니다.",
    "frame_list.btn_remove": "− 제거",
    "frame_list.btn_remove_tip": "선택된 프레임(들)을 제거합니다 (Delete).",
    "frame_list.btn_unscanned": "미스캔만",
    "frame_list.btn_unscanned_tip": "스캔 완료된 프레임은 체크 해제하고 미스캔 프레임만 체크합니다.",
    "frame_list.btn_renumber": "번호 정렬",
    "frame_list.btn_renumber_tip": "현재 보기 기준(좌→우, 위→아래)으로 프레임 번호를 다시 매깁니다.",
    "frame_list.selected_count": "선택: {count}개",
    "frame_list.selected_count_multi": "선택: {count}개 (일괄)",
    "frame_list.status_scanned": "스캔됨",
    "frame_list.status_unscanned": "미스캔",

    # Noritsu Pad & Grade Bar
    "noritsu.group_title": "Noritsu CMY · D",
    "noritsu.hint": "숫자키 1~9 · Shift: ±5스텝",
    "noritsu.hint_bar": "숫자키 1~9 보정 · Shift: ±5스텝",
    "noritsu.tip_c_neg": "Cyan 감소 / Red 증가 (-C · 키 7 · Shift: 5스텝)",
    "noritsu.tip_m_neg": "Magenta 감소 / Green 증가 (-M · 키 8 · Shift: 5스텝)",
    "noritsu.tip_y_neg": "Yellow 감소 / Blue 증가 (-Y · 키 9 · Shift: 5스텝)",
    "noritsu.tip_c_pos": "Cyan 증가 (+C · 키 4 · Shift: 5스텝)",
    "noritsu.tip_m_pos": "Magenta 증가 (+M · 키 5 · Shift: 5스텝)",
    "noritsu.tip_y_pos": "Yellow 증가 (+Y · 키 6 · Shift: 5스텝)",
    "noritsu.tip_d_neg": "농도 감소 / 밝게 (-D · 키 1 · Shift: 5스텝)",
    "noritsu.tip_reset": "노리츠 CMY · D 초기화 (N · 키 2)",
    "noritsu.tip_d_pos": "농도 증가 / 어둡게 (+D · 키 3 · Shift: 5스텝)",
    "noritsu.lock_on": "● 컬러·노출 잠금 ON",
    "noritsu.lock_off": "○ 컬러·노출 잠금",
    "noritsu.lock_tip_slide": "슬라이드 홀더 전체의 기준 노출·레벨을 잠가 모든 컷에 동일 적용합니다.",
    "noritsu.lock_tip_neg": "홀더 전체 프리뷰의 필름 베이스·농도·화이트밸런스 기준을 모든 컷에 동일 적용합니다.",
    "noritsu.unselected": "미선택",
    "noritsu.rot_ccw_tip": "선택 프레임 반시계 90° 회전 (-90°)",
    "noritsu.rot_cw_tip": "선택 프레임 시계 90° 회전 (+90°)",
    "noritsu.rot_180_tip": "선택 프레임 180° 회전",
    "noritsu.sld_none": "슬라이더 보정 없음",
    "noritsu.sld_none_default": "슬라이더 보정 없음 (기본값)",
    "noritsu.sld_applied": "슬라이더 보정 적용됨: {items}",
    "noritsu.sld_exp": "노출 {val:+.2f} EV",
    "noritsu.sld_con": "대비 {val:.2f}",
    "noritsu.sld_temp": "색온도 {val:+.1f}",
    "noritsu.sld_tint": "틴트 {val:+.1f}",
    "noritsu.sld_black": "암부 {val:.1f}%",
    "noritsu.sld_white": "명부 {val:.1f}%",
    "noritsu.sld_sat": "채도 {val:.2f}",
    "noritsu.sld_sharp": "선명도 {val:.2f}",
    "noritsu.sld_flip": "좌우반전",

    # Tab 2 Develop Controls & Panel
    "dev.slider_reset_tip": "더블클릭: 기본값으로 초기화",
    "dev.orient_group": "회전 && 반전",
    "dev.flip_h": "좌우 반전",
    "dev.border_label": "여백:",
    "dev.border_black_fill": "검은 여백 채우기",
    "dev.border_auto_crop": "자동 크롭",
    "dev.group_title": "현상 && IR 보정",
    "dev.exp": "노출 EV",
    "dev.con": "대비",
    "dev.temp": "색온도",
    "dev.tint": "틴트",
    "dev.sat": "채도",
    "dev.sharp": "선명도",
    "dev.chk_ir": "IR v4 먼지·스크래치 복원",
    "dev.ir_sens": "IR 민감도",
    "dev.btn_reset": "보정값 초기화",
    "dev.placeholder": "Tab 1에서 프레임을 스캔하면 여기에 현상 결과가 표시됩니다.",
    "dev.meta_idle": "스캔 대기 중",
    "dev.view_result": "AFTER (현상 + IR)",
    "dev.view_before": "BEFORE (기준 현상)",
    "dev.view_negative": "원본 네거티브",
    "dev.view_ir_mask": "IR 먼지 마스크",
    "dev.split_tip": "사진 위 세로선을 좌우로 드래그해 BEFORE / AFTER 비교",
    "dev.clipping": "클리핑 J",
    "dev.clipping_tip": "암부(파랑)/명부(빨강) 클리핑 경고 토글 (단축키 J)",
    "dev.straighten": "수평 보정",
    "dev.straighten_tip": "프리뷰 위에서 수평/수직 기준선을 드래그해 미세 기울기를 자동 보정합니다.",
    "dev.color_lock_tip": "홀더 전체 기준 필름 베이스·농도·화이트밸런스를 모든 컷에 동일 적용합니다.",
    "dev.save_current": "현재 프레임 저장",
    "dev.save_all": "스캔된 전체 저장",
    "dev.apply_all": "현재 설정 전체 적용",
    "dev.apply_all_tip": "현재 컷의 현상·CMY·D·IR 설정을 대기열의 모든 컷에 복사합니다. (개별 회전/반전 제외)",
    "dev.clear_queue": "대기열 비우기",
    "dev.clear_queue_tip": "Tab 2 작업 대기열과 임시 캐시 파일을 비웁니다.",
    "dev.lock_tag": " · 컬러잠금",
    "dev.queue_tag": " · 대기열",
    "dev.preview_error": "프리뷰 오류: {err}",

    # Preview Zoom Bar & Canvas
    "preview.fit": "맞춤",
    "preview.fit_tip": "화면에 맞추기 (더블클릭)",
    "preview.zoom_out_tip": "축소 (마우스 휠)",
    "preview.zoom_in_tip": "확대 (마우스 휠)",
    "preview.one_to_one_tip": "원본 픽셀 1:1 보기",
    "preview.hold_before": "BEFORE (Space 홀드 중)",
    "preview.straighten_hint": "수평/수직 기준선을 드래그하세요 (Esc 취소)",

    # Histogram
    "hist.no_data": "히스토그램 데이터 없음",

    # Flatbed Canvas
    "canvas.default_area_label": "Epson TPU 평판 영역",
    "canvas.empty_hint": (
        "{area_label} ({w_mm:.1f} × {h_mm:.1f} mm)\n"
        "‘평판 전체 프리뷰 스캔’을 실행하거나 홀더 프리셋을 선택하세요.\n"
        "(빈 영역을 드래그해 새 프레임을 직접 추가할 수 있습니다.)"
    ),
    "canvas.menu_renumber": "현재 보기 기준으로 번호 다시 매기기 (좌→우, 위→아래)",
    "canvas.rot_badge_multi": "{rot:+.1f}° ({cnt}개)",

    # Custom Grid Dialog
    "custom_grid.preset.custom": "사용자 지정",
    "grid.title": "커스텀 격자 일괄 생성",
    "grid.context": "유닛: {unit} ({w:.1f}×{h:.1f} mm) · 보기 방향: {orient}",
    "grid.grp_fmt": "1. 필름 규격 (현재 보기 기준)",
    "grid.lbl_film_type": "필름 타입:",
    "grid.lbl_frame_size": "프레임 크기:",
    "grid.btn_swap": "↔ 전환",
    "grid.btn_swap_tip": "프레임 가로/세로 방향 바꾸기",
    "grid.lbl_gap_x": "열:",
    "grid.lbl_gap_y": "행:",
    "grid.lbl_gap": "컷 간격:",
    "grid.grp_count": "2. 격자 수량",
    "grid.lbl_cols": "가로(열):",
    "grid.lbl_rows": "×  세로(행):",
    "grid.total_cuts": "총 {count}컷",
    "grid.grp_opt": "3. 생성 옵션",
    "grid.chk_order_by_view": "현재 보기 기준 좌→우, 위→아래 순번 부여",
    "grid.overflow_auto_fit": "간격·크기 자동 맞춤 (영역 내 균등 축소)",
    "grid.overflow_clip": "영역 밖 컷 제외",
    "grid.lbl_overflow": "초과 시:",
    "grid.btn_generate": "격자 일괄 생성",
    "grid.fit_ok": "필요 영역: {rw:.1f}×{rh:.1f} mm / 유효 영역: {aw:.1f}×{ah:.1f} mm (정상)",
    "grid.fit_auto": (
        "⚠ 유효 영역({aw:.1f}×{ah:.1f} mm) 초과 — 자동 맞춤 적용: {cols}×{rows} "
        "({fw:.1f}×{fh:.1f} mm, 간격 {gx:.1f}/{gy:.1f} mm)"
    ),
    "grid.fit_clip": "⚠ 유효 영역({aw:.1f}×{ah:.1f} mm) 초과 — 범위 밖 {dropped}컷 제외 ({kept}컷 생성)",

    # Shortcuts Help Dialog
    "shortcuts.title": "단축키 및 사용 팁",
    "shortcuts.intro": "※ 텍스트/숫자 입력칸(접두어, 시작 번호, 여백 등)에 커서가 있을 때는 입력을 방해하지 않도록 단축키가 동작하지 않습니다.",
    "shortcuts.sec_common": "1. 공통 단축키 (Tab 1 · Tab 2)",
    "shortcuts.common_tab": "Zen 모드 토글 — 좌/우 패널을 접어 캔버스만 넓게 표시 (텍스트 입력 중 제외)",
    "shortcuts.common_1_9": "노리츠 CMY·D 색상·농도 보정 (키패드/상단 숫자키 모두 지원)",
    "shortcuts.common_shift_1_9": "노리츠 CMY·D <b>±5스텝</b> 빠른 보정 (패드 버튼 Shift+클릭도 동일)",
    "shortcuts.common_2": "현재 프레임의 노리츠 CMY·D 값 초기화 (<b>N</b>)",
    "shortcuts.sec_tab1": "2. Tab 1 — 평판 TPU 프리뷰 & 프레임 지정",
    "shortcuts.tab1_wheel_key": "휠",
    "shortcuts.tab1_wheel": "마우스 커서 위치를 기준으로 확대 / 축소 (외부에선 좌상단 기준)",
    "shortcuts.tab1_drag_key": "빈 영역 드래그",
    "shortcuts.tab1_drag": "새 스캔 프레임 박스 직접 추가",
    "shortcuts.tab1_rclick_frame_key": "프레임 우클릭",
    "shortcuts.tab1_rclick_frame": "해당 프레임 스캔 포함 / 제외 토글",
    "shortcuts.tab1_rclick_empty_key": "빈 영역 우클릭",
    "shortcuts.tab1_rclick_empty": "현재 보기 기준(좌→우, 위→아래)으로 프레임 번호 다시 매기기",
    "shortcuts.tab1_ctrl_click_key": "클릭",
    "shortcuts.tab1_ctrl_click": "여러 프레임 다중 선택 (선택 후 일괄 이동·회전 가능)",
    "shortcuts.tab1_del": "선택된 프레임(들) 삭제 (Backspace는 캔버스/목록 포커스 시)",
    "shortcuts.tab1_rot_key": "회전 손잡이 드래그",
    "shortcuts.tab1_rot": "프레임 자유 회전 · {shift} 드래그: <b>15° 스냅</b> · 더블클릭: <b>0° 초기화</b>",
    "shortcuts.tab1_autofit_key": "+ 자동 맞춤 클릭",
    "shortcuts.tab1_autofit": "<b>프레임 경계 자동 맞춤</b> 시 선택된 프레임만 맞춤 (기본: 전체)",
    "shortcuts.sec_tab2": "3. Tab 2 — 프레임 현상 & IR 먼지 확인",
    "shortcuts.tab2_space_key": "(누르고 있기)",
    "shortcuts.tab2_space": "<b>BEFORE</b>(원본/보정 전) 즉시 비교 — 손을 떼면 AFTER 복귀",
    "shortcuts.tab2_j": "암부(파랑) / 명부(빨강) 클리핑 경고 오버레이 토글",
    "shortcuts.tab2_wheel_key": "휠 / 휠",
    "shortcuts.tab2_wheel": "프리뷰 확대·축소 (확대 상태에서 좌클릭 드래그로 패닝)",
    "shortcuts.tab2_dclick_key": "프리뷰 더블클릭",
    "shortcuts.tab2_dclick": "화면 맞춤(<b>Zoom Fit</b>)으로 즉시 복귀",
    "shortcuts.tab2_sld_key": "슬라이더 더블클릭",
    "shortcuts.tab2_sld": "해당 현상·IR·미세회전 슬라이더를 기본값으로 개별 초기화",
    "shortcuts.tab2_split": "사진 위 세로선을 좌우로 드래그해 BEFORE / AFTER 비교",
    "shortcuts.tab2_straighten_key": "<b>수평 보정</b> + {esc}",
    "shortcuts.tab2_straighten": "수평/수직 기준선 드래그로 미세 기울기 보정 ({esc} 취소)",
    "shortcuts.tab2_hud_key": "마우스 오버 HUD",
    "shortcuts.tab2_hud": "캔버스 위 포인터 위치의 실시간 X/Y 좌표 · RGB · L(명도) 표시",
    "shortcuts.sec_tips": "4. 기타 유용한 팁",
    "shortcuts.tip_wf_key": "저장 워크플로우",
    "shortcuts.tip_wf": "<b>스캔 즉시 저장</b>(자동 내보내기) vs <b>Tab 2 현상 후 저장</b>(임시 디스크 큐 보관 후 현상·일괄 저장)",
    "shortcuts.tip_apply_all_key": "<b>현재 설정 전체 적용</b>",
    "shortcuts.tip_apply_all": "Tab 2에서 현재 컷의 현상·CMY·D·IR 설정을 대기열의 모든 컷에 복사 (개별 회전/반전 제외)",
    "shortcuts.tip_flip_key": "<b>⇄ 좌우</b> (ANR 글래스)",
    "shortcuts.tip_flip": "유제면이 위로 향한 8×10 글래스 스캔용 좌우 반전 (프리뷰·현상·저장 통합, 소스별 자동 기억)",
    "shortcuts.tip_lock_key": "<b>컬러·노출 잠금</b>",
    "shortcuts.tip_lock": "홀더/스트립 전체의 필름 베이스·노출·화이트밸런스를 모든 컷에 동일 기준으로 고정",
    "shortcuts.tip_focus_key": "포커스 캘리브레이션",
    "shortcuts.tip_focus": "결과 표에서 행 클릭 또는 {up} / {down} 방향키로 100% 크롭 즉시 비교",
    "shortcuts.tip_save_dir_key": "기본 저장 경로",
    "shortcuts.tip_save_dir": "Windows·macOS 공통 <code>~/Pictures/ScanStudioForEpson</code> (폴더가 없으면 자동 생성)",

    # Focus Tutorial
    "focus_tut.dup_warning": (
        "안내: {height:.2f} mm는 이미 측정했습니다. "
        "홀더 높이를 바꿨다면 '현재 홀더 높이(mm)' 입력값도 함께 수정해 주세요."
    ),
    "focus_tut.s1_badge": "1단계 / 3 · 측정 0 / 3~5회",
    "focus_tut.s1_title": "1단계: 준비 및 기준 높이 측정",
    "focus_tut.s1_body": (
        "1) 메인 화면에서 프리뷰 후 피사체(글자·입자·윤곽선)가 있는 프레임을 선택했는지"
        "(또는 중심 X/Y가 필름 위인지) 확인하세요. 첫 측정 후 중심 X/Y와 DPI는 자동 고정됩니다.\n"
        "2) 기본 홀더 높이(예: 2.50 mm)로 장착하고 아래 '100% 크롭 스캔 & 선예도 측정'을 눌러 "
        "기준 측정을 시작하세요."
    ),
    "focus_tut.s2_badge_same": "2단계 / 3 · 측정 {distinct} / 3~5회",
    "focus_tut.s2_badge_dup": "2단계 / 3 · 고유 높이 {distinct}곳 / 최소 3곳 (총 {count}회)",
    "focus_tut.s2_title": "2단계: 홀더 높이 변경 및 반복 측정",
    "focus_tut.s2_body": (
        "물리적 필름 홀더 높이(조절기/스페이서)를 한 단계씩 변경하세요"
        "(예: +0.50 mm / -0.50 mm, V700·V850 기준 2.0~4.0 mm 구간).\n"
        "반드시 창 상단의 '현재 홀더 높이(mm)' 입력값도 변경된 높이에 맞춰 수정한 뒤 스캔을 반복하세요 "
        "(결과 비교까지 서로 다른 높이 {remaining}곳 더 측정)."
    ),
    "focus_tut.s3_badge": "3단계 / 3 · 측정 {distinct} / 3~5회 (완료 가능)",
    "focus_tut.s3_badge_many": "3단계 / 3 · 측정 {distinct}곳 (완료 가능)",
    "focus_tut.s3_title": "3단계: 결과 비교 및 최적 높이 확정",
    "focus_tut.s3_body": (
        "그래프와 하단 측정 표(행 클릭 또는 ↑/↓ 방향키로 100% 크롭 비교)에서 가장 선명한 높이를 확인하세요.\n"
        "원하면 최고 점수 주변(±0.25 mm)에서 4~5회차 미세 측정을 이어갈 수 있습니다."
    ),
    "focus_tut.best_callout": (
        "★ 추천 최적 높이: {height:.2f} mm (선예도 {score:.2f}) — "
        "필름 홀더 높이 조절기를 {height:.2f} mm로 최종 고정하고 스캔을 시작하세요."
    ),
    "focus_tut.prompt_title": "포커스 캘리브레이션 — 튜토리얼 안내",
    "focus_tut.prompt_heading": "튜토리얼 모드로 진행하시겠습니까?",
    "focus_tut.prompt_desc": (
        "단계별 안내에 따라 홀더 높이를 바꿔가며 3~5회 측정하면 "
        "최적의 홀더 높이를 손쉽게 찾을 수 있습니다."
    ),
    "focus_tut.btn_yes": "예 (튜토리얼 시작)",
    "focus_tut.btn_no": "아니오 (일반 모드)",
    "focus_tut.chk_skip": "다음부터 묻지 않고 바로 일반 모드로 열기",
    "focus_tut.btn_complete": "튜토리얼 완료",
    "focus_tut.btn_exit": "일반 모드로 전환",

    # Focus Calibration Dialog
    "focus_cal.unsupported_title": "포커스 캘리브레이션 안내",
    "focus_cal.unsupported_body": (
        "홀더 높이 포커스 캘리브레이션은 'TPU1 필름 홀더(6400 DPI 렌즈)' 모드 전용입니다.\n"
        "유리면 밀착(TPU2 8x10) 및 평판 반사 원고 모드는 유리면(0.0 mm) 고정 초점을 사용합니다."
    ),
    "focus_cal.title": "Epson 포커스 캘리브레이션 도우미 (홀더 높이 최적화)",
    "focus_cal.info": (
        "Epson V700/V800/V850은 고정 초점 렌즈이므로 필름 홀더 높이 조절기(또는 심)를 바꿔가며 "
        "중앙 100% 등배 크롭의 라플라시안 분산 선예도 점수를 비교해 최적 높이를 찾습니다."
    ),
    "focus_cal.chart_empty": "홀더 높이를 변경하며 100% 크롭 스캔을 실행하면\n선예도 곡선이 여기에 표시됩니다.",
    "focus_cal.chart_best": "최적 {height:.2f}mm",
    "focus_cal.chart_xaxis": "홀더 높이 (mm)",
    "focus_cal.lbl_height": "현재 홀더 높이(mm):",
    "focus_cal.lbl_cx": "중심 X(mm):",
    "focus_cal.lbl_cy": "중심 Y(mm):",
    "focus_cal.btn_scan": "100% 크롭 스캔 && 선예도 측정",
    "focus_cal.btn_scanning": "측정 스캔 중...",
    "focus_cal.btn_cancel": "중단",
    "focus_cal.grp_crop": "100% 등배 크롭 미리보기",
    "focus_cal.crop_waiting": "측정 대기 중",
    "focus_cal.grp_chart": "홀더 높이별 선예도 그래프 (Laplacian Variance)",
    "focus_cal.col_height": "홀더 높이 (mm)",
    "focus_cal.col_lap": "라플라시안 선예도",
    "focus_cal.col_ten": "Tenengrad",
    "focus_cal.col_note": "비고",
    "focus_cal.best_none": "최적 높이: 아직 측정 없음",
    "focus_cal.best_fmt": "최적 홀더 높이: {height:.2f} mm (선예도 {score:.2f})",
    "focus_cal.btn_tutorial_start": "튜토리얼 시작하기",
    "focus_cal.btn_tutorial_stop": "튜토리얼 종료",
    "focus_cal.btn_clear": "기록 초기화",
    "focus_cal.lock_tip": "동일 피사체·해상도 비교를 위해 첫 측정 후 고정됩니다. 변경하려면 '기록 초기화'를 누르세요.",
    "focus_cal.status_start": "포커스 캘리브레이션 크롭 스캔 시작...",
    "focus_cal.status_cancel_req": "스캔 중단 요청 중...",
    "focus_cal.status_preview": "미리보기: {height:.2f}mm (선예도 {score:.1f})",
    "focus_cal.status_tut_done": "튜토리얼 완료 — 홀더 높이를 {height:.2f} mm로 고정하고 스캔하세요.",
    "focus_cal.status_done": "측정 완료 ({height:.2f}mm, 선예도 {score:.1f})",
    "focus_cal.status_cancelled": "측정 스캔 중단됨",
    "focus_cal.err_title": "포커스 캘리브레이션 오류",
    "focus_cal.err_body": "크롭 스캔 실패:\n{err}",
    "focus_cal.note_best": "★ 최적 선예도",

    # About dialog
    "about.title": "정보 — {app_name}",
    "about.html": (
        "<p><b>{app_name} v{version}</b></p>"
        "<p>Epson Perfection V700 / V750 / V800 / V850 "
        "(GT-X900 / GT-X970 / GT-X980) 평판 필름 스캐너용 오픈소스 스캔·현상 프로그램입니다.<br>"
        "라이선스: <code>GPL-3.0-or-later</code></p>"
        "<p>"
        '• <b>GitHub:</b> <a href="https://github.com/presstheshutter/scan-studio-for-epson" '
        'style="color:#93c5fd;">github.com/presstheshutter/scan-studio-for-epson</a><br>'
        '• <b>버그 제보 (Issues):</b> <a href="https://github.com/presstheshutter/scan-studio-for-epson/issues" '
        'style="color:#93c5fd;">github.com/presstheshutter/scan-studio-for-epson/issues</a><br>'
        '• <b>자발적 후원 (Ko-fi):</b> <a href="https://ko-fi.com/presstheshutter" '
        'style="color:#93c5fd;">ko-fi.com/presstheshutter</a>'
        "</p>"
        '<p style="color:#9a9a9a;">'
        "※ 본 프로젝트는 여가 시간에 유지보수하는 독립 오픈소스 소프트웨어(AS-IS)이며, "
        "제조사명(Epson 등)은 하드웨어 호환성 식별 목적으로만 사용됩니다."
        "</p>"
    ),

    # Main Window dialogs / logs / status
    "mw.export_ok": "[저장 완료] F{idx} → {path}",
    "mw.export_fail": "[저장 실패] F{idx}: {err}",
    "mw.apply_all_log": "[일괄 적용] F{src} 현상 설정을 다른 {cnt}개 프레임에 적용했습니다.",
    "mw.unsaved_title": "미저장 대기열 확인",
    "mw.unsaved_body": "Tab 2 대기열에 미저장 프레임 {unsaved}컷이 남아 있습니다.\n어떻게 진행할까요?",
    "mw.unsaved_append": "기존 목록에 추가",
    "mw.unsaved_clear": "기존 목록 비우고 새로 시작",
    "mw.low_space_title": "임시 저장 공간 부족 경고",
    "mw.low_space_body": (
        "Tab 2 디스크 큐 예상 필요 용량({req_gb:.2f} GB)이 "
        "임시 폴더 여유 공간({free_gb:.2f} GB)보다 큽니다.\n계속 진행할까요?"
    ),
    "mw.ir_small_area": "[IR 안내] F{idx} 영역({w}×{h}px)이 128px 미만이어서 IR 정합은 기본 오프셋 폴백으로 진행됩니다.",
    "mw.mode_sim": "[모드] Epson V700 시뮬레이터 활성화",
    "mw.mode_usb": "[모드] 실기기 USB 모드",
    "mw.dir_replaced": "[저장 경로 보정] 쓰기 불가 경로('{old}')를 기본 경로('{new}')로 자동 변경했습니다.",
    "mw.select_frame_title": "프레임 선택",
    "mw.select_frame_body": "스캔할 프레임을 선택하세요.",
    "mw.no_checked_title": "프레임 없음",
    "mw.no_checked_body": "체크된 프레임이 없습니다.",
    "mw.diag_log": "[진단] {model} ({path}) | 광학 {dpi} DPI | {lens} (초점 {focus_mm:.1f}mm) | {status}",
    "mw.ir_bw_auto_off": "[IR 안내] 전통 은염 흑백 필름은 적외선을 차단하므로 IR을 자동 해제했습니다. (Ilford XP2 등 C-41 흑백은 수동 체크 가능)",
    "mw.renumber_done": "[번호 재정렬] 현재 보기 기준(좌→우, 위→아래)으로 {count}개 프레임 번호를 다시 매겼습니다.",
    "mw.color_lock_ov_updated": "[컬러 잠금] 새 프리뷰 기준 갱신됨 ({count}컷 기준)",
    "mw.color_lock_ov_cleared": "[컬러 잠금] 새 프리뷰에서 유효 필름을 찾지 못해 잠금을 해제했습니다.",
    "mw.export_no_data": "[저장 안내] F{idx} 스캔 데이터가 없습니다.",
    "mw.export_all_no_data": "[저장 안내] 저장할 스캔 프레임이 없습니다.",
    "mw.queue_staged": "[대기열 등록] F{idx} ({w}×{h}px, {dpi} DPI)",
    "mw.queue_stage_fail": "[대기열 오류] F{idx}: {err}",
    "mw.clear_queue_title": "대기열 비우기",
    "mw.clear_queue_body": "미저장 프레임 {unsaved}컷의 임시 디스크 파일을 삭제합니다.\n계속할까요?",
    "mw.clear_queue_done": "[대기열] 작업 대기열 및 임시 캐시 파일을 비웠습니다.",
    "mw.queue_ready_tab2": "[Tab 2 대기열] 스캔 완료 — Tab 2에서 현상 후 저장하세요.",
    "mw.grid_note_auto": " (자동 맞춤 적용)",
    "mw.grid_note_clip": " (범위 밖 {dropped}컷 제외)",
    "mw.grid_done": "[커스텀 격자] {cols}×{rows} ({count}컷, {fw:.1f}×{fh:.1f}mm) 생성 완료{note}",
    "mw.autofit_need_preview": "[자동 맞춤] 먼저 평판 전체 프리뷰 스캔을 실행하세요.",
    "mw.autofit_no_frames": "[자동 맞춤] 보정할 프레임이 없습니다.",
    "mw.color_lock_autofit_updated": "[컬러 잠금] 자동 맞춤 후 기준 갱신됨 ({count}컷 기준)",
    "mw.autofit_done": "[자동 맞춤] {target}개 대상 중 {changed}개 프레임 경계 보정 (안쪽 여백 {inset:.1f}mm)",
    "mw.check_unscanned_done": "[미스캔 선택] {total}개 중 미스캔 {unscanned}개 프레임 체크됨",
    "mw.color_lock_off_status": "홀더 컬러·노출 잠금 OFF (개별 컷 자동 보정)",
    "mw.color_lock_off_log": "[컬러 잠금] 해제됨",
    "mw.color_lock_need_scan_status": "컬러 잠금 안내: 먼저 평판 프리뷰 또는 프레임 스캔을 실행하세요.",
    "mw.color_lock_need_scan_log": "[컬러 잠금] 먼저 평판 프리뷰 또는 프레임 스캔을 수행하세요.",
    "mw.color_lock_on_status": "홀더 컬러·노출 잠금 ON ({count}컷 기준)",
    "mw.color_lock_on_log": "[컬러 잠금] {count}개 프레임 기준 컬러·노출 잠금 적용",
    "mw.safe_close_status": "안전 종료 중: 진행 중인 USB 작업을 중단하고 있습니다...",
    "lang.name_ko": "한국어",
    "lang.name_en": "영어",
    "mw.lang_switched": "[언어] 표시 언어를 {lang}로 전환했습니다.",

    # IR Preview Labels
    "ir.mask_bw": "IR 마스크: 흑백 네거티브는 IR 미지원",
    "ir.mask_dark_leader_dn": "IR 마스크: 어두운 리더/미사용 영역으로 생략 (IR 기준 {ir_base:.0f} DN)",
    "ir.mask_dark_leader": "IR 마스크: 어두운 리더/미사용 영역으로 생략",
    "ir.mask_skip_gt22": "IR 마스크 (안전장치 생략: >22%)",
    "ir.mask_zero": "IR 마스크 (검출 픽셀: 0)",
    "ir.mask_count": "IR 마스크 (검출 픽셀: {count:,})",
    "ir.mask_no_data": "IR 마스크: IR 데이터 없음",
    "ir.mask_disabled": "IR 마스크: IR 제거 꺼짐",

    # Workers
    "worker.cancelled": "사용자 요청으로 스캔이 중단되었습니다.",
    "worker.lens_hint": "[{lens} · 초점 {focus_mm:.1f}mm]",
    "worker.diag_connecting": "Epson 평판 스캐너 연결 및 TPU 상태 확인 중...",
    "worker.diag_done": "진단 완료",
    "worker.diag_connected": "연결 완료: {model}",
    "worker.overview_done": "평판 전체 프리뷰 완료 {lens_hint}",
    "worker.overview_done_detail": "평판 전체 프리뷰 완료 {lens_hint} ({w}x{h}, {elapsed:.2f}s)",
    "worker.interlock_prefix": "[좌표 안전차단] {err}",
    "worker.strip_label": "원샷 스트립 F{start}~F{end} ({count}컷)",
    "worker.wait_export_settle": "[{label}] 직전 컷 현상·저장 완료 및 USB 안정화 대기 중...",
    "worker.chunk_tag": "묶음 {idx}/{total} · ",
    "worker.phase1_rgb": "[{tag}1단계 RGB {idx}/{total} · {label}] {lens_hint} {msg}",
    "worker.phase2_ir": "[{tag}2단계 IR {idx}/{total} · {label}] {lens_hint} {msg}",
    "worker.scan_done": "스캔 완료 {lens_hint}",
    "worker.scan_done_detail": "{total}개 프레임 스캔 완료 {lens_hint}",
    "worker.mem_skip_ir": " (메모리 부족으로 IR 생략)",
    "worker.prog_overview": "{lens_hint} {msg}",
    "worker.prog_group": "[{label} ({idx}/{total})] {lens_hint} {msg}",
    "worker.prog_chunk_group": "[{tag}{label}] {lens_hint} {msg}",

    # Scanner
    "scanner.cancelled": "사용자 요청으로 Epson 스캔이 중단되었습니다.",
    "scanner.warmup_cancelled": "사용자 요청으로 Epson 예열 대기가 중단되었습니다.",
    "scanner.fw_unresponsive": "스캐너 USB 펌웨어가 응답하지 않습니다. 스캐너 전원을 껐다 켠 뒤 '연결 / 진단'을 눌러주세요.{err_tag}",
    "scanner.bad_reply": "ESC/I-2 {op} 응답 비정상(len={length}, hex={hex_str}) — 스캐너 전원을 껐다 켠 뒤 '연결 / 진단'을 눌러주세요.",
    "scanner.warmup_progress": "Epson 램프 예열 중... ({sec}s)",
    "scanner.warmup_poll_fail": "Epson 램프 예열 상태 조회 실패({reason}, {sec:.0f}s)",
    "scanner.warmup_hw_err": "Epson 예열 중 하드웨어 오류(FS F={hex_str})",
    "scanner.warmup_timeout": "Epson 램프 예열 시간 초과({timeout:.0f}s)",
    "scanner.driver_guide": (
        "[Epson V-Series 드라이버 안내]\n"
        "• Windows: Epson Perfection V700/V850 공식 USB 드라이버(usbscan.sys)가 설치되어 있고 스캐너 전원이 켜져 있는지 확인하세요.\n"
        "• macOS: Homebrew libusb(brew install libusb) 및 pyusb 환경에서 Epson USB 연결을 확인하세요."
    ),
    "scanner.st_hw_err": "스캐너 하드웨어 오류",
    "scanner.st_cover_open": "TPU 덮개 열림",
    "scanner.st_tpu_ready": "TPU 준비됨",
    "scanner.st_flatbed_mode": "평판 반사 원고 모드",
    "scanner.ir_no_reply": "ESC/I-2 IR 활성화(ESC #) 응답 없음",
    "scanner.ir_payload_no_reply": "ESC/I-2 IR 활성화 페이로드 응답 없음",
    "scanner.usb_retry": "{label} (USB 복구 후 재시도 중...)",
    "scanner.usb_unrecovered": (
        "{exc}\n"
        "스캐너 USB 통신이 복구되지 않았습니다. 스캐너 전원을 껐다 켠 뒤 '연결 / 진단'을 눌러주세요. "
        "(Windows: USB 허브·전면 포트 대신 메인보드 후면 직결 및 'USB 선택적 절전 모드' 해제 권장)"
    ),
    "scanner.retry_failed": "ESC/I-2 스캔 재시도 실패: {label}",
    "scanner.ir_cooldown": "이전 IR 패스 후 스캐너 안정화 대기 중...",
    "scanner.fsw_rejected": "ESC/I-2 FS W 명령 거부(reply={reply}): {label}",
    "scanner.params_rejected": "ESC/I-2 스캔 파라미터 거부(reply={reply}): {label}",
    "scanner.fsg_no_reply": "ESC/I-2 FS G 응답 없음: {label}",
    "scanner.fsg_nak": "ESC/I-2 FS G 명령 거부(NAK): {label}",
    "scanner.resync_retry": "{label} (응답 동기화 재시도 중...)",
    "scanner.fsg_short_reply_fail": "ESC/I-2 FS G 짧은 응답 동기화 실패(len={length}, hex={hex_str}): {label}",
    "scanner.fsg_bad_header": "ESC/I-2 FS G 잘못된 블록 헤더(STX=0x{stx:02x}, hex={hex_str}): {label}",
    "scanner.warmup_retry_exceeded": "Epson 램프 예열 재시도 초과(status=0x{status:02x}): {label}",
    "scanner.wait_ready": "{label} (스캐너 준비 대기 중...)",
    "scanner.start_err": "ESC/I-2 스캔 시작 오류(FS G status=0x{status:02x}, FS F={fsf}): {label}",
    "scanner.hw_err_during_scan": "ESC/I-2 스캔 중 하드웨어 오류(status=0x{status:02x}, hex={hex_str}): {label}",
    "scanner.hdr_resync_retry": "{label} (헤더 동기화 재시도 중...)",
    "scanner.fsg_abnormal_hdr": "ESC/I-2 FS G 비정상 헤더(total={total} < expected={expected}, hex={hex_str}): {label}",
    "scanner.aborting_block": "스캔 중단 중 (현재 블록 마무리)...",
    "scanner.block_truncated": "ESC/I-2 블록 데이터 수신 중단(남은 바이트={remaining}): {label}",
    "scanner.block_err": "ESC/I-2 블록 {bi} 오류 코드(0x{err:02x}): {label}",
    "scanner.label_overview": "Epson 평판 전체 프리뷰 수신 중 ({dpi} DPI)",
    "scanner.label_gray": "Epson 16-bit 선형 흑백(1ch) 스캔 ({dpi} DPI)",
    "scanner.label_rgb": "Epson 16-bit 선형 RGB 스캔 ({dpi} DPI)",
    "scanner.label_ir": "Epson 적외선(IR) 먼지 채널 스캔 ({dpi} DPI)",
    "scanner.ir_unsupported": "현재 선택한 유닛은 적외선(IR) 스캔을 지원하지 않습니다.",

    # Simulator
    "sim.model_badge": "{name} [시뮬레이션]",
    "sim.status_ready": "TPU 시뮬레이터 준비됨",
    "sim.overview_prog": "Epson 평판 프리뷰 스캔 중 ({unit} 시뮬레이션)...",
    "sim.overview_done": "Epson 평판 프리뷰 완료",
    "sim.scan_prog": "Epson 시뮬레이션 스캔 중 ({dpi} DPI)...",
    "sim.scan_done": "Epson 시뮬레이션 스캔 완료",
    "sim.ir_prog": "Epson 시뮬레이션 IR 스캔 중 ({dpi} DPI)...",
    "sim.ir_done": "Epson 시뮬레이션 IR 스캔 완료",

    # Transport
    "transport.win_only": "EpsonUsbScanTransport(usbscan.sys)는 Windows 전용입니다. macOS/Linux에서는 EpsonLibUsbTransport를 사용해 주세요.",
    "transport.win_path_missing": "지정한 Epson USB 경로를 찾을 수 없습니다: {path}",
    "transport.win_not_found": (
        "Epson Perfection V700/V750/V800/V850 USB 스캐너를 찾을 수 없습니다. "
        "전원, USB 케이블 및 Windows Epson 스캐너 드라이버(usbscan.sys)를 확인하세요."
    ),
    "transport.win_open_fail": "Epson USB 장치 열기 실패 ({path}, WinError={err})",
    "transport.win_timeout_fail": "Epson USB 타임아웃 설정 실패 (WinError={err})",
    "transport.win_not_open": "Epson USB 장치가 열려 있지 않습니다.",
    "transport.win_write_fail": "Epson USB 쓰기 실패 (WinError={err})",
    "transport.win_read_fail": "Epson USB 읽기 실패 (WinError={err})",
    "transport.libusb_missing": "pyusb / libusb가 설치되어 있지 않습니다. macOS에서는 'brew install libusb' 및 'pip install pyusb'가 필요합니다.",
    "transport.libusb_not_found": "Epson Perfection V700/V750/V800/V850 USB 장치를 찾을 수 없습니다.",
    "transport.libusb_op_set_cfg": "장치 구성(set_configuration)",
    "transport.libusb_op_claim": "인터페이스 점유(claim_interface)",
    "transport.libusb_op_write": "쓰기",
    "transport.libusb_op_read": "읽기",
    "transport.libusb_no_ep": "Epson USB Bulk IN/OUT 엔드포인트를 찾을 수 없습니다.",
    "transport.libusb_busy": (
        "Epson libusb {op} 실패: {exc}\n"
        "다른 프로그램이 스캐너를 점유 중입니다. macOS의 이미지 캡처(Image Capture), "
        "미리보기(Preview), Epson Scan, Epson Scanner Monitor 등을 완전히 종료한 뒤 다시 시도하세요."
    ),
    "transport.libusb_fail": "Epson libusb {op} 실패: {exc}",
    "transport.libusb_not_open": "Epson libusb 장치가 열려 있지 않습니다.",

    # Frame geometry interlock errors
    "geom.nan_coords": "비정상 좌표값(NaN/Inf): unit={unit}, req=({x}, {y}, {w}, {h}), bounds=({aw}, {ah})",
    "geom.out_of_range": "스캔 좌표 범위 오류: unit={unit}, req=({x:.2f}, {y:.2f}, {w:.2f}, {h:.2f}) mm (조건: x>=0, y>=0, w>0, h>0, bounds={aw:.2f}×{ah:.2f} mm)",
    "geom.exceeds_bounds": "스캔 영역이 {unit} 물리 경계를 벗어남: req=({x:.2f}, {y:.2f}, {w:.2f}, {h:.2f}) -> end=({x1:.2f}, {y1:.2f}) > bounds=({aw:.2f}, {ah:.2f}) mm",
    "geom.too_small_area": "스캔 영역 유효 크기 부족: unit={unit}, req=({x:.2f}, {y:.2f}, {w:.2f}, {h:.2f}) mm, clamp=({cx:.2f}, {cy:.2f}, {cw:.2f}, {ch:.2f}) mm",
    "geom.bad_box": "F{idx} 비정상 프레임 크기/좌표: x={x}, y={y}, w={w}, h={h}, rot={rot}",
    "geom.below_min_mm": "F{idx} 프레임 크기 최소 하한 미달: {w:.2f}×{h:.2f} mm < 최소 {min_mm:.1f}×{min_mm:.1f} mm",
    "geom.below_min_px": "F{idx} 스캔 픽셀 크기 부족({w_px}×{h_px}px < 최소 {min_px}×{min_px}px, dpi={dpi})",
    "geom.rot_out_of_bounds": "F{idx} 회전 프레임(∠{rot:+.1f}°)이 {unit} 경계를 벗어나 잘림: 이탈 꼭짓점={corners}, bounds={aw:.2f}×{ah:.2f} mm",
    "geom.rot_aabb_clamped": "F{idx} 회전 AABB 클램핑 잘림 감지(∠{rot:+.1f}°): AABB={aw:.2f}×{ah:.2f} mm < 필요={tw:.2f}×{th:.2f} mm, req=({x:.2f}, {y:.2f}, {w:.2f}, {h:.2f}) mm",
    "geom.rot_aabb_oversized": "F{idx} 회전 AABB 비정상 확대(∠{rot:+.1f}°): 원본={w:.2f}×{h:.2f} mm, AABB={aw:.2f}×{ah:.2f} mm (면적비={ratio:.2f}x > 한도 {limit:.2f}x)",

    # Processing errors
    "proc.tiff_gt_4gb": "TIFF 파일 크기가 4GB를 초과합니다.",
    "proc.tiff_encode_fail": "TIFF 인코딩 실패: {path}",
    "proc.ir_tiff_encode_fail": "IR TIFF 인코딩 실패: {path}",
    "proc.ir_mask_png_encode_fail": "IR 마스크 PNG 인코딩 실패: {path}",
}
