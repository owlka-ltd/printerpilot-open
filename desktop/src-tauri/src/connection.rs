//! SETTINGS > CONNECTION: how this computer reaches the hub, a test that it answers, and (when it is reached through the
//! relay) forgetting it. The phone's `ConnectionSettingsView` ("Test connection", "Forget this Mac"), in this app's terms:
//!
//! * On the hub's own computer the app pairs itself by writing its own token, so there is nothing to forget: it would
//!   simply pair again. Forget is not offered there.
//! * Through the relay, forgetting removes this computer's saved pairing ONLY. Your Mac and its other devices are not
//!   changed, and connecting again takes a new twelve-character code from the phone. It is reversible by that code.
//!
//! THREAT MODEL: accidents. Forgetting by mistake (asked first, and said what it does), a test that claims more than it
//! checked.

use serde::Serialize;
use serde_json::Value;

#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct ConnectionView {
    /// How this computer reaches the hub, in a sentence.
    pub how: String,
    pub test_label: &'static str,
    /// Only through the relay: on the hub's own computer the app pairs itself again at once.
    pub can_forget: bool,
    pub forget_label: &'static str,
    pub forget_question: &'static str,
    pub forget_detail: &'static str,
    pub forget_yes: &'static str,
    pub forget_no: &'static str,
}

pub const ON_THIS_COMPUTER: &str = "Paired with the PrinterPilot hub on this computer. Nothing to sign in to.";
pub const THROUGH_RELAY: &str = "Connected to your Mac through PrinterPilot, with the code from your phone.";
pub const FORGET_QUESTION: &str = "Forget your Mac on this computer?";
pub const FORGET_DETAIL: &str = "This computer stops connecting to your Mac. Your Mac, your phone and your printers are not changed. To connect again, show a new code in PrinterPilot on your phone and type it here.";

pub fn view(via_relay: bool) -> ConnectionView {
    ConnectionView {
        how: if via_relay { THROUGH_RELAY } else { ON_THIS_COMPUTER }.to_string(),
        test_label: "Test connection",
        can_forget: via_relay,
        forget_label: "Forget your Mac",
        forget_question: FORGET_QUESTION,
        forget_detail: FORGET_DETAIL,
        forget_yes: "Forget it",
        forget_no: "Keep it",
    }
}

/// What "Test connection" found, in a sentence. It asks the hub's health route and nothing else, so it says only that
/// the hub answered, not that every printer is fine.
#[derive(Debug, Clone, PartialEq, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct TestResult {
    pub ok: bool,
    pub line: String,
}

pub fn test_result(answer: Result<Value, String>) -> TestResult {
    match answer {
        Ok(v) => {
            let version = v.get("version").and_then(|x| x.as_str()).filter(|s| !s.is_empty());
            let mut line = match version {
                Some(ver) => format!("Your Mac answered. Its PrinterPilot hub is version {ver}."),
                None => "Your Mac answered.".to_string(),
            };
            // The phone's two extra sentences (`ConnectionSettingsView.test`): the recording state, and the kill switch.
            // Both are read from the same health answer; neither is guessed when the hub does not say.
            if let Some(r) = v.get("recorder") {
                if let Some(free) = r.get("free_gb").and_then(|f| f.as_f64()) {
                    let writing = r.get("writing").and_then(|w| w.as_bool()).unwrap_or(false);
                    line.push_str(&format!(
                        " Recorder {}, {} GB free.",
                        if writing { "is writing" } else { "is stopped" },
                        free as i64
                    ));
                }
            }
            if v.get("kill_switch").and_then(|k| k.as_bool()).unwrap_or(false) {
                line.push_str(" The kill switch is on, so controls are off.");
            }
            TestResult { ok: true, line }
        }
        Err(why) => TestResult { ok: false, line: format!("Your Mac did not answer. {why}") },
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn forget_is_offered_only_through_the_relay_and_says_what_it_does_and_does_not_change() {
        let here = view(false);
        assert!(!here.can_forget, "on the hub's own computer the app would only pair itself again");
        assert_eq!(here.how, ON_THIS_COMPUTER);
        let away = view(true);
        assert!(away.can_forget);
        assert_eq!(away.how, THROUGH_RELAY);
        assert!(away.forget_detail.contains("are not changed") && away.forget_detail.contains("new code"));
        for w in [ON_THIS_COMPUTER, THROUGH_RELAY, FORGET_QUESTION, FORGET_DETAIL] {
            assert!(!w.contains("this Mac"), "{w}");
        }
    }

    #[test]
    fn a_test_reports_the_recorder_and_the_kill_switch_in_the_phones_words() {
        let t = test_result(Ok(json!({"version": "2.4.1", "recorder": {"writing": true, "free_gb": 41.9}, "kill_switch": true})));
        assert_eq!(
            t.line,
            "Your Mac answered. Its PrinterPilot hub is version 2.4.1. Recorder is writing, 41 GB free. The kill switch is on, so controls are off."
        );
        let stopped = test_result(Ok(json!({"recorder": {"writing": false, "free_gb": 3.0}, "kill_switch": false})));
        assert_eq!(stopped.line, "Your Mac answered. Recorder is stopped, 3 GB free.");
        // The hub does not say how much room is left: nothing is claimed.
        assert_eq!(test_result(Ok(json!({"recorder": {"writing": true}}))).line, "Your Mac answered.");
    }

    #[test]
    fn a_test_says_only_what_it_checked() {
        assert_eq!(test_result(Ok(json!({"version": "2.4.1"}))).line, "Your Mac answered. Its PrinterPilot hub is version 2.4.1.");
        assert_eq!(test_result(Ok(json!({}))), TestResult { ok: true, line: "Your Mac answered.".into() });
        let bad = test_result(Err("Your Mac is asleep or offline.".into()));
        assert!(!bad.ok);
        assert_eq!(bad.line, "Your Mac did not answer. Your Mac is asleep or offline.");
    }
}
