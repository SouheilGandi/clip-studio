# Lets Clip Studio's programs through Windows "Controlled folder access" (ransomware protection)
# without turning the protection off. Run once in PowerShell opened "as administrator".
# Re-run after changing the Python env or Node version.
function Real($path) {
  $i = Get-Item $path
  if ($i.Target) { $t = $i.Target | Select-Object -First 1; if (-not [IO.Path]::IsPathRooted($t)) { $t = Join-Path (Split-Path $path) $t }; return $t }
  $d = Get-Item (Split-Path $path)
  if ($d.Target) { return Join-Path ($d.Target | Select-Object -First 1) (Split-Path $path -Leaf) }
  return $path
}
$apps = @(
  "$env:USERPROFILE\miniconda3\envs\clip\python.exe",
  (Real (Get-Command ffmpeg).Source),
  (Real (Get-Command ffprobe).Source),
  (Real (Get-Command node).Source),
  "$env:USERPROFILE\clip-studio\app\node_modules\electron\dist\electron.exe"
)
foreach ($a in $apps) {
  if ($a -and (Test-Path $a)) { Add-MpPreference -ControlledFolderAccessAllowedApplications $a; "allowed: $a" }
  else { "not found, skipped: $a" }
}
