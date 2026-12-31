#Requires -Version 5.1
<#
.SYNOPSIS
Builds the Windows installer: a standalone Python with the service, the desktop shell and the notices.

.DESCRIPTION
See packaging/README.md for the prerequisites. Everything is written under packaging/out.

.PARAMETER SkipTauri
Stops after the runtime and the notices are staged, without building the shell and the installer.
#>
param([switch]$SkipTauri)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$ProgressPreference = 'SilentlyContinue'

# python-build-standalone, the same minor version as the development environment. The SHA-256 is the
# digest GitHub lists for the release asset.
$PythonVersion = '3.14.10'
$PythonRelease = '20261201'
$PythonArchive = "cpython-$PythonVersion+$PythonRelease-x86_64-pc-windows-msvc-install_only.tar.gz"
$PythonSha256 = 'f47ace812a8d49a9a81e833e1b53c7115bc64d9202c71ac8a72fb20e49a68517'
$PythonUrl = "https://github.com/astral-sh/python-build-standalone/releases/download/$PythonRelease/" +
  [uri]::EscapeDataString($PythonArchive)

# llama.cpp, which runs the summary model on this PC. The same version as in linux/build.sh.
$LlamaVersion = 'b12939'
$LlamaArchive = "llama-$LlamaVersion-bin-win-vulkan-x64.zip"
$LlamaSha256 = 'c12b1deb323c3ec7158d6c16184fcd701b7da2ec5ad1c7d929c50931d3c14edf'
$LlamaUrl = "https://github.com/ggml-org/llama.cpp/releases/download/$LlamaVersion/$LlamaArchive"
$LlamaSourceSha256 = '600d7b658eb97a6a32ee0130233ee27df29aa15b146d5d14b598f36e0df455af'
$LlamaSourceUrl = "https://github.com/ggml-org/llama.cpp/archive/refs/tags/$LlamaVersion.tar.gz"

$Extras = @('audio', 'openvino', 'secrets', 'claude-api')

$Root = Split-Path $PSScriptRoot -Parent
$Service = Join-Path $Root 'service'
$Ui = Join-Path $Root 'ui'
$Out = Join-Path $PSScriptRoot 'out'
$Downloads = Join-Path $Out 'downloads'
$Stage = Join-Path $Out 'stage'
$Runtime = Join-Path $Stage 'runtime'
$Python = Join-Path $Runtime 'python.exe'
$SitePackages = Join-Path $Runtime 'Lib\site-packages'
$Tar = Join-Path $env:SystemRoot 'System32\tar.exe'

function Invoke-Checked {
  param([string]$File, [string[]]$Arguments)
  & $File @Arguments
  if ($LASTEXITCODE -ne 0) { throw "$File $($Arguments -join ' ') failed with exit code $LASTEXITCODE" }
}

# Once, and only a file with that hash is kept.
function Get-Checked([string]$Url, [string]$Sha256, [string]$File) {
  if (-not (Test-Path $File)) {
    $partial = "$File.part"
    Invoke-WebRequest -Uri $Url -OutFile $partial -UseBasicParsing
    Move-Item -Force $partial $File
  }
  $hash = (Get-FileHash -Algorithm SHA256 $File).Hash.ToLowerInvariant()
  if ($hash -ne $Sha256) {
    Remove-Item -Force $File
    throw "SHA-256 of $(Split-Path $File -Leaf) is $hash, expected $Sha256. The file was removed."
  }
}

function Step([string]$Text) { Write-Host "==> $Text" -ForegroundColor Cyan }

foreach ($tool in 'uv', 'npm', 'cargo', 'cmake') {
  if (-not (Get-Command $tool -ErrorAction SilentlyContinue)) { throw "$tool is not on PATH (see packaging/README.md)." }
}
if (-not (Test-Path (Join-Path $Ui 'node_modules'))) { throw "Run 'npm ci' in ui/ first." }

Step "Python $PythonVersion ($PythonRelease)"
New-Item -ItemType Directory -Force -Path $Downloads | Out-Null
$archive = Join-Path $Downloads $PythonArchive
Get-Checked $PythonUrl $PythonSha256 $archive

Step 'Unpacking the runtime'
if (Test-Path $Stage) { Remove-Item -Recurse -Force $Stage }
$unpack = Join-Path $Out 'unpack'
if (Test-Path $unpack) { Remove-Item -Recurse -Force $unpack }
New-Item -ItemType Directory -Force -Path $unpack, $Stage | Out-Null
Invoke-Checked $Tar @('-xzf', $archive, '-C', $unpack)
Move-Item (Join-Path $unpack 'python') $Runtime
Remove-Item -Recurse -Force $unpack
Invoke-Checked $Python @('-I', '-c', "import sys; assert sys.version.startswith('$PythonVersion'), sys.version")

