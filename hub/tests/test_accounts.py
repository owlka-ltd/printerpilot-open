"""Accounts: the hub checks a Sign in with Apple / Google identity token itself, and the account that signs in
first owns the hub. Every test names the mutation that must turn it red (each was applied on a scratch copy)."""
import base64
import hashlib
import json
import threading
import time

import pytest
from aiohttp.test_utils import TestClient, TestServer
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from printerpilot_hub import advertise, identity, paths
from printerpilot_hub.__main__ import main as cli_main
from printerpilot_hub.audit import AuditLog
from printerpilot_hub.auth import TokenStore
from printerpilot_hub.camera import CameraHub
from printerpilot_hub.credentials import MemoryStore
from printerpilot_hub.executor import Executor
from printerpilot_hub.identity import APPLE_AUDIENCE, Identity, IdentityError, IdentityVerifier
from printerpilot_hub.manager import Manager
from printerpilot_hub.ownership import Claim, OwnerStore
from printerpilot_hub.pair_limit import FailureLimiter
from printerpilot_hub.recorder import RecordingStore
from printerpilot_hub.server import RELAY_PEER, Context, build_app

from fakes import ManagedFake
from platform_marks import assert_private, no_file_modes

NOW = 1_800_000_000.0
APPLE = "https://appleid.apple.com"


@pytest.fixture(autouse=True)
def waiting_to_be_set_up(isolated_dirs):
    """These tests are about WHO may own a hub that is open for setup. When it is open is test_lan_ownership.py."""
    OwnerStore().open_for_setup("test")


def b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


class Signer:
    """A stand-in for Apple: a real RSA key, a JWKS that lists it, and tokens signed with it."""

    def __init__(self, kid="k1"):
        self.kid = kid
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    def jwk(self):
        n = self.key.public_key().public_numbers()
        return {"kty": "RSA", "kid": self.kid, "alg": "RS256", "use": "sig",
                "n": b64(n.n.to_bytes(256, "big")), "e": b64(n.e.to_bytes(3, "big"))}

    def token(self, sub="001.abc", iss=APPLE, aud=APPLE_AUDIENCE, exp=NOW + 600, alg="RS256", **extra):
        head = b64(json.dumps({"alg": alg, "kid": self.kid}).encode())
        claims = {"iss": iss, "aud": aud, "sub": sub, "exp": exp, **extra}
        body = b64(json.dumps({k: v for k, v in claims.items() if v is not None}).encode())
        sig = self.key.sign(f"{head}.{body}".encode(), padding.PKCS1v15(), hashes.SHA256())
        return f"{head}.{body}.{b64(sig)}"


class Net:
    """The provider's key endpoint, counting how often it is asked and able to go offline."""

    def __init__(self, *signers):
        self.signers, self.calls, self.down = list(signers), 0, False

    async def __call__(self, url):
        self.calls += 1
        if self.down:
            raise OSError("offline")
        return {"keys": [s.jwk() for s in self.signers]}


@pytest.fixture(scope="module")
def apple():
    return Signer("k1")


def verifier(*signers, now=NOW):
    net = Net(*signers)
    clock = type("C", (), {"t": now, "__call__": lambda self: self.t})()
    return IdentityVerifier(fetch=net, clock=clock), net, clock


# ---- the identity token ---------------------------------------------------------------------------------
async def test_a_good_apple_token_is_accepted(apple):
    """Mutation: make verify() raise unconditionally, or read the wrong claim for the account id."""
    v, _, _ = verifier(apple)
    who = await v.verify("apple", apple.token(sub="001.abc"))
    assert (who.provider, who.sub, who.account) == ("apple", "001.abc", "apple:001.abc")


async def test_a_token_from_the_wrong_issuer_is_refused(apple):
    """Mutation: delete the `iss not in p.issuers` check in identity.verify. The token is signed by a key that IS
    in the JWKS and has the right audience, so ONLY the issuer check can refuse it."""
    v, _, _ = verifier(apple)
    with pytest.raises(IdentityError) as e:
        await v.verify("apple", apple.token(iss="https://evil.example"))
    assert "did not come from Apple" in e.value.reason and e.value.status == 401


async def test_an_apple_token_cannot_pass_as_google(apple, monkeypatch):
    """Mutation: let verify() use the issuer list of any provider, or ignore which provider the phone named."""
    v, _, _ = verifier(apple)
    monkeypatch.setenv("PRINTERPILOT_GOOGLE_CLIENT_ID", "g-client")
    with pytest.raises(IdentityError):
        await v.verify("google", apple.token(aud="g-client"))         # right audience, Apple's issuer


