//! SETTINGS on the desktop: the phone's Settings screen (`SettingsHomeView`), minus what has no meaning on a computer,
//! and minus everything that would ask the customer for an API key.
//!
//! | Route | Used for |
//! | --- | --- |
//! | `GET /v1/llm/providers` | which AI helpers the hub has, and whether this Mac's Claude works with no key |
//! | `GET /v1/llm/claude/accounts` | which Claude sign-in is in use, by email, in the hub's own words |
//! | `PUT /v1/llm/providers/{id}` | switch the subscription Claude on, change its model, or make it the one in use |
//! | `POST /v1/llm/probe/{id}` | "Test it" |
//! | `DELETE /v1/llm/providers/{id}` | remove a helper (and any key the hub holds for it), after a confirmation |
//! | `POST /v1/llm/claude/login/start` / `complete` / `use` | sign in to Claude, the Owlka way: open the page, paste the code |
//! | `POST /v1/relay/pairing-code` | "Pair a phone": a 12-character code the phone types |
//!
//! THE AI HELPERS ARE SUBSCRIPTION ONLY, AND THAT IS A HARD RULE, NOT A GAP. The user: no Anthropic API key use, and never ask a
//! customer for an API key. The phone still has a paste-your-key field for three providers (`AIHelpersView`, `apiKeyCard`); that
//! is deliberately NOT ported. On this app:
//!
//! * the body of the save is built by `save_body`, which has no key parameter and so cannot carry one;
//! * a helper that needs a key is shown READ-ONLY (its state, and Remove), never with a field, never made the one in
//!   use from here (`can_change` is false for it, and the commands refuse it);
//! * a source-scan test (`lib.rs`, `the_desktop_never_asks_for_an_ai_key`) fails the build if a key field or the
//!   key-billing sign-up pages appear anywhere in the app.
//!
//! NOTHING HERE IS GATED ON AN ACCOUNT. The desktop pairs itself with no sign-in (`enrol.rs`, `relay/`); the phone's
//! "Your account" card (Sign in with Apple, Delete my account) belongs to the phone's own sign-in and is not ported.
//!
//! THREAT MODEL: accidents -- a customer led into pasting a key, a screen that says Claude is set up when it is not,
//! a pairing code that is anything but the one the hub made. Not a hostile hub.

use serde::Serialize;
use serde_json::{json, Value};

fn s(v: &Value, k: &str) -> Option<String> {
    v.get(k).and_then(|x| x.as_str()).map(str::to_string)
}

fn b(v: &Value, k: &str) -> Option<bool> {
    v.get(k).and_then(|x| x.as_bool())
}

/// The subscription route's id on the hub (`llm/config.py`).
pub const SUBSCRIPTION_ID: &str = "claude";

/// `KnownAIHelper`: the names the phone gives the hub's ids. Only the subscription one is ever offered to SET UP here;
/// the others appear only if the hub already has them, read-only.
fn known(id: &str) -> Option<(&'static str, &'static str, &'static str)> {
    match id {
        "claude" => Some(("Claude", "On your Mac's own subscription", "sonnet")),
        "anthropic" => Some(("Claude (billed to a key)", "Anthropic", "claude-sonnet-5-5")),
        "openai" => Some(("ChatGPT", "OpenAI", "gpt-4o")),
        "gemini" => Some(("Gemini", "Google", "gemini-2.5-pro")),
        _ => None,
    }
}

#[derive(Debug, Clone, Copy, Serialize, PartialEq, Eq)]
#[serde(rename_all = "camelCase")]
pub enum HelperState {
    NotSetUp,
    NeedsKey,
    SwitchedOff,
    Ready,
    InUse,
}

