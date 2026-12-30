"""Where OrcaSlicer is, which version it is, where it keeps its profiles, and what its exit codes mean on Windows.

Slice W3 of the hub-on-Windows plan. On a Mac none of this runs: ``runner.orca_binary()`` and its neighbours take the Mac
branch they always had and never call in here, so the Mac is the same bytes of behaviour as before. The Windows branch is
chosen by ``hostos.platform_name()``, so a Mac test can ask what Windows would do.

ORCA IS DETECTED, NOT BUNDLED, as on the Mac. The order, first match wins:

  1. ``PRINTERPILOT_ORCA_BIN`` -- the operator's word. If it names a file that is not there, that is the answer (a refusal
     naming the path), not a cue to look elsewhere: the Mac does the same, and a typo must not silently slice with another Orca.
  2. ``%ProgramFiles%\\OrcaSlicer\\orca-slicer.exe`` (and ``%ProgramW6432%``, the same folder seen from a 32-bit process).
  3. The per-user install, ``%LOCALAPPDATA%\\Programs\\OrcaSlicer\\orca-slicer.exe``.
  4. The Uninstall entries in the registry: an install put somewhere else says so there (``InstallLocation``, else the
     folder of ``DisplayIcon`` / ``UninstallString``). A portable copy has no entry; it needs ``PRINTERPILOT_ORCA_BIN``.

MEASURED ON THE 2.4.2 x64 PORTABLE ZIP (SHA-256 feba3009...), read on a Mac from the downloaded files:

* The program is ``orca-slicer.exe`` at the top of the folder, with ``resources\\`` beside it: ``resources\\profiles`` and
  ``resources\\calib`` are what ``Contents/Resources/{profiles,calib}`` are inside the Mac app.
* THE EXE'S VERSION RESOURCE IS NOT THE VERSION. Its fixed file info says 2.0.0.0 and its FileVersion / ProductVersion strings are
  empty; ``OrcaSlicer.dll`` carries no version resource at all (confirmed on a real Windows run).
* ``--help`` IS NO SOURCE ON WINDOWS. Measured on that run: through a pipe the exe prints only its Mesa/OpenGL start-up lines
  (144 bytes) and none of the help text, so the Mac's ``OrcaSlicer-2.4.2:`` first line never arrives. Nothing in the resources folder
  carries the app version either (the profile files carry their own 02.04.00.xx schema versions).
* WHAT DOES CARRY IT: the first line of Orca's own log file, ``cli mode, Current OrcaSlicer Version 2.4.2``, written even when the
  model cannot be read. So the version is: the installer's registry ``DisplayVersion`` when the exe is the registered one, else
  that log line from a throw-away ``--info`` call (measured on the Mac's 2.4.2; the Windows CI asserts it). If neither gives
  one the answer is None ("unknown"), which every caller handles; it is never guessed.

EXIT CODES. Orca returns NEGATIVE numbers for its own refusals (``return -2``). A POSIX parent sees them modulo 256, which is
where the 251, 254, 232, 239, 238 and 205 in ``runner.py`` come from. Windows hands Python the unsigned 32 bits instead:
``-2`` arrives as 4294967294. ``normalise_exit`` puts those back to the number the Mac shows so every message, every test and
the app agree. A crash is a Windows error number, an NTSTATUS such as 0xC0000005 (3221225477), never -11.
"""
from __future__ import annotations

import logging
import os
import re
import subprocess
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

from .. import hostos

log = logging.getLogger(__name__)

EXE_NAMES = ("orca-slicer.exe", "OrcaSlicer.exe")
INSTALL_FOLDER = "OrcaSlicer"
DOWNLOAD_PAGE = "https://github.com/OrcaSlicer/OrcaSlicer/releases"
PROBE_TIMEOUT_S = 30.0


def on_windows() -> bool:
    return hostos.platform_name() == "win32"


# ---------------------------------------------------------------------------------------------------- locating Orca
@dataclass(frozen=True)
class Located:
    exe: Path
    how: str                              # words: where the answer came from, for the log and the health report
    registry_version: str | None = None   # DisplayVersion of the Uninstall entry this exe belongs to, if it has one


def _env_dirs(environ: Mapping[str, str], names: Iterable[str]) -> list[Path]:
    out: list[Path] = []
    for n in names:
        v = environ.get(n)
        if v and Path(v) not in out:
            out.append(Path(v))
    return out


def standard_dirs(environ: Mapping[str, str] | None = None) -> list[tuple[str, Path]]:
    """[(words, folder)] where the installer puts Orca, in the order they are tried."""
    environ = os.environ if environ is None else environ
    out = [("Program Files", d / INSTALL_FOLDER) for d in _env_dirs(environ, ("ProgramFiles", "ProgramW6432"))]
    out.append(("the per-user install", hostos.local_appdata(environ) / "Programs" / INSTALL_FOLDER))
    return out


