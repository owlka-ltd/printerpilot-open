"""Sending pushes to the phone. The half of notifications that did not exist.

WHY THIS FILE WAS MISSING AND WHY THAT MATTERED. Device registration has worked for a long time: a token arrives,
`state.register_device` stores it, and the relay work proved the registration reaches the hub over both the home
network and the relay. Then nothing happened. There was no APNs sender anywhere in the hub, `state.devices()` had no
production caller at all, and `state.py`'s own docstring said sending was out of scope. So the chain was: token
arrives, registered, stored, **nothing sends anything**, phone gets nothing. **None of those work with the app closed
unless something sends a push**, which is this.

THREE THINGS THIS HAS TO GET RIGHT, in order of how badly they bite.

1. **A LIVE ACTIVITY IS A DIFFERENT PUSH, not the same push with a different payload.** It needs
   `apns-push-type: liveactivity`, a topic with `.push-type.liveactivity` appended, the per-activity token the app
   hands over (NOT the device token), and a `content-state` under an `event` of `update` or `end`. Get any of those
   wrong and the tile silently never updates, which looks exactly like the hub being broken.
2. **A dead token must be dropped.** APNs answers 410 for a token that is gone. Retrying it forever is how a hub
   ends up spending its life pushing to a phone that was wiped a year ago.
3. **A send that fails must say so.** Never mark a push delivered that was not. A
   message is never lost end to end, and "where it was lost" is not an excuse.

THE KEY IS A SECRET AND LIVES IN THE KEYCHAIN. `KeychainStore` under account `apns`, holding `key_id`, `team_id`
and `key_p8` (the private key's PEM text). It is never written to a config file, never logged, and never put in an
error message -- `missing_reason` exists precisely so a caller can explain the situation without quoting anything.
With no key the hub says plainly that pushes are not set up and carries on; it never falls back to anything.

TRANSPORT IS INJECTED, AND THE DEFAULT IS HTTP/2. APNs speaks HTTP/2 only, which `aiohttp` cannot do, so the
default transport uses `httpx[http2]` (BSD-3-Clause; `h2` is MIT -- both permissive and both hub-side, per
docs/POLICY-LICENCES.md). Every test here passes its own transport, so the suite needs neither the dependency nor
a network, and nothing in this module imports httpx until a real send is attempted.
"""
from __future__ import annotations

import asyncio
import json
import logging
import socket
import time
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Protocol

# The provider token, hosts, payload and Apple's reason are the SHARED copy (hub/appserver/apns.py):
# Another app's sender uses the same code. This module keeps PrinterPilot's own parts: the Keychain row, the device
# list, the HTTP/2 transport, Live Activities and the plain-English errors.
from appserver import apns

log = logging.getLogger("printerpilot.push")

PROD_HOST = apns.PROD_HOST
SANDBOX_HOST = apns.SANDBOX_HOST

#: Apple rejects a token older than an hour. Re-signing is cheap, so refresh well inside that.
TOKEN_LIFETIME_S = apns.TOKEN_LIFETIME_S

#: The Keychain account the APNs key is filed under (service is `credentials.SERVICE`).
KEYCHAIN_ACCOUNT = "apns"

#: The most a push waits for its picture (wave 3, feature c). After this the TEXT goes without one: a camera that
#: hangs must never hold back "your print failed". The recorder's frames are on disk, so the usual case takes
#: milliseconds; this bounds the fallback camera snapshot and the model render.
PICTURE_BUDGET_S = 8.0


class PushError(Exception):
    """A send that did not happen. `reason` is safe to show a customer; it never carries key material."""

    def __init__(self, reason: str, fix: str = "", *, status: int | None = None):
        super().__init__(reason)
        self.reason, self.fix, self.status = reason, fix, status


#: httpx's two "never got a connection" errors, by name: nothing here imports httpx until a send is attempted.
_NEVER_CONNECTED = ("ConnectError", "ConnectTimeout")


def _transport_failure(e: Exception) -> str:
    """Why a send got no answer. "could not reach Apple" ONLY when no connection was made (name lookup included):
    `watch_apple` takes that one down by connecting, which says nothing about a send that broke any other way."""
    # A plain OSError is the socket layer's "no route / network down"; its subclasses (reset, broken pipe, a timeout) are not.
    never = (type(e) is OSError or isinstance(e, (socket.gaierror, ConnectionRefusedError))
             or type(e).__name__ in _NEVER_CONNECTED)
    return f"{'could not reach Apple' if never else 'sending to Apple failed'}: {type(e).__name__}"


