@echo off
chcp 65001 >nul
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "OPENBLAS_NUM_THREADS=4"
if not exist ".venv\Scripts\python.exe" (
  echo Python environment missing. Run the dependency installer first.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" scripts\start_demo.py --lan %*
if errorlevel 1 pause