def folder_of_command(text: str) -> str:
    """The folder of the program named at the start of a registry command: ``"C:\\Orca Slicer\\orca-slicer.exe",0`` (a
    DisplayIcon), ``"C:\\Orca Slicer\\uninstall.exe" /S`` or ``C:\\Orca\\uninstall.exe /S`` (an UninstallString). "" if
    there is no program path in it."""
    import ntpath
    m = re.match(r'\s*"([^"]+)"', text) or re.match(r"\s*(.+?\.(?:exe|ico|dll))\b", text, re.I)
    return ntpath.dirname(m.group(1)) if m else ""


def registry_installs() -> list[dict[str, str]]:
    """Orca's Uninstall entries: [{"name", "version", "location"}]. Windows only; ``winreg`` is imported here, never at the
    top. Any failure is an empty list: the registry is the last resort, and a locked or odd key must not stop a slice."""
    try:
        import winreg
    except ImportError:
        return []
    rows: list[dict[str, str]] = []
    base = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"
    for hive, view in ((winreg.HKEY_CURRENT_USER, 0), (winreg.HKEY_LOCAL_MACHINE, winreg.KEY_WOW64_64KEY),
                       (winreg.HKEY_LOCAL_MACHINE, winreg.KEY_WOW64_32KEY)):
        try:
            root = winreg.OpenKey(hive, base, 0, winreg.KEY_READ | view)
        except OSError:
            continue
        with root:
            try:
                n = winreg.QueryInfoKey(root)[0]
            except OSError:
                continue
            for i in range(n):
                try:
                    with winreg.OpenKey(root, winreg.EnumKey(root, i)) as k:
                        def val(name: str) -> str:
                            try:
                                v = winreg.QueryValueEx(k, name)[0]
                            except OSError:
                                return ""
                            return v if isinstance(v, str) else ""
                        name = val("DisplayName")
                        if not name.lower().startswith("orcaslicer"):
                            continue
                        loc = val("InstallLocation")
                        if not loc:
                            for src in (val("DisplayIcon"), val("UninstallString")):
                                loc = folder_of_command(src)
                                if loc:
                                    break
                        rows.append({"name": name, "version": val("DisplayVersion"), "location": loc})
                except OSError:
                    continue
    return rows


def _exe_in(folder: Path, is_file: Callable[[Path], bool]) -> Path | None:
    for n in EXE_NAMES:
        p = folder / n
        if is_file(p):
            return p
    return None


def locate_windows(environ: Mapping[str, str] | None = None, *,
                   registry: Callable[[], list[dict[str, str]]] | None = None,
                   is_file: Callable[[Path], bool] = os.path.isfile) -> Located | None:
    """Orca on this Windows computer, or None. See the module docstring for the order."""
    environ = os.environ if environ is None else environ
    explicit = environ.get("PRINTERPILOT_ORCA_BIN")
    reg: list[dict[str, str]] | None = None

    def rows() -> list[dict[str, str]]:
        nonlocal reg
        if reg is None:
            try:
                reg = list((registry or registry_installs)())
            except Exception as e:                                  # noqa: BLE001 - the last resort must not raise
                log.info("could not read the Uninstall registry entries: %s", e)
                reg = []
        return reg

    def version_for(folder: Path) -> str | None:
        for r in rows():
            if r.get("location") and _same_folder(Path(r["location"]), folder) and r.get("version"):
                return r["version"]
        return None

    if explicit:
        p = Path(explicit)
        return Located(p, "PRINTERPILOT_ORCA_BIN", version_for(p.parent))
    for how, folder in standard_dirs(environ):
        exe = _exe_in(folder, is_file)
        if exe is not None:
            return Located(exe, how, version_for(folder))
    for r in rows():
        loc = r.get("location")
        exe = _exe_in(Path(loc), is_file) if loc else None
        if exe is not None:
            return Located(exe, "the Windows list of installed programs", r.get("version") or None)
    return None


def _same_folder(a: Path, b: Path) -> bool:
    def norm(p: Path) -> str:
        return os.path.normcase(os.path.normpath(str(p)))
    return norm(a) == norm(b)


def default_windows_binary(environ: Mapping[str, str] | None = None, **kw: Any) -> str:
    """What ``runner.orca_binary()`` answers on Windows with no ``PRINTERPILOT_ORCA_BIN``: the located exe, else the standard
    Program Files path, so a refusal names a real place to look rather than a Mac path."""
    found = locate_windows(environ, **kw)
    if found is not None:
        return str(found.exe)
    return str(standard_dirs(environ)[0][1] / EXE_NAMES[0])


