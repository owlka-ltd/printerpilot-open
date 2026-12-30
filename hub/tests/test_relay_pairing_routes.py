"""Pairing a phone for the relay without a terminal: `POST /v1/relay/pairing` (authenticated, the normal route) and
the one-time secret is what must never reach the wrong caller. Each names the mutation that must turn it red."""
import plistlib
import re
from pathlib import Path

import pytest
from printerpilot_hub import hub as hub_mod
from printerpilot_hub import paths
from printerpilot_hub.relay_identity import load_or_create
from printerpilot_hub.relay_peers import PairingStore

from relay_helpers import close_hub, make_hub

RELAY = "https://relay.example.test"

# PrinterPilot's OWN relay. Not `other-relay.example.com`, which belongs to another app and
# keeps a different pair-code database. Both the hub's launch agent and the phone's
# `PairCode.defaultRelayURL` must equal this; the two tests at the bottom of this file hold them to it.
PRINTERPILOT_RELAY = "https://relay.example.com"
_HUB_PLIST = Path(__file__).resolve().parents[1] / "launchd" / "com.example.printerpilot-hub.plist"


@pytest.fixture
async def http(isolated_dirs, monkeypatch):
    monkeypatch.setenv(hub_mod.RELAY_URL_ENV, RELAY)
    h = await make_hub()
    yield h
    await close_hub(h)


async def test_an_authenticated_phone_gets_a_payload_it_can_pair_with(http):
    """Mutation: return a payload whose secret was not stored, or the wrong hub keys."""
    r = await http.post("/v1/relay/pairing", headers=http.h)
    assert r.status == 200
    p = await r.json()
    ident = load_or_create()
    assert p["v"] == 1 and p["relay"] == RELAY
    assert p["hub"] == ident.routing_pubkey_b64 and p["box"] == ident.box_pubkey_b64
    assert PairingStore().consume(p["secret"]) is True          # a real, live one-time secret


async def test_the_payload_route_needs_a_token(http):
    """Mutation: add /v1/relay/pairing to PUBLIC_PATHS. A secret for anyone is a way into the printers."""
    assert (await http.post("/v1/relay/pairing")).status == 401
    assert not paths.relay_pairing_path().exists()              # and nothing was minted


async def test_the_payload_route_says_so_when_the_relay_is_not_configured(http, monkeypatch):
    """Mutation: mint a payload with an empty relay url."""
    monkeypatch.delenv(hub_mod.RELAY_URL_ENV)
    r = await http.post("/v1/relay/pairing", headers=http.h)
    assert r.status == 404 and "not switched on" in (await r.json())["reason"]
    assert not paths.relay_pairing_path().exists()


async def test_a_damaged_identity_is_a_503_with_a_reason_not_a_500(http):
    """Mutation: let IdentityError escape the handler."""
    paths.relay_identity_path().write_text("{broken")
    r = await http.post("/v1/relay/pairing", headers=http.h)
    assert r.status == 503 and (await r.json())["reason"]
    assert paths.relay_identity_path().read_text() == "{broken"


def test_the_repo_launch_agent_sets_the_relay_url_and_it_is_one_setting():
    """Mutation: remove the variable from the plist. The hub then never dials out, which is the original fault."""
    env = plistlib.loads(_HUB_PLIST.read_bytes())["EnvironmentVariables"]
    assert env[hub_mod.RELAY_URL_ENV] == PRINTERPILOT_RELAY


def test_the_app_and_the_hub_agree_on_which_relay():
    """The hub REGISTERS a pair code on the relay it dials; the phone LOOKS IT UP at
    `PairCode.defaultRelayURL`. PrinterPilot's relay and Owlka's are separate services with separate
    databases, so if these two strings ever differ again, pair-by-code silently cannot work — the hub
    mints a code that nobody can look up. That is the state this repo was in until then, and it went
    unseen because the user's own phone pairs over the LAN, which never uses this route.

    This test exists because the OLD one asserted the stale value, so correcting the plist made it
    red: the drift was enforced in the wrong direction. It now reads both sides and compares them, so
    it pins that they AGREE rather than pinning one literal in one of the two places.

    Mutation: change either the plist string or the Swift constant on its own -> red.
    """
    env = plistlib.loads(_HUB_PLIST.read_bytes())["EnvironmentVariables"]
    hub_says = env[hub_mod.RELAY_URL_ENV]

    swift = (Path(__file__).resolve().parents[2] / "PrinterPilot" / "Hub" / "PairCode.swift").read_text()
    m = re.search(r'defaultRelayURL\s*=\s*URL\(string:\s*"([^"]+)"\)!', swift)
    assert m, "PairCode.defaultRelayURL is not in the shape this test reads; update the test, not the app"
    app_says = m.group(1)

    assert hub_says == app_says == PRINTERPILOT_RELAY, (
        f"hub dials {hub_says!r}, phone looks codes up at {app_says!r}; both must be "
        f"{PRINTERPILOT_RELAY!r}. A code registered on one relay's store cannot be found on the other."
    )


