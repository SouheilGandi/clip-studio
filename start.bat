@echo off
REM Starts Clip Studio (dev mode). The app starts the Python backend by itself.
cd /d "%~dp0app"
call npm run dev
