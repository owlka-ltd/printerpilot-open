//! The twelve-character pairing code, the desktop's half. Ported from the phone's `PairCode.swift`
//! (itself ported from the reference app's `pair_code.rs`; the hub's half is `relay_pair_code.py`):
//! the same alphabet, the same normalisation, the same `/pair-code/lookup` route.
//!
//! The relay maps a code to a deeplink and never decides who may pair; the hub still checks the
//! one-time secret inside it. A code is a thing someone READS OUT AND TYPES ONCE. It is not a
//! sign-in: it names no account and proves nothing about who is typing it, which is exactly why
//! the hub makes the secret inside it work once, for fifteen minutes.

use base64::engine::general_purpose::STANDARD;
use base64::Engine;
use std::time::Duration;

/// PrinterPilot's own relay, NOT Owlka's: the same trap `PairCode.swift` records. Owlka's relay and
/// PrinterPilot's are two services with two databases on one box, so a code registered on one
/// cannot be found on the other. `the_default_relay_is_the_one_the_phone_and_the_hub_use` reads
/// the phone's source and the hub's launch plist and fails if any of the three disagree.
pub const DEFAULT_RELAY_URL: &str = "https://relay.example.com";

pub const ALPHABET: &str = "ABCDEFGHJKMNPQRSTUVWXYZ23456789";
pub const LENGTH: usize = 12;

/// Strip spaces and hyphens, upper-case: what the relay does, so a pasted `abcd-efgh-jkmn` works.
pub fn normalize(raw: &str) -> String {
    raw.chars().filter(|c| !c.is_whitespace() && *c != '-').collect::<String>().to_uppercase()
}

pub fn is_well_formed(normalized: &str) -> bool {
    normalized.chars().count() == LENGTH && normalized.chars().all(|c| ALPHABET.contains(c))
}

/// What the relay's deeplink carries: the hub's two PUBLIC keys, the relay it uses, and the
/// one-time secret.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct PairingPayload {
    pub relay_url: String,
    pub hub_routing: String,
    pub hub_box: String,
    pub secret: String,
}

fn is_key(b64: &str) -> bool {
    STANDARD.decode(b64).map(|b| b.len() == 32).unwrap_or(false)
}

/// `printerpilot://pair?desktop=<routing>&desktop_box=<box>&relay=<url>&secret=<one-time secret>`
pub fn payload_from_deeplink(text: &str) -> Option<PairingPayload> {
    let u = url::Url::parse(text).ok()?;
    if u.scheme() != "printerpilot" || u.host_str() != Some("pair") {
        return None;
    }
    let q = |name: &str| u.query_pairs().find(|(k, _)| k == name).map(|(_, v)| v.into_owned());
    let (hub, bx, relay, secret) = (q("desktop")?, q("desktop_box")?, q("relay")?, q("secret")?);
    let r = url::Url::parse(&relay).ok()?;
    if !matches!(r.scheme(), "https" | "http") || r.host_str().is_none() {
        return None;
    }
    if !is_key(&hub) || !is_key(&bx) || secret.is_empty() {
        return None;
    }
    Some(PairingPayload { relay_url: relay, hub_routing: hub, hub_box: bx, secret })
}

/// Plain English for every way the relay can say no.
pub fn message_for_status(status: u16, error: Option<&str>, retry_after: Option<u64>) -> String {
    match (status, error) {
        (400, _) => "That doesn't look like a PrinterPilot code. It has 12 letters and numbers.".into(),
        (404, _) => "That code isn't recognised. Check it, or ask for a new one.".into(),
        (410, Some("code_revoked")) => "That code was cancelled. Ask for a new one.".into(),
        (410, _) => "That code has expired. Ask for a new one.".into(),
        (429, _) => match retry_after {
            Some(s) if s > 0 => format!(
                "Too many tries. Wait {}, then try again.",
                if s < 90 { format!("{s} seconds") } else { format!("{} minutes", s / 60) }
            ),
            _ => "Too many tries. Wait a minute, then try again.".into(),
        },
        _ => format!("PrinterPilot couldn't look that code up ({status}). Try again in a moment."),
    }
}

