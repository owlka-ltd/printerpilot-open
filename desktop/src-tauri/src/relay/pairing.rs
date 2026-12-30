//! Pairing this computer with a hub through the relay. The wire shape is the hub's
//! `_on_pair_attempt` and the phone's `RelayPairing.pair`: ONE envelope whose ciphertext is
//! `our_box_pubkey(32) || sealed body`, sealed to the hub's box key, carrying the one-time secret
//! from the code. The hub answers `pair-ok` or `pair-refused`, sealed. The relay sees our public
//! box key and nothing else.
//!
//! ONLY THE CODE'S SECRET IS EVER SENT. The hub also has a pairing-by-account door, which takes a
//! signed-in identity; this app does not use it and `hub::tests::this_app_never_calls_the_hubs_sign_in_route`
//! fails the build if it ever does.

use base64::engine::general_purpose::STANDARD;
use base64::Engine;
use serde_json::{json, Value};
use std::time::{Duration, Instant};
use tokio::time::timeout;

use super::crypto;
use super::identity::RelayIdentity;
use super::link::{self, LinkError};
use super::paircode::PairingPayload;
use super::store::PairedHub;

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum PairingError {
    BadPayload,
    /// The hub said no, in its own words.
    Refused(String),
    NoAnswer,
    Link(String),
}

impl PairingError {
    pub fn message(&self) -> String {
        match self {
            PairingError::BadPayload => "That pairing code isn't one this app recognises.".into(),
            PairingError::Refused(m) | PairingError::Link(m) => m.clone(),
            PairingError::NoAnswer => {
                "Your Mac didn't answer. Check it is on, awake and online, then try again.".into()
            }
        }
    }
}

#[derive(Debug, Clone, Copy)]
pub struct Timing {
    pub timeout: Duration,
    pub resend_every: Duration,
}

impl Default for Timing {
    fn default() -> Timing {
        Timing { timeout: Duration::from_secs(20), resend_every: Duration::from_secs(5) }
    }
}

/// The frame that goes out, as its own function so a test can read the real bytes.
pub fn pair_envelope(
    payload: &PairingPayload,
    identity: &RelayIdentity,
    label: &str,
) -> Result<Value, PairingError> {
    let hub_box = STANDARD.decode(&payload.hub_box).map_err(|_| PairingError::BadPayload)?;
    let body = json!({
        "k": "pair",
        "routing": identity.routing_public_b64(),
        "label": label,
        "secret": payload.secret,
    });
    let (nonce, ct) = crypto::seal(body.to_string().as_bytes(), identity.box_secret(), &hub_box, None)
        .map_err(|_| PairingError::BadPayload)?;
    let mut blob = STANDARD.decode(identity.box_public_b64()).map_err(|_| PairingError::BadPayload)?;
    blob.extend_from_slice(&ct);
    Ok(json!({
        "type": "envelope",
        "to": payload.hub_routing,
        "nonce_b64": STANDARD.encode(nonce),
        "ciphertext_b64": STANDARD.encode(blob),
    }))
}

/// Connects, pairs, and returns the record to save. NOTHING is saved here, and nothing should be
/// saved on any failure: the caller saves only what this returns.
pub async fn pair(
    payload: &PairingPayload,
    identity: &RelayIdentity,
    label: &str,
    timing: Timing,
) -> Result<PairedHub, PairingError> {
    // Validate the payload before opening a socket; the frame actually sent is sealed afresh below.
    pair_envelope(payload, identity, label)?;
    let mut sock = link::connect(&payload.relay_url, identity).await.map_err(|e| match e {
        LinkError::Unreachable | LinkError::TimedOut => {
            PairingError::Link("Can't reach the PrinterPilot relay. Check your internet connection.".into())
        }
        other => PairingError::Link(other.message()),
    })?;

    let started = Instant::now();
    let mut result = Err(PairingError::NoAnswer);
    // The relay does not park a frame with no `mid`, so a pairing sent while the hub is briefly
    // away is simply lost. The hub treats a repeat from an already-paired machine as "say pair-ok
    // again", so repeating is safe -- but each repeat is a FRESH seal, as on the phone.
    let mut next_send = Instant::now();
    loop {
        if Instant::now() >= next_send {
            let again = pair_envelope(payload, identity, label)?;
            if sock.send(&again).await.is_err() {
                result = Err(PairingError::Link(
                    "The connection to the relay dropped while pairing. Try again.".into(),
                ));
                break;
            }
            next_send = Instant::now() + timing.resend_every;
        }
        let left = timing.timeout.saturating_sub(started.elapsed());
        if left.is_zero() {
            break;
        }
        let wait = left.min(next_send.saturating_duration_since(Instant::now()).max(Duration::from_millis(1)));
        let frame = match timeout(wait, sock.recv()).await {
            Err(_) => continue, // a resend or the deadline is due
            Ok(Err(_)) => {
                result = Err(PairingError::Link(
                    "The connection to the relay dropped while pairing. Try again.".into(),
                ));
                break;
            }
            Ok(Ok(f)) => f,
        };
        if frame.get("type").and_then(|t| t.as_str()) != Some("envelope")
            || frame.get("from").and_then(|f| f.as_str()) != Some(payload.hub_routing.as_str())
        {
            continue;
        }
        let (Some(n), Some(c)) = (
            frame.get("nonce_b64").and_then(|v| v.as_str()),
            frame.get("ciphertext_b64").and_then(|v| v.as_str()),
        ) else {
            continue;
        };
        let Ok(plain) = crypto::open_b64(n, c, identity.box_secret(), &payload.hub_box) else { continue };
        let Ok(inner) = serde_json::from_slice::<Value>(&plain) else { continue };
        match inner.get("k").and_then(|k| k.as_str()) {
            Some("pair-ok") => {
                result = Ok(());
                break;
            }
            Some("pair-refused") => {
                let reason = inner
                    .get("reason")
                    .and_then(|r| r.as_str())
                    .unwrap_or("That pairing code is wrong or has expired.");
                let fix = inner.get("fix").and_then(|r| r.as_str()).unwrap_or("");
                result = Err(PairingError::Refused(if fix.is_empty() {
                    reason.to_string()
                } else {
                    format!("{reason} {fix}")
                }));
                break;
            }
            _ => continue,
        }
    }
    sock.close().await;
    result?;
    Ok(PairedHub {
        relay_url: payload.relay_url.clone(),
        hub_routing: payload.hub_routing.clone(),
        hub_box: payload.hub_box.clone(),
        phone_routing: identity.routing_public_b64(),
    })
}
