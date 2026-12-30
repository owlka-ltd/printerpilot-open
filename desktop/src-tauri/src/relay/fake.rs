//! A stand-in relay and a stand-in hub, for the tests in this crate.
//!
//! The relay (`FakeRelay`) speaks the handshake `hub/tests/relay_helpers.py::FakeRelay` speaks and
//! the real the relay does: `GET /challenge`, `GET /ws`, a `hello` whose ed25519 signature it
//! really VERIFIES over the challenge's bytes (so a client that signs the wrong thing fails here as
//! it would there), `hello-ack`, then routing by public key, plus the one pair-code route.
//!
//! The hub (`FakeHub`) is written from `relay_client.py` (`_on_pair_attempt`, `_on_envelope`) and
//! `tunnel.py`. It is the part of this file that could agree with the client for the wrong reason,
//! so it is NOT the evidence that this works against the real hub: that is
//! `hub/scripts/relay_e2e_desktop.py`, which runs the hub's own Python. What this buys is the
//! behaviours the real hub cannot be made to show on demand: a hub that never answers, one that
//! sleeps, a socket that dies mid-request.

use base64::engine::general_purpose::STANDARD;
use base64::Engine;
use ed25519_dalek::{Signature, Verifier, VerifyingKey};
use futures_util::{SinkExt, StreamExt};
use rand::RngCore;
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::collections::{HashMap, HashSet};
use std::sync::{Arc, Mutex};
use std::time::Duration;
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::net::{TcpListener, TcpStream};
use tokio::sync::{broadcast, mpsc};
use tokio_tungstenite::tungstenite::Message;

use super::crypto;
use super::identity::RelayIdentity;
use super::link;

#[derive(Default)]
pub struct RelayState {
    challenges: HashSet<String>,
    online: HashMap<String, mpsc::UnboundedSender<String>>,
    /// Every raw text frame that crossed: for "the relay cannot read it".
    pub seen: Vec<String>,
    pub withdrawn: Vec<String>,
    /// code hash (base64 SHA-256) -> deeplink
    pub codes: HashMap<String, String>,
    pub hellos: usize,
    pub reject_hello: Option<String>,
    /// Acknowledge the hello as if it were a DIFFERENT key's: a relay that mixed two peers up.
    pub ack_other_key: bool,
}

pub struct FakeRelay {
    pub url: String,
    pub state: Arc<Mutex<RelayState>>,
    kill: broadcast::Sender<Option<String>>,
}

fn http_reply(status: &str, body: &Value) -> Vec<u8> {
    let b = body.to_string();
    format!(
        "HTTP/1.1 {status}\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{b}",
        b.len()
    )
    .into_bytes()
}

impl FakeRelay {
    pub async fn start() -> FakeRelay {
        let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let url = format!("http://{}", listener.local_addr().unwrap());
        let state = Arc::new(Mutex::new(RelayState::default()));
        let (kill, _) = broadcast::channel(8);
        let (st, k) = (state.clone(), kill.clone());
        tokio::spawn(async move {
            loop {
                let Ok((stream, _)) = listener.accept().await else { return };
                tokio::spawn(connection(stream, st.clone(), k.subscribe()));
            }
        });
        FakeRelay { url, state, kill }
    }

    /// Register a code the way the real relay stores it: by the hash, never the code.
    pub fn register_code(&self, code: &str, deeplink: &str) {
        let h = STANDARD.encode(Sha256::digest(code.as_bytes()));
        self.state.lock().unwrap().codes.insert(h, deeplink.to_string());
    }

    /// Cut one peer's socket, or every socket (`None`), as a network drop would.
    pub fn drop_connection(&self, routing: Option<&str>) {
        let _ = self.kill.send(routing.map(str::to_string));
    }

    pub fn is_online(&self, routing: &str) -> bool {
        self.state.lock().unwrap().online.contains_key(routing)
    }

    pub fn wire(&self) -> String {
        self.state.lock().unwrap().seen.join("\n")
    }
}

