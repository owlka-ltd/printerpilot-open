"""What differs between the operating systems the hub runs on, answered in ONE place.

Windows lacks ``os.nice``, ``os.getloadavg``, ``os.killpg``, ``os.mkfifo`` and ``signal.SIGKILL``. Those are
``AttributeError`` there, not ``OSError``, and the code around them caught ``OSError`` -- so every preview child and
every slice would have died on the first line. Each helper below does what the Mac does where the feature exists and
degrades where it does not, so a call site never asks which OS it is on.

Nothing here imports a Windows-only or POSIX-only module at the top. Each check is "does this OS provide the call",
not "is this Windows", so it behaves the same under test whichever machine runs it.

Slice W1 adds ``make_private``: the 0600 of a Mac file is, on Windows, an access list naming only the signed-in user.

Slice W0 made each call degrade instead of crash. Slice W2 (this file's second half) gives Windows the real thing: every
child the hub starts lives in a Job Object, so ending a child ends its grandchildren; background children run at below-normal
priority; "the machine is busy" is read from the CPU counters; and the file replace/delete calls ride out a file another
program has open and a read-only bit. On a Mac every one of those is the call that was there before.
"""
from __future__ import annotations

import asyncio
import errno
import logging
import math
import os
import shutil
import signal
import stat
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable

log = logging.getLogger(__name__)

# SIGKILL does not exist on Windows; SIGTERM is the stand-in (a kill there is TerminateProcess either way).
SIGTERM = signal.SIGTERM
SIGKILL = getattr(signal, "SIGKILL", signal.SIGTERM)


def lower_own_priority(niceness: int = 15) -> None:
    """Make THIS process yield to the hub. A drawing, a measurement or an encode is never urgent.

    Windows has no ``os.nice``: there it is BELOW_NORMAL (IDLE for the strongest requests) through ``SetPriorityClass``."""
    nice = getattr(os, "nice", None)
    if nice is None:
        if _on_windows():
            _win_lower_own_priority(niceness)
        return
    try:
        nice(niceness)
    except OSError:
        pass


def load_average() -> float | None:
    """The one-minute load average. On Windows, which has none, the CPU counters give the same quantity: how many CPUs'
    worth of work there has been, smoothed over about a minute (``_CpuLoad``). None only where neither exists."""
    getload = getattr(os, "getloadavg", None)
    if getload is None:
        return _windows_load()
    try:
        return float(getload()[0])
    except OSError:
        return None


def machine_is_busy(share: float) -> bool:
    """True when the one-minute load exceeds ``share`` of the CPUs. Where no load is reported the machine is
    treated as NOT busy, which is what the code already did when the call raised OSError."""
    load = load_average()
    if load is None:
        return False
    return load > (os.cpu_count() or 4) * share


def background_prefix() -> list[str]:
    """A command prefix that runs a child at the Mac's background priority, or [] where there is no such tool."""
    tool = "/usr/sbin/taskpolicy"
    return [tool, "-b"] if Path(tool).exists() else []


def kill_process_tree(pid: int, sig: int = SIGKILL, proc: Any = None) -> None:
    """Signal a child's whole process group (it was started with ``start_new_session``).

    On Windows the child was started through ``popen``/``spawn``/``run`` below and lives in a Job Object: this ends the
    job, which ends the child AND everything it started. Failing that (the child could not be put in a job) it is
    ``taskkill /T``, then the one process. Elsewhere without process groups, the one process (``proc`` is the Popen or
    asyncio process)."""
    if _use_jobs():
        _windows_kill_tree(pid, proc)
        return
    killpg = getattr(os, "killpg", None)
    if killpg is not None:
        try:
            killpg(pid, sig)
        except (ProcessLookupError, PermissionError):
            pass
        return
    if proc is None:
        return
    try:
        proc.kill()
    except OSError:                      # includes ProcessLookupError and PermissionError: already gone
        pass


def kill_child(proc: Any) -> None:
    """End a child that was NOT started in its own process group (``group=False``). Mac and Linux: ``proc.kill()``,
    exactly as before. Windows: the child's whole job, so what it started dies with it."""
    if _use_jobs():
        _windows_kill_tree(proc.pid, proc)
        return
    proc.kill()


def make_fifo(path: Path | str) -> bool:
    """Create a named pipe. True if made; False where the OS has none (the caller then goes without it).
    A real failure to create one on a system that has them still raises OSError, as before."""
    mkfifo = getattr(os, "mkfifo", None)
    if mkfifo is None:
        return False
    mkfifo(path)
    return True


def utf8_relaunch_command(argv: list[str], *, platform: str | None = None, utf8_mode: int | None = None,
                          executable: str | None = None, environ: Any = None) -> list[str] | None:
    """The command that starts this program again in Python's UTF-8 mode, or None if it is not needed.

    Windows reads and writes text files in the customer's legacy code page (cp1252 for most of Europe) unless UTF-8 mode
    is on, and the hub has about seventy ``read_text``/``write_text`` calls that name no encoding: a printer called
    "Prusa Zoë" would be written one way and read back another. Mac and Linux are already UTF-8, so this is None there,
    and None once the mode is on (so the relaunched copy does not relaunch again) or if
    ``PRINTERPILOT_NO_UTF8_RELAUNCH`` is set. ``python -X utf8`` is the same switch as ``PYTHONUTF8=1``; the launcher
    may also pass it, in which case this never fires."""
    platform = sys.platform if platform is None else platform
    utf8_mode = sys.flags.utf8_mode if utf8_mode is None else utf8_mode
    environ = os.environ if environ is None else environ
    if platform != "win32" or utf8_mode or environ.get("PRINTERPILOT_NO_UTF8_RELAUNCH"):
        return None
    return [executable or sys.executable, "-X", "utf8", "-m", "printerpilot_hub", *argv]


