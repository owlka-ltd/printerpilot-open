"""Who may talk to the hub through the relay: the paired phones, plus the one-time secrets that let a
phone become one. Both are small JSON files re-read on every use, so `unpair` and `pair-relay` made from
the CLI take effect in the running hub immediately, with no restart and no cache to go stale.

Revocation is deletion from the peer file: the hub drops every frame whose sender is not in it.
A damaged file is an error, never an empty list: an empty list would silently lock the customer out and
"fixing" it by recreating would silently lock them out for good."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import time
from dataclasses import dataclass, fields
from pathlib import Path

from . import hostos, paths
from .models import now_iso

PAIRING_TTL_S = 15 * 60      # a hub is paired once; this only bounds how long a printed code stays live
LAST_SEEN_EVERY_S = 60       # a phone's last_seen is written at most this often: cheap, and plenty for a 30-day rule
# A pairing that carries no install id is matched to older ones by device name + account, and a device name is
# generic ("iPhone"): two phones in one house share it. So that fallback only ever retires a peer that has been
# SEEN, and not for this long. Never-seen peers are left to the 30-day prune. This is what keeps a second,
# active phone from being cut off by the first one re-pairing.
FALLBACK_QUIET_S = 7 * 24 * 3600


class PeerStoreError(Exception):
    pass


@dataclass(frozen=True)
class Peer:
    routing: str          # the phone's ed25519 key, base64: what the relay routes by
    box: str              # the phone's Curve25519 key, base64: what frames are sealed to
    label: str = "phone"
    paired_at: str = ""
    device_id: str = ""   # the app's install id (Keychain), when the app build sends one; "" for older builds
    account: str = ""     # the account it paired by, when it paired by account
    last_seen: float = 0.0   # epoch seconds of the last frame that opened as this phone; 0 = never recorded yet


def _read(path: Path, top: str) -> list[dict]:
    if not path.exists():
        return []
    try:
        doc = json.loads(path.read_text())
        rows = doc[top]
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise PeerStoreError(f"{path} cannot be read ({type(e).__name__}). It was not changed.") from None
    if not isinstance(rows, list):
        raise PeerStoreError(f"{path} is not in the expected shape. It was not changed.")
    return rows


def _write(path: Path, top: str, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        fh.write(json.dumps({top: rows}, indent=1))
    hostos.make_private(tmp, created_private=True)
    os.replace(tmp, path)


class PeerStore:
    def __init__(self, path: Path | None = None):
        self._path = path
        self._touched: dict[str, float] = {}

    @property
    def path(self) -> Path:
        return self._path or paths.relay_peers_path()

    def all(self) -> list[Peer]:
        known = {f.name for f in fields(Peer)}
        return [Peer(**{k: v for k, v in r.items() if k in known}) for r in _read(self.path, "peers")]

    def get(self, routing: str) -> Peer | None:
        return next((p for p in self.all() if p.routing == routing), None)

    def add(self, peer: Peer) -> None:
        rows = [r for r in _read(self.path, "peers") if r.get("routing") != peer.routing]
        row = {"routing": peer.routing, "box": peer.box, "label": peer.label,
               "paired_at": peer.paired_at or now_iso(), "last_seen": peer.last_seen or time.time()}
        if peer.device_id:
            row["device_id"] = peer.device_id
        if peer.account:
            row["account"] = peer.account
        rows.append(row)
        _write(self.path, "peers", rows)

    def remove(self, routing: str | None = None) -> int:
        """Unpair one phone, or every phone when `routing` is None. Returns how many were removed."""
        rows = _read(self.path, "peers")
        keep = [r for r in rows if routing is not None and r.get("routing") != routing]
        _write(self.path, "peers", keep)
        return len(rows) - len(keep)


    def touch(self, routing: str, now: float | None = None) -> None:
        """Note that this phone was just heard from. Writes at most once per `LAST_SEEN_EVERY_S` per phone, and only
        ever UPDATES a row that is there: a phone unpaired a moment ago is not resurrected by a late frame."""
        now = time.time() if now is None else now
        last = self._touched.get(routing)
        if last is not None and now - last < LAST_SEEN_EVERY_S:
            return
        self._touched[routing] = now
        rows = _read(self.path, "peers")
        hit = next((r for r in rows if r.get("routing") == routing), None)
        if hit is None:
            return
        hit["last_seen"] = now
        _write(self.path, "peers", rows)

    def retire_superseded(self, new: Peer, now: float | None = None) -> list[Peer]:
        """`new` has just paired. Drop the older entries that are the same phone, and return them.

        Same phone means, in order of trust: (1) the same install id, which is the app's own statement and is
        retired at once; or (2) when the new pairing sent no install id, the same device name and account, but only
        for peers last seen more than a week ago (see FALLBACK_QUIET_S). A peer that is seen recently, or never
        recorded, is never retired here, so a second phone that shares a generic name keeps working."""
        now = time.time() if now is None else now
        rows = _read(self.path, "peers")

        def same_phone(r: dict) -> bool:
            if r.get("routing") == new.routing:
                return False
            if new.device_id:
                return r.get("device_id") == new.device_id
            seen = r.get("last_seen") or 0
            return (bool(seen) and now - seen > FALLBACK_QUIET_S and not r.get("device_id")
                    and r.get("label") == new.label and (r.get("account") or "") == (new.account or ""))

        gone = [r for r in rows if same_phone(r)]
        if gone:
            _write(self.path, "peers", [r for r in rows if not any(r is g for g in gone)])
        known = {f.name for f in fields(Peer)}
        return [Peer(**{k: v for k, v in r.items() if k in known}) for r in gone]

    def prune(self, max_age_s: float, now: float | None = None) -> list[Peer]:
        """Drop phones not heard from for `max_age_s` and return them. A row with no last_seen yet is STAMPED with
        `now`, not dropped: the clock starts when we first look, so nothing paired before this existed is cut off
        on the strength of data we never had. The most recently seen phone is always kept, whatever its age."""
        now = time.time() if now is None else now
        rows = _read(self.path, "peers")
        stamped = False
        for r in rows:
            if not r.get("last_seen"):
                r["last_seen"] = now
                stamped = True
        newest = max(rows, key=lambda r: r["last_seen"], default=None)
        gone = [r for r in rows if r is not newest and now - r["last_seen"] > max_age_s]
        if gone or stamped:
            _write(self.path, "peers", [r for r in rows if not any(r is g for g in gone)])
        known = {f.name for f in fields(Peer)}
        return [Peer(**{k: v for k, v in r.items() if k in known}) for r in gone]


def _hash(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


class PairingStore:
    """One-time pairing secrets, stored only as hashes (same stance as the app tokens)."""

    def __init__(self, path: Path | None = None, clock=time.time):
        self._path, self._clock = path, clock

    @property
    def path(self) -> Path:
        return self._path or paths.relay_pairing_path()

    def create(self, ttl_s: int = PAIRING_TTL_S) -> str:
        secret = secrets.token_urlsafe(24)
        now = self._clock()
        rows = [r for r in _read(self.path, "pending") if r["expires"] > now]
        rows.append({"sha256": _hash(secret), "expires": now + ttl_s})
        _write(self.path, "pending", rows)
        return secret

    def consume(self, secret: str) -> bool:
        """True exactly once per secret, and only before it expires."""
        now, h = self._clock(), _hash(secret)
        rows = _read(self.path, "pending")
        hit = next((r for r in rows if hmac.compare_digest(r["sha256"], h)), None)
        live = [r for r in rows if r is not hit and r["expires"] > now]
        if hit is not None or len(live) != len(rows):
            _write(self.path, "pending", live)
        return hit is not None and hit["expires"] > now