async fn connection(mut stream: TcpStream, st: Arc<Mutex<RelayState>>, kill: broadcast::Receiver<Option<String>>) {
    // Peek, so a WebSocket upgrade can still be handed to the library with its bytes intact.
    let mut head = [0u8; 256];
    let n = match stream.peek(&mut head).await {
        Ok(n) => n,
        Err(_) => return,
    };
    let line = String::from_utf8_lossy(&head[..n]).to_string();
    if line.starts_with("GET /challenge") {
        let mut buf = vec![0u8; 2048];
        let _ = stream.read(&mut buf).await;
        let mut raw = [0u8; 32];
        rand::rngs::OsRng.fill_bytes(&mut raw);
        let c = STANDARD.encode(raw);
        st.lock().unwrap().challenges.insert(c.clone());
        let _ = stream.write_all(&http_reply("200 OK", &json!({"challenge": c, "ttl_secs": 300}))).await;
    } else if line.starts_with("POST /pair-code/lookup") {
        let mut buf = Vec::new();
        let mut tmp = [0u8; 4096];
        loop {
            let n = stream.read(&mut tmp).await.unwrap_or(0);
            buf.extend_from_slice(&tmp[..n]);
            let text = String::from_utf8_lossy(&buf).to_string();
            if let Some(i) = text.find("\r\n\r\n") {
                let want: usize = text[..i]
                    .lines()
                    .find_map(|l| l.to_ascii_lowercase().strip_prefix("content-length:").map(|v| v.trim().parse().unwrap_or(0)))
                    .unwrap_or(0);
                if buf.len() >= i + 4 + want || n == 0 {
                    let body: Value = serde_json::from_slice(&buf[i + 4..]).unwrap_or(Value::Null);
                    let code = body["code"].as_str().unwrap_or("");
                    let h = STANDARD.encode(Sha256::digest(code.as_bytes()));
                    let reply = match st.lock().unwrap().codes.get(&h) {
                        Some(l) => http_reply("200 OK", &json!({"deeplink": l})),
                        None => http_reply("404 Not Found", &json!({"error": "no_such_code"})),
                    };
                    let _ = stream.write_all(&reply).await;
                    break;
                }
            }
            if n == 0 {
                break;
            }
        }
    } else if line.starts_with("GET /ws") {
        websocket(stream, st, kill).await;
    }
}

