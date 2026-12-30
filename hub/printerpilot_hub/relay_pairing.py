"""The pairing payload a phone needs to reach this hub through the relay, and the two doors that hand it out.

Shared by the `pair-relay` command and `POST /v1/relay/pairing` (a phone that is already connected asks for it, so
nobody types anything). Making a payload creates a ONE-TIME secret: valid
15 minutes, for one phone, stored only as a hash. That is the thing to protect, so it is only handed to a caller
with a valid Bearer token.

Threat model: this stops a stranger on the same Wi-Fi from minting a way into the printers. It is not a defence
against someone already signed in on the Mac."""
from __future__ import annotations

import os

from .relay_identity import IdentityError, is_scratch_hub, load_or_create
from .relay_peers import PAIRING_TTL_S, PairingStore

RELAY_URL_ENV = "PRINTERPILOT_RELAY_URL"


def configured_relay_url() -> str:
    if is_scratch_hub():
        return ""       # a scratch hub is not on the relay, so it offers no way to pair through it
    return os.environ.get(RELAY_URL_ENV, "").strip().rstrip("/")


def build_payload(relay_url: str) -> dict:
    """Raises IdentityError if the hub's relay identity is unusable. Creates a fresh one-time secret each call."""
    ident = load_or_create()
    secret = PairingStore().create()
    return {"v": 1, "relay": relay_url, "hub": ident.routing_pubkey_b64, "box": ident.box_pubkey_b64,
            "secret": secret}


__all__ = ["PAIRING_TTL_S", "RELAY_URL_ENV", "IdentityError", "build_payload", "configured_relay_url"]
