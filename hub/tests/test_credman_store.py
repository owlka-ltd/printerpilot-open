"""Windows Credential Manager as the hub's secret store (slice W1), run on ANY machine through a fake advapi32 layer.

`CredManStore` talks to a three-method API (`read`, `write`, `delete`) and nothing else, so everything the store decides
-- absent versus unreadable, the size limit, what a message may say, the target name -- is exercised here without
Windows. What this CANNOT show is that the real ctypes calls are right; `test_windows_secrets_real.py` does that on a
real Credential Manager, on the Windows runner only.

The one rule that matters: `ERROR_NOT_FOUND` alone means ABSENT. Any other failure means "could not ask", and for the
relay identity that is the difference between refusing to start and minting a new identity that unpairs every phone.
"""
from __future__ import annotations

import json
import logging
import types

import pytest

from printerpilot_hub import credentials, paths
from printerpilot_hub.credentials import (CRED_BLOB_LIMIT, ERROR_NOT_FOUND, CredError, CredManStore, KeychainStore,
                                          StoreUnavailable, default_store)
from printerpilot_hub.relay_identity import KEYCHAIN_ACCOUNT, SEED_KEYS, IdentityError, load_or_create, marker_path

SECRET = "s3cr3t-VALUE-do-not-leak"


class FakeCredApi:
    """advapi32 in a dict. `fail` makes every call raise that Windows error code."""

    def __init__(self, fail: int | None = None) -> None:
        self.blobs: dict[str, bytes] = {}
        self.users: dict[str, str] = {}
        self.fail = fail
        self.writes = 0

    def read(self, target):
        if self.fail:
            raise CredError(self.fail, "CredReadW failed")
        return self.blobs.get(target)

    def write(self, target, user, blob):
        if self.fail:
            raise CredError(self.fail, "CredWriteW failed")
        self.writes += 1
        self.blobs[target], self.users[target] = blob, user

    def delete(self, target):
        if self.fail:
            raise CredError(self.fail, "CredDeleteW failed")
        return self.blobs.pop(target, None) is not None


@pytest.fixture
def api():
    return FakeCredApi()


@pytest.fixture
def store(api):
    return CredManStore(api=api)


# ---- absent versus unreadable --------------------------------------------------------------------
def test_a_credential_that_is_not_there_is_absent_not_unavailable(store):
    assert store.get_strict("nobody") is None and store.get("nobody") is None


@pytest.mark.parametrize("code", [5, 87, 1004, 1312, 1169, 1783])
def test_any_other_error_is_unavailable_and_never_absent(code):
    """Access denied, no logon session, an invalid target, an RPC failure: all mean "could not ask"."""
    s = CredManStore(api=FakeCredApi(fail=code))
    with pytest.raises(StoreUnavailable) as e:
        s.get_strict("relay-identity")
    assert str(code) in str(e.value)
    assert s.get("relay-identity") is None            # the lenient reader still answers "not set up"


def test_only_error_not_found_means_absent():
    """The real layer turns ERROR_NOT_FOUND into None; a layer that raises it instead means the same thing."""
    assert ERROR_NOT_FOUND == 1168
    s = CredManStore(api=FakeCredApi(fail=1168))
    assert s.get_strict("x") is None and s.get("x") is None


@pytest.mark.parametrize("blob", [b"", b"   ", b"not json", b"[1, 2]", b'"str"', b"\xff\xfe\x00"])
def test_a_damaged_entry_is_unavailable_never_absent(api, store, blob):
    api.blobs["printerpilot-hub/x"] = blob
    with pytest.raises(StoreUnavailable):
        store.get_strict("x")


def test_an_os_error_from_the_layer_is_unavailable(store):
    class Boom(FakeCredApi):
        def read(self, target):
            raise OSError("dll missing")
    with pytest.raises(StoreUnavailable):
        CredManStore(api=Boom()).get_strict("x")


# ---- round trip, delete, naming ---------------------------------------------------------------------
def test_write_then_read_round_trips(store):
    store.set("p1", {"value": SECRET, "n": 3})
    assert store.get_strict("p1") == {"value": SECRET, "n": 3}
    store.set("p1", {"value": "new"})                     # overwrites
    assert store.get("p1") == {"value": "new"}


def test_target_is_service_slash_account_and_the_service_separates_stores(api):
    CredManStore(api=api).set("relay-identity", {"a": 1})
    CredManStore("printerpilot-llm", api=api).set("relay-identity", {"b": 2})
    assert set(api.blobs) == {"printerpilot-hub/relay-identity", "printerpilot-llm/relay-identity"}
    assert api.users["printerpilot-hub/relay-identity"] == "relay-identity"
    assert CredManStore(api=api).get("relay-identity") == {"a": 1}


def test_delete(store):
    store.set("p1", {"a": 1})
    assert store.delete("p1") is True
    assert store.get_strict("p1") is None
    assert store.delete("p1") is False                         # nothing there


def test_delete_that_fails_is_false():
    assert CredManStore(api=FakeCredApi(fail=5)).delete("x") is False


# ---- the size limit ----------------------------------------------------------------------------------
def _doc_of_size(n: int) -> dict:
    base = len(json.dumps({"k": ""}, separators=(",", ":")))
    return {"k": "a" * (n - base)}


