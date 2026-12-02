# Updates Clip Studio to the latest main and restarts it, without killing any process.
# Usage: powershell -ExecutionPolicy Bypass -File update.ps1
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
git pull --ff-only origin main
Push-Location app; npm install --no-audit --no-fund; Pop-Location

# Ask the running app to close itself (the backend exits, then the window closes).
try { Invoke-RestMethod -Method Post -Uri 'http://127.0.0.1:8765/app/quit' -TimeoutSec 5 | Out-Null } catch { }
for ($i = 0; $i -lt 30; $i++) {
  try { Invoke-RestMethod -Uri 'http://127.0.0.1:8765/health' -TimeoutSec 1 | Out-Null; Start-Sleep 1 } catch { break }
}
Start-Sleep 2

# Start it again, detached, so it keeps running after this script ends.
Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{
  CommandLine = "cmd.exe /c `"$PSScriptRoot\start.bat`""; CurrentDirectory = $PSScriptRoot
} | Out-Null
for ($i = 0; $i -lt 60; $i++) {
  try { Invoke-RestMethod -Uri 'http://127.0.0.1:8765/health' -TimeoutSec 1 | Out-Null; Write-Output 'Clip Studio restarted.'; exit 0 } catch { Start-Sleep 1 }
}
Write-Output 'Clip Studio did not come back within a minute.'; exit 1
