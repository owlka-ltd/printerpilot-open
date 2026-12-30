"""A short, human-comparable name for this hub's PUBLIC KEYS.

The Mac's half of the check the phone shows. See `PrinterPilot/Hub/HubKeyFingerprint.swift` for why it
exists: on the pair-by-code route the hub's keys reach a new phone FROM THE RELAY, validated only as
"32 bytes of base64", so at that one moment a dishonest relay could substitute its own keypair and sit
in the middle. The customer compares ten characters on two screens, over a channel the relay cannot
touch, and a substitution stops being invisible.

THIS MUST AGREE WITH THE SWIFT BYTE FOR BYTE. Two implementations that differ in one constant would
each pass their own tests and show the customer two different codes for the same hub, which teaches
them that a mismatch is normal -- the exact opposite of the point. `RelayCrypto` has the same property
and is pinned the same way: `hub/tests/test_hub_key_fingerprint.py` and
`PrinterPilotTests/HubKeyFingerprintTests.swift` assert the SAME vectors on both sides.
"""
import base64
import hashlib

# Domain separation, so this digest cannot be confused with any other the product computes.
CONTEXT = b"printerpilot.hub.key.v1"

# `PairCode.alphabet` / `relay_pair_code.ALPHABET`: 31 symbols, with I, L, O, 0 and 1 removed because
# this gets read aloud and compared by eye.
ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"

LENGTH = 10


def fingerprint(routing_pubkey_b64: str, box_pubkey_b64: str) -> str | None:
    """Ten characters in two groups of five, e.g. `ABCDE-FGHJK`.

    `None` if either key is not 32 bytes of base64 -- a fingerprint is never invented for a key that
    failed to parse, because a plausible-looking code for an unusable key would have the customer
    compare two strings and learn nothing.
    """
    try:
        routing = base64.b64decode(routing_pubkey_b64, validate=True)
        box = base64.b64decode(box_pubkey_b64, validate=True)
    except Exception:
        return None
    if len(routing) != 32 or len(box) != 32:
        return None
    digest = hashlib.sha256(CONTEXT + routing + box).digest()
    return _encode(digest)


def _encode(digest: bytes) -> str:
    """First eight bytes, big-endian, written base-31.

    From a 64-bit integer rather than byte-by-byte on purpose: `byte % 31` would make the first eight
    symbols 12% more likely than the rest, and a fingerprint with a visible skew carries fewer bits
    than its length claims.
    """
    n = int.from_bytes(digest[:8], "big")
    radix = len(ALPHABET)
    out = []
    for _ in range(LENGTH):
        out.append(ALPHABET[n % radix])
        n //= radix
    s = "".join(out)
    return f"{s[: LENGTH // 2]}-{s[LENGTH // 2 :]}"


__all__ = ["CONTEXT", "ALPHABET", "LENGTH", "fingerprint"]
