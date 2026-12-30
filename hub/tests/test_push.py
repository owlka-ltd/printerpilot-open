"""Sending pushes: the half of notifications that did not exist until now.

THE RULES THESE TESTS PIN (each names the MUTATION that must make it fail):
  * a Live Activity is a DIFFERENT push -- its own push type, its own topic suffix, its own token;
  * a 410 drops the token instead of being retried forever;
  * a failed send is reported as failed and never counted as delivered;
  * a push the customer switched off is not built, let alone sent;
  * no key material and no whole device token ever reaches a message or a log line;
  * the JWT carries a raw r||s signature, not the DER sequence `cryptography` hands back.
No test here touches the network: every one passes its own transport.
"""
from __future__ import annotations

import base64
import json
import logging

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

from printerpilot_hub.push import (_CHATTY_LOGGERS, KEYCHAIN_ACCOUNT, ApnsKey, PushError, PushSender,
                                   quieten_http_loggers)


def p8_pem() -> str:
    """A throwaway P-256 key in the shape Apple's .p8 file carries. Generated here, never stored anywhere."""
    k = ec.generate_private_key(ec.SECP256R1())
    return k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                           serialization.NoEncryption()).decode()


class FakeKeychain:
    def __init__(self, row=None):
        self.row = row
        self.gets = 0

    def get(self, account):
        self.gets += 1
        return self.row if account == KEYCHAIN_ACCOUNT else None


class FakeState:
    def __init__(self, tokens=("aaaaaaaaaaaaaaaaaaaadevicetoken1",), allowed=True):
        self._devs = [{"device_token": t, "bundle_id": "com.owlkaltd.printerpilot"} for t in tokens]
        self.allowed = allowed
        self.forgotten: list[str] = []

    def devices(self):
        return list(self._devs)

    def push_allowed(self, event):
        return self.allowed

    def forget_device(self, token):
        before = len(self._devs)
        self._devs = [d for d in self._devs if d["device_token"] != token]
        if len(self._devs) != before:
            self.forgotten.append(token)
            return True
        return False


class FakeTransport:
    """Records every call and answers from a queue of (status, body)."""

    def __init__(self, *answers):
        self.answers = list(answers) or [(200, "")]
        self.calls: list[dict] = []

    async def post(self, url, *, headers, body):
        self.calls.append({"url": url, "headers": headers, "payload": json.loads(body)})
        return self.answers[min(len(self.calls) - 1, len(self.answers) - 1)]


def sender(state=None, *, row="ok", transport=None, **kw) -> tuple[PushSender, FakeTransport]:
    t = transport or FakeTransport()
    key_row = {"key_id": "ABC123DEFG", "team_id": "YOURTEAMID", "key_p8": p8_pem()} if row == "ok" else row
    s = PushSender(state or FakeState(), credentials=FakeKeychain(key_row), transport=t,
                   bundle_id="com.owlkaltd.printerpilot", clock=lambda: 1_791_000_000.0, **kw)
    return s, t


# ---------------------------------------------------------------- the Live Activity, which is a different push
async def test_a_live_activity_is_a_different_push_type_topic_and_token():
    """THE ONE MOST LIKELY TO BE GOT WRONG, and it fails silently when it is: the tile just never updates.

    MUTATION: send a Live Activity with `apns-push-type: alert`, or drop the `.push-type.liveactivity` topic
    suffix, or post it to the device token. Each makes one of these three assertions fail, and each is a real
    mistake someone will make, because an ordinary alert works fine with none of them."""
    s, t = sender()
    out = await s.send_live_activity(activity_token="ACTIVITYTOKEN0001",
                                     content_state={"percent": 60, "eta": "21:40"}, stale_after_s=120)
    assert out.ok and out.status == 200
    call = t.calls[0]
    assert call["headers"]["apns-push-type"] == "liveactivity", "an alert push type leaves the tile frozen"
    assert call["headers"]["apns-topic"] == "com.owlkaltd.printerpilot.push-type.liveactivity"
    assert call["url"].endswith("/3/device/ACTIVITYTOKEN0001"), "the ACTIVITY token, never the device token"
    aps = call["payload"]["aps"]
    assert aps["event"] == "update" and aps["content-state"] == {"percent": 60, "eta": "21:40"}
    assert aps["stale-date"] == 1_791_000_000 + 120, "past this iOS dims the tile, which is how a stale ETA looks stale"