class Transport(Protocol):
    """One HTTP/2 POST to APNs. Returns (status, body). Injected so tests never touch the network.

    A transport MAY also offer `request(method, url, *, headers, body) -> (status, body, response_headers)`, which
    the broadcast channel API needs (Apple returns a new channel's id in a response header). One without it simply
    cannot create a channel, and the hub stays on per-card tokens, exactly as before."""

    async def post(self, url: str, *, headers: dict[str, str], body: bytes) -> tuple[int, str]: ...


# BROADCAST CHANNELS FOR THE LOCK-SCREEN CARD (iOS 18+).
#
# WHY. Until now the hub could only update a card through that card's own push token, and the token only reached the hub if
# iOS woke the app in the background after a push-to-start AND the app then reached the hub. Measured on The user's phone:
# the last time a hub-started card ever reported its token was two seconds after the start, on the home Wi-Fi.
# The starts at 15:12, 22:57, 06:43 and 18:18 that followed never reported at all, so the hub was blind to each of those
# cards until the user opened the app. A card started with `input-push-channel` listens on a CHANNEL the hub owns instead:
# the hub can update and end it the moment the start is accepted, and nothing depends on the app running.
#
# Hosts and paths are Apple's ("Sending channel management requests to APNs", "Sending broadcast push notification
# requests to APNs"). Channel management lives on its own host and port. The app's App ID must have Broadcast
# switched on in the developer portal; until it is, creating a channel fails and the hub keeps using tokens.
CHANNEL_MANAGE_HOSTS = {"production": "api-manage-broadcast.push.apple.com:2196",
                        "sandbox": "api-manage-broadcast.sandbox.push.apple.com:2195"}
BROADCAST_HOSTS = {"production": "api-broadcast.push.apple.com",
                   "sandbox": "api-broadcast.sandbox.push.apple.com"}
#: How long Apple keeps the latest message on a channel for a phone that is offline. Apple's ceiling for a
#: "most recent message stored" channel is eight hours, which is also the longest a card can live.
BROADCAST_EXPIRY_S = 8 * 3600


def short_id(value: str) -> str:
    """The last 6 characters, for a log line. Tokens and channel ids are never written down in full."""
    return f"…{value[-6:]}" if len(value) > 6 else "…"


@dataclass
class ApnsKey:
    """The provider key, read from the Keychain. The PEM text never leaves this object."""

    key_id: str
    team_id: str
    _pem: str = field(repr=False)

    @classmethod
    def from_store(cls, store: Any) -> "ApnsKey | None":
        """None when there is no key, which is an ordinary state and not an error. Deliberately returns None
        rather than raising, so a hub with no key set up starts and runs exactly as before."""
        row = store.get(KEYCHAIN_ACCOUNT)
        if not row:
            return None
        kid, team, pem = row.get("key_id"), row.get("team_id"), row.get("key_p8")
        if not (kid and team and pem):
            # Say WHICH fields, never their values. A half-filled key is a setup mistake worth naming.
            missing = [n for n, v in (("key_id", kid), ("team_id", team), ("key_p8", pem)) if not v]
            raise PushError(f"The notification key in the Keychain is missing: {', '.join(missing)}.",
                            "Add the key again with all three fields.")
        return cls(key_id=str(kid), team_id=str(team), _pem=str(pem))

    def __post_init__(self) -> None:
        self._cached: tuple[str, float] | None = None

    def provider_token(self, *, now: float | None = None) -> str:
        """A signed ES256 JWT, cached until it is close to expiry. `cryptography` is already a dependency, so this
        needs no JWT library -- which also keeps the signing in a library we already trust with the relay keys."""
        t = time.time() if now is None else now
        if self._cached and t < self._cached[1]:
            return self._cached[0]
        try:
            token = apns.sign_provider_token(self.key_id, self.team_id, self._pem, now=t)
        except apns.ApnsKeyError as e:  # the message never quotes the key
            if "EC P-256" in str(e):
                raise PushError("The notification key is not the kind Apple issues (it must be an EC P-256 key).",
                                "Use the .p8 from Apple's Keys page.") from e
            raise PushError("The notification key in the Keychain is not a readable private key.",
                            "Download the .p8 from Apple again and store it.") from e
        self._cached = (token, t + TOKEN_LIFETIME_S)
        return token


@dataclass
class Sent:
    """What happened to one push. `ok` false is never silently discarded by a caller: see `PushSender.send`."""

    # repr=False because a plain dataclass repr would print the WHOLE token, and a future caller doing
    # `log.info("%s", sent)` would leak it -- found by review in pytest's own output, which is where it would
    # first have shown up. `short_token` is the form anything human-readable should use.
    token: str = field(repr=False)
    ok: bool
    status: int | None = None
    detail: str = ""
    dropped: bool = False

    @property
    def short_token(self) -> str:
        """The last 6 characters, for a log line. A whole device token is not a secret the way a key is, but it
        identifies a phone and there is no reason to write it down in full."""
        return f"…{self.token[-6:]}" if len(self.token) > 6 else "…"


