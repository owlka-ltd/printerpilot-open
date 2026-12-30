"""The encrypted door on the home network: what it shows, what still works without it, and when the plain one can go."""
import asyncio
import base64
import hashlib
import json
import os

import aiohttp
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from printerpilot_hub import hub as hub_mod, lan_signin, lan_tls, paths
from printerpilot_hub.__main__ import main as cli_main
from printerpilot_hub.credentials import MemoryStore
from printerpilot_hub.relay_identity import load_or_create
from printerpilot_hub.tunnel import call_route

from test_accounts import apple, bearer, hub, sign_in    # noqa: F401 -- fixtures

NONCE = "a-nonce-of-some-length"
DAY = 86400


@pytest.fixture
async def door(hub):
    """The hub's own app behind the real TLS listener, as `hub.serve` opens it."""
    hub.ctx.lan_tls = await lan_tls.open_door(hub.server.runner, "127.0.0.1", 28095, hub_mod.port_is_free)
    return hub.ctx.lan_tls


@pytest.fixture
def from_the_wifi(monkeypatch):
    monkeypatch.setattr(lan_tls, "on_this_computer", lambda remote: False)


def pinned(sha256: str) -> aiohttp.Fingerprint:
    return aiohttp.Fingerprint(bytes.fromhex(sha256))


async def fetch(door, path, sha256=None, **kw):
    async with aiohttp.ClientSession() as s:
        async with s.get(f"https://127.0.0.1:{door.port}{path}", ssl=pinned(sha256 or door.sha256), **kw) as r:
            return r.status, await r.json()


def genuine(body: dict, nonce=NONCE) -> bool:
    """Exactly what the app checks before believing the port and the certificate."""
    said = f"{body['tls']['port']}:{body['tls']['sha256']}"
    try:
        Ed25519PublicKey.from_public_bytes(base64.b64decode(load_or_create().routing_pubkey_b64)).verify(
            base64.b64decode(body["tls_sig"]), b"printerpilot.lan.tls.v1" + nonce.encode() + b"\x00" + said.encode())
        return True
    except Exception:       # noqa: BLE001
        return False


# ---- what the door shows ------------------------------------------------------------------------------------------
async def test_a_phone_can_go_from_the_signed_answer_to_an_encrypted_request(hub, door):
    told = await (await hub.get("/v1/lan/identity", params={"nonce": NONCE})).json()
    assert genuine(told) and told["tls"] == {"port": door.port, "sha256": door.sha256}
    status, _ = await fetch(door, "/v1/printers", sha256=told["tls"]["sha256"], headers=bearer(hub.ctx.tokens.create("app")))
    assert status == 200


async def test_a_changed_port_certificate_or_nonce_is_not_genuine(hub, door):
    told = await (await hub.get("/v1/lan/identity", params={"nonce": NONCE})).json()
    assert not genuine(told, nonce="another-nonce-altogether")
    assert not genuine({**told, "tls": {**told["tls"], "port": 1}})
    assert not genuine({**told, "tls": {**told["tls"], "sha256": "0" * 64}})


async def test_another_certificate_is_refused_by_a_phone_that_pins(hub, door):
    with pytest.raises(aiohttp.ServerFingerprintMismatch):
        await fetch(door, "/v1/lan/identity", sha256=hashlib.sha256(b"someone else").hexdigest(), params={"nonce": NONCE})


async def test_the_encrypted_door_asks_for_a_token_like_the_plain_one(hub, door):
    assert (await fetch(door, "/v1/printers"))[0] == 401


async def test_a_phone_away_from_home_can_ask_through_the_relay(hub, door):
    """So an answer with the certificate removed on the way is caught by the phone, not believed."""
    status, body = await call_route(hub.app, "peer", "GET", "/v1/lan/identity", {"nonce": NONCE}, None)
    assert status == 200 and genuine(body)


async def test_the_old_parts_of_the_answer_are_unchanged_without_a_door(hub):
    told = await (await hub.get("/v1/lan/identity", params={"nonce": NONCE})).json()
    assert set(told) == {"routing", "sig", "box", "box_sig"}


# ---- the certificate ----------------------------------------------------------------------------------------------
def test_the_certificate_is_kept_and_private(isolated_dirs):
    first = lan_tls.load_or_make()[1]
    assert lan_tls.load_or_make()[1] == first
    if os.name != "nt":
        assert paths.lan_certificate_path().stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize("text", ["", "not a certificate", "half"])
