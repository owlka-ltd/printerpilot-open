"""The Windows twin of the macOS ``sandbox-exec`` profile: an AppContainer plus a Job Object, through ctypes (slice W7).

``sandbox.py`` explains what the sandbox is FOR (a script a model wrote, run so that accidents stay contained) and what it is
not (a defence against a hostile script). This file is only HOW Windows does the OS layer. It makes the same promises the Mac
profile makes:

  * NO NETWORK. The child runs in an AppContainer that is given NO capabilities. Windows grants the network (and the loopback
    interface) to an AppContainer only through the ``internetClient`` / ``privateNetworkClientServer`` capabilities, so with none
    a ``connect()`` is refused by the operating system before any packet is built.
  * WRITES ONLY IN ONE FRESH FOLDER, and NO READING OF THE USER'S FILES. An AppContainer token cannot open anything whose access
    list does not name it (or ALL APPLICATION PACKAGES), so the user's profile, other drives and other designs are closed without
    anything being denied by name. What is OPENED is exactly: read + execute on the interpreter's own folders (the kernel pack),
    and read + write on this one job's scratch folder. Both are access-list entries for the container's SID, set here.
  * LIMITS FROM OUTSIDE. The child is created suspended, put in a Job Object (``hostos``'s, W2: KILL_ON_JOB_CLOSE, so it and anything
    it starts end with the job) that also caps committed memory, live processes and CPU time, and only then resumed.

If ANY step fails (the container cannot be made, an access-list entry does not take, the job cannot be made or joined, the
process cannot be created) this raises ``SandboxUnavailable`` carrying one plain sentence, and NOTHING has run. There is no
fall-back to an uncontained start, anywhere in this file: the only way to run a child is through ``Box.start``.

THE WINDOWS API IS BEHIND ONE SMALL OBJECT (``_RealApi``) so that every decision above can be tested on a Mac against a fake one.
What no fake can say is whether Windows accepts the calls; that is proved on a real runner (``scripts/windows_cad_smoke.py``).

Nothing here is imported at module top that exists only on Windows: ``ctypes.windll``/``msvcrt`` are reached inside functions.
"""
from __future__ import annotations

import logging
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

from .. import hostos

log = logging.getLogger(__name__)

# One container for the whole hub. Making a profile is idempotent: a second call reports "already exists" and the SID is derived
# from the name instead. The profile is left in place between designs (and between hub runs): it is only a name and a SID.
CONTAINER_NAME = "PrinterPilot.CadSandbox"
MODE_READ = "rx"            # read + execute (the interpreter's own folders)
MODE_WRITE = "rw"           # read + write + delete (this job's scratch folder)
MAX_LIVE_PROCESSES = 8      # a fork-bomb cap, not a tight fit: a design is one process
UNAVAILABLE = ("The sandbox that contains generated designs could not be set up on this PC, so nothing was run.")


class SandboxUnavailable(Exception):
    """The OS-level containment could not be put in place. ``reason`` is one plain sentence for the customer; ``detail`` is for
    the log. Raised BEFORE anything is started, so catching it means nothing ran."""

    def __init__(self, reason: str = UNAVAILABLE, detail: str = "") -> None:
        super().__init__(reason)
        self.reason, self.detail = reason, detail


# ------------------------------------------------------------------------------------------------ the Windows calls
# FILE_GENERIC_READ 0x120089, FILE_GENERIC_EXECUTE 0x1200A0, FILE_GENERIC_WRITE 0x120116, DELETE 0x10000.
_MASK = {MODE_READ: 0x120089 | 0x1200A0, MODE_WRITE: 0x120089 | 0x120116 | 0x1200A0 | 0x10000}
_SE_FILE_OBJECT = 1
_DACL_SECURITY_INFORMATION = 0x4
_ERROR_ALREADY_EXISTS_HRESULT = 0x800700B7        # HRESULT_FROM_WIN32(ERROR_ALREADY_EXISTS)
_PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES = 0x00020009
_PROC_THREAD_ATTRIBUTE_HANDLE_LIST = 0x00020002
_EXTENDED_STARTUPINFO_PRESENT = 0x00080000
_CREATE_SUSPENDED = 0x00000004
_CREATE_UNICODE_ENVIRONMENT = 0x00000400
_DETACHED_PROCESS = 0x00000008                    # no console at all: output goes to the log file handle it was given
_STARTF_USESTDHANDLES = 0x00000100
_HANDLE_FLAG_INHERIT = 0x1
_WAIT_OBJECT_0 = 0
_WAIT_TIMEOUT = 0x102
_INFINITE = 0xFFFFFFFF


