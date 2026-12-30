"""The hub's relay private keys moving out of a JSON file and into the macOS Keychain.

NO TEST HERE TOUCHES THE REAL KEYCHAIN. A Keychain item is only readable from a GUI login session, so a
test that reached for one would pass on the Mac's own desktop and fail over SSH and on a build machine.
Every test either takes the autouse `fake_keychain` fixture (an in-memory `MemoryStore`) or passes its own,
and `MemoryStore(fail_set=…, fail_get=…)` is how the two failures that matter are reached.

What these pin, in the order of how badly each would bite a customer:

 1. A NEW IDENTITY IS NEVER MINTED FOR A HUB THAT ALREADY HAD ONE. A new identity unpairs every phone the
    customer owns, with no message anywhere. An unreadable Keychain must therefore refuse, not regenerate.
 2. A failed Keychain write keeps the file and the hub keeps working. A key in a 0600 file for one more run
    is a far smaller harm than a pairing that cannot be recovered.
 3. Nothing secret reaches a log line or an exception on any of those paths.
"""
from __future__ import annotations

import json
import logging
import stat

import pytest

from printerpilot_hub import paths
from printerpilot_hub.credentials import ITEM_NOT_FOUND, KeychainStore, MemoryStore, StoreUnavailable
from printerpilot_hub.relay_identity import (KEYCHAIN_ACCOUNT, SEED_KEYS, IdentityError, load_or_create,
                                             marker_path)
from relay_identity_helpers import legacy_file
from platform_marks import WINDOWS, assert_private


def marker():
    return marker_path(paths.relay_identity_path())


def seeds_of(store) -> dict:
    return {k: store.data[KEYCHAIN_ACCOUNT][k] for k in SEED_KEYS}


# ---- migration -----------------------------------------------------------------------------------
def test_migration_moves_the_keys_into_the_keychain_and_clears_the_file(fake_keychain, caplog):
    caplog.set_level(logging.INFO)
    p, doc = legacy_file()

    ident = load_or_create()

    # The SAME identity, so every paired phone still recognises this hub.
    assert seeds_of(fake_keychain) == {k: doc[k] for k in SEED_KEYS}
    assert not p.exists()                       # and the keys are no longer anywhere on disk
    # Stable across a restart, now read from the Keychain rather than the file.
    assert load_or_create().routing_pubkey_b64 == ident.routing_pubkey_b64


def test_migration_needs_no_terminal_and_happens_on_an_ordinary_start(fake_keychain):
    """The user never runs a command, so the move has to be a side effect of the hub simply starting."""
    legacy_file()
    load_or_create()                            # the one call the hub already makes at start-up
    assert KEYCHAIN_ACCOUNT in fake_keychain.data


def test_a_failed_keychain_write_keeps_the_file_and_the_hub_keeps_working(caplog):
    caplog.set_level(logging.DEBUG)
    p, doc = legacy_file()
    store = MemoryStore(fail_set=True)

    ident = load_or_create(store=store)

    assert p.exists() and json.loads(p.read_text()) == doc   # NEVER delete a key we could not store
    assert KEYCHAIN_ACCOUNT not in store.data
    assert_private(p)
    # "Keeps working" means the identity is usable, not merely that nothing raised.
    assert ident.sign_challenge("hello") and ident.routing_pubkey_b64
    # And the move is retried at the next start rather than given up on.
    assert load_or_create(store=MemoryStore()).routing_pubkey_b64 == ident.routing_pubkey_b64
    assert not p.exists()


def test_a_write_that_does_not_read_back_is_treated_as_a_failure():
    """A store that accepts a write and then does not have it must not cost the customer their key."""
    p, doc = legacy_file()

    class Forgetful(MemoryStore):
        def set(self, account, creds):
            pass                                # accepts, stores nothing

    load_or_create(store=Forgetful())
    assert p.exists() and json.loads(p.read_text()) == doc


