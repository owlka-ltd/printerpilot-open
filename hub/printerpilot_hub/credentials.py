"""Printer credentials live in the macOS Keychain (service `printerpilot-hub`, account = printer id), or on Windows
in Credential Manager (`CredManStore`, target `printerpilot-hub/<account>`). `default_store` picks the right one.

The printer config file (~/.config/printerpilot/printers.json) never holds a secret.
Note: `security add-generic-password -w` takes the value on the command line, so it is briefly visible
to other local processes of the same user. That is the standard trade-off of the `security` tool.
"""
from __future__ import annotations

import json
import subprocess
import sys
import threading
from typing import Any, Protocol

SERVICE = "printerpilot-hub"

#: `security`'s exit code for errSecItemNotFound -- "there is no such item", which is an ordinary answer.
#: EVERY OTHER non-zero code means the question could not be ASKED: the login keychain is locked, this is an
#: SSH session with no GUI login session to read it from, or the `security` tool is not there at all.
#: Measured on macOS 25.6: a lookup for an item that does not exist exits 44.
ITEM_NOT_FOUND = 44


class StoreUnavailable(Exception):
    """The store could not be consulted, which is NOT the same as holding nothing.

    This distinction is the whole reason this class exists. `get` collapses both cases to `None`, which is
    right for a printer's credentials (no answer and no item both mean "this printer is not set up yet") and
    CATASTROPHIC for the hub's relay identity: a caller that reads "the Keychain has no identity" from a
    Keychain it simply could not read would generate a fresh one, and a new identity unpairs every phone the
    customer owns. Callers holding something irreplaceable use `get_strict` and handle this.

    The message never carries the item's value, or `security`'s own output, which can quote what it was asked.
    """


class CredentialStore(Protocol):
    def get(self, printer_id: str) -> dict[str, Any] | None: ...
    def get_strict(self, printer_id: str) -> dict[str, Any] | None: ...
    def set(self, printer_id: str, creds: dict[str, Any]) -> None: ...
    def delete(self, printer_id: str) -> bool: ...


class KeychainStore:
    def __init__(self, service: str = SERVICE) -> None:
        self.service = service

    def get(self, printer_id: str) -> dict[str, Any] | None:
        """None for an absent item AND for a Keychain that could not be read. Unchanged behaviour: printer
        credentials, LLM keys and the APNs key all treat "no answer" as "not set up", and say so to the
        customer rather than failing. Anything irreplaceable wants `get_strict` instead."""
        try:
            return self.get_strict(printer_id)
        except StoreUnavailable:
            return None

    def _read_raw_strict(self, account: str) -> str | None:
        """The item's text exactly as stored, stripped. None ONLY when the Keychain was read and holds no such item;
        `StoreUnavailable` when it could not be read or the item is empty. Shared by the JSON reader and the raw one."""
        try:
            r = subprocess.run(["security", "find-generic-password", "-s", self.service, "-a", account, "-w"],
                               capture_output=True, text=True)
        except OSError as e:
            raise StoreUnavailable(f"the Keychain could not be reached ({type(e).__name__})") from None
        if r.returncode == ITEM_NOT_FOUND:
            return None
        if r.returncode != 0:
            # Never `r.stderr`: it echoes the query. Say only the code, which is what identifies the fault.
            raise StoreUnavailable(f"the Keychain refused the lookup (security exit {r.returncode})")
        if not r.stdout.strip():
            raise StoreUnavailable("the Keychain returned an empty value")
        return r.stdout.strip()

    def get_strict(self, printer_id: str) -> dict[str, Any] | None:
        """None ONLY when the Keychain was read and holds no such item. Raises `StoreUnavailable` when it
        could not be read, and when the item is there but is not the JSON we stored -- a damaged item must
        never be reported as an absent one."""
        raw = self._read_raw_strict(printer_id)
        if raw is None:
            return None
        try:
            doc = json.loads(raw)
        except ValueError:
            raise StoreUnavailable("the Keychain entry is not in the expected shape") from None
        if not isinstance(doc, dict):
            raise StoreUnavailable("the Keychain entry is not in the expected shape")
        return doc

    def get_secret_strict(self, account: str) -> str | None:
        """A plain-text secret that someone else put in the Keychain (not JSON written by this hub), such as a
        camera's password under service `printer-credentials`. Same strictness as `get_strict`: None means the Keychain
        was read and has no such item; `StoreUnavailable` means it could not be asked. The value is returned to the
        caller and goes nowhere else: no exception, log line or argv ever carries it."""
        return self._read_raw_strict(account)

    def set(self, printer_id: str, creds: dict[str, Any]) -> None:
        r = subprocess.run(["security", "add-generic-password", "-U", "-s", self.service, "-a", printer_id,
                            "-w", json.dumps(creds, separators=(",", ":"))], capture_output=True, text=True)
        if r.returncode != 0:
            raise RuntimeError("could not write to the Keychain")

    def delete(self, printer_id: str) -> bool:
        r = subprocess.run(["security", "delete-generic-password", "-s", self.service, "-a", printer_id],
                           capture_output=True, text=True)
        return r.returncode == 0


