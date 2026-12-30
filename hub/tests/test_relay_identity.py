import base64
import json
import os
import stat

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from printerpilot_hub import paths
from printerpilot_hub.credentials import MemoryStore
from printerpilot_hub.relay_crypto import CryptoError, KDF_INFO, KDF_SALT, open_sealed, seal
from printerpilot_hub.relay_identity import KEYCHAIN_ACCOUNT, SEED_KEYS, IdentityError, load_or_create
from printerpilot_hub.relay_peers import PairingStore, Peer, PeerStore, PeerStoreError
from relay_identity_helpers import legacy_file
from platform_marks import assert_private


def test_created_once_stored_in_the_keychain_not_on_disk_and_stable(fake_keychain):
    a = load_or_create()
    # The point of the whole change: the private keys are not in a file at all any more.
    assert not paths.relay_identity_path().exists()
    assert all(fake_keychain.data[KEYCHAIN_ACCOUNT][k] for k in SEED_KEYS)
    b = load_or_create()
    assert a.routing_pubkey_b64 == b.routing_pubkey_b64 and a.box_pubkey_b64 == b.box_pubkey_b64


def test_a_corrupt_identity_is_loud_and_never_regenerated(fake_keychain):
    """Still on the file, because a damaged file is what an un-migrated hub can present."""
    p = paths.relay_identity_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    for damage in (b"{not json", b'{"v":1}', json.dumps({"signing_seed_b64": "AAAA", "box_seed_b64": "AAAA"}).encode()):
        p.write_bytes(damage)
        with pytest.raises(IdentityError) as e:
            load_or_create()
        assert "Do NOT delete" in e.value.fix or "permissions" in e.value.fix
        assert p.read_bytes() == damage                      # untouched: not "healed" into a new identity
        assert KEYCHAIN_ACCOUNT not in fake_keychain.data    # and no new identity was minted into the Keychain


def test_unreadable_identity_is_loud(tmp_path):
    p, _ = legacy_file()
    os.chmod(p, 0)
    try:
        if os.access(p, os.R_OK):
            pytest.skip("running as a user that ignores file modes")
        with pytest.raises(IdentityError):
            load_or_create()
    finally:
        os.chmod(p, 0o600)


def test_private_key_never_appears_in_repr_errors_or_logs(caplog):
    import logging
    caplog.set_level(logging.DEBUG)
    p, doc = legacy_file()
    secrets_ = [doc[k] for k in SEED_KEYS]
    ident = load_or_create()                                 # migrates it into the Keychain
    load_or_create()
    assert not any(s in repr(ident) or s in str(ident) for s in secrets_)
    p.write_text(json.dumps({**doc, "box_seed_b64": "AAAA"}))
    with pytest.raises(IdentityError) as e:
        load_or_create(store=MemoryStore())
    assert doc["signing_seed_b64"] not in f"{e.value} {e.value.fix}"
    assert caplog.text and not any(s in caplog.text for s in secrets_)


def test_loose_permissions_are_tightened_on_a_file_that_stays():
    """A file only survives a start when the Keychain write failed, and then its mode still matters."""
    p, _ = legacy_file()
    os.chmod(p, 0o644)
    load_or_create(store=MemoryStore(fail_set=True))
    assert_private(p)


def test_signature_is_over_the_challenge_string_the_relay_verifies():
    ident = load_or_create()
    challenge = base64.b64encode(os.urandom(32)).decode()
    sig = base64.b64decode(ident.sign_challenge(challenge))
    Ed25519PublicKey.from_public_bytes(base64.b64decode(ident.routing_pubkey_b64)).verify(sig, challenge.encode())


