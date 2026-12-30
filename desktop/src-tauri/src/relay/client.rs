//! The hub's HTTP API as sealed request and response envelopes over the relay. The desktop's
//! twin of the phone's `RelayTransport.request` and the hub's `Tunnel`; the framing is
//! `docs/SPEC-TRANSPORT.md` section 5 and nothing here invents a parallel one.
//!
//! ONE CONNECTION PER REQUEST. The phone keeps a socket open for the life of the app; this opens
//! one, asks, and closes. That costs a handshake per call (a challenge fetch, an upgrade and a
//! hello), and it removes everything a long-lived socket has to get right: keepalives,
//! resubscription, interleaved responses. The printers screen polls every five seconds and the
//! files screen is a handful of calls, so this is affordable; it is the first thing to replace if
//! the desktop ever needs pushed updates.
//!
//! WE CANNOT PROMISE "NOTHING WAS CHANGED" ONCE A FRAME HAS LEFT THIS MACHINE. The relay parks a
//! frame for a hub that is not connected and replays it when the hub returns. A `withdraw` asks it
//! to drop that copy and has no reply. So every uncertain failure carries `sent`, and only
//! `sent: false` is entitled to say nothing happened. The same finding the phone's `RelayFailure`
//! records, and the wording follows it.

use serde_json::{json, Value};
use std::time::{Duration, Instant};
use tokio::time::timeout_at;

use super::crypto;
use super::identity::RelayIdentity;
use super::link::{self, LinkError, Socket};
use super::store::PairedHub;

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum RelayFailure {
    /// The relay said the hub is not connected and it did not come back within the grace period.
    HubOffline { sent: bool },
    /// No answer by the deadline. `delivered` = the hub acknowledged receiving it.
    NoAnswer { delivered: bool, sent: bool },
    Unreachable { why: String, sent: bool },
    /// THE RELAY SAYS THE HUB IS CONNECTED, THIS COMPUTER GOT A SOCKET, THE REQUEST WAS SENT, AND
    /// THE HUB NEVER EVEN ACKNOWLEDGED RECEIVING IT. A hub acknowledges every frame it can open
    /// before it does anything else (`relay_client._on_envelope`), and silently drops one from a
    /// sender it does not know (`_on_pair_attempt`) -- so this is what a computer the hub has
    /// REMOVED sees. It is not proof: the relay's `peer-offline` hint is explicitly droppable, so a
    /// sleeping Mac whose hint was lost looks identical. That is why one of these is worded as a
    /// doubt, and why the app only offers a way back after several in a row (see `lib.rs`).
    Silent { sent: bool },
}

impl RelayFailure {
    pub fn message(&self) -> String {
        let may_still_run = "We've asked your Mac to drop it, but we can't confirm that, so it may still go \
                             through when it wakes. Check before trying again.";
        match self {
            RelayFailure::HubOffline { sent: false } => {
                "Your Mac is asleep or offline, so the request wasn't sent. Nothing was changed.".into()
            }
            RelayFailure::HubOffline { sent: true } => {
                format!("Your Mac is asleep or offline. {may_still_run}")
            }
            RelayFailure::NoAnswer { delivered: true, .. } => "Your Mac received the request but didn't answer in \
                 time. It may still have gone through, so check before trying again."
                .into(),
            RelayFailure::NoAnswer { delivered: false, sent: false } => {
                "Your Mac didn't answer in time, and the request wasn't sent. Nothing was changed.".into()
            }
            RelayFailure::NoAnswer { delivered: false, sent: true } => {
                format!("Your Mac didn't answer in time. {may_still_run}")
            }
            RelayFailure::Silent { .. } => "Your Mac is online but isn't answering this computer. It may be \
                 busy, or it may have removed this computer. If it is awake, connect again with a new \
                 code from your phone."
                .into(),
            RelayFailure::Unreachable { why, sent } => {
                let reason = if why.is_empty() { "PrinterPilot can't be reached." } else { why.as_str() };
                if *sent {
                    format!("{reason} Your request had already been sent. It may still go through when your Mac wakes. Check before trying again.")
                } else if why.is_empty() {
                    format!("{reason} Check your internet connection.")
                } else {
                    reason.to_string()
                }
            }
        }
    }
}

