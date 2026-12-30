<#
  Build "PrinterPilot for Windows": one per-user NSIS installer carrying the desktop app AND the hub (slice W5).

    1. build-hub-payload.ps1 assembles the hub payload (Python, wheels, sources, launcher, tools).
    2. `tauri build --bundles nsis` builds the desktop app's installer. Tauri's own NSIS template is extended, not replaced:
       a config file written here (merged with --config) points `installerHooks` at hub/installer/windows/installer-hooks.nsh, which
       copies the payload (found through PP_HUB_PAYLOAD), registers the log-on task, handles upgrade-over-running and uninstall.
    3. the result is copied to -OutDir as PrinterPilot-Windows-setup-<app version>-hub-<hub version>.exe.

  The installer is per-user and needs no administrator (installMode currentUser).

  Usage (from the repository root, with Node, Rust, uv and `npm ci` in desktop/ already done):
      pwsh hub/installer/windows/build-installer.ps1 -OutDir build\windows-installer [-AppVersion 0.1.1] [-HubVersion ...]
                                                     [-RelayUrl ""] [-EnvLine "PRINTERPILOT_NO_HMS_LOOKUP=1"]

  The result is UNSIGNED. -Sign exists only to refuse in words (see the signing block below); it never signs.

  -AppVersion overrides the desktop app's version for THIS build only (tauri --config); the repository's files are not edited.
  -RelayUrl "" leaves the relay off (the CI build does this: a test run must never talk to the real relay).
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$OutDir,
    [string]$AppVersion = "",
    [string]$HubVersion = "",
    [string]$RelayUrl = "https://relay.example.com",
    [string[]]$EnvLine = @(),
    [string]$PayloadDir = "",
    [switch]$Sign
)
Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"
$PSNativeCommandUseErrorActionPreference = $false   # PowerShell 7.3+: a native program's exit code is checked by hand below
$here = $PSScriptRoot
$repo = (Resolve-Path (Join-Path $here "..\..\..")).Path
$desktop = Join-Path $repo "desktop"

# ======================================================================================================================
# AUTHENTICODE SIGNING -- NEVER DONE BY THIS SCRIPT OR BY THE RUNNER. IT HAPPENS ON THE MAC MINI, AFTER THE BUILD.
#
# This script builds an UNSIGNED setup exe, always. The signing is a separate, later step on a different machine:
#   1. Dispatch the "desktop-windows" workflow with which = installer. Its `installer` job runs this script and uploads build 1's setup exe
#      as the artifact printerpilot-windows-installer-unsigned.
#   2. On the Mac mini run:  hub/installer/windows/sign-installer-on-mini.sh <run id>
#      It downloads that artifact, signs the setup exe IN PLACE with Owlka's signer (owlka-desktop's scripts/sign-windows.sh, Azure
#      Trusted Signing; override its path with OWLKA_SIGN_WINDOWS), prints the sha256, parks the signed exe on a DRAFT prerelease
#      windows-installer-signed-<run id> and prints that tag.
#   3. Dispatch the workflow with which = signed and release_tag = that tag. The `signed` job checks the signature on a real Windows machine
#      (Valid, Owlka ltd, a Microsoft issuer, a timestamp) and silently installs the signed exe.
# WHAT IS SIGNED: the setup exe only. NOT signed: the hub's python.exe and pythonw.exe inside the payload, and the desktop app's exe inside the
# installer. Signing those needs the build to sign on the runner (Azure sign-in from CI by OIDC, which needs a federated credential added to
# Owlka's Azure app by the user); it is not built. Signing them here would also have to happen BEFORE the payload manifest is taken. No
# certificate, key, account identifier or secret belongs in this repository; the Mac mini's signer reads them from its own keychain.
# ======================================================================================================================
function Invoke-AuthenticodeSigning {
    param([Parameter(Mandatory = $true)][string]$File)
    if (-not $Sign) {
        Write-Host "SIGNING: not done here. '$File' is UNSIGNED. It is signed afterwards on the Mac mini: hub/installer/windows/sign-installer-on-mini.sh <run id>."
        return $false
    }
    throw "SIGNING: -Sign was given, but this script never signs and neither does the runner. Signing happens on the Mac mini AFTER the build: run the installer workflow (which = installer), then hub/installer/windows/sign-installer-on-mini.sh <run id>, then the workflow with which = signed. Nothing was signed."
}