def test_an_interrupted_migration_clears_the_leftover_file_at_the_next_start(fake_keychain):
    p, doc = legacy_file()
    fake_keychain.data[KEYCHAIN_ACCOUNT] = dict(doc)          # stored, but the unlink never happened
    load_or_create()
    assert not p.exists()


def test_a_damaged_leftover_file_does_not_break_a_hub_whose_keys_are_in_the_keychain(fake_keychain):
    """The Keychain is the source of truth once migrated, so a stray unreadable file must not take the
    relay down. Before the move, that same damaged file was the identity and had to be loud -- which it
    still is for a hub that has not migrated (`test_a_corrupt_identity_is_loud_and_never_regenerated`)."""
    legacy_file()
    ident = load_or_create()
    p = paths.relay_identity_path()
    p.write_text("{broken")

    again = load_or_create()

    assert again.routing_pubkey_b64 == ident.routing_pubkey_b64
    assert p.read_text() == "{broken"           # left alone: it is not ours to judge or delete


def test_a_file_holding_a_different_identity_is_left_alone(fake_keychain, caplog):
    """Someone restored an old backup. Deleting it could destroy the only copy of that key."""
    caplog.set_level(logging.WARNING)
    p, file_doc = legacy_file()
    load_or_create()                                          # migrate this one in
    other, _ = legacy_file()                                   # now a DIFFERENT identity appears on disk
    ident = load_or_create()

    assert other.exists()                                      # untouched
    assert ident.routing_pubkey_b64                             # the Keychain's is the one in use
    assert "DIFFERENT" in caplog.text


# ---- the Keychain saying "no such item" when it HAD one ----------------------------------------
#
# Once migration has run there is no identity file left, so a `security` lookup that answers "there is no such item"
# from a context that cannot see the user's login keychain (root, a LaunchDaemon, an empty keychain search list) is
# indistinguishable from a brand-new hub. The marker file is how the hub tells them apart.
def test_a_keychain_that_has_forgotten_the_identity_refuses_rather_than_minting_a_new_one(fake_keychain):
    p, _ = legacy_file()
    first = load_or_create()                                  # migrates; file goes, marker appears
    assert not p.exists() and marker().exists()

    blind = MemoryStore()                                      # reads fine, and holds nothing

    with pytest.raises(IdentityError) as e:
        load_or_create(store=blind)

    assert "on record" in e.value.reason
    assert "nothing has been unpaired" in e.value.fix.lower() and str(marker()) in e.value.fix
    assert KEYCHAIN_ACCOUNT not in blind.data                  # no new identity anywhere
    assert not p.exists()
    assert first.routing_pubkey_b64                            # the real one is untouched in the Keychain


def test_deleting_the_marker_is_the_deliberate_way_to_get_a_new_identity(fake_keychain):
    legacy_file()
    load_or_create()
    marker().unlink()                                          # the act the refusal tells you to make
    fresh = MemoryStore()
    assert load_or_create(store=fresh).routing_pubkey_b64      # now it will make one
    assert KEYCHAIN_ACCOUNT in fresh.data


def test_the_refusal_names_both_causes_because_they_want_opposite_answers(fake_keychain):
    """A wrong login session and a Keychain that was reset or restored look identical here, and the right
    answer differs: leave everything alone, versus accept a new identity and re-pair. A message that named
    only the first would tell someone whose keys are genuinely gone to keep restarting the hub."""
    legacy_file()
    load_or_create()
    with pytest.raises(IdentityError) as e:
        load_or_create(store=MemoryStore())
    fix = e.value.fix
    assert ("remote session" if WINDOWS else "SSH") in fix and "desktop session" in fix                   # cause one: the keys are safe
    assert "reset your Keychain" in fix or "restored" in fix           # cause two: the keys are gone
    assert "every phone pairs" in fix and str(marker()) in fix         # and what accepting that costs


