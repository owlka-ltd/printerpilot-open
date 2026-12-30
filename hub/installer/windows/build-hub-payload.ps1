<#
  Assemble the PrinterPilot hub payload for Windows (slice W5): the folder the installer copies to <install>\hub.

    <OutDir>\python\           python-build-standalone CPython 3.11 x86_64-pc-windows-msvc, the same distribution the Mac installer bundles
    <OutDir>\site-packages\    the hub's wheels, installed by `uv` from hub\requirements.txt (the pins and the sys_platform markers
                               are the file's own: the PyObjC pins are skipped here because this is not a Mac)
    <OutDir>\src\              the hub's sources (a COPY; the repository is not edited)
    <OutDir>\bin\run_hub.py    what the log-on task runs
    <OutDir>\bin\printerpilot-mesh.exe   the fast model reader (hub\mesh, built here with cargo)
    <OutDir>\tools\            task_xml.py, payload_tools.py, stop-hub.ps1 (the installer and uninstaller use them)
    <OutDir>\env.txt           KEY=VALUE lines the launcher applies (the relay address; the CI build adds switches)
    <OutDir>\VERSION, MANIFEST.json   the version, and every file with its SHA-256

  The hub is started with PYTHONUTF8=1 (run_hub.py sets it; the task also passes -X utf8).

  Needs `uv` and `cargo` on the PATH and network access (uv fetches the Python and the wheels). Builds only under -OutDir.
  Usage:  pwsh hub/installer/windows/build-hub-payload.ps1 -OutDir build\hub-payload [-HubVersion 0.1.0-w5] [-RelayUrl ""] [-EnvLine "A=B"]
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$OutDir,
    [string]$HubVersion = "",
    [string]$RelayUrl = "https://relay.example.com",
    [string[]]$EnvLine = @(),
    [string]$PythonSeries = "3.11"
)
Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"
$PSNativeCommandUseErrorActionPreference = $false   # PowerShell 7.3+: a native program's exit code is checked by hand below
$here = $PSScriptRoot
$hubDir = (Resolve-Path (Join-Path $here "..\..")).Path

function Step($msg) { Write-Host "== $msg" }
function Run-Native {
    param([string]$Exe, [string[]]$Arguments)
    & $Exe @Arguments
    if ($LASTEXITCODE -ne 0) { throw "FAIL: '$Exe $($Arguments -join ' ')' exited with $LASTEXITCODE" }
}

if (-not (Get-Command uv -ErrorAction SilentlyContinue)) { throw "FAIL: uv is not on the PATH (pip install uv, or https://docs.astral.sh/uv/)." }
if (Test-Path $OutDir) { Remove-Item -Recurse -Force $OutDir }
New-Item -ItemType Directory -Force $OutDir | Out-Null
$OutDir = (Resolve-Path $OutDir).Path

Step "1. relocatable Python $PythonSeries (python-build-standalone, through uv)"
Run-Native uv @("python", "install", $PythonSeries)
$found = (& uv python find --managed-python $PythonSeries | Select-Object -Last 1).Trim()
if (-not $found -or -not (Test-Path $found)) { throw "FAIL: uv did not find a managed Python $PythonSeries" }
$pySrc = Split-Path -Parent $found
Copy-Item -Recurse -Force $pySrc (Join-Path $OutDir "python")
$py = Join-Path $OutDir "python\python.exe"
$pyw = Join-Path $OutDir "python\pythonw.exe"
if (-not (Test-Path $py) -or -not (Test-Path $pyw)) { throw "FAIL: the copied Python has no python.exe / pythonw.exe (looked in $pySrc)" }
$plat = (& $py -I -c "import sysconfig, platform; print(sysconfig.get_platform(), platform.python_version())").Trim()
Write-Host "bundled Python: $plat"
if ($plat -notmatch '^win-amd64 ') { throw "FAIL: the bundled Python is '$plat', not x86_64 Windows (win-amd64)" }
# What the hub never uses (the Mac build trims the same things). Left alone: DLLs, Lib, python3*.dll, vcruntime.
foreach ($rel in "Lib\test", "Lib\idlelib", "Lib\turtledemo", "Lib\tkinter", "tcl", "include", "libs", "Lib\EXTERNALLY-MANAGED") {
    $p = Join-Path $OutDir "python\$rel"
    if (Test-Path $p) { Remove-Item -Recurse -Force $p }
}
Get-ChildItem -Recurse -Directory -Filter "__pycache__" (Join-Path $OutDir "python") | Remove-Item -Recurse -Force