async fn websocket(stream: TcpStream, st: Arc<Mutex<RelayState>>, mut kill: broadcast::Receiver<Option<String>>) {
    let Ok(ws) = tokio_tungstenite::accept_async(stream).await else { return };
    let (mut tx, mut rx) = ws.split();
    let Some(Ok(Message::Text(first))) = rx.next().await else { return };
    st.lock().unwrap().hellos += 1;
    let verdict: Result<String, String> = (|| {
        let hello: Value = serde_json::from_str(&first).map_err(|e| e.to_string())?;
        if hello["type"] != "hello" {
            return Err("not a hello".into());
        }
        if let Some(r) = st.lock().unwrap().reject_hello.clone() {
            return Err(r);
        }
        let challenge = hello["challenge"].as_str().ok_or("no challenge")?;
        if !st.lock().unwrap().challenges.remove(challenge) {
            return Err("challenge missing, expired, or already used".into());
        }
        let pk: [u8; 32] = STANDARD
            .decode(hello["pubkey_b64"].as_str().ok_or("no key")?)
            .map_err(|e| e.to_string())?
            .try_into()
            .map_err(|_| "bad key length".to_string())?;
        let sig: [u8; 64] = STANDARD
            .decode(hello["signed_challenge_b64"].as_str().ok_or("no signature")?)
            .map_err(|e| e.to_string())?
            .try_into()
            .map_err(|_| "bad signature length".to_string())?;
        VerifyingKey::from_bytes(&pk)
            .map_err(|e| e.to_string())?
            .verify(challenge.as_bytes(), &Signature::from_bytes(&sig))
            .map_err(|_| "signature does not verify".to_string())?;
        Ok(hello["pubkey_b64"].as_str().unwrap().to_string())
    })();
    let me = match verdict {
        Err(reason) => {
            let _ = tx.send(Message::Text(json!({"type": "error", "reason": format!("hello rejected: {reason}")}).to_string())).await;
            let _ = tx.close().await;
            return;
        }
        Ok(me) => me,
    };
    let (out_tx, mut out_rx) = mpsc::unbounded_channel::<String>();
    st.lock().unwrap().online.insert(me.clone(), out_tx.clone());
    let acked = if st.lock().unwrap().ack_other_key { STANDARD.encode([9u8; 32]) } else { me.clone() };
    let _ = tx.send(Message::Text(json!({"type": "hello-ack", "ok": true, "pubkey_b64": acked}).to_string())).await;
    loop {
        tokio::select! {
            out = out_rx.recv() => match out {
                Some(t) => { if tx.send(Message::Text(t)).await.is_err() { break; } }
                None => break,
            },
            k = kill.recv() => {
                if let Ok(who) = k { if who.is_none() || who.as_deref() == Some(me.as_str()) { break; } }
            },
            m = rx.next() => {
                let Some(Ok(Message::Text(t))) = m else { break };
                st.lock().unwrap().seen.push(t.clone());
                let Ok(f) = serde_json::from_str::<Value>(&t) else { continue };
                let kind = f["type"].as_str().unwrap_or("");
                let to = f["to"].as_str().unwrap_or("").to_string();
                if kind == "withdraw" {
                    st.lock().unwrap().withdrawn.push(f["mid"].as_str().unwrap_or("").to_string());
                    continue;
                }
                if !matches!(kind, "envelope" | "relay-ack") { continue; }
                let dest = st.lock().unwrap().online.get(&to).cloned();
                match dest {
                    Some(d) => {
                        let mut fwd = f.clone();
                        fwd.as_object_mut().unwrap().insert("from".into(), json!(me));
                        let _ = d.send(fwd.to_string());
                    }
                    None if kind == "envelope" => {
                        let _ = out_tx.send(json!({"type": "peer-offline", "peer": to}).to_string());
                    }
                    None => {}
                }
            }
        }
    }
    let mut g = st.lock().unwrap();
    if g.online.get(&me).map(|s| s.same_channel(&out_tx)).unwrap_or(false) {
        g.online.remove(&me);
    }
}

// ---- the hub -------------------------------------------------------------------------------

pub type Handler = Arc<dyn Fn(&str, &str, &Value, &Value) -> (u16, Value) + Send + Sync>;

pub struct HubLog {
    /// Every request the hub ACTUALLY RAN: (id, method, path, query, body). A repeated id is answered
    /// from the cache and is not run again, like `Tunnel`.
    pub ran: Vec<(String, String, String, Value, Value)>,
    pub received: usize,
    pub pair_attempts: usize,
}

pub struct FakeHub {
    pub identity: Arc<RelayIdentity>,
    pub secret: String,
    pub log: Arc<Mutex<HubLog>>,
    pub peers: Arc<Mutex<HashMap<String, String>>>, // routing -> box
    task: tokio::task::JoinHandle<()>,
}

pub struct HubBehaviour {
    pub answer_pairs: bool,
    pub delay: Duration,
    pub handler: Handler,
}

impl Drop for FakeHub {
    fn drop(&mut self) {
        self.task.abort();
    }
}

impl FakeHub {
    /// The secret a fresh code would carry. The fake hub's secret is not single-use, so this is the
    /// same string; the real hub's is single-use and `hub/scripts/relay_e2e_desktop.py` covers that.
    pub fn secret_for_next(&self) -> String {
        self.secret.clone()
    }

    pub fn deeplink(&self, relay_url: &str, secret: &str) -> String {
        let enc = |v: &str| url::form_urlencoded::byte_serialize(v.as_bytes()).collect::<String>();
        format!(
            "printerpilot://pair?desktop={}&desktop_box={}&relay={}&secret={}",
            enc(&self.identity.routing_public_b64()),
            enc(&self.identity.box_public_b64()),
            enc(relay_url),
            enc(secret)
        )
    }

