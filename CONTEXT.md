# Scan Studio for Epson — CONTEXT.md

## 목적
Epson Perfection V700/V750/V800/V850 필름 스캐너용 데스크톱 스캔·현상·IR 먼지 제거 스튜디오 (PyQt5, Windows/macOS).

## 주요 파일 구조
- `epson_studio/esci2.py` — ESC/I-2 프로토콜 인코딩·파싱
- `epson_studio/transport.py` — USB 전송 백엔드
- `epson_studio/scanner.py` — 하드웨어 스캐너 제어
- `epson_studio/simulator.py` — 모의 스캐너
- `epson_studio/processing.py` — 현상 파이프라인 (C-41/흑백/슬라이드, IR v3 먼지 복원, 회전, 언샤프 마스크)
- `epson_studio/focus.py` — 포커스 선명도 측정
- `epson_studio/models.py` — 데이터 모델 (`FrameBox`, `ScanResult`, `EpsonDiagnostic`)
- `epson_studio/frame_geometry.py` — 회전 프레임 AABB 계산, RGB/IR 자동 회전·크롭, 이동/리사이즈 기하 헬퍼
- `epson_studio/view_transform.py` — D4 8방향(회전 4 × 반전 2) 정규형 좌표 변환 및 보기 기준 프레임 번호 재정렬
- `epson_studio/i18n.py` / `epson_studio/locales/{ko,en}.py` — 순수 Python 런타임 한/영 번역 엔진(OS 언어 자동 감지, `QSettings` 저장, `languageChanged` 시그널) 및 전체 UI/로그/에러 카탈로그
- `epson_studio/custom_grid.py` — 필름 규격·열×행 커스텀 격자 일괄 생성 및 D4 역변환/영역 초과 처리
- `epson_studio/disk_queue.py` — Tab 2 현상 후 저장용 디스크 백킹 큐(`.npy`/프록시/썸네일/메타·공간 점검·스테일 정리)
- `epson_studio/frame_autofit.py` — 프리뷰 이미지 기반 프레임 경계(홀더/유리면/네거티브 여백) 자동 감지 및 스냅
- `scripts/publish_github_release.py` / `.github/release_notes_template.md` — 3개 플랫폼 독립 릴리즈(`release-windows.yml`, `release-macos-arm64.yml`, `release-macos-intel.yml`) 공용 한/영 릴리즈 노트 템플릿 및 경합 안전 게시 스크립트
- `build_version_info.py` / `build_exe.bat` — Windows PE 버전 정보 생성기 및 로컬 EXE·포터블 ZIP 빌드 스크립트
- `epson_studio/gui/theme.py` — 공용 뉴트럴 그레이 플랫 테마 토큰·QSS 및 크로스플랫폼 폰트
- `epson_studio/gui/studio_widgets.py` — 공용 `ElidedLabel`, `SegmentedButtonBar`, `FilmstripBarWidget`, `CompactLogMirrorWidget`
- `epson_studio/gui/develop_controls.py` — Tab 2 회전/반전 및 현상 & IR 슬라이더 빌더
- `epson_studio/gui/develop_panel.py` — Tab 2 실시간 비파괴 현상 패널
- `epson_studio/gui/noritsu_pad.py` — 노리츠 스타일 CMY+D 패드 및 단축키
- `epson_studio/gui/flatbed_canvas.py` — Tab 1 평판 TPU 인터랙티브 캔버스(다중 선택, 자유/일괄 회전, 리사이즈)
- `epson_studio/gui/flatbed_canvas_paint.py` — `FlatbedCanvasWidget` 렌더링 헬퍼(내부 음영 없는 테두리 전용)
- `epson_studio/gui/focus_tutorial.py` — 포커스 캘리브레이션 튜토리얼 진입 팝업, `QSettings` 다시 보지 않기, 단계별 가이드 배너 위젯
- `epson_studio/gui/frame_list_widget.py` — Tab 1 프레임 목록 패널(다중 선택 표시 및 `+`/`-` 버튼)
- `epson_studio/gui/session_settings.py` — `QSettings` 세션 설정 안전 파싱·저장 헬퍼
- `epson_studio/gui/custom_grid_dialog.py` — 필름 규격·열×행 커스텀 격자 생성 모달 다이얼로그
- `epson_studio/gui/shortcuts_dialog.py` — 상단 `?` 버튼용 단축키·숨은 사용 팁 안내 다이얼로그
- `epson_studio/gui/main_window.py` — 메인 윈도우
- `tests/test_epson_studio.py` — 단위 및 헤드리스 GUI 테스트

