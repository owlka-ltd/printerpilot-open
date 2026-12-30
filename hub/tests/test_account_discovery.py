"""Finding the hub by the account (account_directory.py + relay_client._pair_by_account).

Every test names the mutation that must turn it red. The three that carry the safety argument:
  * the nonce binds all THREE keys (each one is varied on its own);
  * an unclaimed hub is never claimed over the relay (the owner file must stay absent);
  * a directory entry holds public keys and no secret.
"""
import asyncio
import base64
import hashlib
import json

import pytest
from aiohttp import web
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from printerpilot_hub import relay_pair_code
from printerpilot_hub.account_directory import (AccountDirectory, BindError, bind_nonce, directory_code,
                                                entry_deeplink)
from printerpilot_hub.identity import APPLE_AUDIENCE, Identity, IdentityError, IdentityVerifier
from printerpilot_hub.ownership import OwnerStore
from printerpilot_hub.relay_client import RelayClient
from printerpilot_hub.relay_identity import load_or_create
from printerpilot_hub.relay_peers import PairingStore, PeerStore
from printerpilot_hub.tunnel import Tunnel

from relay_helpers import FakeRelay, PhoneClient, close_hub, make_hub
from test_accounts import NOW, Net, Signer

K1, K2, K3, K4 = (base64.b64encode(bytes([n]) * 32).decode() for n in (1, 2, 3, 4))


# ---- the binding ------------------------------------------------------------------------------------------------
def test_the_nonce_is_pinned_to_a_known_vector():
    """Mutation: change BIND_CONTEXT, the field order, or the encoding. The Swift test pins the SAME hex, so a drift on
    either side fails one of the two files rather than shipping a phone the hub always refuses."""
    assert bind_nonce(K1, K2, K3) == hashlib.sha256(
        b"printerpilot.siwa.bind.v1\x00" + b"\x01" * 32 + b"\x02" * 32 + b"\x03" * 32).hexdigest()


def test_each_of_the_three_keys_changes_the_nonce():
    """Mutation: drop any ONE of the three from bind_nonce. Each variant below changes exactly one key and must
    produce a different nonce, so a function that ignores the phone routing key, the phone box key or the hub
    routing key fails exactly one assertion."""
    base = bind_nonce(K1, K2, K3)
    assert bind_nonce(K4, K2, K3) != base        # phone routing key
    assert bind_nonce(K1, K4, K3) != base        # phone box key
    assert bind_nonce(K1, K2, K4) != base        # hub routing key


def test_swapping_two_keys_changes_the_nonce():
    """Mutation: sort or hash the keys as a set. Which key is which is part of what is bound."""
    assert bind_nonce(K1, K2, K3) != bind_nonce(K2, K1, K3)
    assert bind_nonce(K1, K2, K3) != bind_nonce(K1, K3, K2)


def test_a_malformed_key_is_refused_not_hashed():
    """Mutation: remove the 32-byte check, so a short key is hashed as-is (and two different triples could collide)."""
    for bad in ("", "not base64!!", base64.b64encode(b"x" * 31).decode()):
        with pytest.raises(BindError):
            bind_nonce(bad, K2, K3)


def test_directory_codes_are_stable_distinct_and_in_the_relays_alphabet():
    """Mutation: drop the slot or the provider from the HMAC input, or use a different alphabet."""
    c = directory_code("apple", "001.abc", 0)
    assert c == directory_code("apple", "001.abc", 0) and len(c) == 12 and set(c) <= set(relay_pair_code.ALPHABET)
    assert len({c, directory_code("apple", "001.abc", 1), directory_code("apple", "001.abd", 0),
                directory_code("google", "001.abc", 0)}) == 4
    assert relay_pair_code.is_well_formed(c)


def test_a_directory_entry_carries_no_secret():
    """Mutation: add `secret=` to entry_deeplink. An entry anybody can fetch must not be able to enrol anyone."""
    link = entry_deeplink(K1, K2, "https://relay.example")
    assert "secret" not in link and "desktop=" in link and "desktop_box=" in link


