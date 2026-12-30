"""Who may take a hub on the home network, and what a sign-in made for one phone is worth to another device."""
import json
import time

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey

from printerpilot_hub import hub as hub_mod, lan_signin, ownership, paths
from printerpilot_hub.__main__ import main as cli_main
from printerpilot_hub.account_directory import AccountDirectory, bind_nonce
from printerpilot_hub.identity import Identity
from printerpilot_hub.ownership import Claim, OwnerStore
from printerpilot_hub.relay_crypto import open_sealed, seal
from printerpilot_hub.relay_identity import load_or_create
from printerpilot_hub.relay_peers import Peer, PeerStore

from relay_helpers import pub
from test_accounts import NOW, OLD_HUB_MARKER, apple, bearer, hub, sign_in    # noqa: F401 -- fixtures

OWNER, OTHER = Identity("apple", "owner"), Identity("apple", "a-neighbour")
DAMAGED = ["", "   ", "{}", "{nope", "[]", '{"owner": 7}', '{"owner": {"identities": []}}', '{"owner": {"identities": [3]}}']


class Phone:
    def __init__(self):
        self.sign, self.box = Ed25519PrivateKey.generate(), X25519PrivateKey.generate()
        self.routing, self.box_pub = pub(self.sign), pub(self.box)

    def tie(self) -> str:
        return bind_nonce(self.routing, self.box_pub, load_or_create().routing_pubkey_b64)

    def request(self, token: str, **over) -> dict:
        inner = {"k": "lan-pair", "routing": self.routing, "provider": "apple", "identity_token": token, **over}
        n, c = seal(json.dumps(inner).encode(), self.box, load_or_create().box_pubkey_b64)
        return {"box": self.box_pub, "nonce_b64": n, "ciphertext_b64": c}

    def read(self, sealed: dict) -> dict:
        return json.loads(open_sealed(sealed["nonce_b64"], sealed["ciphertext_b64"], self.box, load_or_create().box_pubkey_b64))


@pytest.fixture
def open_hub(isolated_dirs):
    OwnerStore().open_for_setup("test")


# ---- a hub nobody has claimed -------------------------------------------------------------------------------------
async def test_a_hub_that_is_not_open_for_setup_cannot_be_taken(hub, apple):
    r = await sign_in(hub, apple, sub="a-neighbour")
    body = await r.json()
    assert r.status == 403 and "token" not in body and "Restart the Mac" in body["fix"]
    assert OwnerStore().owner() is None and hub.ctx.tokens.count() == 0


async def test_a_fresh_hub_opens_when_it_starts_and_its_first_sign_in_owns_it(hub, apple):
    hub_mod.prepare_ownership(hub.ctx)
    assert (await (await sign_in(hub, apple, sub="owner")).json())["claimed"] is True
    assert not OwnerStore().is_open(), "claiming closes it"


@pytest.mark.parametrize("known", ["relay phone", "hand-made token", "unreadable list"])
async def test_a_hub_that_already_has_a_phone_is_not_opened_by_a_restart(hub, apple, known):
    if known == "relay phone":
        PeerStore().add(Peer("r", "b"))
    elif known == "hand-made token":
        hub.ctx.tokens.create("app")
    else:
        paths.relay_peers_path().write_text("{nope")
    hub_mod.prepare_ownership(hub.ctx)
    r = await sign_in(hub, apple, sub="a-neighbour")
    assert r.status == 403 and "already has a phone" in (await r.json())["reason"]
    assert OwnerStore().owner() is None


async def test_the_mac_apps_own_token_does_not_count_as_a_phone(hub):
    hub.ctx.tokens.create("PrinterPilot desktop")
    hub.ctx.tokens.create("scratch-eval")
    hub_mod.prepare_ownership(hub.ctx)
    assert OwnerStore().is_open()


async def test_a_phone_that_holds_a_working_token_can_become_the_owner_at_any_time(hub, apple):
    t = hub.ctx.tokens.create("app")
    body = {"provider": "apple", "identity_token": apple.token(sub="owner")}
    assert (await hub.post("/v1/pair", json=body, headers=bearer("pp_wrong"))).status == 403
    assert (await hub.post("/v1/pair", json=body, headers=bearer(t))).status == 200


