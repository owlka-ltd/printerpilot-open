"""The design engine's KERNEL: how a customer's Mac gets a working geometry kernel without anyone typing a command.

THE PROBLEM. The kernel (build123d on OCCT, plus the mesh tools) is ~700 MB and cannot share the hub's environment
(Pillow pins conflict), so it lives in its own interpreter at ``<data dir>/cad-venv`` (``interpreter.py`` looks there).

THE ROUTE (decided by: bundle it, do not download it). The Mac installer carries a complete, self-contained kernel (its own
relocatable Python + every library, bytecode already compiled, every file indexed with its SHA-256) next to the program, the same way
it already carries the hub's Python. Installing the app places it at ``<data dir>/cad-venv`` by running ``python -m
printerpilot_hub.cad.kernel_pack install <bundled folder>``. Nothing is downloaded and nothing is pip-installed on the customer's
Mac; the bundle is covered by the notarised app's signature, so no separate hash needs to travel beside it.

NOTHING IS HALF-INSTALLED. The bundle is copied into a STAGING directory, every file is checked against the bundle's own
index (this catches a damaged copy or a damaged disk image), and a real kernel is started from the staging directory and asked
to build a box. Only then is the staging directory renamed to ``cad-venv`` (one rename, so the conventional path holds a whole
kernel or nothing). Any failure removes the staging directory and leaves an existing ``cad-venv`` exactly as it was.

WHAT THIS NEVER DOES. It never touches a ``cad-venv`` that has no receipt (a developer's hand-made environment: the one on the
user's Mac is exactly that), and it never tells a customer to run anything.

The module is stdlib-only, because the pack builder and the installer run it too (``python -m printerpilot_hub.cad.kernel_pack --help``).
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import platform
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from .. import hostos, paths
from . import schema

_log = logging.getLogger(__name__)

META_DIR = ".pack"
INDEX_REL = f"{META_DIR}/files.json"
RECEIPT_REL = f"{META_DIR}/receipt.json"
SPACE_MARGIN_BYTES = 300 * 1024 * 1024
CHUNK = 1024 * 1024
# The first start of a freshly written kernel is SLOW for a reason that is the operating system's, not ours: macOS's malware
# scanner (XprotectService) looks over every new program file the first time it is loaded. Measured on an M-series Mac: 36 to
# 48 s, the same with or without precompiled bytecode, and it recurs for any NEW copy of the same bytes (a copy of a warm tree
# is cold again) but NOT for a rename (a renamed warm tree stayed warm). So the install pays it here, inside the "testing" step
# and before the switch-on rename, and the customer's first design is fast. The timeout is generous because a Mac running other
# security software can be several times slower.
SMOKE_TIMEOUT_S = 900.0

_SMOKE = r"""
import sys
import build123d as bd
import trimesh, manifold3d, lxml.etree, networkx
want = sys.argv[2]
assert bd.__version__ == want, f"kernel is {bd.__version__}, wanted {want}"
import os
here = os.path.realpath(sys.argv[1])
assert os.path.realpath(bd.__file__).startswith(here + os.sep), f"kernel was found outside the pack: {bd.__file__}"
b = bd.Box(10, 20, 30)
assert abs(b.volume - 6000.0) < 1e-6, b.volume
print("OK", bd.__version__)
"""


class PackError(Exception):
    """An install step failed. ``reason`` is one plain sentence for a customer; ``detail`` is for the log only."""

    def __init__(self, reason: str, detail: str = "", kind: str = "failed"):
        super().__init__(reason)
        self.reason, self.detail, self.kind = reason, detail, kind


# ------------------------------------------------------------------------------------------------ locations
def venv_dir() -> Path:
    return paths.data_dir() / "cad-venv"


def _sibling(suffix: str) -> Path:
    return paths.data_dir() / f"cad-venv.{suffix}"


def staging_dir() -> Path:
    return _sibling("installing")


def replaced_dir() -> Path:
    return _sibling("replaced")


def _windows() -> bool:
    """Windows layout and rules. Behind a function so a test on a Mac can ask what the Windows branch would do."""
    return sys.platform == "win32"


def _python_in(root: Path) -> Path:
    if _windows():
        return _windows_python(root)
    return root / "bin" / "python3" if (root / "bin" / "python3").exists() else root / "bin" / "python"


def _windows_python(root: Path) -> Path:
    """The pack is a python-build-standalone tree, which keeps ``python.exe`` at the top; a venv made by hand keeps it in
    ``Scripts``. Whichever exists; with neither, the pack's own place (so the message names the right file)."""
    for rel in ("python.exe", "Scripts/python.exe"):
        if (root / rel).exists():
            return root / rel
    return root / "python.exe"


