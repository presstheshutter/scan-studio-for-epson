---
name: epson-release-cut
description: >-
  Use this skill when preparing a new vX.Y.Z release of Scan Studio for Epson,
  including bumping version numbers, synchronizing ChangeLog/README/manual/CI/issue
  templates, running packaging and regression checks, and cutting a release PR or tag.
---

# Release Cut (버전 릴리즈 및 문서·워크플로우 동기화)

`Scan Studio for Epson`의 신규 버전(`vX.Y.Z`) 릴리즈를 준비할 때 누락 없이 버전, 한/영 문서, 오프라인 매뉴얼, GitHub Actions, 이슈 템플릿을 일괄 동기화하고 검증하는 절차입니다.

## 1. 브랜치 및 사전 확인

1. `git branch --show-current`로 현재 브랜치를 확인한다. (`main` 직접 커밋 및 승인 없는 `git push` 금지)
2. `git fetch origin main` 후 `release/vX.Y.Z` 브랜치를 생성·전환한다.
3. `git log -1` 및 최근 머지된 PR 목록을 확인해 이번 릴리즈에 포함될 변경사항 범위를 확정한다.

## 2. 버전·문서 일괄 동기화 체크리스트

아래 파일을 모두 점검하고 `X.Y.Z` 및 신규 지원 기종·기능을 일치시킨다. (아직 생성되지 않은 선택적 배포 파일은 해당 파일 도입 시점부터 동기화한다.)

- [ ] `epson_studio/__init__.py`
  - `__version__ = "X.Y.Z"` 갱신
  - 모듈 docstring의 지원 기종 목록 확인 (`Epson Perfection V700 / V750 / V800 / V850`, `GT-X900 / GT-X970 / GT-X980`)
- [ ] `ChangeLog.txt`
  - `[Unreleased]`(또는 최상단)에 `## [vX.Y.Z] - YYYY-MM-DD` 섹션 확정
  - 변경 항목별 수정 모듈 경로, 핵심 동작, 최종 회귀 테스트 총 건수를 명시
- [ ] `README.md` (및 `README_EN.md` 도입 시)
  - 다운로드 파일명 버전 갱신(릴리즈 아티팩트 도입 시):
    - `ScanStudioForEpson_vX.Y.Z_win64_portable.zip`
    - `ScanStudioForEpson_vX.Y.Z.exe`
    - `ScanStudioForEpson_vX.Y.Z_macos_arm64.zip`
  - Windows 실행 파일 속성 제품 버전 표기(`X.Y.Z.0`) 갱신
  - 신규 기능·지원 기종·홀더 프리셋·IR/포커스 캘리브레이션·알려진 제한사항을 최신 상태로 반영
- [ ] `USER_MANUAL.html` (도입 시)
  - `<title>`, 헤더/브랜드 서브타이틀, 본문, 하단 푸터, 인터랙티브 JS 설명 내 `vX.Y.Z` 일괄 갱신
  - 신규 UI 옵션·단축키·홀더 프리셋·광학 경로(`TPU1`/`TPU2`/`Flatbed`) 안내를 매뉴얼 본문/위젯에 반영
- [ ] `.github/workflows/release-windows.yml`, `.github/workflows/release-macos-arm64.yml`, `.github/workflows/release-macos-intel.yml` + `.github/release_notes_template.md` + `scripts/publish_github_release.py`
  - 3개 플랫폼 독립 빌드·게시 구조 유지 (`windows-latest`, `macos-latest`, `macos-15-intel` — 구형 `macos-15` 고정 금지)
  - 각 워크플로우의 `workflow_dispatch` `release_tag` 기본값 `vX.Y.Z` 동기화, `-X faulthandler` 및 Windows `QT_ASSUME_STDERR_HAS_CONSOLE: "1"` 유지
  - `.github/release_notes_template.md`의 한/영 릴리즈 노트 본문(지원 기종 및 홀더·광학 경로 목록)이 최신 상태인지 확인
  - 태그명(`vX.Y.Z`)과 `epson_studio.__version__`(`X.Y.Z`) 일치 검증 스텝 및 `scripts/publish_github_release.py` 연동 확인
- [ ] `requirements.txt`
  - `PyQt5==5.15.11` 등 Windows·macOS CI에서 검증된 Qt 버전 고정이 유지되는지 확인 (`5.15.12` 회귀 주의; 상향 시 양 OS CI 테스트 선검증 필수)
- [ ] `.github/ISSUE_TEMPLATE/bug_report.yml` (도입 시)
  - `scanner_model` 드롭다운에 지원 기종(`V700`, `V750`, `V800`, `V850`, `GT-X900`, `GT-X970`, `GT-X980`)이 포함되어 있는지 확인
- [ ] `build_version_info.py` (도입 시)
  - `FileDescription`, `ProductName`, `LegalCopyright` 메타데이터가 최신 상태인지 확인

## 3. 빌드·줄바꿈·회귀 검증

1. 이전 버전 문자열(`v0.1.x` 등)이 문서나 매뉴얼에 남아 있지 않은지 검색으로 확인한다.
2. `build_version_info.py`가 있는 경우 Windows PE 버전 정보 생성 스크립트 동작을 확인한다:
   ```powershell
   python build_version_info.py --output build/version_info.txt
   ```
3. `AGENTS.md` 규칙 준수 여부를 확인한다:
   - `epson_studio/gui/*.py` 각 파일 `~500줄` 이하 유지 여부
   - 모든 `.py` 소스 파일 상단 `# SPDX-License-Identifier: GPL-3.0-or-later` 헤더 유지 여부
4. `.bat` 파일은 CRLF, `.sh` 파일은 LF 줄바꿈을 유지하는지 확인하고 `git diff --check`로 공백/충돌 마커를 점검한다.
5. 전체 단위·GUI 회귀 테스트를 실행한다:
   ```powershell
   python -m unittest discover -s tests -v
   ```

## 4. PR 머지 및 태그 릴리즈

1. `release/vX.Y.Z` 브랜치에 변경사항을 커밋한다.
2. 사용자 승인 후 `origin/main`을 재동기화하고 푸시하여 PR을 머지한다.
3. `main`에 머지된 커밋에 대해 사용자 승인 후 `vX.Y.Z` 태그를 생성·푸시한다.
4. GitHub Actions 3개 플랫폼 워크플로우(`release-windows.yml`, `release-macos-arm64.yml`, `release-macos-intel.yml`)가 각각의 릴리즈 산출물(Windows Portable ZIP + 단일 EXE, macOS arm64 `.zip`, macOS Intel `.zip`, 각 `.sha256`)을 정상 업로드했는지 확인한다.
   - 호스티드 러너 용량 부족(15분 큐 대기 타임아웃) 등으로 특정 플랫폼 워크플로우만 취소된 경우, 다른 플랫폼 산출물을 건드리지 않고 실패한 워크플로우만 `gh run rerun <run_id> --failed`로 재시도한다.
