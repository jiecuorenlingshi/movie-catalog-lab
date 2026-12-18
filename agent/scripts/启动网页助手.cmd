@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0..\.."
call conda run --no-capture-output -n pyclass python -X utf8 -B -m agent.web %*
exit /b %errorlevel%