class PushSender:
    """Sends to every registered device, or to one Live Activity token.

    `state` supplies `devices()`, `push_allowed(event)` and (when present) `forget_device(token)`. The sender asks
    `push_allowed` BEFORE building anything, so a kind of push the customer switched off costs nothing.
    """

    def __init__(self, state: Any, *, credentials: Any = None, transport: Transport | None = None,
                 bundle_id: str = "com.owlkaltd.printerpilot", sandbox: bool = False,
                 clock: Callable[[], float] | None = None):
        self.state = state
        self._creds = credentials
        self._transport = transport
        self.bundle_id = bundle_id
        self.sandbox = sandbox
        self._clock = clock or time.time
        self._key: ApnsKey | None = None
        self._looked = False
        #: The picture hook (`_picture`). None: every push is text only, as before wave 3.
        self.decorate: Callable[[str, dict[str, Any]], Awaitable[dict[str, Any] | None]] | None = None

    # ---- setup -------------------------------------------------------------------------------------------
    @property
    def host(self) -> str:
        return SANDBOX_HOST if self.sandbox else PROD_HOST

    def key(self) -> ApnsKey | None:
        """The key, read from the Keychain and cached ONLY once it is actually there.

        CACHING A MISS WAS A REAL BUG, and it broke the one flow that matters most: first-time setup. The first
        version set `_looked` before the lookup and never reset it, so a hub that started with no key said
        "notifications are not set up" forever -- adding the key did nothing until the hub was restarted, and
        nothing said so. Worse, a half-filled key named the missing fields on the first call and then fell back to
        the generic sentence on every call after, because the flag had been set before `from_store` raised.

        A Keychain read is cheap, so a MISS is simply not cached: only a successful read is."""
        if self._key is None and self._creds is not None:
            self._key = ApnsKey.from_store(self._creds)
            self._looked = True
        return self._key

    def _key_ok(self) -> bool:
        try:
            return self.key() is not None
        except PushError:
            return False

    def missing_reason(self) -> str | None:
        """Why pushes cannot be sent, in one plain sentence, or None if they can. **Quotes nothing secret.**"""
        try:
            if self.key() is None:
                return ("Notifications are not set up on this Mac yet, so nothing can be sent to your phone. "
                        "PrinterPilot needs Apple's notification key before it can push anything.")
        except PushError as e:
            return e.reason
        if not self.live_devices():
            return "No phone has registered for notifications yet, so there is nowhere to send one."
        return None

    # ---- sending -----------------------------------------------------------------------------------------
    def live_devices(self) -> list[dict[str, Any]]:
        """The registered devices a push to THIS app can possibly reach.

        **A REGISTRATION FOR ANOTHER BUNDLE ID CAN ONLY EVER FAIL.** Every push carries `apns-topic` = this app's
        bundle id, and Apple answers `BadDeviceToken` (a 400, NOT the 410 that retires a token) for a token that
        belongs to a different app. After the company migration the hub still held the old
        `com.example.printerpilot` phone: it failed every send, 125 logged times, and the log called each finish
        "NOT delivered" while the real phone was being told. Such a record is forgotten here
        -- once, with a line saying so -- rather than retried for ever. A record with NO bundle id is kept: the
        hub cannot say it is wrong."""
        keep: list[dict[str, Any]] = []
        for d in self.state.devices():
            b = d.get("bundle_id")
            if b and b != self.bundle_id:
                forget = getattr(self.state, "forget_device", None)
                if callable(forget) and forget(d["device_token"]):
                    log.warning("forgot a phone registered for %s, which is not this app (%s); pushes to it "
                                "can only fail", b, self.bundle_id)
                continue
            keep.append(d)
        return keep

    def host_for(self, device: dict[str, Any] | None) -> str:
        """The APNs host THIS device's token belongs to.

        **A DEVICE TOKEN IS VALID IN EXACTLY ONE APNs ENVIRONMENT, AND APPLE ANSWERS `BadDeviceToken` TO THE
        OTHER.** Which one is decided by how the app was signed, not by anything the hub can see: a Debug build
        (Xcode, `deploy_to_phone.sh`) carries `aps-environment=development` and gets a SANDBOX token; a
        TestFlight or App Store build carries `production`. The hub used to send everything to production, so
        a token from a Debug install failed for ever and the log said only `BadDeviceToken`. The phone now
        states its environment when it registers (`apns_environment`), and this reads it back.

        A record with no such field -- everything registered before this -- is sent to the sender's default
        (production), which is what a TestFlight build needs. There is deliberately NO retry against the other
        host: that would double the latency of every failure and hide which environment is right."""
        env = (device or {}).get("apns_environment")
        if env == "sandbox":
            return SANDBOX_HOST
        if env == "production":
            return PROD_HOST
        return self.host

    async def _post(self, token: str, payload: dict[str, Any], headers: dict[str, str], *,
                    host: str | None = None, forget: str = "forget_device") -> Sent:
        key = self.key()
        if key is None:
            raise PushError(self.missing_reason() or "Notifications are not set up on this Mac yet.")
        if self._transport is None:
            self._transport = _Http2Transport()
        hdrs = {"authorization": f"bearer {key.provider_token(now=self._clock())}",
                "content-type": "application/json", **headers}
        body = json.dumps(payload, separators=(",", ":")).encode()
        try:
            status, text = await self._transport.post(f"https://{host or self.host}/3/device/{token}",
                                                      headers=hdrs, body=body)
        except PushError:
            raise
        except Exception as e:  # noqa: BLE001
            # A send we could not even attempt is a FAILURE, never a success. The caller decides what to say.
            return Sent(token=token, ok=False, detail=_transport_failure(e))
        if status == 200:
            return Sent(token=token, ok=True, status=200)
        if status == 410:
            # The phone is gone. Drop it rather than pushing to it forever.
            dropped = False
            # `forget` NAMES THE REGISTRY THE TOKEN LIVES IN. It used to be `forget_device` unconditionally, so a
            # dead LIVE ACTIVITY token was "forgotten" in the log and kept in the file: the hub then sent to it
            # every ten minutes for ever (14 times between 06:23 and 11:19).
            drop = getattr(self.state, forget, None)
            if callable(drop):
                dropped = bool(drop(token))
            # Apple's own reason (`Unregistered`, `ExpiredToken`) is kept: for a LIVE ACTIVITY token a 410 does not
            # mean the phone is gone, it means that one lock-screen card has ended (iOS ends every card after
            # eight hours), and the log line has to say which.
            why = apns.parse_reason(text)
            return Sent(token=token, ok=False, status=410,
                        detail="this phone is no longer registered with Apple" + (f" ({why})" if why else ""),
                        dropped=dropped)
        reason = apns.parse_reason(text)
        if reason in ("Unregistered", "ExpiredToken"):
            # Apple's own words for "this token is dead", whatever status carried them (it is 410 in practice).
            drop = getattr(self.state, forget, None)
            dropped = bool(drop(token)) if callable(drop) else False
            return Sent(token=token, ok=False, status=status, detail=reason, dropped=dropped)
        return Sent(token=token, ok=False, status=status, detail=reason or f"Apple answered {status}")

    async def _picture(self, event: str, data: dict[str, Any] | None) -> dict[str, Any] | None:
        """ASK THE PICTURE HOOK, AND NEVER LET IT COST THE TEXT (wave 3, feature c).

        ``decorate`` is ``NoticePictures.freeze``, installed by ``PrintNotices`` on this shared sender so the recorder's
        own print-finished buzz gets its picture too. It is given at most ``PICTURE_BUDGET_S``; a hook that is slow,
        raises or returns nothing means the push goes as plain text, exactly as before. Only ``notice_id`` and
        ``picture`` are taken from its answer."""
        hook = self.decorate
        if hook is None:
            return None
        try:
            got = await asyncio.wait_for(hook(event, dict(data or {})), PICTURE_BUDGET_S)
        except asyncio.CancelledError:
            raise
        except Exception as e:                   # noqa: BLE001 - incl. the timeout: the text goes without a picture
            log.warning("no picture for the %s push: %s", event, type(e).__name__)
            return None
        if not isinstance(got, dict) or not got.get("notice_id") or got.get("picture") not in ("camera", "model"):
            return None
        return {"notice_id": str(got["notice_id"]), "picture": got["picture"]}

    async def send(self, *, event: str, title: str, body: str, data: dict[str, Any] | None = None,
                   collapse_id: str | None = None, interruption_level: str | None = None,
                   category: str | None = None, mutable_content: bool | None = None) -> list[Sent]:
        """An ordinary alert, to every registered phone.

        Returns one `Sent` per device, failures included. **Nothing here swallows a failure**: a caller that wants
        to claim a push was delivered has to look at `ok`.

        TWO WAYS THIS DOES NOT RETURN A DELIVERY, and a caller must handle both:

        * **An empty list** means there was nobody to send to -- the customer switched this kind of push off, or
          no phone has registered. Those are different and `missing_reason()` tells them apart: it returns None
          for "switched off" and a sentence for everything else. An empty list is NEVER a delivery.
        * **`PushError` is RAISED** for a setup problem: no Apple key, a half-filled key, an unreadable key, or a
          missing HTTP/2 library. It is raised rather than returned because it is the same for every device and
          per-device results would say it N times. The review flagged that this was undocumented, which would
          have had a caller crash on the first device and lose the rest.

        ``mutable_content``: None (the default) asks the picture hook (``_picture``) and sets ``aps.mutable-content``
        only when a picture was frozen, so the phone's Notification Service Extension fetches it by ``notice_id``.
        False never asks. True sets the key without a picture (a caller that has frozen one itself and put
        ``notice_id`` in ``data``). The key is added HERE, after the shared ``apns.alert_payload`` is built, so
        another app's payload (the same module) is unchanged.
        """
        if not self.state.push_allowed(event):
            return []
        devices = self.live_devices()
        if mutable_content is None:
            mutable_content = False
            # Only when the push can actually go: no Apple key, or no phone, must not cost a camera read.
            if devices and self.decorate is not None and self._key_ok():
                extra = await self._picture(event, data)
                if extra:
                    data = {**(data or {}), **extra}
                    mutable_content = True
        # `data` is spread FIRST so a caller cannot replace `aps` or `event` with its own keys. Spread last, a
        # caller passing data={"aps": ...} silently replaced the alert and the push arrived carrying nothing.
        # "time-sensitive" breaks through a Focus and stays on the lock screen for an hour; "passive" (the ordinary
        # alert's absence of a level) does not. Only a caller that means it asks. NOTE: iOS honours it only for an
        # app signed with `com.apple.developer.usernotifications.time-sensitive`; without that entitlement Apple
        # delivers the push as an ordinary active one, which is why the app's entitlement is part of this feature.
        try:
            payload: dict[str, Any] = apns.alert_payload(title, body, interruption_level=interruption_level, data=data,
                                                         category=category)
        except ValueError as e:
            raise PushError(str(e)) from e
        if mutable_content:
            payload["aps"]["mutable-content"] = 1
        payload["event"] = event
        headers = {"apns-push-type": "alert", "apns-topic": self.bundle_id, "apns-priority": "10"}
        if collapse_id:
            # Several updates about the SAME print replace each other instead of stacking up. Apple's cap is 64
            # BYTES and it ignores a longer header silently, so the collapsing just stops working with nothing
            # saying why. Cut by bytes, not characters: a filename with an emoji or an accent in it is longer in
            # UTF-8 than it looks, which is how a 64-character cut still produces a 70-byte header.
            headers["apns-collapse-id"] = collapse_id.encode()[:64].decode(errors="ignore")
        out = [await self._post(d["device_token"], payload, headers, host=self.host_for(d))
               for d in devices]
        for s in out:
            if not s.ok:
                log.warning("push %s to %s failed: %s%s", event, s.short_token, s.detail,
                            " (token dropped)" if s.dropped else "")
        return out

    async def send_live_activity(self, *, activity_token: str, content_state: dict[str, Any],
                                 ending: bool = False, stale_after_s: int | None = None,
                                 dismiss_after_s: int | None = None,
                                 alert: tuple[str, str] | None = None, urgent: bool = False) -> Sent:
        """Update (or end) ONE Live Activity: the lock-screen and Dynamic Island tile.

        `urgent` sends a routine update at priority 10 instead of 5. See `PrintNotices` `URGENT_TILE_EVERY_S`: a
        priority-5 update is delivered when iOS sees fit, which can be hours, so one in a while goes at 10.

        `activity_token` is the per-activity token the app hands over when it starts the activity. It is NOT the
        device token, and the two are not interchangeable -- using the device token here is the single most likely
        way to end up with a tile that never updates and no error to explain it.

        `stale_after_s` is what makes an un-updated tile LOOK stale instead of looking confident: past that moment
        iOS dims it. For a print ETA that is the difference between an honest tile and a wrong one, so a caller
        that knows its own refresh interval should always set it.
        """
        payload = self._activity_payload(content_state, ending=ending, stale_after_s=stale_after_s,
                                         dismiss_after_s=dismiss_after_s, alert=alert)
        headers = {"apns-push-type": "liveactivity",
                   # The topic for a Live Activity is the bundle id with this suffix. Without the suffix APNs
                   # rejects it as a topic mismatch, which reads like a configuration problem rather than this.
                   "apns-topic": f"{self.bundle_id}.push-type.liveactivity",
                   "apns-priority": "10" if (ending or alert or urgent) else "5"}
        # WHICH APNs ENVIRONMENT. An activity token, like a device token, is valid in exactly one, and Apple answers
        # `BadDeviceToken` from the other. The phone never states it for an activity token, so it is LEARNED: a token
        # with no known environment goes to the default host, and on `BadDeviceToken` -- and only then -- is tried
        # once on the other host; whichever Apple accepts is recorded and used from then on, so the probe costs one
        # extra request per activity, once. Previously, there was no second try: with a Debug (sandbox) build on the
        # phone every tile push failed (20 in a row), so the lock screen changed only when the app was opened --
        # including the push that should have taken a cancelled A1 print off it. `host_for` (device tokens) keeps its
        # no-retry rule because there the phone DOES state its environment.
        lookup = getattr(self.state, "activity_environment", None)
        known = lookup(activity_token) if callable(lookup) else None
        host = self.host_for({"apns_environment": known})
        sent = await self._post(activity_token, payload, headers, host=host, forget="drop_activity")
        if not sent.ok and known is None and sent.status == 400 and sent.detail == "BadDeviceToken":
            other = SANDBOX_HOST if host == PROD_HOST else PROD_HOST
            retry = await self._post(activity_token, payload, headers, host=other, forget="drop_activity")
            if retry.ok:
                learn = getattr(self.state, "set_activity_environment", None)
                if callable(learn):
                    learn(activity_token, "sandbox" if other == SANDBOX_HOST else "production")
                sent = retry
        if not sent.ok and sent.status == 400 and sent.detail == "BadDeviceToken":
            # REJECTED BY BOTH APNs HOSTS (or by the one it was learned to belong to): the activity token is dead, and
            # nothing will ever make it work. It used to be kept and sent to every ten minutes for ever (the 410 path
            # already dropped its token; this one never did).
            if callable(getattr(self.state, "drop_activity", None)) and self.state.drop_activity(activity_token):
                sent = Sent(token=sent.token, ok=False, status=sent.status, detail=sent.detail, dropped=True)
        if not sent.ok and sent.status == 410:
            # Not a lost phone: this card has ended on the phone (most often iOS's eight-hour limit), so nothing can
            # update or end it any more. `PrintNotices._retire_expiring_cards` exists to make this line rare.
            log.warning("live activity %s has ended on the phone, so it can no longer be updated (Apple 410: %s)%s",
                        sent.short_token, sent.detail, "; token dropped" if sent.dropped else "")
        elif not sent.ok:
            log.warning("live activity update to %s failed: %s%s", sent.short_token, sent.detail,
                        " (token dropped)" if sent.dropped else "")
        return sent

    def _activity_payload(self, content_state: dict[str, Any], *, ending: bool, stale_after_s: int | None,
                          dismiss_after_s: int | None, alert: tuple[str, str] | None) -> dict[str, Any]:
        """The `aps` body of an update or end, shared by the per-card and the channel route so they cannot drift."""
        now = int(self._clock())
        cs: dict[str, Any] = {"event": "end" if ending else "update", "content-state": content_state,
                              "timestamp": now}
        if stale_after_s is not None:
            cs["stale-date"] = now + int(stale_after_s)
        if ending and dismiss_after_s is not None:
            cs["dismissal-date"] = now + int(dismiss_after_s)
        payload: dict[str, Any] = {"aps": cs}
        if alert is not None:
            payload["aps"]["alert"] = {"title": alert[0], "body": alert[1]}
        return payload

    async def create_channel(self, environment: str) -> str:
        """Create a broadcast channel for the lock-screen card and return its id. Raises `PushError` with a plain
        reason (Apple's own word kept) when Apple refuses, most likely because Broadcast is not switched on for the
        app in the developer portal. "Most recent message stored", so a phone that was offline gets the latest."""
        key = self.key()
        if key is None:
            raise PushError(self.missing_reason() or "Notifications are not set up on this Mac yet.")
        if self._transport is None:
            self._transport = _Http2Transport()
        request = getattr(self._transport, "request", None)
        if not callable(request):
            raise PushError("This Mac's connection to Apple cannot create a broadcast channel.")
        host = CHANNEL_MANAGE_HOSTS["sandbox" if environment == "sandbox" else "production"]
        try:
            status, text, rhdrs = await request(
                "POST", f"https://{host}/1/apps/{self.bundle_id}/channels",
                headers={"authorization": f"bearer {key.provider_token(now=self._clock())}",
                         "content-type": "application/json"},
                body=json.dumps({"message-storage-policy": 1, "push-type": "LiveActivity"}).encode())
        except PushError:
            raise
        except Exception as e:  # noqa: BLE001
            raise PushError(f"could not reach Apple to create a channel: {type(e).__name__}") from e
        lowered = {str(k).lower(): v for k, v in (rhdrs or {}).items()}
        channel = str(lowered.get("apns-channel-id") or "")
        if status not in (200, 201) or not channel:
            why = apns.parse_reason(text)
            raise PushError(f"Apple refused to create a channel ({status}{': ' + why if why else ''})",
                            "Switch on Broadcast for the app's push notifications in Apple's developer portal.",
                            status=status)
        return channel

    async def delete_channel(self, environment: str, channel_id: str) -> bool:
        """Delete a channel the hub no longer uses (Apple allows 10,000 per app). True if Apple confirmed or the
        channel is already gone; False on any other answer, so the caller tries again later."""
        key = self.key()
        request = getattr(self._transport, "request", None) if self._transport is not None else None
        if key is None or not callable(request):
            return False
        host = CHANNEL_MANAGE_HOSTS["sandbox" if environment == "sandbox" else "production"]
        try:
            status, _text, _h = await request(
                "DELETE", f"https://{host}/1/apps/{self.bundle_id}/channels",
                headers={"authorization": f"bearer {key.provider_token(now=self._clock())}",
                         "apns-channel-id": channel_id}, body=b"")
        except Exception:  # noqa: BLE001 - tried again on the next sweep
            return False
        return status in (200, 204, 404, 410)

    async def broadcast_live_activity(self, *, channel_id: str, environment: str,
                                      content_state: dict[str, Any], ending: bool = False,
                                      stale_after_s: int | None = None, dismiss_after_s: int | None = None,
                                      alert: tuple[str, str] | None = None, urgent: bool = False) -> Sent:
        """Update (or end) EVERY card listening on `channel_id`. Same payload as `send_live_activity`. The `Sent`
        carries the channel id where a token would be, so `short_token` redacts it the same way. A 404/410 means
        the channel is gone (`gone` in `detail`), and the caller starts afresh on a new one."""
        payload = self._activity_payload(content_state, ending=ending, stale_after_s=stale_after_s,
                                         dismiss_after_s=dismiss_after_s, alert=alert)
        key = self.key()
        if key is None:
            raise PushError(self.missing_reason() or "Notifications are not set up on this Mac yet.")
        if self._transport is None:
            self._transport = _Http2Transport()
        now = int(self._clock())
        headers = {"authorization": f"bearer {key.provider_token(now=self._clock())}",
                   "content-type": "application/json",
                   "apns-push-type": "liveactivity",
                   "apns-channel-id": channel_id,
                   "apns-expiration": str(now + BROADCAST_EXPIRY_S),
                   "apns-priority": "10" if (ending or alert or urgent) else "5"}
        host = BROADCAST_HOSTS["sandbox" if environment == "sandbox" else "production"]
        try:
            status, text = await self._transport.post(f"https://{host}/4/broadcasts/apps/{self.bundle_id}",
                                                      headers=headers,
                                                      body=json.dumps(payload, separators=(",", ":")).encode())
        except PushError:
            raise
        except Exception as e:  # noqa: BLE001
            sent = Sent(token=channel_id, ok=False, detail=f"could not reach Apple: {type(e).__name__}")
            log.warning("lock-screen channel %s update failed: %s", sent.short_token, sent.detail)
            return sent
        if status == 200:
            return Sent(token=channel_id, ok=True, status=200)
        why = apns.parse_reason(text)
        gone = status in (404, 410)
        sent = Sent(token=channel_id, ok=False, status=status,
                    detail=("gone: " if gone else "") + (why or f"Apple answered {status}"), dropped=gone)
        log.warning("lock-screen channel %s update failed: %s", sent.short_token, sent.detail)
        return sent

    async def start_live_activity(self, *, start_token: str, apns_environment: str | None,
                                  attributes_type: str, attributes: dict[str, Any],
                                  content_state: dict[str, Any], stale_after_s: int | None,
                                  alert: tuple[str, str], channel_id: str | None = None) -> Sent:
        """START a Live Activity on the phone with the app closed: ActivityKit push-to-start (iOS 17.2+).

        `start_token` is the app's `pushToStartTokenUpdates` token, NOT a per-activity token and NOT the device
        token. `attributes-type` must be the Swift type's name and `attributes` its static half, exactly as the app
        encodes them, or iOS drops the start silently. The `alert` is what lets iOS show the new card at once (Apple
        requires one on a start); it carries no sound. `input-push-token: 1` asks iOS to mint the new card's own
        update token, which the app then posts to `/v1/live-activity-token` exactly as for a card it started itself.

        The environment is the one the phone stated when it posted the token (Debug = sandbox). A 410 drops the start
        token (`drop_start_token`); the phone posts a fresh one when iOS issues it."""
        now = int(self._clock())
        aps: dict[str, Any] = {"event": "start", "timestamp": now, "content-state": content_state,
                               "attributes-type": attributes_type, "attributes": attributes,
                               "alert": {"title": alert[0], "body": alert[1]}}
        if channel_id:
            # The card listens on the hub's channel from birth: no token has to come back through the app.
            aps["input-push-channel"] = channel_id
        else:
            aps["input-push-token"] = 1
        if stale_after_s is not None:
            aps["stale-date"] = now + int(stale_after_s)
        headers = {"apns-push-type": "liveactivity",
                   "apns-topic": f"{self.bundle_id}.push-type.liveactivity",
                   "apns-priority": "10"}
        sent = await self._post(start_token, {"aps": aps}, headers,
                                host=self.host_for({"apns_environment": apns_environment}),
                                forget="drop_start_token")
        if not sent.ok:
            log.warning("live activity START to %s failed: %s%s", sent.short_token, sent.detail,
                        " (start token dropped)" if sent.dropped else "")
        return sent