# --------------------------------------------------------------------------------------------------- where files live
# The desktop app finds the hub's files with the SAME rules (desktop/src-tauri/src/hubpaths.rs, `config_dir_for`), so
# that pairing on one computer works. If a path here moves, that file and its tests must move with it.

def platform_name() -> str:
    """``sys.platform``, behind a function so a test can ask what the Windows branch would answer."""
    return sys.platform


def _home(environ: Any) -> Path:
    # hubpaths.rs reads HOME, then USERPROFILE (a shell on Windows may set the first); an empty value is no value.
    for k in ("HOME", "USERPROFILE"):
        v = environ.get(k)
        if v:
            return Path(v)
    return Path.home()


def local_appdata(environ: Any = None) -> Path:
    """``%LOCALAPPDATA%``; if it is missing OR EMPTY, the profile's ``AppData\\Local``. An empty variable is not a value:
    it would otherwise put the hub at the root of the system drive, where the desktop app will never look."""
    environ = os.environ if environ is None else environ
    v = environ.get("LOCALAPPDATA")
    if v:
        return Path(v)
    return _home(environ) / "AppData" / "Local"


def default_config_dir(environ: Any = None) -> Path:
    """Where the hub keeps settings, tokens and keys when ``PRINTERPILOT_CONFIG_DIR`` does not say otherwise."""
    if platform_name() == "win32":
        return local_appdata(environ) / "PrinterPilot" / "config"
    return Path("~/.config/printerpilot").expanduser()


def default_data_dir(environ: Any = None) -> Path:
    if platform_name() == "win32":
        return local_appdata(environ) / "PrinterPilot" / "data"
    return Path("~/.local/share/printerpilot").expanduser()


def known_documents_folder() -> Path | None:
    """The real Documents folder, as Windows says it (OneDrive moves it off ``~/Documents``), or None if
    Windows cannot say. Windows only; ctypes and its Windows-only parts are imported here, never at module top."""
    if platform_name() != "win32":
        return None
    try:
        import ctypes
        from ctypes import wintypes
        # FOLDERID_Documents {FDD39AD0-238F-46AF-ADB4-6C85480369C7}
        class _Guid(ctypes.Structure):
            _fields_ = [("a", wintypes.DWORD), ("b", wintypes.WORD), ("c", wintypes.WORD), ("d", ctypes.c_ubyte * 8)]
        guid = _Guid(0xFDD39AD0, 0x238F, 0x46AF, (ctypes.c_ubyte * 8)(0xAD, 0xB4, 0x6C, 0x85, 0x48, 0x03, 0x69, 0xC7))
        out = ctypes.c_wchar_p()
        shell32, ole32 = ctypes.windll.shell32, ctypes.windll.ole32
        shell32.SHGetKnownFolderPath.argtypes = [ctypes.POINTER(_Guid), wintypes.DWORD, wintypes.HANDLE,
                                                 ctypes.POINTER(ctypes.c_wchar_p)]
        shell32.SHGetKnownFolderPath.restype = ctypes.c_long
        ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
        hr = shell32.SHGetKnownFolderPath(ctypes.byref(guid), 0, None, ctypes.byref(out))
        try:
            return Path(out.value) if hr == 0 and out.value else None
        finally:
            ole32.CoTaskMemFree(out)
    except Exception:                                  # any failure means "Windows could not say": use the fallback
        return None


def default_folder_dir(environ: Any = None) -> Path:
    """The customer's PrinterPilot folder: ``<Documents>\\PrinterPilot``. On Windows Documents is asked of the system
    (OneDrive redirects it); if that fails it is ``~/Documents``. On Mac and Linux it is ``~/Documents/PrinterPilot``."""
    if platform_name() == "win32":
        docs = known_documents_folder()
        return (docs if docs is not None else _home(os.environ if environ is None else environ) / "Documents") / "PrinterPilot"
    return Path("~/Documents/PrinterPilot").expanduser()


# ==================================================================================================== slice W2
# Process control, load and files on Windows. Everything that touches ctypes or a Windows-only module is built INSIDE a
# function the first time it is needed, never at import; on a Mac none of it runs.

def _on_windows() -> bool:
    """Windows file rules apply. Behind ``platform_name`` so a test on a Mac can ask what the Windows branch would do."""
    return platform_name() == "win32"


def _use_jobs() -> bool:
    """Children go into Job Objects. This is the REAL platform (a creation flag that Windows alone accepts follows it), so a
    test on a Mac switches it by patching this function and supplying a stand-in ``_jobs_api``."""
    return sys.platform == "win32"


# ---------------------------------------------------------------------------------------------- the kernel32 calls
CREATE_SUSPENDED = 0x00000004
CREATE_NO_WINDOW = 0x08000000
BELOW_NORMAL_PRIORITY_CLASS = 0x00004000
IDLE_PRIORITY_CLASS = 0x00000040
_JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000
_JOB_OBJECT_LIMIT_PROCESS_TIME = 0x0002
_JOB_OBJECT_LIMIT_ACTIVE_PROCESS = 0x0008
_JOB_OBJECT_LIMIT_JOB_MEMORY = 0x0200
_JobObjectExtendedLimitInformation = 9
_PROCESS_TERMINATE = 0x0001
_PROCESS_SET_QUOTA = 0x0100
_PROCESS_SUSPEND_RESUME = 0x0800


