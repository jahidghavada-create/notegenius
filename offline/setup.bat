@echo off
title NoteGenius Offline Setup
cd /d "%~dp0"
echo ======================================
echo       NOTEGENIUS OFFLINE SETUP
echo ======================================
where py >nul 2>nul
if errorlevel 1 (
  echo Python was not found. Install Python 3.11 or newer and select Add Python to PATH.
  pause
  exit /b 1
)
if not exist ".venv\Scripts\python.exe" (
  py -m venv .venv
)
call .venv\Scripts\activate.bat
echo Installing Python packages. Internet is needed for this one-time setup.
py -m pip install --upgrade pip
py -m pip install -r requirements.txt
if errorlevel 1 (
  echo Package installation failed. Check internet and try setup again.
  pause
  exit /b 1
)
echo.
echo Setup complete. Ollama is optional. Install it and download a model before going offline.
echo Default model: qwen2.5:1.5b
pause