#: Libraries that log the REQUEST URL at INFO, which for APNs means logging the device token.
#: `__main__.py` calls `logging.basicConfig(level=INFO)`, so without this every real push writes a line like
#: `HTTP Request: POST https://api.push.apple.com/3/device/<THE WHOLE TOKEN> "HTTP/2 200 OK"` -- including the
#: per-activity token for a Live Activity. Found by review, not by me: I had asserted in a commit message that no
#: whole token reaches a log line, and it would have, through a library I never thought about.
_CHATTY_LOGGERS = ("httpx", "httpcore", "h2", "hpack")


def quieten_http_loggers() -> None:
    """Stop the HTTP/2 stack logging request URLs. Module-level and importable so a test can prove it."""
    for name in _CHATTY_LOGGERS:
        logging.getLogger(name).setLevel(logging.WARNING)


#: How often Apple is tried while the last notification could not reach it.
APPLE_RETRY_S = 60.0


async def _apple_reachable() -> bool:
    """A TLS connection to Apple's notification service, opened and closed. It sends nothing, so no phone buzzes."""
    try:
        _, writer = await asyncio.wait_for(asyncio.open_connection(PROD_HOST, 443, ssl=True), 10.0)
    except (OSError, asyncio.TimeoutError):
        return False
    writer.close()
    return True