Step "2. the hub's libraries (runtime only: no pytest), from hub\requirements.txt"
$work = Join-Path $OutDir "..\pp-payload-work-$([guid]::NewGuid().ToString('N').Substring(0,8))"
New-Item -ItemType Directory -Force $work | Out-Null
$reqs = Join-Path $work "runtime-requirements.txt"
Run-Native $py @("-I", (Join-Path $here "payload_tools.py"), "requirements", "--in", (Join-Path $hubDir "requirements.txt"), "--out", $reqs)
Get-Content $reqs | ForEach-Object { Write-Host "   $_" }
Run-Native uv @("pip", "install", "--python", $py, "--target", (Join-Path $OutDir "site-packages"), "--only-binary", ":all:", "-r", $reqs)
Remove-Item -Recurse -Force $work

Step "3. the hub's sources (a copy)"
$srcDst = Join-Path $OutDir "src"
New-Item -ItemType Directory -Force $srcDst | Out-Null
& robocopy (Join-Path $hubDir "printerpilot_hub") (Join-Path $srcDst "printerpilot_hub") /E /XD __pycache__ /XF *.pyc /NFL /NDL /NJH /NJS /NP | Out-Null
# The shared Claude tab engine (hub/claude_tab): PrinterPilot's chat imports it, so it ships beside the hub package.
& robocopy (Join-Path $hubDir "claude_tab") (Join-Path $srcDst "claude_tab") /E /XD __pycache__ /XF *.pyc /NFL /NDL /NJH /NJS /NP | Out-Null
if ($LASTEXITCODE -ge 8) { throw "FAIL: robocopy of the tab engine exited with $LASTEXITCODE" }
# The shared server pieces (hub/appserver: APNs): the hub's push sender imports it, so it ships beside it too.
& robocopy (Join-Path $hubDir "appserver") (Join-Path $srcDst "appserver") /E /XD __pycache__ /XF *.pyc /NFL /NDL /NJH /NJS /NP | Out-Null
if ($LASTEXITCODE -ge 8) { throw "FAIL: robocopy of the hub sources exited with $LASTEXITCODE" }
$global:LASTEXITCODE = 0
$init = Join-Path $srcDst "printerpilot_hub\__init__.py"
if ($HubVersion) { Run-Native $py @("-I", (Join-Path $here "payload_tools.py"), "stamp", "--init", $init, "--version", $HubVersion) }
$version = ((Get-Content -Raw $init) | Select-String -Pattern '__version__\s*=\s*"([^"]*)"').Matches[0].Groups[1].Value
Write-Host "hub version in this payload: $version"

Step "4. launcher, tools, environment file, version"
New-Item -ItemType Directory -Force (Join-Path $OutDir "bin"), (Join-Path $OutDir "tools") | Out-Null
Copy-Item (Join-Path $here "run_hub.py") (Join-Path $OutDir "bin\run_hub.py")
foreach ($f in "task_xml.py", "payload_tools.py", "stop-hub.ps1") { Copy-Item (Join-Path $here $f) (Join-Path $OutDir "tools\$f") }
$utf8 = New-Object System.Text.UTF8Encoding($false)
# Python finds the hub through a .pth file in its own site-packages: relative to python\Lib\site-packages, three levels up is the payload root.
$sp = Join-Path $OutDir "python\Lib\site-packages"
New-Item -ItemType Directory -Force $sp | Out-Null
[System.IO.File]::WriteAllText((Join-Path $sp "printerpilot-hub.pth"), "..\..\..\src`r`n..\..\..\site-packages`r`n", $utf8)
$envLines = @("# Applied by bin\run_hub.py; a variable already set in the environment wins.", "PRINTERPILOT_RELAY_URL=$RelayUrl") + $EnvLine
[System.IO.File]::WriteAllText((Join-Path $OutDir "env.txt"), (($envLines -join "`r`n") + "`r`n"), $utf8)
[System.IO.File]::WriteAllText((Join-Path $OutDir "VERSION"), "$version`r`n", $utf8)