def not_found_message(binary: str) -> str:
    """The refusal for a binary that is not there. The Mac's sentence is unchanged; Windows gets one that says what to install."""
    from . import orca_choice
    want = orca_choice.active().version
    if not on_windows():
        return f"OrcaSlicer was not found at {binary}."
    return (f"OrcaSlicer was not found at {binary}. PrinterPilot slices with OrcaSlicer, which has to be installed on this "
            f"PC first: download the Windows installer for OrcaSlicer {want} from {DOWNLOAD_PAGE}, run it, then try again. "
            "If you keep it somewhere else, set PRINTERPILOT_ORCA_BIN to the full path of orca-slicer.exe.")


# ------------------------------------------------------------------------------------------ where it keeps its things
def resources_dir(binary: str | os.PathLike[str]) -> Path:
    """``<folder of orca-slicer.exe>\\resources``. (The Mac's is two levels up, ``Contents/Resources``; its callers keep that.)"""
    return Path(binary).resolve().parent / "resources"


def profiles_root(binary: str | os.PathLike[str]) -> Path:
    return resources_dir(binary) / "profiles"


def calib_root(binary: str | os.PathLike[str]) -> Path:
    return resources_dir(binary) / "calib"


def app_folder(binary: str | os.PathLike[str]) -> Path:
    return Path(binary).parent


# ------------------------------------------------------------------------------------------------------- the version
LOG_VERSION_RE = re.compile(r"Current OrcaSlicer Version (\d+(?:\.\d+){1,3}[0-9A-Za-z.+\-]*)")
_version_cache: dict[tuple[str, int, int], str | None] = {}


def version_from_log(text: str) -> str | None:
    """``cli mode, Current OrcaSlicer Version 2.4.2`` (the first line of Orca's own log, measured on 2.4.2) -> ``2.4.2``."""
    m = LOG_VERSION_RE.search((text or "")[:4096])
    return m.group(1) if m else None


def read_version(exe: str | os.PathLike[str], registry_version: str | None = None, *,
                 run: Callable[..., Any] | None = None) -> str | None:
    """The installed Orca's version, or None when it cannot be told. Never raises. A registry version that belongs to this
    exe wins (no process to start); otherwise Orca is asked (``--info`` on a tiny model, version read off its log), once per exe file (cached by its size and mtime)."""
    if registry_version:
        return registry_version
    p = Path(exe)
    try:
        st = p.stat()
    except OSError:
        return None
    key = (str(p), st.st_mtime_ns, st.st_size)
    if key in _version_cache:
        return _version_cache[key]
    if _on_event_loop():
        # NEVER START ORCA ON THE EVENT LOOP: the first ask can take up to PROBE_TIMEOUT_S, and every request the hub is serving
        # waits for it. Answer "not known yet" now and read it on a thread, so the next ask (from anywhere) finds it cached.
        _warm_in_background(p, key, run)
        return None
    return _ask_orca(p, key, run)


def _on_event_loop() -> bool:
    """True when the calling thread is running an asyncio event loop."""
    import asyncio
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return False
    return True


_warming: set[tuple[str, int, int]] = set()
_warming_lock = threading.Lock()


def _warm_in_background(p: Path, key: tuple[str, int, int], run: Callable[..., Any] | None) -> None:
    with _warming_lock:
        if key in _warming:
            return
        _warming.add(key)

    def work() -> None:
        try:
            _ask_orca(p, key, run)
        finally:
            with _warming_lock:
                _warming.discard(key)
    threading.Thread(target=work, name="orca-version", daemon=True).start()


def _tetrahedron() -> str:
    v = [(0, 0, 0), (10, 0, 0), (0, 10, 0), (0, 0, 10)]
    out = ["solid p"]
    for a, b, c in ((0, 2, 1), (0, 1, 3), (0, 3, 2), (1, 2, 3)):
        out += ["facet normal 0 0 0", "outer loop", *[f"vertex {v[i][0]} {v[i][1]} {v[i][2]}" for i in (a, b, c)], "endloop", "endfacet"]
    return "\n".join([*out, "endsolid p", ""])


_PROBE_STL = _tetrahedron()


