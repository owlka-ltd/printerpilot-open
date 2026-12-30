"""The blessed tuple: one set of versions that were tested together (plan section 1.3).

This module is a CONSUMER and a REPORTER. It reads what is installed, reads a manifest FILE, compares them,
and records a pin and the last tuple that sliced successfully. It never follows GitHub, never downloads
anything and never upgrades or changes an install: that is a later task, and a release that breaks the Orca
CLI (2.3.2 did) must not reach a customer.

SIGNATURE: the manifest carries a ``signature`` block, but the standard library has no public-key
verification, so verification is PLUGGABLE (``verifier``). With no verifier configured the manifest is reported
``verified: false`` with the reason. It is never described as trusted, and ``pin`` of a tuple that came from an
unverified manifest requires ``allow_unverified=True``.
"""
from __future__ import annotations

import hashlib
import json
import os
import plistlib
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from .. import paths
from . import intent as intent_mod
from .profiles import ProfileStore

DEFAULT_APP = Path("/Applications/OrcaSlicer.app")


def default_app() -> Path:
    """The Orca the hub runs: the Mac's app bundle; on Windows (slice W3) the folder holding ``orca-slicer.exe``."""
    from . import orca_install, orca_version, runner
    if orca_install.on_windows():
        return orca_install.app_folder(runner.orca_binary())
    return orca_version.app_bundle(runner.orca_binary()) or DEFAULT_APP     # the app that slices (orca_choice.py)
Verifier = Callable[[bytes, dict[str, Any]], bool]
_FIELDS = ("orca_version", "orca_sha256_per_platform", "profiles_version", "schema_version", "intent_map_version")