impl HelperState {
    pub fn text(self) -> &'static str {
        match self {
            HelperState::NotSetUp => "Not set up",
            HelperState::NeedsKey => "Needs a key",
            HelperState::SwitchedOff => "Switched off",
            HelperState::Ready => "Ready",
            HelperState::InUse => "In use",
        }
    }
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct HelperRow {
    pub id: String,
    pub name: String,
    pub company: String,
    pub model: String,
    pub state: HelperState,
    pub status_text: &'static str,
    pub explanation: String,
    pub set_up: bool,
    /// True only for a route that needs NO key. Only these can be switched on, changed or made the one in use here.
    pub can_change: bool,
    /// "Use Claude for PrinterPilot": offered when it is ready and not already in use.
    pub can_make_default: bool,
    /// "Test it": not while a key is required and missing (a test could only fail), never for a key-billed row.
    pub can_test: bool,
    /// The subscription route's own button ("Switch Claude on" / "Save changes").
    pub save_label: &'static str,
    /// Set when this Mac cannot use the subscription Claude, in the hub's words (what is wrong, and the fix).
    pub fix: Option<String>,
}

/// `AIHelpersModel.row`: ask the HUB whether a key is needed; a missing `needs_key` means an older hub, which needed one.
fn state_of(p: Option<&Value>) -> HelperState {
    match p {
        None => HelperState::NotSetUp,
        Some(p) => {
            if !b(p, "enabled").unwrap_or(false) {
                HelperState::SwitchedOff
            } else if !b(p, "has_key").unwrap_or(false)
                && b(p, "needs_key").unwrap_or(true)
                && !p.get("capabilities").and_then(|c| b(c, "local")).unwrap_or(false)
            {
                HelperState::NeedsKey
            } else if b(p, "is_default").unwrap_or(false) {
                HelperState::InUse
            } else {
                HelperState::Ready
            }
        }
    }
}

