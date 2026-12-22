# Scan Studio for Epson — 팀 공용 에이전트 스킬

이 디렉터리(`.agents/skills/`)는 `Scan Studio for Epson` 프로젝트의 릴리즈·문서 동기화 등 반복 워크플로우를 위한 프로젝트 스킬 모음입니다.

> **Rules(`AGENTS.md`)와 Skills(`.agents/skills/`)의 역할 분리**
> - **Rules (`AGENTS.md`)**: 항상 적용되는 불변 가드레일 (GUI 파일 ~500줄 이하 모듈화, `unittest` 사용, `matplotlib` 미사용, `GPL-3.0-or-later` 헤더, 브랜치 작업·승인 없는 `git push` 금지).
> - **Skills (`.agents/skills/`)**: 특정 작업 시점에만 온디맨드로 로드되는 실행 절차·체크리스트입니다.

## 스킬 목록

| 스킬명 | 경로 | 활성화 시점 (Trigger) | 주요 내용 |
| :--- | :--- | :--- | :--- |
| `epson-release-cut` | [epson-release-cut/SKILL.md](./epson-release-cut/SKILL.md) | `vX.Y.Z` 신규 릴리즈 준비·버전·문서 동기화 시 | `release/` 브랜치 분기, `epson_studio/__init__.py`·`ChangeLog.txt`·`README.md`·매뉴얼·CI·이슈 템플릿 동기화, 줄바꿈·`AGENTS.md`·`unittest` 검증 및 태그 릴리즈 절차 |
