@echo off
setlocal
cd /d "%~dp0"
if exist "venv\Scripts\python.exe" (
  "venv\Scripts\python.exe" poolpilot.py %*
) else (
  python poolpilot.py %*
)