def test_a_damaged_certificate_is_replaced(isolated_dirs, text):
    first, path = lan_tls.load_or_make()[1], paths.lan_certificate_path()
    path.write_text(path.read_text()[:300] if text == "half" else text)
    again = lan_tls.load_or_make()[1]
    assert again != first and lan_tls.load_or_make()[1] == again


async def test_the_hub_starts_even_if_the_door_cannot_open(hub, monkeypatch, caplog):
    monkeypatch.setattr(lan_tls, "_make", lambda: (_ for _ in ()).throw(OSError("disk full")))
    assert await lan_tls.open_door(hub.server.runner, "127.0.0.1", 28095, hub_mod.port_is_free) is None
    assert "could not open the encrypted" in caplog.text


async def test_a_taken_port_is_not_fought_over(hub, isolated_dirs):
    got = await lan_tls.open_door(hub.server.runner, "127.0.0.1", 28095, lambda h, p: False)
    assert got is not None and got.port not in range(28098, 28101)


# ---- rollout: older apps, and the switch ----------------------------------------------------------------------------
async def test_an_older_app_carries_on_and_is_counted(hub, door, from_the_wifi):
    r = await hub.get("/v1/printers", headers=bearer(hub.ctx.tokens.create("old phone")))
    assert r.status == 200
    use = hub.ctx.lan_use.report()
    assert list(use["plain"]) == ["old phone"] and use["encrypted"] == {}


async def test_an_encrypted_app_is_counted_apart(hub, door, from_the_wifi):
    await fetch(door, "/v1/printers", headers=bearer(hub.ctx.tokens.create("new phone")))
    use = hub.ctx.lan_use.report()
    assert list(use["encrypted"]) == ["new phone"] and use["plain"] == {}


async def test_the_mac_app_on_the_same_computer_is_neither_counted_nor_refused(hub, door):
    lan_signin.LanPolicy().update(require_encryption=True)
    r = await hub.get("/v1/printers", headers=bearer(hub.ctx.tokens.create("desktop")))
    assert r.status == 200 and hub.ctx.lan_use.report()["plain"] == {}


async def test_the_switch_refuses_plain_requests_and_nothing_else(hub, door, apple, from_the_wifi):
    token = hub.ctx.tokens.create("phone")
    assert cli_main(["lan-policy", "--require-encryption", "on"]) == 0
    r = await hub.get("/v1/printers", headers=bearer(token))
    body = await r.json()
    assert r.status == 426 and "Update PrinterPilot" in body["fix"]
    assert (await sign_in(hub, apple, sub="alex")).status == 426
    assert (await hub.get("/v1/lan/identity", params={"nonce": NONCE})).status == 200, "how a new app finds the door"
    assert (await fetch(door, "/v1/printers", headers=bearer(token)))[0] == 200
    assert (await call_route(hub.app, "peer", "GET", "/v1/printers", None, None))[0] == 200
    cli_main(["lan-policy", "--require-encryption", "off"])
    assert (await hub.get("/v1/printers", headers=bearer(token))).status == 200


async def test_the_switch_never_shuts_phones_out_of_a_hub_with_no_encrypted_door(hub, from_the_wifi):
    """Mutation: refuse on the switch alone, and every phone at home is cut off with nowhere to go."""
    lan_signin.LanPolicy().update(require_encryption=True)
    assert hub.ctx.lan_tls is None
    token = hub.ctx.tokens.create("phone")
    assert (await hub.get("/v1/printers", headers=bearer(token))).status == 200
    said = (await (await hub.get("/v1/health", headers=bearer(token))).json())["home_network"]
    assert said["problem"] == lan_signin.NO_DOOR and said["encrypted_port"] is None


async def test_a_hub_whose_door_failed_signs_that_it_has_none(hub):
    """Mutation: leave it unsigned, or sign without the nonce, and a phone could not tell it from a tampered answer."""
    hub.ctx.lan_tls_failed = True
    told = await (await hub.get("/v1/lan/identity", params={"nonce": NONCE})).json()
    assert "tls" in told and told["tls"] is None
    key = Ed25519PublicKey.from_public_bytes(base64.b64decode(told["routing"]))
    key.verify(base64.b64decode(told["tls_sig"]), b"printerpilot.lan.tls.v1" + NONCE.encode() + b"\x00none")


def test_the_two_switches_do_not_disturb_each_other(isolated_dirs, capsys):
    cli_main(["lan-policy", "--require-encryption", "on"])
    cli_main(["lan-policy", "--require-tied-sign-in", "on"])
    capsys.readouterr()
    cli_main(["lan-policy"])
    said = json.loads(capsys.readouterr().out)
    assert said["require_encryption"] is True and said["require_tied_sign_in"] is True