    pub async fn start(relay_url: &str, b: HubBehaviour) -> FakeHub {
        let identity = Arc::new(RelayIdentity::generate());
        let secret = "one-time-secret".to_string();
        let log = Arc::new(Mutex::new(HubLog { ran: vec![], received: 0, pair_attempts: 0 }));
        let peers: Arc<Mutex<HashMap<String, String>>> = Arc::new(Mutex::new(HashMap::new()));
        let mut sock = link::connect(relay_url, &identity).await.expect("the fake hub must reach the fake relay");
        let (id2, sec2, log2, peers2) = (identity.clone(), secret.clone(), log.clone(), peers.clone());
        let task = tokio::spawn(async move {
            let mut cache: HashMap<(String, String), (u16, Value)> = HashMap::new();
            while let Ok(env) = sock.recv().await {
                if env["type"] != "envelope" {
                    continue;
                }
                let Some(from) = env["from"].as_str().map(str::to_string) else { continue };
                let known = peers2.lock().unwrap().get(&from).cloned();
                let n = env["nonce_b64"].as_str().unwrap_or("");
                let c = env["ciphertext_b64"].as_str().unwrap_or("");
                // A frame from a key we do not know can only be a pairing (`_on_pair_attempt`).
                let Some(phone_box) = known else {
                    log2.lock().unwrap().pair_attempts += 1;
                    let Ok(blob) = STANDARD.decode(c) else { continue };
                    if blob.len() < 32 {
                        continue;
                    }
                    let phone_box = STANDARD.encode(&blob[..32]);
                    let Ok(plain) = crypto::open(&STANDARD.decode(n).unwrap_or_default(), &blob[32..], id2.box_secret(), &blob[..32]) else { continue };
                    let Ok(body) = serde_json::from_slice::<Value>(&plain) else { continue };
                    if body["k"] != "pair" || body["routing"].as_str() != Some(from.as_str()) {
                        continue;
                    }
                    if !b.answer_pairs {
                        continue;
                    }
                    let reply = if body["secret"].as_str() == Some(sec2.as_str()) {
                        peers2.lock().unwrap().insert(from.clone(), phone_box.clone());
                        json!({"k": "pair-ok"})
                    } else {
                        json!({"k": "pair-refused", "reason": "That pairing code is wrong or has expired."})
                    };
                    let (rn, rc) = crypto::seal_b64(reply.to_string().as_bytes(), id2.box_secret(), &phone_box).unwrap();
                    let _ = sock.send(&json!({"type":"envelope","to":from,"nonce_b64":rn,"ciphertext_b64":rc})).await;
                    continue;
                };
                let Ok(plain) = crypto::open_b64(n, c, id2.box_secret(), &phone_box) else {
                    // AS THE REAL HUB DOES (`relay_client.py` `_on_envelope`): a frame from a known key that does not open
                    // as a message is tried as a re-pair, and the SAME key is answered pair-ok again.
                    let Ok(blob) = STANDARD.decode(c) else { continue };
                    if blob.len() < 32 || STANDARD.encode(&blob[..32]) != phone_box {
                        continue;
                    }
                    let Ok(plain) = crypto::open(&STANDARD.decode(n).unwrap_or_default(), &blob[32..], id2.box_secret(), &blob[..32]) else { continue };
                    let Ok(body) = serde_json::from_slice::<Value>(&plain) else { continue };
                    if body["k"] != "pair" || body["routing"].as_str() != Some(from.as_str()) || !b.answer_pairs {
                        continue;
                    }
                    log2.lock().unwrap().pair_attempts += 1;
                    let (rn, rc) = crypto::seal_b64(json!({"k": "pair-ok"}).to_string().as_bytes(), id2.box_secret(), &phone_box).unwrap();
                    let _ = sock.send(&json!({"type":"envelope","to":from,"nonce_b64":rn,"ciphertext_b64":rc})).await;
                    continue;
                };
                let Ok(frame) = serde_json::from_slice::<Value>(&plain) else { continue };
                log2.lock().unwrap().received += 1;
                if let Some(mid) = env["mid"].as_str() {
                    let _ = sock.send(&json!({"type":"relay-ack","to":from,"mid":mid,"hop":"peer"})).await;
                }
                if frame["k"] != "req" {
                    continue;
                }
                let id = frame["id"].as_str().unwrap_or("").to_string();
                let method = frame["method"].as_str().unwrap_or("").to_string();
                let path = frame["path"].as_str().unwrap_or("").to_string();
                let key = (from.clone(), id.clone());
                tokio::time::sleep(b.delay).await;
                let (status, body) = match cache.get(&key) {
                    Some(hit) => hit.clone(),
                    None => {
                        let out = (b.handler)(&method, &path, &frame["query"], &frame["body"]);
                        log2.lock().unwrap().ran.push((id.clone(), method, path, frame["query"].clone(), frame["body"].clone()));
                        cache.insert(key, out.clone());
                        out
                    }
                };
                let res = json!({"k": "res", "id": id, "status": status, "body": body});
                let (rn, rc) = crypto::seal_b64(res.to_string().as_bytes(), id2.box_secret(), &phone_box).unwrap();
                let _ = sock.send(&json!({"type":"envelope","to":from,"nonce_b64":rn,"ciphertext_b64":rc,"mid":format!("{id}.x")})).await;
            }
        });
        FakeHub { identity, secret, log, peers, task }
    }
}

