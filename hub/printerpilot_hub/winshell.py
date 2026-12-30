"""The Windows shell, for the hub (slice W4): the Recycle Bin, the folders Windows calls Desktop / Downloads / Documents, the
drive letters, and the places cloud-sync apps record where their folder is.

Everything that touches ctypes or ``winreg`` is built INSIDE a function the first time it is needed, never at import; on a Mac
none of it runs. Each piece reaches Windows through ONE seam (``_shell_api()`` for the shell, ``Registry`` for the registry)
that a test replaces with a fake, so the decisions made here (which flags, which drives, what is refused in words) are pinned on
a Mac, and the real calls are pinned by ``tests/test_windows_lan_real.py`` on the Windows runner.

THE RECYCLE BIN RULE. A file the customer deletes goes to the Recycle Bin or is not deleted. ``SHFileOperationW`` with
``FOF_ALLOWUNDO`` and ``FOF_NOCONFIRMATION`` DELETES FOR GOOD, without a word, when it cannot recycle (a network drive, a drive
with the Recycle Bin switched off, a file too big for it). So the call is made with ``FOF_WANTNUKEWARNING`` as well, which makes
Windows ASK in that case instead of deleting, and the cases that would be permanent are refused here before the call is made.
"""
from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping

from . import hostos

log = logging.getLogger("printerpilot.winshell")

# ---- SHFileOperationW ------------------------------------------------------------------------------------------------
FO_DELETE = 0x0003
FOF_SILENT = 0x0004
FOF_NOCONFIRMATION = 0x0010
FOF_ALLOWUNDO = 0x0040               # the one that sends it to the Recycle Bin instead of deleting it
FOF_NOERRORUI = 0x0400
FOF_WANTNUKEWARNING = 0x4000         # ask if it would be deleted for good, rather than doing it
RECYCLE_FLAGS = FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_NOERRORUI | FOF_SILENT | FOF_WANTNUKEWARNING

DRIVE_REMOVABLE, DRIVE_FIXED, DRIVE_REMOTE, DRIVE_CDROM = 2, 3, 4, 5
MAX_SHELL_PATH = 259                 # SHFileOperation takes no \\?\ long paths

# FOLDERID_* for SHGetKnownFolderPath
FOLDERID_DESKTOP = "B4BFCC3A-DB2C-424C-B029-7FE99A87C641"
FOLDERID_DOWNLOADS = "374DE290-123F-4565-9164-39C4925E467B"
FOLDERID_DOCUMENTS = "FDD39AD0-238F-46AF-ADB4-6C85480369C7"
KNOWN_FOLDER_IDS = {"desktop": FOLDERID_DESKTOP, "downloads": FOLDERID_DOWNLOADS, "documents": FOLDERID_DOCUMENTS}


