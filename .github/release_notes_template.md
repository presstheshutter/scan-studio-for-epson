## Scan Studio for Epson v__VER__ (Windows x64 / macOS arm64 / x86_64)

Standalone Windows 64-bit and macOS builds that run without installing Python.
Built-in **`KR | EN` live UI toggle** (auto-detects OS language on first launch; manual choice saved in `QSettings`).

> Platform binaries are built and attached independently by `release-windows.yml`, `release-macos-arm64.yml`, and `release-macos-intel.yml`. If a platform asset is missing briefly right after a tag push, it is still finishing its CI build.

### Download Guide
- **Windows Portable ZIP (Recommended):** `ScanStudioForEpson_v__VER___win64_portable.zip` — extract and run `ScanStudioForEpson_v__VER__.exe` inside the folder (instant launch, fewer false-positive antivirus warnings)
- **Windows Single Executable:** `ScanStudioForEpson_v__VER__.exe` — single `--onefile` binary (first launch extracts to temp folder in a few seconds)
- **macOS Apple Silicon (M1–M4):** `ScanStudioForEpson_v__VER___macos_arm64.zip` — extract and run `ScanStudioForEpson.app`
- **macOS Intel (x86_64, macOS 13+):** `ScanStudioForEpson_v__VER___macos_x86_64.zip` — extract and run `ScanStudioForEpson.app` (macOS 12 and older: run from source)

### Supported Scanners & Optical Paths
- **Epson Perfection V700 / V750 / V800 / V850** (`GT-X900 / GT-X970 / GT-X980`, Windows `usbscan.sys` / macOS `libusb`)
- **Optical Paths:** TPU1 Film Holder (`6400 DPI` · Focus `3.0 mm` · Hardware IR) / TPU2 8×10 Glass (`4800 DPI`) / Flatbed Reflective (`4800 DPI`)
- **Holder Presets:** `35mm ×12` · `120 6×4.5` · `120 6×6` · `120 6×7` · `120 6×9` · `120 6×10` · `4×5 ×2` · `Slide ×12` (plus Custom Grid generator)