class WinChild:
    """The process that was started, with the small part of ``subprocess.Popen`` the watch loop uses."""

    def __init__(self, pid: int, handle: int, k: Any, job: int) -> None:
        self.pid, self._h, self._k, self.job = pid, handle, k, job
        self.returncode: int | None = None

    def poll(self) -> int | None:
        if self.returncode is None and self._h:
            if self._k.WaitForSingleObject(self._h, 0) == _WAIT_OBJECT_0:
                import ctypes
                code = ctypes.c_ulong()
                self._k.GetExitCodeProcess(self._h, ctypes.byref(code))
                self.returncode = int(code.value)
                self._k.CloseHandle(self._h)
                self._h = 0
        return self.returncode

    def wait(self, timeout: float | None = None) -> int | None:
        end = None if timeout is None else time.monotonic() + timeout
        while self.poll() is None:
            if end is not None and time.monotonic() > end:
                raise subprocess.TimeoutExpired("sandboxed child", timeout)
            time.sleep(0.02)
        return self.returncode

    def kill(self) -> None:
        if self._h:
            self._k.TerminateProcess(self._h, 1)

    def cpu_seconds(self) -> float:
        """Processor time the job's processes used. Read BEFORE the job is released (a closed job answers nothing)."""
        try:
            return float(hostos._jobs_api().cpu_seconds(self.job))
        except Exception:
            return 0.0

    def peak_mb(self) -> float:
        """The most memory the job has held (committed), in MB: the Windows reading of the Mac's resident-size watch."""
        if self.returncode is not None:
            return 0.0
        try:
            return float(hostos._jobs_api().peak_memory_mb(self.job))
        except Exception:                                   # a reading that fails is "no reading", never a crash of the watch
            return 0.0


