# Installs AfterWords on a throwaway Windows machine, such as a GitHub runner, and opens its window to the tests:
#   install.ps1 <setup.exe>
# Never run it on a PC that is in use: it changes settings of the whole machine.
param([Parameter(Mandatory)][string]$Setup)
$ErrorActionPreference = 'Stop'
if (-not $env:GITHUB_ACTIONS) { throw 'Only on a GitHub runner' }
if (Test-Path "$env:LOCALAPPDATA\MeetingNotes") { throw 'This machine has meetings of its own' }

# Speech depends on the processor, and GitHub's machines have different ones.
Write-Host (Get-CimInstance Win32_Processor | Select-Object -First 1).Name
$run = Start-Process (Resolve-Path $Setup) -ArgumentList '/S' -PassThru
if (-not $run.WaitForExit(600000) -or $run.ExitCode -ne 0) { throw "The installer ended with $($run.ExitCode)" }
$entry = Get-ItemProperty 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\AfterWords'
$folder = $entry.InstallLocation.Trim('"')
Write-Host "AfterWords $($entry.DisplayVersion) in $folder"

# The window of the app is a WebView2, which Playwright can drive as it does a browser.
$key = 'HKLM:\Software\Policies\Microsoft\Edge\WebView2\AdditionalBrowserArguments'
New-Item -Force $key | Out-Null
Set-ItemProperty $key 'afterwords.exe' '--remote-debugging-port=9333'

# The real pointer stands in the middle of the screen, and with it on the window a button there looks pressed and a
# drag is broken off. On the task bar it is in nobody's way.
Add-Type -AssemblyName System.Windows.Forms
$screen = [System.Windows.Forms.Screen]::PrimaryScreen.Bounds
[System.Windows.Forms.Cursor]::Position = New-Object System.Drawing.Point ($screen.Width / 2), ($screen.Height - 2)

"E2E_INSTALLED=$folder" | Out-File -Append -Encoding utf8 $env:GITHUB_ENV