async def watch_apple(state: Any, *, reachable: Callable[[], Awaitable[bool]] = _apple_reachable,
                      every_s: float = APPLE_RETRY_S) -> None:
    """Take the "could not reach Apple" notice down once Apple can be reached, without waiting for a print to have news.

    Nothing is tried unless such a notice is standing."""
    while True:
        await asyncio.sleep(every_s)
        try:
            if state.has_network_push_trouble() and await reachable():
                state.clear_network_push_trouble()
        except Exception:      # noqa: BLE001 - this must outlive a bad look
            log.exception("could not check whether Apple can be reached")


class _Http2Transport:
    """The real transport. Imported lazily so the tests, and a hub that never pushes, need no HTTP/2 library.

    THE CLIENT IS BUILT HERE, NOT ON FIRST POST, and that is the fix for a real misdiagnosis. `import httpx` can
    succeed while `h2` is absent, and `AsyncClient(http2=True)` then raises ImportError from inside `post()`, where
    the generic handler turned it into "could not reach Apple" -- a missing dependency reported as a network
    problem, which sends whoever reads it to the wrong place entirely. Constructing the client up here means any
    ImportError becomes the PushError that names what is actually wrong.
    """

    def __init__(self) -> None:
        quieten_http_loggers()
        try:
            import httpx
            self._client: Any = httpx.AsyncClient(http2=True, timeout=10.0)
        except ImportError as e:
            raise PushError("This Mac is missing the library PrinterPilot needs to talk to Apple's notification "
                            "service.", "Update PrinterPilot on the Mac.") from e

    async def post(self, url: str, *, headers: dict[str, str], body: bytes) -> tuple[int, str]:
        r = await self._client.post(url, headers=headers, content=body)
        return r.status_code, r.text

    async def request(self, method: str, url: str, *, headers: dict[str, str],
                      body: bytes) -> tuple[int, str, dict[str, str]]:
        r = await self._client.request(method, url, headers=headers, content=body or None)
        return r.status_code, r.text, dict(r.headers)

    async def aclose(self) -> None:
        await self._client.aclose()
