//! THE MAC AS THE BROWSER, for the requests only the customer's own MakerWorld session can make (their collections, likes
//! and downloads). The Mac mirror of the phone's `SiteSession.swift` / `WKSiteSessionFetcher`.
//!
//! When the hub has no session of its own for a call it answers `409 fetch_via_client`. This app then makes that ONE request
//! from the site's own origin in a hidden web view (WKWebView on the Mac) and the raw answer goes back to the hub's
//! `/normalise`. The customer signs in on MakerWorld's OWN page, in a second visible web view that shares the same cookie store.
//!
//! WHAT THIS NEVER DOES: see, ask for, or store a password; change the browser's User-Agent; answer a bot check; or retry one.
//! A 401, a 403 or an answer that is not JSON means the site wants a PERSON, and the screen says so with a sign-in button.
//! The session itself (the cookies) lives in the web view's own store, exactly as on the phone; this app keeps no copy of it.
//!
//! HOW THE ANSWER COMES BACK. The site's page must not be able to call this app's commands, and it cannot: these windows
//! are in no capability (`capabilities/default.json` names only `main`), so Tauri's IPC refuses them. Instead the page's
//! script writes its answer into `document.title` as `PPSESSION:<nonce>:<base64 of JSON>`, and the window's title-changed
//! hook (Rust side) reads it. A title that does not carry this request's nonce is ignored.
//!
//! Threat model: accidents (a screen bug naming another host, a site changing shape, a loop). The origin check keeps an
//! ordinary mistake from loading a page that is not MakerWorld; it is not a defence against a hostile webview.

use base64::engine::general_purpose::STANDARD;
use base64::Engine;
use std::collections::HashMap;

/// The only site whose session this app makes requests in. (The phone also does Printables; the Mac's task was MakerWorld.)
pub const MAKERWORLD: &str = "makerworld";
const MAKERWORLD_ORIGIN: &str = "https://makerworld.com";
/// MEASURED in a real Chrome window: `makerworld.com/en/sign-in` is MakerWorld's own "404". Its "Log In" button goes to the
/// Bambu Lab account page with a `ticket` return address on makerworld.com; this is that address (`/en/`, where the site's
/// own link said `/en-gb/`). It loads "Sign In | Bambu Lab". The way back is MakerWorld's own ticket address; it was not
/// exercised with a real account.
const MAKERWORLD_SIGN_IN: &str = "https://bambulab.com/en/sign-in?ticket=1&to=https%3A%2F%2Fmakerworld.com%2Fapi%2Fsign-in%2Fticket%3Fto%3Dhttps%253A%252F%252Fmakerworld.com%252Fen";
pub const TITLE_PREFIX: &str = "PPSESSION:";

pub fn origin_for(site: &str) -> Option<&'static str> {
    match site {
        MAKERWORLD => Some(MAKERWORLD_ORIGIN),
        _ => None,
    }
}

pub fn sign_in_url(site: &str) -> Option<&'static str> {
    match site {
        MAKERWORLD => Some(MAKERWORLD_SIGN_IN),
        _ => None,
    }
}

/// The site's name in a sentence for the customer.
pub fn site_title(_site: &str) -> &'static str {
    "MakerWorld"
}

/// The origin the hub named must be exactly MakerWorld's. Never loaded otherwise.
pub fn origin_ok(site: &str, origin: &str) -> bool {
    origin_for(site).is_some_and(|o| o == origin.trim_end_matches('/'))
}

/// A same-origin API path: starts with one `/`, no way out of it, nothing that is not a plain path.
pub fn path_ok(path: &str) -> bool {
    path.starts_with('/')
        && !path.starts_with("//")
        && path.len() <= 4096
        && !path.contains("..")
        && !path.contains("://")
        && !path.chars().any(|c| c.is_whitespace() || c.is_control())
}

pub fn method_ok(method: &str) -> Option<&'static str> {
    match method.to_ascii_uppercase().as_str() {
        "GET" => Some("GET"),
        "POST" => Some("POST"),
        _ => None,
    }
}

