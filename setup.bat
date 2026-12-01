@echo off
REM One-time setup for Clip Studio on Windows. Run from a normal Command Prompt in this folder.
setlocal
set "PY=%USERPROFILE%\miniconda3\envs\clip\python.exe"
if not exist "%PY%" set "PY=%USERPROFILE%\anaconda3\envs\clip\python.exe"
if not exist "%PY%" (
  echo Could not find the conda env "clip". Run setup.bat from clipping-workflow first.
  pause & exit /b 1
)
echo [1/4] Python backend packages into the "clip" env...
"%PY%" -m pip install -r backend\requirements.txt || (pause & exit /b 1)

echo [2/4] Checking Node.js (needs 20 or newer)...
for /f "tokens=1 delims=v." %%a in ('node -v 2^>nul') do set NODEMAJOR=%%a
if "%NODEMAJOR%"=="" set NODEMAJOR=0
if %NODEMAJOR% LSS 20 (
  echo Node 20+ is needed. With nvm-windows run:   nvm install 22   then   nvm use 22
  echo Then run setup.bat again. Your other projects can switch back with: nvm use 18
  pause & exit /b 1
)

echo [3/4] App packages (first time takes a few minutes)...
pushd app
call npm install || (popd & pause & exit /b 1)
popd

echo [4/4] Checking Claude Code (used for automatic clip picking)...
where claude >nul 2>nul
if errorlevel 1 (
  echo Claude Code not found. Install it, then run "claude" once and sign in with your Claude plan.
  echo Until then the app falls back to Gemini if you add a Gemini key in Settings.
) else (
  echo Claude Code found.
)
echo.
echo Setup done. Start the app with start.bat
pause