# ---- the token must carry the nonce -------------------------------------------------------------------------------
@pytest.fixture(autouse=True)
def waiting_to_be_set_up(isolated_dirs):
    """Setting a hub up is not what these tests are about (test_lan_ownership.py)."""
    from printerpilot_hub.ownership import OwnerStore
    OwnerStore().open_for_setup("test")


@pytest.fixture(scope="module")
def apple():
    return Signer("k1")


def _verifier(signer):
    net = Net(signer)
    clock = type("C", (), {"t": NOW, "__call__": lambda self: self.t})()
    return IdentityVerifier(fetch=net, clock=clock)


async def test_a_token_with_the_right_nonce_passes_and_one_without_is_refused(apple):
    """Mutation: skip the nonce comparison in IdentityVerifier.verify (or treat a missing nonce as a pass)."""
    v = _verifier(apple)
    n = bind_nonce(K1, K2, K3)
    assert (await v.verify("apple", apple.token(nonce=n), expected_nonce=n)).sub
    for bad in (apple.token(), apple.token(nonce=bind_nonce(K4, K2, K3)), apple.token(nonce=n.upper())):
        with pytest.raises(IdentityError) as e:
            await v.verify("apple", bad, expected_nonce=n)
        assert "not made for this phone" in e.value.reason


async def test_no_expected_nonce_keeps_the_home_wifi_path_unchanged(apple):
    """Mutation: make expected_nonce mandatory. `POST /v1/pair` on the LAN does not pass one and must keep working."""
    assert (await _verifier(apple).verify("apple", apple.token())).sub


# ---- the hub, end to end, through a relay that really verifies the handshake ------------------------------------
class Rig:
    pass


@pytest.fixture
async def rig(apple):
    r = Rig()
    r.http = await make_hub()
    r.relay = await FakeRelay().start()
    r.ident = load_or_create()
    r.peers, r.pairing, r.owner = PeerStore(), PairingStore(), OwnerStore()
    r.client = RelayClient(r.relay.url, r.ident, r.peers, r.pairing, Tunnel(r.http.app),
                           r.http.ctx.manager.printers, verifier=_verifier(apple), owner=r.owner)
    r.client.ev_poll_s = 0.02
    r.task = asyncio.create_task(r.client.run())
    r.payload = {"hub": r.ident.routing_pubkey_b64, "box": r.ident.box_pubkey_b64}
    r.phones = []

    async def phone():
        p = PhoneClient(r.relay.url, r.payload)
        await p.connect()
        r.phones.append(p)
        return p
    r.phone = phone

    async def account_pair(p, token, *, routing=None):
        body = {"k": "pair", "provider": "apple", "identity_token": token, "routing": routing or p.routing}
        from printerpilot_hub.relay_crypto import seal
        nonce, ct = seal(json.dumps(body).encode(), p.box, p.payload["box"])
        blob = base64.b64decode(p.box_pub) + base64.b64decode(ct)
        await p._send({"nonce_b64": nonce, "ciphertext_b64": base64.b64encode(blob).decode()})
        return (await asyncio.wait_for(p.frames.get(), 5))[1]
    r.account_pair = account_pair
    r.nonce_for = lambda p: bind_nonce(p.routing, p.box_pub, r.ident.routing_pubkey_b64)
    end = asyncio.get_running_loop().time() + 5
    while not r.client.connected:
        assert asyncio.get_running_loop().time() < end
        await asyncio.sleep(0.01)
    yield r
    r.task.cancel()
    await asyncio.gather(r.task, return_exceptions=True)
    for p in r.phones:
        await p.close()
    await r.relay.stop()
    await close_hub(r.http)


def _owned_by(rig, sub="001.abc"):
    assert rig.owner.claim(Identity("apple", sub)).value == "claimed"


