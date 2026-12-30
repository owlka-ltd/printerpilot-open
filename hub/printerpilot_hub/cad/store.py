"""Designs on disk, as the ``.printerpilot`` bundle of docs/SPEC-PROJECT-DOCUMENT.md, restricted to what a CAD design
needs. A design is a REVISION CHAIN: an edit adds a revision and never touches an earlier one.

    <root>/<design id>.printerpilot/
        manifest.json          format "1.0", who made it, the compatibility tuple at creation
        originals/<sha256>     pictures the customer supplied, byte for byte, named by their own hash (2.2)
        revisions/<ulid>/
            features.json      our model: the part description (2.4: unknown top-level keys carried verbatim)
            revision.json      id, seq, parent, who and why (intent), the measured numbers
            checks.json        what was measured and what the printer checks said, at the time
            stamp.json         the exact kernel that produced it (2.3)
            geometry.step / .stl / .3mf / .glb   the FROZEN geometry (2.5): printable and viewable even if the
                               kernel is upgraded and ``features.json`` can no longer be replayed
        head                   the revision the customer is looking at
        .lock                  single writer (2.7): flock, carrying pid and time

INVARIANTS enforced here and pinned by ``test_cad_store.py``:
  * A revision directory is written once, in a scratch name, and moved into place by ONE rename; nothing is ever
    written inside a published revision, so a crash leaves either no revision or a whole one.
  * ``head`` moves only after the revision it names is in place.
  * A damaged revision never hides the others: listing and ``head`` skip it and say so.
  * Originals are content-addressed, so storing the same picture twice is one file and an existing one is never
    rewritten.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import shutil
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from .. import filelock, hostos

FORMAT = "1.0"
GEOMETRY_FILES = ("geometry.step", "geometry.stl", "geometry.3mf", "geometry.glb")
# A design that starts from a mesh (the ``mesh`` step) has every file but a STEP: a STEP holds exact surfaces, a mesh has only
# triangles (``builder.MESH_FORMATS``).
MESH_GEOMETRY_FILES = ("geometry.stl", "geometry.3mf", "geometry.glb")
MAX_MODEL_BYTES = 150 * 1024 * 1024      # a model a design starts from: the same ceiling as the mesh tools' own input
EXPORTS = {"step": "geometry.step", "stl": "geometry.stl", "3mf": "geometry.3mf", "glb": "geometry.glb"}
_CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
LOCK_WAIT_S = 10.0
MAX_ASSET_BYTES = 1_000_000


class StoreError(Exception):
    def __init__(self, status: int, reason: str, fix: str = ""):
        super().__init__(reason)
        self.status, self.reason, self.fix = status, reason, fix


def ulid() -> str:
    """A sortable id: 48 bits of milliseconds then 80 random bits, Crockford base32 (the shape the spec names)."""
    n = (int(time.time() * 1000) << 80) | secrets.randbits(80)
    return "".join(_CROCKFORD[(n >> s) & 31] for s in range(125, -1, -5))


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _slug(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:32].strip("-")
    return s or "design"


def _write_json(path: Path, doc: Any) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(doc, indent=1, sort_keys=False, ensure_ascii=False) + "\n", encoding="utf-8")
    hostos.replace(tmp, path)


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


class DesignStore:
    def __init__(self, root: Path):
        self.root = Path(root)

    # -- locating
    def dir(self, design_id: str) -> Path:
        if not isinstance(design_id, str) or not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,62}", design_id):
            raise StoreError(404, "No such design.")
        d = self.root / f"{design_id}.printerpilot"
        if not d.is_dir():
            raise StoreError(404, "No such design.")
        return d

    def assets_dir(self, design_id: str) -> Path:
        return self.dir(design_id) / "originals"

    # -- the single writer
    @contextmanager
    def _writer(self, d: Path) -> Iterator[None]:
        lock = d / ".lock"
        fd = os.open(lock, os.O_RDWR | os.O_CREAT, 0o644)
        try:
            deadline = time.monotonic() + LOCK_WAIT_S
            while True:
                if filelock.try_lock(fd):
                    break
                if time.monotonic() > deadline:
                    raise StoreError(409, "Another change to this design is still being saved.",
                                     "Wait a moment and try again.")
                time.sleep(0.05)
            os.ftruncate(fd, 0)
            os.write(fd, json.dumps({"pid": os.getpid(), "at": now_iso()}).encode())
            yield
        finally:
            os.close(fd)                                    # closing releases the flock

    # -- creating
    def create(self, name: str) -> str:
        self.root.mkdir(parents=True, exist_ok=True)
        for _ in range(20):
            did = f"{_slug(name)}-{secrets.token_hex(3)}"
            d = self.root / f"{did}.printerpilot"
            try:
                d.mkdir()
                break
            except FileExistsError:
                continue
        else:
            raise StoreError(500, "I could not find a free name for this design.")
        (d / "originals").mkdir()
        (d / "revisions").mkdir()
        _write_json(d / "manifest.json", {"format": FORMAT, "kind": "cad-design", "name": name,
                                          "created_at": now_iso(), "created_by": "printerpilot-hub"})
        return did

    def put_asset(self, design_id: str, data: bytes, *, model: bool = False) -> str:
        """Store an original with the design, by its fingerprint. ``model`` is a model file the design starts from (much larger
        than a picture may be)."""
        if not data:
            raise StoreError(422, "That file is empty.")
        if model and len(data) > MAX_MODEL_BYTES:
            raise StoreError(413, f"That model's file is over {MAX_MODEL_BYTES // (1024 * 1024)} MB, more than a design can start from.",
                             "Use a lower-detail copy of the model.")
        if not model and len(data) > MAX_ASSET_BYTES:
            raise StoreError(413, f"That picture is over {MAX_ASSET_BYTES // 1_000_000} MB.",
                             "Use a smaller picture, or an SVG.")
        sha = hashlib.sha256(data).hexdigest()
        d = self.assets_dir(design_id)
        target = d / sha
        if target.exists():
            if hashlib.sha256(target.read_bytes()).hexdigest() != sha:
                raise StoreError(500, "A stored picture no longer matches its fingerprint; I will not overwrite it.")
            return sha
        tmp = d / f".{sha}.tmp"
        tmp.write_bytes(data)
        os.chmod(tmp, 0o444)
        hostos.replace(tmp, target)
        return sha

    # -- reading
    def manifest(self, design_id: str) -> dict[str, Any]:
        try:
            return _read_json(self.dir(design_id) / "manifest.json")
        except (OSError, ValueError):
            raise StoreError(500, "This design's manifest is unreadable.") from None

    def _revision_dirs(self, d: Path) -> list[Path]:
        r = d / "revisions"
        return sorted(p for p in r.iterdir() if p.is_dir() and not p.name.startswith(".")) if r.is_dir() else []

    def revisions(self, design_id: str) -> list[dict[str, Any]]:
        """Oldest first. A revision that cannot be read appears as ``{"id", "ok": False, "problem"}``."""
        out: list[dict[str, Any]] = []
        for p in self._revision_dirs(self.dir(design_id)):
            try:
                rec = _read_json(p / "revision.json")
                _read_json(p / "features.json")
                out.append({**rec, "ok": True})
            except (OSError, ValueError):
                out.append({"id": p.name, "ok": False,
                            "problem": "This revision's files are damaged. The other revisions are unaffected."})
        out.sort(key=lambda r: (r.get("seq", 0), r["id"]))
        return out

    def head(self, design_id: str) -> tuple[str | None, str | None]:
        """-> (revision id, note). If the recorded head is damaged or missing, the newest readable one, with a note."""
        d = self.dir(design_id)
        good = [r["id"] for r in self.revisions(design_id) if r["ok"]]
        try:
            h = (d / "head").read_text().strip()
        except OSError:
            h = ""
        if h and h in good:
            return h, None
        if not good:
            return None, None
        return good[-1], "The saved position pointed at a revision I could not read, so this is the newest good one."

    def revision(self, design_id: str, rev: str) -> dict[str, Any]:
        d = self.dir(design_id)
        if not isinstance(rev, str) or not re.fullmatch(r"[0-9A-Z]{26}", rev):
            raise StoreError(404, "No such revision.")
        p = d / "revisions" / rev
        if not p.is_dir():
            raise StoreError(404, "No such revision.")
        try:
            out = {"record": _read_json(p / "revision.json"), "features": _read_json(p / "features.json")}
        except (OSError, ValueError):
            raise StoreError(500, "This revision's files are damaged.",
                             "Earlier revisions are unaffected; ask for one of those.") from None
        for name in ("checks", "stamp"):
            try:
                out[name] = _read_json(p / f"{name}.json")
            except (OSError, ValueError):
                out[name] = None
        out["files"] = sorted(f.name for f in p.iterdir() if f.name.startswith("geometry."))
        return out

    def file(self, design_id: str, rev: str, fmt: str) -> Path:
        name = EXPORTS.get(fmt)
        if name is None:
            raise StoreError(422, f"I cannot export {fmt!r}.", f"Use one of: {', '.join(EXPORTS)}.")
        self.revision(design_id, rev)                       # 404 / damaged first
        p = self.dir(design_id) / "revisions" / rev / name
        if not p.is_file():
            if fmt == "step":
                raise StoreError(404, "This design started from a model made of triangles, so there is no STEP file of it: a "
                                 "STEP holds exact surfaces, which a model like that does not have.",
                                 "Use the STL or 3MF instead; they print the same.")
            raise StoreError(404, f"This revision has no {fmt.upper()} file.")
        return p

    def discard(self, design_id: str) -> None:
        """Remove a whole design. Callers must have decided it is theirs to remove (see ``CadService.discard_ai_design``)."""
        hostos.rmtree(self.dir(design_id))

    def count(self) -> int:
        return len(list(self.root.glob("*.printerpilot"))) if self.root.is_dir() else 0

    def summaries(self) -> list[dict[str, Any]]:
        out = []
        if not self.root.is_dir():
            return out
        for d in sorted(self.root.glob("*.printerpilot")):
            did = d.name[: -len(".printerpilot")]
            try:
                m = _read_json(d / "manifest.json")
                head, _ = self.head(did)
                revs = self.revisions(did)
                out.append({"id": did, "name": m.get("name", did), "created_at": m.get("created_at"),
                            "head": head, "revisions": len(revs)})
            except (OSError, ValueError, StoreError):
                out.append({"id": did, "name": did, "head": None, "revisions": 0, "damaged": True})
        return out

    # -- writing
    def staging(self, design_id: str) -> Path:
        """A scratch directory for a revision being built. Nothing in it is visible until ``commit``."""
        p = self.dir(design_id) / "staging" / ulid()
        p.mkdir(parents=True)
        return p

    def commit(self, design_id: str, *, parent: str | None, features: dict[str, Any], record: dict[str, Any],
               checks: dict[str, Any], stamp: dict[str, Any], staged: Path,
               files: tuple[str, ...] = GEOMETRY_FILES) -> dict[str, Any]:
        """Publish a revision. ``staged`` holds the geometry files the kernel wrote; ``files`` are the ones it must have written
        (every format, or ``MESH_GEOMETRY_FILES`` for a design that starts from a mesh). -> the revision record."""
        d = self.dir(design_id)
        with self._writer(d):
            existing = self.revisions(design_id)
            if parent is not None and not any(r["id"] == parent and r["ok"] for r in existing):
                raise StoreError(404, "The revision to build on does not exist or is damaged.")
            missing = [f for f in files if not (staged / f).is_file()]
            if missing:
                raise StoreError(500, f"The geometry files were not all written ({', '.join(missing)}); nothing was saved.")
            rid = ulid()
            seq = 1 + max((r.get("seq", 0) for r in existing if r["ok"]), default=0)
            rec = {"id": rid, "seq": seq, "parent": parent, "created_at": now_iso(), **record}
            stage = d / "revisions" / f".{rid}.new"
            stage.mkdir()
            try:
                for f in files:
                    hostos.move(staged / f, stage / f)
                _write_json(stage / "features.json", features)
                _write_json(stage / "revision.json", rec)
                _write_json(stage / "checks.json", checks)
                _write_json(stage / "stamp.json", stamp)
                for f in stage.iterdir():
                    os.chmod(f, 0o444)
                hostos.rename(stage, d / "revisions" / rid)     # the one step that publishes it
            except BaseException:
                hostos.rmtree(stage, ignore_errors=True)
                raise
            tmp = d / "head.tmp"
            tmp.write_text(rid + "\n")
            hostos.replace(tmp, d / "head")                     # only now does head move
            hostos.rmtree(staged, ignore_errors=True)
            return rec