pub fn sample_handler() -> Handler {
    Arc::new(|method, path, query, _body| match (method, path) {
        ("GET", "/v1/printers") => (
            200,
            json!([{"id": "sv08", "name": "SV08 Max", "online": true, "state": "idle",
                     "capabilities": ["start"]}]),
        ),
        ("GET", "/v1/files/thumbnail") => {
            (200, json!({"content_type": "image/png", "data_b64": STANDARD.encode([137u8, 80, 78, 71]),
                          "echo_query": query}))
        }
        ("POST", "/v1/queue") => (422, json!({"reason": "That file was prepared for another printer.", "fix": "Slice it again."})),
        _ => (404, json!({"reason": "no such route", "fix": ""})),
    })
}


#[cfg(test)]
mod tests {
    use super::super::client::{RelayClient, RelayFailure, Timing as ReqTiming};
    use super::super::pairing::{self, PairingError, Timing as PairTiming};
    use super::super::paircode;
    use super::*;
    use crate::hub::{Hub, HubError};

    const CODE: &str = "ABCDEFGHJKMN";

    struct Rig {
        relay: FakeRelay,
        hub: FakeHub,
        phone: Arc<RelayIdentity>,
    }

    async fn rig(answer_pairs: bool, delay: Duration) -> Rig {
        let relay = FakeRelay::start().await;
        let hub = FakeHub::start(&relay.url, HubBehaviour { answer_pairs, delay, handler: sample_handler() }).await;
        relay.register_code(CODE, &hub.deeplink(&relay.url, &hub.secret));
        Rig { relay, hub, phone: Arc::new(RelayIdentity::generate()) }
    }

    async fn paired(r: &Rig) -> super::super::store::PairedHub {
        let payload = paircode::lookup(CODE, &r.relay.url).await.unwrap();
        pairing::pair(&payload, &r.phone, "test desktop", PairTiming::default()).await.unwrap()
    }

    fn quick() -> ReqTiming {
        ReqTiming {
            request_timeout: Duration::from_millis(900),
            offline_grace: Duration::from_millis(300),
            reconnect_pause: Duration::from_millis(30),
            settle_margin: Duration::from_secs(5),
        }
    }

    /// THE WHOLE POINT. A machine that is not the hub's: it is handed a twelve-character code and
    /// a relay address and NOTHING ELSE -- no hub address, no token, no config directory -- and it
    /// ends up reading the printers.
    #[tokio::test]
    async fn a_code_and_a_relay_are_enough_to_read_the_printers() {
        let r = rig(true, Duration::ZERO).await;
        let p = paired(&r).await;
        assert_eq!(p.hub_routing, r.hub.identity.routing_public_b64());
        let hub = Hub::via_relay(RelayClient::new(r.phone.clone(), p).with_timing(quick()));
        let ps = hub.printers().await.expect("printers over the relay");
        assert_eq!(ps.len(), 1);
        assert_eq!(ps[0].name, "SV08 Max");
        assert_eq!(r.hub.log.lock().unwrap().ran.len(), 1, "the hub ran exactly the one request");
    }