def _venv_python(root: Path) -> Path:
    """The interpreter ``disk_state`` judges (the Mac's name is ``bin/python``: the pack makes it a link to python3)."""
    return _windows_python(root) if _windows() else root / "bin" / "python"


def platform_ok() -> bool:
    if _windows():
        return platform.machine().upper() in ("AMD64", "X86_64")
    return sys.platform == "darwin" and platform.machine() == "arm64"


def _unsupported_text() -> str:
    return ("The design tools are only built for 64-bit Windows PCs (Intel or AMD)." if _windows()
            else "The design tools are only built for Apple-silicon Macs.")


# ------------------------------------------------------------------------------------------------ the file index
def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(CHUNK)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def build_index(root: Path) -> dict[str, Any]:
    """Every file and symlink under ``root`` (except the pack's own receipt and index), with size and SHA-256."""
    files, links = [], []
    skip = {INDEX_REL, RECEIPT_REL}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        for name in sorted(filenames + [d for d in dirnames if os.path.islink(os.path.join(dirpath, d))]):
            full = Path(dirpath, name)
            rel = full.relative_to(root).as_posix()
            if rel in skip:
                continue
            if full.is_symlink():
                links.append({"p": rel, "l": os.readlink(full)})
            elif full.is_file():
                files.append({"p": rel, "s": full.stat().st_size, "h": _sha256_file(full)})
    return {"version": 1, "files": files, "links": links}


def write_index(root: Path) -> dict[str, Any]:
    idx = build_index(root)
    (root / META_DIR).mkdir(exist_ok=True)
    (root / INDEX_REL).write_text(json.dumps(idx, separators=(",", ":")), encoding="utf-8")
    return idx


def _read_index(root: Path) -> dict[str, Any]:
    try:
        idx = json.loads((root / INDEX_REL).read_text(encoding="utf-8"))
        assert idx["version"] == 1 and isinstance(idx["files"], list) and isinstance(idx["links"], list)
        return idx
    except (OSError, ValueError, KeyError, AssertionError):
        raise PackError("The design tools on this Mac are incomplete.", f"{root}: no readable file index", "damaged") from None


def check_tree(root: Path, *, deep: bool, limit: int = 5) -> list[str]:
    """-> the first few problems found ([] when the tree matches its index). Quick = every file exists with the right
    size (tens of thousands of stat calls); deep = also the SHA-256 of every file (a few seconds)."""
    try:
        idx = _read_index(root)
    except PackError as e:
        return [e.detail or e.reason]
    bad: list[str] = []
    for ent in idx["files"]:
        p = root / ent["p"]
        try:
            st = p.lstat()
            if not p.is_file() or p.is_symlink() or st.st_size != ent["s"]:
                bad.append(f"{ent['p']}: wrong size or not a file")
            elif deep and _sha256_file(p) != ent["h"]:
                bad.append(f"{ent['p']}: contents differ")
        except OSError:
            bad.append(f"{ent['p']}: missing")
        if len(bad) >= limit:
            return bad
    for ent in idx["links"]:
        p = root / ent["p"]
        try:
            if not p.is_symlink() or os.readlink(p) != ent["l"]:
                bad.append(f"{ent['p']}: link differs")
        except OSError:
            bad.append(f"{ent['p']}: link missing")
        if len(bad) >= limit:
            break
    return bad


