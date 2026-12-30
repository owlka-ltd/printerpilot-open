"""A printer maker's OPEN-SOURCE firmware, readable on the customer's permission. NEVER automatic, NEVER bundled.

HOW IT WORKS
  * Nothing is fetched until the customer asks for it. The assistant says which repository and which file it would want and
    offers to go and get it; the customer saying yes is the ``fetch`` call below. ``cached`` and ``read_cached`` never touch the
    network, so asking a question can never download anything.
  * One FILE at a time, from a short list of repositories chosen by the printer's make. Not a clone, not a tree.
  * Every file is pinned to a COMMIT: the branch is resolved to a revision once and the file is fetched at that revision, so
    "a named file in a named repository at a named revision" is literally true and the same question never re-downloads.
  * The cache keys on repository, revision and path. The branch-to-revision lookup is remembered for ``REF_TTL_S`` so a second
    question does not even ask GitHub.
  * Read-only: GET requests to api.github.com and raw.githubusercontent.com only, nothing is sent to the printer, and a
    downloaded file is text for the assistant to read, never code the hub runs.

LICENCE. Snapmaker's u1-klipper and u1-moonraker and Sovol's klipper fork are GPL-3.0 (checked on GitHub) and public. Reading a
file to answer a question, with the repository and revision named, is the use they are published for. The hub keeps a cache of the
files the customer asked for, on their own computer; it does not redistribute them.

NOT VERIFIED: that the revision at the head of a branch is the one running on a particular printer. The answer says which
revision it read, so the customer can tell when that matters.
"""
from __future__ import annotations

import asyncio
import json
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Awaitable, Callable
from urllib.parse import quote

import aiohttp

from . import paths

MAX_FILE_BYTES = 512 * 1024
REF_TTL_S = 24 * 3600
ALLOWED_HOSTS = ("api.github.com", "raw.githubusercontent.com")

Fetcher = Callable[[str], Awaitable[bytes]]


class SourceError(Exception):
    """A plain-English reason and a fix. Never carries a downloaded file."""

    def __init__(self, reason: str, fix: str = "", status: int = 502):
        super().__init__(reason)
        self.reason, self.fix, self.status = reason, fix, status


@dataclass(frozen=True)
class Repo:
    id: str
    owner: str
    name: str
    what: str
    license: str

    @property
    def url(self) -> str:
        return f"https://github.com/{self.owner}/{self.name}"

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "name": f"{self.owner}/{self.name}", "url": self.url, "license": self.license, "what": self.what}


REPOS: dict[str, Repo] = {r.id: r for r in (
    Repo("snapmaker-u1-klipper", "Snapmaker", "u1-klipper",
         "Snapmaker's fork of Klipper for the U1: the printer's motion, toolchanger and purifier code (klippy/).", "GPL-3.0"),
    Repo("snapmaker-u1-moonraker", "Snapmaker", "u1-moonraker",
         "Snapmaker's fork of Moonraker for the U1: the web service the app talks to.", "GPL-3.0"),
    Repo("sovol-klipper", "Sovol3d", "klipper",
         "Sovol's published Klipper fork. It may be the firmware family the SV08 and other Sovol printers run, but "
         "PrinterPilot has not checked that it is the revision on YOUR printer.", "GPL-3.0"),
)}


def repos_for(printer: dict[str, Any]) -> list[Repo]:
    """The repositories that bear on this printer, chosen by its make. Empty for a maker with no open firmware we know of
    (and for Bambu, whose firmware is closed): the answer then says there is nothing to fetch."""
    brand = str(printer.get("brand") or "").lower()
    model = str(printer.get("model") or "").lower()
    name = str(printer.get("name") or "").lower()
    blob = f"{brand} {model} {name}"
    if "snapmaker" in blob or re.search(r"\bu1\b", blob):
        return [REPOS["snapmaker-u1-klipper"], REPOS["snapmaker-u1-moonraker"]]
    if "sovol" in blob or re.search(r"\bsv0\d", blob):
        return [REPOS["sovol-klipper"]]
    return []