async def test_the_owners_phone_pairs_by_account_and_then_talks(rig, apple):
    """Mutation: make _pair_by_account refuse unconditionally, or forget `self._peers.add`. The paired phone must
    then get an ordinary sealed answer to a request, which proves the peer was really recorded."""
    _owned_by(rig)
    p = await rig.phone()
    assert await rig.account_pair(p, apple.token(sub="001.abc", nonce=rig.nonce_for(p))) == {"k": "pair-ok"}
    assert rig.peers.get(p.routing) is not None
    assert (await p.request("GET", "/v1/printers"))["status"] == 200


async def test_an_unclaimed_hub_refuses_and_stays_unclaimed(rig, apple):
    """THE LAN-ONLY CLAIM. Mutation: in _pair_by_account replace `is_claimed()`/`owns()` with `claim(who)`. The hub
    would then be taken over the relay by a perfectly genuine, perfectly bound token, and the owner file would
    appear. Both are asserted: the refusal AND that no owner record was written."""
    p = await rig.phone()
    reply = await rig.account_pair(p, apple.token(sub="999.stranger", nonce=rig.nonce_for(p)))
    assert reply["k"] == "pair-refused" and "not been set up" in reply["reason"]
    assert not rig.owner.is_claimed() and not rig.owner.path.exists()
    assert rig.peers.get(p.routing) is None


async def test_another_account_is_refused_and_does_not_take_the_hub(rig, apple):
    """Mutation: drop the `owns` check. A different, genuine Apple account with a correctly bound token must not get in."""
    _owned_by(rig, "001.abc")
    p = await rig.phone()
    reply = await rig.account_pair(p, apple.token(sub="002.someone-else", nonce=rig.nonce_for(p)))
    assert reply["k"] == "pair-refused" and "different account" in reply["reason"]
    assert rig.peers.get(p.routing) is None


async def test_a_token_bound_to_another_phone_cannot_enrol_this_one(rig, apple):
    """Mutation: compute the expected nonce from anything but the SENDER'S keys. A valid owner token captured from
    phone A is replayed by phone B: it carries A's nonce, so B is refused."""
    _owned_by(rig)
    a, b = await rig.phone(), await rig.phone()
    stolen = apple.token(sub="001.abc", nonce=rig.nonce_for(a))
    reply = await rig.account_pair(b, stolen)
    assert reply["k"] == "pair-refused" and "not made for this phone" in reply["reason"]
    assert rig.peers.get(b.routing) is None


async def test_a_token_bound_to_another_hub_cannot_enrol_here(rig, apple):
    """Mutation: leave the hub's own routing key out of the nonce the hub recomputes. A token the phone bound to some
    OTHER hub (same account, same phone keys) is useless on this one."""
    _owned_by(rig)
    p = await rig.phone()
    other_hub = bind_nonce(p.routing, p.box_pub, K4)
    reply = await rig.account_pair(p, apple.token(sub="001.abc", nonce=other_hub))
    assert reply["k"] == "pair-refused" and rig.peers.get(p.routing) is None


async def test_a_token_that_binds_a_different_box_key_is_refused(rig, apple):
    """Mutation: omit the phone BOX key from the nonce. Same routing key, same hub, but the token was bound to a box key
    the attacker does not hold; sealing to the hub with another box key must not work."""
    _owned_by(rig)
    p = await rig.phone()
    wrong_box = bind_nonce(p.routing, K4, rig.ident.routing_pubkey_b64)
    reply = await rig.account_pair(p, apple.token(sub="001.abc", nonce=wrong_box))
    assert reply["k"] == "pair-refused" and rig.peers.get(p.routing) is None


async def test_a_token_with_no_nonce_is_refused(rig, apple):
    """Mutation: pass `expected_nonce=None` from _pair_by_account. A plain Apple token (the kind the home Wi-Fi path
    accepts) must be useless over the relay."""
    _owned_by(rig)
    p = await rig.phone()
    reply = await rig.account_pair(p, apple.token(sub="001.abc"))
    assert reply["k"] == "pair-refused" and rig.peers.get(p.routing) is None