/// What the site answered, as the page saw it.
#[derive(serde::Serialize, serde::Deserialize, Debug, PartialEq, Clone)]
pub struct SessionAnswer {
    pub status: u16,
    #[serde(default, rename = "type")]
    pub content_type: String,
    #[serde(default)]
    pub text: String,
    /// Set (with status 0) when the page's own `fetch` threw: offline, blocked, never answered.
    #[serde(default)]
    pub error: Option<String>,
}

/// The script run in the site's page. Every argument is spliced as a JSON literal (never as raw text), so a path or body
/// cannot break out of its string. The answer goes back in the page title (see the module header).
pub fn request_script(nonce: &str, method: &str, path: &str, body: Option<&str>) -> String {
    let lit = |s: &str| serde_json::to_string(s).expect("a string is always JSON");
    let body_lit = body.map(lit).unwrap_or_else(|| "null".to_string());
    format!(
        r#"(async () => {{
  const nonce = {nonce}, method = {method}, path = {path}, body = {body};
  let out;
  try {{
    const init = {{ method: method, credentials: 'include', headers: {{ 'Accept': 'application/json' }} }};
    if (body !== null) {{ init.body = body; init.headers['Content-Type'] = 'application/json'; }}
    const r = await fetch(path, init);
    const text = await r.text();
    out = {{ status: r.status, type: r.headers.get('content-type') || '', text: text }};
  }} catch (e) {{
    out = {{ status: 0, type: '', text: '', error: String(e) }};
  }}
  const bytes = new TextEncoder().encode(JSON.stringify(out));
  let bin = '';
  for (let i = 0; i < bytes.length; i += 8192) bin += String.fromCharCode.apply(null, bytes.subarray(i, i + 8192));
  document.title = '{prefix}' + nonce + ':' + btoa(bin);
}})();"#,
        nonce = lit(nonce),
        method = lit(method),
        path = lit(path),
        body = body_lit,
        prefix = TITLE_PREFIX,
    )
}

/// A page title -> this request's answer. None for any title that is not an answer to `nonce` (the page's own titles, or
/// another request's answer), and for one that cannot be decoded.
pub fn decode_title(title: &str, nonce: &str) -> Option<SessionAnswer> {
    let rest = title.strip_prefix(TITLE_PREFIX)?;
    let (got, b64) = rest.split_once(':')?;
    if got != nonce {
        return None;
    }
    let bytes = STANDARD.decode(b64.as_bytes()).ok()?;
    serde_json::from_slice(&bytes).ok()
}

/// The request nonce a title claims to answer, when it is an answer at all.
pub fn nonce_of(title: &str) -> Option<&str> {
    title.strip_prefix(TITLE_PREFIX)?.split_once(':').map(|(n, _)| n)
}

/// Only web pages (https) are shown in the sign-in window. A page asking for anything else (file:, tauri:, a custom scheme)
/// is not loaded.
pub fn navigation_ok(url: &str) -> bool {
    url.starts_with("https://") || url == "about:blank"
}

// ------------------------------------------------------------------------------------------------- the web views

use std::sync::{Arc, Mutex};
use std::time::Duration;
use tauri::webview::PageLoadEvent;
use tauri::{AppHandle, Manager, WebviewUrl, WebviewWindowBuilder};
use tokio::sync::{oneshot, watch};

/// Requests waiting for their answer (by nonce), and whether each site's hidden page has finished loading.
#[derive(Default)]
pub struct SiteSessions {
    pending: Mutex<HashMap<String, oneshot::Sender<SessionAnswer>>>,
    loaded: Mutex<HashMap<String, watch::Receiver<bool>>>,
}

fn session_label(site: &str) -> String {
    format!("site-session-{site}")
}
fn sign_in_label(site: &str) -> String {
    format!("site-signin-{site}")
}