def safe_repo_path(path: Any) -> str:
    if not isinstance(path, str) or not path.strip() or len(path) > 200:
        raise SourceError("Say which file to read.", "Give the path inside the repository, such as klippy/extras/purifier.py.", 422)
    if path.startswith("/") or "\\" in path or any(ord(c) < 32 for c in path) or any(s in ("", ".", "..") for s in path.split("/")):
        raise SourceError("That is not a file path inside the repository.", "Give the path inside the repository.", 422)
    return path


def _safe_ref(ref: Any) -> str:
    if ref in (None, ""):
        return "HEAD"
    if not isinstance(ref, str) or not re.fullmatch(r"[A-Za-z0-9._/\-]{1,100}", ref) or ".." in ref:
        raise SourceError("That is not a branch or revision name.", "Leave it out to use the repository's main branch.", 422)
    return ref


async def github_fetch(url: str) -> bytes:
    """GET one URL on an allowed host and return its body, or raise SourceError. No redirects off the allowed hosts."""
    host = re.sub(r"^https://([^/]+)/.*$", r"\1", url)
    if not url.startswith("https://") or host not in ALLOWED_HOSTS:
        raise SourceError("The hub only fetches from GitHub.", "", 422)
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20),
                                         headers={"User-Agent": "PrinterPilot-hub", "Accept": "application/vnd.github+json"}) as s:
            async with s.get(url, allow_redirects=False) as r:
                if r.status == 404:
                    raise SourceError("GitHub has no such file.", "Check the repository and the file path.", 404)
                if r.status in (403, 429):
                    raise SourceError("GitHub is limiting requests from this network right now.", "Try again in a little while.", 503)
                if r.status != 200:
                    raise SourceError(f"GitHub answered {r.status}.", "Try again in a little while.", 502)
                body = await r.content.read(MAX_FILE_BYTES + 1)
    except (aiohttp.ClientError, asyncio.TimeoutError):
        raise SourceError("The hub could not reach GitHub.", "Check this computer's internet connection and try again.", 502) from None
    return body


