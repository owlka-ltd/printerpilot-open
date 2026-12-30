# Transport: what the hub implements beyond SPEC-TRANSPORT.md section 5

SPEC-TRANSPORT.md section 5 pins the sealed payload (`req` / `res` / `ev` / `sub`). It does not pin the
relay handshake details, the encryption, or pairing. The hub (`hub/printerpilot_hub/relay_*.py`,
`tunnel.py`) implements the following, and the iOS side must match it. Every line was checked against
the relay source at commit 2070787 and exercised end to end against a locally run relay.

## Relay handshake
* `GET {relay}/challenge` -> `{"challenge": "<b64>", "ttl_secs": 300}`.
* **`GET {relay}/ws`** is the WebSocket upgrade. (Spec section 1 says `POST /ws`; the relay route is GET.)
* First frame: `{"type":"hello","pubkey_b64","signed_challenge_b64","challenge"}`. The signature is ed25519
  over the UTF-8 bytes of the challenge STRING (not its base64-decoded bytes).
* Reply: `{"type":"hello-ack","ok":true,"pubkey_b64"}` or `{"type":"error","reason", "code"?}`.
* The routing identity is the ed25519 public key, base64. Frames: `{"type":"envelope","to":<routing key>,
  "nonce_b64","ciphertext_b64","mid"?}`; the relay adds `"from"`.

## Encryption X25519 ECDH between the two **box** keys -> HKDF-SHA256 (salt `owlka.relay.v1`, info `owlka.relay.envelope.v1`, 32
bytes) -> ChaCha20-Poly1305, 12-byte random nonce, `ciphertext_b64` = ciphertext || 16-byte tag, no associated data. This is the
reference app's existing `RelayCrypto.swift` construction byte for byte, so the Swift side can reuse it unchanged. Every `req` /
`res` / `ev` / `sub` is JSON sealed this way. Each side has an ed25519 routing key AND an X25519 box key.

## Pairing (not in the spec; this is what the hub does)
1. `python -m printerpilot_hub pair-relay --relay-url <url>` prints once:
   `{"v":1,"relay":<url>,"hub":<hub routing key>,"box":<hub box key>,"secret":<one-time>}`. The secret is
   stored as a hash, single use, valid 15 minutes. The phone gets this payload by QR or typed code.
2. The phone connects, then sends ONE envelope to `hub` whose `ciphertext_b64` decodes to
   `phone_box_pubkey (32 bytes) || sealed(body)`, sealed to the hub's box key, with `nonce_b64` as usual.
   Body: `{"k":"pair","secret":"...","routing":"<phone routing key>","label":"..."?}`.
   `routing` must equal the key the relay reports as `from`. The secret rides INSIDE the sealed body, so the
   relay cannot read it or use it to pair itself.
3. The hub answers a sealed `{"k":"pair-ok"}` or `{"k":"pair-refused","reason":"..."}`. A frame whose key
   claim does not match gets no reply. Repeating a pairing from an already-paired phone (same box key) just
   gets `pair-ok` again, so a lost reply is recoverable.
4. After that, only frames from a paired routing key are acted on; everything else is logged and dropped.
   `unpair-relay --phone <key> | --all` revokes with no hub restart.

## Behaviour the phone can rely on
* The hub acks each received envelope that has a `mid` with `{"type":"relay-ack","to":<phone>,"mid":...,
  "hop":"peer"}`. Each `res` carries a `mid` of `<request id>.<8 hex>` so the relay can park it if the
  phone is away.
* A repeated `id` on a non-GET request is answered with the first answer and not run again, for 10 minutes
  (per phone). The same id on a different request gets a 409. GETs are simply re-run.
* **Binary responses** (a JPEG) are not JSON, so the `res.body` is
  `{"content_type":"image/jpeg","data_b64":"..."}`. JSON responses are the JSON, unchanged.
* **Streaming routes** (`/v1/printers/{id}/stream`, `/v1/cameras/{id}/live`) answer `501` over the relay;
  use `sub` / `ev` instead.
* `sub` is `{"k":"sub","topic":"printers","on":true|false}`. The hub replies with an `ev` at once and then
  whenever the status changes (checked once a second). `ev.body` is exactly what `GET /v1/printers` returns.
  The only topic is `printers`.
* No Bearer token inside the envelope; a stray one is ignored.