def test_a_migrated_hub_that_lost_its_marker_writes_it_again(fake_keychain):
    """Self-heal, and it is load-bearing: without it a hub that migrated under an earlier build, or whose
    config folder was tidied, silently has no guard against minting a new identity later."""
    legacy_file()
    load_or_create()
    marker().unlink()

    load_or_create()                                                    # an ordinary start

    assert marker().exists()
    with pytest.raises(IdentityError):                                  # the guard is back
        load_or_create(store=MemoryStore())


def test_the_marker_exists_before_the_file_is_removed(fake_keychain, monkeypatch):
    """Ordering, not just presence. If the file went first, a crash in between would leave a hub with the
    keys in the Keychain and no record of it -- which is the state that mints a new identity."""
    import printerpilot_hub.relay_identity as ri
    seen = []
    real = ri._unlink
    monkeypatch.setattr(ri, "_unlink", lambda path, ident: (seen.append(marker().exists()), real(path, ident)))

    legacy_file()
    load_or_create()

    assert seen == [True]


def test_the_marker_carries_the_public_key_and_neither_seed(fake_keychain):
    _, doc = legacy_file()
    ident = load_or_create()
    body = marker().read_text()
    assert json.loads(body)["routing_pubkey_b64"] == ident.routing_pubkey_b64
    for k in SEED_KEYS:
        assert doc[k] not in body and doc[k][:12] not in body
    assert_private(marker())


def test_a_failed_keychain_write_leaves_no_marker_claiming_otherwise():
    """A marker with the key still in the file would make the NEXT start refuse for no reason."""
    p, _ = legacy_file()
    load_or_create(store=MemoryStore(fail_set=True))
    assert p.exists() and not marker().exists()


# ---- a missing or unreadable key fails loudly, never silently -----------------------------------
def test_an_unreadable_keychain_refuses_rather_than_minting_a_new_identity():
    """THE expensive mistake. `security` cannot read a Keychain item over SSH, and that failure used to be
    indistinguishable from "there is no item" -- which would answer it by unpairing every phone."""
    store = MemoryStore(fail_get=True)
    assert not paths.relay_identity_path().exists()

    with pytest.raises(IdentityError) as e:
        load_or_create(store=store)

    assert ("Credential Manager" if WINDOWS else "Keychain") in e.value.reason and e.value.fix
    assert "nothing has been unpaired" in e.value.fix
    assert KEYCHAIN_ACCOUNT not in store.data                  # nothing was created
    assert not paths.relay_identity_path().exists()


def test_an_unreadable_keychain_falls_back_to_the_file_without_migrating_it(caplog):
    caplog.set_level(logging.WARNING)
    p, doc = legacy_file()
    store = MemoryStore(fail_get=True)

    ident = load_or_create(store=store)

    assert ident.routing_pubkey_b64
    assert p.exists() and json.loads(p.read_text()) == doc     # not migrated, not deleted


@pytest.mark.parametrize("row", [
    {"v": 1, "signing_seed_b64": "AAAA", "box_seed_b64": "AAAA"},        # wrong length
    {"v": 1, "signing_seed_b64": "not base64!!"},                        # unusable and half-missing
    {"v": 1},                                                            # both missing
])
def test_a_damaged_keychain_entry_is_loud_and_never_regenerated(fake_keychain, row):
    fake_keychain.data[KEYCHAIN_ACCOUNT] = row
    with pytest.raises(IdentityError) as e:
        load_or_create()
    assert "Do NOT delete" in e.value.fix
    assert fake_keychain.data[KEYCHAIN_ACCOUNT] == row                   # not overwritten with a new key
    assert not paths.relay_identity_path().exists()


def test_a_fresh_hub_whose_keychain_write_fails_still_remembers_its_identity(caplog):
    """If a brand-new identity were lost, the next start would mint a different one -- and a customer who
    paired in between would be unpaired by a restart."""
    caplog.set_level(logging.ERROR)
    store = MemoryStore(fail_set=True)

    first = load_or_create(store=store)

    p = paths.relay_identity_path()
    assert p.exists()
    assert_private(p)
    assert load_or_create(store=store).routing_pubkey_b64 == first.routing_pubkey_b64
    assert caplog.text                                                   # and it said so


