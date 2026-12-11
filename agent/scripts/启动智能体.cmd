@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0..\.."
set "PYTHONUTF8=1"
set "PYTHONDONTWRITEBYTECODE=1"
call conda run --no-capture-output -n pyclass python -m agent.cli %*
exit /b %errorlevel%