async def test_a_phone_paired_through_the_relay_can_become_the_owner_at_any_time(hub, apple):
    p, stranger = Phone(), Phone()
    PeerStore().add(Peer(p.routing, p.box_pub))
    assert (await hub.post("/v1/pair", json=stranger.request(apple.token(nonce=stranger.tie())))).status == 403
    # A stranger naming the paired phone's public routing key, with a box key of its own, is still a stranger.
    stranger.routing = p.routing
    assert (await hub.post("/v1/pair", json=stranger.request(apple.token(nonce=stranger.tie())))).status == 403
    assert (await hub.post("/v1/pair", json=p.request(apple.token(nonce=p.tie())))).status == 200


def test_the_opening_ends_and_a_clock_set_back_does_not_hold_it(open_hub, monkeypatch):
    s, now = OwnerStore(), time.time()
    assert s.is_open()
    for t in (now + ownership.OPEN_FOR_S + 1, now - 86400):
        monkeypatch.setattr(ownership.time, "time", lambda t=t: t)
        assert not s.is_open() and s.claim(OTHER) is Claim.CLOSED
    monkeypatch.setattr(ownership.time, "time", lambda: now)
    s.opening_path.write_text("{nope")
    assert not s.is_open()


def test_the_computer_can_open_it_but_not_over_an_owner(isolated_dirs, capsys):
    assert cli_main(["allow-claim"]) == 0
    assert OwnerStore().claim(OWNER) is Claim.CLAIMED
    assert cli_main(["allow-claim"]) == 1 and not OwnerStore().is_open()


# ---- the record of who owns it --------------------------------------------------------------------------------------
@pytest.mark.parametrize("content", [*DAMAGED, None])
def test_a_damaged_or_missing_record_is_answered_by_its_copy_and_mended(open_hub, content):
    s = OwnerStore()
    assert s.claim(OWNER) is Claim.CLAIMED
    s.path.unlink() if content is None else s.path.write_text(content)
    s.open_for_setup("test")
    assert s.claim(OTHER) is Claim.TAKEN and s.claim(OWNER) is Claim.YOURS
    s.heal()
    assert json.loads(s.path.read_text())["owner"]["identities"] == [{"provider": "apple", "sub": "owner"}]
    kept = list(s.path.parent.glob("owner.json.unusable-*"))
    assert [k.read_text() for k in kept] == ([] if content is None else [content])


@pytest.mark.parametrize("content", DAMAGED)
def test_a_damaged_record_with_no_copy_is_never_an_unclaimed_hub(open_hub, content, caplog):
    s = OwnerStore()
    s.path.write_text(content)
    assert s.claim(OTHER) is Claim.DAMAGED and s.claim(OTHER, trusted=True) is Claim.DAMAGED
    assert s.is_claimed() and s.owner() is None and not s.owns(OTHER)
    assert "reset-owner" in caplog.text
    assert s.path.read_text() == content
    assert cli_main(["reset-owner"]) == 0
    assert s.claim(OWNER) is Claim.CLAIMED


async def test_the_customer_is_told_and_connected_phones_keep_working(hub, apple):
    t = hub.ctx.tokens.create("app")
    paths.owner_path().write_text("{nope")
    r = await sign_in(hub, apple, sub="a-neighbour")
    body = await r.json()
    assert r.status == 403 and "reset-owner" in body["fix"] and body["reason"] != OLD_HUB_MARKER
    assert (await hub.get("/v1/printers", headers=bearer(t))).status == 200


def test_a_hub_claimed_before_copies_existed_gets_one_at_start(open_hub):
    s = OwnerStore()
    s.claim(OWNER)
    s.backup_path.unlink()
    s.heal()
    s.path.write_text("")
    assert s.claim(OTHER) is Claim.TAKEN


def test_forgetting_and_resetting_leave_no_copy_to_bring_the_owner_back(open_hub):
    for free in (lambda s: s.release(OWNER), lambda s: s.reset()):
        s = OwnerStore()
        assert s.claim(OWNER) is Claim.CLAIMED
        assert free(s) is True
        s.heal()
        assert s.owner() is None and s.claim(OTHER) is Claim.CLAIMED
        s.reset()


def test_a_damaged_record_does_not_withdraw_the_hub_from_the_directory(isolated_dirs):
    paths.owner_path().write_text("{nope")
    d = AccountDirectory("https://relay.invalid", load_or_create(), OwnerStore())
    with pytest.raises(RuntimeError):
        d._owner_identities()


