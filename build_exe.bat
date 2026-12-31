@echo off
chcp 65001 >nul
cd /d "%~dp0"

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
    echo [오류] Python 실행 파일을 찾을 수 없습니다. Python 3를 설치하고 PATH에 등록해 주세요.
    pause
    exit /b 1
)

for /f "usebackq delims=" %%v in (`%PYTHON_CMD% -c "import epson_studio; print(epson_studio.__version__)"`) do set "APP_VERSION=%%v"
if "%APP_VERSION%"=="" (
    echo [오류] epson_studio.__version__ 을 읽지 못했습니다.
    pause
    exit /b 1
)

%PYTHON_CMD% build_version_info.py --output build\version_info.txt
if errorlevel 1 (
    echo [오류] 버전 정보 파일 생성에 실패했습니다.
    pause
    exit /b 1
)

setlocal enabledelayedexpansion
set "VCRUNTIME_ARGS="
for %%d in (msvcp140.dll msvcp140_1.dll vcruntime140.dll vcruntime140_1.dll) do (
    if exist "%SystemRoot%\System32\%%d" set "VCRUNTIME_ARGS=!VCRUNTIME_ARGS! --add-binary "%SystemRoot%\System32\%%d;.""
)

set "COMMON_ARGS=--noconfirm --clean --windowed --name "ScanStudioForEpson_v%APP_VERSION%" --version-file "build\version_info.txt" --add-data "LICENSE;." --add-data "NOTICE;." --add-data "THIRD_PARTY_LICENSES.md;." !VCRUNTIME_ARGS! --hidden-import epson_studio.it8_calibration --hidden-import epson_studio.gui.focus_cal_dialog --hidden-import epson_studio.gui.focus_tutorial --hidden-import epson_studio.gui.studio_widgets --hidden-import epson_studio.custom_grid --hidden-import epson_studio.gui.custom_grid_dialog --hidden-import epson_studio.gui.shortcuts_dialog --hidden-import epson_studio.disk_queue --hidden-import epson_studio.i18n --hidden-import epson_studio.locales.ko --hidden-import epson_studio.locales.en --exclude-module matplotlib --exclude-module scipy --exclude-module pandas --exclude-module sklearn --exclude-module IPython --exclude-module jupyter --exclude-module tkinter --exclude-module _tkinter --exclude-module sympy --exclude-module trimesh --exclude-module onnxruntime --exclude-module fitz --exclude-module pymupdf --exclude-module build123d --exclude-module OCP --exclude-module openpyxl --exclude-module networkx --exclude-module pytest --exclude-module PySide6 --exclude-module PySide2 --exclude-module PyQt6"

echo === Building onefile EXE ===
%PYTHON_CMD% -m PyInstaller --onefile !COMMON_ARGS! main.py
if errorlevel 1 (
    endlocal
    pause
    exit /b 1
)

echo === Building onedir Portable ZIP ===
if exist "dist\portable" rmdir /s /q "dist\portable"
%PYTHON_CMD% -m PyInstaller --onedir --distpath "dist\portable" !COMMON_ARGS! main.py
if errorlevel 1 (
    endlocal
    pause
    exit /b 1
)

set "PORTABLE_DIR=dist\portable\ScanStudioForEpson_v%APP_VERSION%"
for %%f in (LICENSE NOTICE THIRD_PARTY_LICENSES.md README.md README_EN.md ChangeLog.txt) do (
    if exist "%%f" copy /y "%%f" "!PORTABLE_DIR!\" >nul
)
powershell -NoProfile -Command "Compress-Archive -Path '!PORTABLE_DIR!' -DestinationPath 'dist\ScanStudioForEpson_v%APP_VERSION%_win64_portable.zip' -Force"
if errorlevel 1 (
    endlocal
    pause
    exit /b 1
)

endlocal
echo.
echo 빌드 완료:
echo   dist\ScanStudioForEpson_v%APP_VERSION%.exe
echo   dist\ScanStudioForEpson_v%APP_VERSION%_win64_portable.zip
pause