### Changes & Documentation
- Full changelog: [ChangeLog.txt](https://github.com/presstheshutter/scan-studio-for-epson/blob/v__VER__/ChangeLog.txt)
- Documentation: [README_EN.md](https://github.com/presstheshutter/scan-studio-for-epson/blob/v__VER__/README_EN.md) | [README.md](https://github.com/presstheshutter/scan-studio-for-epson/blob/v__VER__/README.md)

### Setup & Troubleshooting
- **Windows:** If SmartScreen appears, click **More info → Run anyway**. If antivirus software flags the single EXE, use the **Portable ZIP** or add an exclusion.
- **macOS Gatekeeper:** Move the app to `/Applications` and run `xattr -cr /Applications/ScanStudioForEpson.app` in Terminal on first launch. Quit Image Capture, Preview, Epson Scan, and Epson Scanner Monitor before scanning.
- **USB & Power Tips:** Plug directly into a rear motherboard port with a short shielded USB-B cable. On Windows, disable **USB selective suspend** and uncheck power saving on USB Root Hubs in Device Manager.
- **Logs:** On error, diagnostic logs are written to `logs\startup_diag.log` and `logs\scan_debug.log` next to the executable.

### Support & License (AS-IS)
- Free open-source software under **`GPL-3.0-or-later`**. Test it on your scanner first — voluntary tips are welcome on [Ko-fi (ko-fi.com/presstheshutter)](https://ko-fi.com/presstheshutter).
- Independent project maintained in spare time (AS-IS, no affiliation with or endorsement by any scanner manufacturer). Please report bugs with logs on [GitHub Issues](https://github.com/presstheshutter/scan-studio-for-epson/issues).

---

## 한국어 안내 (Korean)

Python 설치 없이 바로 실행할 수 있는 Windows 64-bit 및 macOS 배포본입니다.
단일 배포본 내 **`KR | EN` 실시간 언어 토글**을 지원합니다 (최초 실행 시 OS 언어 자동 감지, 수동 변경 시 `QSettings` 자동 저장).

> Windows, macOS arm64, macOS Intel 배포본은 각각 독립 워크플로우(`release-windows.yml`, `release-macos-arm64.yml`, `release-macos-intel.yml`)로 빌드되어 완성되는 순서대로 이 릴리즈에 자동 첨부됩니다.

### 다운로드 선택 가이드
- **Windows 포터블 ZIP (권장):** `ScanStudioForEpson_v__VER___win64_portable.zip` — 압축 해제 후 폴더 내 `ScanStudioForEpson_v__VER__.exe` 실행 (즉시 실행 · 백신 오탐 최소화)
- **Windows 단일 실행 파일:** `ScanStudioForEpson_v__VER__.exe` — 파일 1개로 실행 (`--onefile`, 첫 실행 시 임시 폴더 압축 해제로 수 초 소요)
- **macOS Apple Silicon (M1~M4):** `ScanStudioForEpson_v__VER___macos_arm64.zip` — 압축 해제 후 `ScanStudioForEpson.app` 실행
- **macOS Intel (x86_64, macOS 13+):** `ScanStudioForEpson_v__VER___macos_x86_64.zip` — 압축 해제 후 `ScanStudioForEpson.app` 실행 (구형 macOS 12 이하는 소스 직접 실행 권장)

### 지원 스캐너 & 광학 경로
- **Epson Perfection V700 / V750 / V800 / V850** (`GT-X900 / GT-X970 / GT-X980`, Windows `usbscan.sys` / macOS `libusb`)
- **광학 경로:** TPU1 필름 홀더 (`6400 DPI` · 초점 `3.0mm` · 하드웨어 IR) / TPU2 8×10 글래스 (`4800 DPI`) / 평판 반사 원고 (`4800 DPI`)
- **홀더 프리셋:** `35mm 12컷` · `120 6×4.5` · `120 6×6` · `120 6×7` · `120 6×9` · `120 6×10` · `4×5 2매` · `슬라이드 12컷` (+ 커스텀 격자 생성)

### 주요 변경 내역
- 상세 변경사항은 [ChangeLog.txt](https://github.com/presstheshutter/scan-studio-for-epson/blob/v__VER__/ChangeLog.txt)를 참고해 주세요.

### 실행 및 문제 진단 안내
- **Windows:** SmartScreen 경고가 표시되는 경우 **추가 정보 → 실행**을 클릭해 주세요. 일부 백신 오탐 시 **포터블 ZIP**을 사용하거나 허용 목록에 추가해 주세요.
- **macOS Gatekeeper:** 공증 전 오픈소스 앱이므로 처음 실행 시 앱을 `/Applications`로 옮긴 뒤 터미널에서 `xattr -cr /Applications/ScanStudioForEpson.app`을 실행해 주세요.
- **USB 연결·절전 권장:** USB 허브/전면 포트 대신 메인보드 후면 직결 및 짧은 차폐 USB-B 케이블을 사용하고, Windows의 경우 'USB 선택적 절전 모드'와 장치 관리자 USB 루트 허브 전원 절약을 해제해 주세요. (자세한 내용은 `README.md` 참고)
- 실행 중 오류가 발생하면 실행 파일과 같은 폴더의 `logs\startup_diag.log` 및 `logs\scan_debug.log`가 자동 생성됩니다.

### 라이선스 및 고지
- GNU General Public License v3.0 or later (`GPL-3.0-or-later`)
- 독립 오픈소스 프로젝트이며 어떠한 스캐너 제조사와도 제휴·보증 관계가 없습니다. 무료 테스트 후 도움이 되셨다면 [Ko-fi](https://ko-fi.com/presstheshutter) 자발적 후원으로 응원해 주실 수 있습니다.
