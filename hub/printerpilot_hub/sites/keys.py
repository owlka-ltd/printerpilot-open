"""PrinterPilot's OWN key for a site whose API needs one (Thingiverse's app token; MyMiniFactory's API key).

So this is the OWNER's key, registered under his account with the site, and set once on the hub from the command line (`python -m
printerpilot_hub site-key thingiverse`, which reads it from standard input so it never lands in shell history). There is no HTTP
route that sets it and no app screen that asks for it: a customer is never asked for a key.

THE KEY IS A SECRET. It lives in the macOS Keychain (service `printerpilot-site-<site>`, the same `default_store` the
Meshy key uses) and nowhere else: never a file, a log line, an error, or a response body. It is sent only to that site's
own API host (`service.py`). Threat model: accidents (a key in a log, a key sent to a download host), not a hostile Mac.
"""
from __future__ import annotations

import time
from typing import Any

from ..credentials import CredentialStore, default_store

ACCOUNT = "app"
KEYED_SITES = ("thingiverse", "myminifactory")


def service_name(site: str) -> str:
    return f"printerpilot-site-{site}"


class SiteKeys:
    """`get(site)` -> the key or None. A store that cannot be read is "no key" (the site then says why it is not native)."""

    TTL_S = 60.0          # a Keychain read is a `security` process: once a minute, not once per request

    def __init__(self, stores: dict[str, CredentialStore] | None = None, clock: Any = time.monotonic):
        self._stores: dict[str, Any] = dict(stores or {})
        self._cache: dict[str, tuple[float, str | None]] = {}
        self._clock = clock

    def _store(self, site: str) -> CredentialStore:
        if site not in self._stores:
            self._stores[site] = default_store(service_name(site))
        return self._stores[site]

    def get(self, site: str) -> str | None:
        hit = self._cache.get(site)
        if hit is not None and self._clock() - hit[0] < self.TTL_S:
            return hit[1]
        got = self._read(site)
        self._cache[site] = (self._clock(), got)
        return got

    def _read(self, site: str) -> str | None:
        try:
            c = self._store(site).get(ACCOUNT)
        except Exception:      # noqa: BLE001 - an unreadable Keychain is "no key", said plainly by the caller
            return None
        k = c.get("key") if isinstance(c, dict) else None
        return k.strip() if isinstance(k, str) and k.strip() else None

    def put(self, site: str, key: str) -> None:
        self._store(site).set(ACCOUNT, {"key": key.strip()})
        self._cache.pop(site, None)

    def clear(self, site: str) -> bool:
        self._cache.pop(site, None)
        return bool(self._store(site).delete(ACCOUNT))