Step "4b. the fast model reader for the 3D view (hub\mesh; Rust, no other tools needed)"
# Without it the hub still draws every model, many times more slowly, and says so only in its log: a build that cannot make it fails.
if (-not (Get-Command cargo -ErrorAction SilentlyContinue)) { throw "FAIL: cargo is not on the PATH (https://rustup.rs)." }
$meshTarget = Join-Path ([System.IO.Path]::GetTempPath()) ("pp-mesh-target-" + [guid]::NewGuid().ToString("N").Substring(0, 8))
# The C runtime goes INSIDE the program: a customer's PC may not have vcruntime140.dll, and the program would then not start.
$rustFlagsBefore = $env:RUSTFLAGS
$env:RUSTFLAGS = "-C target-feature=+crt-static"
try {
    Run-Native cargo @("build", "--release", "--locked", "--target", "x86_64-pc-windows-msvc", "--manifest-path", (Join-Path $hubDir "mesh\Cargo.toml"), "--target-dir", $meshTarget)
} finally { $env:RUSTFLAGS = $rustFlagsBefore }
$mesh = Join-Path $OutDir "bin\printerpilot-mesh.exe"
Copy-Item (Join-Path $meshTarget "x86_64-pc-windows-msvc\release\printerpilot-mesh.exe") $mesh
Copy-Item (Join-Path $hubDir "mesh\THIRD-PARTY-NOTICES.txt") (Join-Path $OutDir "bin\printerpilot-mesh-NOTICES.txt")
Remove-Item -Recurse -Force $meshTarget
if ([System.Text.Encoding]::ASCII.GetString([System.IO.File]::ReadAllBytes($mesh)) -match "(?i)vcruntime\d+\.dll") { throw "FAIL: the fast model reader needs vcruntime, which a customer's PC may not have" }
if (("" | & $mesh serve | Out-String) -notmatch '"protocol"') { throw "FAIL: the fast model reader does not start" }

Step "5. the bundled Python imports the hub and its libraries (and the PyObjC pins were skipped)"
$probe = "import importlib.util as u, printerpilot_hub, claude_tab.session, aiohttp, PIL, numpy, fast_simplification, zeroconf, cryptography, paho.mqtt.client; " +
         "assert u.find_spec('objc') is None, 'PyObjC was installed on Windows'; print(printerpilot_hub.__version__)"
$got = (& $py -I -X utf8 -c $probe)
if ($LASTEXITCODE -ne 0) { throw "FAIL: the bundled Python could not import the hub or one of its libraries" }
if ($got.Trim() -ne $version) { throw "FAIL: the payload imports hub version '$got', expected '$version'" }
# No bytecode is shipped. The probe above may have written caches: remove them. Shipped .pyc files are stale the moment the installer copies
# the sources (new modification times), Python rewrites them at the first start, and they are not in the manifest anyway.
Get-ChildItem -Recurse -Directory -Filter "__pycache__" $OutDir | Remove-Item -Recurse -Force

Step "6. manifest"
Run-Native $py @("-I", (Join-Path $here "payload_tools.py"), "manifest", "--root", $OutDir, "--version", $version)
$bytes = (Get-ChildItem -Recurse -File $OutDir | Measure-Object -Property Length -Sum).Sum
Write-Host "PAYLOAD: $OutDir  version $version  $([math]::Round($bytes / 1MB)) MB"
