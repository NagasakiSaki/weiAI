@echo off
cd /d "%~dp0"
".venv\Scripts\python.exe" -m scripts.webui
if errorlevel 1 pause
