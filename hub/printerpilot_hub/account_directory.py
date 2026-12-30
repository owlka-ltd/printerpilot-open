"""Finding the hub by the ACCOUNT, so a phone that has lost its relay pairing (a reinstall, a new phone, a key that
was never enrolled) gets back in from anywhere without being on the home Wi-Fi.

TWO THINGS HERE, AND THE SECOND IS THE ONE THAT MAKES THE FIRST SAFE.

1. THE DIRECTORY (discovery only). The relay already has a public map from "12-character code" to "deeplink" with
   hub-signed registration and unauthenticated, rate-limited lookup (`relay_pair_code`). We reuse it unchanged. The
   "code" is not a code a person types: it is derived from the owner's account (`directory_code`), so a phone that
   has signed in with Apple can compute it and a stranger cannot. The entry holds the hub's two PUBLIC keys and no
   secret. The relay therefore learns "a hash maps to these public keys" and nothing else, and it never decides who
   may pair. No relay change, no relay deploy.

2. THE BINDING (`bind_nonce`). The Sign in with Apple token the phone sends carries a `nonce` claim. The phone sets
   it, before signing in, to a hash of ALL THREE of: its own routing key, its own box key, and the hub's routing key.
   The hub recomputes it from what it can observe and refuses a token whose nonce differs. So one Apple token can
   enrol exactly one phone key pair on exactly one hub: a token captured or relayed cannot enrol a different phone,
   and cannot be spent on a different hub. Without all three the design is not safe.

CLAIMING IS NOT HERE AND CANNOT BE. Nothing in this module or in the relay-side pairing path calls
`OwnerStore.claim`. An unclaimed hub publishes no directory entry and refuses an account pairing. The first claim
stays `POST /v1/pair` on the LAN, behind the phone being on the same network as the hub.

THREAT MODEL. Accidents and a relay that is wrong or stale, not a malicious relay. A relay (or anyone who knows an
account's `sub`) could overwrite the entry with someone else's public keys; the phone would then talk to that
impostor, but the impostor still cannot enrol anything on the REAL hub, because the token the phone gives it is bound
to the impostor's routing key. That residual (a look-alike hub for a phone that is already signed in) is the same one
the 12-character code has, and is why the hub's key fingerprint exists.
"""
from __future__ import annotations

import asyncio
import base64
import binascii
import hashlib
import hmac
import logging
import time
from typing import Any

import aiohttp

from . import relay_pair_code
from .relay_identity import HubIdentity

log = logging.getLogger("printerpilot.directory")

BIND_CONTEXT = b"printerpilot.siwa.bind.v1\x00"
DIRECTORY_CONTEXT = b"printerpilot.account-directory.v1"
SLOTS = 4                                   # how many hubs one account can publish; a phone stops at the first gap
ENTRY_TTL_S = 29 * 24 * 3600                # under the relay's 30-day cap; refreshed far more often than this
REFRESH_EVERY_S = 6 * 3600
WATCH_EVERY_S = 300                         # how often the owner record is looked at, so a claim shows up promptly


class BindError(ValueError):
    pass


def _key32(label: str, value: str) -> bytes:
    try:
        raw = base64.b64decode(value, validate=True)
    except (TypeError, binascii.Error):
        raise BindError(f"{label} is not valid base64") from None
    if len(raw) != 32:
        raise BindError(f"{label} is not 32 bytes")
    return raw


def bind_nonce(phone_routing_b64: str, phone_box_b64: str, hub_routing_b64: str) -> str:
    """The value the phone puts in its Sign in with Apple request, and the hub requires in the token.

    lowercase hex SHA-256 over: context || phone routing (32) || phone box (32) || hub routing (32). Fixed-width
    fields, so no two different triples can produce the same bytes. The phone has a Swift twin
    (`AccountBinding.nonce`); both are pinned to the same vector in their tests."""
    return hashlib.sha256(BIND_CONTEXT + _key32("phone routing key", phone_routing_b64)
                          + _key32("phone box key", phone_box_b64) + _key32("hub routing key", hub_routing_b64)
                          ).hexdigest()


def nonce_matches(claimed: Any, expected: str) -> bool:
    return isinstance(claimed, str) and hmac.compare_digest(claimed.encode(), expected.encode())


def directory_code(provider: str, sub: str, slot: int = 0) -> str:
    """The 12 characters the relay files this account's hub under. Derived, not chosen: HMAC-SHA256 keyed by a
    constant, over `provider:sub:slot`, mapped into the relay's alphabet. Swift twin: `AccountBinding.directoryCode`."""
    digest = hmac.new(DIRECTORY_CONTEXT, f"{provider}:{sub}:{slot}".encode(), hashlib.sha256).digest()
    n = len(relay_pair_code.ALPHABET)
    return "".join(relay_pair_code.ALPHABET[b % n] for b in digest[:relay_pair_code.CODE_LEN])