/// Look a code up. Every failure is a sentence the customer can act on.
pub async fn lookup(raw: &str, relay: &str) -> Result<PairingPayload, String> {
    let code = normalize(raw);
    if !is_well_formed(&code) {
        return Err(message_for_status(400, None, None));
    }
    let http = reqwest::Client::builder()
        .timeout(Duration::from_secs(15))
        .build()
        .map_err(|e| e.to_string())?;
    let resp = http
        .post(format!("{}/pair-code/lookup", relay.trim_end_matches('/')))
        .json(&serde_json::json!({ "code": code }))
        .send()
        .await
        .map_err(|_| "Can't reach PrinterPilot. Check your internet connection and try again.".to_string())?;
    let status = resp.status().as_u16();
    let body: serde_json::Value = resp.json().await.unwrap_or(serde_json::Value::Null);
    if status != 200 {
        return Err(message_for_status(
            status,
            body.get("error").and_then(|e| e.as_str()),
            body.get("retry_after_secs").and_then(|e| e.as_u64()),
        ));
    }
    body.get("deeplink")
        .and_then(|l| l.as_str())
        .and_then(payload_from_deeplink)
        .ok_or_else(|| "That code led somewhere this version of PrinterPilot can't open.".to_string())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_pasted_code_is_normalised_the_way_the_relay_does() {
        assert_eq!(normalize(" abcd-efgh-jkmn\n"), "ABCDEFGHJKMN");
        assert!(is_well_formed("ABCDEFGHJKMN"));
    }

    /// The alphabet has no I, L, O, 0 or 1: a code read aloud or off a phone cannot be mistyped
    /// into another valid-looking one by those.
    #[test]
    fn the_confusable_characters_are_not_in_a_code() {
        for bad in ["ABCDEFGHJKMI", "ABCDEFGHJKML", "ABCDEFGHJKMO", "ABCDEFGHJKM0", "ABCDEFGHJKM1", "ABCDEFGHJKM", "ABCDEFGHJKMNP"] {
            assert!(!is_well_formed(bad), "{bad}");
        }
    }

    fn key(b: u8) -> String {
        STANDARD.encode([b; 32])
    }

    fn link(hub: &str, bx: &str, relay: &str, secret: &str) -> String {
        let enc = |v: &str| url::form_urlencoded::byte_serialize(v.as_bytes()).collect::<String>();
        format!(
            "printerpilot://pair?desktop={}&desktop_box={}&relay={}&secret={}",
            enc(hub),
            enc(bx),
            enc(relay),
            enc(secret)
        )
    }

    #[test]
    fn a_deeplink_gives_the_hubs_public_keys_and_the_secret() {
        let l = link(&key(1), &key(2), "http://127.0.0.1:9", "s3cret");
        let p = payload_from_deeplink(&l).unwrap();
        assert_eq!(p.hub_routing, key(1));
        assert_eq!(p.hub_box, key(2));
        assert_eq!(p.relay_url, "http://127.0.0.1:9");
        assert_eq!(p.secret, "s3cret");
    }

    #[test]
    fn a_deeplink_that_is_not_ours_or_is_incomplete_is_refused() {
        let good = link(&key(1), &key(2), "https://r.example", "s");
        assert!(payload_from_deeplink(&good).is_some());
        for bad in [
            good.replace("printerpilot://", "https://"),
            good.replace("//pair", "//other"),
            link(&key(1), "AAAA", "https://r.example", "s"),
            link("AAAA", &key(2), "https://r.example", "s"),
            link(&key(1), &key(2), "ftp://r.example", "s"),
            link(&key(1), &key(2), "https://r.example", ""),
            "printerpilot://pair?desktop=x".to_string(),
            "not a url".to_string(),
        ] {
            assert!(payload_from_deeplink(&bad).is_none(), "{bad}");
        }
    }

    #[test]
    fn every_way_the_relay_says_no_is_a_sentence_a_person_can_act_on() {
        assert!(message_for_status(404, None, None).contains("isn't recognised"));
        assert!(message_for_status(410, Some("code_revoked"), None).contains("cancelled"));
        assert!(message_for_status(410, None, None).contains("expired"));
        assert!(message_for_status(429, None, Some(30)).contains("30 seconds"));
        assert!(message_for_status(429, None, Some(300)).contains("5 minutes"));
        assert!(message_for_status(500, None, None).contains("500"));
    }

    /// THE TRAP `PairCode.swift` DOCUMENTS: the phone and the hub once disagreed about which relay
    /// a code lives on, so pair-by-code could not work and nobody noticed because the LAN path
    /// never touches the route. This reads the REAL phone source and the REAL hub launch plist.
    #[test]
    fn the_default_relay_is_the_one_the_phone_and_the_hub_use() {
        let root = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("..").join("..");
        let swift = std::fs::read_to_string(root.join("PrinterPilot/Hub/PairCode.swift")).unwrap();
        let phone = swift
            .lines()
            .find(|l| l.contains("static let defaultRelayURL"))
            .and_then(|l| l.split('"').nth(1))
            .expect("PairCode.swift no longer has defaultRelayURL where this test looks");
        assert_eq!(DEFAULT_RELAY_URL, phone, "the desktop and the phone look codes up on different relays");
        let plist =
            std::fs::read_to_string(root.join("hub/launchd/com.example.printerpilot-hub.plist")).unwrap();
        assert!(plist.contains(&format!("<string>{phone}</string>")), "the hub registers codes elsewhere");
    }
}