class ManifestError(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class BlessedTuple:
    orca_version: str
    orca_sha256_per_platform: dict[str, str]
    profiles_version: str
    schema_version: str
    intent_map_version: str

    def to_dict(self) -> dict[str, Any]:
        return {"orca_version": self.orca_version, "orca_sha256_per_platform": dict(self.orca_sha256_per_platform),
                "profiles_version": self.profiles_version, "schema_version": self.schema_version,
                "intent_map_version": self.intent_map_version}

    @classmethod
    def from_dict(cls, d: Any) -> "BlessedTuple":
        if not isinstance(d, dict):
            raise ManifestError("The blessed tuple must be a JSON object.")
        missing = [f for f in _FIELDS if f not in d]
        if missing:
            raise ManifestError(f"The blessed tuple is missing: {', '.join(missing)}.")
        for f in _FIELDS:
            if f == "orca_sha256_per_platform":
                sh = d[f]
                if not isinstance(sh, dict) or any(not isinstance(k, str) or not re.fullmatch(r"[0-9a-f]{64}", str(v))
                                                   for k, v in sh.items()):
                    raise ManifestError("orca_sha256_per_platform must map platform -> 64-hex sha256.")
            elif not isinstance(d[f], str) or not d[f].strip():
                raise ManifestError(f"{f} must be a non-empty string.")
        return cls(d["orca_version"], dict(d["orca_sha256_per_platform"]), d["profiles_version"],
                   d["schema_version"], d["intent_map_version"])

    def differences(self, other: "BlessedTuple") -> list[str]:
        """Names of the version fields that differ. The per-platform sha256 is about the DOWNLOADED asset; an
        installed app cannot be compared against it, so it is not part of this comparison."""
        return [f for f in _FIELDS if f != "orca_sha256_per_platform" and getattr(self, f) != getattr(other, f)]


@dataclass
class Manifest:
    blessed: BlessedTuple
    verified: bool
    verify_reason: str
    path: str

    def to_dict(self) -> dict[str, Any]:
        return {"tuple": self.blessed.to_dict(), "verified": self.verified,
                "verify_reason": self.verify_reason, "path": self.path}


def canonical(blessed: dict[str, Any]) -> bytes:
    """The exact bytes a signature covers."""
    return json.dumps(blessed, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def _vkey(v: str) -> tuple:
    return tuple(int(x) if x.isdigit() else 0 for x in re.split(r"[.\-]", v))


def state_dir() -> Path:
    return paths.data_dir() / "slicer" / "state"


def default_manifest_path() -> Path:
    return Path(os.environ.get("PRINTERPILOT_BLESSED_MANIFEST") or paths.data_dir() / "slicer" / "blessed.json")


class ManifestStore:
    def __init__(self, app: Path | None = None, profiles: ProfileStore | None = None,
                 manifest_path: Path | None = None, schema_dir: Path | None = None,
                 verifier: Verifier | None = None):
        self.app = Path(app) if app else default_app()
        self.profiles = profiles or ProfileStore()
        self.manifest_path = Path(manifest_path) if manifest_path else default_manifest_path()
        self.schema_dir = Path(schema_dir) if schema_dir else paths.data_dir() / "slicer"
        self.verifier = verifier

    # -- what is installed
    def installed_orca_version(self) -> str:
        try:
            info = plistlib.loads((self.app / "Contents" / "Info.plist").read_bytes())
            return str(info.get("CFBundleShortVersionString") or info.get("CFBundleVersion") or "unknown")
        except (OSError, plistlib.InvalidFileException, ValueError):
            from . import orca_install
            if orca_install.on_windows():     # slice W3: no Info.plist; the installer's registry entry, else `--help`
                return orca_install.installed_version(self.app) or "unknown"
            return "unknown"

    def installed_profiles_version(self) -> str:
        """The highest vendor-index version in the installed profile set (Orca stamps all vendors in step)."""
        best = ""
        for v in self.profiles.vendors():
            try:
                ver = self.profiles.vendor_index(v).version
            except Exception:
                continue
            if ver and (not best or _vkey(ver) > _vkey(best)):
                best = ver
        return best or "unknown"

    def installed_schema_version(self) -> str:
        from . import schema as schema_mod       # a generated file this hub would not serve is not "installed"
        files = sorted(self.schema_dir.glob("orca-schema-*.json")) if self.schema_dir.is_dir() else []
        tags = []
        for f in files:
            try:
                ok = schema_mod.untrusted_reason(json.loads(f.read_text(encoding="utf-8"))) is None
            except (OSError, ValueError):
                ok = False
            if ok:
                tags.append(f.stem[len("orca-schema-"):])
        # Only a list for the OrcaSlicer the hub slices with counts (orca_choice.py; service.schema_choice passes the
        # others over), so with the way-back flag set this says v2.4.2, not the newest file lying in the folder.
        from . import orca_choice, orca_version
        want = orca_version.normalise(orca_choice.active().version)
        tags = [t for t in tags if orca_version.normalise(t) == want]
        if not tags:                  # nothing generated here: the hub is running on the schema that ships with it
            active = orca_choice.active()
            if (Path(__file__).with_name("data") / active.schema_file).is_file():
                tags = [active.tag]
        return max(tags, key=_vkey) if tags else "unknown"

    def current(self) -> BlessedTuple:
        """What this machine actually has. Never raises: an unreadable part is reported as ``unknown``."""
        return BlessedTuple(self.installed_orca_version(), {}, self.installed_profiles_version(),
                            self.installed_schema_version(), intent_mod.load().version)

    # -- what the manifest says
    def available(self) -> Manifest | None:
        """The manifest file, or None if there is none. A malformed file raises ManifestError (not silence)."""
        if not self.manifest_path.is_file():
            return None
        try:
            doc = json.loads(self.manifest_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            raise ManifestError(f"The manifest {self.manifest_path} is unreadable: {e}") from None
        if not isinstance(doc, dict) or "blessed" not in doc:
            raise ManifestError("The manifest has no 'blessed' tuple.")
        blessed = BlessedTuple.from_dict(doc["blessed"])
        verified, reason = False, "no signature verifier is configured; the manifest is NOT trusted"
        sig = doc.get("signature")
        if self.verifier is not None:
            if not isinstance(sig, dict):
                reason = "the manifest carries no signature"
            else:
                try:
                    verified = bool(self.verifier(canonical(doc["blessed"]), sig))
                except Exception as e:                # a verifier that crashes has not verified anything
                    verified, reason = False, f"the signature check failed to run: {e}"
                else:
                    reason = "signature verified" if verified else "the signature does not match"
        return Manifest(blessed, verified, reason, str(self.manifest_path))

    # -- local state: pin and last good
    def _read_state(self, name: str) -> dict[str, Any] | None:
        try:
            d = json.loads((state_dir() / name).read_text(encoding="utf-8"))
            return d if isinstance(d, dict) else None
        except (OSError, ValueError):
            return None

    def _write_state(self, name: str, doc: dict[str, Any]) -> None:
        d = state_dir()
        d.mkdir(parents=True, exist_ok=True)
        tmp = d / f".{name}.tmp"
        tmp.write_text(json.dumps(doc, indent=1, sort_keys=True), encoding="utf-8")
        os.replace(tmp, d / name)

    def pinned(self) -> BlessedTuple | None:
        d = self._read_state("pinned.json")
        try:
            return BlessedTuple.from_dict(d["tuple"]) if d else None
        except (KeyError, ManifestError):
            return None

    def pin(self, t: BlessedTuple, *, allow_unverified: bool = False, source: str = "operator") -> BlessedTuple:
        """Record ``t`` as the tuple to stay on. Only the BlessedTuple type is accepted, and one that came from
        an unverified manifest is refused unless the caller says so."""
        if not isinstance(t, BlessedTuple):
            raise ManifestError("pin() takes a BlessedTuple.")
        m = self.available()
        if m is not None and m.blessed == t and not m.verified and not allow_unverified:
            raise ManifestError("That tuple comes from an unverified manifest; pass allow_unverified to pin it anyway.")
        self._write_state("pinned.json", {"tuple": t.to_dict(), "pinned_at": time.time(), "source": source})
        return t

    def unpin(self) -> None:
        try:
            (state_dir() / "pinned.json").unlink()
        except FileNotFoundError:
            pass

    def record_good(self, t: BlessedTuple) -> None:
        """Remember the tuple that last produced a successful slice."""
        self._write_state("last_good.json", {"tuple": t.to_dict(), "at": time.time()})

    def last_good(self) -> BlessedTuple | None:
        d = self._read_state("last_good.json")
        try:
            return BlessedTuple.from_dict(d["tuple"]) if d else None
        except (KeyError, ManifestError):
            return None

    # -- the report
    def report(self) -> dict[str, Any]:
        cur = self.current()
        out: dict[str, Any] = {"current": cur.to_dict(), "manifest": None, "matches_manifest": None, "differences": [],
                               "pinned": None, "last_good": None, "manifest_error": None, "auto_upgrade": False}
        try:
            m = self.available()
        except ManifestError as e:
            m = None
            out["manifest_error"] = e.reason
        if m is not None:
            diffs = cur.differences(m.blessed)
            out.update(manifest=m.to_dict(), matches_manifest=not diffs, differences=diffs)
        for name, getter in (("pinned", self.pinned), ("last_good", self.last_good)):
            t = getter()
            out[name] = t.to_dict() if t else None
        return out


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()
