"""Small, standard-library-only helpers the Windows hub payload build and install use (slice W5).

* ``requirements``  the hub's runtime requirements: requirements.txt without the test tools, EVERYTHING ELSE kept, including the
                    ``; sys_platform == "darwin"`` markers (so a Windows install skips the PyObjC pins and the Mac install file is
                    not touched);
* ``stamp``         write a version into the COPY of ``printerpilot_hub/__init__.py`` that goes into the payload (the source in the
                    repository is never edited: the Mac hub is byte-for-byte what it was);
* ``manifest``      list every payload file (not Python's __pycache__ / .pyc caches) with its SHA-256 (``MANIFEST.json`` at the payload root);
* ``verify``        check a copied payload against that list, file by file. The installer runs it after copying, so a damaged
                    download or a half-finished copy is a clear failure instead of a hub that fails to start.

Run by the bundled python on Windows; unit-tested on the Mac in hub/tests/test_windows_installer.py.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

MANIFEST_NAME = "MANIFEST.json"
_TEST_TOOLS = re.compile(r"^\s*(pytest)\b", re.I)
_VERSION_LINE = re.compile(r'^__version__\s*=\s*"([^"]*)"\s*$', re.M)


def runtime_requirements(text: str) -> str:
    """requirements.txt minus blank lines, comments and the pytest pins. Markers are left exactly as written."""
    keep = [ln for ln in text.splitlines() if ln.strip() and not ln.lstrip().startswith("#") and not _TEST_TOOLS.match(ln)]
    return "\n".join(keep) + "\n"


def read_version(init_text: str) -> str:
    m = _VERSION_LINE.search(init_text)
    if not m:
        raise ValueError('no `__version__ = "..."` line in printerpilot_hub/__init__.py')
    return m.group(1)


def stamp_version(init_text: str, version: str) -> str:
    if not re.fullmatch(r"[0-9A-Za-z][0-9A-Za-z.+_-]*", version):
        raise ValueError(f"not a usable version string: {version!r}")
    read_version(init_text)
    return _VERSION_LINE.sub(lambda _m: f'__version__ = "{version}"', init_text, count=1)


def is_cache(rel: str) -> bool:
    """Python's bytecode caches are not shipped content: Python writes and rewrites them itself (the first start after an install finds
    every shipped .pyc stale, because the copied sources have new modification times). They are left out of the manifest and never verified."""
    parts = rel.replace("\\", "/").split("/")
    return "__pycache__" in parts or parts[-1].endswith((".pyc", ".pyo"))


def _sha256(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def build_manifest(root: Path, version: str = "") -> dict:
    root = Path(root)
    files = {}
    for p in sorted(root.rglob("*")):
        if p.is_file() and p.name != MANIFEST_NAME and not is_cache(p.relative_to(root).as_posix()):
            files[p.relative_to(root).as_posix()] = {"sha256": _sha256(p), "size": p.stat().st_size}
    return {"version": version, "count": len(files), "files": files}


def verify_manifest(root: Path) -> list[str]:
    """Problems found, in words; empty means every listed file is present with the right bytes."""
    root = Path(root)
    mp = root / MANIFEST_NAME
    if not mp.is_file():
        return [f"{MANIFEST_NAME} is missing"]
    try:
        listed = json.loads(mp.read_text(encoding="utf-8"))["files"]
    except (OSError, ValueError, KeyError) as e:
        return [f"{MANIFEST_NAME} cannot be read: {e}"]
    if not listed:
        return [f"{MANIFEST_NAME} lists no files"]
    problems = []
    for rel, want in listed.items():
        if is_cache(rel):                              # an older manifest may list caches; they are not checked
            continue
        p = root / rel
        if not p.is_file():
            problems.append(f"missing: {rel}")
        elif p.stat().st_size != want["size"] or _sha256(p) != want["sha256"]:
            problems.append(f"differs: {rel}")
    return problems


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("requirements"); r.add_argument("--in", dest="src", required=True); r.add_argument("--out", required=True)
    s = sub.add_parser("stamp"); s.add_argument("--init", required=True); s.add_argument("--version", required=True)
    m = sub.add_parser("manifest"); m.add_argument("--root", required=True); m.add_argument("--version", default="")
    v = sub.add_parser("verify"); v.add_argument("--root", required=True)
    a = ap.parse_args(argv)
    if a.cmd == "requirements":
        Path(a.out).write_text(runtime_requirements(Path(a.src).read_text(encoding="utf-8")), encoding="utf-8", newline="\n")
    elif a.cmd == "stamp":
        p = Path(a.init)
        p.write_text(stamp_version(p.read_text(encoding="utf-8"), a.version), encoding="utf-8", newline="\n")
    elif a.cmd == "manifest":
        man = build_manifest(Path(a.root), a.version)
        (Path(a.root) / MANIFEST_NAME).write_text(json.dumps(man, indent=0), encoding="utf-8", newline="\n")
        print(f"manifest: {man['count']} files")
    else:
        problems = verify_manifest(Path(a.root))
        for line in problems[:20]:
            print(line)
        print(f"verify: {'FAILED, ' + str(len(problems)) + ' problem(s)' if problems else 'every listed file is present and identical'}")
        return 1 if problems else 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
