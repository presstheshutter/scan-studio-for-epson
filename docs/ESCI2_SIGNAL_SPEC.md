# Epson V700 / GT-X900 ESC/I-2 신호·타임아웃·재시도 규격서

> 기준 소스 코드: `epson_studio/esci2.py`, `epson_studio/scanner.py`, `epson_studio/transport.py`, `epson_studio/gui/workers.py`  
> 대상 기종: Epson Perfection V700 / V750 (`GT-X900` / `GT-X970`, PID `0x012C`), V800 / V850 (`GT-X980`, PID `0x0151`), USB VID `0x04B8`

---

## 0. 기본 전송 계층 및 주요 상수 요약

### 전송 백엔드
| 플랫폼 / 클래스 | 기본 Read / Write / Event 타임아웃 | 제어 방식 |
| :--- | :--- | :--- |
| Windows `usbscan.sys` (`EpsonUsbScanTransport`) | `120 s` / `15 s` / `5 s` | `CreateFileW(\\.\usbscan0..15)`, `ReadFile` (`wMaxPacketSize` 512B 배수 정렬 + `_rx_buf` 버퍼링) / `WriteFile`, `IOCTL_SET_TIMEOUT`, `IOCTL_CANCEL_IO`, `IOCTL_RESET_PIPE`, `IOCTL_GET_DEVICE_DESCRIPTOR`, `IOCTL_GET_PIPE_CONFIGURATION` |
| macOS / Linux `libusb` (`EpsonLibUsbTransport`) | `120 s` / `15 s` / (미사용) | Bulk IN/OUT (`wMaxPacketSize` 정렬 `_rx_buf`, `clear_halt`, `dev.reset()`, POSIX `errno` `60/110/84/75/32/19` 분류) |

