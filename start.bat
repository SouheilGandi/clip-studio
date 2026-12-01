@echo off
REM Starts Clip Studio (dev mode). The app starts the Python backend by itself.
cd /d "%~dp0app"
REM Electron's binary sometimes fails to download during npm install. Fetch it if missing.
if not exist "node_modules\electron\dist\electron.exe" (
  echo Downloading Electron, one time only...
  call node node_modules\electron\install.js
)
call npm run dev
if errorlevel 1 (
  echo.
  echo Clip Studio stopped with an error. Read the message above.
  pause
)
