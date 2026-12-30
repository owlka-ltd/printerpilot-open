<#
  Stop the PrinterPilot hub and wait until it has really exited (slice W5).

  Run by the Windows installer before it replaces the hub's files (an upgrade over a running hub) and by the uninstaller.
  A program file that is running cannot be replaced on Windows, so "stop" is not enough: this waits for the processes to be gone.

    1. The log-on task is DISABLED, so Task Scheduler cannot start the hub again while its files are being replaced.
       (The installer re-registers the task afterwards from its XML, which makes it enabled again.)
    2. The task is ended; that stops the hub and its helper programs.
    3. Every process whose program lives under <InstallDir>\hub is waited for, up to -WaitSeconds, then stopped by force.
       Only programs under <InstallDir>\hub: never the desktop app, never another program that happens to be called python.exe.
    -Unregister  also deletes the task (the uninstaller).
    -RemoveHub   after stopping, deletes <InstallDir>\hub (only that, and only if it is a PrinterPilot hub folder) with the long-path-safe
                 `rd /s /q \\?\...`: NSIS's own RMDir /r cannot pass 260 characters and the hub's libraries nest deeper than that.
                 The uninstaller runs this from a COPY of the script, because the original lives inside the folder being deleted.

  Exit code 0: nothing of the hub is running any more (including "there was nothing to stop"). 3: something would not exit.
  Every step prints one line beginning "stop-hub:" so the installer log, and the CI log, say what happened.
#>
param(
    [Parameter(Mandatory = $true)][string]$InstallDir,
    [string]$TaskName = "PrinterPilot Hub",
    [switch]$Unregister,
    [switch]$RemoveHub,
    [int]$WaitSeconds = 60
)
$ErrorActionPreference = "Continue"
# A Windows PowerShell started from inside PowerShell 7 inherits pwsh's PSModulePath and then cannot load its own modules (CIM, Security,
# Management). Use the machine's own, first thing, before any cmdlet is resolved.
$machineModules = [Environment]::GetEnvironmentVariable('PSModulePath', 'Machine')
if (-not $machineModules) { $machineModules = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\Modules' }
$env:PSModulePath = $machineModules
$prefix = (Join-Path $InstallDir "hub").TrimEnd('\') + '\'
$logFile = Join-Path $env:TEMP "printerpilot-stop-hub.log"
# Start every run with an empty log: the CI check reads this file and must see only THIS run's lines, never an earlier install's.
try { Set-Content -Path $logFile -Value $null -ErrorAction SilentlyContinue } catch { }

# Every line goes to the installer's log AND to a file the CI run keeps (a silent installer shows nothing on screen).
function Say([string]$m) {
    Write-Host $m
    try { Add-Content -Path $logFile -Value ("{0} {1}" -f (Get-Date -Format o), $m) -ErrorAction SilentlyContinue } catch { }
}

function Get-HubProcesses {
    @(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
        Where-Object { $_.ExecutablePath -and $_.ExecutablePath.StartsWith($prefix, [System.StringComparison]::OrdinalIgnoreCase) })
}
function Test-Task {
    & schtasks.exe /Query /TN $TaskName *> $null
    return ($LASTEXITCODE -eq 0)
}

$taskExists = Test-Task
$before = @(Get-HubProcesses)
$desc = ""
if ($before.Count -gt 0) { $desc = " (" + (($before | ForEach-Object { $_.Name + " " + $_.ProcessId }) -join ", ") + ")" }
Say "stop-hub: task '$TaskName' registered: $taskExists; hub processes running: $($before.Count)$desc"
if ($taskExists) {
    & schtasks.exe /Change /TN $TaskName /DISABLE *> $null
    Say "stop-hub: task disabled (exit $LASTEXITCODE)"
    & schtasks.exe /End /TN $TaskName *> $null
    Say "stop-hub: task ended (exit $LASTEXITCODE; 1 just means it was not running)"
}

$deadline = (Get-Date).AddSeconds($WaitSeconds)
while (@(Get-HubProcesses).Count -gt 0 -and (Get-Date) -lt $deadline) { Start-Sleep -Milliseconds 500 }

$left = @(Get-HubProcesses)
if ($left.Count -gt 0) {
    Say "stop-hub: $($left.Count) process(es) still running after $WaitSeconds s; stopping them: $(($left | ForEach-Object { $_.ProcessId }) -join ', ')"
    foreach ($p in $left) { Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue }
    $deadline = (Get-Date).AddSeconds(15)
    while (@(Get-HubProcesses).Count -gt 0 -and (Get-Date) -lt $deadline) { Start-Sleep -Milliseconds 500 }
}

if ($Unregister -and $taskExists) {
    & schtasks.exe /Delete /TN $TaskName /F *> $null
    Say "stop-hub: task deleted (exit $LASTEXITCODE)"
}

$still = @(Get-HubProcesses)
if ($still.Count -gt 0) {
    Say "stop-hub: FAILED, still running: $(($still | ForEach-Object { $_.ProcessId }) -join ', ')"
    exit 3
}
Say "stop-hub: the hub is not running"

if ($RemoveHub) {
    $hubDir = Join-Path $InstallDir "hub"
    if (-not (Test-Path -LiteralPath $hubDir)) {
        Say "stop-hub: there is no hub folder to remove"
    } elseif (-not ((Test-Path -LiteralPath (Join-Path $hubDir "MANIFEST.json")) -and (Test-Path -LiteralPath (Join-Path $hubDir "bin\run_hub.py")))) {
        Say "stop-hub: $hubDir is not a PrinterPilot hub folder, so it was left alone"
    } else {
        & cmd.exe /c rd /s /q "\\?\$hubDir" *> $null
        Say "stop-hub: rd /s /q exited $LASTEXITCODE"
        if (Test-Path -LiteralPath $hubDir) {
            Say "stop-hub: FAILED to remove the hub folder; what is left (first 20):"
            & cmd.exe /c dir /s /b "\\?\$hubDir" 2>$null | Select-Object -First 20 | ForEach-Object { Say "stop-hub:   $_" }
            exit 4
        }
        Say "stop-hub: the hub folder was removed"
    }
}
exit 0