async def test_repeated_failures_lock_the_phone_out(rig, apple):
    """Mutation: remove the pair_limiter calls. Five wrong sign-ins, then even a right one is told to wait."""
    _owned_by(rig)
    p = await rig.phone()
    for _ in range(5):
        assert (await rig.account_pair(p, apple.token(sub="002.x", nonce=rig.nonce_for(p))))["k"] == "pair-refused"
    reply = await rig.account_pair(p, apple.token(sub="001.abc", nonce=rig.nonce_for(p)))
    assert reply["k"] == "pair-refused" and "Too many" in reply["reason"] and rig.peers.get(p.routing) is None


async def test_forged_or_unbound_tokens_count_against_the_phone_too(rig, apple):
    """Mutation: record failures only for the wrong-account case. Five tokens that FAIL VERIFICATION (no nonce) lock the
    phone out as well, so a guesser cannot probe the verifier for free."""
    _owned_by(rig)
    p = await rig.phone()
    for _ in range(5):
        assert (await rig.account_pair(p, apple.token(sub="001.abc")))["k"] == "pair-refused"
    reply = await rig.account_pair(p, apple.token(sub="001.abc", nonce=rig.nonce_for(p)))
    assert "Too many" in reply["reason"] and rig.peers.get(p.routing) is None


async def test_the_one_time_code_route_still_works(rig):
    """Mutation: make the account branch swallow every pair frame. The 12-character code path must be unchanged."""
    p = PhoneClient(rig.relay.url, {**rig.payload, "secret": rig.pairing.create()})
    await p.connect()
    rig.phones.append(p)
    assert (await p.pair()) == {"k": "pair-ok"}


async def test_the_relay_never_sees_the_token(rig, apple):
    """END-TO-END ENCRYPTION. Mutation: send the pairing body unsealed. Everything the relay carried is searched for
    the token, the account id and the nonce: none of them may appear."""
    _owned_by(rig)
    p = await rig.phone()
    token = apple.token(sub="001.abc", nonce=rig.nonce_for(p))
    assert await rig.account_pair(p, token) == {"k": "pair-ok"}
    wire = "".join(rig.relay.seen)
    assert "envelope" in wire
    for secret in (token, token.split(".")[1], "001.abc", rig.nonce_for(p), "identity_token"):
        assert secret not in wire


# ---- the directory ------------------------------------------------------------------------------------------------
class PairCodeRelay:
    """The relay's three pair-code routes, with the real signature check, so a registration signed wrongly fails."""

    def __init__(self):
        self.entries: dict[str, dict] = {}
        self.registers = 0

    async def start(self):
        app = web.Application()
        app.router.add_post("/pair-code/register", self.register)
        app.router.add_post("/pair-code/lookup", self.lookup)
        app.router.add_post("/pair-code/revoke", self.revoke)
        self.runner = web.AppRunner(app)
        await self.runner.setup()
        site = web.TCPSite(self.runner, "127.0.0.1", 0)
        await site.start()
        self.url = f"http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}"
        return self

    async def stop(self):
        await self.runner.cleanup()

    @staticmethod
    def _verify(pub_b64, msg, sig_b64):
        Ed25519PublicKey.from_public_bytes(base64.b64decode(pub_b64)).verify(base64.b64decode(sig_b64), msg)

    async def register(self, request):
        b = await request.json()
        self._verify(b["desktop_pubkey_b64"], relay_pair_code.register_signing_bytes(
            b["code_sha256_b64"], b["deeplink"], b["desktop_pubkey_b64"], b["expires_at_unix"]), b["sig_b64"])
        assert relay_pair_code.deeplink_desktop(b["deeplink"]) == b["desktop_pubkey_b64"]
        self.entries[b["code_sha256_b64"]] = {"deeplink": b["deeplink"], "revoked": False}
        self.registers += 1
        return web.json_response({"ok": True, "expires_at_unix": b["expires_at_unix"]})

    async def lookup(self, request):
        code = (await request.json())["code"]
        e = self.entries.get(relay_pair_code.hash_code(code))
        if e is None:
            return web.json_response({"error": "no_such_code"}, status=404)
        if e["revoked"]:
            return web.json_response({"error": "code_revoked"}, status=410)
        return web.json_response({"deeplink": e["deeplink"]})

    async def revoke(self, request):
        b = await request.json()
        self._verify(b["desktop_pubkey_b64"], relay_pair_code.revoke_signing_bytes(
            b["code_sha256_b64"], b["desktop_pubkey_b64"]), b["sig_b64"])
        if b["code_sha256_b64"] in self.entries:
            self.entries[b["code_sha256_b64"]]["revoked"] = True
        return web.json_response({"ok": True})