### 핵심 상수 (`EpsonScanner` / `FlatbedScanWorker`)
| 상수명 | 값 | 용도 | 위치 |
| :--- | :---: | :--- | :--- |
| `IR_MODE_PRE_UNLOCK_DELAY_S` | `0.5 s` | IR 잠금 해제(`ESC #`) 전 안정화 대기 | `scanner.py:187` |
| `IR_MODE_POST_UNLOCK_DELAY_S` | `0.1 s` | IR 잠금 해제(`ESC #`) 후 `FS W` 전 대기 | `scanner.py:188` |
| `HANDSHAKE_READ_TIMEOUT_S` | `25 s` | 명령 핸드셰이크(`ESC #`, `FS W`, `params`, `FS G` 헤더) 읽기 상한 | `scanner.py:189` |
| `HANDSHAKE_WRITE_TIMEOUT_S` | `10 s` | 명령 핸드셰이크 쓰기 상한 | `scanner.py:190` |
| `BLOCK_READ_TIMEOUT_S` | `60 s` | `FS G` 벌크 블록 스트리밍 읽기 상한 (종료 후 `120 s` 원복) | `scanner.py:191` |
| `FS_G_READ_CHUNK_BYTES` | `65536 B` | `FS G` 블록 분할 수신 청크 및 512B 패킷 자동 역회전 경계 (`repair_esci2_block_packet_rotation`) | `esci2.py` |
| `MAX_FS_BLOCK_BUFFER_BYTES` | `256 KiB` | `FS W` `block_lines` 버퍼 상한 (구 `512 KiB` 한계 압박 완화) | `esci2.py` |
| `DIAGNOSTICS_READ_TIMEOUT_S` | `15 s` | `collect_diagnostics()` `FS I`/`FS F` 읽기 상한 | `scanner.py` |
| `DIAGNOSTICS_WRITE_TIMEOUT_S` | `10 s` | `collect_diagnostics()` `FS I`/`FS F` 쓰기 상한 | `scanner.py` |
| `RECOVERY_PROBE_TIMEOUT_S` | `4 s` | `recover_stuck_session()` 내 `_probe_fs_status_ok()` `FS F` 조회 상한 | `scanner.py` |
| `DEVICE_RESET_REOPEN_ATTEMPTS` | `4 회` | Stage 3b `dev.reset()` 후 재열거 `open()` 재시도 횟수 (`1.5s` + `1.0s × 3`) | `scanner.py` |
| `DEVICE_RESET_REOPEN_RETRY_DELAY_S` | `1.0 s` | Stage 3b 재열거 `open()` 실패 시 재시도 대기 | `scanner.py` |
| `WARMUP_POLL_READ_TIMEOUT_S` | `25 s` | 비파괴 예열 폴링(`FS F`) 읽기 상한 | `scanner.py` |
| `WARMUP_POLL_WRITE_TIMEOUT_S` | `10 s` | 비파괴 예열 폴링(`FS F`) 쓰기 상한 | `scanner.py:192` |
| `WARMUP_MAX_CONSECUTIVE_IO_ERRORS` | `3 회` | 예열 폴링 중 연속 I/O 오류(`121`/`995`) 즉시 복구 승격 임계치 | `scanner.py:193` |
| `POST_IR_COOLDOWN_DELAY_S` | `2.0 s` | IR 패스 완료 후 다음 RGB 패스 시작 전 최소 쿨다운 | `scanner.py:194` |
| `STATUS_146_RETRY_DELAY_S` | `2.5 s` | `status=146` 수신(비예열 상태) 재시도 대기 | `scanner.py:195` |
| `IR_STATUS_146_RETRY_DELAY_S` | `2.5 s` | IR 모드 `status=146` 재시도/예열 후 대기 | `scanner.py:196` |
| `REOPEN_RECOVERY_DELAY_S` | `1.5 s` | 핸들 `close() → open()` 재오픈 및 비동기 헤더 재동기화 대기 | `scanner.py:197` |
| `RECOVERY_STEP_SETTLE_S` | `0.3 s` | `recover_stuck_session` 내 `CAN` / `ESC @` / `reset_pipe` / 블록 경계 취소 `CAN` 직후 안정화 대기 | `scanner.py:198` |
| `POST_RECOVERY_RETRY_SETTLE_S` | `0.5 s` | 세션 복구 성공 직후 다음 명령/패스 재시도 전 안정화 대기 | `scanner.py:199` |
| `RECONNECT_SETTLE_S` | `0.5 s` | `is_disconnected` 복구 시 `close() → open()` 간 안정화 대기 | `scanner.py:200` |
| `STATUS_146_PRE_PROBE_SETTLE_S` | `0.3 s` | `FS G` `status=146(02 92)` 수신 직후 첫 `FS F` 조회 전 안정화 대기 | `scanner.py:201` |
| `INTER_FRAME_EXPORT_SETTLE_S` | `1.5 s` | 직전 컷 현상·저장 완료 후 다음 컷 USB 스캔 시작 전 대기 | `workers.py:49` |
| `RGB_PHASE_INTER_FRAME_SETTLE_S` | `0.35 s` | 2단계 배치 1단계(RGB 연속 스캔) 컷 간 대기 | `workers.py:50` |
| `TWO_PHASE_RGB_BUDGET_BYTES` | `700 MiB` | 2단계 배치 묶음당 RGB 캐시 메모리 상한 | `frame_geometry.py:485` |
| `TWO_PHASE_MAX_CHUNK_FRAMES` | `12 프레임` | 2단계 배치 묶음당 최대 프레임 수 | `frame_geometry.py:486` |
| `DEFAULT_STRIP_ONESHOT_BUDGET_BYTES` | `350 MiB` | IR ON 세로 스트립(열) 원샷 스캔 패스당 RGB 메모리 상한 (`MAX_ESCI2_PASS_BYTES=0xE000_0000`) | `frame_geometry.py` |
| `DEFAULT_NON_IR_STRIP_BUDGET_BYTES` | `120 MiB` | IR OFF 비-IR 원샷 스트립 패스당 메모리 상한 (장시간 연속 Bulk 스트리밍·USB 교착 방지) | `frame_geometry.py` |
| `DEFAULT_NON_IR_STRIP_MAX_HEIGHT_MM` | `115 mm` | IR OFF 원샷 스트립 최대 높이(120 6×6/6×7 컷별 분리, 35mm 3컷은 계속 병합) | `frame_geometry.py` |
| `DEFAULT_STRIP_MIN_FILL_RATIO` | `0.60` | 원샷 스트립 병합 시 최소 유효 면적 비율(드문 컷 사이 빈 여백 과다 스캔 방지) | `frame_geometry.py` |
| `DEFAULT_STRIP_MIN_X_OVERLAP` | `0.65` | 동일 세로 열 판정 최소 X 겹침 비율 (`폭 증가 상한 1.25`) | `frame_geometry.py` |

---

## 1. 전체 스캔 시퀀스 요약

```mermaid
flowchart TD
    A["1. 초기화 / 연결 진단<br/>open() → probe() → FS I → FS F"] --> B["2. 평판 전체 프리뷰<br/>FS I 확인 → FS W → 64B params → FS G(RGB 150 DPI)"]
    B --> C["3. 본 스캔 사전 좌표 Interlock<br/>validate_rotated_frame_scan_window()"]
    C --> D{"2컷 이상 + IR ON?"}
    D -- "예 (700 MiB / 최대 12프레임 묶음)" --> E["Phase 1: RGB 연속 스캔<br/>(램프 재예열 0회, 컷 간 0.25s)"]
    E --> F["Phase 2: IR 1회 전환 후 IR 연속 스캔<br/>scan_window_ir_only()"]
    F --> G["RGB 캐시 즉시 pop() +<br/>ExportWorker 직렬 저장 + 1.5s 대기"]
    D -- "아니오 (단일 컷 / RGB 전용)" --> H["컷별 scan_window()<br/>RGB 패스 → (옵션) IR 패스 → 저장"]
    E -. "IR 패스 종료 후 다음 RGB 시작 전" .-> I["POST_IR_COOLDOWN_DELAY_S (2.0s)"]
    F -. "WinError=121 / 995" .-> J["recover_stuck_session()<br/>Stage 0 선드레인 → Stage 1 CAN/ESC @ → Stage 2 reopen(1.5s) → Stage 3 reset_pipe"]
```