class _WinApi:
    """The handful of kernel32/ntdll calls W2 needs. Built on first use. Every method raises ``OSError`` (with the Windows
    error code) when the call fails, so a caller handles one kind of failure."""

    def __init__(self) -> None:
        import ctypes
        from ctypes import wintypes
        self._ct = ctypes
        k = self._k = ctypes.WinDLL("kernel32", use_last_error=True)
        self._nt = ctypes.WinDLL("ntdll")
        H = wintypes.HANDLE

        class IO_COUNTERS(ctypes.Structure):
            _fields_ = [(n, ctypes.c_ulonglong) for n in ("ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
                                                         "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]

        class BASIC(ctypes.Structure):
            _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                        ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                        ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                        ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                        ("SchedulingClass", wintypes.DWORD)]

        class EXTENDED(ctypes.Structure):
            _fields_ = [("BasicLimitInformation", BASIC), ("IoInfo", IO_COUNTERS), ("ProcessMemoryLimit", ctypes.c_size_t),
                        ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
                        ("PeakJobMemoryUsed", ctypes.c_size_t)]

        class FILETIME(ctypes.Structure):
            _fields_ = [("lo", wintypes.DWORD), ("hi", wintypes.DWORD)]

        self._EXTENDED, self._FILETIME = EXTENDED, FILETIME
        k.CreateJobObjectW.argtypes, k.CreateJobObjectW.restype = [ctypes.c_void_p, wintypes.LPCWSTR], H
        k.SetInformationJobObject.argtypes = [H, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        k.SetInformationJobObject.restype = wintypes.BOOL
        k.AssignProcessToJobObject.argtypes, k.AssignProcessToJobObject.restype = [H, H], wintypes.BOOL
        k.TerminateJobObject.argtypes, k.TerminateJobObject.restype = [H, wintypes.UINT], wintypes.BOOL
        k.QueryInformationJobObject.argtypes = [H, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p]
        k.QueryInformationJobObject.restype = wintypes.BOOL
        k.OpenProcess.argtypes, k.OpenProcess.restype = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD], H
        k.CloseHandle.argtypes, k.CloseHandle.restype = [H], wintypes.BOOL
        k.GetCurrentProcess.argtypes, k.GetCurrentProcess.restype = [], H
        k.SetPriorityClass.argtypes, k.SetPriorityClass.restype = [H, wintypes.DWORD], wintypes.BOOL
        k.GetSystemTimes.argtypes = [ctypes.POINTER(FILETIME)] * 3
        k.GetSystemTimes.restype = wintypes.BOOL
        self._nt.NtResumeProcess.argtypes, self._nt.NtResumeProcess.restype = [H], ctypes.c_long

    def _fail(self, what: str) -> OSError:
        err = self._ct.get_last_error()
        e = self._ct.WinError(err)
        return OSError(e.errno, f"{what}: {e.strerror}", None, err)

    def create_job(self, *, memory_mb: int | None = None, active_processes: int | None = None,
                   cpu_seconds: int | None = None) -> int:
        """A Job Object that ends everything in it when its handle is closed. Slice W7 adds the optional limits a sandboxed
        child gets: ``memory_mb`` (committed memory of the whole job), ``active_processes`` (how many processes it may have
        alive at once) and ``cpu_seconds`` (user-mode time per process). Called with none of them it is exactly what W2 made."""
        job = self._k.CreateJobObjectW(None, None)
        if not job:
            raise self._fail("CreateJobObject")
        info = self._EXTENDED()
        flags = _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if memory_mb is not None:
            flags |= _JOB_OBJECT_LIMIT_JOB_MEMORY
            info.JobMemoryLimit = int(memory_mb) * 1024 * 1024
        if active_processes is not None:
            flags |= _JOB_OBJECT_LIMIT_ACTIVE_PROCESS
            info.BasicLimitInformation.ActiveProcessLimit = int(active_processes)
        if cpu_seconds is not None:
            flags |= _JOB_OBJECT_LIMIT_PROCESS_TIME
            info.BasicLimitInformation.PerProcessUserTimeLimit = int(cpu_seconds) * 10_000_000     # 100 ns ticks
        info.BasicLimitInformation.LimitFlags = flags
        if not self._k.SetInformationJobObject(job, _JobObjectExtendedLimitInformation, self._ct.byref(info),
                                                self._ct.sizeof(info)):
            err = self._fail("SetInformationJobObject")
            self._k.CloseHandle(job)
            raise err
        return int(job)

    def _open(self, pid: int, access: int) -> int:
        h = self._k.OpenProcess(access, False, pid)
        if not h:
            raise self._fail(f"OpenProcess({pid})")
        return int(h)

    def assign(self, job: int, pid: int) -> None:
        h = self._open(pid, _PROCESS_SET_QUOTA | _PROCESS_TERMINATE)
        try:
            if not self._k.AssignProcessToJobObject(job, h):
                raise self._fail("AssignProcessToJobObject")
        finally:
            self._k.CloseHandle(h)

    def resume(self, pid: int) -> None:
        h = self._open(pid, _PROCESS_SUSPEND_RESUME)
        try:
            status = self._nt.NtResumeProcess(h)
            if status != 0:
                raise OSError(errno.EIO, f"NtResumeProcess failed (status {status & 0xFFFFFFFF:#x})")
        finally:
            self._k.CloseHandle(h)

    def terminate(self, job: int) -> None:
        if not self._k.TerminateJobObject(job, 1):
            raise self._fail("TerminateJobObject")

    def cpu_seconds(self, job: int) -> float:
        """User-mode processor time all the processes of ``job`` have used, in seconds (kept after they exit while the handle is open).
        0.0 if it cannot be read."""
        ct = self._ct

        class BASIC_ACCOUNTING(ct.Structure):
            _fields_ = [("TotalUserTime", ct.c_int64), ("TotalKernelTime", ct.c_int64), ("ThisPeriodTotalUserTime", ct.c_int64),
                        ("ThisPeriodTotalKernelTime", ct.c_int64), ("TotalPageFaultCount", ct.c_ulong),
                        ("TotalProcesses", ct.c_ulong), ("ActiveProcesses", ct.c_ulong), ("TotalTerminatedProcesses", ct.c_ulong)]
        info = BASIC_ACCOUNTING()
        if not self._k.QueryInformationJobObject(job, 1, ct.byref(info), ct.sizeof(info), None):     # JobObjectBasicAccountingInformation
            return 0.0
        return info.TotalUserTime / 1e7

    def peak_memory_mb(self, job: int) -> float:
        """The most memory (committed) the processes now in ``job`` have used, in MB. 0.0 if it cannot be read."""
        info = self._EXTENDED()
        if not self._k.QueryInformationJobObject(job, _JobObjectExtendedLimitInformation, self._ct.byref(info),
                                                  self._ct.sizeof(info), None):
            return 0.0
        return info.PeakJobMemoryUsed / (1024.0 * 1024.0)

    def close(self, handle: int) -> None:
        self._k.CloseHandle(handle)

    def set_own_priority(self, cls: int) -> None:
        if not self._k.SetPriorityClass(self._k.GetCurrentProcess(), cls):
            raise self._fail("SetPriorityClass")

    def system_times(self) -> tuple[int, int, int]:
        """(idle, kernel, user) in 100 ns ticks since boot. Kernel INCLUDES idle."""
        i, kk, u = self._FILETIME(), self._FILETIME(), self._FILETIME()
        if not self._k.GetSystemTimes(self._ct.byref(i), self._ct.byref(kk), self._ct.byref(u)):
            raise self._fail("GetSystemTimes")
        f = lambda t: (t.hi << 32) | t.lo
        return f(i), f(kk), f(u)


_api_lock = threading.Lock()
_api: Any = None


def _jobs_api() -> Any:
    global _api
    with _api_lock:
        if _api is None:
            _api = _WinApi()
        return _api


# ------------------------------------------------------------------------------------------------- priority and load
def _win_lower_own_priority(niceness: int) -> None:
    try:
        _jobs_api().set_own_priority(IDLE_PRIORITY_CLASS if niceness >= 19 else BELOW_NORMAL_PRIORITY_CLASS)
    except Exception:                                    # a drawing at normal priority is slower for others, not wrong
        pass


class _CpuLoad:
    """How busy the CPUs have been, in the units ``os.getloadavg`` uses on a Mac: CPUs' worth of work, smoothed over about
    a minute (``tau``). ``machine_is_busy`` compares it with ``cpus * share``, which is then "more than ``share`` of the
    CPU has been in use", the same question the Mac asks.

    ``read`` returns (idle, kernel, user) tick counts since boot; kernel includes idle, as GetSystemTimes reports them.
    The first call has no earlier sample, so it answers with the average since boot (a real number, and only until the
    second call a second later). Calls closer together than a second return the last answer: the counters are cheap but
    a tight interval is noise."""

    MIN_INTERVAL_S = 1.0

    def __init__(self, read: Callable[[], tuple[int, int, int]], clock: Callable[[], float] = time.monotonic,
                 cpus: int | None = None, tau: float = 60.0) -> None:
        self._read, self._clock, self._tau = read, clock, tau
        self._cpus = cpus or os.cpu_count() or 1
        self._lock = threading.Lock()
        self._last: tuple[int, int, int] | None = None
        self._last_t = 0.0
        self._ema: float | None = None
        self._seeded_from_boot = False
        self._value = 0.0

    @staticmethod
    def _busy_fraction(a: tuple[int, int, int], b: tuple[int, int, int]) -> float | None:
        total = (b[1] - a[1]) + (b[2] - a[2])
        if total <= 0:
            return None
        return min(1.0, max(0.0, 1.0 - (b[0] - a[0]) / total))

    def value(self) -> float:
        with self._lock:
            now = self._clock()
            if self._last is not None and now - self._last_t < self.MIN_INTERVAL_S:
                return self._value
            cur = self._read()
            if self._last is None:                       # no earlier sample: the average since boot
                self._ema = self._busy_fraction((0, 0, 0), cur) or 0.0
                self._seeded_from_boot = True
            else:
                frac = self._busy_fraction(self._last, cur)
                if frac is not None:
                    if self._seeded_from_boot:           # the first real interval replaces the since-boot guess
                        self._ema, self._seeded_from_boot = frac, False
                    else:
                        alpha = 1.0 - math.exp(-(now - self._last_t) / self._tau)
                        self._ema = (self._ema or 0.0) + alpha * (frac - (self._ema or 0.0))
            self._last, self._last_t = cur, now
            self._value = (self._ema or 0.0) * self._cpus
            return self._value


_cpu_load: _CpuLoad | None = None
_cpu_load_lock = threading.Lock()


def _windows_load() -> float | None:
    """The Windows stand-in for the load average, or None off Windows / if the counters cannot be read."""
    global _cpu_load
    if not _use_jobs():
        return None
    try:
        with _cpu_load_lock:
            if _cpu_load is None:
                _cpu_load = _CpuLoad(_jobs_api().system_times)
            sampler = _cpu_load
        return sampler.value()
    except Exception:
        return None


# ---------------------------------------------------------------------------------------------------- Job Objects
# pid -> Job Object handle. A job is the Windows form of the Mac's process group, and stronger: a child cannot leave it.
_jobs: dict[int, int] = {}
_jobs_lock = threading.Lock()


def _creationflags(extra: int, background: bool) -> int:
    # SUSPENDED: the child must not run (and so cannot start a grandchild) until it is inside the job. NO_WINDOW: a
    # headless hub must not flash a console for every child. BELOW_NORMAL: inherited by whatever the child starts.
    return extra | CREATE_SUSPENDED | CREATE_NO_WINDOW | (BELOW_NORMAL_PRIORITY_CLASS if background else 0)


def _adopt(proc: Any) -> None:
    """Put a child that was created suspended into its own Job Object and let it run.

    THE RACE, AND HOW IT IS CLOSED. Starting a child and then assigning it to a job leaves a gap in which the child can
    already have started a grandchild, and a grandchild born before the assignment is outside the job and outlives the
    kill. So the child is created suspended, assigned while it cannot run, and resumed only after. If the job cannot
    be made or the assignment is refused (a parent job that forbids nesting), the child still runs, is logged, and its
    tree is ended by ``taskkill /T`` instead. If it cannot be resumed it is killed and ``OSError`` is raised: a child
    that would sit frozen forever must be a failed start, never a hang."""
    pid, job = proc.pid, None
    try:
        api = _jobs_api()
    except Exception as e:                               # the Windows API could not even be loaded: nothing is safe to run
        _kill_unstarted(proc)
        raise OSError(errno.EIO, f"the Windows process API could not be loaded: {e}") from e
    try:
        job = api.create_job()
        api.assign(job, pid)
    except Exception as e:                               # OSError, or a ctypes error (ArgumentError): either way, carry on
        log.warning("child %s could not be placed in a Job Object (%s); its tree will be ended with taskkill", pid, e)
        if job is not None:
            try:
                api.close(job)
            except Exception:
                pass
        job = None
    try:
        api.resume(pid)
    except Exception as e:
        if job is not None:
            try:
                api.terminate(job)
            except Exception:
                pass
            try:
                api.close(job)
            except Exception:
                pass
        _kill_unstarted(proc)
        if isinstance(e, OSError):
            raise
        raise OSError(errno.EIO, f"child {pid} could not be resumed: {e}") from e
    if job is not None:
        with _jobs_lock:
            _jobs[pid] = job


def register_job(pid: int, job: int) -> None:
    """Slice W7: a child that was NOT started through ``popen`` (the sandbox starts its own, inside an AppContainer) has made
    and filled its own Job Object. Registering it here is what lets ``kill_process_tree`` and ``release`` end it, exactly as
    for any other child."""
    with _jobs_lock:
        _jobs[pid] = job


def _kill_unstarted(proc: Any) -> None:
    """A child that was created suspended and will never be resumed: kill it."""
    try:
        proc.kill()
    except Exception:
        pass


def _reap(proc: Any) -> None:
    """After a failed start of a ``subprocess.Popen``: wait for the killed child and close its pipes, so neither a zombie
    nor an open handle is left behind."""
    try:
        proc.wait(timeout=5)
    except Exception:
        pass
    for name in ("stdin", "stdout", "stderr"):
        f = getattr(proc, name, None)
        if f is not None:
            try:
                f.close()
            except Exception:
                pass


def release(proc_or_pid: Any) -> None:
    """The child is finished with: close its job. KILL_ON_JOB_CLOSE then ends anything it left running, which is the point.
    Safe to call twice, for a pid that never had a job, and on a Mac (where it does nothing)."""
    pid = proc_or_pid if isinstance(proc_or_pid, int) else getattr(proc_or_pid, "pid", None)
    if pid is None or not _use_jobs():
        return
    with _jobs_lock:
        job = _jobs.pop(pid, None)
    if job is not None:
        try:
            _jobs_api().close(job)
        except Exception:
            pass


def _taskkill(pid: int) -> None:
    try:
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], capture_output=True, timeout=10,
                       creationflags=CREATE_NO_WINDOW)
    except (OSError, subprocess.SubprocessError):
        pass


