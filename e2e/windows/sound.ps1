# Gives a throwaway Windows machine, such as a GitHub runner, a sound card and a microphone that tests can
# play into: "Scream" is the speakers, and what is played to "Speakers (VB-Audio Virtual Cable)" is heard by the microphone
# "CABLE Output". Never run it on a PC that is in use: it installs drivers and changes the default devices.
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
if (-not $env:GITHUB_ACTIONS) { throw 'Only on a GitHub runner' }
$work = New-Item -ItemType Directory -Force (Join-Path $env:RUNNER_TEMP 'sound')

function Get-Checked($url, $name, $sha256) {
    $file = Join-Path $work $name
    Invoke-WebRequest $url -OutFile $file -MaximumRetryCount 4 -RetryIntervalSec 5
    $got = (Get-FileHash $file -Algorithm SHA256).Hash.ToLowerInvariant()
    Write-Host "$name $got"
    if ($sha256 -and $got -ne $sha256) { throw "$name is not the file this script was written for: $got" }
    $folder = Join-Path $work ([IO.Path]::GetFileNameWithoutExtension($name))
    Expand-Archive $file $folder -Force
    return $folder
}

$scream = Get-Checked 'https://github.com/duncanthrax/scream/releases/download/4.0/Scream4.0.zip' 'scream.zip' `
    'fa33e25f9a46c61e4e0cd83362c51c3d2a45c6fe4091aad7507e240e40f1a520'
$cable = Get-Checked 'https://download.vb-audio.com/Download_CABLE/VBCABLE_Driver_Pack46.zip' 'cable.zip' `
    'bc44e8974191a5a2427d6c979e2dab08dbb09925f3f435dfa2f0ba3e45b6eb90'
$devcon = Join-Path $scream 'Install\helpers\devcon-x64.exe'

# The Scream driver's own certificate has expired. Signed again with one made here, Windows installs it without
# a question that nobody can answer.
$x64 = Join-Path $scream 'Install\driver\x64'
$mine = New-SelfSignedCertificate -Type CodeSigningCert -Subject 'CN=AfterWords test sound' -CertStoreLocation Cert:\LocalMachine\My
$cer = Join-Path $work 'test-sound.cer'
Export-Certificate -Cert $mine -FilePath $cer | Out-Null
foreach ($store in 'Root', 'TrustedPublisher') { Import-Certificate -FilePath $cer -CertStoreLocation "Cert:\LocalMachine\$store" | Out-Null }
(Set-AuthenticodeSignature "$x64\scream.cat" -Certificate $mine -HashAlgorithm SHA256).Status | Out-Host
Import-Certificate -FilePath (& {
    $f = Join-Path $work 'cable.cer'
    [IO.File]::WriteAllBytes($f, (Get-AuthenticodeSignature "$cable\vbaudio_cable64_win10.cat").SignerCertificate.Export('Cert')); $f
}) -CertStoreLocation Cert:\LocalMachine\TrustedPublisher | Out-Null

# A driver that Windows still has a question about would wait for ever.
function Install-Driver($inf, $id) {
    Write-Host "Installing $inf"
    $run = Start-Process $devcon -ArgumentList 'install', "`"$inf`"", $id -NoNewWindow -PassThru
    if (-not $run.WaitForExit(90000)) { $run.Kill(); Write-Warning "$id did not install in 90 s" }
}
Install-Driver "$x64\Scream.inf" '*Scream' 
reg add HKLM\SOFTWARE\VB-Audio\Cable /v VBAudioCableWDM_LoopBack /t REG_DWORD /d 1 /f | Out-Host
Install-Driver "$cable\vbMmeCable64_win10.inf" 'VBAudioVACWDM' 
Restart-Service AudioEndpointBuilder -Force
Start-Service Audiosrv
Get-PnpDevice -Class MEDIA, AudioEndpoint -ErrorAction SilentlyContinue | Format-Table Status, FriendlyName, InstanceId -AutoSize | Out-String -Width 200 | Write-Host

# The sound of the computer goes to Scream, not into the microphone's cable. Windows has no command for this;
# the interface below is the one its own sound settings use.
Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
[ComImport, Guid("870af99c-171d-4f9e-af0d-e63df40c2bc9")] class PolicyConfigClient {}
[ComImport, Guid("f8679f50-850a-41cf-9c72-430f290290c8"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface IPolicyConfig {
  void a(); void b(); void c(); void d(); void e(); void f(); void g(); void h(); void i(); void j();
  [PreserveSig] int SetDefaultEndpoint([MarshalAs(UnmanagedType.LPWStr)] string id, int role);
}
public static class DefaultSound {
  public static int Set(string id) {
    var policy = (IPolicyConfig)new PolicyConfigClient();
    int failed = 0;
    for (int role = 0; role < 3; role++) failed |= policy.SetDefaultEndpoint(id, role);
    return failed;
  }
}
'@
foreach ($name in 'Speakers (Scream (WDM))', 'CABLE Output (VB-Audio Virtual Cable)') {
    $endpoint = Get-PnpDevice -Class AudioEndpoint -FriendlyName $name -Status OK
    $id = ($endpoint.InstanceId -replace '^SWD\\MMDEVAPI\\', '').ToLowerInvariant()
    if ([DefaultSound]::Set($id) -ne 0) { throw "$name could not be made the default" }
    Write-Host "Default: $name"
}

# Windows Server refuses the microphone to apps until it is told not to.
foreach ($root in 'HKCU:', 'HKLM:') {
    $key = "$root\Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\microphone"
    foreach ($path in $key, "$key\NonPackaged") {
        if (-not (Test-Path $path)) { New-Item -Force $path | Out-Null }
        Set-ItemProperty $path Value Allow
    }
}