#[derive(Debug, Clone, Copy)]
pub struct Timing {
    /// A backstop beyond `offline_grace`, so the sleeping-Mac verdict gets to run first.
    pub request_timeout: Duration,
    /// After the relay says the hub is not connected, how long to wait for it to return. Thirty seconds, the
    /// user's number from the phone: a short grace reaches the WRONG verdict more often, because the Mac
    /// wakes a moment later while the relay still holds the request.
    pub offline_grace: Duration,
    pub reconnect_pause: Duration,
    /// Room added beyond the grace so the sleeping-Mac verdict runs before the deadline. A knob
    /// only so tests need not wait it out; production keeps five seconds.
    pub settle_margin: Duration,
}

impl Default for Timing {
    fn default() -> Timing {
        Timing {
            request_timeout: Duration::from_secs(40),
            offline_grace: Duration::from_secs(30),
            reconnect_pause: Duration::from_secs(1),
            settle_margin: Duration::from_secs(5),
        }
    }
}

#[derive(Debug, Clone, PartialEq)]
pub struct RelayResponse {
    pub status: u16,
    /// The JSON body exactly as the hub produced it (`Null` when it had none).
    pub body: Value,
}

pub struct RelayClient {
    identity: std::sync::Arc<RelayIdentity>,
    hub: PairedHub,
    timing: Timing,
}

/// 26 characters of Crockford base32: 48 bits of millisecond time then 80 random bits. The relay
/// caps `mid` at 64 and the hub caps an id at 64.
pub fn ulid() -> String {
    use rand::RngCore;
    const A: &[u8; 32] = b"0123456789ABCDEFGHJKMNPQRSTVWXYZ";
    let mut ms = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_millis() as u64)
        .unwrap_or(0);
    let mut out = [b'0'; 26];
    for i in (0..10).rev() {
        out[i] = A[(ms & 31) as usize];
        ms >>= 5;
    }
    let mut rnd = [0u8; 10];
    rand::rngs::OsRng.fill_bytes(&mut rnd);
    for (i, b) in rnd.iter().enumerate() {
        out[10 + i] = A[(*b & 31) as usize];
    }
    String::from_utf8(out.to_vec()).unwrap()
}

impl RelayClient {
    pub fn new(identity: std::sync::Arc<RelayIdentity>, hub: PairedHub) -> RelayClient {
        RelayClient { identity, hub, timing: Timing::default() }
    }

    pub fn with_timing(mut self, timing: Timing) -> RelayClient {
        self.timing = timing;
        self
    }

    /// Wait `wait` for each answer. For a call the hub may spend minutes on; see `Hub::patient`. Never below the grace
    /// the sleeping-Mac verdict needs (`request` enforces that itself).
    pub fn with_request_timeout(mut self, wait: Duration) -> RelayClient {
        self.timing.request_timeout = wait;
        self
    }

    pub fn request_timeout(&self) -> Duration {
        self.timing.request_timeout
    }

    pub fn relay_url(&self) -> &str {
        &self.hub.relay_url
    }

    fn seal(&self, frame: &Value, mid: Option<&str>) -> Option<Value> {
        let (nonce, ct) =
            crypto::seal_b64(frame.to_string().as_bytes(), self.identity.box_secret(), &self.hub.hub_box).ok()?;
        let mut env = json!({
            "type": "envelope", "to": self.hub.hub_routing, "nonce_b64": nonce, "ciphertext_b64": ct,
        });
        if let Some(m) = mid {
            env["mid"] = json!(m);
        }
        Some(env)
    }