/// `AIHelperDetailView.wantsAKey`: the hub's answer first; for a row with no hub record, only the subscription one is
/// known not to.
fn wants_a_key(id: &str, p: Option<&Value>) -> bool {
    match p.and_then(|p| b(p, "needs_key")) {
        Some(n) => n,
        None => id != SUBSCRIPTION_ID,
    }
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct Availability {
    pub usable: bool,
    pub reason: String,
    pub fix: String,
}

fn explanation(name: &str, state: HelperState, keyless: bool, mac: Option<&Availability>) -> String {
    if keyless {
        return match state {
            HelperState::NotSetUp => match mac {
                Some(c) if !c.usable => format!("{} {}", c.reason, c.fix),
                _ => "This uses Claude Code on the Mac that runs your hub, with no key and nothing to pay. It switches \
                      itself on as soon as that Mac has Claude Code signed in."
                    .into(),
            },
            HelperState::NeedsKey | HelperState::Ready => format!(
                "{name} is ready, using your own subscription on the Mac that runs your hub. PrinterPilot is using a \
                 different helper right now."
            ),
            HelperState::SwitchedOff => format!("{name} is switched off."),
            HelperState::InUse => format!(
                "PrinterPilot asks {name} when it needs help, using your own subscription on the Mac that runs your hub. \
                 No key, and nothing extra to pay."
            ),
        };
    }
    // A key-billed route the hub already has. This app shows it and can take it off; it never adds or changes a key.
    match state {
        HelperState::InUse => format!(
            "PrinterPilot asks {name} when it needs help. It uses a key saved on your Mac, and this app does not add or \
             change keys."
        ),
        HelperState::SwitchedOff => format!("{name} is set up on your Mac but switched off."),
        _ => format!("{name} is set up on your Mac with a key. This app does not add or change keys."),
    }
}

/// The rows: the subscription Claude first, always (it is the thing to set up), then every other helper the hub
/// ALREADY HAS, read-only. A key-billed company the hub does not have is not listed at all: listing it would be an
/// invitation to go and get a key.
pub fn rows(providers: &[Value], mac: Option<&Availability>) -> Vec<HelperRow> {
    let mut ids: Vec<String> = vec![SUBSCRIPTION_ID.into()];
    for p in providers {
        if let Some(id) = s(p, "id") {
            if !ids.contains(&id) {
                ids.push(id);
            }
        }
    }
    ids.into_iter()
        .map(|id| {
            let p = providers.iter().find(|p| s(p, "id").as_deref() == Some(id.as_str()));
            let state = state_of(p);
            let keyless = !wants_a_key(&id, p);
            let (name, company, fallback_model) = match known(&id) {
                Some((n, c, m)) => (n.to_string(), c.to_string(), m.to_string()),
                None => {
                    let mut c = id.chars();
                    let cap = c.next().map(|f| f.to_uppercase().collect::<String>() + c.as_str()).unwrap_or_default();
                    (cap, String::new(), p.and_then(|p| s(p, "model")).unwrap_or_default())
                }
            };
            let model = p
                .and_then(|p| s(p, "model"))
                .or_else(|| p.and_then(|p| s(p, "default_model")))
                .unwrap_or(fallback_model);
            HelperRow {
                explanation: explanation(&name, state, keyless, mac),
                can_change: keyless,
                can_make_default: keyless && state == HelperState::Ready,
                can_test: keyless && p.is_some() && state != HelperState::NeedsKey,
                save_label: if p.is_some() { "Save changes" } else { "Switch Claude on" },
                fix: (keyless && id == SUBSCRIPTION_ID).then(|| mac.filter(|c| !c.usable).map(|c| c.fix.clone())).flatten(),
                id,
                name,
                company,
                model,
                status_text: state.text(),
                state,
                set_up: p.is_some(),
            }
        })
        .collect()
}

/// `SettingsHomeView.aiSubtitle`. `InUse` COUNTS -- the first helper anyone sets up becomes the default and reports
/// `in use`, not `ready`, and leaving it out was the phone's own bug.
pub fn subtitle(rows: &[HelperRow]) -> String {
    let on: Vec<&str> =
        rows.iter().filter(|r| matches!(r.state, HelperState::Ready | HelperState::InUse)).map(|r| r.name.as_str()).collect();
    match on.len() {
        0 => "None set up yet".into(),
        1 => format!("{} is set up", on[0]),
        _ => format!("{} are set up", on.join(" and ")),
    }
}

/// THE ONLY BODY THIS APP SENDS TO `PUT /v1/llm/providers/{id}`. It has no key parameter, so no caller can put one in
/// it. `default: true` makes the helper the one in use (the phone's `makeDefault`, sent as `default`).
pub fn save_body(model: Option<&str>, make_default: bool) -> Value {
    let mut o = serde_json::Map::new();
    if let Some(m) = model {
        o.insert("model".into(), json!(m));
    }
    if make_default {
        o.insert("default".into(), json!(true));
    }
    Value::Object(o)
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct SignInRow {
    pub id: String,
    pub label: String,
    pub location: String,
    pub plan: Option<String>,
    pub in_use: bool,
    pub can_use: bool,
    pub can_sign_in: bool,
    pub unreadable: Option<&'static str>,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct ClaudeCard {
    pub headline: String,
    pub notice: Option<String>,
    pub sign_ins: Vec<SignInRow>,
}

/// `GET /v1/llm/claude/accounts`, as `ClaudeSignInCard` draws it. The hub writes every sentence.
pub fn claude_card(raw: &Value) -> Option<ClaudeCard> {
    let headline = s(raw, "headline")?;
    let installed = b(raw, "installed").unwrap_or(false);
    let sign_ins = if installed {
        raw.get("sign_ins")
            .and_then(|x| x.as_array())
            .map(|a| {
                a.iter()
                    .filter_map(|r| {
                        let signed_in = b(r, "signed_in").unwrap_or(false);
                        let in_use = b(r, "in_use").unwrap_or(false);
                        let readable = b(r, "readable").unwrap_or(true);
                        Some(SignInRow {
                            id: s(r, "id")?,
                            label: s(r, "label").unwrap_or_default(),
                            location: s(r, "where").unwrap_or_default(),
                            plan: s(r, "plan").filter(|_| signed_in),
                            in_use,
                            can_use: signed_in && !in_use,
                            can_sign_in: !signed_in && readable,
                            unreadable: (!readable).then_some("Could not be checked just now."),
                        })
                    })
                    .collect()
            })
            .unwrap_or_default()
    } else {
        vec![]
    };
    Some(ClaudeCard { headline, notice: s(raw, "notice"), sign_ins })
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct Notice {
    pub ok: bool,
    pub text: String,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct AiView {
    /// Set instead of rows when the hub could not be asked: an old hub, or the hub's own words.
    pub unavailable: Option<String>,
    pub rows: Vec<HelperRow>,
    pub subtitle: String,
    pub claude: Option<ClaudeCard>,
    /// What the last button did, for one row (or for the sign-in, with `row` None).
    pub notice: Option<Notice>,
    pub notice_row: Option<String>,
    pub words: AiWords,
}

pub const AI_OLD_HUB: &str = "The hub on your Mac is an older version without AI helpers. Update the hub, then they will \
     appear here. It isn't that you have none: the hub could not be asked.";

impl AiView {
    pub fn from_hub(providers: &Value, accounts: Option<&Value>) -> AiView {
        let list: Vec<Value> = providers.get("providers").and_then(|p| p.as_array()).cloned().unwrap_or_default();
        let mac = providers.get("claude_on_this_mac").and_then(|c| {
            Some(Availability { usable: b(c, "usable")?, reason: s(c, "reason").unwrap_or_default(), fix: s(c, "fix").unwrap_or_default() })
        });
        let rows = rows(&list, mac.as_ref());
        AiView {
            unavailable: None,
            subtitle: subtitle(&rows),
            rows,
            claude: accounts.and_then(claude_card),
            notice: None,
            notice_row: None,
            words: AI_WORDS,
        }
    }

    pub fn unavailable(why: impl Into<String>, subtitle: &str) -> AiView {
        AiView {
            unavailable: Some(why.into()),
            rows: vec![],
            subtitle: subtitle.into(),
            claude: None,
            notice: None,
            notice_row: None,
            words: AI_WORDS,
        }
    }

    pub fn with_notice(mut self, row: Option<&str>, ok: bool, text: impl Into<String>) -> AiView {
        self.notice = Some(Notice { ok, text: text.into() });
        self.notice_row = row.map(str::to_string);
        self
    }

    /// Whether `id` is a helper this app may switch on, change or make the one in use: one that needs no key.
    pub fn may_change(&self, id: &str) -> bool {
        self.rows.iter().any(|r| r.id == id && r.can_change)
    }
}

#[derive(Debug, Clone, Copy, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct AiWords {
    pub title: &'static str,
    pub claim: &'static str,
    pub claim_detail: &'static str,
    pub by_hand: &'static str,
    pub no_key: &'static str,
    pub no_key_detail: &'static str,
    pub which_model: &'static str,
    pub model_placeholder: &'static str,
    pub model_hint: &'static str,
    pub test: &'static str,
    pub working: &'static str,
    pub remove_confirm_yes: &'static str,
    pub remove_confirm_no: &'static str,
    pub remove_confirm_message: &'static str,
    pub sign_in_title: &'static str,
    pub sign_in: &'static str,
    pub use_this_one: &'static str,
    pub in_use: &'static str,
    pub step_one: &'static str,
    pub open_claude: &'static str,
    pub step_two: &'static str,
    pub code_placeholder: &'static str,
    pub finish: &'static str,
    pub finishing: &'static str,
    pub cancel: &'static str,
    pub checking: &'static str,
}

/// The phone's words (`AIHelpersView`, `ClaudeSignInCard`), with "this phone" made "this computer".
pub const AI_WORDS: AiWords = AiWords {
    title: "AI helpers",
    claim: "Just ask.",
    claim_detail: "Anything you could do in CAD or a slicer, you can do by asking for it. Design a part, change a setting, work out why a print failed.",
    by_hand: "Every control is still there to turn by hand whenever you want it.",
    no_key: "No key needed",
    no_key_detail: "Claude answers using the subscription already signed in on the Mac that runs your hub. Nothing is typed in, nothing is stored on this computer, and there is nothing extra to pay.",
    which_model: "Which model",
    model_placeholder: "Model name",
    model_hint: "The best Sonnet model is the default and suits everything PrinterPilot asks for. Change it if you want a different one.",
    test: "Test it",
    working: "Working…",
    remove_confirm_yes: "Remove it",
    remove_confirm_no: "Keep it",
    remove_confirm_message: "This takes the helper, and any key it had, off the Mac that runs your hub.",
    sign_in_title: "Claude sign-in",
    sign_in: "Sign in",
    use_this_one: "Use this one",
    in_use: "In use",
    step_one: "1. Open Claude and sign in. It will show you a code.",
    open_claude: "Open Claude",
    step_two: "2. Copy the code, come back here and paste it.",
    code_placeholder: "Paste the code",
    finish: "Finish",
    finishing: "Finishing sign-in…",
    cancel: "Cancel",
    checking: "Checking…",
};

/// What the hub's probe answered, in the phone's words.
pub fn probe_words(raw: &Value) -> Notice {
    if b(raw, "ok").unwrap_or(false) {
        Notice { ok: true, text: "It works.".into() }
    } else {
        Notice { ok: false, text: s(raw, "error").unwrap_or_else(|| "The test did not go through.".into()) }
    }
}

/// The sign-in page from `login/start`: only an https page is ever opened from a hub's reply.
pub fn sign_in_page(raw: &Value) -> Result<Option<String>, &'static str> {
    if s(raw, "status").as_deref() == Some("already_signed_in") {
        return Ok(None);
    }
    match s(raw, "url") {
        Some(u) if u.starts_with("https://") && !u.chars().any(|c| c.is_whitespace() || c.is_control()) => Ok(Some(u)),
        _ => Err("The Mac did not give a sign-in page. Try again."),
    }
}

// ------------------------------------------------------------------------------------------------ pair a phone

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct PairCode {
    /// EXACTLY the hub's string. Never reformatted, never made up.
    pub code: Option<String>,
    pub how: Option<&'static str>,
    /// `SafetyCodeCopy.showing`.
    pub safety_title: Option<&'static str>,
    pub fingerprint: Option<String>,
    pub safety_body: Option<&'static str>,
    pub safety_needs_action: bool,
    pub problem: Option<String>,
}

pub const PAIR_CODE_FAILED: &str = "Your Mac couldn't make a code. Try again in a moment.";

/// `AppModel.requestPairingCode` + `SafetyCodeCopy.showing`. `Ok` is the hub's 2xx body; `Err` its refusal reason.
pub fn pair_code(r: Result<&Value, Option<String>>) -> PairCode {
    let none = PairCode {
        code: None,
        how: None,
        safety_title: None,
        fingerprint: None,
        safety_body: None,
        safety_needs_action: false,
        problem: None,
    };
    match r {
        Ok(v) => {
            let code = s(v, "code").filter(|c| !c.is_empty());
            let expires = v.get("expires_at_unix").and_then(|e| e.as_f64());
            let (Some(code), Some(_)) = (code, expires) else {
                return PairCode { problem: Some(s(v, "reason").unwrap_or_else(|| PAIR_CODE_FAILED.into())), ..none };
            };
            let fp = s(v, "key_fingerprint").filter(|f| !f.is_empty());
            let (title, body, needs) = match &fp {
                Some(_) => ("Safety code", "The phone will ask you to check these ten characters match.", false),
                None => (
                    "No safety code",
                    "This Mac's PrinterPilot is too old to show one, so the phone can't check that this connection is \
                     private. Update PrinterPilot on your Mac to get it.",
                    true,
                ),
            };
            PairCode {
                code: Some(code),
                how: Some(
                    "On the phone, open PrinterPilot, find \"Have a code?\" and type these 12 characters. The code works \
                     once and expires in 15 minutes.",
                ),
                safety_title: Some(title),
                fingerprint: fp,
                safety_body: Some(body),
                safety_needs_action: needs,
                problem: None,
            }
        }
        Err(reason) => PairCode { problem: Some(reason.unwrap_or_else(|| PAIR_CODE_FAILED.into())), ..none },
    }
}

// ------------------------------------------------------------------------------------------------ the rest of the page

/// The legal pages and support address of whoever publishes this build: `PP_PRIVACY_URL`, `PP_TERMS_URL` and `PP_SUPPORT_EMAIL`,
/// read when the app is BUILT, with no default. One that is not set shows no row.
#[derive(Debug, Clone, Default)]
pub struct Legal {
    pub privacy: Option<&'static str>,
    pub terms: Option<&'static str>,
    pub support_email: Option<&'static str>,
}

const LEGAL: Legal =
    Legal { privacy: option_env!("PP_PRIVACY_URL"), terms: option_env!("PP_TERMS_URL"), support_email: option_env!("PP_SUPPORT_EMAIL") };

impl Legal {
    /// The webview names one of these; it never hands Rust an address to open.
    fn link(&self, which: &str) -> Option<String> {
        let page = |u: Option<&str>| u.filter(|u| u.starts_with("https://")).map(str::to_string);
        match which {
            "privacy" => page(self.privacy),
            "terms" => page(self.terms),
            "contact" => self.support_email.filter(|e| e.contains('@')).map(|e| format!("mailto:{e}?subject=PrinterPilot")),
            _ => None,
        }
    }

    fn rows(&self) -> Vec<LinkRow> {
        [
            LinkRow { id: "privacy", title: "Privacy policy", subtitle: "How your information is handled" },
            LinkRow { id: "terms", title: "Terms of use", subtitle: "The rules for using PrinterPilot" },
            LinkRow { id: "contact", title: "Contact us", subtitle: self.support_email.unwrap_or_default() },
        ]
        .into_iter()
        .filter(|r| self.link(r.id).is_some())
        .collect()
    }
}

pub fn link(which: &str) -> Option<String> {
    LEGAL.link(which)
}

#[derive(Debug, Clone, Copy, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct Choice {
    pub id: &'static str,
    pub title: &'static str,
    /// For text size: how much bigger or smaller than standard (1.0) the whole window is drawn.
    pub scale: f64,
}

#[derive(Debug, Clone, Copy, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct LinkRow {
    pub id: &'static str,
    pub title: &'static str,
    pub subtitle: &'static str,
}