# -Sign is refused NOW, before a long build is wasted on a request that can never be met.
if ($Sign) { [void](Invoke-AuthenticodeSigning -File $OutDir) }

New-Item -ItemType Directory -Force $OutDir | Out-Null
$OutDir = (Resolve-Path $OutDir).Path

if (-not $PayloadDir) {
    $PayloadDir = Join-Path $OutDir "hub-payload"
    $a = @{ OutDir = $PayloadDir; RelayUrl = $RelayUrl; EnvLine = $EnvLine }
    if ($HubVersion) { $a.HubVersion = $HubVersion }
    & (Join-Path $here "build-hub-payload.ps1") @a
    if (-not $?) { throw "FAIL: the hub payload did not build" }
}
if (-not (Test-Path (Join-Path $PayloadDir "MANIFEST.json"))) { throw "FAIL: $PayloadDir is not a built hub payload (no MANIFEST.json)" }
$hubVersionBuilt = (Get-Content -Raw (Join-Path $PayloadDir "VERSION")).Trim()

Push-Location $desktop
try {
    $env:PP_HUB_PAYLOAD = $PayloadDir
    # The hub is added to Tauri's NSIS installer by THIS build only, through a config file merged over the app's own (--config). Nothing
    # is added to desktop/src-tauri/tauri.windows.conf.json, so desktop/scripts/build-windows.sh (the desktop-only cross-build from a Mac) is
    # exactly what it was, and an installer without the hub can only come from there, on purpose.
    $merge = [ordered]@{ bundle = [ordered]@{ windows = [ordered]@{ nsis = [ordered]@{ installerHooks = (Join-Path $here "installer-hooks.nsh") } } } }
    if ($AppVersion) { $merge.version = $AppVersion }       # this build only; the repository's files are not edited
    # A FILE, not inline JSON: quotes inside an argument do not survive PowerShell -> npx.cmd -> cmd.exe intact.
    $cfg = Join-Path $OutDir "hub-installer.conf.json"
    [System.IO.File]::WriteAllText($cfg, ($merge | ConvertTo-Json -Depth 6), (New-Object System.Text.UTF8Encoding($false)))
    $tauriArgs = @("tauri", "build", "--bundles", "nsis", "--config", $cfg)
    & npm run fonts
    if ($LASTEXITCODE -ne 0) { throw "FAIL: npm run fonts exited with $LASTEXITCODE" }
    & npx @tauriArgs
    if ($LASTEXITCODE -ne 0) { throw "FAIL: tauri build exited with $LASTEXITCODE" }
} finally {
    Remove-Item Env:PP_HUB_PAYLOAD -ErrorAction SilentlyContinue
    Pop-Location
}

$nsisDir = Join-Path $desktop "src-tauri\target\release\bundle\nsis"
$setup = Get-ChildItem $nsisDir -Filter "*-setup.exe" | Sort-Object LastWriteTime -Descending | Select-Object -First 1
if (-not $setup) { throw "FAIL: tauri produced no *-setup.exe in $nsisDir" }
$appVer = if ($AppVersion) { $AppVersion } else { (Get-Content -Raw (Join-Path $desktop "src-tauri\tauri.conf.json") | ConvertFrom-Json).version }
$final = Join-Path $OutDir "PrinterPilot-Windows-setup-$appVer-hub-$hubVersionBuilt.exe"
Copy-Item -Force $setup.FullName $final
[void](Invoke-AuthenticodeSigning -File $final)
$size = [math]::Round((Get-Item $final).Length / 1MB)
Write-Host "INSTALLER: $final  ($size MB)  app $appVer  hub $hubVersionBuilt"
Write-Host "NOT SHIPPABLE UNSIGNED: this installer is UNSIGNED. SmartScreen and Defender treat an unsigned installer as suspect. Sign it on the Mac mini (sign-installer-on-mini.sh)."