Step 'Building the service wheel'
$wheels = Join-Path $Out 'wheel'
if (Test-Path $wheels) { Remove-Item -Recurse -Force $wheels }
Invoke-Checked uv @('build', $Service, '--wheel', '--no-config', '--out-dir', $wheels, '--require-hashes',
  '--build-constraints', (Join-Path $PSScriptRoot 'build-constraints.txt'))
$wheel = Get-ChildItem $wheels -Filter 'meetingnotes-*.whl' | Select-Object -First 1
if (-not $wheel) { throw 'The wheel was not built.' }

Step 'Installing the service and its locked dependencies'
$requirements = Join-Path $Out 'requirements.txt'
# --locked fails when uv.lock no longer matches pyproject.toml.
$exportArgs = @('export', '--project', $Service, '--locked', '--no-config', '--no-dev', '--no-emit-project', '--no-header',
  '--format', 'requirements.txt', '--output-file', $requirements, '--quiet')
foreach ($extra in $Extras) { $exportArgs += @('--extra', $extra) }
Invoke-Checked uv $exportArgs
$installArgs = @('pip', 'install', '--python', $Python, '--no-config', '--break-system-packages',
  '--link-mode', 'copy', '--no-build', '--require-hashes', '--strict')
Invoke-Checked uv ($installArgs + @('--requirement', $requirements))
Invoke-Checked uv @('pip', 'install', '--python', $Python, '--no-config', '--break-system-packages',
  '--link-mode', 'copy', '--no-deps', $wheel.FullName)
Invoke-Checked uv @('pip', 'check', '--python', $Python, '--no-config')

Step 'Removing what the app does not use'
# Build-time and GUI parts of CPython, and pip (packages are installed by uv at build time).
$drop = @('Scripts', 'include', 'libs', 'tcl', 'Lib\idlelib', 'Lib\tkinter', 'Lib\turtledemo', 'Lib\test',
  'Lib\ensurepip', 'DLLs\_tkinter.pyd', 'pythonw.exe')
foreach ($item in $drop) {
  $path = Join-Path $Runtime $item
  if (Test-Path $path) { Remove-Item -Recurse -Force $path }
}
Get-ChildItem $SitePackages -Directory | Where-Object { $_.Name -match '^pip(-[\d.]+\.dist-info)?$' } |
  Remove-Item -Recurse -Force
# Test folders of pure helper packages only; leave_out.py takes care of openvino and sherpa-onnx.
$keep = '^(openvino|openvino_genai|openvino_tokenizers|sherpa_onnx)'
Get-ChildItem $SitePackages -Directory | Where-Object { $_.Name -notmatch $keep } | ForEach-Object {
  Get-ChildItem $_.FullName -Recurse -Directory -Filter 'tests' | Remove-Item -Recurse -Force
}
Get-ChildItem (Join-Path $Runtime 'DLLs') -Filter '_*test*.pyd' | Remove-Item -Force
# Tcl/Tk; the names change with its version.
Get-ChildItem (Join-Path $Runtime 'DLLs') -File | Where-Object { $_.Name -match '^(tcl|tk|libtommath).*\.dll$' } |
  Remove-Item -Force
Get-ChildItem $Runtime -Recurse -Directory -Filter '__pycache__' | Remove-Item -Recurse -Force
Get-ChildItem $Runtime -Recurse -File -Filter '*.pdb' | Remove-Item -Force
# Import libraries are only for linking against the DLLs.
Get-ChildItem $Runtime -Recurse -File -Filter '*.lib' | Remove-Item -Force
# Holds the wheel's path on the build PC, user name included.
Get-ChildItem $SitePackages -Directory -Filter 'meetingnotes-*.dist-info' | ForEach-Object {
  Remove-Item -Force -ErrorAction SilentlyContinue (Join-Path $_.FullName 'direct_url.json')
}

Step 'Adding the Visual C++ runtime'
# OpenVINO needs msvcp140.dll, which a clean Windows lacks. Next to python.exe it is on the search
# path of every extension module. The files come from Visual Studio's VC\Redist folder, which its
# licence lets licensed users redistribute; the matching vcruntime140 replaces the one from Python.
$vswhere = Join-Path ${env:ProgramFiles(x86)} 'Microsoft Visual Studio\Installer\vswhere.exe'
if (-not (Test-Path $vswhere)) { throw 'Visual Studio or its Build Tools are not installed (see packaging/README.md).' }
$vs = & $vswhere -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
if (-not $vs) { throw 'No Visual Studio with the C++ tools was found.' }
$crt = Get-ChildItem (Join-Path $vs 'VC\Redist\MSVC') -Directory |
  Where-Object { $_.Name -match '^\d+\.\d+\.\d+$' } | Sort-Object { [version]$_.Name } -Descending |
  ForEach-Object { Get-ChildItem (Join-Path $_.FullName 'x64') -Directory -Filter 'Microsoft.VC*.CRT' } |
  Select-Object -First 1