# ---- a sign-in tied to one phone -------------------------------------------------------------------------------------
async def test_a_tied_sign_in_works_and_only_its_phone_can_read_the_answer(open_hub, hub, apple):
    p, other = Phone(), Phone()
    r = await hub.post("/v1/pair", json=p.request(apple.token(sub="owner", nonce=p.tie())))
    text = await r.text()
    assert r.status == 200 and "pp_" not in text
    got = p.read(json.loads(text)["sealed"])
    assert got["claimed"] is True
    assert (await hub.get("/v1/printers", headers=bearer(got["token"]))).status == 200
    with pytest.raises(Exception):
        other.read(json.loads(text)["sealed"])


async def test_a_tied_token_is_worthless_to_any_other_device(open_hub, hub, apple):
    p, other = Phone(), Phone()
    token = apple.token(sub="owner", nonce=p.tie())
    bare = await hub.post("/v1/pair", json={"provider": "apple", "identity_token": token})
    assert bare.status == 401 and (await bare.json())["reason"] != OLD_HUB_MARKER
    assert (await hub.post("/v1/pair", json=other.request(token))).status == 401
    assert (await hub.post("/v1/pair", json=other.request(token, routing=p.routing))).status == 401
    assert hub.ctx.tokens.count() == 0


@pytest.mark.parametrize("bad", [{"box": None}, {"box": "x"}, {"nonce_b64": 5}, {"ciphertext_b64": "AAAA"}, {"ciphertext_b64": None}])
async def test_a_mangled_sealed_sign_in_is_a_plain_refusal(open_hub, hub, apple, bad):
    p = Phone()
    r = await hub.post("/v1/pair", json={**p.request(apple.token(nonce=p.tie())), **bad})
    assert r.status == 401 and (await r.json())["reason"] != OLD_HUB_MARKER


async def test_signing_in_again_does_not_pile_up_tokens_and_the_last_one_still_works(open_hub, hub, apple):
    p, got = Phone(), []
    for _ in range(4):
        r = await hub.post("/v1/pair", json=p.request(apple.token(sub="owner", nonce=p.tie())))
        got.append(p.read((await r.json())["sealed"])["token"])
    ok = [(await hub.get("/v1/printers", headers=bearer(t))).status for t in got]
    assert ok == [401, 401, 200, 200]


# ---- apps that predate it --------------------------------------------------------------------------------------------
async def test_an_older_app_still_signs_in_and_its_use_is_noted(open_hub, hub, apple):
    r = await sign_in(hub, apple, sub="owner")
    assert r.status == 200 and (await r.json())["token"].startswith("pp_")
    assert lan_signin.LanUse().read()["last_plain_sign_in"]


async def test_an_older_apps_sign_in_is_good_for_the_device_that_used_it_first(open_hub, hub, apple):
    token = apple.token(sub="owner")
    body = {"provider": "apple", "identity_token": token}
    assert (await hub.post("/v1/pair", json=body)).status == 200
    assert (await hub.post("/v1/pair", json=body)).status == 200, "a phone whose answer was lost asks again"
    h, b, s = token.split(".")
    hub.ctx.spent_sign_ins._by = {k: ("10.0.0.9", t) for k, (_, t) in hub.ctx.spent_sign_ins._by.items()}
    for again in (token, f"{h}.{b}.{s}="):
        r = await hub.post("/v1/pair", json={"provider": "apple", "identity_token": again})
        assert r.status == 401


async def test_the_switch_turns_older_sign_ins_off_and_leaves_tied_ones_alone(open_hub, hub, apple, capsys):
    assert cli_main(["lan-policy", "--require-tied-sign-in", "on"]) == 0
    r = await sign_in(hub, apple, sub="owner")
    assert r.status == 401 and "Update PrinterPilot" in (await r.json())["fix"]
    p = Phone()
    assert (await hub.post("/v1/pair", json=p.request(apple.token(nonce=p.tie())))).status == 200
    assert cli_main(["lan-policy", "--require-tied-sign-in", "off"]) == 0
    assert (await sign_in(hub, apple, sub="001.abc")).status == 200


async def test_the_hub_says_which_key_to_seal_to_and_signs_it(hub):
    import base64
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    from printerpilot_hub.server import LAN_BOX_CONTEXT
    b = await (await hub.get("/v1/lan/identity", params={"nonce": "abcdefgh"})).json()
    assert b["box"] == load_or_create().box_pubkey_b64
    Ed25519PublicKey.from_public_bytes(base64.b64decode(b["routing"])).verify(
        base64.b64decode(b["box_sig"]), LAN_BOX_CONTEXT + b"abcdefgh\x00" + b["box"].encode())