async def test_ending_a_live_activity_says_end_and_can_set_when_it_disappears():
    """MUTATION: always send `event: update`. The tile then lingers showing a finished print forever, because
    nothing ever tells iOS the activity is over."""
    s, t = sender()
    out = await s.send_live_activity(activity_token="A1", content_state={"done": True}, ending=True,
                                     dismiss_after_s=600, alert=("Print finished", "Benchy is done"))
    assert out.ok
    aps = t.calls[0]["payload"]["aps"]
    assert aps["event"] == "end"
    assert aps["dismissal-date"] == 1_791_000_000 + 600
    assert aps["alert"] == {"title": "Print finished", "body": "Benchy is done"}
    assert t.calls[0]["headers"]["apns-priority"] == "10", "an ending with an alert is not a background update"


async def test_a_stale_date_is_only_set_when_the_caller_gives_one():
    """MUTATION: default `stale_after_s` to some number. A caller that does not know its own refresh interval
    would then have iOS dimming a perfectly current tile, which trains the customer to distrust it."""
    s, t = sender()
    await s.send_live_activity(activity_token="A1", content_state={"p": 1})
    assert "stale-date" not in t.calls[0]["payload"]["aps"]


# ---------------------------------------------------------------------------------- a dead token, and failures
async def test_a_410_drops_the_phone_instead_of_pushing_to_it_forever():
    """MUTATION: treat 410 like any other failure and leave the token in place. The hub then pushes to a wiped
    phone for as long as it lives, and every send reports a failure nobody can fix."""
    st = FakeState(tokens=("GONE_TOKEN_000000000000000000001",))
    s, t = sender(st, transport=FakeTransport((410, '{"reason":"Unregistered"}')))
    out = await s.send(event="print_finished", title="Done", body="Benchy")
    assert len(out) == 1 and out[0].ok is False and out[0].status == 410
    assert out[0].dropped is True
    assert st.forgotten == ["GONE_TOKEN_000000000000000000001"], "the token is gone from the hub too"
    assert st.devices() == []


async def test_a_failed_send_is_reported_as_failed_and_never_as_delivered():
    """MUTATION: return `ok=True` on any non-200, or swallow the exception branch and return an empty list."""
    s, _ = sender(transport=FakeTransport((400, '{"reason":"BadDeviceToken"}')))
    out = await s.send(event="print_failed", title="Stopped", body="see the photo")
    assert out[0].ok is False and out[0].status == 400 and out[0].detail == "BadDeviceToken"

    class Exploding:
        async def post(self, url, *, headers, body):
            raise OSError("network down")

    s2, _ = sender(transport=Exploding())
    out2 = await s2.send(event="print_failed", title="Stopped", body="see the photo")
    assert out2[0].ok is False and "could not reach Apple" in out2[0].detail
    assert out2[0].status is None, "there was no answer, so there is no status to claim"


async def test_a_push_the_customer_switched_off_is_not_even_built():
    """MUTATION: ask `push_allowed` after building the payload, or not at all. The second sends a push the
    customer turned off; the first is merely wasteful, but it is the shape that leads to the second."""
    st = FakeState(allowed=False)
    s, t = sender(st)
    assert await s.send(event="print_finished", title="Done", body="x") == []
    assert t.calls == [], "nothing was sent"


async def test_an_empty_result_is_not_the_same_as_a_delivery():
    """No devices means nobody to send to, and `missing_reason` says which of the two reasons it is. MUTATION:
    make `missing_reason` return None when there are no devices -- the caller then reports success for a push
    that reached nothing at all."""
    s, _ = sender(FakeState(tokens=()))
    assert await s.send(event="print_finished", title="Done", body="x") == []
    assert "No phone has registered" in (s.missing_reason() or "")


# ----------------------------------------------------------------------------------- secrets, and the JWT shape
async def test_no_key_means_a_plain_sentence_and_no_crash():
    """A hub with no notification key set up must run exactly as before. MUTATION: raise from `key()` when the
    Keychain has nothing -- the hub then refuses to do anything rather than simply not pushing."""
    s, _ = sender(row=None)
    assert s.key() is None
    assert "not set up" in (s.missing_reason() or "")
    with pytest.raises(PushError) as e:
        await s.send_live_activity(activity_token="A1", content_state={})
    assert "not set up" in e.value.reason


def test_a_half_filled_key_names_the_missing_fields_and_never_their_values():
    """MUTATION: put the row itself in the message. The key's PEM then lands in an error the customer can see
    and that a log can keep -- the exact thing docs/POLICY-LICENCES.md and the keychain rule exist to prevent."""
    secret = p8_pem()
    with pytest.raises(PushError) as e:
        ApnsKey.from_store(FakeKeychain({"key_p8": secret}))
    assert "key_id" in e.value.reason and "team_id" in e.value.reason
    assert secret not in e.value.reason and "PRIVATE KEY" not in e.value.reason