/// Makes ONE request from the site's own origin, in the customer's own web session. The hidden page is kept for the life of
/// the app so the origin is loaded once.
pub async fn fetch<R: tauri::Runtime>(
    app: &AppHandle<R>,
    site: &str,
    origin: &str,
    method: &str,
    path: &str,
    body: Option<&str>,
) -> Result<SessionAnswer, String> {
    let title = site_title(site);
    if !origin_ok(site, origin) {
        return Err(format!("Your hub asked for a page that isn't on {title}, so it was not opened."));
    }
    let method = method_ok(method).ok_or_else(|| "That is not a request this app makes in a site session.".to_string())?;
    if !path_ok(path) {
        return Err(format!("That is not an address on {title}, so it was not opened."));
    }
    let state = app.state::<SiteSessions>();
    let label = session_label(site);
    let mut loaded = match app.get_webview_window(&label) {
        Some(_) => state.loaded.lock().unwrap().get(&label).cloned(),
        None => None,
    };
    if loaded.is_none() {
        let (tx, rx) = watch::channel(false);
        let tx = Arc::new(tx);
        let url = origin_for(site).and_then(|o| o.parse().ok()).ok_or("No such site.")?;
        WebviewWindowBuilder::new(app, &label, WebviewUrl::External(url))
            .title(format!("{title} session"))
            .visible(false)
            .inner_size(390.0, 844.0)
            .on_navigation(|u| navigation_ok(u.as_str()))
            .on_page_load(move |_w, p| {
                if matches!(p.event(), PageLoadEvent::Finished) {
                    let _ = tx.send(true);
                }
            })
            .on_document_title_changed(|w, title| {
                let Some(nonce) = nonce_of(&title) else { return };
                let st = w.app_handle().state::<SiteSessions>();
                let sender = st.pending.lock().unwrap().remove(nonce);
                if let (Some(sender), Some(answer)) = (sender, decode_title(&title, nonce)) {
                    let _ = sender.send(answer);
                }
            })
            .build()
            .map_err(|e| format!("{title} didn't load: {e}"))?;
        state.loaded.lock().unwrap().insert(label.clone(), rx.clone());
        loaded = Some(rx);
    }
    let mut loaded = loaded.expect("set above");
    tokio::time::timeout(Duration::from_secs(30), loaded.wait_for(|v| *v))
        .await
        .map_err(|_| format!("{title} didn't load. Check this computer's connection."))?
        .map_err(|_| format!("{title} didn't load."))?;

    let nonce = format!("{:032x}", rand::random::<u128>());
    let (tx, rx) = oneshot::channel();
    state.pending.lock().unwrap().insert(nonce.clone(), tx);
    let window = app.get_webview_window(&label).ok_or_else(|| format!("The {title} page was closed."))?;
    let script = request_script(&nonce, method, path, body);
    if let Err(e) = window.eval(script) {
        state.pending.lock().unwrap().remove(&nonce);
        return Err(format!("{title} didn't answer: {e}"));
    }
    match tokio::time::timeout(Duration::from_secs(45), rx).await {
        Ok(Ok(answer)) => Ok(answer),
        _ => {
            state.pending.lock().unwrap().remove(&nonce);
            Err(format!("{title} didn't answer."))
        }
    }
}

