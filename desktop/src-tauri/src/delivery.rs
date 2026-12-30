//! "SENDING…" ALWAYS ENDS AS ONE OF THREE PLAIN RESULTS: Done, Refused, or Can't
//! tell. And when the hub itself cannot be reached: "Not connected. Pause was not sent." Nothing is queued silently.
//!
//! The command paths (`printer_command`, `needs_you_act`) answer with the hub's outcome or an error SENTENCE. This file
//! is the one place that sorts those sentences into the two failures the screen must tell apart:
//! * `NotSent`: the request provably never reached the hub (nothing listening, no token, the relay said it was not
//!   sent, or the hub refused this computer outright). Saying "not sent" is then the truth.
//! * `CantTell`: anything else. A timeout, a relay that delivered and heard nothing back, a broken connection after the
//!   request went: it MAY have gone through, so the screen offers "Ask the printer again" (a read) and never resends.
//!
//! Anything this file does not recognise is `CantTell`, never `NotSent`: wrongly saying "not sent" invites a second
//! press of Stop on a printer that already stopped, which is the error to avoid.
//!
//! THREAT MODEL: accidents (an honest-looking "not sent" that was sent). It sends nothing itself.

use serde::Serialize;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "camelCase")]
pub enum Failure {
    NotSent,
    CantTell,
}

/// What the screen gets from a press: the hub's outcome, or which kind of failure, with the sentence.
#[derive(Debug, Clone, Serialize)]
#[serde(tag = "kind", rename_all = "camelCase")]
pub enum Delivered<T: Serialize> {
    Answered { outcome: T },
    NotSent { message: String },
    CantTell { message: String },
}

fn not_sent_sentences() -> Vec<String> {
    vec![
        crate::hub::HubError::NotRunning.to_string(),
        crate::hub::HubError::NotPaired.to_string(),
        "Not connected to the hub.".to_string(),
        "The app did not know what state the printer was in, so nothing was sent.".to_string(),
    ]
}

pub fn classify(message: &str) -> Failure {
    let m = message.trim();
    if not_sent_sentences().iter().any(|s| s == m) {
        return Failure::NotSent;
    }
    // The relay's own words when it knows the request never left (`RelayFailure::message`, `sent: false`).
    if m.contains("wasn't sent") || m.contains("was not sent") || m.contains("nothing was sent") {
        return Failure::NotSent;
    }
    // Unreachable before anything went (`RelayFailure::Unreachable { sent: false }` with no reason of its own).
    if m.ends_with("Check your internet connection.") && !m.contains("already been sent") {
        return Failure::NotSent;
    }
    Failure::CantTell
}

pub fn deliver<T: Serialize>(r: Result<T, String>) -> Delivered<T> {
    match r {
        Ok(outcome) => Delivered::Answered { outcome },
        Err(message) => match classify(&message) {
            Failure::NotSent => Delivered::NotSent { message },
            Failure::CantTell => Delivered::CantTell { message },
        },
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn nothing_listening_is_not_sent() {
        assert_eq!(classify(&crate::hub::HubError::NotRunning.to_string()), Failure::NotSent);
        assert_eq!(classify(&crate::hub::HubError::NotPaired.to_string()), Failure::NotSent);
        assert_eq!(classify("Not connected to the hub."), Failure::NotSent);
    }

    #[test]
    fn the_relay_saying_it_never_left_is_not_sent() {
        let m = crate::relay::client::RelayFailure::HubOffline { sent: false }.message();
        assert_eq!(classify(&m), Failure::NotSent, "{m}");
        let m = crate::relay::client::RelayFailure::NoAnswer { delivered: false, sent: false }.message();
        assert_eq!(classify(&m), Failure::NotSent, "{m}");
        let m = crate::relay::client::RelayFailure::Unreachable { why: String::new(), sent: false }.message();
        assert_eq!(classify(&m), Failure::NotSent, "{m}");
    }

    #[test]
    fn a_request_that_may_have_gone_is_cant_tell() {
        for m in [
            crate::hub::NO_ANSWER_IN_TIME.to_string(),
            crate::hub::COULD_NOT_REACH.to_string(),
            crate::relay::client::RelayFailure::NoAnswer { delivered: true, sent: true }.message(),
            crate::relay::client::RelayFailure::HubOffline { sent: true }.message(),
            crate::relay::client::RelayFailure::Silent { sent: true }.message(),
            crate::relay::client::RelayFailure::Unreachable { why: String::new(), sent: true }.message(),
            "Something nobody wrote down.".to_string(),
        ] {
            assert_eq!(classify(&m), Failure::CantTell, "{m}");
        }
    }

    #[test]
    fn an_answer_passes_through_and_failures_are_tagged() {
        let v = serde_json::to_value(deliver::<u8>(Ok(3))).unwrap();
        assert_eq!(v, serde_json::json!({"kind": "answered", "outcome": 3}));
        let v = serde_json::to_value(deliver::<u8>(Err("Not connected to the hub.".into()))).unwrap();
        assert_eq!(v["kind"], "notSent");
        let v = serde_json::to_value(deliver::<u8>(Err(crate::hub::NO_ANSWER_IN_TIME.into()))).unwrap();
        assert_eq!(v["kind"], "cantTell");
    }
}