# ---------------------------------------------------------------------------------------------- Windows
#: Credential Manager's own answer for "there is no such credential": the ONLY code that means absent.
ERROR_NOT_FOUND = 1168

#: CRED_MAX_CREDENTIAL_BLOB_SIZE for a generic credential (5 * 512). A bigger value is refused in words.
CRED_BLOB_LIMIT = 2560

_CRED_TYPE_GENERIC = 1
_CRED_PERSIST_LOCAL_MACHINE = 2         # survives a restart and a log-off; never roams to another PC


class CredError(Exception):
    """A Credential Manager call failed. `code` is the Windows error code; there is never a value in it."""

    def __init__(self, code: int, what: str = "") -> None:
        super().__init__(f"{what} (Windows error {code})" if what else f"Windows error {code}")
        self.code = code


class _CredApi:
    """advapi32's CredReadW / CredWriteW / CredDeleteW / CredFree, built on first use (never at import: this
    module is imported on a Mac). The store talks to this and to nothing else, so a test supplies a fake with the
    same three methods. Every method raises `CredError`; `read` and `delete` return None / False for not found."""

    def __init__(self) -> None:
        import ctypes
        from ctypes import wintypes
        self._ct = ctypes
        adv = self._adv = ctypes.WinDLL("advapi32", use_last_error=True)

        class FILETIME(ctypes.Structure):
            _fields_ = [("dwLowDateTime", wintypes.DWORD), ("dwHighDateTime", wintypes.DWORD)]

        class CREDENTIALW(ctypes.Structure):
            _fields_ = [("Flags", wintypes.DWORD), ("Type", wintypes.DWORD), ("TargetName", wintypes.LPWSTR),
                        ("Comment", wintypes.LPWSTR), ("LastWritten", FILETIME),
                        ("CredentialBlobSize", wintypes.DWORD), ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
                        ("Persist", wintypes.DWORD), ("AttributeCount", wintypes.DWORD),
                        ("Attributes", ctypes.c_void_p), ("TargetAlias", wintypes.LPWSTR),
                        ("UserName", wintypes.LPWSTR)]

        self._CRED = CREDENTIALW
        adv.CredReadW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                  ctypes.POINTER(ctypes.POINTER(CREDENTIALW))]
        adv.CredReadW.restype = wintypes.BOOL
        adv.CredWriteW.argtypes = [ctypes.POINTER(CREDENTIALW), wintypes.DWORD]
        adv.CredWriteW.restype = wintypes.BOOL
        adv.CredDeleteW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
        adv.CredDeleteW.restype = wintypes.BOOL
        adv.CredFree.argtypes = [ctypes.c_void_p]
        adv.CredFree.restype = None

    def read(self, target: str) -> bytes | None:
        ct = self._ct
        out = ct.POINTER(self._CRED)()
        if not self._adv.CredReadW(target, _CRED_TYPE_GENERIC, 0, ct.byref(out)):
            code = ct.get_last_error()
            if code == ERROR_NOT_FOUND:
                return None
            raise CredError(code, "CredReadW failed")
        try:
            c = out.contents
            return ct.string_at(c.CredentialBlob, c.CredentialBlobSize) if c.CredentialBlobSize else b""
        finally:
            self._adv.CredFree(out)

    def write(self, target: str, user: str, blob: bytes) -> None:
        ct = self._ct
        buf = ct.create_string_buffer(blob, len(blob) or 1)
        cred = self._CRED()
        cred.Type, cred.TargetName, cred.UserName = _CRED_TYPE_GENERIC, target, user
        cred.Persist = _CRED_PERSIST_LOCAL_MACHINE
        cred.CredentialBlobSize = len(blob)
        cred.CredentialBlob = ct.cast(buf, ct.POINTER(ct.c_ubyte))
        if not self._adv.CredWriteW(ct.byref(cred), 0):
            raise CredError(ct.get_last_error(), "CredWriteW failed")

    def delete(self, target: str) -> bool:
        if self._adv.CredDeleteW(target, _CRED_TYPE_GENERIC, 0):
            return True
        code = self._ct.get_last_error()
        if code == ERROR_NOT_FOUND:
            return False
        raise CredError(code, "CredDeleteW failed")


_cred_api: Any = None
_cred_api_lock = threading.Lock()