def _windows_kill_tree(pid: int, proc: Any) -> None:
    with _jobs_lock:
        job = _jobs.pop(pid, None)
    if job is not None:
        api = _jobs_api()
        try:
            api.terminate(job)
        except OSError:
            pass
        finally:
            api.close(job)
        return
    if proc is not None and getattr(proc, "returncode", None) is not None:
        return                                           # already gone, and its job was released
    _taskkill(pid)
    if proc is not None:
        try:
            proc.kill()
        except OSError:                                  # already gone
            pass


def popen(argv: Any, *, group: bool = True, background: bool = False, **kw: Any) -> subprocess.Popen:
    """``subprocess.Popen`` for a child the hub wants to be able to end WITH everything it starts.

    Mac and Linux: ``start_new_session=True`` (its own process group; ``group=False`` for a child that never had one).
    Windows: created suspended, put in a Job Object, then resumed (``_adopt``); ``background`` adds BELOW_NORMAL priority.
    End it with ``kill_process_tree`` and call ``release`` when it has finished."""
    if not _use_jobs():
        if group:
            kw["start_new_session"] = True
        return subprocess.Popen(argv, **kw)
    kw["creationflags"] = _creationflags(kw.get("creationflags", 0), background)
    proc = subprocess.Popen(argv, **kw)
    try:
        _adopt(proc)
    except BaseException:
        _reap(proc)
        raise
    return proc