def _ask_orca(p: Path, key: tuple[str, int, int], run: Callable[..., Any] | None) -> str | None:
    """Start ``exe --info <tiny model> --logfile <log>`` in a scratch folder and read the version off the log's first line.

    WHAT IS REMEMBERED. A version that was read is cached. So is the answer "Orca ran, wrote a log we could read, and the log
    names no version" (that does not change until the file does). A failure to GET an answer is NOT cached: Orca timing out
    on a busy PC, a virus scanner holding the file as it started, a scratch folder that could not be made, a log that could not
    be read. Remembering "None" for those made one bad minute mean "unknown" until the hub restarted (the W3 nit); now the next
    ask tries again."""
    import tempfile
    run = run or hostos.run
    ver: str | None = None
    answered = False
    try:
        with tempfile.TemporaryDirectory(prefix="pp-orca-version-") as d:
            model, logf = Path(d) / "probe.stl", Path(d) / "probe.log"
            model.write_text(_PROBE_STL, encoding="ascii")
            run([str(p), "--info", str(model), "--logfile", str(logf), "--debug", "3"], capture_output=True, timeout=PROBE_TIMEOUT_S,
                stdin=subprocess.DEVNULL, cwd=d)
            try:
                ver = version_from_log(logf.read_text(encoding="utf-8", errors="replace"))
                answered = True
            except OSError:
                ver = None
    except Exception as e:                                         # noqa: BLE001 - "could not tell" is an answer, not a crash
        log.info("could not ask %s for its version: %s", p, e)
    if ver is not None or answered:
        _version_cache[key] = ver
    return ver


def installed_version(folder: Path, environ: Mapping[str, str] | None = None, **kw: Any) -> str | None:
    """Windows: the version of the Orca installed in ``folder`` (the app folder the manifest looks at); None when there is no
    Orca there. Another folder's Orca is never answered for it."""
    exe = _exe_in(Path(folder), os.path.isfile)
    if exe is None:
        explicit = (os.environ if environ is None else environ).get("PRINTERPILOT_ORCA_BIN")
        if explicit and _same_folder(Path(explicit).parent, Path(folder)) and os.path.isfile(explicit):
            exe = Path(explicit)            # a differently named exe, set by hand
    if exe is None:
        return None
    found = locate_windows(environ, **kw.pop("locate", {}))
    reg = found.registry_version if found is not None and _same_folder(found.exe.parent, exe.parent) else None
    return read_version(exe, reg, **kw)


# ---------------------------------------------------------------------------------------------------------- exit codes
# Windows errors a crashed or unstartable program leaves as its exit code (NTSTATUS), with what they mean in words.
CRASH_CODES: dict[int, str] = {
    0xC0000005: "an access violation: the program touched memory it should not have",
    0xC000001D: "an illegal instruction: the program used a processor feature this PC does not have",
    0xC0000094: "a division by zero inside the program",
    0xC00000FD: "a stack overflow inside the program",
    0xC0000374: "heap corruption inside the program",
    0xC0000409: "the program stopped itself after detecting memory damage",
}
# Programs that never got as far as running: a library they need is missing or would not load.
NO_START_CODES: dict[int, str] = {
    0xC0000135: "a library OrcaSlicer needs was not found",
    0xC000007B: "a library OrcaSlicer needs is the wrong kind for this PC",
    0xC0000142: "a library OrcaSlicer needs would not start",
}


def normalise_exit(code: int | None) -> int | None:
    """Windows exit code -> the number the Mac shows. ``-2`` (4294967294, or -2 itself) -> 254, ``-5`` -> 251: Orca's own refusals
    keep their one number on both systems. An NTSTATUS (0xC0000005 and the like) is kept, UNSIGNED, so a crash reads
    3221225477 whether the caller saw it signed or not. Anything else (0, 1, 3 ...) is unchanged."""
    if code is None:
        return None
    c = code & 0xFFFFFFFF
    if c >> 8 == 0xFFFFFF:
        return c & 0xFF
    if c >= 0xC0000000:
        return c
    return code


def exit_phrase(code: int | None) -> str:
    """"exit code N" as the Mac has always said it; on Windows an NTSTATUS is shown as the Windows error it is."""
    if code is not None and on_windows():
        c = normalise_exit(code)
        if c is not None and (c in CRASH_CODES or c in NO_START_CODES):
            return f"Windows error 0x{c:08X}"
    return f"exit code {code}" if code is not None else "no exit code"


def crash_sentence(code: int | None) -> str | None:
    """On Windows, a plain sentence for a crash or an Orca that would not start; None for anything else (and always None
    off Windows, where the Mac's wording stands)."""
    if code is None or not on_windows():
        return None
    c = normalise_exit(code)
    if c in CRASH_CODES:
        return (f"OrcaSlicer crashed (Windows error 0x{c:08X}, {CRASH_CODES[c]}). Nothing was sliced. "
                "Orca's own output, if it printed any, is attached unmodified.")
    if c in NO_START_CODES:
        return (f"OrcaSlicer could not start (Windows error 0x{c:08X}: {NO_START_CODES[c]}). Reinstall OrcaSlicer, and if "
                "that does not help install the Microsoft Visual C++ Redistributable (x64) from Microsoft. "
                "Orca's own output, if it printed any, is attached unmodified.")
    return None
