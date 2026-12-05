@echo off
REM Builds dist\BMD-CCU.exe - a single standalone file, no Python needed on target PCs.
REM Requires Python 3.10+ on the build machine (python.org installer, "Add to PATH" ticked).
setlocal
cd /d "%~dp0"

where python >nul 2>nul || (echo Python not found on PATH. Install it from python.org first. & exit /b 1)

if not exist .venv (
  echo Creating build environment...
  python -m venv .venv || exit /b 1
)
call .venv\Scripts\activate.bat

echo Installing dependencies...
python -m pip install --quiet --upgrade pip
python -m pip install --quiet -r requirements.txt -r requirements-build.txt || exit /b 1

echo Generating icon...
python icon.py || exit /b 1

echo Building exe...
pyinstaller --noconfirm --clean bmd-ccu.spec || exit /b 1

echo.
echo Done:  %cd%\dist\BMD-CCU.exe
endlocal
