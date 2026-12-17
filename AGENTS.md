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