def use_after(days_plain=None, days_encrypted=None, watched=15):
    now = [1_800_000_000.0]
    use = lan_signin.LanUse(clock=lambda: now[0])
    end = now[0] + watched * DAY
    for ago, plain in sorted([(d, p) for d, p in ((days_plain, True), (days_encrypted, False)) if d is not None], reverse=True):
        now[0] = end - ago * DAY
        use.note_request("phone", plain=plain)
    use.update(since=1_800_000_000.0)
    now[0] = end
    return use.report()["plain_unused"]


def test_the_report_says_when_nothing_uses_the_plain_door(isolated_dirs):
    assert use_after(days_encrypted=1) is True


@pytest.mark.parametrize("case", [dict(days_plain=3, days_encrypted=1), dict(), dict(days_encrypted=1, watched=5)])
def test_and_does_not_say_so_early(isolated_dirs, case):
    """Still in use; nothing ever connected at home at all; not watched for long enough."""
    assert use_after(**case) is False


def test_use_is_not_written_on_every_request(isolated_dirs, monkeypatch):
    now, use, writes = [0.0], None, []
    use = lan_signin.LanUse(clock=lambda: now[0])
    monkeypatch.setattr(use, "update", lambda **v: writes.append(v))
    for _ in range(50):
        use.note_request("phone", plain=True)
    assert len(writes) == 1
    now[0] += 3601
    use.note_request("phone", plain=True)
    assert len(writes) == 2


@pytest.mark.parametrize("remote,here", [("127.0.0.1", True), ("::1", True), ("::ffff:127.0.0.1", True),
                                         ("192.0.2.7", False), ("fe80::1%en0", False), (None, False), ("", False)])
def test_what_counts_as_this_computer(remote, here):
    assert lan_tls.on_this_computer(remote) is here


async def test_health_tells_the_owner(hub, door, from_the_wifi):
    token = hub.ctx.tokens.create("old phone")
    await hub.get("/v1/printers", headers=bearer(token))
    said = (await (await hub.get("/v1/health", headers=bearer(token))).json())["home_network"]
    assert said["problem"] is None
    assert said["encrypted_port"] == door.port and list(said["plain"]) == ["old phone"] and said["plain_unused"] is False


@pytest.fixture
async def real_hub(isolated_dirs, monkeypatch):
    """`hub.serve` itself, start to stop. Yields a function that starts it and gives its signed answer."""
    real, stops = hub_mod.build_context, []

    async def quiet(*a, **k):
        return None
    monkeypatch.setattr(hub_mod, "build_context", lambda *a, **k: real(MemoryStore()))
    monkeypatch.setattr(hub_mod.advertise, "start", quiet)
    monkeypatch.setattr(hub_mod, "install_stop_handlers", lambda loop, stop: stops.append(stop))
    port = next(p for p in range(28200, 28300) if hub_mod.port_is_free("127.0.0.1", p))
    running = []

    async def start():
        running.append(asyncio.create_task(hub_mod.serve("127.0.0.1", port)))
        while not stops and not running[0].done():
            await asyncio.sleep(0.05)
        async with aiohttp.ClientSession() as s:
            async with s.get(f"http://127.0.0.1:{port}/v1/lan/identity", params={"nonce": NONCE}) as r:
                return port, await r.json()
    yield start
    if stops:
        stops[0].set()
    for r in running:
        await asyncio.wait_for(r, 30)


async def test_a_real_hub_opens_and_announces_both_doors(real_hub):
    """The plain door still answers, and what it announces is really listening."""
    port, told = await real_hub()
    assert genuine(told) and told["tls"]["port"] != port
    again = (await fetch(lan_tls.LanTLS(**told["tls"]), "/v1/lan/identity", params={"nonce": NONCE}))[1]
    assert again["routing"] == told["routing"]


async def test_a_real_hub_that_cannot_open_the_door_says_so_and_carries_on(real_hub, monkeypatch, caplog):
    """Mutation: do not note the failure in `serve`, or do not log the switch that cannot be honoured."""
    monkeypatch.setattr(lan_tls, "load_or_make", lambda: (_ for _ in ()).throw(OSError("disk full")))
    lan_signin.LanPolicy().update(require_encryption=True)
    _, told = await real_hub()
    assert told["tls"] is None and told["tls_sig"]
    assert lan_signin.NO_DOOR in caplog.text
