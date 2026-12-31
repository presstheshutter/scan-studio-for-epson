# Scan Studio for Epson 개발 지침

1. **모듈화 원칙 (AI 유지보수 최적화)**
   - GUI 파일(`epson_studio/gui/*.py`)은 역할별로 분리해 각 파일이 ~500줄을 넘지 않도록 유지한다.
   - 핵심 영상 처리(`epson_studio/processing.py`), 프로토콜(`epson_studio/esci2.py`), 포커스 계산(`epson_studio/focus.py`)은 GUI와 분리한다.
2. **테스트 및 의존성**
   - 단위·GUI 테스트는 Python 표준 `unittest`를 사용한다 (`python -m unittest discover -s tests -v`).
   - `matplotlib` 등 대용량 패키지는 추가하지 않으며 그래프는 `QPainter`로 직접 렌더링한다.
   - 모든 소스 파일 상단에 `# SPDX-License-Identifier: GPL-3.0-or-later` 헤더를 유지한다.
3. **Git 규칙**
   - 기능/수정 작업은 별도 브랜치에서 진행하고, 사용자 승인 없이 `git push`를 실행하지 않는다.
4. **하드웨어 제어·USB 타이밍 원칙**
   - 프로토콜·타이밍·복구 로직 수정 전에는 반드시 docs/ESCI2_SIGNAL_SPEC.md를 먼저 확인하고, 변경 시 함께 업데이트할 것
   - 램프 예열·캘리브레이션 등 상태 전환이 끝난 직후에는 짧은 안정화 대기(`0.3~0.5s`)를 둔 뒤 다음 명령(`FS W` 등)을 전송하고, 상태 폴링(`FS F`)은 `1.0~1.5s` 이상 간격을 유지한다.
   - 단순 `NAK`나 일시 지연에는 `IOCTL_RESET_PIPE`(`reset_pipe`)를 즉시 호출하지 않고 비파괴 `CAN(0x18)` + 대기 재시도를 우선한다(`reset_pipe`는 USB 토글 불일치를 유발할 수 있으므로 최후 수단으로만 사용한다).
   - 장시간 벌크 전송(`FS G`) 중에는 불필요한 상태 조회를 섞지 않고 블록 경계 단위로만 제어 명령을 주고받는다.
5. **릴리즈·CI 빌드 원칙**
   - Windows x64(메인: Portable ZIP + 단일 EXE + `.sha256`), macOS arm64(`.zip` + `.sha256`), macOS Intel(`x86_64`, `.zip` + `.sha256`) 3개 플랫폼을 각각 독립 워크플로우(`.github/workflows/release-windows.yml`, `.github/workflows/release-macos-arm64.yml`, `.github/workflows/release-macos-intel.yml`)로 분리해 서로 대기/차단 없이 완료되는 순서대로 동일 릴리즈에 게시한다.
   - 공용 한/영 릴리즈 노트는 `.github/release_notes_template.md` 단일 파일로 관리하고, 각 워크플로우는 `scripts/publish_github_release.py`로 경합 안전(create ↔ upload `--clobber` 재시도) 릴리즈 게시를 수행한다.
   - `build-macos-arm64` 러너는 구형 고정 라벨(`macos-14` 종료, `macos-15` 구형 풀 용량 부족·15분 큐 취소 빈발)을 쓰지 않고 최신 Apple Silicon(`arm64`) 기본 풀인 `runs-on: macos-latest`를 사용하며, Intel Mac은 `runs-on: macos-15-intel`을 사용한다.
   - `requirements.txt`의 `PyQt5==5.15.11` 고정을 임의로 해제하지 않는다(`5.15.12`는 Windows access violation 및 macOS `offscreen` 플러그인 초기화 실패 회귀 발생; 버전 상향 시 Windows·macOS CI 테스트 통과를 먼저 확인한다).
   - CI 단위/GUI 테스트는 `python -X faulthandler -m unittest discover -s tests -v`(Windows는 `QT_ASSUME_STDERR_HAS_CONSOLE=1` 포함)로 실행하며, 러너 용량 부족으로 특정 플랫폼 워크플로우만 취소된 경우 해당 워크플로우만 `gh run rerun <run_id> --failed`로 재시도한다.