1. **초기화 / 연결 진단 (`collect_diagnostics`)**
   - `CreateFileW`로 장치 오픈 및 `probe()`(`IOCTL_GET_DEVICE_DESCRIPTOR`) 수행.
   - 임시 타임아웃 `(15s / 10s / 5s)` 적용 후 `FS I` (80B) → `FS F` (32B 요청, 실응답 16B) 조회.
   - 완료 후 원래 타임아웃 `(120s / 15s)` 복원.
2. **평판 전체 프리뷰 (`scan_overview`)**
   - `_ensure_open(verify=True)` 및 `FS I` 캐시 확인.
   - `FS W` → `64B params` (`color=0x13`, `block_lines=32`, `linear_gamma=True`, `film_byte=0x00`) → `FS G` (14B 헤더).
   - `status=146(0x92)`이면 비파괴 `FS F` 확인 후 `wait_until_warm(initial_delay=True, poll_interval_s=3.0)` 대기.
   - 블록 단위(`cur_data_len + 1B err`) 수신 후 마지막 블록을 제외하고 블록마다 `ACK (0x06)` 회신.
3. **RGB 패스 (`_run_esci2_pass_once(color_mode="rgb")`)**
   - 직전 IR 종료 시각(`_last_ir_finished_mono`)이 있으면 `POST_IR_COOLDOWN_DELAY_S (2.0s)` 쿨다운 잔여 시간 대기.
   - 핸드셰이크 구간에 `(25s / 10s)` 타임아웃을 임시 적용하고 `FS W → ACK → 64B params → ACK → FS G → 14B 헤더` 수행.
   - `finally:`에서 `(120s / 15s)` 원 타임아웃 복원 후, 블록 스트리밍 구간에는 `BLOCK_READ_TIMEOUT_S (60s)`를 적용하고 종료 시 다시 `(120s / 15s)`로 원복.
4. **IR 잠금 해제 및 IR 패스 (`enable_infrared` + `_run_esci2_pass_once(color_mode="ir")`)**
   - 핸드셰이크 타임아웃 `(25s / 10s)` 적용 → `0.5s` 선행 대기 → `FS S (64B)` → `ESC # (ACK)` → `32B XOR 페이로드 (ACK)` → `0.1s` 후행 대기.
   - `FS W → ACK → 64B params` (`color=0x00`, `opt=0x03(TPU1)/0x06(TPU2)`, `buf[32]=0x01`, `buf[33]=0x00`, `block_lines=254`, `dpi>=2400`일 때 고속 IR `1200 DPI`) → `ACK` → `FS G → 14B 헤더`.
   - `status=146` 수신 시 비파괴 `FS F` 확인 → `warming_up=True`이면 `wait_until_warm(initial_delay=True)` 후 `2.5s` 추가 대기하고 재시도(최대 `attempt=0..3`).
   - 종료 시 `_last_ir_finished_mono = time.monotonic()` 기록.
5. **컷 간 쿨다운 및 세션 복구**
   - 2단계 배치(2컷 이상 + IR ON)는 먼저 **`plan_vertical_strip_groups`**로 X 정렬된 세로 열을 `350 MiB` / 유효 면적 `>=60%` / X 겹침 `>=65%` 조건 안에서 원샷 스트립으로 병합합니다(예: 135 24컷 4열 → **4스트립**, 120 6×4.5 4컷 → **2스트립**, 120 6×7 2컷 → **개별 1컷 패스**). 스트립이 2개 이상이면 묶음(`700 MiB`, 최대 `12스트립`) 안에서 **Phase 1 RGB 연속(`0.35s` 간격)** → **Phase 2 IR 연속(컷별 슬라이스·즉시 `pop()` + `ExportWorker` 유휴 대기 + `1.5s`)**으로 `IR → RGB` 40초 재예열과 원점복귀를 모두 최소화합니다.
   - `FS G` 수신 버퍼는 사전 할당 `bytearray(hdr.total_bytes)` + `memoryview` 직접 기록과 zero-copy `np.frombuffer(..., dtype=np.uint16)` 언패킹(`unpack_epson_16bit_rgb` / `ir`)을 사용해 피크 메모리 팽창을 방지합니다.
   - I/O 타임아웃/중단(`WinError=121/995`) 발생 시 `_run_esci2_pass()`에서 최대 1회 `recover_stuck_session()`(Stage 0~3) 후 전체 패스를 재시도.

---

## 2. 명령어·단계별 상세 내역표