# ---- nothing secret escapes --------------------------------------------------------------------
def test_no_secret_reaches_a_log_or_an_exception_on_any_failure_path(caplog):
    """Asserted against captured output, not read by eye. An f-string in an error path is the usual leak."""
    caplog.set_level(logging.DEBUG)
    p, doc = legacy_file()
    secrets_ = [doc[k] for k in SEED_KEYS]
    raised: list[str] = []

    def run(fn):
        try:
            fn()
        except IdentityError as e:
            raised.append(f"{e.reason} {e.fix} {e!r}")

    run(lambda: load_or_create(store=MemoryStore(fail_set=True)))        # migration write refused
    run(lambda: load_or_create(store=MemoryStore(fail_get=True)))        # unreadable, file present
    run(lambda: load_or_create(store=MemoryStore()))                     # a successful migration
    run(lambda: load_or_create(store=MemoryStore(fail_get=True)))        # unreadable, no file left
    run(lambda: load_or_create(store=MemoryStore()))                     # the Keychain forgot it: refuses
    marker().unlink()                                                    # the deliberate reset
    run(lambda: load_or_create(store=MemoryStore(fail_set=True)))        # fresh create, write refused
    legacy_file(doc={**doc, "box_seed_b64": "AAAA"})                     # a damaged file
    run(lambda: load_or_create(store=MemoryStore()))

    assert caplog.text and raised, "the paths under test produced no output to check"
    haystack = caplog.text + " ".join(raised)
    for s in secrets_:
        assert s not in haystack
        assert s[:12] not in haystack           # nor a recognisable prefix of one


def test_a_failing_keychain_is_reported_by_type_not_by_a_message_that_could_quote_the_key(caplog):
    """`security` takes the key on its command line, so a subprocess error's own text can carry it."""
    caplog.set_level(logging.WARNING)
    legacy_file()

    class Leaky(MemoryStore):
        def set(self, account, creds):
            raise RuntimeError(f"failed while storing {json.dumps(creds)}")

    load_or_create(store=Leaky())
    assert "RuntimeError" in caplog.text
    assert "signing_seed_b64" not in caplog.text


# ---- the store itself ---------------------------------------------------------------------------
def test_absent_and_unreadable_are_different_answers_from_the_real_store(monkeypatch):
    """The exit code is the only thing that separates them, so it is pinned here. Still no real Keychain:
    `security` is faked, which is the only honest way to exercise a code it returns."""
    import printerpilot_hub.credentials as creds_mod
    calls: list[int] = []

    class R:
        def __init__(self, rc, out=""):
            self.returncode, self.stdout, self.stderr = rc, out, "security: a message that quotes the query"

    def fake_run(code, out=""):
        def run(*a, **k):
            calls.append(1)
            return R(code, out)
        monkeypatch.setattr(creds_mod.subprocess, "run", run)

    store = KeychainStore()
    fake_run(ITEM_NOT_FOUND)
    assert store.get_strict("x") is None and store.get("x") is None      # read, and holds nothing
    fake_run(1)
    with pytest.raises(StoreUnavailable) as e:
        store.get_strict("x")
    assert "security: a message" not in str(e.value)                     # never echoes its own output
    assert store.get("x") is None                                        # `get` still forgives, unchanged
    fake_run(0, '{"signing_seed_b64":"z"}')
    assert store.get_strict("x") == {"signing_seed_b64": "z"}
    fake_run(0, "not json")
    with pytest.raises(StoreUnavailable):                                # damaged is not absent
        store.get_strict("x")
    assert calls


def test_the_relay_identity_has_its_own_keychain_account_and_does_not_collide():
    from printerpilot_hub.credentials import SERVICE
    from printerpilot_hub.push import KEYCHAIN_ACCOUNT as APNS_ACCOUNT
    assert KEYCHAIN_ACCOUNT == "relay-identity" and KEYCHAIN_ACCOUNT != APNS_ACCOUNT
    assert KeychainStore().service == SERVICE