    /// END-TO-END ENCRYPTION, asserted on what the relay actually carried.
    #[tokio::test]
    async fn the_relay_never_sees_the_secret_or_the_request() {
        let r = rig(true, Duration::ZERO).await;
        let p = paired(&r).await;
        let hub = Hub::via_relay(RelayClient::new(r.phone.clone(), p).with_timing(quick()));
        hub.printers().await.unwrap();
        let wire = r.relay.wire();
        assert!(wire.contains("envelope"), "the test saw nothing: {wire}");
        for secret in [r.hub.secret.as_str(), "/v1/printers", "SV08 Max", "\"pair\""] {
            assert!(!wire.contains(secret), "the relay saw {secret}");
        }
    }

    /// The frame layout the hub parses: our box public key, then the sealed body, in one blob.
    /// Opened here with the HUB's key and read back, not compared with a copy of the builder.
    #[tokio::test]
    async fn the_pairing_frame_is_our_box_key_then_a_body_sealed_to_the_hub() {
        let hub_id = RelayIdentity::generate();
        let me = RelayIdentity::generate();
        let payload = paircode::PairingPayload {
            relay_url: "http://x".into(),
            hub_routing: hub_id.routing_public_b64(),
            hub_box: hub_id.box_public_b64(),
            secret: "s3cret".into(),
        };
        let env = pairing::pair_envelope(&payload, &me, "Alex's PC").unwrap();
        assert_eq!(env["to"], payload.hub_routing);
        let blob = STANDARD.decode(env["ciphertext_b64"].as_str().unwrap()).unwrap();
        assert_eq!(&blob[..32], &STANDARD.decode(me.box_public_b64()).unwrap()[..], "first 32 bytes are our box key");
        let plain = crypto::open(
            &STANDARD.decode(env["nonce_b64"].as_str().unwrap()).unwrap(),
            &blob[32..],
            hub_id.box_secret(),
            &blob[..32],
        )
        .unwrap();
        let body: Value = serde_json::from_slice(&plain).unwrap();
        assert_eq!(body["k"], "pair");
        assert_eq!(body["secret"], "s3cret");
        assert_eq!(body["routing"], me.routing_public_b64(), "the hub checks this against the relay's stamp");
        assert_eq!(body["label"], "Alex's PC");
    }

    #[tokio::test]
    async fn a_wrong_secret_is_refused_in_the_hubs_words_and_nothing_is_paired() {
        let r = rig(true, Duration::ZERO).await;
        let mut payload = paircode::lookup(CODE, &r.relay.url).await.unwrap();
        payload.secret = "not-the-secret".into();
        let e = pairing::pair(&payload, &r.phone, "t", PairTiming::default()).await.unwrap_err();
        assert_eq!(e, PairingError::Refused("That pairing code is wrong or has expired.".into()));
        assert!(r.hub.peers.lock().unwrap().is_empty(), "the hub must not have recorded us");
    }

    #[tokio::test]
    async fn a_hub_that_never_answers_is_reported_and_the_pairing_is_resent() {
        let r = rig(false, Duration::ZERO).await;
        let payload = paircode::lookup(CODE, &r.relay.url).await.unwrap();
        let t = PairTiming { timeout: Duration::from_millis(700), resend_every: Duration::from_millis(150) };
        let e = pairing::pair(&payload, &r.phone, "t", t).await.unwrap_err();
        assert_eq!(e, PairingError::NoAnswer);
        assert!(r.hub.log.lock().unwrap().pair_attempts >= 3, "the pairing must be resent while the hub is away");
    }

    #[tokio::test]
    async fn an_unknown_code_says_so() {
        let r = rig(true, Duration::ZERO).await;
        let e = paircode::lookup("ZZZZZZZZZZZZ", &r.relay.url).await.unwrap_err();
        assert!(e.contains("isn't recognised"), "{e}");
        let e = paircode::lookup("short", &r.relay.url).await.unwrap_err();
        assert!(e.contains("12 letters and numbers"), "{e}");
    }