async def spawn(*argv: Any, group: bool = True, background: bool = False, **kw: Any) -> Any:
    """``asyncio.create_subprocess_exec`` with the same promise as ``popen``."""
    if not _use_jobs():
        if group:
            kw["start_new_session"] = True
        return await asyncio.create_subprocess_exec(*argv, **kw)
    kw["creationflags"] = _creationflags(kw.get("creationflags", 0), background)
    proc = await asyncio.create_subprocess_exec(*argv, **kw)
    try:
        _adopt(proc)
    except BaseException:
        try:                                             # let the killed child be collected and its pipes close
            await asyncio.wait_for(proc.wait(), 5)
        except Exception:
            pass
        raise
    return proc


def run(argv: Any, *, background: bool = False, input: Any = None, capture_output: bool = False,
        timeout: float | None = None, check: bool = False, **kw: Any) -> subprocess.CompletedProcess:
    """``subprocess.run`` that, on Windows, ends the child's whole tree on a timeout (``subprocess.run`` kills only the
    child, leaving what it started). On a Mac this IS ``subprocess.run``."""
    if not _use_jobs():
        if input is not None:
            kw["input"] = input
        if capture_output:
            kw["capture_output"] = True
        if timeout is not None:
            kw["timeout"] = timeout
        if check:
            kw["check"] = True
        return subprocess.run(argv, **kw)
    if capture_output:
        kw["stdout"] = kw["stderr"] = subprocess.PIPE
    if input is not None:
        kw["stdin"] = subprocess.PIPE
    proc = popen(argv, group=False, background=background, **kw)
    try:
        try:
            out, err = proc.communicate(input, timeout=timeout)
        except subprocess.TimeoutExpired as exc:
            kill_process_tree(proc.pid, SIGKILL, proc)
            exc.stdout, exc.stderr = proc.communicate()
            raise
        except BaseException:
            kill_process_tree(proc.pid, SIGKILL, proc)
            proc.wait()
            raise
        rc = proc.poll()
        if check and rc:
            raise subprocess.CalledProcessError(rc, argv, output=out, stderr=err)
        return subprocess.CompletedProcess(argv, rc, out, err)
    finally:
        release(proc)


