"""Signing in on the home network, tied to ONE phone (`POST /v1/pair`).

An Apple or Google identity token says WHO, not WHICH PHONE. Two shapes arrive here:

  * TIED (newer apps): the phone seals the sign-in to this hub's key with its own, exactly as a relay pairing
    is sealed, and asked Apple to copy `bind_nonce(phone routing, phone box, hub routing)` into the token
    (`account_directory`). The hub's answer is sealed back to that phone. Nothing on the wire is of use to another device.
  * PLAIN (apps before that): a bare identity token. Still accepted, because those apps must keep working, but: one that
    carries a tie is refused in this shape; one is good for one device only (`SpentSignIns`); and every use is noted, so
    `LanPolicy.require_tied` can be switched on once nobody needs it.
"""
from __future__ import annotations

import binascii
import hashlib
import json
import logging
import os
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from . import paths
from .account_directory import BindError, bind_nonce
from .relay_crypto import CryptoError, open_sealed, seal
from .relay_identity import HubIdentity

log = logging.getLogger("printerpilot.lan")

KIND = "lan-pair"
KIND_REPLY = "lan-paired"
SPENT_FOR_S = 15 * 60          # longer than an Apple identity token lives
NOTE_EVERY_S = 3600
QUIET_S = 14 * 24 * 3600       # how long nothing may have used the plain door before it is worth closing


class SignInError(Exception):
    """The sealed request could not be read, or does not add up. Never says which: a genuine app never sees it."""


@dataclass(frozen=True)
class TiedSignIn:
    routing: str
    box: str
    provider: str
    token: str
    nonce: str                 # what the identity token must carry

    def reply(self, ident: HubIdentity, body: dict[str, Any]) -> dict[str, str]:
        nonce, ct = seal(json.dumps({"k": KIND_REPLY, **body}).encode(), ident.box, self.box)
        return {"nonce_b64": nonce, "ciphertext_b64": ct}


def open_tied(body: dict[str, Any], ident: HubIdentity) -> TiedSignIn:
    """`{box, nonce_b64, ciphertext_b64}` -> the sign-in inside. That it opens proves the sender holds `box`'s key."""
    box = body.get("box")
    try:
        inner = json.loads(open_sealed(body.get("nonce_b64"), body.get("ciphertext_b64"), ident.box, box))
        routing, provider, token = inner["routing"], inner["provider"], inner["identity_token"]
        if inner.get("k") != KIND or not all(isinstance(v, str) and v for v in (routing, provider, token)):
            raise SignInError("not a sign-in")
        return TiedSignIn(routing, box, provider, token, bind_nonce(routing, box, ident.routing_pubkey_b64))
    except (CryptoError, BindError, ValueError, KeyError, TypeError, AttributeError, binascii.Error) as e:
        raise SignInError(type(e).__name__) from None


class SpentSignIns:
    """A PLAIN identity token lets in the device that used it first and no other. The same device may use it again: a
    phone whose answer was lost, or that tries the hub's name and then its address, sends it twice."""

    def __init__(self, clock=time.time):
        self._clock, self._by = clock, {}

    @staticmethod
    def _key(token: str) -> str:
        # The signed part only: the signature's text has spare bits, so one token can be spelled several ways.
        return hashlib.sha256(token.rpartition(".")[0].encode()).hexdigest()

    def used_elsewhere(self, token: str, caller: str) -> bool:
        now = self._clock()
        self._by = {k: v for k, v in self._by.items() if now - v[1] < SPENT_FOR_S}
        hit = self._by.get(self._key(token))
        return hit is not None and hit[0] != caller

    def note(self, token: str, caller: str) -> None:
        self._by.setdefault(self._key(token), (caller, self._clock()))


class _JsonFile:
    """A small file, read afresh each time. One writer each: the CLI writes the policy, the running hub writes the use."""

    def __init__(self, default: Callable[[], Path], path: Path | None = None):
        self._default, self._path = default, path

    @property
    def path(self) -> Path:
        return self._path or self._default()

    def read(self) -> dict[str, Any]:
        try:
            doc = json.loads(self.path.read_text())
            return doc if isinstance(doc, dict) else {}
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as e:
            log.error("%s cannot be read (%s): older apps are still accepted", self.path, type(e).__name__)
            return {}

    def update(self, **values: Any) -> None:
        doc = {**self.read(), **values}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(doc, indent=1, sort_keys=True))
        os.replace(tmp, self.path)


class LanPolicy(_JsonFile):
    """The two switches. Re-read on every use, so the CLI takes effect in a running hub."""

    def __init__(self, path: Path | None = None):
        super().__init__(paths.lan_policy_path, path)

    @property
    def require_tied(self) -> bool:
        return self.read().get("require_tied_sign_in") is True

    @property
    def require_encryption(self) -> bool:
        return self.read().get("require_encryption") is True


class LanUse(_JsonFile):
    """The evidence for flipping them: who still signs in the older way, and which sign-ins still travel unencrypted."""

    def __init__(self, path: Path | None = None, clock=time.time):
        super().__init__(paths.lan_use_path, path)
        self._clock, self._noted = clock, {}

    def note_plain_sign_in(self) -> None:
        log.warning("a sign-in from an older app was accepted without being tied to its phone")
        self._write(last_plain_sign_in=self._clock())

    def note_request(self, label: str, *, plain: bool) -> None:
        """An authenticated request from the home network. Written at most once an hour per sign-in and way."""
        now, key = self._clock(), (label, plain)
        if now - self._noted.get(key, float("-inf")) < NOTE_EVERY_S:
            return
        self._noted[key] = now
        doc = self.read()
        kind = "plain" if plain else "encrypted"
        self._write(**{kind: {**(doc.get(kind) or {}), label: now}, "since": doc.get("since") or now})

    def _write(self, **values: Any) -> None:
        try:
            self.update(**values)
        except OSError as e:
            log.error("could not note how the home network is used (%s)", type(e).__name__)

    def report(self) -> dict[str, Any]:
        """`plain_unused` is True once a fortnight has been watched, something has connected encrypted in it, and nothing
        has connected in the clear: the moment `lan-policy --require-encryption on` turns nobody away."""
        doc, now = self.read(), self._clock()
        recent = {k: {label: at for label, at in (doc.get(k) or {}).items() if now - at < QUIET_S} for k in ("plain", "encrypted")}
        watched = doc.get("since") is not None and now - doc["since"] >= QUIET_S
        return {"plain": _dates(recent["plain"]), "encrypted": _dates(recent["encrypted"]),
                "last_plain_sign_in": _date(doc.get("last_plain_sign_in")),
                "plain_unused": bool(watched and recent["encrypted"] and not recent["plain"])}


def _date(at: float | None) -> str | None:
    return None if at is None else datetime.fromtimestamp(at, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _dates(d: dict[str, float]) -> dict[str, str | None]:
    return {k: _date(v) for k, v in sorted(d.items())}


NO_DOOR = ("Encryption is required on the home network, but the encrypted connection could not be opened, so unencrypted "
           "connections are still allowed. Restart PrinterPilot on the computer.")


def home_network_status(policy: LanPolicy | None = None, use: LanUse | None = None) -> dict[str, Any]:
    policy, use = policy or LanPolicy(), use or LanUse()
    return {"require_encryption": policy.require_encryption, "require_tied_sign_in": policy.require_tied, **use.report()}