    #[tokio::test]
    async fn a_relay_that_refuses_the_hello_is_reported_not_retried_forever() {
        let r = rig(true, Duration::ZERO).await;
        r.relay.state.lock().unwrap().reject_hello = Some("no thanks".into());
        let payload = paircode::PairingPayload {
            relay_url: r.relay.url.clone(),
            hub_routing: r.hub.identity.routing_public_b64(),
            hub_box: r.hub.identity.box_public_b64(),
            secret: "x".into(),
        };
        let e = pairing::pair(&payload, &r.phone, "t", PairTiming::default()).await.unwrap_err();
        assert!(matches!(&e, PairingError::Link(m) if m.contains("no thanks")), "{e:?}");
    }

    /// A relay that acknowledges a different key than ours has mixed us up with someone else: we
    /// must not carry on as if it had not.
    #[tokio::test]
    async fn a_relay_that_acknowledges_a_different_key_is_not_trusted() {
        let relay = FakeRelay::start().await;
        relay.state.lock().unwrap().ack_other_key = true;
        let id = RelayIdentity::generate();
        let e = link::connect(&relay.url, &id).await.err().expect("must refuse");
        assert!(matches!(&e, link::LinkError::Malformed(m) if m.contains("different key")), "{e:?}");
    }

    /// The hub got it (it acknowledged) and never answered: the customer is told it MAY have gone
    /// through, not that nothing happened.
    #[tokio::test]
    async fn a_hub_that_received_it_but_never_answered_says_it_may_have_gone_through() {
        let r = rig(true, Duration::from_secs(30)).await;
        let p = paired(&r).await;
        let c = RelayClient::new(r.phone.clone(), p).with_timing(ReqTiming {
            request_timeout: Duration::from_millis(900),
            offline_grace: Duration::from_millis(100),
            reconnect_pause: Duration::from_millis(30),
            settle_margin: Duration::from_secs(5),
        });
        // The floor under the deadline is grace + 5s in production; the test only needs the verdict.
        let e = tokio::time::timeout(Duration::from_secs(8), c.request("POST", "/v1/queue", &[], Some(json!({}))))
            .await
            .expect("must reach a verdict")
            .unwrap_err();
        assert_eq!(e, RelayFailure::NoAnswer { delivered: true, sent: true });
        assert!(e.message().contains("may still have gone through"), "{}", e.message());
    }

    /// A computer the hub has REMOVED. The relay is fine, the hub is connected, the frame arrives and
    /// the hub drops it without a word (`relay_client._on_pair_attempt`). That must not be reported
    /// as a sleeping Mac, and must not claim to know the cause either.
    #[tokio::test]
    async fn a_computer_the_hub_removed_gets_the_silent_answer_not_the_sleeping_mac_one() {
        let r = rig(true, Duration::ZERO).await;
        let p = paired(&r).await;
        r.hub.peers.lock().unwrap().clear(); // the hub forgets us
        let c = RelayClient::new(r.phone.clone(), p).with_timing(quick());
        let e = c.request("GET", "/v1/printers", &[], None).await.unwrap_err();
        assert_eq!(e, RelayFailure::Silent { sent: true });
        let m = e.message();
        assert!(m.contains("removed this computer") && m.contains("new code"), "{m}");
        assert!(!m.contains("asleep"), "it must not assert a cause it cannot know: {m}");
        assert!(!m.contains("Nothing was changed"), "the frame was sent: {m}");
    }

    /// A sleeping Mac. The relay says the hub is not connected; after the grace the answer is
    /// "asleep or offline", it says the request WAS sent (so it must not claim nothing changed),
    /// and the relay is asked to drop its parked copy.
    #[tokio::test]
    async fn a_hub_that_is_away_gives_the_sleeping_mac_answer_and_withdraws_the_request() {
        let r = rig(true, Duration::ZERO).await;
        let p = paired(&r).await;
        drop(r.hub); // the hub goes away; its socket closes
        for _ in 0..50 {
            if !r.relay.is_online(&p.hub_routing) {
                break;
            }
            tokio::time::sleep(Duration::from_millis(20)).await;
        }
        let c = RelayClient::new(r.phone.clone(), p).with_timing(quick());
        let e = c.request("GET", "/v1/printers", &[], None).await.unwrap_err();
        assert_eq!(e, RelayFailure::HubOffline { sent: true });
        assert!(e.message().contains("asleep or offline"));
        assert!(!e.message().contains("Nothing was changed"), "a parked request may still run");
        tokio::time::sleep(Duration::from_millis(100)).await;
        assert_eq!(r.relay.state.lock().unwrap().withdrawn.len(), 1, "the parked copy must be withdrawn");
    }