# ------------------------------------------------------------------------------------------- files that are in use
# Windows will not replace or delete a file another program has open (a virus scanner, the search indexer, a preview
# pane), and will not delete a read-only one. Both are ordinary there, usually gone within a moment, so the call waits a
# short, BOUNDED time, and then refuses in words (``FileBusy``) instead of failing with a code or losing the file.
RETRY_DELAYS_S = (0.02, 0.05, 0.1, 0.2, 0.4, 0.8)      # about 1.6 s in all, then give up


class FileBusy(PermissionError):
    """Another program has the file open (or it is locked read-only and could not be freed). ``strerror`` is a sentence
    for the customer, so the existing ``({e.strerror})`` in the callers' refusals reads as words, not a code."""

    def __init__(self, path: Any, what: str) -> None:
        super().__init__(errno.EACCES, f"another program has {Path(str(path)).name} open, so it could not be {what}", str(path))


def busy_fix(e: BaseException) -> str | None:
    """What to tell the customer to do when ``e`` is a ``FileBusy``, else None (the caller keeps its own wording)."""
    if isinstance(e, FileBusy):
        return f"Close the program that has it open, then try again. ({e.strerror})"
    return None


def _clear_readonly(path: Any) -> bool:
    """Clear the read-only bit. True if it was set and is now cleared."""
    try:
        mode = os.stat(path).st_mode
        if mode & stat.S_IWRITE:
            return False
        os.chmod(path, mode | stat.S_IWRITE)
        return True
    except OSError:
        return False


def _on_event_loop() -> bool:
    try:
        asyncio.get_running_loop()
        return True
    except RuntimeError:
        return False


_noted_on_loop = False


def _note_no_wait_on_loop(path: Any) -> None:
    global _noted_on_loop
    if not _noted_on_loop:
        _noted_on_loop = True
        log.warning("a busy file (%s) was met on the event loop's thread: not waiting for it; move the call to a thread", path)


def _retry(op: Callable[[], Any], *, path: Any, what: str, free: Any = None) -> Any:
    """Run ``op``; on a PermissionError (Windows reports a sharing violation and a read-only file that way) clear the
    read-only bit of ``free`` (the file in the way) and try again, waiting a little longer each time, a bounded number of
    times. The final failure is a ``FileBusy``. NEVER waits on an event loop's thread (see below)."""
    delays = iter(RETRY_DELAYS_S)
    while True:
        try:
            return op()
        except PermissionError as e:
            if free is not None and _clear_readonly(free):
                continue                                 # the read-only bit was the whole problem: no waiting needed
            d = next(delays, None)
            if d is None or _on_event_loop():
                # On a thread that is running the event loop, sleeping would freeze every other request the hub is
                # answering. There the call makes the one attempt it has made and refuses, as it did before W2. A caller
                # that wants the wait moves the call to a thread (``asyncio.to_thread``).
                if d is not None:
                    _note_no_wait_on_loop(path)
                raise FileBusy(path, what) from e
            time.sleep(d)


