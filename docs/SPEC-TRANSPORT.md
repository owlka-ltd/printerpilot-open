# SPEC — Transport: the phone reaches the hub through a relay you host

## 0. Why a private network cannot be the answer

A home-network or VPN address is something a customer would have to set up before the product works at all. That is not a
product. A relay solves this: a daemon on a Mac and a phone anywhere in the world, routed to each other with no network
configuration by either.

The relay is **not part of this repository**. It is a small WebSocket service that you host yourself, or point the apps at
one you trust.

## 1. What the relay has to do

| Property | Requirement |
| --- | --- |
| Transport | A WebSocket. `GET /challenge` issues a one-shot nonce with a short lifetime. |
| Peer identity | ed25519 keypair per peer. The client signs the nonce in a `Hello` frame; the relay verifies and then **routes by public key**. |
| Desktop sign-in | **None.** The daemon side mints its own keypair and proves it. |
| Pairing | A 12-character pairing code. The relay maps code to deeplink; it is **discovery only**, and the pairing authority stays on the daemon side. |
| Encryption | The relay never decrypts. Envelope bodies (`nonce_b64`, `ciphertext_b64`) ride verbatim; peers do Curve25519 AEAD themselves. The relay sees routing keys, sizes and timing. |
| Durability | A frame for an offline peer is parked on disk and offered again on reconnect with a backoff ladder, across relay restarts. `mid` plus a two-hop `relay-ack` gives the sender a release signal only after the recipient has durably recorded the message. |
| Push | The relay's push topic (bundle id) is configured for the app that uses it. |

Three of these matter most: **the daemon needs no sign-in**, **the relay cannot read what it carries**, and **a message for an
offline peer is parked, not dropped**.

## 2. Deployment

Run your own instance, with its own environment, databases, port and hostname, behind TLS. Its push topic must match the bundle
id of the app you build.

## 3. What PrinterPilot has to build

1. **Hub side.** An ed25519 identity for the hub, persisted next to its config; a WebSocket client
   that does `GET /challenge` → sign → `Hello`; and the hub's existing v1 HTTP API carried as sealed
   request/response envelopes over that socket. The HTTP server stays — it is still the fast path on
   a LAN, and it is how the hub is tested.
2. **Phone side.** The same client in Swift, plus pairing by code, plus the Curve25519 AEAD both
   ends share. The phone must be able to reach the hub with no Tailscale, no VPN, and nothing typed
   but a pairing code.
3. **No sign-in anywhere, on either side, for V1.** The hub authenticates with its key. The phone
   authenticates with its key. Sign in with Apple is for the relay's own user store; if device-token
   registration for push turns out to require it, the phone registers its push token against the
   PAIR, not against a person. If that proves impossible without a sign-in, stop and raise it — do
   not add an account screen to get unstuck.
4. **A LAN fast path, kept.** Uploading a sliced file is tens of megabytes; routing that through
   a relay when the phone and the hub are on the same Wi-Fi is wasteful. The rule: the relay is the
   route that always works and is tried first; a direct LAN route is an optimisation that the app
   may use when it can prove it reaches the same hub key. **A customer must never have to know which
   one is in use, and must never be asked to configure either.**
5. **`HubRoute` loses `.tailscale`.** The app's route labels become "Direct" and "Through the relay",
   or language better than that. No customer-facing string may name a VPN product.

## 4. What must not regress

* **A message is never lost.** The relay's parking store gives this on the relay hop. The hub and the
  phone each still owe durability on their own hop; the two-hop `relay-ack` is the contract to honour,
  not to reimplement.
* **The hub never becomes reachable by anyone but its paired phone.** Routing is by public key, so
  this follows from key handling. Unpairing must revoke.
* **An existing direct setup keeps working throughout.** The relay path ships alongside the direct route.

## 5. What travels inside the sealed envelope

The relay carries opaque bytes. This is what PrinterPilot puts in them, and both ends implement
exactly this so that the hub side and the phone side can be built in parallel.

**It is the hub's existing v1 HTTP API, tunnelled.** Nothing about the API changes: the same paths,
the same JSON bodies, the same error shapes documented in `HUB-API-CONTRACT.md`. The transport stops
being `http://host:8095` and becomes a sealed frame. One API, two ways in, and the second one is not
allowed to drift from the first.

A request, phone → hub:

```json
{"k": "req", "id": "<ULID>", "method": "GET", "path": "/v1/printers",
 "query": {"since": "..."}, "body": null}
```

A response, hub → phone:

```json
{"k": "res", "id": "<the request's id>", "status": 200, "body": { }}
```

* `id` is a ULID minted by the caller; the responder echoes it and never invents one.
* `status` is the HTTP status the same call would have returned over HTTP, including the hub's
  existing `{"reason": ..., "fix": ...}` error body. A transport that invents its own error
  vocabulary would make every error message in the app depend on which route it arrived by.
* **There is no Bearer token inside the envelope.** Over HTTP the token is what proves the caller;
  over the relay the ed25519 key already did, and the pairing is what grants access. Carrying a
  bearer token through as well would mean two answers to "who is this", which is one too many.
* A request whose response never arrives is **retried by the caller**, keyed on its `id`; the hub
  must therefore treat a repeated `id` on a non-idempotent call as the same call, not a second one.
  That duplicate-suppression window lives in the hub and must be tested.

Two frames are not request/response:

```json
{"k": "ev", "topic": "printers", "body": { }}      // hub -> phone, unsolicited status
{"k": "sub", "topic": "printers", "on": true}      // phone -> hub, start/stop a topic
```