# ------------------------------------------------------------------------------------------------ what is on disk
def read_receipt(root: Path | None = None) -> dict[str, Any] | None:
    try:
        return json.loads(((root or venv_dir()) / RECEIPT_REL).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


_quick_cache: dict[str, tuple[float, bool]] = {}
QUICK_TTL_S = 300.0                 # the check stats ~19k files (0.2-0.5 s) and runs on the hub's event loop: not on every health poll


def _quick_ok(root: Path) -> bool:
    key = str(root)
    now = time.monotonic()
    hit = _quick_cache.get(key)
    if hit and now - hit[0] < QUICK_TTL_S:
        return hit[1]
    ok = not check_tree(root, deep=False, limit=1)
    _quick_cache[key] = (now, ok)
    return ok


def forget_cache() -> None:
    _quick_cache.clear()


def disk_state() -> str:
    """'absent' | 'hand' (a kernel set up by hand: trusted as is) | 'ready' | 'outdated' (ours, for another kernel version)
    | 'damaged' (ours, but files are missing) | 'broken_hand' (hand-made and cannot be started). """
    root = venv_dir()
    py = _venv_python(root)
    if not root.exists():
        return "absent"
    rec = read_receipt(root)
    runnable = py.is_file() and os.access(py, os.X_OK)
    if rec is None:
        if (root / META_DIR).exists():              # ours (it has the pack's metadata folder) but the receipt is gone: damaged, repairable
            return "damaged"
        if not any(root.iterdir()):                 # an empty folder is nobody's environment
            return "absent"
        return "hand" if runnable else "broken_hand"
    if rec.get("kernel") != schema.KERNEL_PIN:
        return "outdated"
    return "ready" if runnable and _quick_ok(root) else "damaged"


def conventional_usable() -> bool:
    """For ``interpreter.resolve``: may the interpreter at the conventional path be used? A hand-made environment always
    (the developer's business); one of ours only while it is whole and for the kernel version this release was tested with."""
    return disk_state() in ("hand", "ready")


def hub_env_kernel_version() -> str | None:
    """The build123d installed in the HUB's own environment (a developer's hub, never a customer's), or None."""
    from importlib import metadata
    try:
        return metadata.version("build123d")
    except metadata.PackageNotFoundError:
        return None


_version_cache: dict[str, str | None] = {}


def kernel_version_at(python: str) -> str | None:
    """The build123d version installed for ``python``. First from package metadata beside it, WITHOUT starting it (starting costs
    seconds and hundreds of MB); if the layout is not one we recognise, by asking the interpreter ONCE (cached). None = cannot tell."""
    roots = [Path(python).parent.parent]
    if _windows():
        roots.insert(0, Path(python).parent)        # the pack keeps python.exe at its top; a hand-made venv keeps it in Scripts
    try:
        for root in roots:
            for pattern in ("lib/python3*/site-packages", "Lib/site-packages"):
                for sp in sorted(root.glob(pattern)):
                    for d in sp.glob("build123d-*.dist-info"):
                        return d.name[len("build123d-"):-len(".dist-info")]
    except OSError:
        pass
    if python not in _version_cache:
        try:
            p = subprocess.run([python, "-I", "-c", "from importlib.metadata import version;print(version('build123d'))"],
                               capture_output=True, text=True, timeout=20)
            _version_cache[python] = p.stdout.strip() or None if p.returncode == 0 else None
        except (OSError, subprocess.SubprocessError):
            _version_cache[python] = None
    return _version_cache[python]


# ------------------------------------------------------------------------------------------------ install from the bundle
def _free_bytes(path: Path) -> int:
    p = path
    while not p.exists() and p.parent != p:
        p = p.parent
    return shutil.disk_usage(p).free


def bundle_id(source: Path) -> str:
    """Which build of the kernel a bundled folder is: the SHA-256 of its file index (which lists every file's own SHA-256)."""
    try:
        return _sha256_file(source / INDEX_REL)
    except OSError:
        raise PackError("This copy of PrinterPilot's installer is incomplete: the design tools are missing from it.",
                        f"{source}: no file index", "damaged") from None


def smoke_test(root: Path, kernel: str, timeout_s: float = SMOKE_TIMEOUT_S) -> None:
    """Start the pack's OWN interpreter and have it build a box. It must not change the tree it tests: ``-B`` (no bytecode
    written; ``-I`` would ignore PYTHONDONTWRITEBYTECODE, which is how an earlier version rewrote 5,000 compiled files while
    "just looking") and a throw-away HOME, so nothing lands inside the kernel."""
    import tempfile
    py = _python_in(root)
    if not (py.is_file() and os.access(py, os.X_OK)):
        raise PackError("The design tools have no engine in them.", f"{py} missing", "damaged")
    with tempfile.TemporaryDirectory(prefix="pp-kernel-smoke-") as home:
        env = {"PATH": "/usr/bin:/bin", "HOME": home, "PYTHONNOUSERSITE": "1", "LANG": "en_US.UTF-8"}
        if _windows():
            sysroot = os.environ.get("SystemRoot") or r"C:\Windows"
            env = {"SystemRoot": sysroot, "PATH": f"{sysroot}\\System32;{sysroot}", "HOME": home, "USERPROFILE": home,
                   "TEMP": home, "TMP": home, "PYTHONNOUSERSITE": "1", "PYTHONUTF8": "1"}
        try:
            p = subprocess.run([str(py), "-I", "-B", "-c", _SMOKE, str(root), kernel], capture_output=True, text=True,
                               timeout=timeout_s, env=env)
        except subprocess.TimeoutExpired:
            raise PackError("The design tools would not start in time on this Mac, so I have not switched them on.",
                            "smoke test timed out") from None
        except OSError as e:
            raise PackError("The design tools would not start on this Mac, so I have not switched them on.", str(e)) from None
    if p.returncode != 0 or not p.stdout.startswith("OK"):
        raise PackError("The design tools would not start on this Mac, so I have not switched them on.",
                        (p.stderr or p.stdout)[-600:])


def _write_receipt(root: Path, bundle: str) -> None:
    (root / META_DIR).mkdir(exist_ok=True)
    (root / RECEIPT_REL).write_text(json.dumps({"kernel": schema.KERNEL_PIN, "bundle_sha256": bundle, "installed_at": int(time.time())}),
                                    encoding="utf-8")


RENAME_PATIENCE_S = 90.0        # a freshly copied 700 MB tree is scanned by the antivirus; a folder with a file open in it cannot be renamed


def _rename_dir(src: Path, dst: Path) -> None:
    """Rename a folder. On Windows ``hostos.rename`` already waits a moment for a sharing violation; a whole kernel that Defender is
    still scanning needs far longer, so keep trying for ``RENAME_PATIENCE_S`` (this runs from the installer, never on the hub's event
    loop). A Mac gets the plain ``os.rename``, exactly as before."""
    if not _windows():
        hostos.rename(src, dst)
        return
    end = time.monotonic() + RENAME_PATIENCE_S
    while True:
        try:
            hostos.rename(src, dst)
            return
        except hostos.FileBusy:
            if time.monotonic() >= end:
                raise
            time.sleep(1.0)


def restore_interrupted() -> None:
    """An install killed between the two renames of an upgrade left the old kernel in ``cad-venv.replaced``. Put it back."""
    if replaced_dir().exists() and not venv_dir().exists():
        try:
            _rename_dir(replaced_dir(), venv_dir())
        except OSError:
            _log.warning("could not restore the previous design tools from %s", replaced_dir())


def _copy_tree(source: Path, into: Path, progress: Callable[[str], None]) -> None:
    """Copy keeping symlinks and permissions. (The bytecode does not depend on modification times: it is compiled as
    unchecked-hash, see build_cad_kernel.sh.) Then clear the download quarantine mark, as
    the installer does for the program: macOS stamps it on files written by a process that was itself downloaded (measured:
    a copy made from a quarantined process carried it), and a kernel that carries it is vetted again file by file."""
    if into.exists():
        hostos.rmtree(into)
    progress("copying")
    try:
        shutil.copytree(source, into, symlinks=True)
        if sys.platform == "darwin" and Path("/usr/bin/xattr").exists():
            subprocess.run(["/usr/bin/xattr", "-cr", str(into)], capture_output=True, timeout=300)
    except (shutil.Error, OSError, subprocess.SubprocessError) as e:
        raise PackError("The design tools could not be copied onto this Mac.", f"{type(e).__name__}: {e}") from None


def install_bundled(source: Path, progress: Callable[[str], None] = lambda phase: None, *,
                    smoke: Callable[[Path, str], None] = smoke_test) -> str:
    """Put the kernel bundled with the installer at ``source`` into ``<data dir>/cad-venv``. Synchronous. Raises PackError, and on
    any failure ``cad-venv`` is exactly as it was. Returns ``"already_current"`` (this very build is installed and whole: nothing
    was copied, which is what makes a hub update that did not change the kernel cost nothing here) or ``"installed"``."""
    restore_interrupted()
    state = disk_state()
    if state in ("hand", "broken_hand"):
        raise PackError("A design engine was set up by hand on this Mac, so I have left it alone.", "cad-venv has no receipt", "blocked")
    if not platform_ok():
        raise PackError(_unsupported_text(), platform.machine(), "unsupported")
    bundle = bundle_id(source)
    idx = _read_index(source)
    if state == "ready":
        rec = read_receipt() or {}
        progress("checking")
        if rec.get("bundle_sha256") == bundle and not check_tree(venv_dir(), deep=True, limit=1):
            return "already_current"
    need = sum(e["s"] for e in idx["files"]) + SPACE_MARGIN_BYTES
    free = _free_bytes(paths.data_dir())
    if free < need:
        raise PackError(f"There is not enough free space on this Mac to set up the design tools: they need about "
                        f"{need / 1e9:.1f} GB free and {free / 1e9:.1f} GB is available.", f"need {need} free {free}", "space")
    stage = staging_dir()
    try:
        _copy_tree(source, stage, progress)
        progress("checking")
        if bundle_id(stage) != bundle:
            raise PackError("The design tools were damaged while being copied, so I threw them away.", "index differs", "damaged")
        bad = check_tree(stage, deep=True)
        if bad:
            raise PackError("The design tools were damaged while being copied, so I threw them away.", "; ".join(bad), "damaged")
        progress("testing")
        smoke(stage, schema.KERNEL_PIN)
        _write_receipt(stage, bundle)
        old = venv_dir()
        if old.exists():                                    # only ever one of OUR kernels (hand-made ones were refused above)
            hostos.rmtree(replaced_dir(), ignore_errors=True)
            _rename_dir(old, replaced_dir())
        try:
            _rename_dir(stage, old)
        except OSError:
            if replaced_dir().exists() and not old.exists():
                _rename_dir(replaced_dir(), old)
            raise
        hostos.rmtree(replaced_dir(), ignore_errors=True)
    except PackError:
        raise
    except OSError as e:
        raise PackError("The design tools could not be put in place on this Mac.", f"{type(e).__name__}: {e}") from None
    finally:
        hostos.rmtree(stage, ignore_errors=True)
    forget_cache()
    return "installed"


# ------------------------------------------------------------------------------------------------ what the app can say
def status() -> dict[str, Any]:
    """What the app (and /v1/health) can show. Every ``message`` is a sentence for a customer: no command, no path."""
    st = disk_state()
    base: dict[str, Any] = {"ready": False, "state": "missing", "message": "", "source": None}
    if st in ("hand", "ready"):
        return {**base, "ready": True, "state": "ready", "source": "hand" if st == "hand" else "pack"}
    if st == "broken_hand":
        return {**base, "state": "blocked", "message": "A design engine was set up by hand on this Mac but it will not start, so I have left it alone."}
    if not platform_ok():
        return {**base, "state": "unsupported", "message": _unsupported_text()}
    again = " Opening the PrinterPilot Hub app again finishes setting them up."
    why = {"outdated": "The design tools on this Mac are for an older version and need updating.",
           "damaged": "The design tools on this Mac are incomplete and need setting up again.",
           }.get(st, "The design tools are not set up on this Mac yet.")
    return {**base, "state": st if st in ("outdated", "damaged") else "missing", "message": why + again}


@dataclass(frozen=True)
class Unavailable:
    reason: str
    fix: str
    state: str


def unavailable() -> Unavailable | None:
    """None when a kernel interpreter exists; otherwise the plain-words reason and what to do."""
    from . import interpreter
    _py, how = interpreter.resolve()
    if how != "fallback":
        return None
    if hub_env_kernel_version() is not None:                        # a hub whose own environment carries the kernel
        return None
    s = status()
    fix = "Nothing is wrong with your model. Everything else in PrinterPilot keeps working, and your Library is untouched."
    return Unavailable(s["message"] or "The design tools are not set up on this Mac yet.", fix, s["state"])


# ------------------------------------------------------------------------------------------------ CLI (builder and installer)
_PHASE_LINE = {"copying": "Copying the design tools...", "checking": "Checking them...",
               "testing": "Checking that they start (the first time, macOS looks over the new files, which can take a minute)..."}


def _main(argv: list[str]) -> int:
    import argparse
    ap = argparse.ArgumentParser(prog="kernel_pack", description="Kernel tools for the pack BUILDER and the INSTALLER (never run by a customer).")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("index").add_argument("root")
    sub.add_parser("verify").add_argument("root")
    sub.add_parser("install").add_argument("source")
    args = ap.parse_args(argv)
    root = Path(getattr(args, "root", None) or getattr(args, "source", "."))
    if args.cmd == "index":
        idx = write_index(root)
        print(json.dumps({"files": len(idx["files"]), "links": len(idx["links"]),
                          "unpacked_bytes": sum(e["s"] for e in idx["files"]), "bundle_sha256": bundle_id(root)}))
    elif args.cmd == "install":
        try:
            outcome = install_bundled(root, lambda phase: print(_PHASE_LINE.get(phase, phase), flush=True))
        except PackError as e:
            print(f"FAILED ({e.kind}): {e.reason}", flush=True)
            if e.detail:
                print(f"detail: {e.detail}", file=sys.stderr, flush=True)
            return 3 if e.kind == "blocked" else 1
        print(f"design tools: {outcome}", flush=True)
    else:
        bad = check_tree(root, deep=True, limit=20)
        print("\n".join(bad) or "OK")
        return 1 if bad else 0
    return 0


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))
