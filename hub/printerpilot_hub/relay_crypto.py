"""End-to-end encryption between the hub and a paired phone: X25519 ECDH -> HKDF-SHA256 ->
ChaCha20-Poly1305, via the `cryptography` package. Nothing is hand-rolled.

The construction (salt, info, nonce size, ciphertext||tag layout) is the one Owlka's bridge and iOS
`RelayCrypto.swift` already use, so the Swift side can reuse it unchanged. The relay carries
`nonce_b64` / `ciphertext_b64` and cannot open them: it holds neither box key."""
from __future__ import annotations

import base64
import binascii
import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

KDF_SALT = b"owlka.relay.v1"
KDF_INFO = b"owlka.relay.envelope.v1"
NONCE_LEN = 12
TAG_LEN = 16
KEY_LEN = 32


class CryptoError(Exception):
    """A frame could not be opened or a key was malformed. The message never contains key material."""


def _public(box_pubkey_b64: str) -> X25519PublicKey:
    try:
        raw = base64.b64decode(box_pubkey_b64, validate=True)
    except (TypeError, binascii.Error):
        raise CryptoError("box public key is not valid base64") from None
    if len(raw) != KEY_LEN:
        raise CryptoError("box public key is not 32 bytes")
    return X25519PublicKey.from_public_bytes(raw)


def _key(own: X25519PrivateKey, peer_box_pubkey_b64: str) -> ChaCha20Poly1305:
    try:
        shared = own.exchange(_public(peer_box_pubkey_b64))
    except ValueError:                       # low-order point: X25519 refuses an all-zero shared secret
        raise CryptoError("box public key is not acceptable") from None
    return ChaCha20Poly1305(HKDF(hashes.SHA256(), KEY_LEN, KDF_SALT, KDF_INFO).derive(shared))


def seal(plaintext: bytes, own: X25519PrivateKey, peer_box_pubkey_b64: str) -> tuple[str, str]:
    """-> (nonce_b64, ciphertext_b64). Fresh random 96-bit nonce per frame."""
    nonce = os.urandom(NONCE_LEN)
    ct = _key(own, peer_box_pubkey_b64).encrypt(nonce, plaintext, None)
    return base64.b64encode(nonce).decode("ascii"), base64.b64encode(ct).decode("ascii")


def open_sealed(nonce_b64: str, ciphertext_b64: str, own: X25519PrivateKey, peer_box_pubkey_b64: str) -> bytes:
    try:
        nonce = base64.b64decode(nonce_b64, validate=True)
        ct = base64.b64decode(ciphertext_b64, validate=True)
    except (TypeError, binascii.Error):
        raise CryptoError("frame is not valid base64") from None
    if len(nonce) != NONCE_LEN:
        raise CryptoError("nonce is not 12 bytes")
    if len(ct) < TAG_LEN:
        raise CryptoError("ciphertext is shorter than its tag")
    try:
        return _key(own, peer_box_pubkey_b64).decrypt(nonce, ct, None)
    except InvalidTag:
        raise CryptoError("frame failed authentication") from None