    /// One request through the hub's API. The SAME id is sent again if the socket dies in the
    /// middle, and the hub answers a repeated non-GET id with the first call's answer rather than
    /// running it twice.
    pub async fn request(
        &self,
        method: &str,
        path: &str,
        query: &[(String, String)],
        body: Option<Value>,
    ) -> Result<RelayResponse, RelayFailure> {
        let id = ulid();
        let q: Value = if query.is_empty() {
            Value::Null
        } else {
            Value::Object(query.iter().map(|(k, v)| (k.clone(), json!(v))).collect())
        };
        let frame = json!({
            "k": "req", "id": id, "method": method, "path": path, "query": q,
            "body": body.unwrap_or(Value::Null),
        });
        let Some(env) = self.seal(&frame, Some(&id)) else {
            return Err(RelayFailure::Unreachable {
                why: "This computer could not seal the request. Pair it with your Mac again.".into(),
                sent: false,
            });
        };

        // The caller cannot undercut the grace: a verdict has to be able to run its full length.
        let deadline = Instant::now() + self.timing.request_timeout.max(self.timing.offline_grace + self.timing.settle_margin);
        let mut sent = false;
        let mut delivered = false;
        let mut offline_since: Option<Instant> = None;
        let mut saw_offline = false;
        let mut last_error = String::new();

        loop {
            if Instant::now() >= deadline {
                return Err(self.give_up(None, sent, delivered, saw_offline, &last_error, &id).await);
            }
            let connecting = timeout_at(deadline.into(), link::connect(&self.hub.relay_url, &self.identity)).await;
            let mut sock = match connecting {
                Err(_) => return Err(self.give_up(None, sent, delivered, saw_offline, &last_error, &id).await),
                Ok(Err(LinkError::Refused(m))) => {
                    // A refusal is the relay's answer, not a drop; trying again will not change it.
                    return Err(RelayFailure::Unreachable { why: m, sent });
                }
                Ok(Err(e)) => {
                    last_error = e.message();
                    tokio::time::sleep(self.timing.reconnect_pause).await;
                    continue;
                }
                Ok(Ok(s)) => s,
            };

            if sock.send(&env).await.is_err() {
                last_error = LinkError::Closed.message();
                continue;
            }
            sent = true;

            // Read until the answer, the end of the grace, or the socket dying.
            let answer = loop {
                let wake = match offline_since {
                    Some(t) if !delivered => (t + self.timing.offline_grace).min(deadline),
                    _ => deadline,
                };
                match timeout_at(wake.into(), sock.recv()).await {
                    Err(_) => {
                        if matches!(offline_since, Some(t) if !delivered && Instant::now() >= t + self.timing.offline_grace)
                        {
                            return Err(self.give_up(Some(&mut sock), sent, delivered, saw_offline, &last_error, &id).await.as_offline(sent));
                        }
                        return Err(self.give_up(Some(&mut sock), sent, delivered, saw_offline, &last_error, &id).await);
                    }
                    Ok(Err(_)) => {
                        last_error = LinkError::Closed.message();
                        break None;
                    }
                    Ok(Ok(f)) => {
                        if let Some(a) = self.handle(&mut sock, &f, &id, &mut delivered, &mut offline_since, &mut saw_offline, &mut last_error).await {
                            break Some(a);
                        }
                    }
                }
            };
            match answer {
                Some(r) => {
                    sock.close().await;
                    return Ok(r);
                }
                None => {
                    tokio::time::sleep(self.timing.reconnect_pause).await;
                    continue;
                }
            }
        }
    }