#[derive(Debug, Clone, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct Page {
    pub appearance: &'static [Choice],
    pub text_sizes: &'static [Choice],
    pub links: Vec<LinkRow>,
    pub version: String,
    pub words: PageWords,
}

#[derive(Debug, Clone, Copy, Serialize, PartialEq)]
#[serde(rename_all = "camelCase")]
pub struct PageWords {
    pub title: &'static str,
    pub look: &'static str,
    pub light_or_dark: &'static str,
    pub text_size: &'static str,
    pub text_size_note: &'static str,
    pub pair_phone: &'static str,
    pub pair_phone_detail: &'static str,
    pub show_code: &'static str,
    pub making_code: &'static str,
    pub legal: &'static str,
}

pub const APPEARANCE: &[Choice] = &[
    Choice { id: "system", title: "Match this computer", scale: 1.0 },
    Choice { id: "light", title: "Light", scale: 1.0 },
    Choice { id: "dark", title: "Dark", scale: 1.0 },
];

/// The phone's four steps (`TextSizeChoice`), as a scale on the window rather than Dynamic Type steps.
pub const TEXT_SIZES: &[Choice] = &[
    Choice { id: "smaller", title: "Smaller", scale: 0.9 },
    Choice { id: "standard", title: "Standard", scale: 1.0 },
    Choice { id: "larger", title: "Larger", scale: 1.12 },
    Choice { id: "largest", title: "Largest", scale: 1.25 },
];

