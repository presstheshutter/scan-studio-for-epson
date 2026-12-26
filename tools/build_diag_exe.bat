@echo off
chcp 65001 >nul
cd /d "%~dp0.."

set "PYTHON_CMD="
py -3 --version >nul 2>&1
if %errorlevel% equ 0 (
    set "PYTHON_CMD=py -3"
) else (
    python --version >nul 2>&1
    if %errorlevel% equ 0 (
        set "PYTHON_CMD=python"
    )
)

if "%PYTHON_CMD%"=="" (
    echo [오류] Python 3 실행 파일을 찾을 수 없습니다.
    pause
    exit /b 1
)

echo === Building ScanStudio_GT-X900_Diag.exe ===
%PYTHON_CMD% -m PyInstaller --noconfirm --clean --onefile --console ^
  --name "ScanStudio_GT-X900_Diag" ^
  --paths "." ^
  --exclude-module PyQt5 ^
  --exclude-module matplotlib ^
  --exclude-module scipy ^
  --exclude-module pandas ^
  --exclude-module tkinter ^
  --exclude-module _tkinter ^
  "tools\diag_gtx900_banding.py"

if errorlevel 1 (
    echo [오류] 빌드 실패
    pause
    exit /b 1
)

echo.
echo 빌드 완료:
echo   dist\ScanStudio_GT-X900_Diag.exe
echo.
echo 사용자에게 위 EXE 파일 1개만 전달하면 됩니다.
pause