class RecycleBinUnavailable(OSError):
    """The file was NOT deleted, because the Recycle Bin cannot take it. ``reason`` is a sentence for the customer."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class _ShellApi:
    """The shell32 / kernel32 calls W4 needs. Built on first use."""

    def __init__(self) -> None:
        import ctypes
        from ctypes import wintypes
        self._ct, self._wt = ctypes, wintypes
        self._shell32 = ctypes.WinDLL("shell32", use_last_error=True)
        self._ole32 = ctypes.WinDLL("ole32", use_last_error=True)
        self._k = ctypes.WinDLL("kernel32", use_last_error=True)

        class SHFILEOPSTRUCTW(ctypes.Structure):
            if ctypes.sizeof(ctypes.c_void_p) == 4:
                _pack_ = 1                                    # the 32-bit declaration is packed; the 64-bit one is not
            _fields_ = [("hwnd", ctypes.c_void_p), ("wFunc", ctypes.c_uint), ("pFrom", ctypes.c_void_p),
                        ("pTo", ctypes.c_void_p), ("fFlags", ctypes.c_ushort), ("fAnyOperationsAborted", ctypes.c_int),
                        ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", ctypes.c_wchar_p)]
        self._Op = SHFILEOPSTRUCTW
        self._shell32.SHFileOperationW.argtypes = [ctypes.POINTER(SHFILEOPSTRUCTW)]
        self._shell32.SHFileOperationW.restype = ctypes.c_int
        self._k.GetDriveTypeW.argtypes, self._k.GetDriveTypeW.restype = [wintypes.LPCWSTR], wintypes.UINT
        self._k.GetLogicalDrives.argtypes, self._k.GetLogicalDrives.restype = [], wintypes.DWORD
        self._k.SetErrorMode.argtypes, self._k.SetErrorMode.restype = [wintypes.UINT], wintypes.UINT
        self._k.GetVolumeInformationW.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD, ctypes.c_void_p,
                                                  ctypes.c_void_p, ctypes.c_void_p, wintypes.LPWSTR, wintypes.DWORD]
        self._k.GetVolumeInformationW.restype = wintypes.BOOL
        self._k.GetVolumeNameForVolumeMountPointW.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD]
        self._k.GetVolumeNameForVolumeMountPointW.restype = wintypes.BOOL
        self._k.GetDiskFreeSpaceExW.argtypes = [wintypes.LPCWSTR, ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulonglong), ctypes.c_void_p]
        self._k.GetDiskFreeSpaceExW.restype = wintypes.BOOL

    def file_operation(self, func: int, path: str, flags: int) -> tuple[int, bool]:
        """One ``SHFileOperationW`` on ONE path. Returns (result code, whether the user or Windows aborted it)."""
        ct = self._ct
        buf = ct.create_unicode_buffer(path + "\0\0")             # pFrom is a list of names ended by an empty one
        op = self._Op()
        op.wFunc, op.fFlags, op.pFrom = func, flags, ct.cast(buf, ct.c_void_p)
        code = self._shell32.SHFileOperationW(ct.byref(op))
        return int(code), bool(op.fAnyOperationsAborted)

    def drive_type(self, root: str) -> int:
        return int(self._k.GetDriveTypeW(root))

    def volume_guid(self, root: str) -> str | None:
        """``{xxxxxxxx-...}`` for the volume mounted at ``root`` (the name the Recycle Bin's settings are filed under), or None."""
        buf = self._ct.create_unicode_buffer(64)
        if not self._k.GetVolumeNameForVolumeMountPointW(root, buf, 64):
            return None
        name = buf.value                                   # \\?\Volume{GUID}\
        a, b = name.find("{"), name.find("}")
        return name[a:b + 1] if 0 <= a < b else None

    def disk_total(self, root: str) -> int | None:
        total = self._ct.c_ulonglong(0)
        if not self._k.GetDiskFreeSpaceExW(root, None, self._ct.byref(total), None):
            return None
        return int(total.value)

    def logical_drives(self) -> list[tuple[str, int, str]]:
        """[(``D:\\``, drive type, volume label)] for every drive letter in use. The label is only asked of local drives that
        are ready; a drive that does not answer has an empty label."""
        ct = self._ct
        mask = int(self._k.GetLogicalDrives())
        out = []
        for i in range(26):
            if not mask & (1 << i):
                continue
            root = f"{chr(65 + i)}:\\"
            kind = self.drive_type(root)
            label = ""
            if kind in (DRIVE_FIXED, DRIVE_REMOVABLE):
                name = ct.create_unicode_buffer(261)
                prev = self._k.SetErrorMode(1)                   # SEM_FAILCRITICALERRORS: no "insert a disk" box
                try:
                    if self._k.GetVolumeInformationW(root, name, 261, None, None, None, None, 0):
                        label = name.value
                except Exception:                                  # noqa: BLE001
                    label = ""
                finally:
                    self._k.SetErrorMode(prev)
            out.append((root, kind, label))
        return out

    def known_folder(self, guid: str) -> str | None:
        ct, wt = self._ct, self._wt

        class _Guid(ct.Structure):
            _fields_ = [("a", wt.DWORD), ("b", wt.WORD), ("c", wt.WORD), ("d", ct.c_ubyte * 8)]
        p = guid.replace("-", "")
        g = _Guid(int(p[0:8], 16), int(p[8:12], 16), int(p[12:16], 16), (ct.c_ubyte * 8)(*bytes.fromhex(p[16:])))
        out = ct.c_wchar_p()
        self._shell32.SHGetKnownFolderPath.argtypes = [ct.POINTER(_Guid), wt.DWORD, wt.HANDLE, ct.POINTER(ct.c_wchar_p)]
        self._shell32.SHGetKnownFolderPath.restype = ct.c_long
        self._ole32.CoTaskMemFree.argtypes = [ct.c_void_p]
        hr = self._shell32.SHGetKnownFolderPath(ct.byref(g), 0, None, ct.byref(out))
        try:
            return out.value if hr == 0 and out.value else None
        finally:
            self._ole32.CoTaskMemFree(out)


_api_obj: Any = None


def _shell_api() -> Any:
    """The real Windows calls. A test replaces this function with a fake that has the same four methods."""
    global _api_obj
    if _api_obj is None:
        _api_obj = _ShellApi()
    return _api_obj


# ---------------------------------------------------------------------------------------------------- the Recycle Bin
def use_recycle_bin() -> bool:
    """True when a delete goes to the Recycle Bin: on Windows, unless ``PRINTERPILOT_TRASH_DIR`` redirects the Trash (that
    variable exists for tests, and every test sets it, so no test can reach a real Recycle Bin by accident)."""
    return hostos._on_windows() and not os.environ.get("PRINTERPILOT_TRASH_DIR")


def _drive_of(path: str) -> str:
    """``C:`` for ``C:\\x\\y``; ``\\\\server\\share`` for a network path; ``""`` for a path with neither."""
    return os.path.splitdrive(path)[0]


BITBUCKET_KEY = r"Software\Microsoft\Windows\CurrentVersion\Explorer\BitBucket"
POLICY_KEY = r"Software\Microsoft\Windows\CurrentVersion\Policies\Explorer"
MB = 1024 * 1024


def _registry() -> Any:
    """The registry reader for the bin's settings. A test replaces this."""
    return Registry()


def _tree_size(path: str, stop_after: int) -> int:
    """Bytes in a file or folder, counting stops once ``stop_after`` is passed. Raises OSError when it cannot be measured."""
    st = os.lstat(path)
    if not os.path.isdir(path) or os.path.islink(path):
        return st.st_size
    total = 0
    for dirpath, _dirs, files in os.walk(path, onerror=lambda e: (_ for _ in ()).throw(e)):
        for f in files:
            total += os.lstat(os.path.join(dirpath, f)).st_size
            if total > stop_after:
                return total
    return total


def bin_refusal(p: str, drive: str, api: Any, reg: Any) -> str | None:
    """Why Windows would NOT put ``p`` in the Recycle Bin of its drive even though the drive is a fixed disk, or None when it will.

    Windows then deletes for good (with FOF_NOCONFIRMATION) or asks "delete permanently?" (without it, which a headless hub cannot
    answer). Three cases: the bin is switched OFF for the drive (the per-volume ``NukeOnDelete``, the shared setting when
    ``UseGlobalSettings`` is on, or the ``NoRecycleFiles`` policy), the item is BIGGER than the bin's ``MaxCapacity`` (absent = the
    default; see below), or we could not tell. EVERY failure to read is a refusal: "unknown" is never "fine"."""
    name = os.path.basename(p) or p
    root = drive + "\\"
    unknown = (f"PrinterPilot could not check whether the Recycle Bin on {drive} is switched on and big enough, so {name} was not "
               "deleted. Delete it in File Explorer if you are sure.")
    off = (f"The Recycle Bin is switched off for {drive}, so {name} was not deleted (Windows would delete it for good). Turn the "
           "Recycle Bin on for that drive (right-click the Recycle Bin, then Properties), or delete it in File Explorer if you are sure.")
    try:
        for hive in ("HKCU", "HKLM"):
            if reg.dword(hive, POLICY_KEY, "NoRecycleFiles"):
                return off
        guid = api.volume_guid(root)
        if not guid:
            return unknown
        vol_key = BITBUCKET_KEY + "\\Volume\\" + guid
        settings = [(reg.dword("HKCU", vol_key, "NukeOnDelete"), reg.dword("HKCU", vol_key, "MaxCapacity"))]
        if reg.dword("HKCU", BITBUCKET_KEY, "UseGlobalSettings"):
            settings.append((reg.dword("HKCU", BITBUCKET_KEY, "NukeOnDelete"), reg.dword("HKCU", BITBUCKET_KEY, "MaxCapacity")))
        if any(nuke for nuke, _cap in settings):
            return off
        caps = [cap for _nuke, cap in settings if cap is not None]
        if caps:
            limit = min(caps) * MB
        else:
            total = api.disk_total(root)
            if not total:
                return unknown
            # NOT Windows' real default, which is not published. A deliberately CAUTIOUS floor: 5 percent of the disk, so an item
            # that Windows might still refuse to recycle is refused here, in words, rather than reaching a permanent delete.
            limit = total // 20
        size = _tree_size(p, limit)
    except Exception:                                             # noqa: BLE001 -- any failure to read is "unknown", which refuses
        return unknown
    if size > limit:
        return (f"{name} is bigger than the Recycle Bin on {drive} can hold ({max(size // MB, 1)} MB against {limit // MB} MB), "
                "so it was not deleted (Windows would delete it for good). Make the Recycle Bin bigger (right-click the Recycle "
                "Bin, then Properties), or delete it in File Explorer if you are sure.")
    return None


def recycle_refusal(path: Path | str, api: Any = None, registry: Any = None) -> str | None:
    """A sentence saying why the Recycle Bin cannot take ``path``, or None when it can. Nothing is touched."""
    api = api or _shell_api()
    p = os.path.abspath(os.fspath(path))
    if len(p) > MAX_SHELL_PATH:
        return (f"{os.path.basename(p)} is in a folder whose path is too long for the Recycle Bin, so it was not deleted. "
                "Move it somewhere with a shorter path, or delete it in File Explorer.")
    drive = _drive_of(p)
    if not drive or drive.startswith("\\\\"):
        return (f"{os.path.basename(p)} is on a network location, which has no Recycle Bin, so it was not deleted. "
                "Delete it in File Explorer if you are sure.")
    kind = api.drive_type(drive + "\\")
    if kind != DRIVE_FIXED:
        return (f"{os.path.basename(p)} is on a drive that has no Recycle Bin ({drive}), so it was not deleted. "
                "Copy it to this computer's own drive, or delete it in File Explorer if you are sure.")
    return bin_refusal(p, drive, api, registry or _registry())


def send_to_recycle_bin(path: Path | str, api: Any = None) -> None:
    """Move ``path`` (a file or folder) to the Recycle Bin. Returns only when it is there; raises ``RecycleBinUnavailable``,
    with a sentence, when it is not, and in that case the file is still where it was. NEVER a permanent delete."""
    api = api or _shell_api()
    p = os.path.abspath(os.fspath(path))
    name = os.path.basename(p) or p
    if not os.path.lexists(p):
        raise RecycleBinUnavailable(f"{name} is not there any more, so there is nothing to put in the Recycle Bin.")
    why = recycle_refusal(p, api)
    if why:
        raise RecycleBinUnavailable(why)
    try:
        code, aborted = api.file_operation(FO_DELETE, p, RECYCLE_FLAGS)
    except Exception as e:                                           # noqa: BLE001 -- a broken call must not look like a delete
        raise RecycleBinUnavailable(f"Windows would not say whether {name} reached the Recycle Bin ({type(e).__name__}), "
                                    "so check it before you rely on it.") from e
    if code != 0 or aborted:
        raise RecycleBinUnavailable(
            f"Windows could not put {name} in the Recycle Bin (error 0x{code & 0xFFFFFFFF:X}"
            f"{', stopped' if aborted else ''}), so it was NOT deleted.")
    if os.path.lexists(p):
        raise RecycleBinUnavailable(f"Windows said {name} went to the Recycle Bin but it is still where it was, "
                                    "so it was NOT deleted.")


# --------------------------------------------------------------------------------------------------------- known folders
def known_folder(name: str, api: Any = None) -> Path | None:
    """Where Windows keeps Desktop / Downloads / Documents for this user (OneDrive moves them), or None when it cannot say."""
    guid = KNOWN_FOLDER_IDS.get(name.lower())
    if guid is None or not hostos._on_windows():
        return None
    try:
        got = (api or _shell_api()).known_folder(guid)
    except Exception:                                                # noqa: BLE001 -- "could not say" means: use the fallback
        return None
    return Path(got) if got else None


# --------------------------------------------------------------------------------------------------------------- registry
class Registry:
    """Reads under HKEY_CURRENT_USER. Absent is None / []; nothing here ever writes."""

    def get(self, key: str, value: str) -> str | None:
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as k:
                v, _ = winreg.QueryValueEx(k, value)
                return v if isinstance(v, str) else None
        except OSError:
            return None

    def dword(self, hive: str, key: str, value: str) -> int | None:
        """A DWORD under HKCU or HKLM. None only when the key or value is ABSENT; any other failure raises OSError, because the
        callers treat "could not read" as a refusal, never as "not set"."""
        import winreg
        root = {"HKCU": winreg.HKEY_CURRENT_USER, "HKLM": winreg.HKEY_LOCAL_MACHINE}[hive]
        try:
            with winreg.OpenKey(root, key) as k:
                v, kind = winreg.QueryValueEx(k, value)
        except FileNotFoundError:
            return None
        if kind != winreg.REG_DWORD:
            raise OSError(f"{value} is not a DWORD")
        return int(v)

    def subkeys(self, key: str) -> list[str]:
        import winreg
        out: list[str] = []
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as k:
                i = 0
                while True:
                    try:
                        out.append(winreg.EnumKey(k, i))
                    except OSError:
                        break
                    i += 1
        except OSError:
            pass
        return out


# ------------------------------------------------------------------------------------------------------------ cloud folders
@dataclass(frozen=True)
class CloudFolder:
    id: str                 # "onedrive" | "dropbox" | "gdrive" | "icloud" | "drive"
    name: str               # what the customer sees
    path: str
    kind: str = "cloud"     # "cloud" | "drive"
    trusted: bool = False   # named by the sync app itself (registry, its own settings file, the drive list), not guessed from a path
    drive_root: bool = False  # the folder IS a drive's root (``D:\\``, or Google Drive's virtual drive): allowed only from the drive list


@dataclass
class WindowsPlaces:
    """Everything the file browser asks Windows. Each field is replaceable, so a test on a Mac supplies a whole fake PC."""
    environ: Mapping[str, str] = field(default_factory=lambda: os.environ)
    registry: Any = field(default_factory=Registry)
    known: Callable[[str], Path | None] = known_folder
    drives: Callable[[], list[tuple[str, int, str]]] = lambda: _shell_api().logical_drives()
    read_text: Callable[[str], str | None] = lambda p: _read_text(p)
    system_root: str | None = None          # the drive Windows is installed on (``C:\\``); never offered as a place. None = %SystemDrive%


def _read_text(path: str) -> str | None:
    try:
        return Path(path).read_text(encoding="utf-8-sig")
    except (OSError, ValueError):
        return None


def _onedrive_label(folder: str) -> str:
    base = os.path.basename(folder.rstrip("\\/"))
    suffix = base[len("OneDrive"):].strip(" -_") if base.lower().startswith("onedrive") else ""
    return f"OneDrive ({suffix})" if suffix else "OneDrive"


def _dropbox_label(key: str, folder: str, both: bool) -> str:
    return f"Dropbox ({'business' if key == 'business' else 'personal'})" if both else "Dropbox"


def cloud_folders(home: str, places: WindowsPlaces) -> list[CloudFolder]:
    """Every cloud-sync folder Windows can name for this user, in a stable order. A folder is reported only when it is a
    directory right now; nothing is invented. Sources, most reliable first: the sync app's own record (OneDrive's registry
    entry and environment variables, Dropbox's ``info.json``, the Google Drive virtual drive), then the default folders in
    the profile (``%USERPROFILE%\\OneDrive``, ``Dropbox``, ``Google Drive``, ``iCloudDrive``)."""
    env = places.environ
    out: list[CloudFolder] = []
    seen: set[str] = set()

    def add(cf: CloudFolder) -> None:
        key = os.path.normcase(os.path.normpath(cf.path))
        if key in seen or not os.path.isdir(cf.path):
            return
        seen.add(key)
        out.append(cf)

    # Google Drive for desktop: a virtual drive (volume label "Google Drive") holding "My Drive". Listed before the drive loop so
    # the drive is named for what it is, not "Local Disk (G:)".
    try:
        drive_list = list(places.drives())
    except Exception as e:                                           # noqa: BLE001
        log.info("could not list the drives: %s", e)
        drive_list = []
    for root, kind, label in drive_list:
        if kind in (DRIVE_FIXED, DRIVE_REMOVABLE, DRIVE_REMOTE) and label.strip().lower() == "google drive":
            add(CloudFolder("gdrive", "Google Drive", root, trusted=True, drive_root=True))
    # OneDrive: its own record, then the variables it sets, then the default folder
    for sub in places.registry.subkeys(r"Software\Microsoft\OneDrive\Accounts"):
        folder = places.registry.get(rf"Software\Microsoft\OneDrive\Accounts\{sub}", "UserFolder")
        if folder:
            add(CloudFolder("onedrive", _onedrive_label(folder), folder, trusted=True))
    for var in ("OneDriveConsumer", "OneDriveCommercial", "OneDrive"):
        v = env.get(var)
        if v:
            add(CloudFolder("onedrive", _onedrive_label(v), v, trusted=True))
    # Dropbox: info.json lists the personal and the business folder
    for base in (env.get("LOCALAPPDATA"), env.get("APPDATA")):
        text = places.read_text(os.path.join(base, "Dropbox", "info.json")) if base else None
        if not text:
            continue
        try:
            info = json.loads(text)
        except ValueError:
            continue
        if not isinstance(info, dict):
            continue
        keys = [k for k in ("personal", "business") if isinstance(info.get(k), dict) and info[k].get("path")]
        for k in keys:
            add(CloudFolder("dropbox", _dropbox_label(k, info[k]["path"], len(keys) > 1), str(info[k]["path"]), trusted=True))
    # The default folders, which are only believed when they really are inside the profile
    for pid, name, rel in (("onedrive", "OneDrive", "OneDrive"), ("dropbox", "Dropbox", "Dropbox"),
                           ("gdrive", "Google Drive", "Google Drive"), ("gdrive", "Google Drive", "My Drive"),
                           ("icloud", "iCloud Drive", "iCloudDrive"), ("icloud", "iCloud Drive", "iCloud Drive")):
        add(CloudFolder(pid, name, os.path.join(home, rel)))
    # Other local drives (a second disk, a USB stick). The system drive is never one: it is the whole machine.
    system_root = os.path.normcase(places.system_root or ((env.get("SystemDrive") or "C:").rstrip("\\/") + "\\"))
    for root, kind, label in drive_list:
        if kind in (DRIVE_FIXED, DRIVE_REMOVABLE) and os.path.normcase(root) != system_root and label.strip().lower() != "google drive":
            nice = label.strip() or ("Removable Disk" if kind == DRIVE_REMOVABLE else "Local Disk")
            add(CloudFolder("drive", f"{nice} ({root[:2]})", root, kind="drive", trusted=True, drive_root=True))
    return out