| 명령어/단계 | 방향 | 역할 | 정상 응답/에러 코드 | Write/Read 타임아웃 | 대기 시간(Delay/Backoff) | 재시도 횟수 | 관련 함수(파일명) |
| :--- | :---: | :--- | :--- | :---: | :---: | :---: | :--- |
| USB 탐색·오픈·프로브 (`IOCTL_GET_DEVICE_DESCRIPTOR`, `IOCTL_GET_PIPE_CONFIGURATION`, `IOCTL_SET_TIMEOUT`) | Host ↔ `usbscan.sys` | VID `0x04B8` / PID `0x012C`,`0x0151` 탐색, 파이프 최대 패킷 확인, 기본 타임아웃 설정 | 성공(`ok=True`) / `WinError=2,6,22,31,1117,1167` | 기본 `15s` / `120s` (event `5s`) | 없음 | `\\.\usbscan0..15` 순회 | `EpsonUsbScanTransport.discover`, `open`, `probe` (`transport.py`) |
| `FS I` (`1C 49`) | Host → Dev → Host | 식별·광학 DPI·최대 평판/TPU1/TPU2 영역(px) 조회 (최대 80B) | 정상 `>=16B` (실기 ~80B) / `NAK(0x15)`, 짧은 응답, `WinError=121/995` | 진단 시 `10s` / `15s` (평시 `15s` / `120s`) | 재오픈 전 `0.5s`, 복구 성공 후 `0.5s` | `is_disconnected` 시 1회 재오픈; `NAK`/짧은 응답/`121`/`995` 시 `recover_stuck_session()` 후 1회 | `query_identity`, `_exchange_with_session_recovery` (`scanner.py`), `parse_fs_identity` (`esci2.py`) |
| `FS F` (`1C 46`, 일반 복구형) | Host → Dev → Host | 확장 상태(TPU/덮개/예열/치명 오류) 조회 (32B 요청, 실응답 16B) | 정상 `>=16B` (`raw[0]` `0x80`=FER, `0x02`=WU) / `NAK(0x15)`, `WinError=121/995` | 진단 시 `10s` / `15s` (평시 `15s` / `120s`) | 재오픈 전 `0.5s`, 복구 성공 후 `0.5s` | `is_disconnected` 시 1회 재오픈; 비정상 시 `recover_stuck_session()` 후 1회 | `query_status`, `_exchange_with_session_recovery` (`scanner.py`), `parse_fs_status` (`esci2.py`) |
| `FS F` (`1C 46`, 비파괴 예열 폴링) | Host → Dev → Host | 예열 대기 중 `CAN`/`reset_pipe` 없이 상태 폴링 + `1~15B` 분할 패킷 재조립·선행 `0x06(ACK)` 제거 | 정상 `>=16B` (`!= NAK`) / 일시 `NAK`, 단독/선행 `0x06`, 짧은 응답, `WinError=121/995` | `10s` / `25s` (분할 재조립 `2s`/`2s`, 잔여 드레인 `2s`/`1s`) | `initial_delay=True` 시 첫 폴링 전 `3.0s`, 이후 폴링 간 `3.0s`, 예열 완료 시 `min(0.4, poll)` | 분할 이어 읽기 최대 2회(+드레인 2청크); 전체 `timeout_s=90s`, 연속 비정상 `10회`, 연속 I/O 오류 `3회` 시 승격 | `_query_status_nondestructive`, `wait_until_warm` (`scanner.py`) |
| `FS S` (`1C 53`) | Host → Dev → Host | 현재 64B 스캔 파라미터 조회 (IR 잠금 해제 XOR 입력) | 정상 `64B` (최소 `32B`) / 길이 부족 시 `ValueError` | 핸드셰이크 `10s` / `25s` | 선행 `0.5s` (`IR_MODE_PRE_UNLOCK_DELAY_S`) | 상위 `_run_esci2_pass_once` 루프 (`attempt < 4`)에 포함 | `enable_infrared` (`scanner.py`), `build_ir_unlock_payload` (`esci2.py`) |
| `ESC #` (`1B 23`) + `32B XOR 페이로드` | Host → Dev → Host | V700/V850 IR 램프 잠금 해제 (`FS S[:32] ^ ESCI2_IR_UNLOCK_KEY`) | `ESC #` → `ACK(0x06)`, `32B` → `ACK(0x06)` / 미응답 시 `disconnected=True` | 핸드셰이크 `10s` / `25s` | 후행 `0.1s` (`IR_MODE_POST_UNLOCK_DELAY_S`) | 상위 `_run_esci2_pass_once` 루프 (`attempt < 4`)에 포함 | `enable_infrared` (`scanner.py`), `build_ir_unlock_payload` (`esci2.py`) |
| `FS W` (`1C 57`) + `64B params` | Host → Dev → Host | 해상도·좌표·색상·옵션유닛·블록라인·선형감마 설정 | `FS W` → `ACK(0x06)`, `64B` → `ACK(0x06)` / `NAK(0x15)` 거부 | 핸드셰이크 `10s` / `25s` | `NAK` 시 `CAN`+드레인 후 `0.5s` (`_settle_delay`, 취소 가능) | `FS W` `NAK` 전용 1회 (`recovered_nak`), 전체 `attempt < 4` | `_run_esci2_pass_once` (`scanner.py`), `build_fs_scan_params` (`esci2.py`) |
| `FS G` (`1C 47`) 14B 헤더 | Host → Dev → Host | 스캔 시작 및 14B 블록 헤더(`<BBIII`) 원자적 수신 | `STX=0x02`, `status=0x12`, `total_bytes>=expected` / `NAK(0x15)`, `status=0x92(146)`, 짧은 헤더, `02 00 ... 02 12 01 00` | 핸드셰이크 `10s` / `25s` | `02 92` 첫 `FS F` 전 `0.3s`; `status=146`+예열완료 후 IR만 `2.5s`; `status=146`+비예열 시 RGB/IR `2.5s`; `FS F` 1차 실패 시 `1.0s`; 비동기 헤더 시 `1.5s`; `recover_stuck_session` 성공 후 `0.5s` | `while attempt < 4` (최대 4회 시도), 바깥 `_run_esci2_pass` `range(2)` (최대 2패스) | `_run_esci2_pass_once`, `_resync_after_desync_header` (`scanner.py`), `parse_fs_scan_header` (`esci2.py`) |
| `FS G` 블록 데이터 + `ACK(0x06)` | Dev → Host → Dev | 블록당 `cur_data_len + 1B(err)` 수신(`FS_G_READ_CHUNK_BYTES=65536B` 청크) + 512B 패킷 순서 역전 자동 검출/복원(`epson_fsg_packet_derotate`) 및 다음 블록 요청 | `block_err == 0` / `block_err != 0`, 빈 수신, `WinError=121/995/31` | 스트리밍 중 `15s` / `60s` (종료 후 `120s` 원복) | 없음 (연속 스트리밍); 복구 성공 재시도 전 `0.5s` | 패스 단위 `recover_stuck_session()` 후 1회 재시도 (`pass_attempt` 0→1) | `_run_esci2_pass_once`, `_run_esci2_pass` (`scanner.py`), `repair_esci2_block_packet_rotation` (`esci2.py`) |
| 블록 경계 정상 중단 `CAN(0x18)` | Host → Dev → Host | 사용자 취소 시 현재 블록 완료 후 안전 중단 | `02 12 01 00` 드레인, 핸들 유지 (`cancel_io`/`reset_pipe` 미호출) | `3s` / `3s` (event `3s`) | `CAN` 드레인 후 `0.3s` (`time.sleep`) | 1회 (`max_chunks=4` 드레인) | `_run_esci2_pass_once` (`scanner.py`) |
| 비동기 헤더 재동기화 | Host ↔ Dev | 짧은 헤더/잘못된 `STX`/`total_bytes` 불일치/`02 12 01 00` 에코 시 잔류 바이트 제거 | 드레인 후 `CAN` 재송신 | `2s` / `2s` (event `2s`) | `1.5s` (`REOPEN_RECOVERY_DELAY_S`) | 드레인 `max_chunks=4` (전/후 각 1회) | `_resync_after_desync_header` (`scanner.py`) |
| 세션 복구 Stage 0 (선드레인) | Dev → Host | 미수신 512 KiB 블록 FIFO 배출로 Bulk-OUT 잠김 해제 | 드레인 성공 또는 타임아웃/중단 무시 | `2s` / `1s` (event `2s`) | 없음 | `max_chunks=16` (최대 1 MiB) | `recover_stuck_session` (`scanner.py`) |
| 세션 복구 Stage 1 (`CAN` / `ESC @` `1B 40`) | Host ↔ Dev | 비파괴 `CAN(0x18)` + 드레인 + `FS F` 확인, 여전히 `NAK(0x15)`면 `ESC @` 소프트 리셋 | `FS F` `>=16B` (`!= NAK`) | 드레인 `2s`/`2s`, 프로브 `4s` | `CAN` / `ESC @` 드레인 후 각 `0.3s` | `CAN` 드레인 `16청크`, `ESC @` 드레인 `2청크`, 각 `FS F` 1회 | `recover_stuck_session`, `_probe_fs_status_ok` (`scanner.py`) |
| 세션 복구 Stage 2 (핸들 재오픈) | Host ↔ `usbscan.sys` / `libusb` ↔ Dev | 비파괴 `cancel_io() → close() → 대기 → open()` 후 드레인 + `FS F` (필요 시 `CAN` 추가) | `FS F` `>=16B` (`!= NAK`) | 드레인 `2s`/`2s`, 프로브 `4s` | `reopen` `1.5s`, 폴백 `CAN` 드레인 후 `0.3s` | 드레인 `8청크`, `FS F` 최대 2회 | `recover_stuck_session`, `_probe_fs_status_ok` (`scanner.py`), `EpsonTransport.reopen` (`transport.py`) |
| 세션 복구 Stage 3 (`IOCTL_RESET_PIPE`) | Host ↔ `usbscan.sys` ↔ Dev | 최후 수단 파이프 리셋(`PIPE_RESET_ALL=3`) → `CAN` 선전송 → 드레인 → `FS F` (미복구 시 `ESC @`) | `FS F` `>=16B` (`!= NAK`) | 드레인 `2s`/`2s`, 프로브 `4s` | `reset_pipe()` 직후 `0.3s`, `CAN`/`ESC @` 드레인 후 `0.3s` | 드레인 `16청크`, `ESC @` 드레인 `4청크`, `FS F` 각 1회 | `recover_stuck_session`, `_probe_fs_status_ok` (`scanner.py`), `reset_pipe` (`transport.py`) |
| 세션 복구 Stage 3b (`usb_device_reset`, libusb 전용) | Host ↔ `libusb` ↔ Dev | 소프트 재오픈 실패 시 `dev.reset()` 후 재열거 폴링(`open()`)·드레인·`FS F` (Windows 미실행) | `FS F` `>=16B` (`!= NAK`) | 드레인 `2s`/`2s`, 프로브 `4s` | `reset()` 후 `1.5s` + 재시도 `1.0s × 3`, 폴백 `CAN` 드레인 후 `0.3s` | `open()` 최대 `4회`, 드레인 `8청크`, `FS F` 최대 2회 | `recover_stuck_session` (`scanner.py`), `EpsonLibUsbTransport.reset_device` (`transport.py`) |
| 강제 I/O 취소 (`IOCTL_CANCEL_IO`, `CancelIoEx`) | Host → `usbscan.sys` | 블로킹 `ReadFile`/`WriteFile` 즉시 해제(UI 스레드 락 회피) | 예외 무시 | 즉시 IOCTL | 없음 | 1회 | `cancel_io`, `_invalidate_on_io_error` (`transport.py`) |
| 컷/패스 간 쿨다운 & 저장 직렬화 | Host 내부 | IR 후 다음 RGB 쿨다운, 2단계 RGB 컷 간 대기, 직전 컷 현상·저장 완료 후 USB 재개 | 취소 시 `InterruptedError` | `wait_until_idle(120s)` | IR→RGB `2.0s`, 1단계 RGB 간 `0.35s`, Phase 2 저장 후 `1.5s` | `_export_sync_event.wait(0.05)` 최대 60회 (`3s`) | `_run_esci2_pass_once` (`scanner.py`), `_wait_export_and_settle` (`workers.py`) |