## 실행 및 테스트 환경
- Python 표준 `unittest` 실행: `python -m unittest discover -s tests -v`
- GUI 오프스크린 테스트: `QT_QPA_PLATFORM=offscreen`

## 개발 규칙 요약 (`AGENTS.md`)
- GUI 파일(`epson_studio/gui/*.py`)은 ~500줄 이하로 모듈화 유지.
- `matplotlib` 등 대용량 패키지 추가 금지.
- 모든 소스 파일 상단 `# SPDX-License-Identifier: GPL-3.0-or-later` 헤더 유지.
- 기능/수정 작업은 별도 브랜치에서 진행, 사용자 승인 없이 `git push` 금지.

## 진행 현황
- [x] Tab 2 '현상 & IR 보정' 슬라이더 UI 개선 (실시간 수치 표시, 좌 `-` / 우 `+` 방향 통일, 파란 sub-page 채우기 제거) — `feat/develop-slider-ui` (`3af00aa`)
- [x] 우측 사이드바 저장 옵션·하단 로그 자동 확대 방지, 로그 자동 줄바꿈, 한 줄 상태 말줄임표(`...`) 처리 — `feat/develop-slider-ui` (`dee48e4`)
- [x] Tab 1 평판 프리뷰 스캔 프레임 자유 회전(PowerPoint형 회전 핸들, Shift 15° 스냅, AABB 스캔 + RGB/IR 자동 회전·크롭) — `feat/develop-slider-ui` (`a574f10`)
- [x] 스캔 영역 좌표 Interlock 및 RGB→IR 전환 안정화 딜레이(0.5s 전/후 + `status=146` 재시도 0.75s) — `feat/develop-slider-ui` (`e170c88`)
- [x] Tab 1 가로/세로 보기와 90°/180° 회전 기준 단일화, 프레임 수동 추가(`+`)/제거(`-`)·`Delete` 단축키 복원, `Ctrl+클릭` 다중 선택 및 일괄 회전(내부 음영 없음 유지) — `feat/develop-slider-ui` (`1829bde`)
- [x] Tab 2 '현상 & IR 보정' (및 미세 회전) 슬라이더 더블클릭 개별 기본값 초기화(`ResettableSlider`) + 라벨·프리뷰 즉시 동기화 — `feat/develop-slider-ui` (`6bec5f4`)
- [x] 홀더 컬러·노출 잠금 ON 시 홀더 테두리·빈 슬롯·회전 모서리 오염 차단(`extract_overview_frame_crop`, `extract_strip_calibration` 개별 크롭/필름 마스크/99.5% 상한) 및 로그 `color_lock`/`lock_cal` 기록 — `feat/develop-slider-ui` (`a7f2fe7`)
- [x] 연속 스캔 안정화 보강 (IR 후 2.0s cool-down, RGB/IR `status=146` 2.5s 재시도, `recover_stuck_session` Stage 3 핸들 `close→1.5s→open` 폴백, 직전 컷 현상·저장 완료 대기 + 1.5s 직렬화) 및 `FS G` 비정상/짧은 헤더(`02 00 ... 02 12 01 00`) 즉시 감지·`CAN` 재동기화 — `feat/develop-slider-ui` (`07952b3`)
- [x] 예열 폴링(`wait_until_warm`) 비파괴화(일시 `NAK`/짧은 응답/타임아웃 시 `CAN`/`reset_pipe` 없이 재폴링), RGB→IR 중복/후행 대기 축소(`0.5s` 단일화 + `0.1s` 후행), 핸드셰이크 전용 짧은 타임아웃(25s/10s, 종료·에러 시 원복) 및 단계별 로그(`epson_ir_handshake_steps`, `epson_pass_handshake_error`, `epson_warmup_poll_transient`) 추가 — `feat/develop-slider-ui` (`07952b3`)
- [x] `FS F` 분할 패킷(1~15B) 재조립·배출, 예열 폴링 기본 간격 `3.0s` 조정 및 연속 I/O 오류 3회 즉시 복구 승격(`timeout`/`aborted`), 메모리 예산 기반(700 MiB / 최대 12프레임) 배치 2단계 스캔(전체 RGB → 전체 IR, `scan_window_ir_only`, `plan_two_phase_ir_chunks`) 구현 — `feat/develop-slider-ui` (`07952b3`)
- [x] IR 램프 전환 예열 타임아웃 상향(`WARMUP_POLL_READ_TIMEOUT_S=25s`, `WRITE=10s`), `wait_until_warm(..., initial_delay=True)` 추가로 1ms `FS F` 연타 제거(실기 4컷 `F37~F40` 통과), 및 `docs/ESCI2_SIGNAL_SPEC.md` 작성 — `feat/develop-slider-ui` (`6375394`)
- [x] 복구·재연결·`status=146` 0ms 연타 백오프 보강 (`RECOVERY_STEP_SETTLE_S=0.3s`, `POST_RECOVERY_RETRY_SETTLE_S=0.5s`, `RECONNECT_SETTLE_S=0.5s`, `STATUS_146_PRE_PROBE_SETTLE_S=0.3s`, `FS W NAK` 취소 가능화, `RGB_PHASE_INTER_FRAME_SETTLE_S=0.35s`) 및 `docs/ESCI2_SIGNAL_SPEC.md` 동기화 — `feat/develop-slider-ui` (`ad1aa4e`)
- [x] 사전 할당 zero-copy `bytearray` 버퍼(`esci2.py`/`scanner.py`) 및 세로 스트립(열) 원샷 스캔(`plan_vertical_strip_groups` 800 MiB/채움률 60%/X겹침 65%, `slice_scan_result_from_strip`, `FlatbedScanWorker` 통합) 구현 및 규격서 동기화 — `feat/develop-slider-ui` (`1a1d727`)
- [x] 노출/베이스 통계 10% 안전 내부 마진·유효 필름 마스크 통합(`_compute_film_stats_mask`, `SAFE_STATS_BORDER_MARGIN_FRAC=0.10`), `color_lock`+IR 시 `lock_base` 직접 LUT 클리핑 버그 수정, Tab 1 `render_graded_overview`와 `develop_film_frame` 단일화, 다중 프레임 `extract_strip_calibration` `p75(per-frame d_high)` 전환으로 잠금 ON/OFF 평균 밝기 일치(`89.2` vs `87.9`), `develop_overview_preview` 홀더 경계·원형 노치·유리면 광학 반음영(penumbra) 주황/백색 번짐 제거, 새 프리뷰/소스 전환 시 잠금 갱신·해제, `export_ir_diag` 진단 필드(`color_lock_source`, `border_margin`, `valid_film_ratio`) 보강 — `feat/develop-slider-ui` (`6b4d572`)
- [x] macOS/Linux `EpsonLibUsbTransport` 보강 (`wMaxPacketSize` 512B 배수 정렬 읽기 + `_rx_buf` 버퍼링으로 15B 응답 `[Errno 84] Overflow` 방지, `errno` `60/110/84/75/32/19` 정밀 분류로 타임아웃 시 핸들 유지, `flush_rx_buffer`·`clear_halt`·Stage 3b `dev.reset()` 폴백, `status=146` 후속 `0x06` 배출) 및 `docs/ESCI2_SIGNAL_SPEC.md` 동기화 — `feat/develop-slider-ui` (`384c6c7`)
- [x] Tab 1 120 필름 홀더 프리셋 3종 추가(`v700_120_6x45`/`645` 4컷, `v700_120_6x9` 2컷, `v700_120_6x10` 2컷), `FlatbedActionBarWidget` 2행 정리 및 '프레임 경계 자동 맞춤(Auto Fit Frames)' + 안쪽 여백(`0.0~3.0 mm`, 기본 `0.4 mm`)·회전 프레임/다중 선택 지원 (`frame_autofit.py`) — `feat/develop-slider-ui` (`50f96f4`)
- [x] 포지티브 슬라이드(E-6) `pos_lo`/`pos_hi` 통계 참조 영역·마스크 교정 (`SLIDE_STATS_BORDER_MARGIN_FRAC=0.05` + 동적 홀더/유리면 테두리 트림, `0.025 < lum < 0.92` 마스크, 다중 슬롯 빈 암부/유리면 슬롯 필터링, `export_ir_diag.lock_cal`에 `pos_lo`/`pos_hi` 로깅) 및 Epson `FS W` 감마 인코딩 출력에 대한 중복 `1/2.2` 감마 제거(이중 감마 백화 수정) — `feat/develop-slider-ui` (`dcd7136`)
- [x] 세로 스트립 원샷 예산 축소(`DEFAULT_STRIP_ONESHOT_BUDGET_BYTES`: `800 → 350 MiB`) 및 `FS G` 블록 스트리밍 전용 읽기 타임아웃(`BLOCK_READ_TIMEOUT_S=60 s`, 종료 시 `120 s` 원복) 추가, `docs/ESCI2_SIGNAL_SPEC.md` 동기화 — `feat/develop-slider-ui` (`a538fce`)
- [x] `recover_stuck_session()` 복구 순서 교정: 비파괴 핸들 재오픈(`Stage 2: reopen_handle`) 우선 실행 후 실패 시에만 최후 수단 `IOCTL_RESET_PIPE`(`Stage 3: reset_pipe_can`) 실행, `docs/ESCI2_SIGNAL_SPEC.md` 및 단위 테스트 동기화 — `feat/develop-slider-ui` (`0c41dd5`, PR #5 머지 완료)
- [x] `v0.3.0` 릴리즈 준비(`epson_studio/__init__.py`, `ChangeLog.txt`, `README.md`, `.github/workflows/release.yml`, `AGENTS.md`) — PR #6 머지 완료(`main` `f0a597a`), `v0.3.0` 태그 푸시 완료
- [x] Windows(x64 포터블 ZIP + 단일 EXE) & macOS(arm64 `.zip`) 통합 릴리즈 워크플로우 구축 (`build_version_info.py`, `build_exe.bat`, `.github/workflows/release.yml`, `requirements.txt`, `AGENTS.md`, `epson-release-cut`) — PR #7~#10 머지 완료(`main` `7cd4384`); **`v0.3.0` Windows x64 4종 릴리즈 게시 완료**(run `51213571155`), macOS arm64는 러너 회복 후 `gh run rerun 51213571155 --failed`로 추가 첨부 예정
- [x] macOS `libusb` `FS F`/`FS I` 타임아웃 및 복구 보강 (`set_configuration()` 생략·`ENDPOINT_TYPE_BULK` 필터·`EBUSY/EACCES` 안내·`Overflow` 자동 `clear_halt` 제거, 진단 `15s/10s`·복구 프로브 `4s`·선행 `0x06(ACK)` 제거·`dev.reset()` 재열거 폴링·`errno`/버전 로그 보강, `docs/ESCI2_SIGNAL_SPEC.md` 및 단위 테스트 동기화) — `fix/macos-libusb-fsf-timeout` (`a6059f7`)
- [x] Windows USB 스트리밍 안정화 (`MAX_FS_BLOCK_BUFFER_BYTES=256 KiB` 상향 완화, `SetThreadExecutionState` 절전 방지, Stage 3 `reset_pipe→CAN` 핸들 보존, `block_bytes_read`/`stage_errors` 진단 및 복구 실패 시 전원 재인가/USB 선택적 절전 안내) — `fix/macos-libusb-fsf-timeout` (`e49d2be`)
- [x] `v0.4.0` 릴리즈 준비 (`epson_studio/__init__.py`, `README.md` 다운로드·USB 케이블/절전 주의사항 추가, `ChangeLog.txt`, `.github/workflows/release.yml` 동기화) — PR #11 머지 완료(`main` `8e1be62`), `v0.4.0` 태그 푸시 및 GitHub Actions 빌드 트리거 완료(run `51336709369`)
- [x] 포지티브 슬라이드(E-6) 후보 D 톤 튜닝 (`_compute_positive_levels` 채널별 암부 블랙 플로어 정렬 `delta_c <= 0.085` + `_apply_positive_tone_curve` `gamma 1.14` + `toe(0.28, 0.20)`, `pos_lo_rgb` 잠금/로그 호환 및 `develop_overview_preview` 통합) — `feat/positive-slide-tone-d` (`fa87315`)
- [x] C-41 컬러 네거티브 `locked_calibration` 후보 C 개선 (프레임별 `Max-Base`, `98.5%` 중앙값 `d_high`, 프레임별 중앙값 `gamma_blend`, `exposure_assist` 완만한 노출 스케일 보정 `0.45×strip+0.55×frame` / `0.65~1.35×`) — `feat/c41-color-lock-tuning` (`da6cff1`)
- [x] `v0.5.0` 릴리즈 준비 및 배포 트리거 (`epson_studio/__init__.py`, `ChangeLog.txt`, `README.md`, `.github/workflows/release.yml` 동기화, `build_version_info.py` 및 73건 테스트 통과) — PR #12 머지 완료(`main` `949eb83`), `v0.5.0` 태그 푸시 및 GitHub Actions 빌드 트리거 완료(run `51352680357`)
- [x] `v0.5.1` 릴리즈 및 배포 트리거 완료 (GT-X900 `ROM 1.06` / Windows `usbscan.sys` 512B 패킷 순서 역전 자동 복원 `repair_esci2_block_packet_rotation` + 512B 배수 정렬 `ReadFile` + 원클릭 진단 도구 `tools/diag_gtx900_banding.py`, 실기 8회 1.1 GB 정상 복원, `epson_studio/__init__.py`·`ChangeLog.txt`·`README.md`·`.github/workflows/release.yml`·`docs/ESCI2_SIGNAL_SPEC.md` 동기화, PE `0.5.1.0` 및 89건 테스트 통과) — PR #13 머지 완료(`main` `587355f`), `v0.5.1` 태그 푸시 및 GitHub Actions 빌드 트리거 완료(run `51921191821`)
- [x] 포커스 캘리브레이션 튜토리얼 모드 추가 및 안전 보강 (`focus_tutorial.py` 분리: 진입 팝업 + `focus_cal/skip_tutorial_prompt` 다시 보지 않기, 창 내 `튜토리얼 시작하기`/`튜토리얼 종료` 토글, 고유 높이 개수 기준 1→2→3단계 가이드·2단계 중복 높이 안내(3단계 숨김)·최적 높이 고정 안내·`튜토리얼 완료`, 스핀박스 `Enter` 오동작 차단, 스캔 중 입력 잠금 및 첫 측정 후 `중심 X/Y`·`DPI` 자동 고정, 테이블 클릭·`↑/↓` 방향키 100% 크롭 전환 및 초기화 복원, `TPU1` 전용 소스 가드, 스캔 버튼 `&&` 표기 보정, `GT-X900` 실기 검증 완료, 96건 테스트 통과) — `feat/focus-cal-tutorial` (`f7964c6`, `1f0559b`)
- [x] `v0.5.2` 릴리즈 및 배포 완료 (`epson_studio/__init__.py`·`ChangeLog.txt`·`README.md`·`.github/workflows/release.yml`·`build_exe.bat` 동기화, `--hidden-import epson_studio.gui.focus_tutorial`, PE `0.5.2.0` 및 96건 테스트 통과, Windows x64 + macOS arm64 6종 아티팩트 게시 완료) — PR #14 머지 완료(`main` `ea2e8ff`), run `52302704292` 성공
- [x] Ko-fi 후원 링크 추가 (`.github/FUNDING.yml`, `README.md` 후원/유지보수 안내, 앱 내 `정보` 다이얼로그 클릭 가능 링크 및 단위 테스트, 97건 테스트 통과) — PR #15 머지 완료(`main` `148cbfd`)
- [x] PyQt5 뉴트럴 그레이 플랫 UI 리디자인 (Trichroma Lab 스타일 토큰·QSS, Tab 1 풀 하이트 3단 레이아웃, Tab 2 안 C 제로스크롤 프로 랩 + 4모드 `AFTER|BEFORE|NEG|IR MASK` + `SPLIT` 커튼 + `Space` 홀드 `BEFORE` + `J` 클리핑 + 실시간 RGB/L HUD + `Tab` Zen 모드, `studio_widgets.py`, 커스텀 0점 틱 `ResettableSlider`, Gray+2px 언더라인 노리츠 CMY·D 버튼, PyInstaller `--hidden-import`, 98건 테스트 통과) — `feat/neutral-grey-pro-ui` (미커밋)
- [x] 흑백 네거티브(`bw_negative`) 전용 16-bit 1채널(Grayscale) 스캔 지원 (`unpack_epson_16bit_gray`, `color_mode="gray"` 1/3 전송량·블록 수·덤프 절감, 1채널 B&W 현상 고속 경로, 2D 그레이스케일 `save_image`, 채널 인지 스트립/청크 예산, `recover_stuck_session` Stage 2 폴백 `CAN`·에러 로깅 보완, `docs/ESCI2_SIGNAL_SPEC.md` 동기화) — 미커밋
- [x] 대용량 일괄 스캔 USB 안정화 및 Stage 1 `fsf=00` 복구 보완 (`DEFAULT_NON_IR_STRIP_BUDGET_BYTES=120 MiB` / `MAX_HEIGHT_MM=115 mm`로 비-IR 120 컷별 분리·35mm 병합 유지, `_probe_fs_status_ok` 선행 `0x00`/`0x06` 제거·분할 이어 읽기, Stage 1 비정상 짧은 응답 드레인/`ESC @` 복구, `epson_fsg_read_error` `rx_buf_len`/`req_size` 계측, `ExportWorker` 대용량 프레임 `gc.collect()`) — 미커밋
- [x] TPU2 + 8×10 ANR 글래스(유제면 위) 워크플로우 개선 (Tab 1↔Tab 2↔저장 통합 `좌우 반전` 토글·$D_4$ 대칭 회전/반전 매핑·미러 캔버스 드래그/리사이즈/회전, TPU2 광폭 2열 프리셋 6종 및 동적 라벨, `프리뷰 후 자동 맞춤` 체크박스, `미스캔만` 일괄 체크 복구 버튼, 소스별 `flip_h`·프레임 배치 `QSettings` 자동 기억) — 미커밋
- [x] Coolscan IR v4 먼지·스크래치 복원 알고리즘 이식 (등방 `2×2` 다운샘플 전방향 0~180° + 2스케일 Fine/Wide 리지 맵, 가로·세로 등방 점형 필터, 점/스크래치 분리 팽창 + `3×3` 끊김 보강 + 굴절 헤일로 흡수, 동적 Telea 인페인팅 반경 `최대 8.5×scale`·패딩 `20×scale`, Epson `v700_ir_mode` 근포화 보호 유지) — `6da528b`
- [x] [Phase 1/4] Tab 1/Tab 2 통합 앵커 줌 엔진(`zoom_at` 포인터/좌상단 고정), `QSettings` 자동 캐시 확장(`film_type`/`scan_dpi`/`include_ir`/`auto_fit_inset`/`overview_dev`, 300ms 디바운스·손상값 폴백), 프레임 최소 크기 `2.0 mm` 단일 상수화(`MIN_FRAME_SIZE_MM`, `<16px` 인터록·IR `<128px` 폴백 안내) — `feat/viewport-d4-grid-queue` (`367d2a5`, 118건 테스트 통과)
- [x] [Phase 2/4] 프리뷰 해상도 선택(`150/300/600 DPI`) + `2400px` 표시 프록시 캐싱, D4 8방향 회전/플립(`↺ 90°`/`↻ 90°`/`⇄ 좌우`/`⇅ 상하`, `view_transform.py`), 프레임 번호 유지 및 선택적 `[번호 정렬]`(빈 영역 우클릭/목록 버튼), 소스별 `view_rot/{opt}` 마이그레이션 — `feat/viewport-d4-grid-queue` (`036f0ce`, 123건 테스트 통과)
- [x] [Phase 3/4] 필름 타입 + 가로×세로(열×행) 커스텀 격자 일괄 생성(`custom_grid.py`, `custom_grid_dialog.py`), D4 보기 방향 연동 중앙 배치·초과 시 자동 맞춤/제외, `QSettings` 기억 및 PyInstaller `--hidden-import` 동기화 — `feat/viewport-d4-grid-queue` (`5a84416`, 127건 테스트 통과)
- [x] [Phase 4/4] `스캔 즉시 저장` vs `Tab 2 현상 후 저장` 2-way 토글 및 디스크 백킹 큐(`disk_queue.py`), `ExportWorker` 백그라운드 스테이징/스트리밍 Export(`_wait_export_and_settle` 직렬화 유지), `DevelopPreviewWorker` `cache_key`/`is_proxy`, Tab 2 `[현재 설정 전체 적용]`·`[대기열 비우기]`, 미저장 확인/여유 공간 경고/종료·스테일 클린업 — `feat/viewport-d4-grid-queue` (130건 테스트 통과)
- [x] Windows/macOS 기본 저장 경로 통일(`~/Pictures/ScanStudioForEpson`) 및 쓰기 불가 레거시 경로(`/scans`, `.app` 내부, `AppTranslocation`, `Program Files`, `System32` 등) 자동 보정·열기 오류 가드, Tab 1 초기 스플리터 비율 상향(`360 : 750 : 330`, 창 `1440×880`, 최소 폭 `180/200px`, `QSettings` 기억·Zen 모드 보호), `저장 경로` 입력칸 전체 폭 2줄 배치·툴팁 동기화, Tab 1 캔버스 더블클릭 → Tab 2 자동 이동 제거 — `fix/default-save-dir-and-layout` (136건 테스트 통과)
- [x] 전역 `QApplication` `eventFilter` 기반 단축키 전면 복구(`Tab` Zen 토글, `Space` 홀드 `BEFORE`/포커스 해제 안전 복구, `J` 클리핑, `Esc` 수평 보정 취소, `Delete`/`1~9`·`Shift+1~9` 읽기 전용 위젯 허용) 및 상단 `?` 버튼·`shortcuts_dialog.py` 단축키/팁 다이얼로그 추가, PyInstaller `--hidden-import` 동기화 — `fix/default-save-dir-and-layout` (140건 테스트 통과)
- [x] `v0.6.0` 릴리즈 메타데이터·문서·CI 동기화(`epson_studio/__init__.py`, `ChangeLog.txt`, `README.md`, `release.yml`, `release-macos-intel.yml` `studio_widgets` 포함) — `fix/default-save-dir-and-layout`
- [x] 단일 배포본 한/영 실시간 토글(`KR | EN`) i18n 구현 (`i18n.py`, `locales/ko.py`, `locales/en.py`, OS 언어 자동 감지 + `ui/language` 저장, 전체 UI/다이얼로그/워커/스캐너/에러 로그 번역 및 `retranslate_ui()`, PyInstaller `--hidden-import` 동기화, `README_EN.md`·`README.md` 언어 전환·한/영 릴리즈 노트·배포 문서 동봉 동기화, `tests/test_i18n.py`) — `feat/i18n-ko-en`
- [x] 릴리즈 워크플로우 3분할 (`release-windows.yml`, `release-macos-arm64.yml`, `release-macos-intel.yml` 독립 빌드·게시, 공용 `.github/release_notes_template.md`, 경합 안전 `scripts/publish_github_release.py`, 구형 `release.yml` 제거, `AGENTS.md`/`epson-release-cut` 동기화, `tests/test_publish_release.py`) — `feat/i18n-ko-en`
- [x] `v0.7.0` 릴리즈 메타데이터·ChangeLog·한/영 README·3분할 워크플로우 기본 태그 동기화 (`release/v0.7.0`)
