"""Who is asking? The phone signs in with Apple (or Google) and hands the hub the identity token it was given.
The hub checks that token ITSELF against the provider's published keys. It never takes the phone's word for who it is.

What is checked, every time, and each one is its own refusal:
  * the signature, against the provider's JWKS (`RS256` only; `none` and HMAC "signatures" are refused);
  * the issuer (`iss`) is the provider the phone said it was using;
  * the audience (`aud`) is THIS app, so a token Apple issued to some other app is no use here;
  * it has not expired.
The account is `provider:sub`. `sub` is the provider's stable, opaque id for the person; no email is read or stored.

Google needs the app's Google client id (env `PRINTERPILOT_GOOGLE_CLIENT_ID`). Without one, Google is refused with a
sentence rather than accepted with an unchecked audience.

THREAT MODEL. This stops accidents and a wrong or stale token: another app's token, an expired one, a forged one.
It is not a defence against someone who can read the customer's wifi traffic (the hub speaks plain HTTP on the
LAN, as it always has) and replay a token inside its ten-minute life; that person is on the customer's own network.
"""
from __future__ import annotations

import base64
import hmac
import json
import os
import time
from dataclasses import dataclass
from typing import Awaitable, Callable

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa

APPLE_AUDIENCE = "com.owlkaltd.printerpilot"      # the app's bundle id: what Apple puts in `aud` for native sign-in
LEEWAY_S = 60
JWKS_TTL_S = 3600
JWKS_REFETCH_MIN_S = 60                            # an unknown key id triggers a refetch, but not more than once a minute

Fetcher = Callable[[str], Awaitable[dict]]


class IdentityError(Exception):
    """A refusal, already in words the customer can act on. `status` is the HTTP code to answer with."""

    def __init__(self, reason: str, fix: str = "", status: int = 401):
        super().__init__(reason)
        self.reason, self.fix, self.status = reason, fix, status


@dataclass(frozen=True)
class Identity:
    provider: str
    sub: str

    @property
    def account(self) -> str:
        return f"{self.provider}:{self.sub}"


@dataclass(frozen=True)
class Provider:
    name: str
    issuers: tuple[str, ...]
    jwks_url: str
    audience: Callable[[], str]


def _google_audience() -> str:
    return os.environ.get("PRINTERPILOT_GOOGLE_CLIENT_ID", "").strip()


PROVIDERS: dict[str, Provider] = {
    "apple": Provider("apple", ("https://appleid.apple.com",), "https://appleid.apple.com/auth/keys", lambda: APPLE_AUDIENCE),
    "google": Provider("google", ("https://accounts.google.com", "accounts.google.com"),
                       "https://www.googleapis.com/oauth2/v3/certs", _google_audience),
}

SIGN_IN_AGAIN = "Sign in again on your phone and try once more."


def _b64(part: str) -> bytes:
    return base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))


async def fetch_json(url: str) -> dict:
    import aiohttp
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=8)) as s:
        async with s.get(url) as r:
            r.raise_for_status()
            return await r.json(content_type=None)