    async fn handle(
        &self,
        sock: &mut Socket,
        f: &Value,
        id: &str,
        delivered: &mut bool,
        offline_since: &mut Option<Instant>,
        saw_offline: &mut bool,
        last_error: &mut String,
    ) -> Option<RelayResponse> {
        match f.get("type").and_then(|t| t.as_str())? {
            "relay-ack" => {
                if f.get("hop").and_then(|h| h.as_str()) == Some("peer") && f.get("mid").and_then(|m| m.as_str()) == Some(id) {
                    *delivered = true;
                    *offline_since = None;
                }
                None
            }
            "peer-offline" => {
                offline_since.get_or_insert_with(Instant::now);
                *saw_offline = true;
                None
            }
            "error" => {
                *last_error = f
                    .get("reason")
                    .and_then(|r| r.as_str())
                    .unwrap_or("The relay reported an error.")
                    .to_string();
                None
            }
            "envelope" => {
                if f.get("from").and_then(|v| v.as_str()) != Some(self.hub.hub_routing.as_str())
                    || f.get("unsealed").and_then(|v| v.as_bool()) == Some(true)
                {
                    return None;
                }
                let plain = crypto::open_b64(
                    f.get("nonce_b64")?.as_str()?,
                    f.get("ciphertext_b64")?.as_str()?,
                    self.identity.box_secret(),
                    &self.hub.hub_box,
                )
                .ok()?;
                let inner: Value = serde_json::from_slice(&plain).ok()?;
                *offline_since = None; // the hub is plainly alive
                // The peer hop of the relay's two-hop ack, for EVERY message it carried, including
                // one we are not waiting for: without it the relay re-offers that frame.
                if let Some(mid) = f.get("mid").and_then(|m| m.as_str()).filter(|m| !m.is_empty()) {
                    let _ = sock
                        .send(&json!({"type": "relay-ack", "to": self.hub.hub_routing, "mid": mid, "hop": "peer"}))
                        .await;
                }
                if inner.get("k").and_then(|k| k.as_str()) == Some("res")
                    && inner.get("id").and_then(|i| i.as_str()) == Some(id)
                {
                    let status = inner.get("status").and_then(|s| s.as_u64())? as u16;
                    return Some(RelayResponse { status, body: inner.get("body").cloned().unwrap_or(Value::Null) });
                }
                None
            }
            _ => None, // withdraw echoes and unknown future controls: ignored, as the relay's notes require
        }
    }

    /// End a request that got no answer: ask the relay to drop its parked copy, and say what is true.
    async fn give_up(
        &self,
        sock: Option<&mut Socket>,
        sent: bool,
        delivered: bool,
        saw_offline: bool,
        last_error: &str,
        id: &str,
    ) -> RelayFailure {
        if sent {
            if let Some(s) = sock {
                let _ = s.send(&json!({"type": "withdraw", "to": self.hub.hub_routing, "mid": id})).await;
                s.close().await;
            }
        }
        // Connected, sent, never acknowledged, never told the hub was away, and no trouble with the
        // relay itself: the one shape a removed computer produces. Any relay trouble (`last_error`)
        // or an away hint means it is NOT this, and falls through to the older, vaguer answers.
        if sent && !delivered && !saw_offline && last_error.is_empty() {
            RelayFailure::Silent { sent }
        } else if last_error.is_empty() || delivered {
            RelayFailure::NoAnswer { delivered, sent }
        } else {
            RelayFailure::Unreachable { why: last_error.to_string(), sent }
        }
    }
}

impl RelayFailure {
    /// The grace ran out with the relay still saying the hub was gone: a sleeping Mac, not a slow one.
    fn as_offline(self, sent: bool) -> RelayFailure {
        match self {
            RelayFailure::NoAnswer { delivered: false, .. } | RelayFailure::Unreachable { .. } => {
                RelayFailure::HubOffline { sent }
            }
            other => other,
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_request_id_is_26_crockford_characters_that_start_with_the_time() {
        let a = ulid();
        assert_eq!(a.len(), 26);
        assert!(a.chars().all(|c| "0123456789ABCDEFGHJKMNPQRSTVWXYZ".contains(c)), "{a}");
        assert!(!a.starts_with("0000000000"), "the first ten characters are the time: {a}");
        assert_ne!(a, ulid(), "two ids must differ");
    }
}
