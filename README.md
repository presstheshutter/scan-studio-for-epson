**한국어** | [English](README_EN.md)

# Scan Studio for Epson

Epson Perfection V700 / V750 / V800 / V850 (`GT-X900 / GT-X970 / GT-X980`) 평판 TPU 필름 스캐너용 오픈소스 16-bit 선형 스캔·현상 프로그램입니다.

## 주요 기능
- **ESC/I-2 16-bit RGB + 하드웨어 IR 캡처** (Windows `usbscan.sys` / macOS `libusb`)
  - `FS S` + `ESC #` 핸드셰이크를 통한 V700/GT-X900 하드웨어 IR 잠금 해제 및 `1200 DPI` 고속 IR 취득 지원
  - `256 KiB` 안전 블록 버퍼 상한, Windows `usbscan.sys` 512B 정렬 읽기·512B 패킷 순서 역전 자동 복원, Windows 스캔 중 절전 방지(`SetThreadExecutionState`), 세로 스트립 원샷·2단계 배치 IR 스캔, 비파괴 핸들 재오픈 우선 세션 복구(`CAN` / `ESC @` / `reopen` / `reset_pipe`), macOS `libusb` 정렬 읽기·활성 구성 보호(`set_configuration` 생략)·`errno` 복구 및 `logs/scan_debug.log` 진단
- **듀얼 렌즈 광학 경로 & 2D 평판 프리뷰**: High-Res 6400 DPI(TPU1 3.0mm) / Wide-Area 4800 DPI(TPU2 8×10 / Flatbed) 전환, 홀더 프리셋(`35mm 12컷`, `120 6×4.5`, `120 6×6`, `120 6×7`, `120 6×9`, `120 6×10`, `4×5 2매`, `슬라이드 12컷`), **커스텀 격자 생성**, `150/300/600 DPI` 프리뷰 선택, D4 8방향 회전·반전(`⇄ 좌우` ANR 글래스 통합), 앵커 줌·프레임 자유 회전·다중 선택·경계 자동 맞춤(`미스캔만` 일괄 체크)
- **고정 초점 우회 포커스 캘리브레이션 도우미**: 홀더 높이를 바꿔가며 중앙 100% 크롭의 라플라시안 분산 선예도 점수와 그래프 비교, **단계별 튜토리얼 모드**(진입 팝업·다시 보지 않기·고유 높이 3~5회 측정 가이드·`↑`/`↓` 키보드 크롭 비교·`TPU1` 전용 가드) 지원
- **뉴트럴 그레이 플랫 UI & 비파괴 필름 현상**: 흑백 네거티브 16-bit 1채널(Grayscale) 스캔, E-6 포지티브 암부 블랙 플로어 정렬·전용 톤 커브(`gamma 1.14` + 부드러운 shadow toe), C-41 홀더 컬러·노출 잠금, **IR v4** 전방향 먼지·스크래치 복원, Tab 2 제로스크롤 프로 랩(`AFTER|BEFORE|NEG|IR MASK`, `SPLIT`, `Space`/`J`, 실시간 RGB/L HUD, `Tab` Zen 모드), **`Tab 2 현상 후 저장` 디스크 백킹 큐**, Windows/macOS 공통 기본 저장 경로(`~/Pictures/ScanStudioForEpson`) 및 상단 `?` 단축키·팁 다이얼로그
- **실시간 한/영 UI 전환 (`KR | EN`)**: 단일 배포본 안에서 재시작 없이 한국어·영어를 즉시 전환(상단 우측 `KR | EN` 토글, 최초 실행 시 OS 언어 자동 감지·이후 `QSettings` 기억, UI·다이얼로그·상태바·에러 및 사용자 로그 통합 지원)

## 다운로드 (v0.6.0)
- **Windows 포터블 ZIP (권장):** `ScanStudioForEpson_v0.6.0_win64_portable.zip` — 압축 해제 후 폴더 내 `ScanStudioForEpson_v0.6.0.exe` 실행 (즉시 실행 · 백신 오탐 최소화)
- **Windows 단일 실행 파일:** `ScanStudioForEpson_v0.6.0.exe` — 파일 속성 제품 버전 `0.6.0.0`
- **macOS Apple Silicon (M1~M4):** `ScanStudioForEpson_v0.6.0_macos_arm64.zip` — 압축 해제 후 `ScanStudioForEpson.app` 실행
- **macOS Intel (x86_64, macOS 13+):** `ScanStudioForEpson_v0.6.0_macos_x86_64.zip` — 압축 해제 후 `ScanStudioForEpson.app` 실행

> 참고: Windows, macOS Apple Silicon, macOS Intel 빌드는 각각 독립 워크플로우로 빌드되어 완료되는 순서대로 동일 릴리즈에 첨부됩니다.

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

## USB 연결·케이블 및 절전 모드 주의사항
대용량 고해상도(2400~3200 DPI+) 필름 스캔은 USB 2.0 벌크 전송을 장시간 연속으로 사용하므로, 통신 끊김(`WinError=121/995`, macOS `[Errno 60]`)을 예방하기 위해 아래 사항을 권장합니다.