if (-not $crt) { throw "No x64 CRT folder under $vs\VC\Redist\MSVC." }
$vcVersion = $null
foreach ($dll in Get-ChildItem $crt.FullName -File | Where-Object { $_.Name -match '^(msvcp140.*|vcruntime140(_1)?)\.dll$' }) {
  $new = $dll.VersionInfo.FileVersionRaw
  $existing = Join-Path $Runtime $dll.Name
  if (Test-Path $existing) {
    $old = (Get-Item $existing).VersionInfo.FileVersionRaw
    if ($new -lt $old) { throw "$($dll.Name) $new from Visual Studio is older than the $old that came with Python." }
  }
  Copy-Item -Force $dll.FullName $Runtime
  if (-not $vcVersion -or $new -gt $vcVersion) { $vcVersion = $new }
}
Write-Host "    Visual C++ runtime $vcVersion"

Step 'Leaving out unused parts of OpenVINO and sherpa-onnx'
Invoke-Checked $Python @('-I', '-B', (Join-Path $PSScriptRoot 'leave_out.py'), $Runtime)

Step "llama.cpp $LlamaVersion"
$llama = Join-Path $Downloads $LlamaArchive
Get-Checked $LlamaUrl $LlamaSha256 $llama
$llamaSource = Join-Path $Downloads "llama.cpp-$LlamaVersion.tar.gz"
Get-Checked $LlamaSourceUrl $LlamaSourceSha256 $llamaSource
Invoke-Checked $Python @('-I', '-B', (Join-Path $PSScriptRoot 'llama.py'), $llamaSource, $llama, (Join-Path $Out 'llama'), $Runtime)

# The service reads this to word its hints for an installed build (meetingnotes/runtime.py).
Set-Content -Path (Join-Path $Runtime 'meetingnotes-installed') -Value "Python $PythonVersion+$PythonRelease" -Encoding ascii

Step 'Checking the runtime and writing the notices'
Invoke-Checked $Python @('-I', '-B', (Join-Path $PSScriptRoot 'notices.py'), $Runtime, (Join-Path $Stage 'THIRD_PARTY_NOTICES.txt'),
  "$vcVersion", $Ui)
Invoke-Checked $Python @('-I', '-B', (Join-Path $PSScriptRoot 'check_runtime.py'), $Runtime)

Step 'Compiling the bytecode'
# The app runs Python with -B, so these are the only .pyc files: installed files the uninstaller
# removes, never written into the install folder at run time. -s keeps the build folder's path out of
# them; Python sets the real path when it loads them.
Invoke-Checked $Python @('-I', '-B', '-m', 'compileall', '-q', '-j', '0', '--invalidation-mode', 'unchecked-hash',
  '-s', $Runtime, (Join-Path $Runtime 'Lib'))

Step 'Packing pure-Python packages into one file'
# Fewer files for the installer to write one by one. Each listed package was checked to be plain
# Python that reads no files beside itself (packaging/pack_pure.py).
$Packed = @('anthropic', 'httpx', 'httpcore', 'h11', 'starlette')
Invoke-Checked $Python (@('-I', '-B', (Join-Path $PSScriptRoot 'pack_pure.py'), $Runtime) + $Packed)
Write-Host "    $((Get-ChildItem $Runtime -Recurse -File).Count) files in the runtime"

if ($SkipTauri) { return }

Step 'Building the desktop app and the installer'
$overlay = Join-Path $PSScriptRoot 'tauri.installer.json'
# Keeps the build PC's user folder and checkout path out of the exe's panic and error locations.
$cargoHome = if ($env:CARGO_HOME) { $env:CARGO_HOME } else { Join-Path $env:USERPROFILE '.cargo' }
$savedRustFlags = $env:CARGO_ENCODED_RUSTFLAGS
# The encoded form takes paths with spaces; its separator is 0x1f.
$env:CARGO_ENCODED_RUSTFLAGS = "--remap-path-prefix=$cargoHome=cargo" + [char]0x1f + "--remap-path-prefix=$Root=src"
Push-Location $Ui
try {
  Invoke-Checked npm @('run', 'tauri:build', '--', '--bundles', 'nsis', '--config', $overlay)
} finally {
  Pop-Location
  $env:CARGO_ENCODED_RUSTFLAGS = $savedRustFlags
}
$bundle = Join-Path $Ui 'src-tauri\target\release\bundle\nsis'
$installer = Get-ChildItem $bundle -Filter '*-setup.exe' | Sort-Object LastWriteTime -Descending | Select-Object -First 1
if (-not $installer) { throw "No installer found in $bundle." }
$final = Join-Path $Out 'installer'
New-Item -ItemType Directory -Force -Path $final | Out-Null
Copy-Item -Force $installer.FullName $final
$size = [math]::Round($installer.Length / 1MB, 1)
Step "Installer: $(Join-Path $final $installer.Name) ($size MB)"
