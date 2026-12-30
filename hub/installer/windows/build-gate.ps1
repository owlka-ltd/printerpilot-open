<#
.SYNOPSIS
  Builds the chat's safety check, printerpilot-gate.exe, for 64-bit Windows (slice W6 of the hub on Windows).

.DESCRIPTION
  The gate is Rust (hub/gate), built on Owlka's approval crates, whose source is in hub/gate/vendor. The Mac
  installer builds it in step 3a of hub/installer/build_app.sh; this is the Windows twin. It is its own script, not a step of
  build-hub-payload.ps1, because the payload script belongs to slice W5; when W5 is merged its script calls this one:

      & "$here\build-gate.ps1" -OutDir $OutDir

  and the gate lands at <OutDir>\bin\printerpilot-gate.exe, where chat_gate.candidates_for looks (the payload's bin folder, one
  level above python\python.exe).

  A build that fails never produces an empty or stand-in exe: with no gate the
  hub keeps the step-by-step assistant, which has no shell (chat_gate.ready).

.PARAMETER OutDir
  The payload folder. The exe goes to <OutDir>\bin.
.PARAMETER Target
  The Rust target. Default x86_64-pc-windows-msvc.
.PARAMETER SkipSelfTest
  Do not run `printerpilot-gate.exe self-test` afterwards. The self-test needs no Claude and no network; skip it only to inspect a broken build.
#>
param(
  [Parameter(Mandatory = $true)][string]$OutDir,
  [string]$Target = "x86_64-pc-windows-msvc",
  [switch]$SkipSelfTest
)
$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$gateDir = (Resolve-Path (Join-Path $here "..\..\gate")).Path

function Step($t) { Write-Host "== $t" }
function Run-Native([string]$exe, [string[]]$arguments) {
  & $exe @arguments
  if ($LASTEXITCODE -ne 0) { throw "FAIL: '$exe $($arguments -join ' ')' exited $LASTEXITCODE" }
}

Step "1. Rust target $Target"
Run-Native rustup @("target", "add", $Target)

Step "3. cargo build --release --locked --target $Target"
$work = Join-Path ([System.IO.Path]::GetTempPath()) ("pp-gate-target-" + [guid]::NewGuid().ToString("N").Substring(0, 8))
Push-Location $gateDir
try {
  $env:CARGO_TARGET_DIR = $work
  & cargo build --release --locked --target $Target
  if ($LASTEXITCODE -ne 0) { throw "FAIL: the chat's safety check (hub/gate) did not build for $Target." }
} finally { Pop-Location }

Step "4. into <OutDir>\bin"
$built = Join-Path $work "$Target\release\printerpilot-gate.exe"
if (-not (Test-Path $built)) { throw "FAIL: cargo said it built but $built is not there" }
$bin = Join-Path $OutDir "bin"
New-Item -ItemType Directory -Force $bin | Out-Null
$dest = Join-Path $bin "printerpilot-gate.exe"
Copy-Item -Force $built $dest
$sha = (Get-FileHash -Algorithm SHA256 $dest).Hash.ToLower()
Write-Host "gate: $dest"
Write-Host "sha256: $sha"
Write-Host "size: $((Get-Item $dest).Length) bytes"

if (-not $SkipSelfTest) {
  Step "5. self-test (judge only; the reviewer needs Claude Code, which a build machine may not have)"
  $raw = & $dest self-test 2>&1 | Out-String
  # `self-test` exits 1 when the reviewer's Claude Code is missing, which a build machine does not have (judge_ok is the
  # build's test). That status must not leak out as this script's own: GitHub's pwsh wrapper exits with $LASTEXITCODE.
  Write-Host "self-test exit status: $LASTEXITCODE (1 is expected without Claude Code; only judge_ok decides)"
  $global:LASTEXITCODE = 0
  Write-Host $raw
  if ($raw -notmatch '"judge_ok":true') { throw "FAIL: the gate's own judge did not answer a safe and a dangerous step correctly" }
}
if (-not (Test-Path $dest)) { throw "FAIL: $dest is not there" }
Write-Host "gate built"
exit 0
