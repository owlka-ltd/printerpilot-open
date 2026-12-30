"""Browsing the files on the Mac the hub runs on, so the phone can open a model from Desktop, Downloads,
Google Drive and the rest, the way Finder does.

docs/HUB-API-CONTRACT.md, "Files".

THREAT MODEL. The hub holds a token the phone presents, and this module must not turn that token into "read any
file on the Mac". It guards against ORDINARY mistakes and ordinary overreach: a path with `..` in it, a symlink in
Downloads that points at `~/.ssh`, a place that is not there any more, a hand-typed absolute path outside the
customer's own folders. It is not built to stop someone who already controls the Mac.

HOW CONFINEMENT WORKS. Every path is checked in this order, and the check is on the path AFTER symlinks are
resolved, never on the text the caller sent:

  1. It must be a non-empty absolute path with no NUL byte and no `..` segment (refused before any resolving).
  2. `os.path.realpath` resolves every symlink. The result must sit inside an ALLOWED ROOT: the customer's home
     folder, a cloud-sync folder that was DETECTED on this Mac, or a place the customer explicitly added. A
     symlink that walks out lands outside every root and is refused.
  3. Relative to the root it sits in, no component may start with a dot (`.ssh`, `.aws`, `.git`), and inside the
     home root the first component may not be `Library` (cloud-sync folders under `~/Library/CloudStorage` and
     iCloud's folder are roots of their own, so they pass; the rest of `~/Library` does not).

A symlink met while LISTING is resolved by the same rule and silently left out when it leads somewhere not
allowed, so a listing never even names a way out.

Nothing is invented: a place is listed only if it exists on this Mac right now.
"""
from __future__ import annotations

import glob
import json
import os
import stat
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import hostos, paths, winshell
from .adapt.engine import INSPECTABLE

MAX_ENTRIES = 5000          # a folder bigger than this is cut short and says so (`truncated`)

_KIND = {".3mf": "3mf", ".stl": "stl", ".gcode": "gcode", ".gco": "gcode", ".gc": "gcode"}


class FileBrowseError(Exception):
    def __init__(self, status: int, reason: str, fix: str = ""):
        super().__init__(reason)
        self.status, self.reason, self.fix = status, reason, fix


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _real(p: str | Path) -> str:
    return os.path.realpath(str(p))


def _inside(path: str, root: str) -> bool:
    # normcase: Windows ignores case in a path (and `os.path.normcase` is the identity on a Mac, so nothing changes there)
    path, root = os.path.normcase(path), os.path.normcase(root)
    return path == root or path.startswith(root.rstrip(os.sep) + os.sep)


def _is_fs_root(real: str, path_module: Any = os.path) -> bool:
    """``/`` on a Mac; ``C:\\`` (any drive's root) on Windows. ``path_module`` lets a test ask what Windows would say."""
    return path_module.dirname(real) == real


# What Windows keeps in a profile that is not the customer's: AppData (settings, caches, browser profiles, saved logins) and the
# old-style junction names that point at it. On a drive's root: the bin and the volume's own records.
_WIN_HIDDEN_IN_HOME = frozenset({"appdata", "application data", "local settings", "cookies", "nethood", "printhood",
                                 "recent", "sendto", "start menu", "templates", "ntuser.dat"})
_WIN_HIDDEN_ON_DRIVE = frozenset({"$recycle.bin", "system volume information", "recovery", "$winreagent", "config.msi"})
_REPARSE_POINT = 0x400