> 참고: `CMD_ESC_IDENTITY = b"\x1bI"` (`esci2.py:21`)는 상수로 정의되어 있으나 현재 호출 경로에서는 사용하지 않고 `FS I` (`1C 49`)만 사용합니다.

---

## 3. 주의해야 할 하드웨어 제약 및 불변 규칙

### 3.1 `FS S` + `ESC #` V700/GT-X900 IR 잠금 해제 규격
- **절대 변경 금지**: `ESCI2_IR_UNLOCK_KEY` 32바이트 고정 키(`esci2.py:25-30`)와 `FS S` 응답의 앞 32바이트를 XOR해 `ESC #` 직후 전송(`build_ir_unlock_payload`, `esci2.py:268-273`).
- **IR `FS W` 파라미터 규격** (`build_fs_scan_params`, `esci2.py:276-345`):
  - `color_byte = 0x00` (`buf[24]`)
  - `opt_byte = 0x03` (`tpu`, TPU1) / `0x06` (`tpu2`) (`buf[26]`)
  - `buf[32] = 0x01`, `buf[33] = 0x00`
  - `block_lines = 254` (단, `MAX_FS_BLOCK_BUFFER_BYTES = 256 KiB` 버퍼 상한 내로 클램핑; 3200 DPI 6×6에서 `508 KiB` → `~250 KiB`로 버스트 완화)
  - `dpi >= 2400`일 때 고속 IR **`1200 DPI`**로 캡처한 뒤 RGB `(h_px, w_px)` 크기로 리사이즈 (`scanner.py:1430, 1577`).
