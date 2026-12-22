# Scan Studio for Epson

Epson Perfection V700 / V750 / V800 / V850 (`GT-X900 / GT-X970 / GT-X980`) 평판 TPU 필름 스캐너용 오픈소스 16-bit 선형 스캔·현상 프로그램입니다.

## 주요 기능
- **ESC/I-2 16-bit RGB + 하드웨어 IR 캡처** (Windows `usbscan.sys` / macOS `libusb`)
  - `FS S` + `ESC #` 핸드셰이크를 통한 V700/GT-X900 하드웨어 IR 잠금 해제 및 `1200 DPI` 고속 IR 취득 지원
  - 세로 스트립 원샷·2단계 배치 IR 스캔, 비파괴 핸들 재오픈 우선 세션 복구(`CAN` / `ESC @` / `reopen` / `reset_pipe`), `macOS libusb` 정렬 읽기·`errno` 복구 및 `logs/scan_debug.log` 진단
- **듀얼 렌즈 광학 경로 & 2D 평판 프리뷰**: High-Res 6400 DPI(TPU1 3.0mm) / Wide-Area 4800 DPI(TPU2 8×10 / Flatbed) 전환, 홀더 프리셋(`35mm 12컷`, `120 6×4.5`, `120 6×6`, `120 6×7`, `120 6×9`, `120 6×10`, `4×5 2매`, `슬라이드 12컷`), 프레임 자유 회전·다중 선택, 프레임 경계 자동 맞춤, 프리뷰 확대·축소·패닝
- **고정 초점 우회 포커스 캘리브레이션 도우미**: 홀더 높이를 바꿔가며 중앙 100% 크롭의 라플라시안 분산 선예도 점수와 그래프 비교
- **비파괴 필름 현상 & V700 보정 IR 먼지 제거**: 노리츠 CMYD 패드, 미세 회전 보정, 실시간 IR 먼지 마스크 프리뷰, 시작 번호 순번 카운터, JPEG 화질(1~100%), 16-bit Linear Raw 및 Raw RGB+IR 덤프 출력

## 실행 방법
```bash
pip install -r requirements.txt
python main.py
```
Windows에서는 [run_epson_studio.bat](run_epson_studio.bat)로 바로 실행할 수 있습니다.

### 실기기 USB 프로브 (Epson V700/V850 연결 확인)
```bash
python scripts/probe_epson_v700.py
```

### 테스트 실행
```bash
python -m unittest discover -s tests -v
```

## 변경 이력
- 상세 변경 내역은 [ChangeLog.txt](ChangeLog.txt)를 참고하세요.

## 라이선스 및 면책 고지
- 본 소프트웨어는 **GPL-3.0-or-later** 라이선스로 배포되는 독립 오픈소스 프로젝트입니다.
- **Epson** 등 제조사 상표명은 하드웨어 호환성 식별 목적으로만 사용되며, 본 프로젝트는 해당 제조사와 제휴·보증 관계가 없습니다.