### USB 케이블 및 포트 연결 (공통)
- **메인보드 후면 직결:** USB 허브, 도킹 스테이션, PC 케이스 전면 포트 대신 **PC 본체 메인보드 후면 USB 포트(가능하면 USB 2.0 포트)**에 직접 연결해 주세요.
- **짧은 차폐 케이블 사용:** 2m를 초과하는 긴 케이블, 노후 케이블, 연장 케이블은 신호 감쇠로 중도 끊김을 유발할 수 있습니다. **페라이트 코어가 부착된 짧은(1.0~1.8m) 차폐 USB-B 케이블**을 권장합니다.

### Windows 전원 및 USB 절전 모드 설정
- 본 앱은 프리뷰·본스캔 중 Windows 시스템 절전 진입을 자동으로 차단(`SetThreadExecutionState`)하지만, **OS의 USB 포트 전원 절약 정책은 별도로 동작**합니다. 아래 두 설정을 함께 해제해 주세요.
  1. **제어판 → 전원 옵션 → 설정 변경 → 고급 전원 관리 설정 변경** → **USB 설정 → USB 선택적 절전 모드 설정: `사용 안 함`**
  2. **장치 관리자 → 범용 직렬 버스 컨트롤러** → **USB 루트 허브 / xHCI 호스트 컨트롤러** 우클릭 → **속성 → 전원 관리 탭** → **`전원을 절약하기 위해 컴퓨터가 이 장치를 끌 수 있음` 체크 해제**

### macOS 연결 및 백그라운드 앱 주의사항
- 공증 전 오픈소스 앱이므로 처음 실행 시 앱을 `/Applications`로 이동한 뒤 터미널에서 `xattr -cr /Applications/ScanStudioForEpson.app`을 실행해 주세요.
- macOS 12(Monterey) 이하 구형 Intel Mac에서는 배포 번들이 호환되지 않을 수 있으므로, 터미널에서 `brew install libusb && pip3 install -r requirements.txt && python3 main.py`로 소스 직접 실행을 권장합니다.
- **이미지 캡처(Image Capture), 미리보기(Preview), Epson Scan, Epson Scanner Monitor** 등 다른 스캐너 앱이 실행 중이면 USB 인터페이스 점유 오류(`EBUSY`/`EACCES`)가 발생할 수 있으므로 완전히 종료한 뒤 실행해 주세요.
- 장시간 배치 스캔 중 디스플레이 꺼짐과 함께 자동 잠자기 진입이 동작하지 않도록 **시스템 설정 → 에너지 / 배터리** 옵션을 확인해 주세요.

### 통신 복구 불가 시 대응
- 스캐너 펌웨어가 응답하지 않는 경우 **스캐너 전원을 완전히 껐다 켠 뒤 `연결 / 진단`**을 다시 눌러주세요.
- 동일 증상이 반복되면 실행 폴더의 `logs/scan_debug.log`(Windows)를 함께 첨부해 제보해 주세요.

## 변경 이력
- 상세 변경 내역은 [ChangeLog.txt](ChangeLog.txt)를 참고하세요.

## 후원 및 유지보수 안내 (Support & Maintenance Policy)
- **무료 테스트 후 자발적 후원:**
  - [GitHub Releases](https://github.com/presstheshutter/scan-studio-for-epson/releases/latest)에서 배포되는 모든 빌드와 소스코드는 `GPL-3.0-or-later` 라이선스 하에 **완전 무료**로 제공됩니다.
  - 먼저 본인의 스캐너와 OS 환경에서 정상 동작을 충분히 확인해 보세요. 작업에 큰 도움이 되었다면 [Ko-fi (`ko-fi.com/presstheshutter`)](https://ko-fi.com/presstheshutter)를 통해 필름 한 롤 정도의 자발적 후원으로 응원해 주실 수 있습니다.
- **무보증(AS-IS) · 여가 시간 유지보수 원칙:**
  - 본 프로젝트는 본업이 있는 1인 개발자가 여가 시간에 유지보수하는 취미 오픈소스 프로젝트이며, 법적 보증(Warranty), 기능 추가 일정(ETA) 약속, 1:1 유선/이메일 기술 지원(SLA)은 제공하지 않습니다.
  - 버그 제보는 개인 메시지/이메일 대신 **스캐너 모델**, **OS**, `logs/startup_diag.log` 또는 `logs/scan_debug.log`를 포함하여 [GitHub Issues](https://github.com/presstheshutter/scan-studio-for-epson/issues)에 남겨 주세요.

## 라이선스 및 면책 고지
- 본 소프트웨어는 **GPL-3.0-or-later** 라이선스로 배포되는 독립 오픈소스 프로젝트입니다.
- **Epson** 등 제조사 상표명은 하드웨어 호환성 식별 목적으로만 사용되며, 본 프로젝트는 해당 제조사와 제휴·보증 관계가 없습니다.