def replace(src: Any, dst: Any) -> None:
    """``os.replace``. On Windows a file in the way that is read-only is made writable, and one that is open elsewhere is
    waited for briefly; if it stays busy: ``FileBusy``, with ``src`` untouched."""
    if not _on_windows():
        os.replace(src, dst)
        return
    _retry(lambda: os.replace(src, dst), path=dst, what="replaced", free=dst)


def rename(src: Any, dst: Any) -> None:
    """``os.rename`` (callers have already looked that ``dst`` is free), with the same patience as ``replace``."""
    if not _on_windows():
        os.rename(src, dst)
        return
    _retry(lambda: os.rename(src, dst), path=src, what="renamed")


def unlink(path: Any, missing_ok: bool = False) -> None:
    """Delete one file. On Windows a read-only file is made writable first and a file in use is waited for, then
    ``FileBusy``."""
    if not _on_windows():
        Path(path).unlink(missing_ok=missing_ok)
        return

    def op() -> None:
        try:
            os.unlink(path)
        except FileNotFoundError:
            if not missing_ok:
                raise
    try:
        _retry(op, path=path, what="deleted", free=path)
    except FileNotFoundError:
        if not missing_ok:
            raise


def rmtree(path: Any, ignore_errors: bool = False) -> None:
    """``shutil.rmtree``. On Windows read-only files inside are made writable and files in use are waited for;
    what still cannot go is an error (``FileBusy``) unless ``ignore_errors``."""
    if not _on_windows():
        if ignore_errors:
            shutil.rmtree(path, ignore_errors=True)
        else:
            shutil.rmtree(path)
        return

    def handler(func: Any, p: Any, exc: Any) -> None:
        if isinstance(exc, tuple):
            exc = exc[1]
        if isinstance(exc, FileNotFoundError):
            return
        try:
            _retry(lambda: func(p), path=p, what="deleted", free=p)
        except FileNotFoundError:
            return
        except OSError:
            if not ignore_errors:
                raise
    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=handler)
    else:
        shutil.rmtree(path, onerror=handler)


def move(src: Any, dst: Any) -> None:
    """``shutil.move`` for a file or folder. On Windows an open or read-only source is handled as in ``replace``; and if the
    move has to be a copy (another drive) and the original then cannot be deleted, the COPY is removed again and
    ``FileBusy`` raised, so the customer has one file where they started, never two and never none."""
    if not _on_windows():
        shutil.move(str(src), str(dst))
        return
    try:
        _retry(lambda: os.rename(src, dst), path=src, what="moved")
        return
    except FileBusy:
        raise
    except OSError as e:
        if e.errno != errno.EXDEV:
            raise
    is_dir = os.path.isdir(src)
    if is_dir:
        shutil.copytree(src, dst)
    else:
        shutil.copy2(src, dst)
    try:
        if is_dir:
            rmtree(src)
        else:
            unlink(src)
    except OSError:
        if is_dir:
            shutil.rmtree(dst, ignore_errors=True)
        else:
            try:
                os.unlink(dst)
            except OSError:
                pass
        raise


# ------------------------------------------------------------------------------------------------- private files (W1)
# A file the Mac makes 0600 (device tokens, the relay pairing, account records) is, on Windows, given an access list that
# names ONLY the signed-in user and is protected from inheriting anything else. No SYSTEM or Administrators entry: the
# hub runs as the user and reads its own files; a backup tool running as SYSTEM takes the file with its own privilege.

_SE_FILE_OBJECT = 1
_DACL_SECURITY_INFORMATION = 0x4
_PROTECTED_DACL_SECURITY_INFORMATION = 0x80000000
_TOKEN_QUERY = 0x0008
_TokenUser = 1
_SDDL_REVISION_1 = 1