def entry_deeplink(hub_routing: str, hub_box: str, relay_url: str) -> str:
    """Public keys only. There is deliberately no `secret=`: nothing in a directory entry can enrol a phone."""
    from urllib.parse import quote
    q = {"desktop": hub_routing, "desktop_box": hub_box, "relay": relay_url, "acct": "1"}
    return "printerpilot://pair?" + "&".join(f"{k}={quote(v, safe='')}" for k, v in q.items())


class AccountDirectory:
    """Keeps this hub's entry in the relay's directory while the hub is owned, and takes it out when it is not."""

    def __init__(self, relay_url: str, ident: HubIdentity, owner, session_factory=None, clock=time.time):
        self._url, self._id, self._owner = relay_url.rstrip("/"), ident, owner
        self._session_factory, self._clock = session_factory, clock
        self._registered: list[str] = []                    # the codes this hub has published
        self._last_ok = 0.0
        self.poke = asyncio.Event()

    def _session(self) -> aiohttp.ClientSession:
        return self._session_factory() if self._session_factory else aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=10))

    def _owner_identities(self) -> list[dict]:
        rec = self._owner.owner()
        if rec is None and self._owner.is_damaged():
            raise RuntimeError("the owner record is damaged")     # keep what is published: the hub still has an owner
        return list(rec["identities"]) if rec else []

    async def _lookup(self, s: aiohttp.ClientSession, code: str) -> tuple[int, str | None]:
        async with s.post(self._url + relay_pair_code.LOOKUP_PATH, json={"code": code}) as r:
            if r.status != 200:
                return r.status, None
            return 200, (await r.json()).get("deeplink")

    async def _register(self, s: aiohttp.ClientSession, code: str, link: str) -> None:
        body = relay_pair_code.build_register_request(self._id, code, link, int(self._clock()) + ENTRY_TTL_S)
        async with s.post(self._url + relay_pair_code.REGISTER_PATH, json=body) as r:
            if r.status != 200:
                raise relay_pair_code.PairCodeError(f"the relay did not accept the directory entry ({r.status})")

    async def _revoke(self, s: aiohttp.ClientSession, code: str) -> None:
        digest = relay_pair_code.hash_code(code)
        pub = self._id.routing_pubkey_b64
        sig = base64.b64encode(self._id.signing.sign(relay_pair_code.revoke_signing_bytes(digest, pub))).decode("ascii")
        async with s.post(self._url + relay_pair_code.REVOKE_PATH,
                          json={"desktop_pubkey_b64": pub, "code_sha256_b64": digest, "sig_b64": sig}) as r:
            if r.status not in (200, 404):
                log.warning("the relay would not take the directory entry down (%s)", r.status)

    async def sync(self) -> str:
        """One pass. Publishes for every identity that owns this hub, or withdraws. Returns what it did, for tests
        and the log. NEVER claims, and never raises: a relay that is down costs one retry next pass."""
        try:
            idents = self._owner_identities()
        except Exception as e:                               # an unreadable owner file must not stop the hub
            log.error("directory: could not read the owner record (%s)", type(e).__name__)
            return "owner-unreadable"
        try:
            async with self._session() as s:
                if not idents:
                    if self._registered:
                        for code in list(self._registered):
                            await self._revoke(s, code)
                            self._registered.remove(code)
                        return "withdrawn"
                    return "unclaimed"
                now_codes: list[str] = []
                link = entry_deeplink(self._id.routing_pubkey_b64, self._id.box_pubkey_b64, self._url)
                for ident in idents:
                    for slot in range(SLOTS):
                        code = directory_code(ident["provider"], ident["sub"], slot)
                        status, existing = await self._lookup(s, code)
                        mine = existing is not None and relay_pair_code.deeplink_desktop(existing) == self._id.routing_pubkey_b64
                        if status == 200 and not mine:
                            continue                         # another of this person's hubs has this slot
                        if status not in (200, 404, 410):
                            raise relay_pair_code.PairCodeError(f"directory lookup answered {status}")
                        await self._register(s, code, link)
                        now_codes.append(code)
                        break
                self._registered = now_codes
                self._last_ok = self._clock()
                return "published"
        except (relay_pair_code.PairCodeError, aiohttp.ClientError, asyncio.TimeoutError, OSError) as e:
            log.warning("directory: not updated this time (%s)", type(e).__name__)
            return "relay-unavailable"

    async def run(self) -> None:
        """Forever: re-publish on a claim (poke), on a timer, and notice when the owner record goes away."""
        while True:
            await self.sync()
            try:
                await asyncio.wait_for(self.poke.wait(), WATCH_EVERY_S)
            except asyncio.TimeoutError:
                pass
            self.poke.clear()