class FileBrowser:
    """``home`` and ``volumes`` are injectable so tests never look at the real Mac. ``extra`` overrides the
    explicitly-added places (default: ``<config>/file_places.json``, a JSON list of absolute folder paths).

    EXPLICIT PLACES ARE TRUSTED MORE THAN DETECTED ONES, deliberately, and a reviewer asked for this to
    be said out loud so the difference is not later read as a bug. A DETECTED cloud folder is vetted by
    ``_cloud_root_ok`` -- it can be hijacked by a symlink the customer did not mean to create, which is
    an accident we defend against. An EXPLICIT place is a line the customer typed into their own config
    file; nothing in this repo ever writes it. Naming ``~/.ssh`` there is a deliberate choice, and
    refusing it would be overriding the owner of the machine rather than protecting them. The two rule
    sets therefore differ on purpose."""

    def __init__(self, home: Path | None = None, volumes: Path | None = None, extra: list[str] | None = None,
                 pinned: Path | None = None, windows: "winshell.WindowsPlaces | None | bool" = None):
        self._home = home
        self._pinned = pinned
        self._volumes = volumes
        self._extra = extra
        # Windows' own places (drives, OneDrive, Dropbox, Google Drive, iCloud, the real Desktop/Downloads/Documents). None = ask
        # Windows if this IS Windows; False = never (a test of the Mac rules); an object = a stand-in PC. A Mac never reads it.
        self._win = windows

    def _windows(self) -> "winshell.WindowsPlaces | None":
        if self._win is False:
            return None
        if self._win is not None:
            return self._win        # type: ignore[return-value]
        if hostos._on_windows():
            self._win = winshell.WindowsPlaces()
            return self._win
        return None

    # -- where things are
    @property
    def home(self) -> str:
        return _real(self._home if self._home is not None else Path.home())

    def _volumes_dir(self) -> Path:
        return self._volumes if self._volumes is not None else Path("/Volumes")

    def _extra_places(self) -> list[tuple[str, str]]:
        """(name, real path) for each explicitly added place that exists. The filesystem root is never one."""
        raw: list[Any]
        if self._extra is not None:
            raw = list(self._extra)
        else:
            try:
                raw = json.loads((paths.config_dir() / "file_places.json").read_text(encoding="utf-8"))
                if not isinstance(raw, list):
                    raw = []
            except (OSError, ValueError):
                raw = []
        out = []
        for item in raw:
            if not isinstance(item, str) or not os.path.isabs(item):
                continue
            real = _real(item)
            if not _is_fs_root(real) and os.path.isdir(real):
                out.append((os.path.basename(real) or real, real))
        return out

    def _cloud_root_ok(self, real: str) -> bool:
        """A detected cloud folder is a root, so it gets the same checks a path would. A link such as `~/Dropbox`
        pointing at `/` or `~/.ssh` (people do make them) must not turn its target into something browsable."""
        if _is_fs_root(real):
            return False
        home = self.home
        if self._windows() is not None:
            return self._win_root_ok(real)
        if _inside(real, home):
            rel = [c for c in real[len(home):].split(os.sep) if c]
            if any(c.startswith(".") for c in rel):
                return False
            if rel and rel[0].casefold() == "library":
                # only the two places cloud apps really live under ~/Library, and a folder inside them
                return len(rel) >= 3 and rel[1] in ("CloudStorage", "Mobile Documents")
            return True
        # outside home: only a mounted volume (an external drive, /Volumes/GoogleDrive), never an arbitrary folder
        vols = _real(self._volumes_dir())
        if real == vols or not _inside(real, vols):
            return False
        return not any(c.startswith(".") for c in real[len(vols):].split(os.sep) if c)

    def _win_root_ok(self, real: str) -> bool:
        """A detected folder on Windows. Inside the profile it gets the Mac's checks (no dot folders, never AppData); outside it,
        it is only believed when a sync app or Windows itself named it (``_win_trusted``), never because a link in the profile
        points there."""
        home = self.home
        if _inside(real, home):
            rel = [c for c in real[len(home):].split(os.sep) if c]
            return not any(c.startswith(".") for c in rel) and not (rel and rel[0].casefold() in _WIN_HIDDEN_IN_HOME)
        return os.path.normcase(real) in self._win_trusted and not any(
            c.startswith(".") or c.casefold() in _WIN_HIDDEN_ON_DRIVE for c in real.split(os.sep)[1:] if c)

    _win_trusted: frozenset = frozenset()
    _drive_roots: frozenset = frozenset()      # the roots (normcased) of drives offered as places: their bin and volume records are hidden

    def _hidden_names(self, real: str) -> frozenset:
        """Names that are not the customer's in this folder, on Windows: AppData and its old names in the profile, the bin and
        volume records at the top of a drive. Empty elsewhere (and always on a Mac)."""
        if self._windows() is None:
            return frozenset()
        if os.path.normcase(real) == os.path.normcase(self.home):       # Windows paths ignore case
            return _WIN_HIDDEN_IN_HOME
        if os.path.normcase(real) in self._drive_roots or _is_fs_root(real):
            return _WIN_HIDDEN_ON_DRIVE
        return frozenset()

    def _windows_candidates(self, w: "winshell.WindowsPlaces") -> list[tuple[str, str, str, str]]:
        """(id, name, path, kind) for the cloud folders and extra drives Windows can name."""
        found = winshell.cloud_folders(self.home, w)
        self._win_trusted = frozenset(os.path.normcase(_real(f.path)) for f in found if f.trusted)
        self._drive_roots = frozenset(os.path.normcase(_real(f.path)) for f in found if f.drive_root)
        out = []
        for f in found:
            # A drive's own root is a place only because the drive list named it; everything else gets the folder checks.
            if f.drive_root or self._cloud_root_ok(_real(f.path)):
                out.append((f.id, f.name, f.path, f.kind))
        return out

    def _cloud_candidates(self) -> list[tuple[str, str, str]]:
        """(id, name, path) for every cloud-sync folder that EXISTS. Detected, never assumed."""
        w = self._windows()
        if w is not None:
            return [(cid, name, path) for cid, name, path, _ in self._windows_candidates(w)]
        home = glob.escape(self.home)      # a home folder containing [ or * must match itself, not a pattern
        vols = glob.escape(str(self._volumes_dir()))
        found: list[tuple[str, str, str]] = []

        def add(cid: str, name: str, pattern: str, strip: str = "") -> None:
            for p in sorted(glob.glob(pattern)):
                if os.path.isdir(p) and self._cloud_root_ok(_real(p)):
                    label = name
                    if strip:
                        suffix = os.path.basename(p)[len(strip):].strip(" -_")
                        if suffix:
                            label = f"{name} ({suffix})"
                    found.append((cid, label, p))

        add("gdrive", "Google Drive", f"{home}/Library/CloudStorage/GoogleDrive-*", "GoogleDrive")
        add("gdrive", "Google Drive", f"{home}/Google Drive")
        add("gdrive", "Google Drive", f"{vols}/GoogleDrive")
        add("dropbox", "Dropbox", f"{home}/Dropbox")
        add("dropbox", "Dropbox", f"{home}/Library/CloudStorage/Dropbox*", "Dropbox")
        add("onedrive", "OneDrive", f"{home}/OneDrive*", "OneDrive")
        add("onedrive", "OneDrive", f"{home}/Library/CloudStorage/OneDrive-*", "OneDrive")
        add("icloud", "iCloud Drive", f"{home}/Library/Mobile Documents/com~apple~CloudDocs")
        return found

    def places(self) -> list[dict[str, Any]]:
        home = self.home
        out: list[dict[str, Any]] = []
        seen: set[str] = set()

        def put(pid: str, name: str, kind: str, path: str) -> None:
            real = _real(path)
            if real in seen or not os.path.isdir(real):
                return
            seen.add(real)
            out.append({"id": pid, "name": name, "kind": kind, "path": real})

        # THE CUSTOMER'S PRINTERPILOT FOLDER IS ALWAYS FIRST, above Desktop, Downloads and the cloud drives (it "becomes the
        # top option for every menu navigation for opening a file"). Listed only while it exists; the hub creates it
        # (folder.py), and an absent place is never invented here.
        put("printerpilot", "PrinterPilot", "folder",
            str(self._pinned if self._pinned is not None else paths.printerpilot_folder()))
        w = self._windows()
        for pid, name in (("desktop", "Desktop"), ("downloads", "Downloads"), ("documents", "Documents")):
            # Windows says where these are (OneDrive's "back up my folders" moves them out of the profile); the profile's own
            # folder of that name is the fallback, and is what a Mac always uses.
            moved = w.known(pid) if w is not None else None
            put(pid, name, "folder", str(moved) if moved else os.path.join(home, name))
        put("home", "Home", "folder", home)
        counts: dict[str, int] = {}
        if w is not None:
            detected = self._windows_candidates(w)
        else:
            detected = [(cid, name, path, "cloud") for cid, name, path in self._cloud_candidates()]
        for cid, name, path, kind in detected:
            counts[cid] = counts.get(cid, 0) + 1
            put(cid if counts[cid] == 1 else f"{cid}-{counts[cid]}", name, kind, path)
        for i, (name, path) in enumerate(self._extra_places()):
            put(f"place-{i + 1}", name, "folder", path)
        return out

    def _roots(self) -> list[str]:
        return [p["path"] for p in self.places()]

    # -- the one gate
    def resolve(self, raw: Any, roots: list[str] | None = None) -> str:
        """The real path for ``raw`` if it may be browsed; otherwise a FileBrowseError. Every read goes through
        here, so there is one place to get right. ``roots`` lets a caller that checks many paths in a row
        look the roots up once."""
        if not isinstance(raw, str) or not raw.strip():
            raise FileBrowseError(422, "path is required.", "Pick a place or a folder first.")
        if "\x00" in raw or not os.path.isabs(raw):
            raise FileBrowseError(400, "That is not a path the hub can open.", "Start from one of the places the hub lists.")
        if ".." in raw.replace("\\", "/").split("/"):
            raise FileBrowseError(400, "A path may not contain \"..\".", "Open the folder by name instead.")
        real = _real(raw)
        # The most specific root wins, so a cloud folder under ~/Library is judged as itself, not as "Library".
        roots = sorted((r for r in (self._roots() if roots is None else roots) if _inside(real, r)),
                       key=len, reverse=True)
        if not roots:
            raise FileBrowseError(403, "That folder is not one the hub shares.",
                                  "Only your home folder and your cloud-sync folders can be browsed.")
        root = roots[0]
        rel = [c for c in real[len(root):].split(os.sep) if c]
        if any(c.startswith(".") for c in rel):
            raise FileBrowseError(403, "Hidden files and folders are not shared.", "")
        # casefold: the Mac's disk ignores case, so `~/library` IS `~/Library` and must be refused as one.
        if root == self.home and rel and rel[0].casefold() == "library":
            raise FileBrowseError(403, "System folders are not shared.", "")
        if rel and rel[0].casefold() in self._hidden_names(root):
            raise FileBrowseError(403, "System folders are not shared.", "")
        return real

    def _allowed(self, raw: str, roots: list[str] | None = None) -> str | None:
        try:
            return self.resolve(raw, roots)
        except FileBrowseError:
            return None

    # -- reading
    def list_dir(self, raw: Any) -> dict[str, Any]:
        roots = self._roots()
        real = self.resolve(raw, roots)
        if not os.path.exists(real):
            raise FileBrowseError(404, "That folder is not there any more.", "Go back and pick it again.")
        if not os.path.isdir(real):
            raise FileBrowseError(422, "That is a file, not a folder.", "")
        entries: list[dict[str, Any]] = []
        truncated = False
        win = self._windows() is not None
        hidden_here = self._hidden_names(real)
        try:
            with os.scandir(real) as it:
                for de in it:
                    if de.name.startswith(".") or (real == self.home and de.name.casefold() == "library"):
                        continue
                    if de.name.casefold() in hidden_here:
                        continue                 # Windows: AppData and its old names; a drive's bin and volume records
                    lexical = os.path.join(real, de.name)
                    if self._is_link(de, win) and self._allowed(lexical, roots) is None:
                        continue                 # a link that leads somewhere not shared is not even named
                    try:
                        st = de.stat()           # follows a link: the size and date are the target's
                    except OSError:
                        continue                 # a broken link, or a file that vanished mid-listing
                    is_dir = stat.S_ISDIR(st.st_mode)
                    if not is_dir and not stat.S_ISREG(st.st_mode):
                        continue
                    if len(entries) >= MAX_ENTRIES:
                        truncated = True
                        break
                    kind = None if is_dir else _KIND.get(os.path.splitext(de.name)[1].lower())
                    e: dict[str, Any] = {"name": de.name, "path": lexical, "is_dir": is_dir,
                                         "modified": _iso(st.st_mtime), "is_model": kind is not None}
                    if not is_dir:
                        e["size"] = st.st_size
                    if kind:
                        e["kind"] = kind
                    entries.append(e)
        except PermissionError:
            raise FileBrowseError(403, "macOS has not let the hub open this folder.",
                                  "On the Mac, open System Settings, Privacy & Security, Files and Folders (or Full "
                                  "Disk Access) and allow the PrinterPilot hub.") from None
        except OSError as e:
            raise FileBrowseError(500, "The hub could not read that folder.", e.strerror or "") from None
        entries.sort(key=lambda x: (not x["is_dir"], x["name"].lower()))
        parent = os.path.dirname(real)
        return {"path": real, "name": os.path.basename(real) or real,
                "parent": parent if self._allowed(parent, roots) is not None else None,
                "entries": entries, "truncated": truncated}

    @staticmethod
    def _is_link(de: "os.DirEntry[str]", win: bool) -> bool:
        """A symlink anywhere; on Windows also a junction or any other reparse point (OneDrive's not-downloaded placeholders are
        reparse points too, and they pass: the check is where they LEAD)."""
        if de.is_symlink():
            return True
        if win:
            try:
                return bool(getattr(de.stat(follow_symlinks=False), "st_file_attributes", 0) & _REPARSE_POINT)
            except OSError:
                return False
        return False

    def model_file(self, raw: Any) -> str:
        """The real path of a model file the customer chose, for reading its bytes. Only model suffixes: this
        is not a way to download an arbitrary file out of Documents."""
        real = self.resolve(raw)
        if not os.path.isfile(real):
            raise FileBrowseError(404, "That file is not there any more.", "Go back and pick it again.")
        if os.path.splitext(real)[1].lower() not in INSPECTABLE:
            raise FileBrowseError(422, f"{os.path.basename(real)} is not a kind of file the hub can use.",
                                  "Choose a 3MF, STL or G-code file.")
        return real