class _RealApi:
    """userenv / advapi32 / kernel32. Built on first use, and only ever on Windows. Raises ``OSError`` carrying the Windows
    error (or HRESULT) on any failure."""

    def __init__(self) -> None:
        import ctypes
        from ctypes import wintypes
        self._ct, self._wt = ctypes, wintypes
        P = ctypes.c_void_p
        a = self._a = ctypes.WinDLL("advapi32", use_last_error=True)
        k = self._k = ctypes.WinDLL("kernel32", use_last_error=True)
        u = self._u = ctypes.WinDLL("userenv", use_last_error=True)
        W, D, B = wintypes.LPCWSTR, wintypes.DWORD, wintypes.BOOL

        u.CreateAppContainerProfile.argtypes = [W, W, W, P, D, ctypes.POINTER(P)]
        u.CreateAppContainerProfile.restype = ctypes.c_long
        u.DeriveAppContainerSidFromAppContainerName.argtypes = [W, ctypes.POINTER(P)]
        u.DeriveAppContainerSidFromAppContainerName.restype = ctypes.c_long
        u.DeleteAppContainerProfile.argtypes, u.DeleteAppContainerProfile.restype = [W], ctypes.c_long
        a.FreeSid.argtypes, a.FreeSid.restype = [P], P
        a.ConvertSidToStringSidW.argtypes, a.ConvertSidToStringSidW.restype = [P, ctypes.POINTER(wintypes.LPWSTR)], B
        a.ConvertStringSidToSidW.argtypes, a.ConvertStringSidToSidW.restype = [W, ctypes.POINTER(P)], B
        a.GetNamedSecurityInfoW.argtypes = [W, ctypes.c_int, D, P, P, ctypes.POINTER(P), P, ctypes.POINTER(P)]
        a.GetNamedSecurityInfoW.restype = D
        a.SetEntriesInAclW.argtypes, a.SetEntriesInAclW.restype = [wintypes.ULONG, P, P, ctypes.POINTER(P)], D
        a.SetNamedSecurityInfoW.argtypes = [wintypes.LPWSTR, ctypes.c_int, D, P, P, P, P]
        a.SetNamedSecurityInfoW.restype = D
        a.GetAclInformation.argtypes, a.GetAclInformation.restype = [P, P, D, ctypes.c_int], B
        a.GetAce.argtypes, a.GetAce.restype = [P, D, ctypes.POINTER(P)], B
        a.EqualSid.argtypes, a.EqualSid.restype = [P, P], B
        k.LocalFree.argtypes, k.LocalFree.restype = [P], P
        k.CloseHandle.argtypes, k.CloseHandle.restype = [P], B
        k.InitializeProcThreadAttributeList.argtypes = [P, D, D, ctypes.POINTER(ctypes.c_size_t)]
        k.InitializeProcThreadAttributeList.restype = B
        k.UpdateProcThreadAttribute.argtypes = [P, D, ctypes.c_size_t, P, ctypes.c_size_t, P, P]
        k.UpdateProcThreadAttribute.restype = B
        k.DeleteProcThreadAttributeList.argtypes, k.DeleteProcThreadAttributeList.restype = [P], None
        k.CreateProcessW.argtypes = [W, wintypes.LPWSTR, P, P, B, D, P, W, P, P]
        k.CreateProcessW.restype = B
        k.ResumeThread.argtypes, k.ResumeThread.restype = [P], D
        k.WaitForSingleObject.argtypes, k.WaitForSingleObject.restype = [P, D], D
        k.GetExitCodeProcess.argtypes, k.GetExitCodeProcess.restype = [P, ctypes.POINTER(D)], B
        k.TerminateProcess.argtypes, k.TerminateProcess.restype = [P, wintypes.UINT], B
        k.AssignProcessToJobObject.argtypes, k.AssignProcessToJobObject.restype = [P, P], B
        k.SetHandleInformation.argtypes, k.SetHandleInformation.restype = [P, D, D], B

        class ACL_SIZE_INFORMATION(ctypes.Structure):
            _fields_ = [("AceCount", D), ("AclBytesInUse", D), ("AclBytesFree", D)]

        class TRUSTEE(ctypes.Structure):
            _fields_ = [("pMultipleTrustee", P), ("MultipleTrusteeOperation", ctypes.c_int),
                        ("TrusteeForm", ctypes.c_int), ("TrusteeType", ctypes.c_int), ("ptstrName", P)]

        class EXPLICIT_ACCESS(ctypes.Structure):
            _fields_ = [("grfAccessPermissions", D), ("grfAccessMode", ctypes.c_int), ("grfInheritance", D),
                        ("Trustee", TRUSTEE)]

        class SECURITY_CAPABILITIES(ctypes.Structure):
            _fields_ = [("AppContainerSid", P), ("Capabilities", P), ("CapabilityCount", D), ("Reserved", D)]

        class STARTUPINFO(ctypes.Structure):
            _fields_ = [("cb", D), ("lpReserved", wintypes.LPWSTR), ("lpDesktop", wintypes.LPWSTR),
                        ("lpTitle", wintypes.LPWSTR), ("dwX", D), ("dwY", D), ("dwXSize", D), ("dwYSize", D),
                        ("dwXCountChars", D), ("dwYCountChars", D), ("dwFillAttribute", D), ("dwFlags", D),
                        ("wShowWindow", wintypes.WORD), ("cbReserved2", wintypes.WORD), ("lpReserved2", P),
                        ("hStdInput", P), ("hStdOutput", P), ("hStdError", P)]

        class STARTUPINFOEX(ctypes.Structure):
            _fields_ = [("StartupInfo", STARTUPINFO), ("lpAttributeList", P)]

        class PROCESS_INFORMATION(ctypes.Structure):
            _fields_ = [("hProcess", P), ("hThread", P), ("dwProcessId", D), ("dwThreadId", D)]

        self._T = {"acl": ACL_SIZE_INFORMATION, "ea": EXPLICIT_ACCESS, "sc": SECURITY_CAPABILITIES,
                   "si": STARTUPINFOEX, "pi": PROCESS_INFORMATION}
        self._sid_cache: dict[str, str] = {}

    # ---- plumbing
    def _fail(self, what: str, code: int | None = None) -> OSError:
        err = self._ct.get_last_error() if code is None else code
        e = self._ct.WinError(err)
        return OSError(e.errno, f"{what}: {e.strerror}", None, err)

    def _hr_fail(self, what: str, hr: int) -> OSError:
        return OSError(0, f"{what}: HRESULT {hr & 0xFFFFFFFF:#010x}")

    def _sid_to_string(self, psid: Any) -> str:
        s = self._wt.LPWSTR()
        if not self._a.ConvertSidToStringSidW(psid, self._ct.byref(s)):
            raise self._fail("ConvertSidToStringSid")
        try:
            return str(s.value)
        finally:
            self._k.LocalFree(self._ct.cast(s, self._ct.c_void_p))

    def _string_to_sid(self, text: str) -> Any:
        p = self._ct.c_void_p()
        if not self._a.ConvertStringSidToSidW(text, self._ct.byref(p)):
            raise self._fail("ConvertStringSidToSid")
        return p                                            # the caller LocalFrees it

    # ---- the container
    def container_sid(self, name: str) -> str:
        if name in self._sid_cache:
            return self._sid_cache[name]
        ct = self._ct
        psid = ct.c_void_p()
        hr = self._u.CreateAppContainerProfile(name, "PrinterPilot design sandbox",
                                               "Runs designs the AI writes with no network and no access to your files.",
                                               None, 0, ct.byref(psid))
        if (hr & 0xFFFFFFFF) == _ERROR_ALREADY_EXISTS_HRESULT:
            hr = self._u.DeriveAppContainerSidFromAppContainerName(name, ct.byref(psid))
            what = "DeriveAppContainerSidFromAppContainerName"
        else:
            what = "CreateAppContainerProfile"
        if hr < 0 or not psid.value:
            raise self._hr_fail(what, hr)
        try:
            sid = self._sid_to_string(psid)
        finally:
            self._a.FreeSid(psid)
        if not sid.startswith("S-1-15-2-"):
            raise OSError(0, f"{what} returned {sid!r}, which is not an AppContainer SID")
        self._sid_cache[name] = sid
        return sid

    def delete_container(self, name: str) -> None:
        hr = self._u.DeleteAppContainerProfile(name)
        if hr < 0:
            raise self._hr_fail("DeleteAppContainerProfile", hr)
        self._sid_cache.pop(name, None)

    # ---- access lists
    def _get_dacl(self, path: str) -> tuple[Any, Any]:
        ct = self._ct
        dacl, sd = ct.c_void_p(), ct.c_void_p()
        rc = self._a.GetNamedSecurityInfoW(path, _SE_FILE_OBJECT, _DACL_SECURITY_INFORMATION, None, None,
                                           ct.byref(dacl), None, ct.byref(sd))
        if rc != 0:
            raise self._fail(f"GetNamedSecurityInfo({path})", rc)
        return dacl, sd

    def has_access(self, path: str, sid: str, mode: str) -> bool:
        """Is there an ALLOW entry for ``sid`` on ``path`` carrying at least ``mode``'s rights (and, for a folder, inherited by
        what is inside it)? Read from the access list itself, so a grant that did not take is seen as missing."""
        ct = self._ct
        need = _MASK[mode]
        is_dir = os.path.isdir(path)
        dacl, sd = self._get_dacl(path)
        psid = self._string_to_sid(sid)
        try:
            if not dacl.value:                               # a NULL access list grants everyone everything
                return True
            info = self._T["acl"]()
            if not self._a.GetAclInformation(dacl, ct.byref(info), ct.sizeof(info), 2):     # AclSizeInformation
                raise self._fail("GetAclInformation")
            for i in range(info.AceCount):
                ace = ct.c_void_p()
                if not self._a.GetAce(dacl, i, ct.byref(ace)):
                    continue
                ace_type = ct.c_ubyte.from_address(ace.value).value
                flags = ct.c_ubyte.from_address(ace.value + 1).value
                if ace_type != 0:                            # ACCESS_ALLOWED_ACE_TYPE
                    continue
                mask = ct.c_uint32.from_address(ace.value + 4).value
                if (mask & need) != need or (is_dir and (flags & 0x3) != 0x3):
                    continue
                if self._a.EqualSid(ct.c_void_p(ace.value + 8), psid):
                    return True
            return False
        finally:
            self._k.LocalFree(psid)
            self._k.LocalFree(sd)

    def grant(self, path: str, sid: str, mode: str) -> None:
        """Add (never replace) an ALLOW entry for ``sid`` to ``path``'s access list, inherited by everything inside a folder."""
        ct = self._ct
        dacl, sd = self._get_dacl(path)
        psid = self._string_to_sid(sid)
        new = ct.c_void_p()
        try:
            ea = self._T["ea"]()
            ea.grfAccessPermissions = _MASK[mode]
            ea.grfAccessMode = 1                             # GRANT_ACCESS
            ea.grfInheritance = 3 if os.path.isdir(path) else 0     # OBJECT_INHERIT | CONTAINER_INHERIT
            ea.Trustee.TrusteeForm = 0                       # TRUSTEE_IS_SID
            ea.Trustee.TrusteeType = 2                       # TRUSTEE_IS_GROUP
            ea.Trustee.ptstrName = psid.value
            rc = self._a.SetEntriesInAclW(1, ct.byref(ea), dacl, ct.byref(new))
            if rc != 0:
                raise self._fail("SetEntriesInAcl", rc)
            rc = self._a.SetNamedSecurityInfoW(path, _SE_FILE_OBJECT, _DACL_SECURITY_INFORMATION, None, None, new, None)
            if rc != 0:
                raise self._fail(f"SetNamedSecurityInfo({path})", rc)
        finally:
            if new.value:
                self._k.LocalFree(new)
            self._k.LocalFree(psid)
            self._k.LocalFree(sd)

    # ---- the process
    def _inheritable(self, fileno: int) -> int:
        import msvcrt
        h = msvcrt.get_osfhandle(fileno)
        if not self._k.SetHandleInformation(h, _HANDLE_FLAG_INHERIT, _HANDLE_FLAG_INHERIT):
            raise self._fail("SetHandleInformation")
        return h

    def spawn(self, sid: str, exe: str, argv: list[str], cwd: str, env: dict[str, str], log_file: Any,
              *, mem_mb: int, cpu_s: int) -> WinChild:
        """Create ``exe argv`` suspended in the AppContainer ``sid``, with stdout and stderr on ``log_file``, put it in a limited
        Job Object, and resume it. On any failure the child is killed (it never ran) and ``OSError`` is raised."""
        ct = self._ct
        k = self._k
        nul = os.open(os.devnull, os.O_RDONLY)
        psid = self._string_to_sid(sid)
        attrs = None
        pi = self._T["pi"]()
        job = None
        created = registered = False
        try:
            h_in, h_out = self._inheritable(nul), self._inheritable(log_file.fileno())
            sc = self._T["sc"](psid.value, None, 0, 0)
            handles = (ct.c_void_p * 2)(h_in, h_out)
            size = ct.c_size_t(0)
            k.InitializeProcThreadAttributeList(None, 2, 0, ct.byref(size))        # sizes the list; "fails" by design
            if not size.value:
                raise self._fail("InitializeProcThreadAttributeList")
            attrs = ct.create_string_buffer(size.value)
            if not k.InitializeProcThreadAttributeList(attrs, 2, 0, ct.byref(size)):
                raise self._fail("InitializeProcThreadAttributeList")
            if not k.UpdateProcThreadAttribute(attrs, 0, _PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES, ct.byref(sc),
                                               ct.sizeof(sc), None, None):
                raise self._fail("UpdateProcThreadAttribute(security capabilities)")
            if not k.UpdateProcThreadAttribute(attrs, 0, _PROC_THREAD_ATTRIBUTE_HANDLE_LIST, handles, ct.sizeof(handles),
                                               None, None):
                raise self._fail("UpdateProcThreadAttribute(handle list)")
            si = self._T["si"]()
            si.StartupInfo.cb = ct.sizeof(si)
            si.StartupInfo.dwFlags = _STARTF_USESTDHANDLES
            si.StartupInfo.hStdInput, si.StartupInfo.hStdOutput, si.StartupInfo.hStdError = h_in, h_out, h_out
            si.lpAttributeList = ct.addressof(attrs)
            cmd = ct.create_unicode_buffer(subprocess.list2cmdline([exe, *argv]))
            block = "".join(f"{n}={v}\0" for n, v in sorted(env.items(), key=lambda kv: kv[0].upper())) + "\0"
            envbuf = ct.create_unicode_buffer(len(block))
            ct.memmove(envbuf, block.encode("utf-16-le"), len(block) * 2)         # embedded NULs separate the entries: copy, do not assign
            flags = _EXTENDED_STARTUPINFO_PRESENT | _CREATE_SUSPENDED | _CREATE_UNICODE_ENVIRONMENT | _DETACHED_PROCESS
            if not k.CreateProcessW(exe, cmd, None, None, True, flags, ct.cast(envbuf, ct.c_void_p), cwd,
                                    ct.byref(si), ct.byref(pi)):
                raise self._fail("CreateProcess")
            created = True
            job = hostos._jobs_api().create_job(memory_mb=mem_mb, active_processes=MAX_LIVE_PROCESSES, cpu_seconds=cpu_s)
            if not k.AssignProcessToJobObject(job, pi.hProcess):
                raise self._fail("AssignProcessToJobObject")
            hostos.register_job(pi.dwProcessId, job)
            registered = True
            if k.ResumeThread(pi.hThread) == 0xFFFFFFFF:
                raise self._fail("ResumeThread")
            k.CloseHandle(pi.hThread)
            pi.hThread = None
            return WinChild(int(pi.dwProcessId), int(pi.hProcess), k, int(job))
        except BaseException:
            if created and pi.hProcess:
                k.TerminateProcess(pi.hProcess, 1)
                k.CloseHandle(pi.hProcess)
            if created and pi.hThread:
                k.CloseHandle(pi.hThread)
            if registered:
                hostos.release(int(pi.dwProcessId))          # closes the job: KILL_ON_JOB_CLOSE
            elif job is not None:
                try:
                    hostos._jobs_api().close(job)
                except Exception:
                    pass
            raise
        finally:
            if attrs is not None:
                k.DeleteProcThreadAttributeList(attrs)
            k.LocalFree(psid)
            os.close(nul)