- **흑백 네거티브(`bw_negative`) 16-bit 1채널(`color_mode="gray"`) 규격**:
  - `scan_window(..., film_type="bw_negative")`에서만 `color_mode="gray"`를 사용해 `buf[24]=0x00`, `buf[25]=16`, `opt_byte=0x00(flatbed)/0x01(tpu)/0x05(tpu2)`, `buf[32]=0x00`, `buf[33]=0x80`, `buf[37]=0x00`으로 전송하고 `unpack_epson_16bit_gray()`로 2D `(H, W)` `uint16` 배열을 반환합니다.
  - USB Bulk 전송량·블록 수(`ACK` 횟수)·메모리·무보정 원본 덤프가 RGB 대비 **1/3**로 줄어듭니다(예: `TPU2` `4800 DPI` 6×7 기준 `868 MB` → `289 MB`, `3,418`블록 → 약 `1,139`블록).
  - `scan_overview()`는 프리뷰 후 필름 종류 변경 가능성을 고려해 기존 `color_mode="rgb"`(150 DPI)를 유지합니다.
- **선형 모드 고정**: `linear_gamma=True`일 때 `gamma_byte=0x00`, `color_corr_byte=0x00`, `film_byte=0x00`으로 유지해 펌웨어 자체 반전 및 USB 행(hang)을 방지합니다.
- **잠금 해제 타이밍**: `0.5s` 선행 대기(`IR_MODE_PRE_UNLOCK_DELAY_S`) → `enable_infrared()` → `0.1s` 후행 대기(`IR_MODE_POST_UNLOCK_DELAY_S`) → `FS W`.