/// Opens the site's OWN sign-in page in a window and returns when the customer closes it. This app never sees what is typed
/// there; the cookies stay in the web view's own store, which the hidden page above shares. The hidden page is dropped
/// afterwards, so the next request loads the site fresh and sees the new session.
pub async fn sign_in<R: tauri::Runtime>(app: &AppHandle<R>, site: &str) -> Result<(), String> {
    let url = sign_in_url(site).and_then(|u| u.parse().ok()).ok_or("No such site.")?;
    let label = sign_in_label(site);
    if let Some(old) = app.get_webview_window(&label) {
        let _ = old.destroy();
    }
    let (tx, rx) = oneshot::channel::<()>();
    let tx = Mutex::new(Some(tx));
    let window = WebviewWindowBuilder::new(app, &label, WebviewUrl::External(url))
        .title(format!("Sign in to {}", site_title(site)))
        .inner_size(480.0, 760.0)
        .on_navigation(|u| navigation_ok(u.as_str()))
        .build()
        .map_err(|e| format!("The {} sign-in page didn't open: {e}", site_title(site)))?;
    window.on_window_event(move |e| {
        if matches!(e, tauri::WindowEvent::Destroyed) {
            if let Some(tx) = tx.lock().unwrap().take() {
                let _ = tx.send(());
            }
        }
    });
    let _ = rx.await;
    if let Some(hidden) = app.get_webview_window(&session_label(site)) {
        let _ = hidden.destroy();
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn title_for(nonce: &str, json: &str) -> String {
        format!("{TITLE_PREFIX}{nonce}:{}", STANDARD.encode(json.as_bytes()))
    }

    #[test]
    fn only_makerworld_is_loaded() {
        assert!(origin_ok("makerworld", "https://makerworld.com"));
        assert!(origin_ok("makerworld", "https://makerworld.com/"));
        assert!(!origin_ok("makerworld", "https://makerworld.com.evil.example"));
        assert!(!origin_ok("makerworld", "http://makerworld.com"));
        assert!(!origin_ok("makerworld", "https://api.printables.com"));
        assert!(!origin_ok("printables", "https://makerworld.com"));
        assert_eq!(sign_in_url("makerworld"), Some("https://bambulab.com/en/sign-in?ticket=1&to=https%3A%2F%2Fmakerworld.com%2Fapi%2Fsign-in%2Fticket%3Fto%3Dhttps%253A%252F%252Fmakerworld.com%252Fen"));
        assert_eq!(sign_in_url("other"), None);
    }

    #[test]
    fn paths_stay_on_the_origin() {
        assert!(path_ok("/api/v1/design-service/my/favorites/listlite"));
        assert!(path_ok("/api/v1/design-service/favorites/123/designs?offset=0&limit=20"));
        assert!(!path_ok("//evil.example/x"));
        assert!(!path_ok("https://evil.example/x"));
        assert!(!path_ok("api/v1/x"));
        assert!(!path_ok("/api/../admin"));
        assert!(!path_ok("/api/x y"));
        assert!(!path_ok("/api/x\n"));
    }

    #[test]
    fn answers_decode_by_nonce() {
        let t = title_for("n1", r#"{"status":200,"type":"application/json","text":"{\"a\":1}"}"#);
        let a = decode_title(&t, "n1").expect("decodes");
        assert_eq!(a.status, 200);
        assert_eq!(a.content_type, "application/json");
        assert_eq!(a.text, r#"{"a":1}"#);
        // Another request's answer, the page's own title, and garbage are all ignored.
        assert_eq!(decode_title(&t, "n2"), None);
        assert_eq!(decode_title("MakerWorld - Home", "n1"), None);
        assert_eq!(decode_title(&format!("{TITLE_PREFIX}n1:!!!notbase64"), "n1"), None);
        assert_eq!(decode_title(&title_for("n1", "not json"), "n1"), None);
    }

    #[test]
    fn a_failed_fetch_is_status_zero_with_the_reason() {
        let t = title_for("n", r#"{"status":0,"type":"","text":"","error":"TypeError: Load failed"}"#);
        let a = decode_title(&t, "n").unwrap();
        assert_eq!(a.status, 0);
        assert_eq!(a.error.as_deref(), Some("TypeError: Load failed"));
    }

    #[test]
    fn the_script_carries_arguments_as_literals() {
        let s = request_script("nn", "POST", "/api/x\"; alert(1); \"", Some("{\"k\":\"v\"}"));
        // The hostile-looking path is inside a JSON string literal, quotes escaped.
        assert!(s.contains(r#"path = "/api/x\"; alert(1); \"""#), "{s}");
        assert!(s.contains(r#"body = "{\"k\":\"v\"}""#));
        assert!(s.contains("credentials: 'include'"));
        assert!(s.contains("document.title = 'PPSESSION:'"));
        let none = request_script("nn", "GET", "/api/x", None);
        assert!(none.contains("body = null"));
    }

    #[test]
    fn a_nonce_is_read_off_an_answer_title_only() {
        assert_eq!(nonce_of("PPSESSION:abc:eHl6"), Some("abc"));
        assert_eq!(nonce_of("MakerWorld"), None);
        assert_eq!(nonce_of("PPSESSION:nocolon"), None);
    }

    #[test]
    fn only_https_pages_are_shown() {
        assert!(navigation_ok(sign_in_url("makerworld").unwrap()));
        assert!(navigation_ok("https://accounts.google.com/o/oauth2/auth"));
        assert!(!navigation_ok("file:///etc/passwd"));
        assert!(!navigation_ok("tauri://localhost/index.html"));
        assert!(!navigation_ok("javascript:alert(1)"));
    }
}