# ------------------------------------------------------------------------------------------------ the decisions
_api_lock = threading.Lock()
_api: Any = None


def get_api() -> Any:
    """The Windows API object, built once. A test on a Mac replaces THIS FUNCTION with one that returns a fake."""
    global _api
    with _api_lock:
        if _api is None:
            _api = _RealApi()
        return _api


def available() -> tuple[bool, str]:
    """(True, "") when the Windows calls can be loaded. Whether a container can really be made is only known by making one, which
    ``open_box`` does for every run and refuses on failure."""
    try:
        get_api()
    except Exception as e:                                   # no userenv.dll, not Windows, anything
        log.warning("the Windows design sandbox cannot be loaded: %s: %s", type(e).__name__, e)
        return False, ("Designs the AI writes need Windows' app sandbox, which is not available on this PC, so they are not "
                       "run at all.")
    return True, ""


class Box:
    """The container for ONE run: its SID, and the work folder it may write. ``start`` is the only way to run anything."""

    def __init__(self, api: Any, sid: str, work: str) -> None:
        self._api, self.sid, self.work = api, sid, work

    def start(self, python: str, inner: list[str], env: dict[str, str], log_file: Any, *, mem_mb: int, cpu_s: int) -> Any:
        try:
            return self._api.spawn(self.sid, python, ["-I", "-B", "-X", "utf8", *inner], self.work, env, log_file,
                                   mem_mb=mem_mb, cpu_s=cpu_s)
        except SandboxUnavailable:
            raise
        except Exception as e:                               # OSError, ctypes errors: the child never ran
            raise SandboxUnavailable(UNAVAILABLE, f"{type(e).__name__}: {e}"[:300]) from e


