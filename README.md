# Scan Studio for Epson

Epson Perfection V700 / V750 / V800 / V850 평판 TPU 필름 스캐너용 오픈소스 16-bit 선형 스캔·현상 프로그램입니다.

## 주요 기능
- **ESC/I-2 16-bit 선형 Raw(감마 1.0) RGB + IR 캡처** (Windows `usbscan.sys` / macOS `libusb`)
- **2D 평판 TPU 프리뷰 & 홀더 프리셋** (`35mm 12컷`, `120 6×6`, `120 6×7`, `4×5 2매`, `슬라이드 12컷`, 자유 드래그)
- **고정 초점 우회 포커스 캘리브레이션 도우미**: 홀더 높이를 바꿔가며 중앙 100% 크롭의 라플라시안 분산 선예도 점수와 그래프 비교
- **비파괴 필름 현상 & IR v3 먼지·스크래치 복원**: C-41 네거티브 오렌지 마스크 반전, B&W, 포지티브, 16-bit Linear Raw TIFF 출력

## 실행 방법
```bash
pip install -r requirements.txt
python main.py
```

### 실기기 USB 프로브 (Epson V700/V850 연결 확인)
```bash
python scripts/probe_epson_v700.py
```

### 테스트 실행
```bash
python -m unittest discover -s tests -v
```

## 라이선스 및 면책 고지
- 본 소프트웨어는 **GPL-3.0-or-later** 라이선스로 배포되는 독립 오픈소스 프로젝트입니다.
- **Epson** 등 제조사 상표명은 하드웨어 호환성 식별 목적으로만 사용되며, 본 프로젝트는 해당 제조사와 제휴·보증 관계가 없습니다.