def test_a_key_that_is_not_a_key_says_so_without_quoting_it():
    """MUTATION: let the underlying exception propagate. Its text can contain the data it failed to parse."""
    with pytest.raises(PushError) as e:
        ApnsKey.from_store(FakeKeychain({"key_id": "A", "team_id": "B",
                                         "key_p8": "-----BEGIN PRIVATE KEY-----\nnot-a-key\n"})).provider_token()
    assert "not a readable private key" in e.value.reason
    assert "not-a-key" not in e.value.reason


def test_the_jwt_signature_is_the_raw_r_s_pair_not_the_der_sequence():
    """MUTATION: hand APNs the DER signature `sign()` returns. Apple then answers a flat 403 with no explanation
    at all, which is unlosable time to debug -- so the shape is pinned here instead.

    64 bytes, and it verifies against the public key when re-assembled as DER."""
    from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
    from cryptography.hazmat.primitives.hashes import SHA256

    pem = p8_pem()
    k = ApnsKey.from_store(FakeKeychain({"key_id": "KID", "team_id": "TEAM", "key_p8": pem}))
    tok = k.provider_token(now=1_791_000_000.0)
    header, claims, sig = tok.split(".")

    raw = base64.urlsafe_b64decode(sig + "=" * (-len(sig) % 4))
    assert len(raw) == 64, "ES256 is r||s, 32 bytes each"
    priv = serialization.load_pem_private_key(pem.encode(), password=None)
    der = encode_dss_signature(int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big"))
    priv.public_key().verify(der, f"{header}.{claims}".encode(), ec.ECDSA(SHA256()))  # raises if wrong

    assert json.loads(base64.urlsafe_b64decode(header + "==")) == {"alg": "ES256", "kid": "KID"}
    assert json.loads(base64.urlsafe_b64decode(claims + "==")) == {"iss": "TEAM", "iat": 1_791_000_000}


def test_the_provider_token_is_cached_and_then_refreshed_before_apple_rejects_it():
    """Apple rejects a token over an hour old. MUTATION: drop the cache and every push re-signs (wasteful but
    harmless); drop the expiry and the hub keeps using a token past the hour, so pushes start failing 403 for a
    reason nothing in the logs explains."""
    k = ApnsKey.from_store(FakeKeychain({"key_id": "K", "team_id": "T", "key_p8": p8_pem()}))
    a = k.provider_token(now=1000.0)
    assert k.provider_token(now=1000.0 + 60) == a, "cached within its life"
    assert k.provider_token(now=1000.0 + 46 * 60) != a, "re-signed before the hour Apple allows"


async def test_a_device_token_is_never_written_down_in_full(caplog):
    """THIS TEST USED TO PIN NOTHING, and a reviewer proved it by swapping `short_token` for `token` in the
    `log.warning` call and watching all sixteen tests still pass. It only ever checked the property, never any
    output. It now captures the log.

    MUTATION: log `s.token` instead of `s.short_token` -- the whole token lands in the log line."""
    st = FakeState(tokens=("FULLDEVICETOKEN_abcdef0123456789",))
    s, _ = sender(st, transport=FakeTransport((400, '{"reason":"BadDeviceToken"}')))
    with caplog.at_level(logging.DEBUG):
        out = await s.send(event="print_failed", title="t", body="b")
    assert out[0].ok is False
    assert out[0].short_token == "…456789"
    assert "FULLDEVICETOKEN" not in caplog.text, "the whole token reached a log line"
    assert "…456789" in caplog.text, "and the short form is there, so the line is still useful"


async def test_the_live_activity_failure_line_does_not_carry_the_whole_token(caplog):
    """The other logging path, which the old test did not look at either. A Live Activity token identifies the
    print as well as the phone. MUTATION: log the activity token in full."""
    s, _ = sender(transport=FakeTransport((403, '{"reason":"TopicDisallowed"}')))
    with caplog.at_level(logging.DEBUG):
        await s.send_live_activity(activity_token="ACTIVITY_TOKEN_abcdef0123456789", content_state={"p": 1})
    assert "ACTIVITY_TOKEN" not in caplog.text
    assert "TopicDisallowed" in caplog.text, "the REASON is what a human needs, and it is there"


def test_a_sent_results_repr_does_not_carry_the_whole_token():
    """A second review NIT, and it is the same leak one step further out: `Sent` was a plain dataclass, so
    `repr(sent)` printed the whole token -- visible in pytest's own output, which is where it would first have
    shown up. A future caller doing `log.info("%s", sent)` would have leaked it.

    MUTATION: drop `repr=False` from the `token` field."""
    from printerpilot_hub.push import Sent
    s = Sent(token="WHOLE_DEVICE_TOKEN_abcdef012345", ok=False, status=400, detail="BadDeviceToken")
    assert "WHOLE_DEVICE_TOKEN" not in repr(s), "the token is in the repr"
    assert "BadDeviceToken" in repr(s), "the useful part is still there"
    assert s.token == "WHOLE_DEVICE_TOKEN_abcdef012345", "and the field itself still works"


def test_the_http2_library_is_silenced_because_it_logs_the_url():
    """THE BLOCK A REVIEWER FOUND, and it would have defeated every assertion above.

    `httpx` logs each request at INFO as `HTTP Request: POST https://api.push.apple.com/3/device/<WHOLE TOKEN>`,
    and `__main__.py` calls `logging.basicConfig(level=INFO)`, so every real push would have written the token --
    through a library this module never logs through itself. I had asserted in a commit message that no whole
    token reaches a log line. It would have.

    MUTATION: remove the `quieten_http_loggers()` call (or the `httpx` entry from `_CHATTY_LOGGERS`) and the
    logger is left at whatever `basicConfig` set, which is INFO."""
    for name in _CHATTY_LOGGERS:
        logging.getLogger(name).setLevel(logging.NOTSET)
    logging.getLogger("httpx").setLevel(logging.INFO)          # what basicConfig(level=INFO) leaves behind

    quieten_http_loggers()

    for name in _CHATTY_LOGGERS:
        lg = logging.getLogger(name)
        assert lg.level == logging.WARNING, f"{name} would still log request URLs"
        assert not lg.isEnabledFor(logging.INFO), f"{name} is still enabled for INFO"


async def test_adding_the_key_afterwards_works_without_restarting_the_hub():
    """A REAL BUG A REVIEWER RAN, in the one flow that matters most: first-time setup. The first version set its
    looked-already flag BEFORE the lookup and never reset it, so a hub that started with no key said "not set up"
    forever and adding the key did nothing until the hub was restarted, with nothing saying so.

    MUTATION: cache the miss (set the flag before the read). The second assertion then still says "not set up"."""
    kc = FakeKeychain(None)
    s = PushSender(FakeState(), credentials=kc, transport=FakeTransport(), clock=lambda: 1_791_000_000.0)
    assert s.key() is None and "not set up" in (s.missing_reason() or "")

    kc.row = {"key_id": "K", "team_id": "T", "key_p8": p8_pem()}        # the customer adds it
    assert s.key() is not None, "adding the key must not need a hub restart"
    assert s.missing_reason() is None

    gets = kc.gets
    assert s.key() is not None and kc.gets == gets, "and once it is there it is read once, not every push"


def test_a_half_filled_key_keeps_naming_the_missing_fields_on_every_call():
    """Same bug, the nastier half: it named the missing fields the FIRST time and fell back to the generic
    sentence afterwards, so the one useful message appeared once and then vanished.

    MUTATION: cache the miss. The second `missing_reason()` loses the field names."""
    s = PushSender(FakeState(), credentials=FakeKeychain({"key_p8": p8_pem()}),
                   transport=FakeTransport(), clock=lambda: 1_791_000_000.0)
    for _ in range(3):
        r = s.missing_reason() or ""
        assert "key_id" in r and "team_id" in r, "every call must name what is missing"


async def test_a_caller_cannot_replace_the_alert_with_its_own_data_key():
    """MUTATION: spread `data` LAST. A caller passing data={"aps": ...} then silently replaces the alert, and the
    push arrives carrying nothing to show."""
    s, t = sender()
    await s.send(event="print_finished", title="Real title", body="Real body",
                 data={"aps": {"alert": "hijacked"}, "event": "wrong", "printer_id": "u1"})
    p = t.calls[0]["payload"]
    assert p["aps"]["alert"] == {"title": "Real title", "body": "Real body"}
    assert p["event"] == "print_finished"
    assert p["printer_id"] == "u1", "ordinary keys still get through"


async def test_the_collapse_id_is_cut_to_64_BYTES_not_64_characters():
    """MUTATION: slice the string instead of its UTF-8. A filename with an emoji or an accent is longer in bytes
    than in characters, so a 64-character cut still produces an over-long header -- which Apple ignores silently,
    so the collapsing stops working and nothing says why."""
    s, t = sender()
    await s.send(event="print_finished", title="t", body="b", collapse_id="é" * 60)
    h = t.calls[0]["headers"]["apns-collapse-id"]
    assert len(h.encode()) <= 64, "Apple's cap is bytes"


def test_a_real_hub_state_drops_a_token_the_way_the_sender_needs(tmp_path):
    """The sender's 410 path calls `forget_device` on the REAL state, and no test exercised the two together --
    `FakeState` carries its own copy. MUTATION: return True unconditionally from `HubState.forget_device`; the
    sender would then report a phone as dropped that is still registered and still being pushed to."""
    from printerpilot_hub.state import HubState
    st = HubState(tmp_path / "hub_state.json")
    st.register_device("TOKEN_A_000000000000000000000001", "com.owlkaltd.printerpilot")
    st.register_device("TOKEN_B_000000000000000000000002", "com.owlkaltd.printerpilot")

    assert st.forget_device("TOKEN_A_000000000000000000000001") is True
    assert [d["device_token"] for d in st.devices()] == ["TOKEN_B_000000000000000000000002"]
    assert st.forget_device("TOKEN_A_000000000000000000000001") is False, "gone already is not a second removal"
    assert st.forget_device("NEVER_REGISTERED") is False


# ---------------------------------------------------------------------------------------- the ordinary alert
async def test_an_alert_goes_to_every_registered_phone_with_the_plain_topic():
    """MUTATION: send only to the first device. A household with two phones then has one that never hears."""
    st = FakeState(tokens=("TOKEN_PHONE_A_0000000000000000001", "TOKEN_PHONE_B_0000000000000000002"))
    s, t = sender(st, transport=FakeTransport((200, ""), (200, "")))
    out = await s.send(event="print_finished", title="Print finished", body="Benchy on the U1",
                       data={"printer_id": "u1"}, collapse_id="print-00019A")
    assert [o.ok for o in out] == [True, True] and len(t.calls) == 2
    h = t.calls[0]["headers"]
    assert h["apns-push-type"] == "alert" and h["apns-topic"] == "com.owlkaltd.printerpilot"
    assert h["apns-collapse-id"] == "print-00019A", "updates about one print replace each other"
    p = t.calls[0]["payload"]
    assert p["aps"]["alert"] == {"title": "Print finished", "body": "Benchy on the U1"}
    assert p["event"] == "print_finished" and p["printer_id"] == "u1"


async def test_a_collapse_id_longer_than_apple_allows_is_cut_not_hoped_about():
    """MUTATION: pass it through. Apple's cap is 64 bytes and it ignores a longer header silently, so the
    collapsing just stops working and nothing says why."""
    s, t = sender()
    await s.send(event="print_finished", title="t", body="b", collapse_id="x" * 200)
    assert len(t.calls[0]["headers"]["apns-collapse-id"]) == 64


async def test_sandbox_and_production_are_different_hosts_and_chosen_explicitly():
    """MUTATION: default to one host and ignore the flag. A TestFlight build then pushes to production APNs with
    a sandbox token, which fails as BadDeviceToken and looks like a broken token rather than a wrong host."""
    s, t = sender()
    await s.send(event="print_finished", title="t", body="b")
    assert "api.push.apple.com" in t.calls[0]["url"]

    s2, t2 = sender(sandbox=True)
    await s2.send(event="print_finished", title="t", body="b")
    assert "api.sandbox.push.apple.com" in t2.calls[0]["url"]


# ------------------------------------------------------------- a stale registration beside a live one
OLD = "OLD_DEFUNCT_TOKEN_000000000000000000"
NEW = "LIVE_CURRENT_TOKEN_00000000000000000"


def two_phones():
    st = FakeState(tokens=(NEW,))
    st._devs.insert(0, {"device_token": OLD, "bundle_id": "com.example.printerpilot"})
    return st


async def test_a_device_on_a_defunct_bundle_id_is_not_pushed_to_and_is_retired():
    """MUTATION: iterate `state.devices()` instead of `live_devices()`. The old phone is then posted to on every
    send (125 logged BadDeviceToken failures) and stays registered for ever."""
    st = two_phones()
    s, t = sender(st)
    out = await s.send(event="print_complete", title="Done", body="x")
    assert [c["url"].rsplit("/", 1)[1] for c in t.calls] == [NEW]
    assert len(out) == 1 and out[0].ok
    assert st.forgotten == [OLD] and [d["device_token"] for d in st.devices()] == [NEW]


async def test_a_stale_token_failing_does_not_suppress_delivery_to_a_live_one():
    """MUTATION: stop after the first failed device. Same-bundle stale token first, live one second."""
    st = FakeState(tokens=(OLD, NEW))
    s, t = sender(st, transport=FakeTransport((400, '{"reason":"BadDeviceToken"}'), (200, "")))
    out = await s.send(event="print_complete", title="Done", body="x")
    assert [o.ok for o in out] == [False, True] and len(t.calls) == 2