async def test_a_token_issued_to_another_app_is_refused(apple):
    """Mutation: delete the audience check (aud == this app). Apple signs tokens for every app on earth."""
    v, _, _ = verifier(apple)
    for aud in ("com.someone.else", ["com.someone.else"], None):
        with pytest.raises(IdentityError) as e:
            await v.verify("apple", apple.token(aud=aud))
        assert "different app" in e.value.reason
    assert (await v.verify("apple", apple.token(aud=["x", APPLE_AUDIENCE]))).sub     # a list containing us is fine


async def test_an_expired_token_is_refused_but_a_few_seconds_late_is_not(apple):
    """Mutation: drop the exp check, or drop the 60s leeway (clock skew between the Mac and Apple)."""
    v, _, _ = verifier(apple)
    with pytest.raises(IdentityError) as e:
        await v.verify("apple", apple.token(exp=NOW - 120))
    assert "run out" in e.value.reason
    await v.verify("apple", apple.token(exp=NOW - 30))
    for bad in (None, "soon"):
        with pytest.raises(IdentityError):
            await v.verify("apple", apple.token(exp=bad))


async def test_a_forged_signature_is_refused(apple):
    """Mutation: skip key.verify(). The forger holds a DIFFERENT key but claims Apple's key id."""
    v, _, _ = verifier(apple)
    forger = Signer("k1")
    with pytest.raises(IdentityError):
        await v.verify("apple", forger.token())
    h, b, s = apple.token().split(".")
    with pytest.raises(IdentityError):
        await v.verify("apple", f"{h}.{b_tamper(b)}.{s}")             # a real signature over a different body


def b_tamper(body):
    claims = json.loads(base64.urlsafe_b64decode(body + "=="))
    claims["sub"] = "someone-else"
    return b64(json.dumps(claims).encode())


@pytest.mark.parametrize("alg", ["none", "HS256", "RS512", None])
async def test_only_rs256_is_accepted(apple, alg):
    """Mutation: stop checking header alg. `none` and HMAC-with-the-public-key are the classic ways to forge."""
    v, _, _ = verifier(apple)
    head = b64(json.dumps({"alg": alg, "kid": "k1"}).encode())
    _, body, sig = apple.token().split(".")
    with pytest.raises(IdentityError):
        await v.verify("apple", f"{head}.{body}.{sig}")
    with pytest.raises(IdentityError):
        await v.verify("apple", f"{head}.{body}.")


@pytest.mark.parametrize("junk", ["", "a.b", "a.b.c.d", "not a token", "....", "e30.e30.e30"])
async def test_rubbish_is_a_refusal_not_a_crash(apple, junk):
    """Mutation: let a decode error escape verify() (it would be a 500 on a public route)."""
    v, _, _ = verifier(apple)
    with pytest.raises(IdentityError):
        await v.verify("apple", junk)


async def test_a_token_with_no_subject_is_refused(apple):
    """Mutation: accept an empty or missing `sub` (every such token would be the same 'account')."""
    v, _, _ = verifier(apple)
    for sub in (None, ""):
        with pytest.raises(IdentityError):
            await v.verify("apple", apple.token(sub=sub))


async def test_google_is_refused_until_the_hub_knows_the_apps_google_client_id(apple, monkeypatch):
    """Mutation: let an empty audience match (accept Google tokens with no client id configured)."""
    g = Signer("g1")
    v, _, _ = verifier(g)
    monkeypatch.delenv("PRINTERPILOT_GOOGLE_CLIENT_ID", raising=False)
    with pytest.raises(IdentityError) as e:
        await v.verify("google", g.token(iss="https://accounts.google.com", aud=""))
    assert "not set up" in e.value.reason and e.value.status == 400
    monkeypatch.setenv("PRINTERPILOT_GOOGLE_CLIENT_ID", "g-client")
    for iss in ("https://accounts.google.com", "accounts.google.com"):
        assert (await v.verify("google", g.token(iss=iss, aud="g-client", sub="117"))).account == "google:117"


async def test_an_unknown_provider_is_refused(apple):
    """Mutation: default an unknown provider to Apple."""
    v, _, _ = verifier(apple)
    with pytest.raises(IdentityError) as e:
        await v.verify("facebook", apple.token())
    assert e.value.status == 400


# ---- the provider's keys ---------------------------------------------------------------------------------
async def test_keys_are_cached_and_a_rotated_key_is_fetched_once(apple):
    """Mutation: refetch the keys on every call (hammers Apple), or never refetch on an unknown key id (a key
    rotation would lock every customer out until the hub restarts)."""
    new = Signer("k2")
    v, net, clock = verifier(apple)
    await v.verify("apple", apple.token())
    await v.verify("apple", apple.token())
    assert net.calls == 1
    net.signers = [apple, new]
    with pytest.raises(IdentityError):                      # unknown key id, but fetched under a minute ago
        await v.verify("apple", new.token())
    assert net.calls == 1, "junk must not make the hub refetch more than once a minute"
    clock.t += 61
    assert (await v.verify("apple", new.token(exp=clock.t + 600))).sub
    assert net.calls == 2


