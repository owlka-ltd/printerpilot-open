//! THE CHAT'S DOWNLOADS, MADE IN THE CUSTOMER'S OWN SIGNED-IN SESSION.
//!
//! MakerWorld gives its files only to a signed-in browser. The Download button already works by making ONE request in this app's
//! hidden MakerWorld page (`site_session.rs`). The chat assistant has no button: before this, its `add_model_to_library` could
//! only tell the user to go and do it himself. Now this app keeps one long-poll open to its hub (`GET
//! /v1/sites/client-fetch/next`); when the chat needs a signed request the hub hands over its own `fetch_via_client` instruction,
//! this app makes it through the SAME `site_session::fetch` (same origin and path checks, same hidden page, same cookies) and
//! posts the raw answer back (`POST /v1/sites/client-fetch/{id}`). The hub reads the signed link out of it and downloads the file
//! through its own host allowlist.
//!
//! WHAT THIS NEVER DOES: see or store a password, answer or retry a bot check (the raw answer goes back and the hub says
//! "sign in" in words), make any request but the one the hub wrote, or reach a printer. Only MakerWorld is handed over.
//!
//! ONLY ON THE HUB'S OWN COMPUTER. It polls only over the direct door, never through the relay, so a laptop away from home adds no
//! traffic. In the usual setup the Mac app runs on the Mac that is the hub, which is the case this serves.
//!
//! THREAT MODEL: accidents (no hub, a hub restart, a page that never loads). Every failure waits and polls again.

use std::time::Duration;

use tauri::{AppHandle, Manager};

use crate::site_session::{self, SessionAnswer};
use crate::{with_hub, AppState};

/// The sites this app makes signed requests for on the chat's behalf.
pub const SITES: &str = "makerworld";
/// How long one long-poll is held open by the hub.
pub const POLL_S: u64 = 25;
/// The wait before trying again after the hub could not be asked.
pub const RETRY_S: u64 = 15;

/// One hand-over job, as the hub wrote it.
#[derive(Debug, PartialEq)]
pub struct Job {
    pub id: String,
    pub site: String,
    pub origin: String,
    pub method: String,
    pub path: String,
    pub body: Option<String>,
}

/// Reads the hub's job. None for anything that is not a complete MakerWorld instruction: this app only ever makes the
/// request the hub named, for a site it hands over.
pub fn parse_job(v: &serde_json::Value) -> Option<Job> {
    let id = v.get("id")?.as_str()?.to_string();
    let f = v.get("fetch_via_client")?;
    let site = f.get("site")?.as_str()?.to_string();
    if !SITES.split(',').any(|s| s == site) {
        return None;
    }
    let body = match f.get("body") {
        None | Some(serde_json::Value::Null) => None,
        Some(serde_json::Value::String(s)) => Some(s.clone()),
        Some(other) => Some(other.to_string()),
    };
    Some(Job {
        id,
        site,
        origin: f.get("origin")?.as_str()?.to_string(),
        method: f.get("method").and_then(|m| m.as_str()).unwrap_or("GET").to_string(),
        path: f.get("path")?.as_str()?.to_string(),
        body,
    })
}

/// What goes back to the hub: the site's raw answer, or the reason there is none in words.
pub fn answer_body(r: &Result<SessionAnswer, String>) -> serde_json::Value {
    match r {
        Ok(a) => serde_json::json!({"status": a.status, "type": a.content_type, "text": a.text, "error": a.error}),
        Err(e) => serde_json::json!({"status": 0, "error": e}),
    }
}

/// The path of one long-poll.
pub fn next_path() -> String {
    format!("/v1/sites/client-fetch/next?sites={SITES}&wait={POLL_S}")
}

/// Starts the long-poll for the life of the app.
pub fn spawn(app: AppHandle) {
    tauri::async_runtime::spawn(async move {
        loop {
            let state = app.state::<AppState>();
            if state.relay_link().is_some() || !state.is_connected() {
                tokio::time::sleep(Duration::from_secs(RETRY_S)).await;
                continue;
            }
            let got = with_hub(&state, |h| async move {
                h.patient(Duration::from_secs(POLL_S + 15)).sites_request("GET", &next_path(), None).await
            })
            .await;
            let job = match got {
                Ok((200, v)) => parse_job(&v),
                Ok((204, _)) => continue,
                _ => {
                    tokio::time::sleep(Duration::from_secs(RETRY_S)).await;
                    continue;
                }
            };
            let Some(job) = job else { continue };
            let answer = site_session::fetch(&app, &job.site, &job.origin, &job.method, &job.path, job.body.as_deref()).await;
            let body = answer_body(&answer);
            let path = format!("/v1/sites/client-fetch/{}", crate::hub::encode_query_value(&job.id));
            let _ = with_hub(&state, |h| {
                let (path, body) = (path.clone(), body.clone());
                async move { h.sites_request("POST", &path, Some(&body)).await }
            })
            .await;
        }
    });
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_makerworld_job_is_read_as_the_hub_wrote_it() {
        let v = serde_json::json!({"id": "cf1-1", "fetch_via_client": {"site": "makerworld", "origin": "https://makerworld.com",
            "method": "GET", "path": "/api/v1/design-service/instance/4133197/f3mf?type=download"}});
        let j = parse_job(&v).unwrap();
        assert_eq!(j.id, "cf1-1");
        assert_eq!(j.path, "/api/v1/design-service/instance/4133197/f3mf?type=download");
        assert_eq!(j.body, None);
    }

    #[test]
    fn only_handed_over_sites_and_complete_jobs_are_taken() {
        // MUTATION: drop the SITES check -> another site's job is taken -> red.
        let other = serde_json::json!({"id": "x", "fetch_via_client": {"site": "othersite", "origin": "https://othersite.example", "path": "/a"}});
        assert_eq!(parse_job(&other), None);
        let no_path = serde_json::json!({"id": "x", "fetch_via_client": {"site": "makerworld", "origin": "https://makerworld.com"}});
        assert_eq!(parse_job(&no_path), None);
        let obj_body = serde_json::json!({"id": "x", "fetch_via_client": {"site": "makerworld", "origin": "https://makerworld.com", "path": "/a", "body": {"k": 1}}});
        assert_eq!(parse_job(&obj_body).unwrap().body.as_deref(), Some("{\"k\":1}"));
    }

    #[test]
    fn the_answer_carries_the_sites_raw_reply_or_the_reason_in_words() {
        let ok: Result<SessionAnswer, String> = Ok(SessionAnswer { status: 403, content_type: "text/html".into(), text: "<html>".into(), error: None });
        let b = answer_body(&ok);
        assert_eq!(b["status"], 403);
        assert_eq!(b["type"], "text/html");
        let bad: Result<SessionAnswer, String> = Err("MakerWorld didn't load.".into());
        assert_eq!(answer_body(&bad)["error"], "MakerWorld didn't load.");
        assert_eq!(answer_body(&bad)["status"], 0);
    }

    #[test]
    fn the_poll_asks_for_makerworld_and_waits_less_than_the_apps_own_ceiling() {
        assert_eq!(next_path(), "/v1/sites/client-fetch/next?sites=makerworld&wait=25");
    }
}