/// "PrinterPilot 0.1.1260 (3a3bc092)". The commit comes from `PP_BUILD_SHA`, set by devd for a DMG build; a dev build
/// has none and shows the version alone.
pub fn version_text(version: &str, sha: Option<&str>) -> String {
    match sha.map(str::trim).filter(|s| !s.is_empty()) {
        Some(sha) => format!("PrinterPilot {version} ({sha})"),
        None => format!("PrinterPilot {version}"),
    }
}

pub fn page() -> Page {
    Page {
        appearance: APPEARANCE,
        text_sizes: TEXT_SIZES,
        links: LEGAL.rows(),
        version: version_text(env!("CARGO_PKG_VERSION"), option_env!("PP_BUILD_SHA")),
        words: PageWords {
            title: "Settings",
            look: "Look",
            light_or_dark: "Light or dark",
            text_size: "Text size",
            text_size_note: "Kept on this computer.",
            pair_phone: "Pair a phone",
            pair_phone_detail: "Show a code that a phone types to connect to the same hub. Nothing to sign in to.",
            show_code: "Show a code for a phone",
            making_code: "Making a code…",
            legal: "Legal and contact",
        },
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn version_line_shows_the_commit_when_there_is_one_and_the_version_alone_when_not() {
        assert_eq!(version_text("0.1.1260", Some("3a3bc092")), "PrinterPilot 0.1.1260 (3a3bc092)");
        assert_eq!(version_text("0.1.1260", None), "PrinterPilot 0.1.1260");
        assert_eq!(version_text("0.1.1260", Some("")), "PrinterPilot 0.1.1260");
    }

    #[test]
    fn the_page_uses_the_version_line() {
        let v = page().version;
        assert!(v.starts_with(&format!("PrinterPilot {}", env!("CARGO_PKG_VERSION"))), "{v}");
        assert_eq!(v, version_text(env!("CARGO_PKG_VERSION"), option_env!("PP_BUILD_SHA")));
    }

    /// The hub's `summary` shape (`llm/config.py`), as the phone's `LLMProviderInfo` decodes it.
    fn providers() -> Value {
        json!({"default": "claude", "providers": [
            {"id": "claude", "kind": "claude_cli", "model": "sonnet", "base_url": "", "enabled": true,
             "is_default": true, "has_key": false, "needs_key": false, "needs_endpoint": false},
            {"id": "openai", "kind": "openai", "model": "gpt-4o", "base_url": "https://api.openai.com/v1", "enabled": true,
             "is_default": false, "has_key": true}
        ], "claude_on_this_mac": {"usable": true, "reason": "", "fix": ""}})
    }

    #[test]
    fn the_subscription_claude_is_first_and_in_use_counts_as_set_up() {
        let v = AiView::from_hub(&providers(), None);
        assert_eq!(v.rows.iter().map(|r| r.id.as_str()).collect::<Vec<_>>(), ["claude", "openai"]);
        assert_eq!(v.rows[0].state, HelperState::InUse);
        assert!(v.rows[0].can_change && v.rows[0].can_test && !v.rows[0].can_make_default);
        assert_eq!(v.subtitle, "Claude and ChatGPT are set up");
    }

    /// MUTATION: make `can_change` true for a row that needs a key.
    #[test]
    fn a_key_billed_helper_is_read_only_and_never_offered_to_set_up() {
        let v = AiView::from_hub(&providers(), None);
        let openai = &v.rows[1];
        assert!(!openai.can_change && !openai.can_make_default && !openai.can_test, "read-only: {openai:?}");
        assert!(!v.may_change("openai") && v.may_change("claude"));
        // With nothing on the hub, ONLY the subscription Claude is listed: no company is offered to get a key from.
        let bare = AiView::from_hub(&json!({"providers": []}), None);
        assert_eq!(bare.rows.len(), 1);
        assert_eq!((bare.rows[0].id.as_str(), bare.rows[0].state, bare.rows[0].save_label), ("claude", HelperState::NotSetUp, "Switch Claude on"));
        assert_eq!(bare.subtitle, "None set up yet");
    }

    #[test]
    fn the_save_body_has_no_room_for_a_key() {
        assert_eq!(save_body(Some("claude-opus-5-5"), true), json!({"model": "claude-opus-5-5", "default": true}));
        assert_eq!(save_body(None, true), json!({"default": true}), "the phone's makeDefault");
        assert_eq!(save_body(Some("m"), false), json!({"model": "m"}));
    }

    #[test]
    fn a_mac_that_cannot_use_claude_says_why_in_the_hubs_words() {
        let raw = json!({"providers": [], "claude_on_this_mac": {"usable": false, "reason": "Claude Code is not signed in on this Mac.", "fix": "Open Terminal and run claude."}});
        let v = AiView::from_hub(&raw, None);
        assert_eq!(v.rows[0].explanation, "Claude Code is not signed in on this Mac. Open Terminal and run claude.");
        assert_eq!(v.rows[0].fix.as_deref(), Some("Open Terminal and run claude."));
        // An older hub that does not say is NOT a no.
        let old = AiView::from_hub(&json!({"providers": []}), None);
        assert!(old.rows[0].explanation.starts_with("This uses Claude Code on the Mac"));
        assert!(old.rows[0].fix.is_none());
    }

    #[test]
    fn the_claude_card_is_the_hubs_words() {
        let raw = json!({"installed": true, "in_use": "default", "headline": "Signed in as alex@example.org (Max plan)",
            "notice": null, "sign_in_pending": false, "sign_ins": [
                {"id": "default", "where": "Claude Code's standard sign-in on this Mac", "folder": "~/.claude", "is_standard": true,
                 "in_use": true, "signed_in": true, "readable": true, "email": "alex@example.org", "plan": "Max plan", "label": "alex@example.org"},
                {"id": "work", "where": "Another folder", "folder": "~/w", "is_standard": false, "in_use": false, "signed_in": false,
                 "readable": true, "label": "Not signed in"}]});
        let c = claude_card(&raw).unwrap();
        assert_eq!(c.headline, "Signed in as alex@example.org (Max plan)");
        assert!(c.sign_ins[0].in_use && !c.sign_ins[0].can_use && !c.sign_ins[0].can_sign_in);
        assert!(c.sign_ins[1].can_sign_in && c.sign_ins[1].plan.is_none());
        assert!(claude_card(&json!({})).is_none(), "no headline: no card, never 'signed out'");
    }

    #[test]
    fn only_an_https_sign_in_page_is_opened() {
        assert_eq!(sign_in_page(&json!({"status": "started", "url": "https://claude.ai/oauth?x=1"})), Ok(Some("https://claude.ai/oauth?x=1".into())));
        assert!(sign_in_page(&json!({"status": "started", "url": "http://claude.ai"})).is_err());
        assert!(sign_in_page(&json!({"status": "started", "url": "file:///etc/passwd"})).is_err());
        assert_eq!(sign_in_page(&json!({"status": "already_signed_in"})), Ok(None));
    }

    /// MUTATION: format the code (e.g. strip its dashes) instead of passing the hub's string through.
    #[test]
    fn the_pairing_code_is_exactly_the_hubs_and_nothing_is_shown_without_one() {
        let ok = pair_code(Ok(&json!({"code": "ABCD-EFGH-JKMN", "expires_at_unix": 1.9e9, "key_fingerprint": "K7Q2-M9XA-4T"})));
        assert_eq!(ok.code.as_deref(), Some("ABCD-EFGH-JKMN"));
        assert_eq!(ok.fingerprint.as_deref(), Some("K7Q2-M9XA-4T"));
        assert!(!ok.safety_needs_action);
        let old = pair_code(Ok(&json!({"code": "ABCD-EFGH-JKMN", "expires_at_unix": 1.9e9})));
        assert_eq!(old.safety_title, Some("No safety code"));
        assert!(old.safety_needs_action, "absence is said, never left blank");
        let refused = pair_code(Err(Some("Connecting from outside your home is not switched on for this Mac.".into())));
        assert_eq!(refused.code, None);
        assert_eq!(refused.problem.as_deref(), Some("Connecting from outside your home is not switched on for this Mac."));
        let garbled = pair_code(Ok(&json!({"code": "ABCD-EFGH-JKMN"})));
        assert_eq!((garbled.code, garbled.problem.as_deref()), (None, Some(PAIR_CODE_FAILED)), "no expiry: no code");
    }

    #[test]
    fn legal_links_are_fixed_and_unknown_names_open_nothing() {
        let set = Legal { privacy: Some("https://example.com/privacy"), terms: Some("http://example.com/t"), support_email: Some("help@example.com") };
        assert_eq!(set.link("privacy").as_deref(), Some("https://example.com/privacy"));
        assert_eq!(set.link("contact").as_deref(), Some("mailto:help@example.com?subject=PrinterPilot"));
        assert_eq!(set.link("https://evil.example"), None);
        assert_eq!(set.rows().iter().map(|r| r.id).collect::<Vec<_>>(), ["privacy", "contact"], "a page that is not https shows no row");
        assert!(Legal::default().rows().is_empty(), "nothing set: nothing shown");
    }
}
