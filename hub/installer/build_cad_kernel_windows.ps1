<#
.SYNOPSIS
  Build the design KERNEL for x86_64 Windows: a self-contained folder (relocatable Python + build123d/OCCT + the mesh tools +
  licence material, bytecode already compiled). The Windows twin of build_cad_kernel.sh. Slice W7.

.DESCRIPTION
  Usage:  build_cad_kernel_windows.ps1 -Into DIR [-SourceUrl URL] [-Scratch DIR] [-Index]

  W5's installer build calls this (it builds nothing else about the kernel) and puts DIR into the installer; installing then runs
  `python -m printerpilot_hub.cad.kernel_pack install <that folder>`, which copies it to <data dir>\cad-venv, checks every file
  against the index, starts the kernel from the staging folder, and only then renames it into place.

  -Into     the folder to create. It must not exist. It becomes what the installer later copies to <data dir>\cad-venv.
  -Scratch  the build folder the result lives in, so step 5 can prove nothing recorded it (default: the parent of -Into).
  -Index    also write the pack's file index (.pack\files.json). The Mac build indexes AFTER signing, because signing rewrites bytes;
            there is no signing here, so W5 may index it itself at the end (same command) or pass this switch.
  -SourceUrl  only decides what the written source offer in LICENCES\SOURCES.md says. Contacts nothing.

  Layout: python-build-standalone puts python.exe at the TOP of the folder (Lib\site-packages beneath it); the hub finds it there
  (cad/interpreter.py, cad/kernel_pack.py). The kernel is installed from requirements-cad-windows.lock ONLY, by hash, into this
  tree's own interpreter. NEVER alongside requirements.txt (the two once disagreed on Pillow).

  Publishes nothing, signs nothing. Needs the network (uv fetches Python and the hash-pinned wheels) and `uv` on PATH.
  Every Python step runs on the kernel's OWN interpreter, never on whatever `python` the PATH offers.
#>
param(
  [Parameter(Mandatory = $true)][string]$Into,
  [string]$SourceUrl = "",
  [string]$Scratch = "",
  [switch]$Index
)
$ErrorActionPreference = "Stop"
$Here = $PSScriptRoot
$Hub = Split-Path $Here -Parent
$PySeries = "3.11"
function Log($m) { Write-Host "== kernel: $m" }
function Run($exe, [string[]]$a) {
  & $exe @a
  if ($LASTEXITCODE -ne 0) { throw "FAILED ($LASTEXITCODE): $exe $($a -join ' ')" }
}

if (Test-Path $Into) { Write-Host "$Into already exists"; exit 2 }
if (-not $Scratch) { $Scratch = Split-Path ([IO.Path]::GetFullPath($Into)) -Parent }
$Into = [IO.Path]::GetFullPath($Into)

Log "1. relocatable Python $PySeries"
Run uv @("python", "install", $PySeries)
$pybin = (& uv python find --managed-python $PySeries | Select-Object -Last 1).Trim()
if (-not (Test-Path $pybin)) { throw "uv did not find a managed Python $PySeries" }
$pysrc = Split-Path $pybin -Parent
if (-not (Test-Path (Join-Path $pysrc "python.exe"))) { throw "$pysrc has no python.exe at its top: not the layout this builder expects" }
Copy-Item -Recurse -Force $pysrc $Into
$py = Join-Path $Into "python.exe"
$pyv = (& $py -c "import platform;print(platform.python_version())").Trim()
# What a kernel never uses: Tk, tests, docs, headers, import libraries, package management.
foreach ($rel in @("tcl", "include", "libs", "Lib\test", "Lib\idlelib", "Lib\tkinter", "Lib\turtledemo", "Lib\ensurepip", "Lib\lib2to3",
                   "DLLs\_tkinter.pyd", "DLLs\tcl86t.dll", "DLLs\tk86t.dll", "Scripts", "Lib\EXTERNALLY-MANAGED")) {
  $p = Join-Path $Into $rel
  if (Test-Path $p) { Remove-Item -Recurse -Force $p }
}
$site = Join-Path $Into "Lib\site-packages"
foreach ($pat in @("pip", "pip-*", "setuptools", "setuptools-*", "pkg_resources", "_distutils_hack", "distutils-precedence.pth")) {
  Get-ChildItem -Path $site -Filter $pat -Force -ErrorAction SilentlyContinue | Remove-Item -Recurse -Force
}
Get-ChildItem -Path $Into -Recurse -Directory -Filter "__pycache__" -Force | Remove-Item -Recurse -Force