def _real_cred_api() -> Any:
    global _cred_api
    with _cred_api_lock:
        if _cred_api is None:
            _cred_api = _CredApi()
        return _cred_api


class CredManStore:
    """The same contract as `KeychainStore`, over Windows Credential Manager. Generic credentials, target
    `<service>/<account>`, the JSON as the blob, filed under the signed-in user (Credential Manager is per-user,
    which is why the Windows hub is a per-user task and not a service).

    STRICT, exactly like the Keychain: `ERROR_NOT_FOUND` alone means absent. Any other error means the question
    could not be asked, and `get_strict` raises `StoreUnavailable` -- a store that could not be read must never
    be mistaken for one that holds nothing, or the hub mints a new relay identity and unpairs every phone.

    Nothing secret is ever put in an exception, a log line or argv: the value only ever travels through the
    advapi32 call's memory. A value over `CRED_BLOB_LIMIT` bytes is refused with a sentence, not truncated."""

    def __init__(self, service: str = SERVICE, api: Any = None) -> None:
        self.service = service
        self._api = api

    def _target(self, account: str) -> str:
        return f"{self.service}/{account}"

    def _a(self) -> Any:
        return self._api if self._api is not None else _real_cred_api()

    def get(self, printer_id: str) -> dict[str, Any] | None:
        try:
            return self.get_strict(printer_id)
        except StoreUnavailable:
            return None

    def get_strict(self, printer_id: str) -> dict[str, Any] | None:
        try:
            blob = self._a().read(self._target(printer_id))
        except CredError as e:
            if e.code == ERROR_NOT_FOUND:             # the real layer already answers this with None; a layer that raises it means the same
                return None
            raise StoreUnavailable(f"Windows Credential Manager refused the lookup (Windows error {e.code})") from None
        except OSError as e:
            raise StoreUnavailable(f"Windows Credential Manager could not be reached ({type(e).__name__})") from None
        if blob is None:
            return None
        if not blob.strip():
            raise StoreUnavailable("Windows Credential Manager returned an empty value")
        try:
            doc = json.loads(blob.decode("utf-8"))
        except ValueError:
            raise StoreUnavailable("the Credential Manager entry is not in the expected shape") from None
        if not isinstance(doc, dict):
            raise StoreUnavailable("the Credential Manager entry is not in the expected shape")
        return doc

    def set(self, printer_id: str, creds: dict[str, Any]) -> None:
        blob = json.dumps(creds, separators=(",", ":")).encode("utf-8")
        if len(blob) > CRED_BLOB_LIMIT:
            raise RuntimeError(f"that is too large for Windows Credential Manager "
                               f"({len(blob)} bytes; the limit is {CRED_BLOB_LIMIT})")
        try:
            self._a().write(self._target(printer_id), printer_id, blob)
        except (CredError, OSError):
            raise RuntimeError("could not write to Windows Credential Manager") from None

    def delete(self, printer_id: str) -> bool:
        try:
            return bool(self._a().delete(self._target(printer_id)))
        except (CredError, OSError):
            return False


def default_store(service: str = SERVICE) -> "CredentialStore":
    """The platform's secret store: the Keychain on a Mac (exactly what was constructed before), Credential Manager
    on Windows."""
    if sys.platform == "win32":
        return CredManStore(service)
    return KeychainStore(service)


class MemoryStore:
    """Test double. A Keychain item is only readable from a GUI login session, so the real store cannot be
    used by a test: it would pass on the Mac's own desktop and fail over SSH and on a build machine.

    `fail_set` and `fail_get` make the two failures that matter reachable without a Keychain: a write that is
    refused, and a store that cannot be read at all. `fail_set` raises the SAME message the real
    `KeychainStore` raises, so a test asserting nothing secret escapes is asserting on the real string.
    """

    def __init__(self, *, fail_set: bool = False, fail_get: bool = False) -> None:
        self.data: dict[str, dict[str, Any]] = {}
        self.fail_set, self.fail_get = fail_set, fail_get

    def get(self, printer_id):
        try:
            return self.get_strict(printer_id)
        except StoreUnavailable:
            return None

    def get_strict(self, printer_id):
        if self.fail_get:
            raise StoreUnavailable("the Keychain could not be read (test double)")
        return self.data.get(printer_id)

    def get_secret_strict(self, account):
        """Test double for `KeychainStore.get_secret_strict`: `raw` holds plain-text secrets by account."""
        if self.fail_get:
            raise StoreUnavailable("the Keychain could not be read (test double)")
        return getattr(self, "raw", {}).get(account)

    def set(self, printer_id, creds):
        if self.fail_set:
            raise RuntimeError("could not write to the Keychain")
        self.data[printer_id] = dict(creds)

    def delete(self, printer_id):
        return self.data.pop(printer_id, None) is not None