### 3.2 `status=146 (0x92)` 워밍업 및 비파괴 폴링 규칙
- `0x92` (`146`)는 `0x80(FER) | 0x10 | 0x02(WU)` 조합으로, V700/GT-X900에서 **RGB↔IR 램프 전환 직후 정상적으로 반환되는 대기/예열 응답**입니다(실기 로그 기준 IR 전환 약 `4.9~5.1s`, 백색 CCFL 재예열 약 `30~44s`).
- **`initial_delay=True` 필수**: `_run_esci2_pass_once()`에서 이미 `FS F`로 `st.warming_up == True`를 확인한 직후이므로, `wait_until_warm(..., initial_delay=True)`로 첫 폴링 전 반드시 `3.0s`를 대기해 1 ms 간격 `FS F` 연타를 방지합니다 (`scanner.py:593-598, 1093-1097`).
- **`WARMUP_POLL_READ_TIMEOUT_S = 25s` 유지**: 과거 `5s` 타임아웃에서 IR 램프 전환(`5.013s`)이 `WinError=121`로 오탐 절단되어 `WinError=995` 연쇄 실패로 번졌으므로 반드시 `25s` 이상을 유지합니다.
- **비파괴 원칙**: 예열 중 `FS F`가 `NAK`·짧은 응답·일시 타임아웃을 반환해도 **절대 `CAN`이나 `IOCTL_RESET_PIPE`를 호출하지 않습니다.** `1~15B` 분할 패킷은 `2s/2s` 타임아웃으로 최대 2회 이어 읽어 재조립하고, 미완 시에만 최대 2청크 드레인합니다.
- **빠른 복구 승격**: `WinError=121/995` 같은 실제 I/O 오류가 연속 **`3회`**(`WARMUP_MAX_CONSECUTIVE_IO_ERRORS`) 발생하면 90초까지 끌지 않고 `timeout`/`aborted` 플래그를 세워 상위로 던져 `_run_esci2_pass()`의 `recover_stuck_session()` + 재시도가 즉시 동작하도록 합니다.
- **예열 완료 후 분기**: `color_mode == "ir"`이고 `hdr.status == 146`이면 `2.5s` 추가 대기 후 재시도하고, RGB는 `wait_until_warm()` 내부 `min(0.4, poll_interval_s)` 대기만 거치고 즉시 재시도합니다.

### 3.3 `WinError=995/121` 세션 복구 순서 및 USB 토글 보호
- **일반 I/O 에러 시 `reset_pipe` 금지**: `_invalidate_on_io_error()` (`transport.py:468-482`)는 `CLEAR_FEATURE(HALT)`로 인한 DATA0/DATA1 토글 불일치를 막기 위해 `cancel_io() + close()`만 수행합니다.
- **`status=146` 잔여 바이트 배출**: macOS `libusb`처럼 `FS G` `status=146` 응답 뒤에 잔여 `0x06` ACK가 같은 15바이트 패킷으로 수신된 경우(`02 92 ... 00 06`), `flush_rx_buffer()`로 즉시 배출하고 `epson_fsg_trailing_bytes_flushed` 로그를 남긴 뒤 `FS F`를 조회합니다.
- **복구 순서 (엄격히 Stage 0 → 1 → 2 → 3 → 3b)**:
  1. **Stage 0**: Bulk-IN 선드레인 (소프트웨어 `_rx_buf` 배출 + 최대 1 MiB, `1s/2s`) — 미수신 512 KiB 블록 FIFO 배출.
  2. **Stage 1**: 비파괴 `CAN(0x18)` + 드레인 + `FS F` 확인(`_probe_fs_status_ok()`는 선행 `0x00`/`0x06` 잔여 바이트 제거 및 최대 2회 분할 이어 읽기 수행). 잔여/단편 응답(`fsf != "15"`)이면 추가 드레인 후 재조회하고, 여전히 `NAK(0x15)` 또는 비정상 짧은 응답이면 `ESC @` 소프트 리셋 + `FS F`.
  3. **Stage 2**: 비파괴 `transport.reopen(delay_s=1.5)` (강제 취소 → `close` → `1.5s` 대기 → `open`) + 드레인 + `FS F` (+ 미복구 시 `CAN` + `FS F`).
  4. **Stage 3**: 최후 수단 `IOCTL_RESET_PIPE(PIPE_RESET_ALL=3)` / `libusb clear_halt` → `0.3s` → 즉시 `CAN` 선전송 → 드레인 → `FS F` (미복구 시 `ESC @` + `FS F`). 빈 FIFO 읽기 타임아웃으로 리셋 직후 핸들이 닫히는 현상을 방지합니다.
  5. **Stage 3b (`libusb` 전용)**: `reset_device()` (`dev.reset()`) + `1.5s` 대기 + `open()` + 드레인 + `FS F`. (Windows는 `reset_device()`가 `False` 반환하여 미실행)
- **블록 내 정밀 진단 및 Windows 절전 방지**: `epson_fsg_read_error`에 `block_size`/`block_bytes_read`/`block_remaining`/`block_elapsed_s`/`rx_buf_len`/`req_size`를, `epson_can_session_recovery`에 `stage_errors`를 기록합니다. Windows 실기기 프리뷰/본스캔 중에는 `SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED)`를 유지하고 종료 시 복원합니다.
- **블록 경계 취소 원칙**: `FS G` 블록 수신 도중 취소 신호가 와도 현재 블록의 `cur_data_len + 1B`를 끝까지 읽은 뒤 **블록 경계에서만 `CAN(0x18)`**을 전송합니다 (`scanner.py:995-1020`).

---

## 4. 점검 현황 (보강 완료 및 잔여 항목)

