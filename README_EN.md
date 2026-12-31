[한국어](README.md) | **English**

# Scan Studio for Epson

An independent open-source (`GPL-3.0-or-later`) 16-bit linear scanning, developing, and IR dust-removal studio for **Epson Perfection V700 / V750 / V800 / V850** (`GT-X900 / GT-X970 / GT-X980`) flatbed TPU film scanners.

## Key Features
- **ESC/I-2 16-bit RGB + Hardware IR Capture** (Windows `usbscan.sys` / macOS `libusb`)
  - V700/GT-X900 hardware IR lamp unlock via `FS S` + `ESC #` handshake with fast `1200 DPI` IR acquisition
  - `256 KiB` safe block buffer cap, Windows `usbscan.sys` 512B-aligned reads with automatic 512B packet rotation repair, Windows sleep prevention during scans (`SetThreadExecutionState`), vertical strip one-shot and 2-phase batch IR scanning, non-destructive handle-reopen-first session recovery (`CAN` / `ESC @` / `reopen` / `reset_pipe`), macOS `libusb` aligned reads with active-configuration preservation (skips redundant `set_configuration`), `errno`-based recovery, and `logs/scan_debug.log` diagnostics
- **Dual-Lens Optical Path & 2D Flatbed Preview**: Switch between High-Res 6400 DPI (TPU1 `3.0 mm`) and Wide-Area 4800 DPI (TPU2 8×10 / Flatbed); holder presets (`35mm ×12`, `120 6×4.5`, `120 6×6`, `120 6×7`, `120 6×9`, `120 6×10`, `4×5 ×2`, `Slide ×12`), **Custom Grid generator**, selectable `150/300/600 DPI` overview scans, D4 8-way rotate/flip (`⇄ Flip H` integrated for emulsion-up ANR glass), anchored zoom, free frame rotation, multi-selection, automatic border fitting, and one-click `Unscanned` re-check
- **Fixed-Focus Workaround — Focus Calibration Helper**: Compare Laplacian variance sharpness scores and curve plots from 100% center crops across film holder heights, with a **guided step-by-step Tutorial Mode** (entry prompt with don't-ask-again option, 3-5 unique height guide, `↑`/`↓` keyboard crop comparison, and `TPU1`-only optical guard)
- **Neutral Grey Flat UI & Non-Destructive Film Development**: 16-bit 1-channel grayscale B&W negative scanning, E-6 positive black-floor alignment & dedicated tone curve (`gamma 1.14` + soft shadow toe), C-41 holder Color/Exposure Lock, **IR v4** omnidirectional dust & scratch restoration, Tab 2 Zero-Scroll Pro Lab (`AFTER | BEFORE | NEG | IR MASK`, `SPLIT` wipe, `Space`/`J` shortcuts, live RGB/L HUD, `Tab` Zen mode), **`Develop First` (Tab 2) disk-backed queue**, unified default save directory (`~/Pictures/ScanStudioForEpson`) across Windows/macOS, and the top-bar `?` shortcuts & tips dialog
- **Instant Bilingual UI Toggle (`KR | EN`)**: Switch between Korean and English live inside a single binary without restarting (top-right `KR | EN` toggle; auto-detects OS language on first launch and remembers manual choice in `QSettings`; covers UI, dialogs, status messages, errors, and user-facing logs)

## Downloads (v0.6.0)
- **Windows Portable ZIP (Recommended):** `ScanStudioForEpson_v0.6.0_win64_portable.zip` — extract and run `ScanStudioForEpson_v0.6.0.exe` inside the folder (instant launch, fewer false-positive antivirus warnings)
- **Windows Single Executable:** `ScanStudioForEpson_v0.6.0.exe` — PE ProductVersion `0.6.0.0`
- **macOS Apple Silicon (M1–M4):** `ScanStudioForEpson_v0.6.0_macos_arm64.zip` — extract and run `ScanStudioForEpson.app`
- **macOS Intel (x86_64, macOS 13+):** `ScanStudioForEpson_v0.6.0_macos_x86_64.zip` — extract and run `ScanStudioForEpson.app`

> Note: Windows, Apple Silicon macOS, and Intel macOS packages are built by independent workflows and attached to the same release as each completes.

## Running from Source
```bash
pip install -r requirements.txt
python main.py
```
On Windows, you can also launch directly via [run_epson_studio.bat](run_epson_studio.bat).

### Real Hardware USB Probe (Verify Epson V700/V850 Connection)
```bash
python scripts/probe_epson_v700.py
```

### Running Tests
```bash
python -m unittest discover -s tests -v
```

## USB Connection, Cable & Power/Sleep Recommendations
High-resolution film scans (2400–3200 DPI+) sustain heavy USB 2.0 bulk transfers. To prevent mid-scan disconnects (`WinError=121/995` on Windows, `[Errno 60]` on macOS), follow the guidelines below.

### USB Cable & Port Connection (All Platforms)
- **Direct Rear Motherboard Port:** Connect directly to a **rear motherboard USB port (prefer USB 2.0)** instead of USB hubs, docks, or front PC case panels.
- **Short Shielded Cable:** Cables longer than 2 m, aging cables, or extension cords can cause signal attenuation and disconnects. Use a **short (1.0–1.8 m) shielded USB-B cable with ferrite cores**.

### Windows Power & USB Selective Suspend Settings
- This app automatically prevents Windows system sleep during previews and scans (`SetThreadExecutionState`), but **OS USB port power-saving policies operate separately**. Disable both settings below:
  1. **Control Panel → Power Options → Change plan settings → Change advanced power settings** → **USB settings → USB selective suspend setting: `Disabled`**
  2. **Device Manager → Universal Serial Bus controllers** → right-click **USB Root Hub / xHCI Host Controller** → **Properties → Power Management tab** → uncheck **`Allow the computer to turn off this device to save power`**

### macOS Gatekeeper & Background App Notes
- Because this open-source app is not yet notarized, move it to `/Applications` on first run and execute `xattr -cr /Applications/ScanStudioForEpson.app` in Terminal.
- On older Intel Macs running macOS 12 (Monterey) or earlier, the bundled binary may not be compatible; running from source is recommended: `brew install libusb && pip3 install -r requirements.txt && python3 main.py`.
- Quit competing scanner apps such as **Image Capture, Preview, Epson Scan, and Epson Scanner Monitor** completely before scanning to avoid USB interface claim errors (`EBUSY`/`EACCES`).
- For long batch scans, check **System Settings → Energy / Battery** so the system does not enter automatic sleep when the display turns off.

### If USB Recovery Fails
- If the scanner firmware stops responding, **power-cycle the scanner completely and click `Connect / Diag`** again.
- If the issue persists, attach `logs/scan_debug.log` (Windows) when opening an issue.

## Changelog
- See [ChangeLog.txt](ChangeLog.txt) for full release notes and version history.

## Support & Maintenance Policy
- **Free to Test, Voluntary Tips Welcome:**
  - All builds and source code published on [GitHub Releases](https://github.com/presstheshutter/scan-studio-for-epson/releases/latest) are **completely free** under `GPL-3.0-or-later`.
  - Test the app thoroughly on your own scanner and OS first. If it saves you time or helps your workflow, you can leave a voluntary tip on [Ko-fi (`ko-fi.com/presstheshutter`)](https://ko-fi.com/presstheshutter).
- **AS-IS Hobby Project:**
  - Maintained independently in spare time by a solo developer. No warranty, feature ETA guarantees, or 1:1 email/phone support (SLA) are provided.
  - Please report bugs via [GitHub Issues](https://github.com/presstheshutter/scan-studio-for-epson/issues) including your **scanner model**, **OS**, and `logs/startup_diag.log` / `logs/scan_debug.log`.

## License & Disclaimer
- Distributed as an independent open-source project under **GPL-3.0-or-later**.
- Manufacturer trademarks such as **Epson** are used solely to identify hardware compatibility. This project is not affiliated with or endorsed by any scanner manufacturer.