# ---- the 12-character code --------------------------------------------------
import base64
import hashlib
import json as _json

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from printerpilot_hub import relay_pair_code as rpc


def test_alphabet_length_and_normalisation_match_owlka():
    """Mutation: change a symbol, the length, or the normalisation. The relay refuses what it does not recognise."""
    assert rpc.ALPHABET == "ABCDEFGHJKMNPQRSTUVWXYZ23456789" and len(rpc.ALPHABET) == 31 and rpc.CODE_LEN == 12
    for _ in range(200):
        c = rpc.new_code()
        assert rpc.is_well_formed(c) and rpc.normalize(rpc.display(c).lower() + " ") == c
    assert not rpc.is_well_formed("ABCDEFGHJKM") and not rpc.is_well_formed("ABCDEFGHJKMI")    # short; has an I


def test_signing_bytes_are_the_exact_compact_sorted_form_the_relay_verifies():
    """Mutation: add spaces, reorder keys, or sign another field. The relay's signature check would fail."""
    got = rpc.register_signing_bytes("DIG", "printerpilot://pair?desktop=K", "K", 1800000000)
    assert got == (b'{"code_sha256_b64":"DIG","deeplink":"printerpilot://pair?desktop=K",'
                   b'"desktop_pubkey_b64":"K","expires_at_unix":1800000000}')
    assert rpc.hash_code("ABCDEFGHJKMN") == base64.b64encode(hashlib.sha256(b"ABCDEFGHJKMN").digest()).decode()


def test_a_registration_verifies_against_the_hubs_own_key_and_names_it_in_the_deeplink():
    """Mutation: sign with another key, or put another key in desktop=. The relay would answer 401 or 403."""
    ident = load_or_create()
    payload = {"hub": ident.routing_pubkey_b64, "box": ident.box_pubkey_b64, "relay": RELAY, "secret": "s3cret"}
    link = rpc.deeplink(payload)
    req = rpc.build_register_request(ident, "ABCDEFGHJKMN", link, 1800000000)
    Ed25519PublicKey.from_public_bytes(base64.b64decode(req["desktop_pubkey_b64"])).verify(
        base64.b64decode(req["sig_b64"]),
        rpc.register_signing_bytes(req["code_sha256_b64"], req["deeplink"], req["desktop_pubkey_b64"], 1800000000))
    from urllib.parse import parse_qs, urlparse
    q = parse_qs(urlparse(link).query)
    assert q["desktop"] == [ident.routing_pubkey_b64] == [req["desktop_pubkey_b64"]]
    assert q["secret"] == ["s3cret"] and q["relay"] == [RELAY]
    assert "ABCDEFGHJKMN" not in _json.dumps(req)          # the relay never sees the code itself


async def test_the_code_route_registers_with_the_relay_and_the_secret_inside_works_once(http):
    """Mutation: skip the registration, or mint a code whose secret was never stored."""
    seen = {}

    async def fake_register(url, ident, code, payload, ttl):
        seen.update(url=url, code=code, payload=payload, ttl=ttl)
        return 1800000999
    http.ctx.register_pair_code = fake_register
    r = await http.post("/v1/relay/pairing-code", headers=http.h)
    assert r.status == 200
    out = await r.json()
    assert out["expires_at_unix"] == 1800000999 and rpc.normalize(out["code"]) == seen["code"]
    assert out["code"].count("-") == 2 and seen["url"] == RELAY and seen["ttl"] == 15 * 60
    assert PairingStore().consume(seen["payload"]["secret"]) is True


async def test_the_code_route_needs_a_token_and_a_configured_relay_and_reports_a_relay_outage(http, monkeypatch):
    """Mutation: add the route to PUBLIC_PATHS; mint without a relay; let a relay failure escape as a 500."""
    assert (await http.post("/v1/relay/pairing-code")).status == 401

    async def down(*a, **k):
        raise rpc.PairCodeError("This Mac could not reach the PrinterPilot relay.", "Check the Mac is online.")
    http.ctx.register_pair_code = down
    r = await http.post("/v1/relay/pairing-code", headers=http.h)
    assert r.status == 502 and "relay" in (await r.json())["reason"]
    monkeypatch.delenv(hub_mod.RELAY_URL_ENV)
    assert (await http.post("/v1/relay/pairing-code", headers=http.h)).status == 404


async def test_a_relay_that_times_out_is_reported_not_a_500():
    """Mutation: catch only aiohttp.ClientError. The 10 s ClientTimeout raises asyncio.TimeoutError, which escaped as a 500."""
    import asyncio

    class Slow:
        def post(self, *a, **k):
            raise asyncio.TimeoutError()
    ident = load_or_create()
    with pytest.raises(rpc.PairCodeError) as e:
        await rpc.register(RELAY, ident, "ABCDEFGHJKMN", {"hub": "h", "box": "b", "relay": RELAY, "secret": "s"}, 60, session=Slow())
    assert "relay" in e.value.reason