def open_box(work: str, read_roots: list[str], *, api: Any = None) -> Box:
    """Make the container, open exactly what it needs, and check that the openings are really in the access lists.

    Call it BEFORE putting any file in ``work``: a file created afterwards inherits the container's entry, one copied in
    earlier relies on the system pushing the entry onto existing files. Raises ``SandboxUnavailable`` on any failure."""
    try:
        api = api or get_api()
        sid = api.container_sid(CONTAINER_NAME)
        for root in _top_most(read_roots):
            if not api.has_access(root, sid, MODE_READ):
                log.info("opening %s to the design sandbox (read and run)", root)
                api.grant(root, sid, MODE_READ)
                if not api.has_access(root, sid, MODE_READ):
                    raise OSError(0, f"the read entry on {root} did not take")
        api.grant(work, sid, MODE_WRITE)
        if not api.has_access(work, sid, MODE_WRITE):
            raise OSError(0, f"the write entry on {work} did not take")
        return Box(api, sid, work)
    except SandboxUnavailable:
        raise
    except Exception as e:
        raise SandboxUnavailable(UNAVAILABLE, f"{type(e).__name__}: {e}"[:300]) from e


def _top_most(roots: list[str]) -> list[str]:
    """The folders in ``roots`` that are not inside another one (a grant inherits downwards, so the inner one adds nothing),
    each once, in the caller's order."""
    pairs = [(r, os.path.normcase(os.path.realpath(r)).rstrip("\\/")) for r in roots if r]
    out: list[str] = []
    seen: set[str] = set()
    for r, n in pairs:
        inside = any(o != n and n.startswith(o + os.sep) for _, o in pairs)
        if not inside and n not in seen:
            seen.add(n)
            out.append(r)
    return out


def remove_profile(api: Any = None) -> None:
    """For the uninstaller: forget the container. (The access-list entries it left on the kernel pack go with the pack.)"""
    (api or get_api()).delete_container(CONTAINER_NAME)


if __name__ == "__main__":
    if sys.argv[1:] == ["remove"]:
        remove_profile()
        print("removed")
    else:
        print("usage: python -m printerpilot_hub.cad.winsandbox remove")
        sys.exit(2)