class IdentityVerifier:
    def __init__(self, fetch: Fetcher = fetch_json, clock: Callable[[], float] = time.time):
        self._fetch, self._clock = fetch, clock
        self._keys: dict[str, dict[str, dict]] = {}       # provider -> kid -> jwk
        self._fetched_at: dict[str, float] = {}          # last SUCCESSFUL fetch
        self._attempted_at: dict[str, float] = {}        # last attempt of any kind
        self._failed: set[str] = set()                   # providers whose latest attempt failed

    async def _key_for(self, p: Provider, kid: str) -> rsa.RSAPublicKey:
        """The provider's key for `kid`. Keys are cached for an hour. A fetch happens when the cache is empty or
        stale, or when `kid` is unknown (a rotation), but NEVER more than one attempt a minute, successful or not:
        junk tokens cannot make the hub hammer Apple, and an unreachable Apple does not cost every request an
        eight-second timeout."""
        now = self._clock()
        have = self._keys.get(p.name)
        stale = now - self._fetched_at.get(p.name, float("-inf")) >= JWKS_TTL_S
        if (have is None or stale or kid not in have) and now - self._attempted_at.get(p.name, float("-inf")) >= JWKS_REFETCH_MIN_S:
            self._attempted_at[p.name] = now
            try:
                doc = await self._fetch(p.jwks_url)
                self._keys[p.name] = {k["kid"]: k for k in doc.get("keys", []) if isinstance(k, dict) and "kid" in k}
                self._fetched_at[p.name] = now
                self._failed.discard(p.name)
            except Exception:
                self._failed.add(p.name)             # stale keys still serve a key we already hold
        have = self._keys.get(p.name)
        if have is None or (kid not in have and p.name in self._failed):    # could not look: not the caller's fault
            raise IdentityError("This Mac could not check your sign-in.",
                                "Check that the Mac is online, then try again.", status=503)
        jwk = self._keys.get(p.name, {}).get(kid)
        if not jwk or jwk.get("kty") != "RSA":
            raise IdentityError("That sign-in was not recognised.", SIGN_IN_AGAIN)
        try:
            return rsa.RSAPublicNumbers(int.from_bytes(_b64(jwk["e"]), "big"),
                                        int.from_bytes(_b64(jwk["n"]), "big")).public_key()
        except Exception:
            raise IdentityError("That sign-in was not recognised.", SIGN_IN_AGAIN)

    async def verify(self, provider: str, token: str, expected_nonce: str | None = None,
                     refuse_tied: bool = False) -> Identity:
        p = PROVIDERS.get(provider)
        if p is None:
            raise IdentityError("That way of signing in is not supported.", "Sign in with Apple.", status=400)
        audience = p.audience()
        if not audience:
            raise IdentityError(f"Signing in with {provider.title()} is not set up on this hub.", "Sign in with Apple.", status=400)
        try:
            head_b, body_b, sig_b = token.split(".")
            header, claims, sig = json.loads(_b64(head_b)), json.loads(_b64(body_b)), _b64(sig_b)
            assert isinstance(header, dict) and isinstance(claims, dict)
        except Exception:
            raise IdentityError("That sign-in was not recognised.", SIGN_IN_AGAIN)
        if header.get("alg") != "RS256" or not isinstance(header.get("kid"), str):
            raise IdentityError("That sign-in was not recognised.", SIGN_IN_AGAIN)
        key = await self._key_for(p, header["kid"])
        try:
            key.verify(sig, f"{head_b}.{body_b}".encode(), padding.PKCS1v15(), hashes.SHA256())
        except InvalidSignature:
            raise IdentityError("That sign-in was not recognised.", SIGN_IN_AGAIN)
        if claims.get("iss") not in p.issuers:
            raise IdentityError(f"That sign-in did not come from {provider.title()}.", SIGN_IN_AGAIN)
        aud = claims.get("aud")
        if audience not in (aud if isinstance(aud, list) else [aud]):
            raise IdentityError("That sign-in was issued for a different app.", SIGN_IN_AGAIN)
        exp = claims.get("exp")
        if not isinstance(exp, (int, float)) or exp + LEEWAY_S < self._clock():
            raise IdentityError("That sign-in has run out.", SIGN_IN_AGAIN)
        if expected_nonce is not None:
            # THE BINDING (account_directory.bind_nonce). The phone put a hash of its two keys and this hub's key in
            # the request, and Apple copies it into the token it signs. A token without it, or with another, was
            # not made for THIS phone and THIS hub, however genuine its signature.
            claimed = claims.get("nonce")
            if not isinstance(claimed, str) or not hmac.compare_digest(claimed.encode(), expected_nonce.encode()):
                raise IdentityError("That sign-in was not made for this phone and this Mac.", SIGN_IN_AGAIN)
        elif refuse_tied and claims.get("nonce") is not None:
            # Made for one phone (lan_signin), but presented without that phone's key: whoever sent it is not that phone.
            raise IdentityError("That sign-in was made for a different phone.", SIGN_IN_AGAIN)
        sub = claims.get("sub")
        if not isinstance(sub, str) or not sub:
            raise IdentityError("That sign-in was not recognised.", SIGN_IN_AGAIN)
        return Identity(provider, sub)