Log "2. the kernel's libraries (pinned by hash: requirements-cad-windows.lock; never requirements.txt)"
Run uv @("pip", "install", "--python", $py, "--target", $site, "--only-binary", ":all:", "--require-hashes",
         "-r", (Join-Path $Hub "requirements-cad-windows.lock"))
$bindir = Join-Path $site "bin"
if (Test-Path $bindir) { Remove-Item -Recurse -Force $bindir }
# Test suites of third-party packages: never imported by the kernel. (The cad suite, run against a kernel built this way, is the proof.)
Get-ChildItem -Path $site -Recurse -Directory -Force | Where-Object { $_.Name -in @("tests", "test") } |
  Sort-Object { $_.FullName.Length } -Descending | ForEach-Object { if (Test-Path $_.FullName) { Remove-Item -Recurse -Force $_.FullName } }

Log "3. licence material"
$licArgs = @("-I", "-B", (Join-Path $Here "kernel_pack_licences.py"), $Into)
if ($SourceUrl) { $licArgs += @("--source-url", $SourceUrl) }
Run $py $licArgs

Log "4. compile every module NOW (the sandbox runs with bytecode writing OFF, so anything uncompiled recompiles on every design)"
# unchecked-hash, not the default timestamp kind: see build_cad_kernel.sh. -B so the check below is not undone by our own run.
$t0 = Get-Date
Run $py @("-B", "-m", "compileall", "-q", "-f", "-j", "0", "--invalidation-mode", "unchecked-hash", (Join-Path $Into "Lib"))
$pyc = (Get-ChildItem -Recurse -File -Filter "*.pyc" $Into | Measure-Object).Count
Write-Host ("compiled in {0:N0} s; {1} .pyc files" -f ((Get-Date) - $t0).TotalSeconds, $pyc)
& $py -I -B (Join-Path $Here "kernel_pack_check_pyc.py") (Join-Path $Into "Lib") $PySeries
if ($LASTEXITCODE -ne 0) { throw "FAIL: modules without bytecode" }

Log "5. nothing may remember where it was built"
$probe = @'
import os, sys
root, scratch = sys.argv[1], sys.argv[2].replace("/", "\\").rstrip("\\") + "\\"
bad = []
for d, _dirs, files in os.walk(root):
    if os.path.basename(d) == "LICENCES" or "LICENCES" in d.split(os.sep):
        continue
    for f in files:
        if f.endswith((".pyc", ".pyd", ".dll", ".exe", ".so", ".png", ".jpg", ".ttf", ".otf", ".bin", ".npy", ".npz", ".gz", ".zip")):
            continue
        p = os.path.join(d, f)
        try:
            data = open(p, "rb").read()
        except OSError:
            continue
        if b"\0" in data[:4096]:
            continue
        if scratch.encode() in data or scratch.replace("\\", "/").encode() in data:
            bad.append(p)
            if len(bad) >= 3:
                break
print("\n".join(bad))
sys.exit(1 if bad else 0)
'@
$probeFile = Join-Path ([IO.Path]::GetTempPath()) ("pp-nomem-" + [guid]::NewGuid().ToString("N") + ".py")
Set-Content -Path $probeFile -Value $probe -Encoding utf8
try {
  & $py -I -B $probeFile $Into $Scratch
  if ($LASTEXITCODE -ne 0) { throw "FAIL: files above contain the build directory, so the kernel would not be relocatable" }
} finally { Remove-Item -Force $probeFile -ErrorAction SilentlyContinue }

Log "6. it must start from where it was built, using only itself"
$start = @"
import sys, os, build123d as bd, trimesh, manifold3d
assert os.path.realpath(bd.__file__).startswith(os.path.realpath(r'$Into') + os.sep), bd.__file__
print('kernel', bd.__version__, 'python $pyv, box volume', bd.Box(10, 20, 30).volume)
"@
Run $py @("-I", "-B", "-c", $start)

if ($Index) {
  Log "7. index (the file list the installer checks every copied file against)"
  $env:PYTHONPATH = $Hub
  try { Run $py @("-B", "-s", "-m", "printerpilot_hub.cad.kernel_pack", "index", $Into) } finally { Remove-Item Env:PYTHONPATH -ErrorAction SilentlyContinue }
}
$mb = [math]::Round(((Get-ChildItem -Recurse -File $Into | Measure-Object Length -Sum).Sum) / 1MB)
Write-Host "built: $Into ($mb MB unpacked)"
