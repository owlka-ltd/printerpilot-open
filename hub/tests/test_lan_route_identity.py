"""Coming home to the LAN: a phone paired through the relay finds its Mac on the Wi-Fi. The hub's half is three things,
each with the mutation that must turn it red."""
import base64

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from printerpilot_hub import advertise
from printerpilot_hub.relay_identity import load_or_create
from printerpilot_hub.server import LAN_IDENTITY_CONTEXT
from printerpilot_hub.tunnel import call_route

from relay_helpers import close_hub, make_hub
import pytest

PEER = "A" * 43 + "="


@pytest.fixture
async def http(isolated_dirs):
    h = await make_hub()
    yield h
    await close_hub(h)


async def test_the_announcement_carries_the_routing_key_and_old_phones_see_no_change():
    """Mutation: drop `id`, or add it when no id is known (an old app must see exactly what it saw)."""
    assert advertise.txt_record("m", 8095, [], None, "KEY")["id"] == "KEY"
    assert "id" not in advertise.txt_record("m", 8095, [])


async def test_the_identity_answer_is_a_signature_a_phone_can_check_with_the_pinned_key(http):
    """Mutation: sign without the context, sign a different nonce, or return a different key than the relay identity."""
    r = await http.get("/v1/lan/identity", params={"nonce": "abcdefgh12345678"})   # NO Authorization header
    assert r.status == 200
    body = await r.json()
    ident = load_or_create()
    assert body["routing"] == ident.routing_pubkey_b64
    key = Ed25519PublicKey.from_public_bytes(base64.b64decode(body["routing"]))
    key.verify(base64.b64decode(body["sig"]), LAN_IDENTITY_CONTEXT + b"abcdefgh12345678")
    with pytest.raises(InvalidSignature):
        key.verify(base64.b64decode(body["sig"]), LAN_IDENTITY_CONTEXT + b"another-nonce-xx")
    with pytest.raises(InvalidSignature):   # not usable as the relay-handshake signature
        key.verify(base64.b64decode(body["sig"]), b"abcdefgh12345678")


async def test_the_identity_route_refuses_a_short_nonce(http):
    """Mutation: drop the length check; a caller could then get a signature over an empty or tiny value."""
    assert (await http.get("/v1/lan/identity", params={"nonce": "x"})).status == 400
    assert (await http.get("/v1/lan/identity")).status == 400


async def test_a_credential_is_given_only_to_a_relay_phone_and_works_on_the_lan(http):
    """Mutation: drop the RELAY_PEER check (anyone on the Wi-Fi could mint a token), or return a token that is not stored."""
    assert (await http.post("/v1/lan/credential")).status == 401                      # no bearer, not a relay peer
    assert (await http.post("/v1/lan/credential", headers=http.h)).status == 404      # a LAN token holder has no use for it
    status, body = await call_route(http.app, PEER, "POST", "/v1/lan/credential", None, None)
    assert status == 200 and body["token"].startswith("pp_")
    ok = await http.get("/v1/printers", headers={"Authorization": f"Bearer {body['token']}"})
    assert ok.status == 200


async def test_asking_again_replaces_the_phones_credential(http):
    """Mutation: use create() instead of create_replacing(); each ask would leave another live token."""
    _, first = await call_route(http.app, PEER, "POST", "/v1/lan/credential", None, None)
    _, second = await call_route(http.app, PEER, "POST", "/v1/lan/credential", None, None)
    h = lambda t: {"Authorization": f"Bearer {t}"}
    assert (await http.get("/v1/printers", headers=h(first["token"]))).status == 401
    assert (await http.get("/v1/printers", headers=h(second["token"]))).status == 200
    assert (await http.get("/v1/printers", headers=http.h)).status == 200            # other tokens untouched


async def test_replacing_never_deletes_an_account_token_or_another_label(http):
    """Mutation: drop the `or t.get("account")` clause. An account-minted token that shared the label would be revoked."""
    label = f"relay-phone-{PEER[:12]}"
    from printerpilot_hub.auth import TokenStore
    ts = TokenStore()
    acct = ts.create(label, account="apple:abc")
    _, got = await call_route(http.app, PEER, "POST", "/v1/lan/credential", None, None)
    assert ts.verify(acct), "a token minted by an account sign-in must survive, even with the same label"
    assert ts.verify(got["token"])
