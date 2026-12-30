"""APNs, the parts every product's server needs and must not get different: the signed provider token, which host a device
token belongs to, the alert payload, Apple's refusal reason, and what that reason means for the stored token.

ONE copy. PrinterPilot's hub (``printerpilot_hub/push.py``) and another app (its own code) each had
their own; each keeps only its TRANSPORT (httpx HTTP/2 on the hub, curl in another app, whose nightly job runs under
Homebrew python) and its storage of device tokens. The rules follow a production relay's push code, the most
complete sender:

  * A TOKEN IS PRUNED ONLY WHEN APPLE SAYS ``Unregistered`` (410: the app was removed). ``BadDeviceToken`` (400) is NEVER
    grounds to delete: it is also what Apple answers to a token sent to the wrong environment, so pruning on it would
    silently delete good phones after an environment mix-up (Owlka R2-N23). Another app used to prune on it.
  * A device token is valid in exactly ONE environment (sandbox for a Debug build, production for TestFlight and the App
    Store); the phone states which when it registers, and ``host_for`` reads it back. No retry against the other host.
  * "time-sensitive" breaks through a Focus. Owlka's rule: only for an alert that NEEDS the person (a card, a stopped
    print). The caller chooses; this module only refuses a level Apple does not know.

Standard library only at import. ``cryptography`` (present in the hub's venv and in Homebrew's python3) is imported only
when a token is signed. Never logs or returns the key; a refusal message never quotes it.
"""
from __future__ import annotations

import base64
import json
import time
from typing import Any, Optional

PROD_HOST = "api.push.apple.com"
SANDBOX_HOST = "api.sandbox.push.apple.com"
HOSTS = {"production": PROD_HOST, "sandbox": SANDBOX_HOST}
TOKEN_LIFETIME_S = 45 * 60            # Apple refuses a provider token older than an hour, and throttles re-signing
INTERRUPTION_LEVELS = ("passive", "active", "time-sensitive", "critical")

UNREGISTERED = "unregistered"         # prune the token
BAD_TOKEN = "bad_token"               # keep it, say so: malformed OR the wrong environment
KEEP = "keep"                         # transient or unknown: leave it alone


class ApnsKeyError(ValueError):
    """The provider key cannot be used. The message never quotes the key."""


def _b64u(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def sign_provider_token(key_id: str, team_id: str, pem: str | bytes, *, now: Optional[float] = None) -> str:
    """A signed ES256 JWT for APNs (header ``alg``/``kid``, claims ``iss``/``iat``). Raises ``ApnsKeyError`` for a key that
    is not a readable EC P-256 private key."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
    from cryptography.hazmat.primitives.hashes import SHA256

    t = time.time() if now is None else now
    try:
        key = serialization.load_pem_private_key(pem.encode() if isinstance(pem, str) else pem, password=None)
    except Exception as e:  # noqa: BLE001 - the message must not quote the key
        raise ApnsKeyError("not a readable private key") from e
    if not isinstance(key, ec.EllipticCurvePrivateKey):
        raise ApnsKeyError("not the kind of key Apple issues (it must be EC P-256)")
    header = _b64u(json.dumps({"alg": "ES256", "kid": key_id}, separators=(",", ":")).encode())
    claims = _b64u(json.dumps({"iss": team_id, "iat": int(t)}, separators=(",", ":")).encode())
    r, s = decode_dss_signature(key.sign(f"{header}.{claims}".encode(), ec.ECDSA(SHA256())))
    return f"{header}.{claims}.{_b64u(r.to_bytes(32, 'big') + s.to_bytes(32, 'big'))}"


class TokenCache:
    """One signed token, re-signed when it is ``lifetime`` old. Not thread-safe by itself: a caller sharing it across
    threads holds its own lock (another app does)."""

    def __init__(self, lifetime: float = TOKEN_LIFETIME_S) -> None:
        self.lifetime = lifetime
        self._tok: Optional[str] = None
        self._until = 0.0

    def get(self, key_id: str, team_id: str, pem: str | bytes, *, now: Optional[float] = None) -> str:
        t = time.time() if now is None else now
        if self._tok and t < self._until:
            return self._tok
        self._tok = sign_provider_token(key_id, team_id, pem, now=t)
        self._until = t + self.lifetime
        return self._tok

    def clear(self) -> None:
        self._tok, self._until = None, 0.0


def host_for(environment: Optional[str], default: str = PROD_HOST) -> str:
    """The host THIS token belongs to: the environment the phone stated at registration, else ``default`` (production,
    which is what a TestFlight build needs)."""
    return HOSTS.get(environment or "", default)


def alert_payload(title: str, body: str, *, interruption_level: Optional[str] = None, badge: Optional[int] = None,
                  category: Optional[str] = None, sound: Optional[str] = "default",
                  data: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """An ordinary alert push. ``data`` goes beside ``aps`` (and never overwrites it). Raises ValueError for an
    interruption level Apple does not know."""
    aps: dict[str, Any] = {"alert": {"title": title, "body": body}}
    if sound:
        aps["sound"] = sound
    if interruption_level:
        if interruption_level not in INTERRUPTION_LEVELS:
            raise ValueError(f"{interruption_level!r} is not an interruption level Apple knows.")
        aps["interruption-level"] = interruption_level
    if badge is not None:
        aps["badge"] = max(0, int(badge))
    if category:
        aps["category"] = category
    return {**(data or {}), "aps": aps}


def headers(provider_token: str, topic: str, *, push_type: str = "alert", priority: int = 10,
            collapse_id: Optional[str] = None) -> dict[str, str]:
    """The request headers. ``apns-collapse-id`` is capped at Apple's 64 bytes."""
    h = {"authorization": f"bearer {provider_token}", "apns-topic": topic, "apns-push-type": push_type,
         "apns-priority": str(priority)}
    if collapse_id:
        h["apns-collapse-id"] = collapse_id.encode("utf-8")[:64].decode("utf-8", "ignore")
    return h


def parse_reason(body: str) -> str:
    """Apple's ``{"reason": "..."}`` from a refusal body; the start of the raw body if it is not that shape."""
    try:
        d = json.loads(body or "")
        if isinstance(d, dict) and d.get("reason"):
            return str(d["reason"])
    except ValueError:
        pass
    return (body or "").strip()[:120]


def token_fate(status: int, reason: str) -> str:
    """What a refusal means for the stored token, by EXACT reason (Owlka's ``classify_apns_reason``): ``UNREGISTERED``
    (410, or the reason ``Unregistered``) prunes it; ``BAD_TOKEN`` keeps it and reports it; anything else is ``KEEP``."""
    if status == 410 or reason == "Unregistered":
        return UNREGISTERED
    if reason == "BadDeviceToken":
        return BAD_TOKEN
    return KEEP