    /// A socket that dies in the middle. The SAME id goes again on the new connection and the hub
    /// runs it once: that is what makes retrying a POST safe.
    #[tokio::test]
    async fn a_dropped_socket_resends_the_same_id_and_the_hub_runs_it_once() {
        let r = rig(true, Duration::from_millis(400)).await;
        let p = paired(&r).await;
        let phone_key = r.phone.routing_public_b64();
        let c = RelayClient::new(r.phone.clone(), p).with_timing(ReqTiming {
            request_timeout: Duration::from_secs(8),
            offline_grace: Duration::from_secs(1),
            reconnect_pause: Duration::from_millis(30),
            settle_margin: Duration::from_secs(5),
        });
        let relay_ptr = &r.relay;
        let (res, _) = tokio::join!(c.request("POST", "/v1/queue", &[], Some(json!({"path": "/a.gcode"}))), async {
            tokio::time::sleep(Duration::from_millis(150)).await;
            relay_ptr.drop_connection(Some(&phone_key));
        });
        // The handler answers /v1/queue with a 422, which is a real answer: it arrived.
        let res = res.expect("the request must survive the drop");
        assert_eq!(res.status, 422);
        // The hub handles frames one at a time and sleeps 400 ms on each, so the resent copy is
        // still queued when the answer arrives. Give it time to be handled BEFORE counting, or a
        // client that resent under a NEW id would be counted before the hub ran it.
        tokio::time::sleep(Duration::from_millis(1200)).await;
        let log = r.hub.log.lock().unwrap();
        assert_eq!(log.ran.len(), 1, "the hub ran a repeated id twice: {:?}", log.ran.len());
        assert!(log.received >= 2, "the request was never resent after the drop ({} received)", log.received);
    }

    #[tokio::test]
    async fn a_picture_comes_back_as_bytes_and_the_query_survives_the_trip() {
        let r = rig(true, Duration::ZERO).await;
        let p = paired(&r).await;
        let hub = Hub::via_relay(RelayClient::new(r.phone.clone(), p).with_timing(quick()));
        let bytes = hub.thumbnail("/Users/alex/PrinterPilot/Robin+Coloured+17cm.3mf", true).await.unwrap();
        assert_eq!(bytes, Some(vec![137u8, 80, 78, 71]), "the wrapped PNG must be unwrapped");
        let log = r.hub.log.lock().unwrap();
        let q = &log.ran[0].3;
        assert_eq!(q["path"], "/Users/alex/PrinterPilot/Robin+Coloured+17cm.3mf", "the + must arrive as a +");
        assert_eq!(q["size"], "small");
        assert_eq!(log.ran[0].2, "/v1/files/thumbnail", "the route must travel without its query");
    }

    /// The hub's refusal reaches the customer in the hub's own two sentences.
    #[tokio::test]
    async fn the_hubs_refusal_arrives_with_both_sentences() {
        let r = rig(true, Duration::ZERO).await;
        let p = paired(&r).await;
        let hub = Hub::via_relay(RelayClient::new(r.phone.clone(), p).with_timing(quick()));
        let e = hub.queue_add("/a.gcode", "sv08").await.unwrap_err();
        assert_eq!(e.to_string(), "That file was prepared for another printer. Slice it again.");
        assert!(matches!(e, HubError::Refused { status: 422, .. }));
        // And the wrong-printer guard still holds over this door: no `printer` in the body.
        let body = &r.hub.log.lock().unwrap().ran[0].4.clone();
        assert!(body.get("printer").is_none(), "the destination must not be sent with the queue add: {body}");
        assert_eq!(body["prepared_for"], "sv08");
    }
}