# ---- crypto ------------------------------------------------------------------------------------
def test_seal_roundtrip_and_relay_cannot_read():
    from relay_helpers import pub
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
    a, b = X25519PrivateKey.generate(), X25519PrivateKey.generate()
    nonce, ct = seal(b"GET /v1/printers secret-marker", a, pub(b))
    assert b"secret-marker" not in base64.b64decode(ct)
    assert open_sealed(nonce, ct, b, pub(a)) == b"GET /v1/printers secret-marker"
    eve = X25519PrivateKey.generate()
    with pytest.raises(CryptoError):
        open_sealed(nonce, ct, eve, pub(a))
    tampered = bytearray(base64.b64decode(ct))
    tampered[0] ^= 1
    with pytest.raises(CryptoError):
        open_sealed(nonce, base64.b64encode(bytes(tampered)).decode(), b, pub(a))


def test_wire_compatible_with_owlkas_construction():
    """Derive the key independently with the documented salt/info. If the constants drift, the Swift
    RelayCrypto side (which uses these exact bytes) can no longer open our frames."""
    from relay_helpers import pub
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
    from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF
    assert (KDF_SALT, KDF_INFO) == (b"owlka.relay.v1", b"owlka.relay.envelope.v1")
    a, b = X25519PrivateKey.generate(), X25519PrivateKey.generate()
    nonce, ct = seal(b"hello", a, pub(b))
    key = HKDF(hashes.SHA256(), 32, b"owlka.relay.v1", b"owlka.relay.envelope.v1").derive(
        b.exchange(a.public_key()))
    assert ChaCha20Poly1305(key).decrypt(base64.b64decode(nonce), base64.b64decode(ct), None) == b"hello"
    assert len(base64.b64decode(nonce)) == 12


def test_every_frame_gets_a_fresh_nonce():
    from relay_helpers import pub
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
    a, b = X25519PrivateKey.generate(), X25519PrivateKey.generate()
    assert len({seal(b"x", a, pub(b))[0] for _ in range(50)}) == 50


# ---- peers and pairing secrets -----------------------------------------------------------------
def test_pairing_secret_is_single_use_expires_and_is_stored_hashed():
    now = [100.0]
    ps = PairingStore(clock=lambda: now[0])
    s = ps.create()
    assert s not in paths.relay_pairing_path().read_text()
    assert ps.consume("wrong") is False
    assert ps.consume(s) is True
    assert ps.consume(s) is False                            # used
    s2 = ps.create(ttl_s=10)
    now[0] += 11
    assert ps.consume(s2) is False                           # expired


def test_peer_store_revocation_and_damage():
    store = PeerStore()
    store.add(Peer("r1", "b1"))
    store.add(Peer("r2", "b2"))
    assert store.get("r1").box == "b1" and store.get("zzz") is None
    assert_private(paths.relay_peers_path())
    assert store.remove("r1") == 1 and store.get("r1") is None and store.get("r2")
    assert store.remove(None) == 1 and store.all() == []
    paths.relay_peers_path().write_text("garbage")
    with pytest.raises(PeerStoreError):                      # damage is an error, never "nobody is paired"
        store.get("r2")
    assert paths.relay_peers_path().read_text() == "garbage"


def test_cli_pair_relay_prints_a_working_payload_and_unpair_revokes(capsys, monkeypatch):
    from printerpilot_hub.__main__ import main as cli
    monkeypatch.setenv("PRINTERPILOT_RELAY_OWNER", "1")     # the suite's data folder is not the default: say "owner"
    assert cli(["pair-relay"]) == 2                                      # no relay url: refuses, says so
    assert cli(["pair-relay", "--relay-url", "http://relay.test"]) == 0
    payload = json.loads(capsys.readouterr().out.splitlines()[-1])
    ident = load_or_create()
    assert payload["hub"] == ident.routing_pubkey_b64 and payload["box"] == ident.box_pubkey_b64
    assert payload["relay"] == "http://relay.test" and PairingStore().consume(payload["secret"])
    PeerStore().add(Peer("r1", "b1"))
    assert cli(["unpair-relay"]) == 2                                    # must say which
    assert cli(["unpair-relay", "--phone", "r1"]) == 0 and PeerStore().all() == []
    assert cli(["unpair-relay", "--all"]) == 1                           # nothing to remove is not silent success
