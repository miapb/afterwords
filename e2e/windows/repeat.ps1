# Temporary: the update from the last release, some times in a row on one throwaway machine.
param([int]$Rounds, [string]$Load)
$ErrorActionPreference = 'Stop'
if (-not $env:GITHUB_ACTIONS) { throw 'Only on a GitHub runner' }
$data = "$env:LOCALAPPDATA\MeetingNotes"
$key = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\AfterWords'
$busy = @()
$good = 0
foreach ($round in 1..$Rounds) {
  if (Test-Path $key) {
    $old = Get-ItemProperty $key
    Start-Process $old.UninstallString.Trim('"') -ArgumentList '/S' -Wait
    foreach ($i in 1..60) { if (-not (Test-Path $key)) { break }; Start-Sleep 1 }
    Start-Sleep 5
  }
  if (Test-Path $data) { Remove-Item -Recurse -Force $data }
  & $PSScriptRoot/install.ps1 (Get-Item last/*-setup.exe)
  $env:E2E_INSTALLED = (Get-ItemProperty $key).InstallLocation.Trim('"')
  if ($Load -eq 'busy') { $busy = 1..$env:NUMBER_OF_PROCESSORS | ForEach-Object { Start-Process node -ArgumentList '-e', '"for(;;);"' -PassThru -WindowStyle Hidden } }
  Push-Location e2e
  # Else the Windows PowerShell that the tests start looks for its modules among those of this one.
  $modules = $env:PSModulePath
  $env:PSModulePath = $null
  npx playwright test --workers=1 --project=update 2>&1 | Tee-Object -Variable told | Select-String 'START|FAILED|Error:|passed|failed' -NoEmphasis -Raw
  $code = $LASTEXITCODE
  $env:PSModulePath = $modules
  Pop-Location
  $busy | ForEach-Object { Stop-Process -Id $_.Id -Force }
  $busy = @()
  if ($code -eq 0) { $good++ }
  Write-Host "ROUND $round $(if ($code -eq 0) { 'passed' } else { 'FAILED' })"
  Get-Process afterwords -ErrorAction SilentlyContinue | Stop-Process -Force
}
Write-Host "RESULT $good of $Rounds passed ($Load)"
if ($good -ne $Rounds) { exit 1 }