class _AclApi:
    """The advapi32 calls that set a protected, user-only access list on a path. Built on first use. Raises ``OSError``
    carrying the Windows error code."""

    def __init__(self) -> None:
        import ctypes
        from ctypes import wintypes
        self._ct = ctypes
        self._wt = wintypes
        a = self._a = ctypes.WinDLL("advapi32", use_last_error=True)
        k = self._k = ctypes.WinDLL("kernel32", use_last_error=True)
        P = ctypes.c_void_p
        k.GetCurrentProcess.argtypes, k.GetCurrentProcess.restype = [], P
        k.CloseHandle.argtypes, k.CloseHandle.restype = [P], wintypes.BOOL
        k.LocalFree.argtypes, k.LocalFree.restype = [P], P
        a.OpenProcessToken.argtypes = [P, wintypes.DWORD, ctypes.POINTER(P)]
        a.OpenProcessToken.restype = wintypes.BOOL
        a.GetTokenInformation.argtypes = [P, ctypes.c_int, P, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
        a.GetTokenInformation.restype = wintypes.BOOL
        a.ConvertSidToStringSidW.argtypes = [P, ctypes.POINTER(wintypes.LPWSTR)]
        a.ConvertSidToStringSidW.restype = wintypes.BOOL
        a.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
            wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(P), ctypes.POINTER(wintypes.ULONG)]
        a.ConvertStringSecurityDescriptorToSecurityDescriptorW.restype = wintypes.BOOL
        a.GetSecurityDescriptorDacl.argtypes = [P, ctypes.POINTER(wintypes.BOOL), ctypes.POINTER(P),
                                                ctypes.POINTER(wintypes.BOOL)]
        a.GetSecurityDescriptorDacl.restype = wintypes.BOOL
        a.SetNamedSecurityInfoW.argtypes = [wintypes.LPWSTR, ctypes.c_int, wintypes.DWORD, P, P, P, P]
        a.SetNamedSecurityInfoW.restype = wintypes.DWORD       # the error code itself, not 0/1

    def _fail(self, what: str, code: int | None = None) -> OSError:
        err = self._ct.get_last_error() if code is None else code
        e = self._ct.WinError(err)
        return OSError(e.errno, f"{what}: {e.strerror}", None, err)

    def user_sid(self) -> str:
        ct, wt = self._ct, self._wt
        tok = ct.c_void_p()
        if not self._a.OpenProcessToken(self._k.GetCurrentProcess(), _TOKEN_QUERY, ct.byref(tok)):
            raise self._fail("OpenProcessToken")
        try:
            need = wt.DWORD(0)
            self._a.GetTokenInformation(tok, _TokenUser, None, 0, ct.byref(need))      # sizes the buffer; fails by design
            if not need.value:
                raise self._fail("GetTokenInformation")
            buf = ct.create_string_buffer(need.value)
            if not self._a.GetTokenInformation(tok, _TokenUser, buf, need.value, ct.byref(need)):
                raise self._fail("GetTokenInformation")
            sid = ct.cast(buf, ct.POINTER(ct.c_void_p))[0]       # TOKEN_USER begins with the SID pointer
            s = wt.LPWSTR()
            if not self._a.ConvertSidToStringSidW(sid, ct.byref(s)):
                raise self._fail("ConvertSidToStringSid")
            try:
                return str(s.value)
            finally:
                self._k.LocalFree(ct.cast(s, ct.c_void_p))
        finally:
            self._k.CloseHandle(tok)

    def restrict(self, path: str) -> None:
        """Replace the access list of ``path`` with one entry, full control for the signed-in user, and stop it
        inheriting from the folder."""
        ct, wt = self._ct, self._wt
        sddl = f"D:P(A;;FA;;;{self.user_sid()})"
        psd = ct.c_void_p()
        if not self._a.ConvertStringSecurityDescriptorToSecurityDescriptorW(sddl, _SDDL_REVISION_1, ct.byref(psd), None):
            raise self._fail("ConvertStringSecurityDescriptorToSecurityDescriptor")
        try:
            present, defaulted, dacl = wt.BOOL(0), wt.BOOL(0), ct.c_void_p()
            if not self._a.GetSecurityDescriptorDacl(psd, ct.byref(present), ct.byref(dacl), ct.byref(defaulted)) \
                    or not present.value or not dacl.value:
                raise self._fail("GetSecurityDescriptorDacl")
            code = self._a.SetNamedSecurityInfoW(
                path, _SE_FILE_OBJECT, _DACL_SECURITY_INFORMATION | _PROTECTED_DACL_SECURITY_INFORMATION,
                None, None, dacl, None)
            if code != 0:
                raise self._fail("SetNamedSecurityInfo", code)
        finally:
            self._k.LocalFree(psd)


_acl_api_obj: Any = None


def _acl_api() -> Any:
    global _acl_api_obj
    with _api_lock:
        if _acl_api_obj is None:
            _acl_api_obj = _AclApi()
        return _acl_api_obj


def make_private(path: Any, *, created_private: bool = False, failure_level: int = logging.WARNING) -> bool:
    """Make ``path`` readable by its owner alone. Returns whether the file is now private.

    Mac and Linux: ``chmod 0600``, exactly the call that was there. A caller that created the file with mode 0o600 in the
    same breath passes ``created_private=True``; there is then nothing to do (the Mac code path is unchanged byte for byte).

    Windows: an access list naming only the signed-in user, not inheriting. A failure is logged and returns False rather
    than raising: the file sits under the user's own profile, whose default list already excludes other ordinary users, so
    failing to tighten it must not stop the hub saving its state."""
    if not _on_windows():
        if created_private:
            return True
        os.chmod(path, 0o600)
        return True
    try:
        _acl_api().restrict(os.fspath(path))
        return True
    except Exception as e:                                 # noqa: BLE001 -- any failure here is "could not tighten"
        log.log(failure_level, "could not restrict %s to the signed-in user (%s)", path, type(e).__name__)
        return False


SQLITE_SIDECARS = ("-wal", "-shm", "-journal")


def make_private_sqlite_sidecars(db_path: Any) -> None:
    """Windows only: restrict whichever of ``<db>-wal``, ``-shm`` and ``-journal`` exist. SQLite creates them beside the
    database, so they carry the folder's access list unless set. On a Mac this does nothing (the files are made under the
    process umask, as before). Call it after opening the database, and again whenever sidecars may have appeared."""
    if not _on_windows():
        return
    for suffix in SQLITE_SIDECARS:
        side = Path(str(db_path) + suffix)
        if side.exists():
            make_private(side)