class SourceStore:
    def __init__(self, root: Path | None = None, fetch: Fetcher = github_fetch, now: Callable[[], float] = time.time):
        self.root = Path(root) if root else paths.vendor_source_dir()
        self._fetch = fetch
        self._now = now
        self.fetches = 0                  # network requests made; a test can assert a question made none

    # ---- no network -------------------------------------------------------------------------------------------------
    def _index(self) -> dict[str, Any]:
        try:
            return json.loads((self.root / "index.json").read_text())
        except (OSError, ValueError):
            return {}

    def _file_path(self, repo: Repo, sha: str, path: str) -> Path:
        return self.root / repo.id / sha / quote(path, safe="")

    def cached_files(self, repos: list[Repo] | None = None) -> list[dict[str, Any]]:
        """Files already downloaded with the customer's permission: [{repo, revision, path}]."""
        out = []
        idx = self._index()
        for key, meta in sorted((idx.get("files") or {}).items()):
            rid = meta.get("repo")
            if rid in REPOS and (repos is None or REPOS[rid] in repos):
                if self._file_path(REPOS[rid], meta["revision"], meta["path"]).is_file():
                    out.append({"repo": rid, "revision": meta["revision"], "path": meta["path"]})
        return out

    def read_cached(self, repo: Repo, path: str, ref: str | None = None) -> dict[str, Any] | None:
        """The file if it was downloaded before, else None. NEVER downloads. When ``ref`` is omitted, any revision already
        held for this path is returned (the newest fetched)."""
        path = safe_repo_path(path)
        idx = self._index()
        best = None
        for meta in (idx.get("files") or {}).values():
            if meta.get("repo") == repo.id and meta.get("path") == path and (ref in (None, "", "HEAD") or meta.get("ref") == ref):
                if best is None or meta.get("at", 0) > best.get("at", 0):
                    best = meta
        if best is None:
            return None
        f = self._file_path(repo, best["revision"], path)
        try:
            text = f.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            return None
        return self._view(repo, best["revision"], path, text, downloaded_now=False)

    # ---- the customer said yes --------------------------------------------------------------------------------------
    async def fetch(self, repo: Repo, path: str, ref: str | None = None) -> dict[str, Any]:
        """Download ONE file at a pinned revision (or return the cached copy). The caller has the customer's permission."""
        path = safe_repo_path(path)
        refname = _safe_ref(ref)
        held = self.read_cached(repo, path, None if refname == "HEAD" else refname)
        if held is not None and self._ref_fresh(repo, refname):
            return held
        sha = await self._resolve(repo, refname)
        target = self._file_path(repo, sha, path)
        if target.is_file():
            try:
                text = target.read_text(encoding="utf-8")
                self._remember(repo, sha, path, refname)
                return self._view(repo, sha, path, text, downloaded_now=False)
            except (OSError, UnicodeDecodeError):
                pass
        url = f"https://raw.githubusercontent.com/{repo.owner}/{repo.name}/{sha}/{quote(path)}"
        self.fetches += 1
        raw = await self._fetch(url)
        if len(raw) > MAX_FILE_BYTES:
            raise SourceError("That file is too large to read here.", "Ask about a smaller file.", 422)
        if b"\x00" in raw:
            raise SourceError("That file is not text.", "Ask about a source file.", 422)
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            raise SourceError("That file is not plain text.", "Ask about a source file.", 422) from None
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(target.name + ".part")
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(target)
        self._remember(repo, sha, path, refname)
        return self._view(repo, sha, path, text, downloaded_now=True)

    def _ref_fresh(self, repo: Repo, ref: str) -> bool:
        e = (self._index().get("refs") or {}).get(f"{repo.id}:{ref}")
        return bool(e and self._now() - e["at"] < REF_TTL_S)

    async def _resolve(self, repo: Repo, ref: str) -> str:
        idx = self._index()
        e = (idx.get("refs") or {}).get(f"{repo.id}:{ref}")
        if e and self._now() - e["at"] < REF_TTL_S:
            return e["sha"]
        self.fetches += 1
        raw = await self._fetch(f"https://api.github.com/repos/{repo.owner}/{repo.name}/commits/{quote(ref, safe='/')}")
        try:
            sha = str(json.loads(raw)["sha"])
        except (ValueError, KeyError, TypeError):
            raise SourceError("GitHub's answer was not what the hub expected.", "Try again in a little while.") from None
        if not re.fullmatch(r"[0-9a-f]{40}", sha):
            raise SourceError("GitHub's answer was not what the hub expected.", "Try again in a little while.")
        idx.setdefault("refs", {})[f"{repo.id}:{ref}"] = {"sha": sha, "at": self._now()}
        self._save(idx)
        return sha

    def _remember(self, repo: Repo, sha: str, path: str, ref: str) -> None:
        idx = self._index()
        idx.setdefault("files", {})[f"{repo.id}@{sha}:{path}"] = {"repo": repo.id, "revision": sha, "path": path, "ref": ref,
                                                                    "at": self._now()}
        self._save(idx)

    def _save(self, idx: dict[str, Any]) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        tmp = self.root / "index.json.part"
        tmp.write_text(json.dumps(idx))
        tmp.replace(self.root / "index.json")

    @staticmethod
    def _view(repo: Repo, sha: str, path: str, text: str, downloaded_now: bool) -> dict[str, Any]:
        return {"repo": repo.id, "repository": f"{repo.owner}/{repo.name}", "revision": sha, "path": path, "text": text,
                "license": repo.license, "url": f"{repo.url}/blob/{sha}/{quote(path)}", "downloaded_now": downloaded_now}