Status today is polled over HTTP. Over the relay it is pushed, because a phone that polls through
a relay every second is a battery and a bandwidth bill. The hub sends an `ev` when something
changes, and the phone's existing model consumes it exactly as it consumes a poll result. **The poll
route stays** and is what the LAN fast path uses, so the two must produce the same model state —
pin that with a test that drives both and compares.

File upload (a sliced job, tens of megabytes) does **not** go in an envelope. The phone asks the hub
for an upload destination over the relay, and the bytes go over the LAN when the LAN is available.
When it is not, chunked upload through the relay is the fallback and it must report progress. Build
the LAN path first; the fallback is not optional but it is second.

## 6. Open, and to be settled by building rather than by discussion

* Whether the hub's v1 API maps cleanly onto one envelope per request, or whether status streaming
  wants its own frame class. Measure before choosing.
* Whether push registration can be done against a pair rather than an Apple account (§3.3).
* What the pairing code's lifetime should be here. A 3D-printer hub is paired once and lives for years.

## 7. The phone side, as built

`PrinterPilot/Hub/Relay*.swift`: `RelayCrypto` (CryptoKit, pinned byte for byte to the hub's `relay_crypto.py`),
`RelayIdentity` (ed25519 + Curve25519 keys in the Keychain, plus the pairing record), `RelayLink` (the socket and the
handshake), `RelayPairing`, `RelayTransport` (supervision, in-flight requests, subscriptions) and `RelayHubClient`,
which is a `HubAPI` and sits beside `HTTPHubClient`. Nothing selects it yet; choosing between the two is a later decision.

**Where the code and this document disagree, the code is right:** the socket is opened with `GET /ws` (a WebSocket
upgrade), not `POST /ws`. The hub's `relay_client.py` and the relay's own router both use GET.

**What the relay does with a request for a sleeping Mac, measured against a running relay (see `relay_e2e_swift.py`).**
A frame that carries a `mid` for an absent peer is PARKED and offered to that peer when it next connects, on a ladder
that runs for up to 31 days. The request's `mid` is its `id`. So a "pause" tapped at a sleeping Mac, if left alone,
runs when the Mac wakes: hours or days later, after the customer was told it failed. The live control run shows exactly
that. The phone therefore does three things:

1. Sends `{"type":"withdraw","to":<hub>,"mid":<id>}`, which the relay answers by dropping the parked copy. It has no
   reply, so it is best effort. A copy the hub already received is not parked, and is unaffected.
2. Remembers every unresolved request id in an outbox that survives the app being killed, and withdraws leftovers on the
   next connection.
3. Tells the customer in words that **do not claim the request was cancelled**, because the two steps above cannot
   promise it. See below.

### What the customer is told, and why it is hedged

The first cut of this said *"so the request was cancelled. Nothing was changed."* **It cannot say that**, and a review refused it.
The withdraw has no acknowledgement, so there are two windows where the command runs anyway:

- The Mac wakes between the relay delivering the parked frame and the withdraw arriving (about the width of the grace
  period).
- The frame is parked and the phone then goes offline, so the withdraw is stuck in the outbox for minutes while the Mac
  is free to wake.

**The grace period is 30 seconds, not 4.** The trade runs his way. A short grace is not the cautious choice — it reaches a verdict
sooner and more often reaches the WRONG one, telling the customer it failed while the relay still holds the request, which is
precisely the window above. Waiting lets the request simply succeed, and the reconnect retries (1, 2, 4, 8, 16 seconds) land
inside the wait rather than after the answer. `requestTimeout` is 40 s and is a backstop only: the grace has to be able to run its
full length before anything cuts it short.

Neither window has a sender-side fix, which is exactly why the words have to carry the doubt. `RelayFailure` therefore tracks
`sent` — whether a sealed copy was **accepted by the socket**, not merely attempted — and only `sent: false` is allowed
to say nothing happened. Everything else says we have asked for it to be dropped, cannot confirm that, and the customer
should check. Where the relay gave a reason of its own, the doubt is **appended** to it rather than replacing it:
`lastError` is always set when a socket dies, so a branch that returned the relay's reason alone would have silenced the
honest sentence in the one case it exists for. Pinned by `testOnlyARequestThatNeverLeftThePhoneIsToldNothingHappened`
and `testAParkedRequestWhoseSocketDiesIsNotReportedAsIfNothingHappened`.

Closing the windows properly needs a **hub-side** expiry check. An earlier cut stamped `"exp": <unix seconds>` on every
request frame against that day; it was **removed**, because no hub reads it (so it was inert), it is a wall-clock
deadline set by the phone (so the moment a hub did read it, phone-to-Mac clock skew would start rejecting valid
requests), and §5 — which pins the envelope — never listed it. When the hub half is built, `exp` goes into §5 with a
stated skew tolerance, and the two land together.

### PRECONDITION before anything selects this route

**The relay caps a frame at 1 MiB; the hub's HTTP tunnel caps nothing and does not chunk.** So a large response — a
base64 snapshot, a long list — gets the hub's socket closed by the relay, and the hub reconnects into the same trap on
the next attempt. The phone cannot recover from that, and no wording helps. **The cap must be enforced on the hub side,
returning a 413-style `res` frame, before `RelayHubClient` is ever selected over `HTTPHubClient`.** It is not a blocker
for merging code nothing selects; it is the first blocker on selecting it.

**Reconnect.** The same `id` goes out again on every reconnect until an answer arrives. The hub answers a repeated
non-GET id from its first call (`tunnel.py`), so a request is never run twice; the phone resolves each id exactly once.
The phone acks every message that carries a `mid`, including a response nobody is waiting for any more, or the relay
keeps re-offering it.

**Not built, and said so in the app's own words:** model file upload and live camera video over the relay
(`HubError.server(501)` and `cameraUnavailable`). Snapshots work. Pairing is in code (`RelayPairing`) with no screen yet.