async def test_offline_means_try_again_not_you_are_wrong(apple):
    """Mutation: turn the 503 into a 401 (blames the customer), or fail when the cached keys would do."""
    v, net, clock = verifier(apple)
    net.down = True
    with pytest.raises(IdentityError) as e:
        await v.verify("apple", apple.token())
    assert e.value.status == 503 and "online" in e.value.fix
    net.down = False
    clock.t += identity.JWKS_REFETCH_MIN_S + 1              # the hub does not retry sooner than this
    await v.verify("apple", apple.token(exp=clock.t + 600))
    net.down = True
    clock.t += identity.JWKS_TTL_S + 1                      # cache is stale AND the network is down: stale keys win
    assert (await v.verify("apple", apple.token(exp=clock.t + 600))).sub


async def test_an_unreachable_provider_is_tried_once_a_minute_not_on_every_request(apple):
    """Mutation: do not record the attempt time when a fetch FAILS (every request then waits out the provider's
    8-second timeout, exactly when the Mac is already struggling), or drop the minimum gap."""
    v, net, clock = verifier(apple)
    net.down = True
    for _ in range(5):
        with pytest.raises(IdentityError) as e:
            await v.verify("apple", apple.token())
        assert e.value.status == 503
    assert net.calls == 1
    clock.t += identity.JWKS_REFETCH_MIN_S + 1
    with pytest.raises(IdentityError):
        await v.verify("apple", apple.token())
    assert net.calls == 2


async def test_an_unknown_key_while_the_provider_is_unreachable_is_try_again_not_you_are_wrong(apple):
    """Mutation: drop the `p.name in self._failed` clause. A rotated key plus an unreachable provider would then
    answer 401 'not recognised' and count against the customer."""
    new = Signer("k2")
    v, net, clock = verifier(apple)
    await v.verify("apple", apple.token())
    net.down = True
    clock.t += identity.JWKS_REFETCH_MIN_S + 1
    with pytest.raises(IdentityError) as e:
        await v.verify("apple", new.token(exp=clock.t + 600))
    assert e.value.status == 503


# ---- owning the hub --------------------------------------------------------------------------------------
@pytest.fixture
async def hub(isolated_dirs, apple):
    store = RecordingStore(min_free_bytes=1)
    mgr = Manager(MemoryStore(), store=store, driver_factory=lambda fam: ManagedFake)
    v, net, clock = verifier(apple)
    ctx = Context(manager=mgr, executor=Executor(mgr.get_driver, AuditLog()), cameras=CameraHub(mgr.driver_for_camera),
                  store=store, tokens=TokenStore(), started=time.time(), identity=v)
    client = TestClient(TestServer(build_app(ctx)))
    await client.start_server()
    client.ctx, client.net = ctx, net
    yield client
    await ctx.cameras.close()
    await client.close()
    store.close()


async def sign_in(c, signer, **kw):
    return await c.post("/v1/pair", json={"provider": "apple", "identity_token": signer.token(**kw)})


def bearer(t):
    return {"Authorization": f"Bearer {t}"}


async def test_the_first_account_to_ask_owns_the_hub_and_gets_in(hub, apple):
    """Mutation: don't record the owner in claim(), or mint no token, or report claimed=False."""
    r = await sign_in(hub, apple, sub="alex")
    assert r.status == 200
    body = await r.json()
    assert body["claimed"] is True and body["token"].startswith("pp_")
    assert (await hub.get("/v1/printers", headers=bearer(body["token"]))).status == 200
    assert OwnerStore().owner()["identities"] == [{"provider": "apple", "sub": "alex"}]


async def test_a_second_account_cannot_claim_a_claimed_hub(hub, apple):
    """Mutation: make claim() return CLAIMED/YOURS for a different identity, or drop the TAKEN branch in the
    route. Also checks nothing leaks: no token is minted for the refused account and the owner is unchanged."""
    await sign_in(hub, apple, sub="alex")
    before = hub.ctx.tokens.count()
    r = await sign_in(hub, apple, sub="a-neighbour")
    assert r.status == 403
    body = await r.json()
    assert "different account" in body["reason"] and "token" not in body
    assert hub.ctx.tokens.count() == before
    assert OwnerStore().owner()["identities"] == [{"provider": "apple", "sub": "alex"}]


