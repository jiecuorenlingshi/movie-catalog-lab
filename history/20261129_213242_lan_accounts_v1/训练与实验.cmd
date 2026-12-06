@echo off
chcp 65001 >nul
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "OPENBLAS_NUM_THREADS=4"
set "TEMP=%~dp0.tmp"
set "TMP=%~dp0.tmp"
if not exist ".tmp" mkdir ".tmp"
if not exist ".venv\Scripts\python.exe" (
  echo Python environment missing. Run the dependency installer first.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -m tastelab.cli run
pause