def test_a_value_at_the_limit_fits_and_one_byte_over_is_refused_in_words(api, store):
    at = _doc_of_size(CRED_BLOB_LIMIT)
    store.set("big", at)
    assert store.get("big") == at
    over = {"k": "b" * (CRED_BLOB_LIMIT + 1) + SECRET}
    writes = api.writes
    with pytest.raises(RuntimeError) as e:
        store.set("big2", over)
    assert "too large" in str(e.value) and str(CRED_BLOB_LIMIT) in str(e.value)
    assert SECRET not in str(e.value) and "bbbb" not in str(e.value)
    assert api.writes == writes, "nothing was written, and nothing was truncated"


def test_what_the_hub_actually_stores_fits():
    """The relay identity (two 32-byte seeds), an LLM key and an APNs key (a .p8 is under 300 characters)."""
    from printerpilot_hub.relay_identity import _document
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
    ident = _document(Ed25519PrivateKey.generate(), X25519PrivateKey.generate())
    apns = {"key_id": "ABCDE12345", "team_id": "TEAM123456", "p8": "-----BEGIN PRIVATE KEY-----\n" + "A" * 200 + "\n-----END PRIVATE KEY-----"}
    llm = {"api_key": "sk-ant-" + "x" * 120}
    for doc in (ident, apns, llm):
        assert len(json.dumps(doc, separators=(",", ":")).encode()) < CRED_BLOB_LIMIT // 2


# ---- nothing secret in a message ----------------------------------------------------------------------
def test_no_error_or_log_ever_carries_the_value(caplog):
    caplog.set_level(logging.DEBUG)
    s = CredManStore(api=FakeCredApi(fail=5))
    with pytest.raises(RuntimeError) as w:
        s.set("p", {"value": SECRET})
    with pytest.raises(StoreUnavailable) as r:
        s.get_strict("p")
    assert SECRET not in str(w.value) and SECRET not in str(r.value) and SECRET not in caplog.text
    assert w.value.__cause__ is None and w.value.__suppress_context__


# ---- the platform's default ---------------------------------------------------------------------------
def test_default_store_is_credential_manager_on_windows_and_the_keychain_elsewhere(monkeypatch):
    monkeypatch.setattr(credentials, "sys", types.SimpleNamespace(platform="win32"))
    s = default_store("printerpilot-llm")
    assert isinstance(s, CredManStore) and s.service == "printerpilot-llm"
    monkeypatch.setattr(credentials, "sys", types.SimpleNamespace(platform="darwin"))
    s = default_store()
    assert type(s) is KeychainStore and s.service == credentials.SERVICE
    assert type(default_store("printerpilot-meshy")) is KeychainStore


def test_the_real_api_is_not_built_at_import_or_by_constructing_a_store(monkeypatch):
    """ctypes.WinDLL does not exist on a Mac; building a store must not need it. The cached real layer is reset first: an
    earlier test on Windows legitimately builds it, and this test must not depend on test order."""
    monkeypatch.setattr(credentials, "_cred_api", None)
    CredManStore("x")
    assert credentials._cred_api is None


# ---- the relay identity on this store -----------------------------------------------------------------
@pytest.fixture
def on_cred_man(api):
    return CredManStore(api=api)


def test_relay_identity_is_created_once_and_survives_a_restart(on_cred_man, api):
    first = load_or_create(store=on_cred_man)
    assert "printerpilot-hub/" + KEYCHAIN_ACCOUNT in api.blobs
    assert marker_path(paths.relay_identity_path()).exists()
    again = load_or_create(store=CredManStore(api=api))      # "the next process": a new store object, the same credentials
    assert again.routing_pubkey_b64 == first.routing_pubkey_b64
    assert api.writes == 1


def test_an_unreadable_credential_manager_never_mints_a_new_identity(on_cred_man, api):
    first = load_or_create(store=on_cred_man)
    api.fail = 1312                                          # no logon session: the question cannot be asked
    with pytest.raises(IdentityError):
        load_or_create(store=on_cred_man)
    api.fail = None
    assert load_or_create(store=on_cred_man).routing_pubkey_b64 == first.routing_pubkey_b64


def test_a_credential_manager_that_was_read_and_is_empty_but_has_a_marker_refuses(on_cred_man, api):
    load_or_create(store=on_cred_man)
    api.blobs.clear()                                        # read fine, holds nothing, yet the hub is on record as having one
    with pytest.raises(IdentityError):
        load_or_create(store=on_cred_man)
    assert api.writes == 1, "no new identity was written"


def test_a_scratch_hub_uses_its_own_target_and_never_the_owners(on_cred_man, api, monkeypatch):
    """#303: the guard that stops a test hub reading the real identity. The account naming is unchanged."""
    from printerpilot_hub import relay_identity
    monkeypatch.setattr(relay_identity, "_scratch", True)
    load_or_create(store=on_cred_man)
    targets = list(api.blobs)
    assert len(targets) == 1
    assert targets[0].startswith("printerpilot-hub/relay-identity-scratch-")
    assert "printerpilot-hub/" + KEYCHAIN_ACCOUNT not in targets
