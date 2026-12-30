"""The 12-character pairing code, ported from the reference app (the relay's `pair_code.rs`,
`owlka-desktop/.../standalone_pairing.rs`).

Same alphabet, same length, same normalisation, same hash, same signing bytes and same three relay routes, so the
relay that already serves Owlka serves this unchanged. The hub plays the part Owlka's desktop plays: it mints a code,
signs a registration with its relay key, and the relay maps the code to a deeplink the phone opens. The relay is a
DISCOVERY service only: it never sees the code (only SHA-256 of it) and never decides who may pair. The hub still
checks the one-time secret inside the deeplink when the phone actually connects (`relay_client._on_pair_attempt`).

Used for the cases a phone connecting at home cannot cover: a second phone, a household member, a phone that has never
been on the home network. It is shown on a phone that is already connected; it is never typed into a terminal.

Threat model (as Owlka states it): accidents and casual guessing, not a malicious Mac. Online-only brute force over a
31^12 space, rate-limited per client by the relay; the deeplink names public keys plus a secret that works once, for
15 minutes. Revoke (`/pair-code/revoke`) is NOT called: the short expiry and the single-use secret bound a leaked code."""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import secrets
import time
from urllib.parse import quote

import aiohttp

from .relay_identity import HubIdentity

ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"      # 31 symbols, no I, L, O, 0, 1 (identical to the reference app's)
CODE_LEN = 12
REGISTER_PATH = "/pair-code/register"
LOOKUP_PATH = "/pair-code/lookup"
REVOKE_PATH = "/pair-code/revoke"


class PairCodeError(Exception):
    def __init__(self, reason: str, fix: str = ""):
        super().__init__(reason)
        self.reason, self.fix = reason, fix


def new_code() -> str:
    return "".join(secrets.choice(ALPHABET) for _ in range(CODE_LEN))


def normalize(raw: str) -> str:
    """Strip whitespace and hyphens, upper-case: exactly what the relay and Owlka's phone do."""
    return "".join(c for c in raw if not c.isspace() and c != "-").upper()


def is_well_formed(normalized: str) -> bool:
    return len(normalized) == CODE_LEN and all(c in ALPHABET for c in normalized)


def display(code: str) -> str:
    return "-".join(code[i:i + 4] for i in range(0, CODE_LEN, 4))


def hash_code(code: str) -> str:
    """base64_standard(SHA256(code_utf8)): the relay's map key."""
    return base64.b64encode(hashlib.sha256(code.encode()).digest()).decode("ascii")


def deeplink(payload: dict) -> str:
    """The deeplink the relay stores and the phone opens. `desktop=` MUST be the signing key: the relay refuses a
    registration whose deeplink names any other (that is how a caller can only register a code for ITSELF)."""
    q = {"desktop": payload["hub"], "desktop_box": payload["box"], "relay": payload["relay"], "secret": payload["secret"]}
    return "printerpilot://pair?" + "&".join(f"{k}={quote(v, safe='')}" for k, v in q.items())


def register_signing_bytes(code_sha256_b64: str, link: str, desktop_pubkey_b64: str, expires_at_unix: int) -> bytes:
    """Compact JSON of every field but the signature, keys sorted: `register_signing_bytes` in pair_code.rs."""
    doc = {"code_sha256_b64": code_sha256_b64, "deeplink": link, "desktop_pubkey_b64": desktop_pubkey_b64,
           "expires_at_unix": expires_at_unix}
    return json.dumps(doc, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def build_register_request(ident: HubIdentity, code: str, link: str, expires_at_unix: int) -> dict:
    pub, digest = ident.routing_pubkey_b64, hash_code(code)
    sig = base64.b64encode(ident.signing.sign(register_signing_bytes(digest, link, pub, expires_at_unix))).decode("ascii")
    return {"desktop_pubkey_b64": pub, "code_sha256_b64": digest, "deeplink": link,
            "expires_at_unix": expires_at_unix, "sig_b64": sig}


async def register(relay_url: str, ident: HubIdentity, code: str, payload: dict, ttl_s: int,
                   session: aiohttp.ClientSession | None = None) -> int:
    """Registers `code` with the relay. Returns the expiry the relay recorded. Raises PairCodeError in plain English."""
    expires = int(time.time()) + ttl_s
    body = build_register_request(ident, code, deeplink(payload), expires)
    own = session is None
    s = session or aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10))
    try:
        async with s.post(relay_url.rstrip("/") + REGISTER_PATH, json=body) as r:
            if r.status == 200:
                return int((await r.json()).get("expires_at_unix", expires))
            if r.status == 429:
                raise PairCodeError("Too many codes were made in a short time.", "Wait a minute, then try again.")
            raise PairCodeError(f"The relay did not accept the code ({r.status}).", "Try again in a moment.")
    except (aiohttp.ClientError, asyncio.TimeoutError):   # the 10 s ClientTimeout raises TimeoutError, not ClientError
        raise PairCodeError("This Mac could not reach the PrinterPilot relay.", "Check the Mac is online, then try again.") from None
    finally:
        if own:
            await s.close()


def deeplink_desktop(link: str) -> str | None:
    """The `desktop=` value of a deeplink (the hub's routing key), or None."""
    from urllib.parse import parse_qs, urlparse
    try:
        vals = parse_qs(urlparse(link).query).get("desktop")
    except ValueError:
        return None
    return vals[0] if vals else None


def revoke_signing_bytes(code_sha256_b64: str, desktop_pubkey_b64: str) -> bytes:
    """`revoke_signing_bytes` in pair_code.rs: the two fields other than the signature, keys sorted."""
    return json.dumps({"code_sha256_b64": code_sha256_b64, "desktop_pubkey_b64": desktop_pubkey_b64},
                      sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