async def test_the_owner_can_sign_in_again_from_a_new_phone(hub, apple):
    """Mutation: refuse the owner the second time (a reinstalled app would be locked out of its own hub)."""
    first = await (await sign_in(hub, apple, sub="alex")).json()
    again = await sign_in(hub, apple, sub="alex")
    assert again.status == 200
    body = await again.json()
    assert body["claimed"] is False and body["token"] != first["token"]
    assert (await hub.get("/v1/printers", headers=bearer(body["token"]))).status == 200


def test_two_phones_asking_at_the_same_instant_cannot_both_win(isolated_dirs):
    """Mutation: take the file lock out of OwnerStore.claim (read, decide, write without it)."""
    wins, barrier = [], threading.Barrier(8)

    def go(i):
        barrier.wait()
        wins.append(OwnerStore().claim(identity.Identity("apple", f"p{i}")))

    ts = [threading.Thread(target=go, args=(i,)) for i in range(8)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert wins.count(Claim.CLAIMED) == 1 and wins.count(Claim.TAKEN) == 7


async def test_a_token_from_the_wrong_issuer_never_claims_the_hub(hub, apple):
    """Mutation: record the owner before verifying (or verify after claim). A refused sign-in must leave the hub
    free for the real owner."""
    r = await sign_in(hub, apple, sub="alex", iss="https://evil.example")
    assert r.status == 401
    assert OwnerStore().owner() is None and hub.ctx.tokens.count() == 0


async def test_an_existing_long_lived_token_still_authenticates(isolated_dirs, apple):
    """Mutation: make TokenStore.verify require an `account`, or change auth._hash, or have claiming or reset
    rewrite the legacy rows. The file is written by hand in the format the real tokens.json has."""
    legacy = "pp_" + "A" * 43
    paths.tokens_path().parent.mkdir(parents=True, exist_ok=True)
    paths.tokens_path().write_text(json.dumps({"tokens": [
        {"label": "app", "sha256": hashlib.sha256(legacy.encode()).hexdigest(), "created_at": "2026-10-01T00:00:00Z"}]}))
    store = RecordingStore(min_free_bytes=1)
    mgr = Manager(MemoryStore(), store=store, driver_factory=lambda fam: ManagedFake)
    v, _, _ = verifier(apple)
    ctx = Context(manager=mgr, executor=Executor(mgr.get_driver, AuditLog()), cameras=CameraHub(mgr.driver_for_camera),
                  store=store, tokens=TokenStore(), started=time.time(), identity=v)
    c = TestClient(TestServer(build_app(ctx)))
    await c.start_server()
    try:
        assert (await c.get("/v1/printers", headers=bearer(legacy))).status == 200      # unclaimed hub
        assert (await sign_in(c, apple, sub="alex")).status == 200
        assert (await c.get("/v1/printers", headers=bearer(legacy))).status == 200      # claimed hub
        assert cli_main(["reset-owner"]) == 0
        assert (await c.get("/v1/printers", headers=bearer(legacy))).status == 200      # reset hub
    finally:
        await ctx.cameras.close()
        await c.close()
        store.close()


async def test_pair_is_the_only_route_open_without_a_token(hub):
    """Mutation: add another path to PUBLIC_PATHS, or turn off auth_mw."""
    assert (await hub.get("/v1/printers")).status == 401
    assert (await hub.get("/v1/health")).status == 401
    assert (await hub.post("/v1/pair", json={})).status == 400          # reachable, and says why


@pytest.mark.parametrize("body", [None, [], {}, {"provider": "apple"}, {"identity_token": 5}, {"provider": 5, "identity_token": "x"}])
async def test_a_bad_request_is_a_plain_refusal(hub, body):
    """Mutation: let a malformed body raise (a 500 on a public route)."""
    r = await hub.post("/v1/pair", json=body) if body is not None else await hub.post("/v1/pair", data=b"{not json")
    assert r.status == 400
    assert (await r.json())["fix"]


async def test_guessing_is_stopped(hub, apple):
    """Mutation: don't record failures (or never check blocked()). Five bad tokens from one caller, then even a
    good one waits."""
    hub.ctx.pair_limiter = FailureLimiter(per_caller=5)
    for _ in range(5):
        assert (await hub.post("/v1/pair", json={"provider": "apple", "identity_token": "junk"})).status == 401
    assert (await sign_in(hub, apple, sub="alex")).status == 429


async def test_the_mac_being_offline_is_not_counted_against_the_phone(hub, apple):
    """Mutation: record_failure for a 503 as well (customers would lock themselves out during an outage)."""
    hub.net.down = True
    clock = type("C", (), {"t": NOW, "__call__": lambda self: self.t})()
    hub.ctx.identity = IdentityVerifier(fetch=hub.net, clock=clock)
    hub.ctx.pair_limiter = FailureLimiter(per_caller=2)
    for _ in range(4):
        assert (await sign_in(hub, apple)).status == 503
    hub.net.down = False
    clock.t += identity.JWKS_REFETCH_MIN_S + 1
    assert (await sign_in(hub, apple)).status == 200


async def test_a_phone_that_arrived_through_the_relay_is_not_offered_pairing(isolated_dirs, apple):
    """Mutation: remove the RELAY_PEER guard in pair_exchange."""
    store = RecordingStore(min_free_bytes=1)
    mgr = Manager(MemoryStore(), store=store, driver_factory=lambda fam: ManagedFake)
    v, _, _ = verifier(apple)
    ctx = Context(manager=mgr, executor=Executor(mgr.get_driver, AuditLog()), cameras=CameraHub(mgr.driver_for_camera),
                  store=store, tokens=TokenStore(), started=time.time(), identity=v)
    app = build_app(ctx)

    @__import__("aiohttp").web.middleware
    async def as_relay(request, handler):
        request[RELAY_PEER] = True
        return await handler(request)
    app.middlewares.insert(0, as_relay)
    c = TestClient(TestServer(app))
    await c.start_server()
    try:
        assert (await sign_in(c, apple)).status == 404
        assert OwnerStore().owner() is None
    finally:
        await ctx.cameras.close()
        await c.close()
        store.close()


# ---- the record on disk, and resetting -------------------------------------------------------------------
async def test_the_owner_record_holds_no_secret_and_is_private(hub, apple):
    """Mutation: write the token or the identity token into owner.json, or drop the chmod."""
    body = await (await sign_in(hub, apple, sub="alex")).json()
    raw = paths.owner_path().read_text()
    assert body["token"] not in raw and "eyJ" not in raw
    assert_private(paths.owner_path())
    rec = json.loads(raw)["owner"]
    assert set(rec) == {"account_id", "identities", "claimed_at"}      # room for an account id later, no migration


async def test_reset_frees_the_hub_signs_out_account_phones_and_keeps_hand_made_tokens(hub, apple, capsys):
    """Mutation: reset() without deleting the file, revoke_accounts() removing every token (or none)."""
    hand = hub.ctx.tokens.create("app")
    mine = await (await sign_in(hub, apple, sub="alex")).json()
    assert cli_main(["reset-owner"]) == 0
    assert OwnerStore().owner() is None
    assert (await hub.get("/v1/printers", headers=bearer(mine["token"]))).status == 401
    assert (await hub.get("/v1/printers", headers=bearer(hand))).status == 200
    other = await sign_in(hub, apple, sub="new-owner")
    assert other.status == 200 and (await other.json())["claimed"] is True
    assert cli_main(["reset-owner"]) == 0
    assert "unclaimed again" in capsys.readouterr().out


def test_a_hub_that_was_never_claimed_says_nothing(isolated_dirs, caplog):
    """Mutation: log on a missing file (the normal first-run state would cry wolf on every request)."""
    with caplog.at_level("DEBUG", logger="printerpilot.ownership"):
        assert OwnerStore().owner() is None
    assert caplog.text == ""


@no_file_modes
def test_the_owner_file_is_private_from_its_first_byte(isolated_dirs, monkeypatch):
    """Mutation: write with the default mode and chmod afterwards (the file is briefly world-readable). A loose
    umask and a leftover temp file make that visible: the file must still be 0600, and the temp file must not
    carry the leftover's mode."""
    import os, stat
    paths.owner_path().parent.mkdir(parents=True, exist_ok=True)
    leftover = paths.owner_path().with_suffix(".tmp")
    leftover.write_text("old"); os.chmod(leftover, 0o666)
    seen = []
    real = os.replace
    monkeypatch.setattr(os, "replace", lambda a, b: (seen.append(stat.S_IMODE(os.stat(a).st_mode)), real(a, b))[1])
    old = os.umask(0)
    try:
        assert OwnerStore().claim(identity.Identity("apple", "alex")) is Claim.CLAIMED
    finally:
        os.umask(old)
    assert seen == [0o600, 0o600], "the temp file was already private when it was moved into place"


async def test_apple_owner_then_google_is_refused_a_known_limitation_not_a_bug(hub, apple, monkeypatch):
    """DELIBERATE LIMITATION, pinned so it stays known. The hub binds to `provider:sub`, so the same person signing
    in with Google after setting the hub up with Apple is a different account and is refused. The fix is to teach
    the hub to ask Owlka's account service which person an identity belongs to (OwnerStore already has `account_id`
    and an identities list for it); it is NOT to loosen claim() into accepting any known identity. When that lands
    this test should change to expect 200, and the ownership checks above must stay.
    Mutation: make claim() treat a different provider as the same owner."""
    g = Signer("g1")
    monkeypatch.setenv("PRINTERPILOT_GOOGLE_CLIENT_ID", "g-client")
    hub.net.signers.append(g)
    await sign_in(hub, apple, sub="alex")
    r = await hub.post("/v1/pair", json={"provider": "google", "identity_token":
                                         g.token(iss="https://accounts.google.com", aud="g-client", sub="alex")})
    assert r.status == 403 and "different account" in (await r.json())["reason"]


# ---- finding the hub -------------------------------------------------------------------------------------
def test_the_announcement_carries_what_the_phone_needs():
    """Mutation: rename the host/port keys or drop `.local` (the app reads exactly these), or announce the
    Bonjour label instead of the Mac's name when one is given."""
    rec = advertise.txt_record("My-Mac", 8095, ["192.168.50.21"], "My Mac")
    assert rec == {"v": "1", "host": "My-Mac.local", "port": "8095", "name": "My Mac", "ip": "192.168.50.21"}
    assert advertise.txt_record("x", 1, [])["name"] == "x" and "ip" not in advertise.txt_record("x", 1, [])
    assert advertise.SERVICE_TYPE == "_printerpilot._tcp.local."


async def test_bonjour_trouble_never_stops_the_hub(monkeypatch):
    """Mutation: let advertise.start raise instead of returning None."""
    monkeypatch.setattr(advertise, "local_ipv4s", lambda: [])
    assert await advertise.start(8095) is None
    monkeypatch.setattr(advertise, "local_ipv4s", lambda: (_ for _ in ()).throw(RuntimeError("boom")))
    assert await advertise.start(8095) is None


async def test_a_spread_out_guesser_is_stopped_too(hub, apple):
    """Mutation: stop appending to the overall list in FailureLimiter.record_failure (per-caller counts alone
    would let a guesser rotate callers). Thirty failures from thirty callers lock everyone for the window."""
    lim = FailureLimiter(per_caller=5, overall=30, clock=lambda: 0.0)
    for i in range(30):
        assert not lim.blocked(f"10.0.0.{i}")
        lim.record_failure(f"10.0.0.{i}")
    assert lim.blocked("10.9.9.9")
    later = FailureLimiter(per_caller=5, overall=30, window_s=300.0, clock=iter([0.0] * 30 + [301.0, 301.0]).__next__)
    for i in range(30):
        later.record_failure("x")
    assert not later.blocked("y"), "the window ends and the hub opens again"


# ---- the marker the phone reads ---------------------------------------------------------------------------
OLD_HUB_MARKER = "Not signed in."


async def test_every_pair_refusal_avoids_the_phrase_the_phone_uses_to_spot_an_old_hub(hub, apple, monkeypatch):
    """The phone (AccountClaim.interpret) treats a 401 whose reason is exactly "Not signed in." as an OLD hub that
    knows nothing about accounts ("update your hub"). A hub that does know about accounts must therefore never
    refuse /v1/pair with that reason, or a customer whose Apple token merely expired is told to update software.
    Mutation: change any IdentityError reason, or the 401 for a bad token, to "Not signed in." (or reuse auth_mw's
    reply for a /v1/pair refusal)."""
    g = Signer("g1")
    hub.net.signers.append(g)
    hub.ctx.pair_limiter = FailureLimiter(per_caller=1000, overall=1000)
    await sign_in(hub, apple, sub="alex")                                     # so a second account gets a 403
    bodies = [
        ("raw", b"{not json"), ("empty", {}),
        ("junk", {"provider": "apple", "identity_token": "junk"}),
        ("alg", {"provider": "apple", "identity_token": apple.token(alg="none")}),
        ("issuer", {"provider": "apple", "identity_token": apple.token(iss="https://evil.example")}),
        ("audience", {"provider": "apple", "identity_token": apple.token(aud="com.someone.else")}),
        ("expired", {"provider": "apple", "identity_token": apple.token(exp=NOW - 999)}),
        ("nosub", {"provider": "apple", "identity_token": apple.token(sub=None)}),
        ("taken", {"provider": "apple", "identity_token": apple.token(sub="a-neighbour")}),
        ("provider", {"provider": "facebook", "identity_token": apple.token()}),
        ("google-off", {"provider": "google", "identity_token": g.token(iss="https://accounts.google.com", aud="x")}),
    ]
    seen = {}
    for name, body in bodies:
        r = await (hub.post("/v1/pair", data=body) if isinstance(body, bytes) else hub.post("/v1/pair", json=body))
        seen[name] = (r.status, (await r.json())["reason"])
    hub.net.down = True
    hub.ctx.identity = IdentityVerifier(fetch=hub.net, clock=lambda: NOW)
    r = await sign_in(hub, apple)
    seen["offline"] = (r.status, (await r.json())["reason"])
    hub.ctx.pair_limiter = FailureLimiter(overall=0)
    r = await sign_in(hub, apple)
    seen["limited"] = (r.status, (await r.json())["reason"])
    assert len(seen) == len(bodies) + 2 and all(status >= 400 for status, _ in seen.values()), seen
    assert {s for s, _ in seen.values()} >= {400, 401, 403, 429, 503}, "the sweep reached every kind of refusal"
    offenders = {k: v for k, v in seen.items() if v[1] == OLD_HUB_MARKER}
    assert not offenders, offenders


async def test_a_hub_without_a_token_still_says_the_phrase_the_phone_reads(hub):
    """The other half of the contract: auth_mw's reply IS the marker, so an old hub is recognisable. Mutation:
    reword auth_mw's reason (the phone would stop recognising old hubs and blame the customer's sign-in)."""
    r = await hub.get("/v1/printers")
    assert r.status == 401 and (await r.json())["reason"] == OLD_HUB_MARKER


# ---- "Forget this Mac": the owner hands the hub back ------------------------------------------------------
async def release(c, token):
    return await c.post("/v1/release", headers=bearer(token))


async def test_the_owner_can_release_the_hub_and_someone_else_can_then_claim_it(hub, apple):
    """Mutation: do not delete owner.json on release, do not sign the account's phones out, or skip the
    claim-again check (a released hub must really be free)."""
    mine = (await (await sign_in(hub, apple, sub="alex")).json())["token"]
    r = await release(hub, mine)
    assert r.status == 200 and (await r.json()) == {"released": True}
    assert OwnerStore().owner() is None
    assert (await hub.get("/v1/printers", headers=bearer(mine))).status == 401, "the owner's phone is signed out"
    again = await sign_in(hub, apple, sub="flatmate")
    assert again.status == 200 and (await again.json())["claimed"] is True


async def test_a_token_with_no_account_cannot_release(hub, apple):
    """A hand-made `pair-app` token belongs to nobody. Mutation: drop the `not account` refusal (any token holder
    could free the owner's hub)."""
    hand = hub.ctx.tokens.create("app")
    await sign_in(hub, apple, sub="alex")
    r = await release(hub, hand)
    assert r.status == 403 and "hand-made token" in (await r.json())["reason"]
    assert OwnerStore().owner()["identities"] == [{"provider": "apple", "sub": "alex"}]


async def test_an_account_that_is_not_the_owner_cannot_release(hub, apple):
    """The hub was handed on (owner file now names someone else) but the old owner's token still exists.
    Mutation: let release() ignore WHICH account owns the hub and only check that the token has an account."""
    old = (await (await sign_in(hub, apple, sub="alex")).json())["token"]
    paths.owner_path().write_text(json.dumps({"owner": {"account_id": None, "claimed_at": "x",
                                                        "identities": [{"provider": "apple", "sub": "someone-else"}]}}))
    r = await release(hub, old)
    assert r.status == 403 and "Only the account that owns" in (await r.json())["reason"]
    assert OwnerStore().owner()["identities"] == [{"provider": "apple", "sub": "someone-else"}]
    assert (await hub.get("/v1/printers", headers=bearer(old))).status == 200, "a refused release signs nobody out"


async def test_an_account_token_on_an_unclaimed_hub_cannot_release(hub, apple):
    """A stale account token (the owner file was lost) must not 'release' a hub nobody owns, and must not sign
    the hub's other account phones out. Mutation: treat an unowned hub as releasable."""
    tok = (await (await sign_in(hub, apple, sub="alex")).json())["token"]
    paths.owner_path().unlink()
    OwnerStore().backup_path.unlink()
    r = await release(hub, tok)
    assert r.status == 403
    assert hub.ctx.tokens.count() == 1


async def test_no_token_is_refused_before_the_route_runs(hub):
    """Mutation: add /v1/release to PUBLIC_PATHS."""
    r = await hub.post("/v1/release")
    assert r.status == 401 and (await r.json())["reason"] == OLD_HUB_MARKER
    r = await hub.post("/v1/release", headers=bearer("pp_" + "z" * 43))
    assert r.status == 401


async def test_release_through_the_relay_is_refused(isolated_dirs, apple):
    """Nothing that arrives through the relay carries an account. Mutation: remove the RELAY_PEER guard in
    release_hub (the relay marks the request authenticated, so without it an empty token would be 'owner')."""
    store = RecordingStore(min_free_bytes=1)
    mgr = Manager(MemoryStore(), store=store, driver_factory=lambda fam: ManagedFake)
    v, _, _ = verifier(apple)
    ctx = Context(manager=mgr, executor=Executor(mgr.get_driver, AuditLog()), cameras=CameraHub(mgr.driver_for_camera),
                  store=store, tokens=TokenStore(), started=time.time(), identity=v)
    ctx.owner.claim(identity.Identity("apple", "alex"))
    app = build_app(ctx)

    @__import__("aiohttp").web.middleware
    async def as_relay(request, handler):
        request[RELAY_PEER] = True
        return await handler(request)
    app.middlewares.insert(0, as_relay)
    c = TestClient(TestServer(app))
    await c.start_server()
    owners_token = ctx.tokens.create("phone", account="apple:alex")      # even WITH a real owner token in the header
    try:
        r = await c.post("/v1/release", headers=bearer(owners_token))
        assert r.status == 403
        assert OwnerStore().owner() is not None
    finally:
        await ctx.cameras.close()
        await c.close()
        store.close()


async def test_releasing_never_signs_out_a_hand_made_token(hub, apple):
    """The user's phone is connected by a `pair-app` token today. Mutation: revoke_accounts() drops tokens without an
    account, or release calls something that clears all tokens."""
    hand = hub.ctx.tokens.create("app")
    mine = (await (await sign_in(hub, apple, sub="alex")).json())["token"]
    other = (await (await sign_in(hub, apple, sub="alex")).json())["token"]      # a second phone, same account
    assert (await release(hub, mine)).status == 200
    assert (await hub.get("/v1/printers", headers=bearer(hand))).status == 200
    for t in (mine, other):
        assert (await hub.get("/v1/printers", headers=bearer(t))).status == 401, "every phone on the account is out"


async def test_a_second_release_is_refused_because_the_first_signed_the_phone_out(hub, apple):
    """Mutation: leave the account's tokens valid after release."""
    mine = (await (await sign_in(hub, apple, sub="alex")).json())["token"]
    assert (await release(hub, mine)).status == 200
    assert (await release(hub, mine)).status == 401


def test_release_and_claim_cannot_both_win_the_same_hub(isolated_dirs):
    """Mutation: take the lock out of OwnerStore.release. Whatever the interleaving, the end state is one owner or
    none, never a record belonging to someone who was refused."""
    store = OwnerStore()
    store.claim(identity.Identity("apple", "alex"))
    out, barrier = [], threading.Barrier(2)

    def rel():
        barrier.wait(); out.append(("release", store.release(identity.Identity("apple", "alex"))))

    def clm():
        barrier.wait(); out.append(("claim", OwnerStore().claim(identity.Identity("apple", "other"))))

    ts = [threading.Thread(target=rel), threading.Thread(target=clm)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    got = dict(out)
    assert got["release"] is True
    owner = OwnerStore().owner()
    assert got["claim"] in (Claim.TAKEN, Claim.CLAIMED)
    assert (owner is None) == (got["claim"] is Claim.TAKEN)
    if owner:
        assert owner["identities"] == [{"provider": "apple", "sub": "other"}]


def test_many_simultaneous_releases_free_the_hub_exactly_once(isolated_dirs):
    """Mutation: take the lock out of OwnerStore.release. Unlocked, several callers all see the owner and all
    report success; locked, exactly one does."""
    store = OwnerStore()
    store.claim(identity.Identity("apple", "alex"))
    results, barrier = [], threading.Barrier(12)

    def go():
        barrier.wait(); results.append(OwnerStore().release(identity.Identity("apple", "alex")))

    ts = [threading.Thread(target=go) for _ in range(12)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert results.count(True) == 1 and results.count(False) == 11


def test_release_by_a_non_owner_changes_nothing(isolated_dirs):
    """Mutation: make release() succeed for any identity, or unlink before checking."""
    store = OwnerStore()
    store.claim(identity.Identity("apple", "alex"))
    before = paths.owner_path().read_text()
    assert store.release(identity.Identity("apple", "other")) is False
    assert store.release(identity.Identity("google", "alex")) is False, "same sub, different provider is a different account"
    assert paths.owner_path().read_text() == before
    assert OwnerStore(paths.owner_path().with_name("nothing.json")).release(identity.Identity("apple", "alex")) is False


async def test_a_release_refusal_never_uses_the_old_hub_phrase(hub, apple):
    """The phone reads 'Not signed in.' as an old hub. Mutation: reuse it in release_hub."""
    hand = hub.ctx.tokens.create("app")
    r = await release(hub, hand)
    assert r.status == 403 and (await r.json())["reason"] != OLD_HUB_MARKER
