@echo off
rem Started from the user's Startup folder at logon.
chcp 65001 >nul
cd /d "%~dp0.."
if not exist ".venv\Scripts\python.exe" (
  echo Python environment missing: run the dependency installer first.>> "%~dp0..\artifacts\autostart.log"
  exit /b 1
)
start "movie_catalog_lab proxy" /min ".venv\Scripts\python.exe" scripts\start_proxy.py --no-browser
start "movie_catalog_lab tunnel" /min ".venv\Scripts\python.exe" scripts\start_tunnel.py