### 4.1 보강 완료된 복구·전환 구간 (0 ms 연타 해소)
| 구간 | 적용된 대기 | 위치 |
| :--- | :---: | :--- |
| `recover_stuck_session` Stage 1 (`CAN`, `ESC @`) → `FS F` | `0.3 s` (`RECOVERY_STEP_SETTLE_S`) | `scanner.py` |
| `recover_stuck_session` Stage 2 (`reopen_handle`) 폴백 `CAN` → `FS F` | `0.3 s` (`RECOVERY_STEP_SETTLE_S`) | `scanner.py` |
| `recover_stuck_session` Stage 3 (`reset_pipe`, `CAN`) → 다음 명령 / `FS F` | `0.3 s` (`RECOVERY_STEP_SETTLE_S`) | `scanner.py` |
| `_run_esci2_pass` / `_exchange_with_session_recovery` 복구 성공 후 재시도 | `0.5 s` (`POST_RECOVERY_RETRY_SETTLE_S`) | `scanner.py` |
| `is_disconnected` 복구 시 `close()` → `open()` | `0.5 s` (`RECONNECT_SETTLE_S`) | `scanner.py` |
| `FS G (02 92)` 수신 직후 첫 `FS F` 조회 | `0.3 s` (`STATUS_146_PRE_PROBE_SETTLE_S`) | `scanner.py` |
| 블록 경계 정상 취소 `CAN` 드레인 후 종료 | `0.3 s` (`time.sleep(RECOVERY_STEP_SETTLE_S)`) | `scanner.py` |
| `FS W` `NAK` 재시도 대기 (취소 가능화) | `0.5 s` (`_settle_delay(0.5, cancel_event)`) | `scanner.py` |
| 2단계 배치 Phase 1 RGB 컷 간 대기 | `0.35 s` (`RGB_PHASE_INTER_FRAME_SETTLE_S`) | `workers.py:50` |

### 4.2 의도적 고속/유지 권장 구간
| 항목 | 값 | 위치 | 구분 / 사유 |
| :--- | :---: | :--- | :--- |
| `FS G` 블록 스트리밍 + 블록 간 `ACK` + 64 KiB `ReadFile` 루프 | `0 ms` | `scanner.py`, `transport.py` | 정상 이미지 고속 벌크 전송(지연 추가 금지). |
| 표준 1:1 핸드셰이크 (`FS I → FS F`, `FS S → ESC # → 32B`, `FS W → 64B → FS G`) | `0 ms` (`ESC #` 후 `0.1 s`) | `scanner.py` | ESC/I-2 정상 요청-응답 파이프라인. |
| `_export_sync_event.wait(0.05)` | `50 ms` (최대 60회 = `3 s`) | `workers.py:99-103` | 내부 스레드 동기화 전용(USB 무관). |
| `ExportWorker.wait_until_idle()` `_idle_event.wait(0.1)` | `100 ms` | `workers.py:570` | 내부 큐 유휴 확인 전용(USB 무관). |
| `IR_MODE_POST_UNLOCK_DELAY_S` | `100 ms` | `scanner.py:188` | 실기 4컷(`F37~F40`) 정상 확인 완료. |

### 4.3 `EpsonLibUsbTransport` (macOS / Linux) 보강 완료
- `open()` 시 `get_active_configuration()`이 이미 활성화된 경우 무조건적인 `set_configuration()` 호출을 생략해 macOS xHCI Bulk `DATA0/DATA1` 토글 초기화·`FS I`/`FS F` `[Errno 60]` 연쇄 타임아웃을 방지.
- `ENDPOINT_TYPE_BULK` 명시 필터로 Interrupt 엔드포인트 오선택 방지, `set_configuration()`/`claim_interface()` 예외를 `EpsonTransportError`로 래핑(`EBUSY`/`EACCES` 시 Image Capture·Preview·Epson Scan 종료 안내 포함).
- `wMaxPacketSize`(512B) 배수 정렬 읽기 + 내부 `_rx_buf` 버퍼링으로 15B 응답(`status=146` + `0x06`) `[Errno 84] Overflow` 방지.
- POSIX/libusb `errno`(`60/110` 타임아웃, `84/75` Overflow, `32` Pipe stall, `5/6/19` 분리) 정밀 분류로 타임아웃 시 핸들을 유지해 `_drain_short_reply()` / `wait_until_warm()` / `recover_stuck_session()`가 Windows와 동일하게 동작하며, `Overflow(Errno 84)` 시에는 `clear_halt()`를 자동 호출하지 않음(Stage 3 `reset_pipe()` 전용).
- `_query_status_nondestructive()` 및 `_probe_fs_status_ok()`에서 단독/선행 `0x06(ACK)` 잔여 바이트를 제거해 가짜 `warming_up=True` 오판을 방지하고, `_run_esci2_pass_once()`에서 `is_disconnected`일 때만 즉시 `close()`해 `libusb` 타임아웃 시 Stage 0/1 비파괴 복구를 보존.
- Stage 3b `dev.reset()` 후 재열거 폴링(`1.5s` + `1.0s × 3`), `epson_collect_diagnostics`의 `app_version`/`platform`/`transport` 및 오류 로그 `errno` 기록 보강.