@pytest.fixture
async def directory():
    d = type("D", (), {})()
    d.relay = await PairCodeRelay().start()
    d.ident = load_or_create()
    d.owner = OwnerStore()
    d.dir = AccountDirectory(d.relay.url, d.ident, d.owner)
    yield d
    await d.relay.stop()


def _find(d, sub="001.abc", slot=0):
    return d.relay.entries.get(relay_pair_code.hash_code(directory_code("apple", sub, slot)))


async def test_an_unclaimed_hub_publishes_nothing(directory):
    """Mutation: publish without checking the owner record. An unclaimed hub must not be discoverable by anyone."""
    assert await directory.dir.sync() == "unclaimed"
    assert directory.relay.entries == {} and directory.relay.registers == 0


async def test_a_claimed_hub_is_found_by_its_account_with_public_keys_only(directory):
    """Mutation: register under a code derived from anything but the owner's account, or put a secret in the link."""
    directory.owner.claim(Identity("apple", "001.abc"))
    assert await directory.dir.sync() == "published"
    link = _find(directory)["deeplink"]
    assert relay_pair_code.deeplink_desktop(link) == directory.ident.routing_pubkey_b64
    assert "secret" not in link
    assert _find(directory, "002.other") is None


async def test_a_second_hub_of_the_same_account_takes_the_next_slot_not_the_first(directory):
    """Mutation: always register slot 0. Two Macs on one account would overwrite each other on every refresh."""
    directory.owner.claim(Identity("apple", "001.abc"))
    await directory.dir.sync()
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
    from printerpilot_hub.relay_identity import HubIdentity
    other = HubIdentity(Ed25519PrivateKey.generate(), X25519PrivateKey.generate())
    second = AccountDirectory(directory.relay.url, other, directory.owner)
    await second.sync()
    assert relay_pair_code.deeplink_desktop(_find(directory, slot=0)["deeplink"]) == directory.ident.routing_pubkey_b64
    assert relay_pair_code.deeplink_desktop(_find(directory, slot=1)["deeplink"]) == other.routing_pubkey_b64
    await directory.dir.sync()                                   # a refresh leaves both where they are
    assert relay_pair_code.deeplink_desktop(_find(directory, slot=0)["deeplink"]) == directory.ident.routing_pubkey_b64


async def test_forgetting_the_mac_withdraws_the_entry(directory):
    """Mutation: never revoke. After the owner releases the hub its entry must stop answering."""
    who = Identity("apple", "001.abc")
    directory.owner.claim(who)
    await directory.dir.sync()
    directory.owner.release(who)
    assert await directory.dir.sync() == "withdrawn"
    assert _find(directory)["revoked"] is True


async def test_a_relay_that_is_down_is_a_retry_not_a_crash(directory):
    """Mutation: let the aiohttp error escape sync(). The relay being down must cost one quiet retry."""
    directory.owner.claim(Identity("apple", "001.abc"))
    await directory.relay.stop()
    assert await directory.dir.sync() == "relay-unavailable"
    directory.relay = await PairCodeRelay().start()               # so the fixture's stop() has something to stop
