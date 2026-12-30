#!/bin/bash
# Build the design KERNEL that the Mac installer bundles: a self-contained tree (relocatable Python + build123d/OCCT + the mesh
# tools + licence material), bytecode already compiled. Called by build_app.sh, which signs and indexes it and puts it in the app.
#
# Usage: hub/installer/build_cad_kernel.sh --into DIR [--source-url URL] [--scratch DIR]
#
# --scratch is the build folder the result lives in, so step 5 can prove nothing recorded it. DIR must not exist; it becomes the folder the installer later copies to <data dir>/cad-venv. This script publishes nothing,
# signs nothing and indexes nothing (the index must be taken AFTER signing, which changes the bytes: build_app.sh does both).
# --source-url only decides what the written source offer in LICENCES/SOURCES.md says; it contacts nothing.
#
# Interpreter: every Python step here runs on the kernel's OWN interpreter ($ROOT/bin/python3, the pinned python-build-standalone
# $PY_SERIES), never on whatever `python3` the PATH offers: that differs between machines. Both helper scripts are stdlib-only.
# Needs network (uv fetches a relocatable Python and the hash-pinned wheels). arm64 macOS only.
# Install requirements-cad.lock ONLY, into this tree's own interpreter. NEVER alongside requirements.txt: the kernel is its
# own hash-pinned environment (the two files once disagreed on Pillow, 11.1.0 against >=12.2, and failed to resolve).
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
HUB="$(cd "$HERE/.." && pwd)"
PY_SERIES="3.11"
ROOT=""; SOURCE_URL=""; SCRATCH=""
while [ $# -gt 0 ]; do case "$1" in
  --into) ROOT="$2"; shift 2;; --source-url) SOURCE_URL="$2"; shift 2;; --scratch) SCRATCH="$2"; shift 2;; *) echo "unknown arg $1"; exit 2;; esac; done
[ -n "$ROOT" ] || { echo "--into DIR is required"; exit 2; }
[ ! -e "$ROOT" ] || { echo "$ROOT already exists"; exit 2; }
SCRATCH="${SCRATCH:-$(dirname "$ROOT")}"     # the build folder: nothing may remember it (checked in step 5)
LOG() { echo "== kernel: $*"; }

LOG "1. relocatable Python $PY_SERIES"
uv python install "$PY_SERIES" >/dev/null
PYBIN="$(uv python find --managed-python "$PY_SERIES")"
PYSRC="$(cd "$(dirname "$PYBIN")/.." && pwd -P)"
cp -R "$PYSRC" "$ROOT"
PYV="$("$ROOT/bin/python3" -c 'import platform;print(platform.python_version())')"
# What a kernel never uses: Tk, tests, docs, headers, package-management, the stdlib's test suite.
rm -rf "$ROOT/lib/tcl"* "$ROOT/lib/tk"* "$ROOT/lib/itcl"* "$ROOT/lib/thread"* "$ROOT/share" "$ROOT/include" "$ROOT/lib/pkgconfig" "$ROOT/BUILD"
rm -rf "$ROOT/lib/python$PY_SERIES"/{tkinter,idlelib,turtledemo,test,ensurepip,lib2to3,config-*}
rm -rf "$ROOT/lib/python$PY_SERIES/site-packages"/{pip,pip-*,setuptools,setuptools-*,pkg_resources,_distutils_hack,distutils-precedence.pth}
rm -f "$ROOT"/bin/{2to3*,idle*,pip*,pydoc*,python*-config}
rm -f "$ROOT/lib/python$PY_SERIES/EXTERNALLY-MANAGED"
find "$ROOT" -name '*.a' -delete
find "$ROOT" -name __pycache__ -type d -prune -exec rm -rf {} +
[ -x "$ROOT/bin/python" ] || ln -s python3 "$ROOT/bin/python"

LOG "2. the kernel's libraries (pinned by hash: requirements-cad.lock; never requirements.txt)"
SITE="$ROOT/lib/python$PY_SERIES/site-packages"
uv pip install --python "$ROOT/bin/python3" --target "$SITE" --only-binary :all: --require-hashes -r "$HUB/requirements-cad.lock" >/dev/null
rm -rf "$SITE/bin"
# Test suites of third-party packages: never imported by the kernel. (The cad suite, run against a kernel built this way, is the proof.)
find "$SITE" -type d \( -name tests -o -name test \) -prune -exec rm -rf {} +

LOG "3. licence material"
"$ROOT/bin/python3" -I -B "$HERE/kernel_pack_licences.py" "$ROOT" ${SOURCE_URL:+--source-url "$SOURCE_URL"}

LOG "4. compile every module NOW (the sandbox runs with bytecode writing OFF, so anything uncompiled recompiles on every design)"
# unchecked-hash, not the default timestamp kind: a timestamp pyc is only valid while its source still has the modification time it
# was compiled against, and copying into the app, the disk image and the customer's data folder does not promise that. Measured:
# with timestamp pycs, 5,000+ files were invalid on arrival. The tree is sealed and verified by hash, so nothing can change a source
# behind its bytecode's back. -f because Python writes timestamp pycs for the modules it imports to start compileall itself
# (encodings) and compileall skips a pyc it thinks is current; -B so the check below is not undone by our own run.
T0=$(date +%s)
"$ROOT/bin/python3" -B -m compileall -q -f -j 0 --invalidation-mode unchecked-hash "$ROOT/lib/python$PY_SERIES" >/dev/null
echo "compiled in $(( $(date +%s) - T0 )) s; $(find "$ROOT" -name '*.pyc' | wc -l | tr -d ' ') .pyc files"
"$ROOT/bin/python3" -I -B "$HERE/kernel_pack_check_pyc.py" "$ROOT/lib/python$PY_SERIES" "$PY_SERIES" || { echo "FAIL: modules without bytecode"; exit 1; }

LOG "5. nothing may remember where it was built"
if grep -rIlF --exclude='*.pyc' --exclude-dir=LICENCES "$SCRATCH/" "$ROOT" | head -3 | grep .; then
  echo "FAIL: files above contain the build directory, so the kernel would not be relocatable"; exit 1
fi

LOG "6. it must start from where it was built, using only itself"
"$ROOT/bin/python3" -I -B -c "
import sys, os, build123d as bd, trimesh, manifold3d
assert os.path.realpath(bd.__file__).startswith(os.path.realpath('$ROOT')+os.sep), bd.__file__
print('kernel', bd.__version__, 'python $PYV, box volume', bd.Box(10,20,30).volume)"
echo "built: $ROOT ($(du -sh "$ROOT" | cut -f1) unpacked)"
