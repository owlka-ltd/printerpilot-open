//! The hub, over HTTP. THE SAME API THE PHONE USES, and no hub logic reimplemented here.
//!
//! Every judgement -- what a file is, how big it is in words, whether a print may start, what
//! went wrong and how to fix it -- is the hub's. This file carries requests there and answers
//! back. Where the hub refuses something it says `{"reason": ..., "fix": ...}`, and those two
//! sentences are shown to the customer verbatim rather than being re-worded, because the hub is
//! the thing that knows.
//!
//! WHY THE HTTP LIVES IN RUST AND NOT IN THE WEBVIEW. Two measured reasons:
//!
//!   1. **The hub sends no CORS headers** (checked: no `aiohttp-cors`, no `Access-Control-*`
//!      anywhere in `server.py`). A webview's origin is `tauri://localhost` on the Mac and
//!      `http://tauri.localhost` on Windows, so a `fetch` to `http://127.0.0.1:8095` is
//!      cross-origin and the browser would block it. Calling from Rust is not subject to that,
//!      and needs no change to the hub -- which other agents are working in tonight.
//!   2. **The bearer token never enters the webview.** Nothing loaded in a web context can read
//!      it, so a bad `<img>` URL or an injected script has nothing to steal.

use percent_encoding::{utf8_percent_encode, AsciiSet, CONTROLS};
use std::time::Duration;

pub mod browse;
pub mod meshy;
pub mod named;

use crate::model::{Folder, Printer};
use crate::relay::client::{RelayClient, RelayResponse};

/// The hub on this machine. `advertise.py` and the phone both use 8095.
pub const DEFAULT_BASE: &str = "http://127.0.0.1:8095";

/// Safe inside a query VALUE: alphanumerics plus the four marks RFC 3986 calls unreserved.
/// EVERYTHING else is encoded, `/` and `+` included.
///
/// The `+` is not pedantry. The user really has a file called `Robin+Coloured+17cm.3mf`, and a `+` left
/// raw in a query is read as a SPACE by many servers -- so that one file would ask for a path that does
/// not exist and show no picture. The phone's `CharacterSet.pilotQueryValue` carries the same comment,
/// and the test below uses that exact filename.
const QUERY_VALUE: &AsciiSet = &CONTROLS
    .add(b' ').add(b'"').add(b'#').add(b'<').add(b'>').add(b'?').add(b'`').add(b'{').add(b'}')
    .add(b'/').add(b'+').add(b'&').add(b'=').add(b'%').add(b':').add(b';').add(b',').add(b'@')
    .add(b'$').add(b'!').add(b'\'').add(b'(').add(b')').add(b'*').add(b'[').add(b']').add(b'|')
    .add(b'\\').add(b'^');

/// The query shared by the two print-files reads. `started_at` is left out when absent or empty.
pub fn print_files_path(route: &str, printer_id: &str, file: &str, started_at: Option<&str>) -> String {
    let mut q = format!("{route}?printer={}&file={}", encode_query_value(printer_id), encode_query_value(file));
    if let Some(t) = started_at.filter(|t| !t.is_empty()) {
        q.push_str(&format!("&started_at={}", encode_query_value(t)));
    }
    q
}

/// `GET /v1/slicer/calibrations?printer=[&filament=]`, the filament left out when none is chosen (the phone's query).
pub fn calibrations_path(printer_id: &str, filament: Option<&str>) -> String {
    let mut q = format!("/v1/slicer/calibrations?printer={}", encode_query_value(printer_id));
    if let Some(f) = filament.filter(|f| !f.is_empty()) {
        q.push_str(&format!("&filament={}", encode_query_value(f)));
    }
    q
}

pub fn encode_query_value(s: &str) -> String {
    utf8_percent_encode(s, QUERY_VALUE).to_string()
}

/// A print key as ONE path segment: `HTTPHubClient.pathKey` on the phone, ported byte for byte.
///
/// A print key is the PRINTER's own job id and carries a colon (`moonraker:00A11D`, `bambu:1200000032:1200000032`).
/// The phone encodes with `.urlPathAllowed` minus `/ ? #`. That set KEEPS `:` and `@` and the sub-delimiters, so a
/// colon travels as a literal colon (its doc comment says "escaped anyway", which is not what the code does; this port
/// copies the code, because that is what the hub has been answering). What matters is the other half: `/`, `?`, `#`,
/// `%`, a space and every non-ASCII byte ARE escaped, so no key can ever add a segment or a query.
const PATH_KEY: &AsciiSet = &percent_encoding::NON_ALPHANUMERIC
    .remove(b'-').remove(b'.').remove(b'_').remove(b'~')
    .remove(b'!').remove(b'$').remove(b'&').remove(b'\'').remove(b'(').remove(b')')
    .remove(b'*').remove(b'+').remove(b',').remove(b';').remove(b'=')
    .remove(b':').remove(b'@');

pub fn path_key(key: &str) -> String {
    utf8_percent_encode(key, PATH_KEY).to_string()
}

/// Said when a picture for a design is chosen over the relay.
pub const CAD_PICTURE_NEEDS_DIRECT: &str = "Choosing a picture for a design needs a direct connection to your hub, and this computer reaches it through PrinterPilot's relay, which cannot carry a file.";

/// Said when a photo is asked for over the relay. The phone's sentence, with "your Mac" and "Wi-Fi" made true for a
/// computer that is not on the hub's network.
pub const PHOTO_NEEDS_DIRECT: &str = "Sending a photo of the print needs a direct connection to your hub, and this computer reaches it through PrinterPilot's relay, which cannot carry a photo.";

/// The body of `POST /v1/prints/{key}/photos`: ONE multipart part named `file`, as the phone builds it.
pub fn multipart_photo_body(boundary: &str, jpeg: &[u8]) -> Vec<u8> {
    let mut b = Vec::with_capacity(jpeg.len() + 200);
    b.extend_from_slice(
        format!("--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"print.jpg\"\r\nContent-Type: image/jpeg\r\n\r\n").as_bytes(),
    );
    b.extend_from_slice(jpeg);
    b.extend_from_slice(format!("\r\n--{boundary}--\r\n").as_bytes());
    b
}

/// THE BODY OF `POST /v1/queue`, as its own function so a test can assert on the REAL thing.
///
/// Split out after the second review round, and the reason is the finding: the first attempt at
/// pinning this built its own JSON inside the test and checked that against its own copy of the
/// rule. It never called `queue_add`, so reverting `queue_add` left it green. A test that
/// constructs its own subject proves nothing about the code.
///
/// **IT MUST NOT SEND `printer`, AND THAT IS THE WHOLE FIX.** Round one found the app passing the
/// destination as both `printer` and `prepared_for`. Round two found that merely separating them
/// was not enough, because `printer` has a second effect: `server.py:2138` reads it as `target`
/// and `QueueStore.add` stores it as `target_printer` — and `compatible()` SHORT-CIRCUITS on that
/// field:
///
/// ```python
/// target = entry.get("target_printer")
/// if target:
///     return printer.get("id") == target      # <- never looks at prepared_for
/// pf = entry.get("prepared_for") or {}
/// ... brand and model comparison ...
/// ```
///
/// So any value in `printer` makes the check a pure id match against the destination, which this
/// app then starts on — true by construction, every time. The guard was still off; the leak had
/// only moved.
///
/// With `printer` absent, `target_printer` is `None`, `compatible()` falls through to comparing
/// the brand and model recorded in `prepared_for`, and `QueueService.start` raises
/// `422 "<file> was prepared for <X>, not for <Y>."` — a real refusal in the hub's own words.
/// The destination is supplied later by `queue_start`, which is where it belongs.
pub fn queue_add_body(path: &str, prepared_for: &str) -> serde_json::Value {
    serde_json::json!({
        "path": path,
        "prepared_for": prepared_for,
    })
}

/// THE BODY OF `POST /v1/queue` WHEN THE FILE IS A SLICE THIS APP JUST MADE, with the name the customer knows it by.
///
/// The hub names a queue entry after its file, and Orca writes every slice to `plate_1.gcode`, so without `name`
/// the queue would list a job called "plate_1.gcode". The phone sends the model's name for the same reason. Like
/// `queue_add_body` it carries `prepared_for` and NO `printer`: `printer` becomes `target_printer` and switches off
/// the hub's brand-and-model check (see `queue_add_body`).
pub fn queue_add_named_body(path: &str, prepared_for: &str, name: &str) -> serde_json::Value {
    serde_json::json!({
        "path": path,
        "prepared_for": prepared_for,
        "name": name,
    })
}

/// THE BODY OF `POST /v1/slicer/slice`: a model, a printer and the three presets, and NOTHING ELSE.
///
/// No `overrides`, no `proposals`, no `locks`, no `request`. That is what makes the slice "as the preset is":
/// the hub then slices once and builds no plan. The phone adds `overrides` from its settings editor and
/// `request`/`proposals` from the assistant; this screen has neither, and a key slipping in here would change what
/// every slice from the Mac means without anyone choosing to. `vendor` is the chosen machine's, as the phone sends it.
pub fn slice_body(
    model_path: &str,
    printer_id: &str,
    vendor: Option<&str>,
    machine: &str,
    process: &str,
    filament: &str,
) -> serde_json::Value {
    let mut b = serde_json::json!({
        "model_path": model_path,
        "printer": printer_id,
        "machine": machine,
        "process": process,
        "filament": filament,
    });
    if let Some(v) = vendor {
        b["vendor"] = serde_json::json!(v);
    }
    b
}

#[derive(Debug)]
pub enum HubError {
    /// Nothing answered on the port. The hub is not running -- which is a sentence the customer
    /// can act on, unlike "connection refused".
    NotRunning,
    /// The hub answered 401. The token this app holds is no longer accepted.
    NotPaired,
    /// The hub refused, and said why. Both sentences are its own.
    ///
    /// `rejected` is the hub's per-setting refusals (a slice it would not start names each setting it refused and why),
    /// each one a sentence of the hub's own, verbatim and in the order it sent them. Empty for every other refusal.
    ///
    /// `retry_after_s` is how long the hub asked this app to wait before asking again (the `Retry-After` header, or the body's
    /// `retry_after_s`): a camera it cannot reach answers 503 with it, and the live camera loop honours it. `None` = not said.
    Refused { status: u16, reason: String, fix: Option<String>, rejected: Vec<String>, retry_after_s: Option<u64> },
    /// Through the relay: the hub is online and never acknowledged this computer's request. The
    /// shape of a computer the hub has removed -- or a hub that is busy. See `RelayFailure::Silent`.
    HubSilent(String),
    /// Anything else.
    Other(String),
}

impl std::fmt::Display for HubError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            HubError::NotRunning => write!(
                f,
                "PrinterPilot's hub is not running on this computer, so there is nothing to show yet."
            ),
            HubError::NotPaired => write!(
                f,
                "This app is no longer signed in to the hub. Restarting it will pair it again."
            ),
            HubError::Refused { reason, fix, rejected, .. } => {
                match fix {
                    Some(fx) if !fx.is_empty() => write!(f, "{reason} {fx}")?,
                    _ => write!(f, "{reason}")?,
                }
                // One line each under the headline: the hub's own words for WHICH setting and WHY.
                for line in rejected {
                    write!(f, "\n{line}")?;
                }
                Ok(())
            }
            HubError::HubSilent(e) | HubError::Other(e) => write!(f, "{e}"),
        }
    }
}

/// What a call to the hub came back with, whichever way it travelled.
struct Raw {
    status: u16,
    body: Vec<u8>,
    content_type: Option<String>,
    /// `X-Picture-Source` (or the relay envelope's `picture_source`): which kind of picture a picture route sent.
    picture_source: Option<String>,
    /// `Retry-After`, when the answer carried one (direct door only; the relay's envelope carries the body's `retry_after_s`).
    retry_after: Option<String>,
}

enum Transport {
    /// HTTP to a hub reachable at an address: the hub's own machine, or a LAN address.
    Direct { base: String, token: String, http: reqwest::Client },
    /// Sealed envelopes through the relay. **There is no address in this variant**, which is the
    /// point: a desktop that is not on the hub's machine has no LAN path to fall back to, and a
    /// request that cannot reach the hub through the relay fails rather than trying one.
    Relay(RelayClient),
}

pub struct Hub {
    transport: Transport,
    /// How long ONE request may take, when it is not the ordinary fifteen seconds. Set only by `patient`.
    wait: Option<Duration>,
}

impl Hub {
    pub fn new(base: impl Into<String>, token: impl Into<String>) -> Result<Hub, HubError> {
        let http = reqwest::Client::builder()
            // A 15-second ceiling, not a short one. A folder listing that has to stat 68 files,
            // some of them 400 MB, is slow the first time and must not be cut off mid-answer.
            .timeout(Duration::from_secs(15))
            .connect_timeout(Duration::from_secs(3))
            // The hub is on loopback. A proxy picked up from the environment would send the
            // bearer token to it, and would fail to connect anyway.
            .no_proxy()
            .build()
            .map_err(|_| HubError::Other(COULD_NOT_REACH.to_string()))?;
        Ok(Hub { transport: Transport::Direct { base: base.into(), token: token.into(), http }, wait: None })
    }

    /// The same hub, reached through the relay. No token: the relay pairing IS the credential.
    pub fn via_relay(client: RelayClient) -> Hub {
        Hub { transport: Transport::Relay(client), wait: None }
    }

    /// The same hub, willing to wait `wait` for each answer instead of the ordinary fifteen seconds (direct) or forty
    /// (relay). For a call the hub itself is allowed to spend minutes on: a model inspect or edit runs in a sandbox
    /// for up to 120 s, behind any other model job. Without this the app would give up at 15 s, say it had lost touch
    /// with the hub, and the hub would go on to SAVE the edit anyway -- a new Library model the customer was told did
    /// not happen, and a retry that makes a second one.
    pub fn patient(mut self, wait: Duration) -> Hub {
        if let Transport::Relay(c) = self.transport {
            self.transport = Transport::Relay(c.with_request_timeout(wait));
        }
        self.wait = Some(wait);
        self
    }

    /// Can this door carry a file? Only the direct one: the relay carries JSON. Asked BEFORE a file is made, so a refusal costs nothing.
    pub fn carries_files(&self) -> bool {
        matches!(self.transport, Transport::Direct { .. })
    }

    /// The longest this Hub will wait for one answer: what `patient` set, else the ordinary ceiling.
    pub fn longest_wait(&self) -> Duration {
        self.wait.unwrap_or(match &self.transport {
            Transport::Direct { .. } => Duration::from_secs(15),
            Transport::Relay(c) => c.request_timeout(),
        })
    }

    fn url(&self, path: &str) -> String {
        match &self.transport {
            Transport::Direct { base, .. } => format!("{}{}", base.trim_end_matches('/'), path),
            Transport::Relay(_) => path.to_string(),
        }
    }

    /// THE ONE PLACE A REQUEST LEAVES THIS APP. Every call below goes through here, so "does it
    /// work off the hub's machine" is a question about this function and nothing else.
    ///
    /// `path` carries any query string already percent-encoded (the direct door appends it as it
    /// is); the relay door splits it into the `query` map the tunnel expects.
    async fn send(&self, method: &str, path: &str, body: Option<&serde_json::Value>) -> Result<Raw, HubError> {
        match &self.transport {
            Transport::Direct { token, http, .. } => {
                let m = reqwest::Method::from_bytes(method.as_bytes()).map_err(|_| HubError::Other(COULD_NOT_REACH.to_string()))?;
                let mut rb = http
                    .request(m, self.url(path))
                    .bearer_auth(token)
                    .header("Accept", "application/json");
                if let Some(b) = body {
                    rb = rb.json(b);
                }
                if let Some(w) = self.wait {
                    rb = rb.timeout(w);
                }
                let resp = rb.send().await.map_err(classify_transport)?;
                let status = resp.status().as_u16();
                let content_type = resp
                    .headers()
                    .get(reqwest::header::CONTENT_TYPE)
                    .and_then(|v| v.to_str().ok())
                    .map(str::to_string);
                let picture_source = resp
                    .headers()
                    .get("X-Picture-Source")
                    .and_then(|v| v.to_str().ok())
                    .map(str::to_string);
                let retry_after = resp
                    .headers()
                    .get(reqwest::header::RETRY_AFTER)
                    .and_then(|v| v.to_str().ok())
                    .map(str::to_string);
                let body = resp.bytes().await.map_err(|_| HubError::Other(COULD_NOT_REACH.to_string()))?.to_vec();
                Ok(Raw { status, body, content_type, picture_source, retry_after })
            }
            Transport::Relay(client) => {
                let (route, query) = split_query(path);
                let r = client
                    .request(method, &route, &query, body.cloned())
                    .await
                    .map_err(|f| match f {
                        crate::relay::client::RelayFailure::Silent { .. } => HubError::HubSilent(f.message()),
                        other => HubError::Other(other.message()),
                    })?;
                Ok(raw_from_relay(r))
            }
        }
    }

    async fn get_bytes(&self, path: &str) -> Result<(Vec<u8>, Option<String>), HubError> {
        let raw = self.send("GET", path, None).await?;
        if raw.status == 401 {
            return Err(HubError::NotPaired);
        }
        if !(200..300).contains(&raw.status) {
            return Err(refusal_with_retry(raw.status, &raw.body, raw.retry_after.as_deref()));
        }
        Ok((raw.body, raw.content_type))
    }

    async fn get_json<T: serde::de::DeserializeOwned>(&self, path: &str) -> Result<T, HubError> {
        let (body, _) = self.get_bytes(path).await?;
        serde_json::from_slice(&body).map_err(|_| {
            HubError::Other("The hub's answer could not be read. Try again in a moment.".to_string())
        })
    }

    /// Every printer and its live state: `GET /v1/printers`.
    pub async fn printers(&self) -> Result<Vec<Printer>, HubError> {
        self.get_json("/v1/printers").await
    }

    /// Put the printers in a new order: `PUT /v1/printers/order` `{order: [every id]}` -> `{order}` as now kept. The ONE order
    /// the phone shares. Changes the hub's list order and nothing on a printer.
    pub async fn printers_set_order(&self, order: &[String]) -> Result<Vec<String>, HubError> {
        let v = self.put_json("/v1/printers/order", serde_json::json!({ "order": order })).await?;
        Ok(v.get("order")
            .and_then(|o| o.as_array())
            .map(|a| a.iter().filter_map(|s| s.as_str().map(str::to_string)).collect())
            .unwrap_or_else(|| order.to_vec()))
    }

    /// One printer: `GET /v1/printers/{id}`.
    pub async fn printer(&self, printer_id: &str) -> Result<Printer, HubError> {
        self.get_json(&format!("/v1/printers/{}", encode_query_value(printer_id))).await
    }

    /// The two charts' data: `GET /v1/printers/{id}/analytics` -> `{speed_graph, eta_history}`.
    /// The objects Klipper knows on the plate, for skipping: `GET /v1/printers/{id}/objects`. A READ.
    pub async fn objects(&self, printer_id: &str) -> Result<serde_json::Value, HubError> {
        self.get_json(&format!("/v1/printers/{}/objects", encode_query_value(printer_id))).await
    }

    /// THE ONE WRITE THE PRINTER SCREEN MAKES: `POST /v1/printers/{id}/commands`, the hub's state-bound command route.
    /// The answer is returned as the hub gave it, status AND body, because 409, 428, 422, 502 and 503 are not errors
    /// here: each is a real answer with its own screen (see `controls::interpret`). Only a 401 is an error, since
    /// it means this app is no longer paired. The hub decides every safety rule; this only carries the request.
    pub async fn command(&self, printer_id: &str, body: &serde_json::Value) -> Result<(u16, serde_json::Value), HubError> {
        let path = format!("/v1/printers/{}/commands", encode_query_value(printer_id));
        let raw = self.send("POST", &path, Some(body)).await?;
        if raw.status == 401 {
            return Err(HubError::NotPaired);
        }
        let parsed = if raw.body.is_empty() {
            serde_json::Value::Null
        } else {
            serde_json::from_slice(&raw.body).unwrap_or(serde_json::Value::Null)
        };
        Ok((raw.status, parsed))
    }

    /// One call to the model-sites routes (`/v1/sites/...`): the status AND the body, because 409 (`fetch_via_client`),
    /// 503 (a site backed off, with a fallback address) and 404 are answers with their own screens. Only a 401 is an
    /// error (this app is no longer paired). The caller has already checked the path (`sites::path_ok`).
    pub async fn sites_request(&self, method: &str, path: &str, body: Option<&serde_json::Value>) -> Result<(u16, serde_json::Value), HubError> {
        let raw = self.send(method, path, body).await?;
        if raw.status == 401 {
            return Err(HubError::NotPaired);
        }
        let parsed = if raw.body.is_empty() {
            serde_json::Value::Null
        } else {
            serde_json::from_slice(&raw.body).unwrap_or(serde_json::Value::Null)
        };
        Ok((raw.status, parsed))
    }

    /// One of the printer-page panel reads (`panels.rs` names the routes): `GET /v1/printers/{id}/<tail>`. Returns the
    /// status AND the body, because 404 ("this printer does not have it") and 409 (endstops while printing) are answers
    /// with their own meaning here, not failures. Only a 401 is an error. A READ.
    pub async fn panel_get(&self, printer_id: &str, tail: &str) -> Result<(u16, serde_json::Value), HubError> {
        let path = format!("/v1/printers/{}/{}", encode_query_value(printer_id), tail);
        let raw = self.send("GET", &path, None).await?;
        if raw.status == 401 {
            return Err(HubError::NotPaired);
        }
        let parsed = if raw.body.is_empty() {
            serde_json::Value::Null
        } else {
            serde_json::from_slice(&raw.body).unwrap_or(serde_json::Value::Null)
        };
        Ok((raw.status, parsed))
    }

    /// `POST /v1/printers/{id}/source/fetch` (`printer_source::fetch_body`): the person has asked for ONE named file from the
    /// maker's public firmware repository, and the hub downloads it. Nothing is sent to the printer.
    pub async fn source_fetch(&self, printer_id: &str, body: serde_json::Value) -> Result<serde_json::Value, HubError> {
        self.post_json(&format!("/v1/printers/{}/source/fetch", encode_query_value(printer_id)), body).await
    }

    /// The files on a printer: `GET /v1/printers/{id}/files`. A READ. Raw JSON so `start.rs` keeps every row it can read.
    pub async fn printer_files(&self, printer_id: &str) -> Result<serde_json::Value, HubError> {
        self.get_json(&format!("/v1/printers/{}/files", encode_query_value(printer_id))).await
    }

    /// THE PRE-START READ: `GET /v1/printers/{id}/files/tools?path=`. Which colours a file needs and which head the hub
    /// suggests for each. Read-only; nothing reaches the printer.
    pub async fn file_tools(&self, printer_id: &str, path: &str) -> Result<serde_json::Value, HubError> {
        self.get_json(&format!(
            "/v1/printers/{}/files/tools?path={}",
            encode_query_value(printer_id),
            encode_query_value(path)
        ))
        .await
    }

    /// BEFORE STARTING A QUEUED JOB on a printer whose start needs a tray mapping (the H3C): `GET /v1/queue/{id}/tools?
    /// printer=<id>`. The colours the job was sliced with and the trays loaded now (`trays.rs`). Read-only.
    pub async fn queue_tools(&self, entry_id: &str, printer_id: &str) -> Result<serde_json::Value, HubError> {
        self.get_json(&format!(
            "/v1/queue/{}/tools?printer={}",
            encode_query_value(entry_id),
            encode_query_value(printer_id)
        ))
        .await
    }

    /// The trays loaded on a Bambu: `GET /v1/printers/{id}/trays` (`trays.rs`). Read-only, from the printer's own report.
    pub async fn printer_trays(&self, printer_id: &str) -> Result<serde_json::Value, HubError> {
        self.get_json(&format!("/v1/printers/{}/trays", encode_query_value(printer_id))).await
    }

    /// The picture of a file stored on the printer: `GET /v1/printers/{id}/files/thumbnail?path=` (the phone's
    /// `PictureRequest.printerFile`). A 404 with the hub's sentence is "no picture, and why".
    pub async fn printer_file_picture(&self, printer_id: &str, path: &str) -> Result<PrintPicture, HubError> {
        let p = format!(
            "/v1/printers/{}/files/thumbnail?path={}",
            encode_query_value(printer_id),
            encode_query_value(path)
        );
        let raw = self.send("GET", &p, None).await?;
        if raw.status == 401 {
            return Err(HubError::NotPaired);
        }
        interpret_picture(raw.status, raw.body, raw.content_type, raw.picture_source)
    }

    /// The picture of a file in the PrinterPilot folder or the Library (`GET /v1/files/thumbnail?path=`), through the same
    /// reading as every other picture: the image, the hub's sentence for having none, or PENDING while the hub is still
    /// drawing it (202). `thumbnail` above flattens a 202 to "no picture", which left a file being drawn on a generic tile
    /// for good (Mac sweep).
    pub async fn file_picture(&self, path: &str, small: bool) -> Result<PrintPicture, HubError> {
        let p = format!(
            "/v1/files/thumbnail?path={}&size={}",
            encode_query_value(path),
            if small { "small" } else { "large" }
        );
        let raw = self.send("GET", &p, None).await?;
        if raw.status == 401 {
            return Err(HubError::NotPaired);
        }
        interpret_picture(raw.status, raw.body, raw.content_type, raw.picture_source)
    }

    /// Raw JSON so `printer_detail.rs` can read each series on its own terms.
    pub async fn analytics(&self, printer_id: &str) -> Result<serde_json::Value, HubError> {
        self.get_json(&format!("/v1/printers/{}/analytics", encode_query_value(printer_id))).await
    }

    /// One still from a printer's camera: `GET /v1/cameras/{id}/snapshot`. `Ok(None)` when the hub
    /// answered with something that is not a picture. A refusal (the camera is off, the printer is
    /// asleep) is an ERROR carrying the hub's own sentence, not `None`: the screen must be able to
    /// say why there is no picture rather than show an empty box.
    pub async fn camera_snapshot(&self, camera_id: &str) -> Result<Option<Vec<u8>>, HubError> {
        let (body, ctype) = self.get_bytes(&format!("/v1/cameras/{}/snapshot", encode_query_value(camera_id))).await?;
        Ok(if ctype.as_deref().map(|c| c.starts_with("image/")).unwrap_or(false) { Some(body) } else { None })
    }

    /// The LIVE camera: `GET /v1/cameras/{id}/live`, a `multipart/x-mixed-replace` stream of JPEG frames the hub keeps
    /// open for as long as it is read (`hub/printerpilot_hub/server.py` `cam_live`). A READ.
    ///
    /// Direct only. The relay's tunnel carries one answer per request, never a stream (the phone measured a 501), so on
    /// the relay this answers `None` and the caller shows fresh snapshots instead, saying how often they come. The
    /// ordinary fifteen-second ceiling would cut a live picture off after fifteen seconds, so this one request waits a day.
    pub async fn camera_live(&self, camera_id: &str) -> Result<Option<reqwest::Response>, HubError> {
        match &self.transport {
            Transport::Direct { token, http, .. } => {
                let resp = http
                    .get(self.url(&format!("/v1/cameras/{}/live", encode_query_value(camera_id))))
                    .bearer_auth(token)
                    .header("Accept", "multipart/x-mixed-replace, image/jpeg")
                    .timeout(Duration::from_secs(24 * 60 * 60))
                    .send()
                    .await
                    .map_err(classify_transport)?;
                let status = resp.status().as_u16();
                if status == 401 {
                    return Err(HubError::NotPaired);
                }
                if !(200..300).contains(&status) {
                    let retry = resp.headers().get(reqwest::header::RETRY_AFTER).and_then(|v| v.to_str().ok()).map(str::to_string);
                    let body = resp.bytes().await.map(|b| b.to_vec()).unwrap_or_default();
                    return Err(refusal_with_retry(status, &body, retry.as_deref()));
                }
                Ok(Some(resp))
            }
            Transport::Relay(_) => Ok(None),
        }
    }

    /// The customer's PrinterPilot folder: `GET /v1/folder/files`.
    pub async fn folder(&self) -> Result<Folder, HubError> {
        self.get_json("/v1/folder/files").await
    }

    /// Rename one file in the PrinterPilot folder: `POST /v1/folder/rename` `{path, name}` (`folderedit::rename_body`). The status
    /// AND the body come back, because a 404, 409 (name taken) or 422 is an answer with its own sentence. Only a 401 is an error.
    pub async fn folder_rename(&self, path: &str, name: &str) -> Result<(u16, serde_json::Value), HubError> {
        self.folder_write("/v1/folder/rename", crate::folderedit::rename_body(path, name)).await
    }

    /// Move one file in the PrinterPilot folder to the Mac's Trash: `POST /v1/folder/delete` `{path}`. A move, never an unlink.
    pub async fn folder_trash(&self, path: &str) -> Result<(u16, serde_json::Value), HubError> {
        self.folder_write("/v1/folder/delete", crate::folderedit::trash_body(path)).await
    }

    async fn folder_write(&self, route: &str, body: serde_json::Value) -> Result<(u16, serde_json::Value), HubError> {
        let raw = self.send("POST", route, Some(&body)).await?;
        if raw.status == 401 {
            return Err(HubError::NotPaired);
        }
        let parsed = if raw.body.is_empty() { serde_json::Value::Null } else { serde_json::from_slice(&raw.body).unwrap_or(serde_json::Value::Null) };
        Ok((raw.status, parsed))
    }

    /// This file's slicer facts: `GET /v1/printers/{id}/files/metadata?path=`. A READ.
    pub async fn printer_file_metadata(&self, printer_id: &str, path: &str) -> Result<serde_json::Value, HubError> {
        self.get_json(&format!("/v1/printers/{}/files/metadata?path={}", encode_query_value(printer_id), encode_query_value(path))).await
    }

    /// The printer's own recent prints: `GET /v1/printers/{id}/jobs`. A READ.
    pub async fn printer_jobs(&self, printer_id: &str) -> Result<serde_json::Value, HubError> {
        self.get_json(&format!("/v1/printers/{}/jobs", encode_query_value(printer_id))).await
    }

    /// The picture inside a model file: `GET /v1/files/thumbnail?path=...&size=small|large`.
    ///
    /// `Ok(None)` for "this file has no picture", which the hub reports as a 404 with a reason.
    /// That is a normal answer and not an error: 3 of the live folder's 68 files have none, and
    /// an unsliced 3MF says `has_thumbnail: true` and then 404s, by design. The row draws its
    /// kind icon instead.
    pub async fn thumbnail(&self, path: &str, small: bool) -> Result<Option<Vec<u8>>, HubError> {
        let p = format!(
            "/v1/files/thumbnail?path={}&size={}",
            encode_query_value(path),
            if small { "small" } else { "large" }
        );
        match self.get_bytes(&p).await {
            Ok((body, ctype)) => {
                // Guard against a JSON body arriving with a 200: an <img> fed JSON shows a
                // broken-image glyph, which reads as the app failing rather than the file having
                // no picture.
                if ctype.as_deref().map(|c| c.starts_with("image/")).unwrap_or(false) {
                    Ok(Some(body))
                } else {
                    Ok(None)
                }
            }
            Err(HubError::Refused { status: 404, .. }) => Ok(None),
            Err(e) => Err(e),
        }
    }

    /// A picture of a print or file, from the hub's one resolver. `address` is one of the hub's picture routes
    /// (`picture_address_ok`), `small` picks the list size. See `print_picture.py` for the order the hub tries things in.
    pub async fn picture(&self, address: &str, small: bool) -> Result<PrintPicture, HubError> {
        if !picture_address_ok(address) {
            return Err(HubError::Other("That is not a picture address.".to_string()));
        }
        let p = format!("{}?size={}", address, if small { "small" } else { "large" });
        let raw = self.send("GET", &p, None).await?;
        if raw.status == 401 {
            return Err(HubError::NotPaired);
        }
        interpret_picture(raw.status, raw.body, raw.content_type, raw.picture_source)
    }

    /// One printer's PRINTS, newest first: `GET /v1/printers/{id}/prints`. Returned as raw JSON values so
    /// `jobs.rs` can decode them one at a time and keep every row it can read (the phone's `LossyList`).
    pub async fn prints(&self, printer_id: &str) -> Result<Vec<serde_json::Value>, HubError> {
        self.get_json(&format!("/v1/printers/{}/prints", encode_query_value(printer_id))).await
    }

    /// What the print ledger recorded about each attempt on one printer: `GET /v1/ledger/attempts`.
    ///
    /// A hub without the ledger answers 404, and that is an ordinary answer ("nothing recorded"), not
    /// an error: the job screen then shows only what the History row itself knows.
    pub async fn ledger_attempts(&self, printer_id: &str) -> Result<Vec<serde_json::Value>, HubError> {
        let p = format!("/v1/ledger/attempts?printer_id={}&limit=200", encode_query_value(printer_id));
        match self.get_json(&p).await {
            Err(HubError::Refused { status: 404, .. }) => Ok(Vec::new()),
            other => other,
        }
    }

    /// The slicer settings one print was sliced with: `GET /v1/ledger/attempts/{id}/settings`. `Ok(None)` is the hub's 404:
    /// it recorded none for that print (its reason is in the body, and the screen says it in its own words).
    pub async fn ledger_settings(&self, attempt_id: &str) -> Result<Option<serde_json::Value>, HubError> {
        match self.get_json(&crate::printdetails::settings_path(attempt_id)).await {
            Err(HubError::Refused { status: 404, .. }) => Ok(None),
            other => other.map(Some),
        }
    }

    /// The bed mesh as it was when one print began: `GET /v1/ledger/attempts/{id}/bed-mesh`. Always answers for a known print.
    pub async fn ledger_bed_mesh(&self, attempt_id: &str) -> Result<serde_json::Value, HubError> {
        self.get_json(&crate::printdetails::bed_path(attempt_id)).await
    }

    /// The customer's answer to "how many parts came out usable?": `POST /v1/ledger/attempts/{id}/usable`
    /// `{usable, attempted}`. A note in the hub's LEDGER; it addresses no printer. `body` comes from `printdetails::usable_body`.
    pub async fn set_usable_parts(&self, attempt_id: &str, body: serde_json::Value) -> Result<serde_json::Value, HubError> {
        self.post_json(&crate::printdetails::usable_path(attempt_id), body).await
    }

    /// The pictures of one recording, oldest first, thinned by the hub to at most `max`:
    /// `GET /v1/recordings/{job}/index?max=`.
    pub async fn recording_index(&self, job_id: &str, max: u32) -> Result<Vec<serde_json::Value>, HubError> {
        self.get_json(&format!("/v1/recordings/{}/index?max={max}", encode_query_value(job_id))).await
    }

    /// A printer's recordings, newest first: `GET /v1/printers/{id}/recordings`. Raw values so the Cameras screen
    /// can keep every row it can read.
    pub async fn recordings(&self, printer_id: &str) -> Result<Vec<serde_json::Value>, HubError> {
        self.get_json(&format!("/v1/printers/{}/recordings", encode_query_value(printer_id))).await
    }

    /// ONE WINDOW of a recording's index: `GET /v1/recordings/{job}/index?from=&to=&limit=`, times in epoch
    /// milliseconds (which the hub's `parse_at` reads). This is the only way the Cameras screen asks for an index,
    /// so it can never ask for the whole of a 14,000-picture print.
    pub async fn recording_window(
        &self,
        job_id: &str,
        from_ms: i64,
        to_ms: Option<i64>,
        limit: u32,
    ) -> Result<Vec<serde_json::Value>, HubError> {
        let mut p = format!("/v1/recordings/{}/index?from={from_ms}&limit={limit}", encode_query_value(job_id));
        if let Some(t) = to_ms {
            p.push_str(&format!("&to={t}"));
        }
        self.get_json(&p).await
    }

    /// One picture from a recording: `GET /v1/recordings/{job}/thumb/{at}` or `/frame/{at}`.
    /// `Ok(None)` when the hub holds no frame near that time (404), which is a normal answer.
    pub async fn recording_picture(&self, job_id: &str, at: &str, thumb: bool) -> Result<Option<Vec<u8>>, HubError> {
        let p = format!(
            "/v1/recordings/{}/{}/{}",
            encode_query_value(job_id),
            if thumb { "thumb" } else { "frame" },
            encode_query_value(at)
        );
        match self.get_bytes(&p).await {
            Ok((body, ctype)) => {
                if ctype.as_deref().map(|c| c.starts_with("image/")).unwrap_or(false) {
                    Ok(Some(body))
                } else {
                    Ok(None)
                }
            }
            Err(HubError::Refused { status: 404, .. }) => Ok(None),
            Err(e) => Err(e),
        }
    }

    /// Put a file in the queue: `POST /v1/queue`.
    ///
    /// **`prepared_for` AND `printer` ARE TWO DIFFERENT THINGS, and conflating them switches off
    /// a safety check.** Found in review, and it was wrong in the first version of this file.
    ///
    /// `prepared_for` is the printer the G-code was SLICED FOR. The hub's `compatible()`
    /// (`print_queue.py:195-207`) reads it and refuses a file whose brand and model do not match
    /// the destination, because *"G-code is written for one machine, and a file on a different
    /// machine is a crash waiting to happen."* `printer` is where the customer wants it to GO.
    ///
    /// The first version passed the destination as BOTH, which made `pf.printer_id ==
    /// printer.id` true by construction — so `compatible()` returned true for every pairing and
    /// an SV08 file could be sent to the Snapmaker U1 on one tap. The check was not weakened by
    /// the hub; it was fed an answer by this app.
    ///
    /// This app does not know what a file was sliced for, so it no longer claims to: the caller
    /// must supply `prepared_for` separately, and it comes from the customer (who does know,
    /// helped by a filename hint). Only G-code is accepted here
    /// (`print_queue.FILE_SUFFIXES`); a 3MF or STL has to be sliced first.
    pub async fn queue_add(&self, path: &str, prepared_for: &str) -> Result<serde_json::Value, HubError> {
        self.post_json("/v1/queue", queue_add_body(path, prepared_for)).await
    }

    /// Send it and start it: `POST /v1/queue/{id}/start`.
    ///
    /// `send_anyway` is NEVER set on this path (the Files "Print this file" sheet). It overrides the
    /// hub's pre-flight STOP, and the hub's own contract says an app must not ask a customer to agree to
    /// something it has not shown them. A 412 carries the report. The one place the override can be
    /// asked for is the Queue screen's "Send anyway" button, which exists only after that report has been
    /// shown, and it goes through `queue_start_checked` below, not through here.
    pub async fn queue_start(&self, entry_id: &str, printer: &str) -> Result<serde_json::Value, HubError> {
        self.post_json(
            &format!("/v1/queue/{}/start", encode_query_value(entry_id)),
            queue_start_body(printer, false),
        )
        .await
    }

    /// The Queue screen's Start and Send anyway: the same route as `queue_start`, but a refusal keeps the
    /// hub's pre-flight report, because the screen has to show it and decide from it whether "Send anyway"
    /// is offered (the phone's `QueueFailure.canSendAnyway`). `send_anyway` is true only when the customer
    /// pressed that button.
    ///
    /// `trays` is the tray picker's answer on a printer whose start needs one (`queue_start_body_mapped`); None sends the
    /// plain body, byte for byte what it always was.
    pub async fn queue_start_checked(
        &self,
        entry_id: &str,
        printer: &str,
        send_anyway: bool,
        trays: Option<&crate::trays::TrayStart>,
    ) -> Result<serde_json::Value, StartRefusal> {
        let path = format!("/v1/queue/{}/start", encode_query_value(entry_id));
        let body = match trays {
            Some(t) => queue_start_body_mapped(printer, send_anyway, t),
            None => queue_start_body(printer, send_anyway),
        };
        let raw = self.send("POST", &path, Some(&body)).await.map_err(StartRefusal::plain)?;
        if raw.status == 401 {
            return Err(StartRefusal::plain(HubError::NotPaired));
        }
        if !(200..300).contains(&raw.status) {
            let parsed = serde_json::from_slice::<serde_json::Value>(&raw.body).ok();
            let preflight = parsed.as_ref().and_then(|v| v.get("preflight").cloned()).filter(|p| !p.is_null());
            let flag = |k: &str| parsed.as_ref().and_then(|v| v.get(k)).and_then(|b| b.as_bool()).unwrap_or(false);
            return Err(StartRefusal {
                error: refusal(raw.status, &raw.body),
                preflight,
                needs_tray_confirmation: flag("needs_tray_confirmation"),
                colour_mismatch: flag("colour_mismatch"),
            });
        }
        if raw.body.is_empty() {
            return Ok(serde_json::Value::Null);
        }
        serde_json::from_slice(&raw.body)
            .map_err(|_| StartRefusal::plain(HubError::Other("The hub's answer could not be read. Try again in a moment.".to_string())))
    }

    /// Take an entry out of the queue: `DELETE /v1/queue/{id}`.
    ///
    /// **This is cleanup after a refusal, and it is not optional.** `QueueStore.add` does
    /// `shutil.copyfile(source, dest)` — it keeps its OWN COPY of the file. His G-code runs to
    /// 450 MB, so a refused start that leaves the entry behind leaves 450 MB behind with it, and
    /// every retry adds another. This Mac has already been filled to zero bytes once by scratch
    /// files. Found in review.
    pub async fn queue_remove(&self, entry_id: &str) -> Result<(), HubError> {
        let raw = self
            .send("DELETE", &format!("/v1/queue/{}", encode_query_value(entry_id)), None)
            .await?;
        if raw.status == 401 {
            return Err(HubError::NotPaired);
        }
        // 404 means it is already gone, which is the outcome this asked for.
        if !(200..300).contains(&raw.status) && raw.status != 404 {
            return Err(refusal(raw.status, &raw.body));
        }
        Ok(())
    }

    /// The whole queue and which printers are free for it: `GET /v1/queue` -> `{entries, ready}`.
    /// Raw JSON so `queue.rs` can shape it and so the order of `entries` (print order) is kept as sent.
    pub async fn queue(&self) -> Result<serde_json::Value, HubError> {
        self.get_json("/v1/queue").await
    }

    /// Put the queue in a new order: `PUT /v1/queue/order` `{order: [every id once]}` -> the new
    /// `{entries, ready}`. Changes the hub's list and nothing on a printer. The hub refuses (409)
    /// an order that leaves an id out, so a stale screen cannot drop a job by reordering.
    pub async fn queue_reorder(&self, order: &[String]) -> Result<serde_json::Value, HubError> {
        self.put_json("/v1/queue/order", serde_json::json!({ "order": order })).await
    }

    /// How the send is going: `GET /v1/queue/{id}/transfer`.
    pub async fn queue_transfer(&self, entry_id: &str) -> Result<serde_json::Value, HubError> {
        self.get_json(&format!("/v1/queue/{}/transfer", encode_query_value(entry_id)))
            .await
    }

    /// The machine, print-profile and filament presets Orca ships for one printer: `GET /v1/slicer/presets?printer=`.
    /// Raw JSON so `slicing.rs` reads it. Cheap: it lists profile files and runs nothing.
    pub async fn slicer_presets(&self, printer_id: &str) -> Result<serde_json::Value, HubError> {
        self.get_json(&format!("/v1/slicer/presets?printer={}", encode_query_value(printer_id))).await
    }

    /// Start a slice: `POST /v1/slicer/slice` -> the job, at once (202). It produces a file under the hub's own data
    /// directory and touches no printer. The hub runs ONE slice at a time and queues the rest.
    pub async fn slicer_slice(&self, body: serde_json::Value) -> Result<serde_json::Value, HubError> {
        self.post_json("/v1/slicer/slice", body).await
    }

    /// The objects in a model, with the settings and height ranges each already carries, and which settings one object (and
    /// one height range) may carry: `POST /v1/slicer/objects`. A READ, although it is a POST: the hub opens the file and
    /// changes nothing. `plate` is a plate number (counted from 1), or None for every plate. A big project is read slowly, so
    /// call it through `patient(OBJECTS_WAIT)`, as the phone waits 120 s.
    pub async fn slicer_objects(&self, model_path: &str, plate: Option<i64>) -> Result<serde_json::Value, HubError> {
        let mut body = serde_json::json!({ "model_path": model_path });
        if let Some(n) = plate.filter(|n| *n > 0) {
            body["plate"] = serde_json::json!(n);
        }
        self.post_json("/v1/slicer/objects", body).await
    }

    /// The same read with a body the caller built: the paint screen names the slice's presets (and its printer) so the reply
    /// also lists the filaments the colour brush can use (`slice_paint::objects_body`). A READ, as above.
    pub async fn slicer_objects_body(&self, body: serde_json::Value) -> Result<serde_json::Value, HubError> {
        self.post_json("/v1/slicer/objects", body).await
    }

    /// "Ask for a change": `POST /v1/ask/slice`. The hub's own assistant (the subscription it is signed in to; this app
    /// holds no key) proposes setting changes, the hub checks each against Orca's settings list and STARTS ONE SLICE with
    /// the ones it applied. Minutes long (a model call, then two slices): call it through `patient`, from one button.
    pub async fn ask_slice(&self, body: serde_json::Value) -> Result<serde_json::Value, HubError> {
        self.post_json("/v1/ask/slice", body).await
    }

    /// What a finished slice's changes did: `GET /v1/slicer/jobs/{id}/plan`. A READ. The hub answers 404 with its own
    /// sentence when the job changed no settings, and 409 while the slice is still running or after it failed.
    pub async fn slicer_plan(&self, job_id: &str) -> Result<serde_json::Value, HubError> {
        self.get_json(&format!("/v1/slicer/jobs/{}/plan", encode_query_value(job_id))).await
    }

    /// Every setting Orca has, with its unit, its choices' names and where Orca's own dialog puts it:
    /// `GET /v1/slicer/schema`. About 350 KB, so it is asked for once and kept (`slicer_settings.rs`). A READ.
    pub async fn slicer_schema(&self) -> Result<serde_json::Value, HubError> {
        self.get_json("/v1/slicer/schema").await
    }

    /// What one machine + process + filament choice holds, and what Orca uses for the rest:
    /// `GET /v1/slicer/preset?machine=&process=&filament=[&printer=][&vendor=]`. A READ, but the hub answers the first
    /// look for a combination by running a check slice of a small cube in Orca (about a second), so nothing calls
    /// it except opening "All settings".
    pub async fn slicer_preset(
        &self,
        printer_id: &str,
        vendor: Option<&str>,
        machine: &str,
        process: &str,
        filament: &str,
    ) -> Result<serde_json::Value, HubError> {
        let mut path = format!(
            "/v1/slicer/preset?machine={}&process={}&filament={}&printer={}",
            encode_query_value(machine),
            encode_query_value(process),
            encode_query_value(filament),
            encode_query_value(printer_id)
        );
        if let Some(v) = vendor {
            path.push_str(&format!("&vendor={}", encode_query_value(v)));
        }
        self.get_json(&path).await
    }

    /// The customer's saved slicer presets for one printer: `GET /v1/slicer/my-presets?printer=` -> `{presets: [...]}`.
    pub async fn my_slicer_presets(&self, printer_id: &str) -> Result<serde_json::Value, HubError> {
        self.get_json(&format!("/v1/slicer/my-presets?printer={}", encode_query_value(printer_id))).await
    }

    /// Save a new named preset: `POST /v1/slicer/my-presets` -> `201 {preset}`. Changes the hub's own list of presets and
    /// nothing else: no slice, no printer.
    pub async fn my_slicer_preset_create(&self, body: serde_json::Value) -> Result<serde_json::Value, HubError> {
        self.post_json("/v1/slicer/my-presets", body).await
    }

    /// Replace a saved preset's settings: `PUT /v1/slicer/my-presets/{id}` -> `200 {preset}`. The hub's own list only.
    pub async fn my_slicer_preset_update(&self, id: &str, body: serde_json::Value) -> Result<serde_json::Value, HubError> {
        self.put_json(&format!("/v1/slicer/my-presets/{}", encode_query_value(id)), body).await
    }

    /// Remove a saved preset: `DELETE /v1/slicer/my-presets/{id}` -> `200 {deleted: id}`, or the hub's 404 when it is already gone.
    /// The hub's own list only: Orca's presets are never touched.
    pub async fn my_slicer_preset_delete(&self, id: &str) -> Result<(), HubError> {
        self.delete_checked(&format!("/v1/slicer/my-presets/{}", encode_query_value(id))).await
    }

    /// Where a slice is: `GET /v1/slicer/jobs/{id}`. The hub keeps jobs in memory, so a restart makes this a 404.
    pub async fn slicer_job(&self, job_id: &str) -> Result<serde_json::Value, HubError> {
        self.get_json(&format!("/v1/slicer/jobs/{}", encode_query_value(job_id))).await
    }

    /// Orca's calibration prints for one printer (and filament, when chosen), and those not offered:
    /// `GET /v1/slicer/calibrations?printer=[&filament=]`. A READ; the hub touches no printer.
    pub async fn slicer_calibrations(&self, printer_id: &str, filament: Option<&str>) -> Result<serde_json::Value, HubError> {
        self.get_json(&calibrations_path(printer_id, filament)).await
    }

    /// Slice one calibration print: `POST /v1/slicer/calibrations/{test}` -> the job, at once (202). It makes a G-code
    /// file on the hub's Mac and PRINTS NOTHING; the job is followed with `slicer_job`.
    pub async fn slicer_calibration_start(&self, test: &str, body: serde_json::Value) -> Result<serde_json::Value, HubError> {
        self.post_json(&format!("/v1/slicer/calibrations/{}", encode_query_value(test)), body).await
    }

    // ---- OrcaSlicer's version, the 2.5 preview and colour mixing (`slicer_orca.rs`, `slice_mix.rs`).

    /// `GET /v1/slicer/version`: is the installed OrcaSlicer the one the settings list is for (`orca_version_check`), and is the
    /// 2.5 preview switched on (`orca_preview`). A READ. The hub waits for the version read here, so it can take a few seconds.
    pub async fn slicer_version(&self) -> Result<serde_json::Value, HubError> {
        self.get_json("/v1/slicer/version").await
    }

    /// `GET /v1/slicer/version?printer=<id>`: the same answer, with `can_mix` (and `mix_engine`) for THAT printer (hub: the H3C
    /// mixes with Bambu Studio whatever the hub's OrcaSlicer can do). A READ. `404` for an unknown printer; a hub older than
    /// the parameter ignores it and answers for OrcaSlicer.
    pub async fn slicer_version_for(&self, printer_id: &str) -> Result<serde_json::Value, HubError> {
        self.get_json(&format!("/v1/slicer/version?printer={}", encode_query_value(printer_id))).await
    }

    /// `GET /v1/slicer/schema?orca=preview`: the OrcaSlicer 2.5 preview's settings list, with what is new, removed and changed.
    /// A READ, about as big as the normal list, so it is asked for once and kept (`slicer_orca.rs`). `409` while the preview is off.
    pub async fn slicer_schema_preview(&self) -> Result<serde_json::Value, HubError> {
        self.get_json("/v1/slicer/schema?orca=preview").await
    }

    /// `POST /v1/slicer/compare`: slice the same request with the normal OrcaSlicer and with the 2.5 preview, to compare.
    /// TWO SLICES on the hub's Mac and nothing sent to any printer. Called from the "Compare with 2.5" click only.
    pub async fn slicer_compare_start(&self, body: serde_json::Value) -> Result<serde_json::Value, HubError> {
        self.post_json("/v1/slicer/compare", body).await
    }

    /// `GET /v1/slicer/compare/{id}`: where a comparison is, and its plain-English summary once both slices finished. A READ.
    pub async fn slicer_compare(&self, compare_id: &str) -> Result<serde_json::Value, HubError> {
        self.get_json(&format!("/v1/slicer/compare/{}", encode_query_value(compare_id))).await
    }

    /// `POST /v1/slicer/mix/suggest`: mixes of the loaded colours nearest a target colour, and the predicted colour of one mix.
    /// Arithmetic on the hub (no OrcaSlicer, no printer), so a READ although it is a POST.
    pub async fn slicer_mix_suggest(&self, body: serde_json::Value) -> Result<serde_json::Value, HubError> {
        self.post_json("/v1/slicer/mix/suggest", body).await
    }

    /// `POST /v1/slicer/mix/estimate`: how many extra tool changes, and roughly how much more time, a mix adds. Counted from the
    /// model's height on the hub, without slicing: a READ.
    pub async fn slicer_mix_estimate(&self, body: serde_json::Value) -> Result<serde_json::Value, HubError> {
        self.post_json("/v1/slicer/mix/estimate", body).await
    }

    // ---- Spoolman (`spool_preset.rs`).

    /// `GET /v1/printers/{id}/filament/spoolman`: the printer's Spoolman spools, `available: false` when it has none. A READ;
    /// the hub reads Spoolman through the printer's Moonraker proxy and writes nothing there.
    pub async fn spoolman_spools(&self, printer_id: &str) -> Result<serde_json::Value, HubError> {
        self.get_json(&format!("/v1/printers/{}/filament/spoolman", encode_query_value(printer_id))).await
    }

    /// `POST /v1/slicer/my-presets/from-spool`: make (or refresh) ONE filament preset in the hub's My presets from a spool.
    /// The only write is the hub's own presets file: nothing is sent to Spoolman or to the printer.
    pub async fn my_preset_from_spool(&self, printer_id: &str, spool_id: i64) -> Result<serde_json::Value, HubError> {
        self.post_json("/v1/slicer/my-presets/from-spool", serde_json::json!({ "printer": printer_id, "spool_id": spool_id })).await
    }

    /// `GET /v1/slicer/filament-profiles/search?q=[&printer=]&limit=`: filament profiles the installed OrcaSlicer ships, from every
    /// vendor, best first (`profile_finder.rs`). A READ of Orca's bundled folder on the hub's computer; nothing is fetched online.
    pub async fn filament_profiles_search(&self, q: &str, printer: Option<&str>, limit: u32) -> Result<serde_json::Value, HubError> {
        let mut path = format!("/v1/slicer/filament-profiles/search?q={}&limit={limit}", encode_query_value(q));
        if let Some(p) = printer.filter(|p| !p.is_empty()) {
            path.push_str(&format!("&printer={}", encode_query_value(p)));
        }
        self.get_json(&path).await
    }

    /// `POST /v1/slicer/my-presets/from-profile`: import one found profile as ONE preset in the hub's My presets. The only write
    /// is the hub's own presets file: nothing under OrcaSlicer, nothing to a printer.
    pub async fn my_preset_from_profile(&self, printer_id: &str, profile: &str, vendor: Option<&str>) -> Result<serde_json::Value, HubError> {
        let mut body = serde_json::json!({ "printer": printer_id, "profile": profile });
        if let Some(v) = vendor.filter(|v| !v.is_empty()) {
            body["vendor"] = serde_json::json!(v);
        }
        self.post_json("/v1/slicer/my-presets/from-profile", body).await
    }

    // ---- A logo from a picture (`cad/flow.rs`).

    /// `GET /v1/cad/designs/{id}/revisions/{rev}/colours[?printer=]`: a logo's colours and the head each prints from (and, with a
    /// printer, where each would go on its reels now). A READ; `422` for a design that is not a logo.
    pub async fn cad_colours(&self, design: &str, revision: &str, printer: Option<&str>) -> Result<serde_json::Value, HubError> {
        let mut path = format!("/v1/cad/designs/{}/revisions/{}/colours", cad_segment(design)?, cad_segment(revision)?);
        if let Some(p) = printer.filter(|p| !p.is_empty()) {
            path.push_str(&format!("?printer={}", encode_query_value(p)));
        }
        self.get_json(&path).await
    }

    /// The Library, as the hub lists it: `GET /v1/library`. Cheap: it reads an index and runs nothing.
    pub async fn library(&self) -> Result<serde_json::Value, HubError> {
        self.get_json("/v1/library").await
    }

    /// Which G-code and which source model the hub keeps for one print: `GET /v1/print-files?printer=&file=`. A READ.
    /// An older hub answers 404 for the route; the caller treats any error as "the hub cannot say".
    pub async fn print_files(&self, printer_id: &str, file: &str) -> Result<serde_json::Value, HubError> {
        self.get_json(&format!(
            "/v1/print-files?printer={}&file={}",
            encode_query_value(printer_id),
            encode_query_value(file)
        ))
        .await
    }

    /// `GET /v1/print-files?printer=&file=[&started_at=]`: the same read, naming WHICH run of a file name when the caller
    /// knows (a name can be printed twice). A READ; any error is "the hub cannot say".
    pub async fn print_files_at(&self, printer_id: &str, file: &str, started_at: Option<&str>) -> Result<serde_json::Value, HubError> {
        self.get_json(&print_files_path("/v1/print-files", printer_id, file, started_at)).await
    }

    /// "Print on a different printer" for one past print: `GET /v1/print-elsewhere?printer=&file=[&started_at=]`. A READ: the
    /// model to re-slice and every other printer with the colours it reports loaded, and whether it can take it and why not.
    pub async fn print_elsewhere(&self, printer_id: &str, file: &str, started_at: Option<&str>) -> Result<serde_json::Value, HubError> {
        self.get_json(&print_files_path("/v1/print-elsewhere", printer_id, file, started_at)).await
    }

    /// Where each copy of a print sits on the plate: `GET /v1/print-files/plate?printer=&file=[&started_at=]`. A READ. An
    /// older hub answers 404; the caller treats any error as "no layout" and the viewer draws the model as it always did.
    pub async fn plate_layout(&self, printer_id: &str, file: &str, started_at: Option<&str>) -> Result<serde_json::Value, HubError> {
        self.get_json(&print_files_path("/v1/print-files/plate", printer_id, file, started_at)).await
    }

    /// Candidates for the model a print was made from: `POST /v1/print-files/find-original`. The hub only OFFERS; it links
    /// nothing. The first answer is slow (it measures the print's shape and searches two sites), so callers use `patient`.
    pub async fn find_original(&self, printer_id: &str, file: &str) -> Result<serde_json::Value, HubError> {
        self.post_json(
            "/v1/print-files/find-original",
            serde_json::json!({"printer": printer_id, "file": file, "online": true}),
        )
        .await
    }

    /// The customer picked a model as a print's original: `POST /v1/print-files/link`. Answers the print's `files` object.
    pub async fn link_original(&self, body: serde_json::Value) -> Result<serde_json::Value, HubError> {
        self.post_json("/v1/print-files/link", body).await
    }

    /// The slicer settings a kept G-code was sliced with: `GET /v1/files/gcode/settings?path=`. A READ; 404 in words
    /// when the file carries none.
    pub async fn gcode_settings(&self, path: &str) -> Result<serde_json::Value, HubError> {
        self.get_json(&format!("/v1/files/gcode/settings?path={}", encode_query_value(path))).await
    }

    /// How big a printer's plate is: `GET /v1/printers/{id}/bed`. `known: false` is an answer, not a failure. A READ.
    pub async fn bed_size(&self, printer_id: &str) -> Result<serde_json::Value, HubError> {
        self.get_json(&format!("/v1/printers/{}/bed", encode_query_value(printer_id))).await
    }

    /// A model's triangles and colours: `POST /v1/preview/model` `{path}` or `{adapt_job}`. A READ on the hub: it opens
    /// the file and writes nothing. Plain JSON both ways, so it crosses the relay too.
    pub async fn preview_model(&self, body: serde_json::Value) -> Result<serde_json::Value, HubError> {
        self.post_json("/v1/preview/model", body).await
    }

    /// A slice's layers: `POST /v1/preview/toolpaths` `{job}` or `{path}`, with `from` for a window of geometry. A READ:
    /// the hub opens the G-code for reading and sends nothing to any printer (`server.py`, `preview_toolpaths`).
    pub async fn preview_toolpaths(&self, body: serde_json::Value) -> Result<serde_json::Value, HubError> {
        self.post_json("/v1/preview/toolpaths", body).await
    }

    /// What is inside a Library model: `POST /v1/cad/model/inspect`. It READS and writes nothing, but the hub does the
    /// reading in a sandbox under a lock (CPU-heavy, up to 120 s), so this is called from a click and never on a timer.
    /// The body is exactly `{"base": {"model": id}}`: the hub's default frame (as it prints) is the one the screen shows.
    pub async fn model_inspect(&self, model_id: &str) -> Result<serde_json::Value, HubError> {
        self.post_json("/v1/cad/model/inspect", serde_json::json!({ "base": { "model": model_id } })).await
    }

    /// Apply steps to a Library 3MF and save the result as a NEW Library model: `POST /v1/cad/model/edit`. The original
    /// is never opened for writing and no printer is addressed. CPU-heavy; called from one button and nowhere else.
    pub async fn model_edit(&self, body: serde_json::Value) -> Result<serde_json::Value, HubError> {
        self.post_json("/v1/cad/model/edit", body).await
    }

    /// The distance between two points on a Library model, plate millimetres: `POST /v1/cad/model/measure`. A READ (nothing
    /// is saved, no printer is addressed). With snapping the hub reads the model in a sandbox, so call it patiently.
    pub async fn model_measure(&self, body: serde_json::Value) -> Result<serde_json::Value, HubError> {
        self.post_json("/v1/cad/model/measure", body).await
    }

    /// Turn a STEP file in the Library into a printable STL saved as a NEW Library model: `POST /v1/cad/model/from-step`.
    /// The STEP file is never written and no printer is addressed. Called from one button and nowhere else.
    pub async fn model_from_step(&self, body: serde_json::Value) -> Result<serde_json::Value, HubError> {
        self.post_json("/v1/cad/model/from-step", body).await
    }

    /// Whether a model is built from loose pieces: `POST /v1/fuse/inspect`. READS a model file (3MF or STL) and writes
    /// nothing; no printer is addressed. Called from a click and never on a timer.
    pub async fn fuse_inspect(&self, body: serde_json::Value) -> Result<serde_json::Value, HubError> {
        self.post_json("/v1/fuse/inspect", body).await
    }

    /// Fuse a 3MF's loose pieces into a NEW file: `POST /v1/fuse/apply`. The original is never edited and no printer is
    /// addressed. Called from one button and nowhere else.
    pub async fn fuse_apply(&self, body: serde_json::Value) -> Result<serde_json::Value, HubError> {
        self.post_json("/v1/fuse/apply", body).await
    }

    /// Cut into, or add onto, a Library model: `POST /v1/cad/mesh`. Saves a NEW Library model (an STL mesh); the original is
    /// never touched and no printer is addressed. CPU-heavy (a sandbox, up to two minutes); called from one button only.
    pub async fn mesh_combine(&self, body: serde_json::Value) -> Result<serde_json::Value, HubError> {
        self.post_json("/v1/cad/mesh", body).await
    }

    /// The shape library: `GET /v1/cad/shapes`. Pure data on the hub (it never loads the design engine). A READ.
    pub async fn cad_shapes(&self) -> Result<serde_json::Value, HubError> {
        self.get_json("/v1/cad/shapes").await
    }

    /// A light mesh of each named shape at its defaults: `GET /v1/cad/shapes/thumbnails?ids=`. Built once on the hub and cached
    /// there; one answer is capped so it fits through the relay, and says what did not fit. A READ.
    pub async fn cad_shape_thumbnails(&self, ids: &[String]) -> Result<serde_json::Value, HubError> {
        if ids.is_empty() {
            return self.get_json("/v1/cad/shapes/thumbnails").await;
        }
        self.get_json(&format!("/v1/cad/shapes/thumbnails?ids={}", encode_query_value(&ids.join(",")))).await
    }

    /// A light mesh of ONE shape with these settings: `POST /v1/cad/preview` `{kind, params}`. The answer is a binary STL. A READ
    /// on the hub, whatever the verb: it builds a picture and keeps nothing. A setting the shape cannot take is a 422 with the
    /// hub's own sentence.
    pub async fn cad_preview(&self, body: &serde_json::Value) -> Result<Vec<u8>, HubError> {
        let raw = self.send("POST", "/v1/cad/preview", Some(body)).await?;
        if raw.status == 401 {
            return Err(HubError::NotPaired);
        }
        if !(200..300).contains(&raw.status) {
            return Err(refusal(raw.status, &raw.body));
        }
        Ok(raw.body)
    }

    /// Make a design: `POST /v1/cad/designs` `{part, intent}`. THE ONE WRITE of "Start from a basic shape": it saves a new design in
    /// the hub's Library. No printer is addressed. Called from the Build it button and nowhere else.
    pub async fn cad_create_design(&self, body: serde_json::Value) -> Result<serde_json::Value, HubError> {
        self.post_json("/v1/cad/designs", body).await
    }

    /// `POST /v1/cad/sketch/solve` `{sketch}`: the hub moves a sketch's points until its rules hold and says how many measurements
    /// are missing. A READ: nothing is written and no printer is addressed (pure geometry on the hub).
    pub async fn cad_sketch_solve(&self, body: serde_json::Value) -> Result<serde_json::Value, HubError> {
        self.post_json("/v1/cad/sketch/solve", body).await
    }

    // ---- The design workbench (`cad.rs`). Every id below is checked to be ONE path segment before it is put into a path.

    /// `GET /v1/cad/vocabulary`, as the bytes the hub sent: the order of the operations is read from the text.
    pub async fn cad_vocabulary_bytes(&self) -> Result<Vec<u8>, HubError> {
        Ok(self.get_bytes("/v1/cad/vocabulary").await?.0)
    }

    /// `GET /v1/cad/designs`: the designs, each with its newest version and how many there are.
    pub async fn cad_designs(&self) -> Result<serde_json::Value, HubError> {
        self.get_json("/v1/cad/designs").await
    }

    /// `GET /v1/cad/designs/{id}`: one design and every version of it.
    pub async fn cad_design(&self, design: &str) -> Result<serde_json::Value, HubError> {
        self.get_json(&format!("/v1/cad/designs/{}", cad_segment(design)?)).await
    }

    /// `GET /v1/cad/designs/{id}/revisions/{rev}`: one version, with the steps it was built from and the hub's checks.
    pub async fn cad_revision(&self, design: &str, revision: &str) -> Result<serde_json::Value, HubError> {
        self.get_json(&format!("/v1/cad/designs/{}/revisions/{}", cad_segment(design)?, cad_segment(revision)?)).await
    }

    /// `GET .../revisions/{rev}/export?format=`: the model of one version as a file (`stl`, `3mf`, `step`, `glb`). A READ.
    pub async fn cad_export(&self, design: &str, revision: &str, format: &str) -> Result<Vec<u8>, HubError> {
        let path = format!("/v1/cad/designs/{}/revisions/{}/export?format={}", cad_segment(design)?, cad_segment(revision)?, encode_query_value(format));
        Ok(self.get_bytes(&path).await?.0)
    }

    /// `POST /v1/cad/designs/{id}/revisions`: ONE new version of a design. THE WRITE of Save on a design that already exists.
    pub async fn cad_revise(&self, design: &str, body: serde_json::Value) -> Result<serde_json::Value, HubError> {
        self.post_json(&format!("/v1/cad/designs/{}/revisions", cad_segment(design)?), body).await
    }

    /// `POST /v1/cad/designs/{id}/assets`: a PNG, JPEG or SVG kept WITH the design, for a lettering-with-a-picture step. The body is the
    /// raw file, so only the direct door can send it (the relay carries JSON). Refused before anything is sent otherwise.
    pub async fn cad_add_asset(&self, design: &str, bytes: Vec<u8>) -> Result<serde_json::Value, HubError> {
        let Transport::Direct { token, http, .. } = &self.transport else {
            return Err(HubError::Other(CAD_PICTURE_NEEDS_DIRECT.to_string()));
        };
        let resp = http
            .post(self.url(&format!("/v1/cad/designs/{}/assets", cad_segment(design)?)))
            .bearer_auth(token)
            .header("Accept", "application/json")
            .header("Content-Type", "application/octet-stream")
            .timeout(Duration::from_secs(120))
            .body(bytes)
            .send()
            .await
            .map_err(classify_transport)?;
        let status = resp.status().as_u16();
        let body = resp.bytes().await.map_err(|_| HubError::Other(COULD_NOT_REACH.to_string()))?;
        if status == 401 {
            return Err(HubError::NotPaired);
        }
        if !(200..300).contains(&status) {
            return Err(refusal(status, &body));
        }
        serde_json::from_slice(&body).map_err(|_| HubError::Other("The hub's answer about the picture could not be read. Try again in a moment.".to_string()))
    }

    /// `POST /v1/cad/designs/{id}/revert`: ONE new version with an older one's steps. Nothing is deleted.
    pub async fn cad_revert(&self, design: &str, body: serde_json::Value) -> Result<serde_json::Value, HubError> {
        self.post_json(&format!("/v1/cad/designs/{}/revert", cad_segment(design)?), body).await
    }

    /// `POST .../revisions/{rev}/print-time`: the slicer on the hub's Mac measures one version. Answers the job (202).
    pub async fn cad_print_time(&self, design: &str, revision: &str) -> Result<serde_json::Value, HubError> {
        self.post_json(&format!("/v1/cad/designs/{}/revisions/{}/print-time", cad_segment(design)?, cad_segment(revision)?), serde_json::json!({})).await
    }

    /// `GET /v1/cad/jobs/{id}`: the print-time job.
    pub async fn cad_job(&self, job: &str) -> Result<serde_json::Value, HubError> {
        self.get_json(&format!("/v1/cad/jobs/{}", cad_segment(job)?)).await
    }

    /// Whether an AI is set up on the hub and what can be asked: `GET /v1/ask`. Cheap; it makes no model call.
    pub async fn ask_capabilities(&self) -> Result<serde_json::Value, HubError> {
        self.get_json("/v1/ask").await
    }

    /// `POST /v1/ask/why`: an explanation built from what the hub recorded. With nothing recorded the hub does not ask a
    /// model. Changes nothing.
    pub async fn ask_why(&self, body: serde_json::Value) -> Result<serde_json::Value, HubError> {
        self.post_json("/v1/ask/why", body).await
    }

    /// `POST /v1/ask/design`: the hub's model WRITES the geometry, the hub builds and checks it, and a part that passed is
    /// STORED as a design. Minutes long; call it through `patient`. Called from one button.
    pub async fn ask_design(&self, body: serde_json::Value) -> Result<serde_json::Value, HubError> {
        self.post_json("/v1/ask/design", body).await
    }

    /// `POST /v1/ask/design/{id}/discard`: undo for `ask_design`. The hub refuses once the design has been changed.
    pub async fn ask_design_discard(&self, design_id: &str) -> Result<serde_json::Value, HubError> {
        self.post_json(&format!("/v1/ask/design/{}/discard", encode_query_value(design_id)), serde_json::json!({})).await
    }

    /// `POST /v1/ask/design/options`: three to five different designs, each written, built and checked on the hub's Mac and
    /// kept there as a SET. Nothing is a design until one is chosen. The slowest ask there is; call it through `patient`.
    pub async fn ask_design_options(&self, body: serde_json::Value) -> Result<serde_json::Value, HubError> {
        self.post_json("/v1/ask/design/options", body).await
    }

    /// `GET /v1/ask/design/options/{id}/{n}/model`: the STL of one offered design, the very bytes that were built and checked.
    /// A READ. The set id is one path segment, checked before it reaches a path.
    pub async fn ask_design_option_model(&self, set: &str, n: u32) -> Result<Vec<u8>, HubError> {
        Ok(self.get_bytes(&format!("/v1/ask/design/options/{}/{}/model", cad_segment(set)?, n)).await?.0)
    }

    /// `POST /v1/ask/design/options/{id}/choose`: the chosen option becomes a design, stored from the bytes that were checked.
    /// THE WRITE of this flow. The hub throws the rest of the set away.
    pub async fn ask_design_option_choose(&self, set: &str, body: serde_json::Value) -> Result<serde_json::Value, HubError> {
        self.post_json(&format!("/v1/ask/design/options/{}/choose", cad_segment(set)?), body).await
    }

    /// `POST /v1/ask/design/options/{id}/discard`: none of them; the whole set is thrown away and nothing is stored.
    pub async fn ask_design_options_discard(&self, set: &str) -> Result<serde_json::Value, HubError> {
        self.post_json(&format!("/v1/ask/design/options/{}/discard", cad_segment(set)?), serde_json::json!({})).await
    }

    /// `POST /v1/ask/ai-search`, stage 1.
    pub async fn ask_ai_search(&self, body: serde_json::Value) -> Result<serde_json::Value, HubError> {
        self.post_json("/v1/ask/ai-search", body).await
    }

    /// `POST /v1/ask/ai-search/similar`, stage 2.
    pub async fn ask_ai_search_similar(&self, body: serde_json::Value) -> Result<serde_json::Value, HubError> {
        self.post_json("/v1/ask/ai-search/similar", body).await
    }

    /// `GET /v1/prints/asks?order=newest&limit=N`: every print nobody has answered, newest first. A read.
    pub async fn print_asks(&self, limit: u32) -> Result<serde_json::Value, HubError> {
        self.get_json(&format!("/v1/prints/asks?order=newest&limit={limit}")).await
    }

    /// `POST /v1/prints/asks/dismiss-older` `{older_than_days}`: dismisses every waiting question older than that.
    /// Changes the hub's record of the questions and nothing on a printer.
    pub async fn print_asks_dismiss_older(&self, days: u32) -> Result<serde_json::Value, HubError> {
        self.post_json("/v1/prints/asks/dismiss-older", crate::howwasit::dismiss_older_body(days)).await
    }

    /// `POST /v1/prints/{key}/answer` `{rating, note?}`: the customer's answer, stored on the hub. Changes the hub's
    /// record of the question and nothing on a printer.
    pub async fn print_answer(&self, key: &str, body: serde_json::Value) -> Result<serde_json::Value, HubError> {
        self.post_json(&format!("/v1/prints/{}/answer", path_key(key)), body).await
    }

    /// `POST /v1/prints/{key}/diagnose`: why it came out like that. Runs the customer's AI on the hub, so it can take
    /// minutes; call it through `patient`. Words only.
    pub async fn print_diagnose(&self, key: &str, body: serde_json::Value) -> Result<serde_json::Value, HubError> {
        self.post_json(&format!("/v1/prints/{}/diagnose", path_key(key)), body).await
    }

    /// `POST /v1/prints/{key}/photos`: ONE photo of the print, multipart (the hub reads parts named `file`).
    ///
    /// **Only on the direct door.** A relay request is one sealed JSON envelope and cannot carry a multipart body, which
    /// is the phone's limit too (`RelayHubClient.addPrintAskPhoto` throws `needsDirectConnection`). The refusal is a
    /// sentence, not a silent drop, and it is made BEFORE anything is sent.
    pub async fn print_photo(&self, key: &str, jpeg: &[u8]) -> Result<(), HubError> {
        let Transport::Direct { token, http, .. } = &self.transport else {
            return Err(HubError::Other(PHOTO_NEEDS_DIRECT.to_string()));
        };
        let boundary = format!("pp-{:032x}", rand::random::<u128>());
        let resp = http
            .post(self.url(&format!("/v1/prints/{}/photos", path_key(key))))
            .bearer_auth(token)
            .header("Accept", "application/json")
            .header("Content-Type", format!("multipart/form-data; boundary={boundary}"))
            .timeout(Duration::from_secs(120))
            .body(multipart_photo_body(&boundary, jpeg))
            .send()
            .await
            .map_err(classify_transport)?;
        let status = resp.status().as_u16();
        let body = resp.bytes().await.map_err(|_| HubError::Other(COULD_NOT_REACH.to_string()))?;
        if status == 401 {
            return Err(HubError::NotPaired);
        }
        if !(200..300).contains(&status) {
            return Err(refusal(status, &body));
        }
        Ok(())
    }

    /// `GET /v1/health`: the hub's own report on itself. A read; Settings shows the print-recording space from it.
    pub async fn health(&self) -> Result<serde_json::Value, HubError> {
        self.get_json("/v1/health").await
    }

    /// `GET /v1/chat/memory`: the notes the in-app assistant keeps between conversations. A read.
    pub async fn chat_memory(&self) -> Result<serde_json::Value, HubError> {
        self.get_json("/v1/chat/memory").await
    }

    /// `DELETE /v1/chat/memory/{id}`: forget one note. Unlike `queue_remove`, a 404 is NOT swallowed: the phone shows
    /// the hub's "I do not have a note with that number" and so does this.
    pub async fn chat_memory_forget(&self, id: i64) -> Result<(), HubError> {
        self.delete_checked(&format!("/v1/chat/memory/{id}")).await
    }

    /// `DELETE /v1/chat/memory`: forget every note.
    pub async fn chat_memory_forget_all(&self) -> Result<(), HubError> {
        self.delete_checked("/v1/chat/memory").await
    }

    /// `GET /v1/chat/threads`: every conversation, newest activity first. Summaries only, so it never grows with a conversation.
    pub async fn chat_threads(&self) -> Result<serde_json::Value, HubError> {
        self.get_json("/v1/chat/threads").await
    }

    /// `POST /v1/chat/threads`: a new, empty conversation. Answers 201 `{thread_id}`.
    pub async fn chat_thread_create(&self) -> Result<serde_json::Value, HubError> {
        self.post_json("/v1/chat/threads", serde_json::json!({})).await
    }

    /// ONE PAGE of a conversation. `query` comes from `chat::Walk::query()` and always carries `paged=1`: a thread read with
    /// no parameters is the whole transcript, which the relay refuses once it passes about 1 MiB. There is deliberately no
    /// method here that asks for the whole thing.
    pub async fn chat_thread_page(&self, thread_id: &str, query: &str) -> Result<serde_json::Value, HubError> {
        self.get_json(&format!("/v1/chat/threads/{}?{query}", path_key(thread_id))).await
    }

    /// `DELETE /v1/chat/threads/{id}`: the hub refuses with a 409 and its own sentence while a turn is running in it.
    pub async fn chat_thread_delete(&self, thread_id: &str) -> Result<(), HubError> {
        self.delete_checked(&format!("/v1/chat/threads/{}", path_key(thread_id))).await
    }

    /// `POST /v1/chat/threads/{id}/turns`: says something. 202 `{job_id, state}`.
    pub async fn chat_turn(&self, thread_id: &str, body: serde_json::Value) -> Result<serde_json::Value, HubError> {
        self.post_json(&format!("/v1/chat/threads/{}/turns", path_key(thread_id)), body).await
    }

    /// `POST /v1/chat/threads/{id}/stop`: 202 `{stopping, job_id}` while a turn runs, 409 when nothing is running.
    pub async fn chat_stop(&self, thread_id: &str) -> Result<serde_json::Value, HubError> {
        self.post_json(&format!("/v1/chat/threads/{}/stop", path_key(thread_id)), serde_json::json!({})).await
    }

    /// The three calls that put a file on the hub for one conversation (`chat/attachments.py`): begin, chunks, complete.
    pub async fn chat_attachment_begin(&self, thread_id: &str, body: serde_json::Value) -> Result<serde_json::Value, HubError> {
        self.post_json(&format!("/v1/chat/threads/{}/attachments", path_key(thread_id)), body).await
    }

    pub async fn chat_attachment_chunk(&self, thread_id: &str, attachment_id: &str, body: serde_json::Value) -> Result<serde_json::Value, HubError> {
        self.post_json(&format!("/v1/chat/threads/{}/attachments/{}/chunks", path_key(thread_id), path_key(attachment_id)), body).await
    }

    pub async fn chat_attachment_complete(&self, thread_id: &str, attachment_id: &str) -> Result<serde_json::Value, HubError> {
        self.post_json(&format!("/v1/chat/threads/{}/attachments/{}/complete", path_key(thread_id), path_key(attachment_id)), serde_json::json!({})).await
    }

    /// `GET /v1/chat/threads/{id}/attachments/{aid}?offset&length`: one piece of a picture the assistant sent (read-only).
    pub async fn chat_attachment_piece(&self, thread_id: &str, attachment_id: &str, query: &str) -> Result<serde_json::Value, HubError> {
        self.get_json(&format!("/v1/chat/threads/{}/attachments/{}?{query}", path_key(thread_id), path_key(attachment_id))).await
    }

    /// `GET /v1/chat/jobs/{id}`. Jobs live in the hub's memory only: after a restart this is a 404, which is ordinary.
    pub async fn chat_job(&self, job_id: &str) -> Result<serde_json::Value, HubError> {
        self.get_json(&format!("/v1/chat/jobs/{}", path_key(job_id))).await
    }

    /// Clear: `DELETE /v1/printers/{id}/alerts?scope=live|resolved|all`, the phone's `HubAPI.clearAlerts`, no body. It
    /// deletes the hub's STORED alert rows for that printer and nothing else; it is not a printer command.
    pub async fn clear_alerts(&self, printer_id: &str, scope: crate::alerts::ClearScope) -> Result<(), HubError> {
        self.delete_checked(&crate::alerts::clear_path(printer_id, scope)).await
    }

    /// One alert only: `DELETE /v1/printers/{id}/alerts?scope=live&id=<alert id>`. See `alerts::clear_one_path`.
    pub async fn clear_alert(&self, printer_id: &str, alert_id: &str) -> Result<(), HubError> {
        self.delete_checked(&crate::alerts::clear_one_path(printer_id, alert_id)).await
    }

    /// Undo of a Dismiss / It's fine: `POST .../alerts/{alert}/restore` -> whether the hub showed it again.
    pub async fn restore_alert(&self, printer_id: &str, alert_id: &str) -> Result<bool, HubError> {
        let v = self.post_json(&crate::alerts::restore_path(printer_id, alert_id), serde_json::json!({})).await?;
        Ok(crate::alerts::restored(&v))
    }

    /// "Try the controls again": `POST /v1/printers/{id}/controls/retry` -> `{forgotten, capabilities}`. Sends nothing to the printer.
    /// A hub that predates it answers 404 (`HubError::Refused { status: 404 }`).
    pub async fn retry_controls(&self, printer_id: &str) -> Result<serde_json::Value, HubError> {
        self.post_json(&crate::controls::retry_path(printer_id), serde_json::json!({})).await
    }

    /// "Plate cleared": `POST /v1/printers/{id}/plate_cleared`. The hub's own bookkeeping (it stops saying "take the part off"
    /// and lets a queued job start); NO printer command. `Ok(false)` from a hub that predates the route (404), which the screen
    /// words as "your Mac needs updating". Any other refusal is an error.
    pub async fn plate_cleared(&self, printer_id: &str) -> Result<bool, HubError> {
        match self.post_json(&plate_cleared_path(printer_id), serde_json::json!({})).await {
            Ok(_) => Ok(true),
            Err(HubError::Refused { status: 404, .. }) => Ok(false),
            Err(e) => Err(e),
        }
    }

    /// The verdict, each printer's freshness and every action card: `GET /v1/overview` (read-only).
    pub async fn overview(&self) -> Result<serde_json::Value, HubError> {
        self.get_json("/v1/overview").await
    }

    // ---------------------------------------------------------------- filament (`filament.rs`)

    /// `GET /v1/printers/{id}/filament`: what is left on the reels in this printer's slots. `Ok(None)` for a 404,
    /// which is a hub without the route (or a printer it does not know): the card is then absent, as on the phone.
    pub async fn printer_filament(&self, printer_id: &str) -> Result<Option<serde_json::Value>, HubError> {
        match self.get_json(&format!("/v1/printers/{}/filament", encode_query_value(printer_id))).await {
            Err(HubError::Refused { status: 404, .. }) => Ok(None),
            Ok(v) => Ok(Some(v)),
            Err(e) => Err(e),
        }
    }

    /// `POST /v1/filament/reels/{id}/weigh`: a weight from the kitchen scales (`filament::weigh_body`).
    pub async fn weigh_reel(&self, reel_id: &str, body: serde_json::Value) -> Result<serde_json::Value, HubError> {
        self.post_json(&format!("/v1/filament/reels/{}/weigh", path_key(reel_id)), body).await
    }

    /// `PUT /v1/printers/{id}/filament/{slot}` with `{"colour_hex"}` and NO `reel_id`: save a colour on the hub's own reel record, for
    /// a printer that stores none (wave 3 (a)). The hub sends nothing to the printer, so it is allowed at any time.
    pub async fn save_reel_colour(&self, printer_id: &str, slot: i64, colour_hex: &str) -> Result<serde_json::Value, HubError> {
        self.put_json(&save_reel_colour_path(printer_id, slot), serde_json::json!({ "colour_hex": colour_hex })).await
    }

    /// `PUT /v1/printers/{id}/filament/{slot}/fullness`: how full a reel set on the printer is (`filament::fullness_body`).
    /// Writes the hub's filament ledger only; nothing reaches the printer.
    pub async fn set_fullness(&self, printer_id: &str, slot: i64, body: serde_json::Value) -> Result<serde_json::Value, HubError> {
        self.put_json(&format!("/v1/printers/{}/filament/{}/fullness", encode_query_value(printer_id), slot), body).await
    }

    /// `POST /v1/filament/reels`: a fresh reel (`filament::new_reel_body`).
    pub async fn create_reel(&self, body: serde_json::Value) -> Result<serde_json::Value, HubError> {
        self.post_json("/v1/filament/reels", body).await
    }

    // ---------------------------------------------------------------- adding, changing and removing a printer
    // (`pairing.rs`). The phone's `HTTPHubClient` "Pairing" section, route for route.

    /// `GET /v1/discover`: the HUB searches its network. Up to 20 s, as the phone allows.
    pub async fn discover(&self) -> Result<serde_json::Value, HubError> {
        self.get_json("/v1/discover").await
    }

    /// `GET /v1/catalogue`.
    pub async fn catalogue(&self) -> Result<serde_json::Value, HubError> {
        self.get_json("/v1/catalogue").await
    }

    /// `GET /v1/printers` as the hub sent it, for the fields `model::Printer` does not keep (the address).
    pub async fn printers_raw(&self) -> Result<serde_json::Value, HubError> {
        self.get_json("/v1/printers").await
    }

    /// `GET /v1/printers/{id}` as the hub sent it.
    pub async fn printer_raw(&self, printer_id: &str) -> Result<serde_json::Value, HubError> {
        self.get_json(&format!("/v1/printers/{}", path_key(printer_id))).await
    }

    /// `POST /v1/printers` with `pairing::add_body`. The hub checks the printer while it answers (up to 40 s, as the
    /// phone allows); a 422 carries its own reason and fix.
    pub async fn add_printer(&self, body: serde_json::Value) -> Result<serde_json::Value, HubError> {
        self.call_json("POST", "/v1/printers", Some(body)).await
    }

    /// `PATCH /v1/printers/{id}` with `pairing::settings_patch` (or the naming step's name and colour).
    pub async fn update_printer(&self, printer_id: &str, body: serde_json::Value) -> Result<serde_json::Value, HubError> {
        self.call_json("PATCH", &format!("/v1/printers/{}", path_key(printer_id)), Some(body)).await
    }

    /// `DELETE /v1/printers/{id}?keep_history=true|false` (`pairing::delete_path`).
    pub async fn delete_printer(&self, printer_id: &str, keep_history: bool) -> Result<serde_json::Value, HubError> {
        self.call_json("DELETE", &crate::pairing::delete_path(printer_id, keep_history), None).await
    }

    // ---------------------------------------------------------------- the camera check, Off/On (`ai_check.rs`)

    /// `GET /v1/notification-prefs`. A READ. An older hub answers 405 or 404 (`ai_check::is_old_hub`).
    pub async fn ai_check_prefs(&self) -> Result<serde_json::Value, HubError> {
        self.get_json(crate::ai_check::READ_PATH).await
    }

    /// `PUT /v1/notification-prefs/ai-check/{printer_id}` `{on}`: ONE printer. There is deliberately no method here for
    /// the whole-copy `PUT /v1/notification-prefs`.
    pub async fn ai_check_put(&self, printer_id: &str, on: bool) -> Result<serde_json::Value, HubError> {
        self.put_json(&crate::ai_check::put_path(printer_id), crate::ai_check::put_body(on)).await
    }

    // ---------------------------------------------------------------- AI helpers and pairing a phone (`settings.rs`)

    pub async fn llm_providers(&self) -> Result<serde_json::Value, HubError> {
        self.get_json("/v1/llm/providers").await
    }

    /// `PUT /v1/llm/providers/{id}`. The body is `settings::save_body`, which cannot carry a key.
    pub async fn llm_save(&self, id: &str, body: serde_json::Value) -> Result<serde_json::Value, HubError> {
        self.call_json("PUT", &format!("/v1/llm/providers/{}", path_key(id)), Some(body)).await
    }

    pub async fn llm_remove(&self, id: &str) -> Result<serde_json::Value, HubError> {
        self.call_json("DELETE", &format!("/v1/llm/providers/{}", path_key(id)), None).await
    }

    /// `POST /v1/llm/probe/{id}`: one real, cheap call (up to 30 s).
    pub async fn llm_probe(&self, id: &str) -> Result<serde_json::Value, HubError> {
        self.call_json("POST", &format!("/v1/llm/probe/{}", path_key(id)), Some(serde_json::json!({}))).await
    }

    pub async fn claude_accounts(&self) -> Result<serde_json::Value, HubError> {
        self.get_json("/v1/llm/claude/accounts").await
    }

    /// `POST /v1/llm/claude/login/start` `{sign_in}` (or `{}` for the standard one).
    pub async fn claude_login_start(&self, sign_in: Option<&str>) -> Result<serde_json::Value, HubError> {
        let body = match sign_in {
            Some(s) => serde_json::json!({ "sign_in": s }),
            None => serde_json::json!({}),
        };
        self.call_json("POST", "/v1/llm/claude/login/start", Some(body)).await
    }

    /// `POST /v1/llm/claude/login/complete` `{code}` (up to 60 s, as the phone allows).
    pub async fn claude_login_complete(&self, code: &str) -> Result<serde_json::Value, HubError> {
        self.call_json("POST", "/v1/llm/claude/login/complete", Some(serde_json::json!({ "code": code }))).await
    }

    /// `POST /v1/llm/claude/use` `{sign_in}`.
    pub async fn claude_use(&self, sign_in: &str) -> Result<serde_json::Value, HubError> {
        self.call_json("POST", "/v1/llm/claude/use", Some(serde_json::json!({ "sign_in": sign_in }))).await
    }

    /// `POST /v1/relay/pairing-code`: a code a phone types. `{code, expires_at_unix, key_fingerprint}`.
    pub async fn relay_pairing_code(&self) -> Result<serde_json::Value, HubError> {
        self.call_json("POST", "/v1/relay/pairing-code", None).await
    }

    /// Any method; a 2xx with no body is `Null`. A refusal keeps the hub's reason and fix.
    async fn call_json(
        &self,
        method: &str,
        path: &str,
        body: Option<serde_json::Value>,
    ) -> Result<serde_json::Value, HubError> {
        let raw = self.send(method, path, body.as_ref()).await?;
        if raw.status == 401 {
            return Err(HubError::NotPaired);
        }
        if !(200..300).contains(&raw.status) {
            return Err(refusal(raw.status, &raw.body));
        }
        if raw.body.is_empty() {
            return Ok(serde_json::Value::Null);
        }
        serde_json::from_slice(&raw.body)
            .map_err(|_| HubError::Other("The hub's answer could not be read. Try again in a moment.".to_string()))
    }

    async fn delete_checked(&self, path: &str) -> Result<(), HubError> {
        let raw = self.send("DELETE", path, None).await?;
        if raw.status == 401 {
            return Err(HubError::NotPaired);
        }
        if !(200..300).contains(&raw.status) {
            return Err(refusal(raw.status, &raw.body));
        }
        Ok(())
    }

    /// `queue_add` for a slice, with the name the queue should show. See `queue_add_named_body`.
    pub async fn queue_add_named(&self, path: &str, prepared_for: &str, name: &str) -> Result<serde_json::Value, HubError> {
        self.post_json("/v1/queue", queue_add_named_body(path, prepared_for, name)).await
    }

    // ---- the Make tab's Prepare flow (`make.rs`). Every body is built there, as the phone builds it.

    /// `POST /v1/adapt/inspect`: what a model was prepared for, and what each printer would do. Reads the file; no slice.
    pub async fn adapt_inspect(&self, path: &str) -> Result<serde_json::Value, HubError> {
        self.post_json("/v1/adapt/inspect", crate::make::inspect_body(path)).await
    }

    /// `POST /v1/adapt/apply`: start an adaptation (202 + the job). `make::apply_body` always says `slice: false`.
    pub async fn adapt_apply(&self, body: serde_json::Value) -> Result<serde_json::Value, HubError> {
        self.post_json("/v1/adapt/apply", body).await
    }

    /// `GET /v1/adapt/jobs/{id}`. A read.
    pub async fn adapt_job(&self, job_id: &str) -> Result<serde_json::Value, HubError> {
        self.get_json(&format!("/v1/adapt/jobs/{}", encode_query_value(job_id))).await
    }

    /// `POST /v1/adapt/jobs/{id}/slice`: slice a PREPARED file exactly as prepared. Called from one button and nowhere else.
    pub async fn adapt_slice(&self, job_id: &str) -> Result<serde_json::Value, HubError> {
        self.post_json(&format!("/v1/adapt/jobs/{}/slice", encode_query_value(job_id)), serde_json::json!({})).await
    }

    /// `POST /v1/adapt/copies`. Status AND body, like `command`: a "too many" 422 carries `max_fit`, which the screen
    /// offers as a number, and `refusal` would drop it. Only a 401 is an error.
    pub async fn adapt_copies(&self, body: serde_json::Value) -> Result<(u16, serde_json::Value), HubError> {
        let raw = self.send("POST", "/v1/adapt/copies", Some(&body)).await?;
        if raw.status == 401 {
            return Err(HubError::NotPaired);
        }
        let parsed = serde_json::from_slice(&raw.body).unwrap_or(serde_json::Value::Null);
        Ok((raw.status, parsed))
    }

    /// `POST /v1/adapt/fits` (`make::fits::fits_body`): how many copies fit on each printer. READ-ONLY on the hub. Status AND
    /// body: a reasonless 404 is an older hub, a 422 carries the hub's sentence about this file. Only a 401 is an error.
    pub async fn adapt_fits(&self, body: serde_json::Value) -> Result<(u16, serde_json::Value), HubError> {
        let raw = self.send("POST", "/v1/adapt/fits", Some(&body)).await?;
        if raw.status == 401 {
            return Err(HubError::NotPaired);
        }
        let parsed = serde_json::from_slice(&raw.body).unwrap_or(serde_json::Value::Null);
        Ok((raw.status, parsed))
    }

    /// `POST /v1/adapt/size-table` (`make::sizes::table_body`): how many copies fit at each size on one printer. READ-ONLY.
    /// Status AND body, like `adapt_fits`. Only a 401 is an error.
    pub async fn adapt_size_table(&self, body: serde_json::Value) -> Result<(u16, serde_json::Value), HubError> {
        let raw = self.send("POST", "/v1/adapt/size-table", Some(&body)).await?;
        if raw.status == 401 {
            return Err(HubError::NotPaired);
        }
        Ok((raw.status, serde_json::from_slice(&raw.body).unwrap_or(serde_json::Value::Null)))
    }

    /// `POST /v1/adapt/size-estimate` (`make::sizes::estimate_body`): time and weight per piece at each size, from a background
    /// slice of ONE piece on the hub. READ-ONLY; the first ask starts it, later asks report on it. Only a 401 is an error.
    pub async fn adapt_size_estimate(&self, body: serde_json::Value) -> Result<(u16, serde_json::Value), HubError> {
        let raw = self.send("POST", "/v1/adapt/size-estimate", Some(&body)).await?;
        if raw.status == 401 {
            return Err(HubError::NotPaired);
        }
        Ok((raw.status, serde_json::from_slice(&raw.body).unwrap_or(serde_json::Value::Null)))
    }

    /// `POST /v1/queue` for a sliced adapt job (`make::queue_body`). Starts nothing.
    pub async fn queue_add_adapt(&self, adapt_job: &str, replaces: Option<&str>, queue: Option<&str>) -> Result<serde_json::Value, HubError> {
        self.post_json("/v1/queue", named::queue_adapt_body(adapt_job, replaces, queue)).await
    }

    // ---- the one model page (`model_page.rs`) and the chat's job cards. ----------------------------------------------

    /// `GET /v1/model-page?key=`: the page's state kept on the hub. `None` when nothing is kept (a 404, which an older hub
    /// with no such route also answers: either way the page starts at step 1). A READ.
    pub async fn model_page_get(&self, key: &str) -> Result<Option<serde_json::Value>, HubError> {
        let raw = self.send("GET", &crate::model_page::kept_path(key), None).await?;
        match raw.status {
            401 => Err(HubError::NotPaired),
            404 => Ok(None),
            s if (200..300).contains(&s) => Ok(serde_json::from_slice(&raw.body).ok()),
            s => Err(refusal(s, &raw.body)),
        }
    }

    /// `PUT /v1/model-page` `{key, state}`. Keeps choices only; the hub decides nothing from them.
    pub async fn model_page_put(&self, body: serde_json::Value) -> Result<serde_json::Value, HubError> {
        self.put_json("/v1/model-page", body).await
    }

    /// `DELETE /v1/model-page?key=`: forget the page (after it was printed).
    pub async fn model_page_delete(&self, key: &str) -> Result<serde_json::Value, HubError> {
        self.call_json("DELETE", &crate::model_page::kept_path(key), None).await
    }

    /// `POST /v1/slicer/jobs/{id}/cancel`: stop a running slice (the hub kills OrcaSlicer). The status, because 409 ("it had
    /// already finished") and 404 are answers here, not failures. Only a 401 is an error.
    pub async fn slicer_cancel(&self, job_id: &str) -> Result<u16, HubError> {
        let raw = self.send("POST", &format!("/v1/slicer/jobs/{}/cancel", path_key(job_id)), Some(&serde_json::json!({}))).await?;
        if raw.status == 401 {
            return Err(HubError::NotPaired);
        }
        Ok(raw.status)
    }

    /// `POST /v1/queue` `{adapt_job, printer}`: the sliced file on THAT printer's queue. Starts nothing.
    pub async fn queue_add_for(&self, adapt_job: &str, printer: &str) -> Result<serde_json::Value, HubError> {
        self.post_json("/v1/queue", crate::model_page::queue_body(adapt_job, printer)).await
    }

    /// `POST /v1/chat/threads/{id}/owlka-jobs/{job}/resend`: the same request to the reference app again, never a
    /// second one.
    pub async fn chat_owlka_resend(&self, thread_id: &str, job_id: &str) -> Result<serde_json::Value, HubError> {
        self.post_json(
            &format!("/v1/chat/threads/{}/owlka-jobs/{}/resend", path_key(thread_id), path_key(job_id)),
            serde_json::json!({}),
        )
        .await
    }

    /// `PATCH /v1/chat/threads/{id}` `{title}`: he names the tab.
    pub async fn chat_thread_rename(&self, thread_id: &str, body: serde_json::Value) -> Result<serde_json::Value, HubError> {
        self.call_json("PATCH", &format!("/v1/chat/threads/{}", path_key(thread_id)), Some(body)).await
    }

    /// `POST /v1/library/models`: a file from this computer, multipart (`make::import_multipart`), as the phone's share
    /// sheet sends one. **Only on the direct door**, for the reason `print_photo` gives; refused before anything is sent.
    pub async fn library_import(&self, metadata: &serde_json::Value, filename: &str, bytes: &[u8]) -> Result<serde_json::Value, HubError> {
        let Transport::Direct { token, http, .. } = &self.transport else {
            return Err(HubError::Other(crate::make::IMPORT_NEEDS_DIRECT.to_string()));
        };
        let boundary = format!("pp-{:032x}", rand::random::<u128>());
        let resp = http
            .post(self.url("/v1/library/models"))
            .bearer_auth(token)
            .header("Accept", "application/json")
            .header("Content-Type", format!("multipart/form-data; boundary={boundary}"))
            .timeout(Duration::from_secs(900))
            .body(crate::make::import_multipart(&boundary, metadata, filename, bytes))
            .send()
            .await
            .map_err(classify_transport)?;
        let status = resp.status().as_u16();
        let body = resp.bytes().await.map_err(|_| HubError::Other(COULD_NOT_REACH.to_string()))?;
        if status == 401 {
            return Err(HubError::NotPaired);
        }
        if !(200..300).contains(&status) {
            return Err(refusal(status, &body));
        }
        serde_json::from_slice(&body).map_err(|_| HubError::Other("The hub's answer about the Library could not be read. Try again in a moment.".to_string()))
    }

    /// `POST /v1/library/models` for a LINK: the metadata part alone (the hub keeps a bookmark). The same door as a file,
    /// so the same rule: only on the direct door (the relay carries JSON bodies, not multipart).
    pub async fn library_bookmark(&self, metadata: &serde_json::Value) -> Result<serde_json::Value, HubError> {
        let Transport::Direct { token, http, .. } = &self.transport else {
            return Err(HubError::Other(crate::make::LINK_NEEDS_DIRECT.to_string()));
        };
        let boundary = format!("pp-{:032x}", rand::random::<u128>());
        let resp = http
            .post(self.url("/v1/library/models"))
            .bearer_auth(token)
            .header("Accept", "application/json")
            .header("Content-Type", format!("multipart/form-data; boundary={boundary}"))
            .body(crate::make::bookmark_multipart(&boundary, metadata))
            .send()
            .await
            .map_err(classify_transport)?;
        let status = resp.status().as_u16();
        let body = resp.bytes().await.map_err(|_| HubError::Other(COULD_NOT_REACH.to_string()))?;
        if status == 401 {
            return Err(HubError::NotPaired);
        }
        if !(200..300).contains(&status) {
            return Err(refusal(status, &body));
        }
        serde_json::from_slice(&body).map_err(|_| HubError::Other("The hub's answer about the Library could not be read. Try again in a moment.".to_string()))
    }

    async fn put_json(
        &self,
        path: &str,
        body: serde_json::Value,
    ) -> Result<serde_json::Value, HubError> {
        let raw = self.send("PUT", path, Some(&body)).await?;
        if raw.status == 401 {
            return Err(HubError::NotPaired);
        }
        if !(200..300).contains(&raw.status) {
            return Err(refusal(raw.status, &raw.body));
        }
        serde_json::from_slice(&raw.body)
            .map_err(|_| HubError::Other("The hub's answer could not be read. Try again in a moment.".to_string()))
    }

    async fn post_json(
        &self,
        path: &str,
        body: serde_json::Value,
    ) -> Result<serde_json::Value, HubError> {
        let raw = self.send("POST", path, Some(&body)).await?;
        if raw.status == 401 {
            return Err(HubError::NotPaired);
        }
        if !(200..300).contains(&raw.status) {
            return Err(refusal(raw.status, &raw.body));
        }
        if raw.body.is_empty() {
            return Ok(serde_json::Value::Null);
        }
        serde_json::from_slice(&raw.body)
            .map_err(|_| HubError::Other("The hub's answer could not be read. Try again in a moment.".to_string()))
    }
}

/// `/v1/files/thumbnail?path=%2FUsers%2F...&size=small` -> (`/v1/files/thumbnail`, [(path, /Users/...), (size, small)]).
/// The tunnel wants the route and the query apart (`call_route` refuses a path that carries one).
fn split_query(path_and_query: &str) -> (String, Vec<(String, String)>) {
    match path_and_query.split_once('?') {
        None => (path_and_query.to_string(), Vec::new()),
        Some((route, q)) => (
            route.to_string(),
            reqwest::Url::parse(&format!("http://x/?{q}"))
                .map(|u| u.query_pairs().map(|(k, v)| (k.into_owned(), v.into_owned())).collect())
                .unwrap_or_default(),
        ),
    }
}

/// The tunnel's body is JSON, except that a non-JSON answer (a PNG) is wrapped as
/// `{"content_type": ..., "data_b64": ...}` (`tunnel._body_of`). Unwrap that back into bytes so the
/// callers above see exactly what they would have seen over HTTP.
fn raw_from_relay(r: RelayResponse) -> Raw {
    use base64::engine::general_purpose::STANDARD;
    use base64::Engine;
    if let (Some(ct), Some(data)) = (
        r.body.get("content_type").and_then(|c| c.as_str()),
        r.body.get("data_b64").and_then(|d| d.as_str()),
    ) {
        if let Ok(bytes) = STANDARD.decode(data) {
            let picture_source = r.body.get("picture_source").and_then(|p| p.as_str()).map(str::to_string);
            return Raw { status: r.status, body: bytes, content_type: Some(ct.to_string()), picture_source, retry_after: None };
        }
    }
    let body = if r.body.is_null() { Vec::new() } else { r.body.to_string().into_bytes() };
    Raw { status: r.status, body, content_type: Some("application/json".to_string()), picture_source: None, retry_after: None }
}

/// One path segment of a design, a version or a job, or a refusal: an id comes from the hub's own lists, but nothing that reaches
/// a path is trusted to be free of a slash.
pub fn cad_segment(id: &str) -> Result<&str, HubError> {
    if !id.is_empty() && id.chars().all(|c| c.is_ascii_alphanumeric() || "-_.".contains(c)) {
        Ok(id)
    } else {
        Err(HubError::Other("That is not a design, version or job this app can ask the hub about.".to_string()))
    }
}

/// The only addresses the webview may ask `picture` for: the hub's picture routes. Not a general proxy.
pub fn picture_address_ok(a: &str) -> bool {
    let seg_ok = |s: &str| !s.is_empty() && s.chars().all(|c| c.is_ascii_alphanumeric() || "-_.:".contains(c));
    let parts: Vec<&str> = a.trim_start_matches('/').split('/').collect();
    match parts.as_slice() {
        ["v1", "prints", id, "picture"] => seg_ok(id),
        ["v1", "printers", id, "job", "picture"] => seg_ok(id),
        ["v1", "queue", id, "picture"] => seg_ok(id) && *id != "candidates",
        // The picture frozen at the moment of a notice (wave 3 c): a camera frame or the model render.
        ["v1", "notices", id, "picture"] => seg_ok(id),
        // A list item's picture: the model's own, or a link's site cover (`GET /v1/lists/{id}/items/{item}/picture`).
        ["v1", "lists", id, "items", item, "picture"] => seg_ok(id) && seg_ok(item),
        // The plate of a sliced adapt job (`make::sliced_picture_address`): the Make tab's render once a file is sliced.
        ["v1", "queue", "candidates", job, "picture"] => seg_ok(job),
        _ => false,
    }
}

/// A picture the hub sent, or the hub's sentence for having none. NEVER a bare nothing: a tile with no picture
/// says why.
#[derive(Debug, Clone, PartialEq)]
pub enum PrintPicture {
    Picture { bytes: Vec<u8>, content_type: String, source: Option<String> },
    None { reason: String },
    /// 202: the hub is still fetching the file or drawing the model. Not an answer yet: the screen asks again.
    Pending { reason: String },
}

/// Read a picture route's answer. Pure, so the rules are tested without a hub.
///  * 2xx with an image body is a picture; 2xx with anything else is NOT drawn (an `<img>` fed JSON shows a broken glyph);
///  * 404 with the hub's sentence is "no picture, and here is why"; a 404 without one is an older hub with no such route;
///  * anything else is an error the caller reports.
pub fn interpret_picture(
    status: u16,
    body: Vec<u8>,
    content_type: Option<String>,
    source: Option<String>,
) -> Result<PrintPicture, HubError> {
    if status == 202 {
        let said = serde_json::from_slice::<serde_json::Value>(&body)
            .ok()
            .and_then(|v| v.get("reason").and_then(|r| r.as_str()).map(str::to_string))
            .filter(|r| !r.trim().is_empty())
            .unwrap_or_else(|| "The hub is still getting this picture.".to_string());
        return Ok(PrintPicture::Pending { reason: said });
    }
    if (200..300).contains(&status) {
        return match content_type.as_deref() {
            Some(ct) if ct.starts_with("image/") => {
                Ok(PrintPicture::Picture { bytes: body, content_type: ct.to_string(), source })
            }
            _ => Ok(PrintPicture::None { reason: "The hub sent something that is not a picture.".to_string() }),
        };
    }
    match refusal(status, &body) {
        HubError::Refused { status: 404, reason, fix, .. } if !reason.starts_with(UNSAID_PREFIX) => {
            let said = match fix.filter(|f| !f.is_empty()) {
                Some(f) => format!("{reason} {f}"),
                None => reason,
            };
            Ok(PrintPicture::None { reason: said })
        }
        e => Err(e),
    }
}

/// Said when a request outlasts its ceiling. `modelwork` recognises it to add what a timed-out EDIT means.
pub const NO_ANSWER_IN_TIME: &str = "The hub did not answer in time. It may be busy reading a large file.";

/// A connection that never opened is "the hub is not running". Anything else keeps its own words.
fn classify_transport(e: reqwest::Error) -> HubError {
    if e.is_connect() {
        return HubError::NotRunning;
    }
    if e.is_timeout() {
        return HubError::Other(NO_ANSWER_IN_TIME.to_string());
    }
    HubError::Other(COULD_NOT_REACH.to_string())
}

/// What the customer reads when a request fails in a way with no better sentence: never the library's own error text.
pub const COULD_NOT_REACH: &str = "Cannot reach the hub right now. Try again in a moment.";
/// A hub error with no sentence of its own, by what kind it was (never the number).
/// All three begin with `UNSAID_PREFIX`: that is how callers tell "the hub wrote no sentence" from a sentence of its own.
pub const HUB_HIT_A_SNAG: &str = "The hub could not do that just now. Try again in a moment.";
pub const HUB_REFUSED_PLAIN: &str = "The hub could not do that. Try again, or ask the assistant to look into it.";
/// A missing route: a hub too old to have the feature.
pub const HUB_ROUTE_MISSING: &str = "The hub could not do that, because it may be out of date. Update PrinterPilot's hub, then try again.";

/// The sentence for a hub answer that carried none, chosen by KIND of failure. Never the status number.
pub fn unsaid(status: u16) -> &'static str {
    if status >= 500 { HUB_HIT_A_SNAG } else if status == 404 { HUB_ROUTE_MISSING } else { HUB_REFUSED_PLAIN }
}

/// Turn the hub's `{"reason": ..., "fix": ...}` into a refusal that keeps BOTH sentences.
///
/// The hub writes these for the customer to read; re-wording them would lose the one thing that
/// says what to do about it. A body that is not that shape falls back to naming the status, which
/// is at least honest about not knowing.
pub fn refusal(status: u16, body: &[u8]) -> HubError {
    if let Ok(v) = serde_json::from_slice::<serde_json::Value>(body) {
        let reason = v.get("reason").and_then(|r| r.as_str()).map(str::to_string);
        let fix = v.get("fix").and_then(|r| r.as_str()).filter(|s| !s.is_empty()).map(str::to_string);
        if let Some(reason) = reason {
            return HubError::Refused { status, reason, fix, rejected: rejected_lines(&v), retry_after_s: retry_after_from_body(&v) };
        }
    }
    HubError::Refused {
        status,
        reason: unsaid(status).to_string(),
        fix: None,
        rejected: Vec::new(),
        retry_after_s: serde_json::from_slice::<serde_json::Value>(body).ok().and_then(|v| retry_after_from_body(&v)),
    }
}

/// The body's `retry_after_s` (the hub's 503 for an unreachable camera carries it as well as the header), in whole seconds.
fn retry_after_from_body(v: &serde_json::Value) -> Option<u64> {
    let s = v.get("retry_after_s")?.as_f64()?;
    (s.is_finite() && s > 0.0).then(|| s.ceil() as u64)
}

/// Path of the hub-only reel colour save.
pub fn save_reel_colour_path(printer_id: &str, slot: i64) -> String {
    format!("/v1/printers/{}/filament/{}", encode_query_value(printer_id), slot)
}

/// `POST` path of "Plate cleared".
pub fn plate_cleared_path(printer_id: &str) -> String {
    format!("/v1/printers/{}/plate_cleared", encode_query_value(printer_id))
}

/// A `Retry-After` header: whole seconds (an HTTP date is not what the hub sends, and is ignored rather than guessed at).
pub fn retry_after_from_header(value: &str) -> Option<u64> {
    value.trim().parse::<u64>().ok().filter(|s| *s > 0)
}

/// `refusal`, plus the `Retry-After` header when the answer carried one. The header wins over the body's number.
pub fn refusal_with_retry(status: u16, body: &[u8], header: Option<&str>) -> HubError {
    match refusal(status, body) {
        HubError::Refused { status, reason, fix, rejected, retry_after_s } => HubError::Refused {
            status,
            reason,
            fix,
            rejected,
            retry_after_s: header.and_then(retry_after_from_header).or(retry_after_s),
        },
        other => other,
    }
}

/// The `rejected` list a refused slice carries: `[{"key", "reason", "kind"}]`, one per setting the hub would not accept
/// (`slicer/plan.py` `Rejection.to_dict`). The customer reads each `reason`, which the hub wrote for him ("Wall loops is
/// locked, so it cannot be changed."); the key and kind are for code. Order is the hub's. An entry with no sentence is
/// skipped rather than shown as a blank line.
fn rejected_lines(v: &serde_json::Value) -> Vec<String> {
    // A slice that asked one object (or one height range) for a setting it cannot carry names each in `refused`:
    // `[{"key", "where", "reason"}]` (`slicer/object_settings.py`). The headline only lists the keys, so each line says which
    // object and why, in the hub's own sentence.
    if let Some(a) = v.get("refused").and_then(|r| r.as_array()) {
        let lines: Vec<String> = a
            .iter()
            .filter_map(|r| {
                let why = r.get("reason").and_then(|s| s.as_str()).filter(|s| !s.trim().is_empty())?;
                Some(match r.get("where").and_then(|s| s.as_str()).filter(|s| !s.trim().is_empty()) {
                    Some(w) => format!("{w}: {why}"),
                    None => why.to_string(),
                })
            })
            .collect();
        if !lines.is_empty() {
            return lines;
        }
    }
    v.get("rejected")
        .and_then(|r| r.as_array())
        .map(|a| {
            a.iter()
                .filter_map(|r| r.get("reason").and_then(|s| s.as_str()))
                .filter(|s| !s.trim().is_empty())
                .map(str::to_string)
                .collect()
        })
        .unwrap_or_default()
}

/// The body of `POST /v1/queue/{id}/start`.
pub fn queue_start_body(printer: &str, send_anyway: bool) -> serde_json::Value {
    serde_json::json!({ "printer": printer, "send_anyway": send_anyway })
}

/// A slice for a printer that slices per tray (the H3C, `slicing::tray_mapped`): `trays: [slot, ...]`, one loaded tray per
/// colour of the slice in colour order (hub `slicer/service.py` `_bambu_trays`). None, or an empty list, leaves the body
/// exactly as it was: no `trays` key on any other slice.
pub fn attach_trays(mut body: serde_json::Value, trays: Option<&[i64]>) -> serde_json::Value {
    if let Some(t) = trays.filter(|t| !t.is_empty()) {
        body["trays"] = serde_json::json!(t);
    }
    body
}

/// The body of a MAPPED `POST /v1/queue/{id}/start` (a printer whose start needs a tray mapping, the H3C): the plain body
/// plus `mapping_confirmed: true`, `trays {"<filament>": slot}` and `allow_colour_mismatch`. Only ever built from the tray
/// picker's Start; every other start sends `queue_start_body` and none of these keys.
pub fn queue_start_body_mapped(printer: &str, send_anyway: bool, t: &crate::trays::TrayStart) -> serde_json::Value {
    let mut b = queue_start_body(printer, send_anyway);
    b["mapping_confirmed"] = serde_json::json!(true);
    b["trays"] = serde_json::json!(t.trays);
    b["allow_colour_mismatch"] = serde_json::json!(t.allow_colour_mismatch);
    b
}

/// A refused start: the hub's words, and the pre-flight report when it sent one (only a 412 does). The two flags are the
/// hub's on a tray-mapped printer: `needs_tray_confirmation` (a plain start, which opens the tray picker) and
/// `colour_mismatch` (a tray of another colour, which the customer may say to use anyway).
#[derive(Debug)]
pub struct StartRefusal {
    pub error: HubError,
    pub preflight: Option<serde_json::Value>,
    pub needs_tray_confirmation: bool,
    pub colour_mismatch: bool,
}

impl StartRefusal {
    fn plain(error: HubError) -> Self {
        StartRefusal { error, preflight: None, needs_tray_confirmation: false, colour_mismatch: false }
    }
}

/// How `refusal`'s own sentence (the one it writes when the hub's body carried none) begins. A test ties the two
/// together, so rewording one cannot silently break `is_route_missing`.
pub const UNSAID_PREFIX: &str = "The hub could not do that";

/// True when the hub has no such ROUTE, as opposed to a route that answered 404 with a sentence ("No such printer.").
/// aiohttp answers a missing route with plain text, which carries no `reason`, so `refusal` wrote its own words; a
/// hub that is too old to have the slicer is exactly this. The phone tells the two apart the same way
/// (`SlicerWire.result`).
pub fn is_route_missing(e: &HubError) -> bool {
    matches!(e, HubError::Refused { status: 404, reason, .. } if reason.starts_with(UNSAID_PREFIX))
}

#[cfg(test)]
mod tests {
    use super::*;

    /// The plate-layout read asks the hub for exactly one print, by printer and file, and for one RUN of that file name
    /// only when the caller knows it. MUTANT: drop the `started_at` branch, or send the file name unencoded.
    #[test]
    fn print_files_reads_name_the_print_and_only_add_started_at_when_known() {
        assert_eq!(
            print_files_path("/v1/print-files/plate", "u1", "Dragon Wing.gcode", None),
            "/v1/print-files/plate?printer=u1&file=Dragon%20Wing.gcode"
        );
        assert_eq!(print_files_path("/v1/print-files", "u1", "a.gcode", Some("")), "/v1/print-files?printer=u1&file=a.gcode");
        assert_eq!(
            print_files_path("/v1/print-files", "u1", "a.gcode", Some("2026-10-22T10:00:00+01:00")),
            "/v1/print-files?printer=u1&file=a.gcode&started_at=2026-10-22T10%3A00%3A00%2B01%3A00"
        );
    }

    /// EVERY PRINT HAS A PICTURE OR A SENTENCE. A hub's picture is drawn, its own "no picture, because..." is shown
    /// verbatim, and only an older hub's plain 404 (no route) is an error the caller falls back from.
    /// MUTANT: make the 2xx arm return `None` for `image/` bodies, or make the 404 arm return `Err`.
    #[test]
    fn only_the_hubs_picture_routes_can_be_asked_for() {
        assert!(picture_address_ok("/v1/prints/a1-20261018T171509/picture"));
        assert!(picture_address_ok("/v1/printers/sv08-max/job/picture"));
        assert!(picture_address_ok("/v1/queue/01M5/picture"));
        assert!(!picture_address_ok("/v1/printers/x/camera"));
        assert!(!picture_address_ok("/v1/prints/../files/content/picture"));
        assert!(!picture_address_ok("/v1/prints/a b/picture"));
        assert!(!picture_address_ok("http://evil.example/v1/prints/a/picture"));
    }

    #[test]
    fn a_picture_is_drawn_and_a_missing_one_says_why() {
        let png = interpret_picture(200, vec![1, 2, 3], Some("image/png".into()), Some("embedded".into())).unwrap();
        assert_eq!(png, PrintPicture::Picture { bytes: vec![1, 2, 3], content_type: "image/png".into(), source: Some("embedded".into()) });
        let cam = interpret_picture(200, vec![9], Some("image/jpeg".into()), Some("camera".into())).unwrap();
        assert!(matches!(cam, PrintPicture::Picture { source: Some(ref s), .. } if s == "camera"));
        let why = br#"{"reason":"The camera watches the toolheads.","fix":"","source":"none"}"#.to_vec();
        assert_eq!(
            interpret_picture(404, why, Some("application/json".into()), None).unwrap(),
            PrintPicture::None { reason: "The camera watches the toolheads.".into() }
        );
        let with_fix = br#"{"reason":"No picture.","fix":"Slice it."}"#.to_vec();
        assert_eq!(
            interpret_picture(404, with_fix, None, None).unwrap(),
            PrintPicture::None { reason: "No picture. Slice it.".into() }
        );
        // a JSON body arriving with a 200 is not drawn as a picture
        assert!(matches!(
            interpret_picture(200, b"{}".to_vec(), Some("application/json".into()), None).unwrap(),
            PrintPicture::None { .. }
        ));
        // an old hub's plain 404 (no `reason`) and a server error are errors, so the caller can fall back
        // MUTATION: delete the `status == 202` branch in interpret_picture (falls to "not a picture") -> red.
        assert_eq!(
            interpret_picture(202, br#"{"reason":"Drawing the model."}"#.to_vec(), Some("application/json".into()), None).unwrap(),
            PrintPicture::Pending { reason: "Drawing the model.".into() }
        );
        assert!(matches!(interpret_picture(202, vec![], None, None).unwrap(), PrintPicture::Pending { .. }));
        assert!(interpret_picture(404, b"404: Not Found".to_vec(), None, None).is_err());
        assert!(interpret_picture(500, b"{}".to_vec(), None, None).is_err());
    }

    /// A hub too old to have the slicer answers a missing route with aiohttp's plain text, which carries no `reason`.
    /// `is_route_missing` must recognise exactly what `refusal` writes for that, and must not mistake a 404 the hub
    /// explained ("No such printer.") for a missing route.
    #[test]
    fn a_missing_route_is_told_apart_from_a_404_the_hub_explained() {
        assert!(is_route_missing(&refusal(404, b"404: Not Found")), "plain text from a hub without the route");
        assert!(is_route_missing(&refusal(404, b"{}")), "a body with no sentence");
        assert!(!is_route_missing(&refusal(404, br#"{"reason": "No such printer.", "fix": ""}"#)), "the hub explained itself");
        assert!(!is_route_missing(&refusal(503, b"busy")), "only a 404 is a missing route");
    }

    /// THE FILE THAT BREAKS NAIVE ENCODING. `Robin+Coloured+17cm.3mf` really exists in his
    /// folder; a raw `+` in a query is read as a space, so the thumbnail request would ask for
    /// "Robin Coloured 17cm.3mf", get nothing, and the row would silently show no picture.
    #[test]
    fn a_plus_in_a_filename_is_encoded_and_not_left_to_become_a_space() {
        let enc = encode_query_value("/Users/alex/Documents/PrinterPilot/Robin+Coloured+17cm.3mf");
        assert!(!enc.contains('+'), "{enc}");
        assert!(enc.contains("%2B"), "{enc}");
        assert!(!enc.contains('/'), "a slash must be encoded too: {enc}");
        assert!(enc.contains("%2F"), "{enc}");
    }

    /// Only the four unreserved marks survive, and ordinary letters are not mangled.
    #[test]
    fn the_unreserved_marks_survive_and_everything_else_does_not() {
        assert_eq!(encode_query_value("abcXYZ091-._~"), "abcXYZ091-._~");
        for (raw, want) in [
            ("a b", "a%20b"),
            ("a&b", "a%26b"),
            ("a=b", "a%3Db"),
            ("a?b", "a%3Fb"),
            ("a#b", "a%23b"),
            ("a%b", "a%25b"),
            ("a:b", "a%3Ab"),
            ("a\\b", "a%5Cb"),
        ] {
            assert_eq!(encode_query_value(raw), want, "{raw}");
        }
    }

    /// His folder has names with spaces, commas and brackets. None of them may corrupt a query.
    #[test]
    fn real_folder_names_round_trip_through_a_url() {
        for name in [
            "100x Sovol SV08 MAX_Thimblet_1x_PLA_0.2_9h52m.gcode",
            "20_plate_Sovol SV08 MAX_macaroon_FIXED_PLA_0.2_6h41m.gcode",
            "12x50mm 0.2mm layer, 5 walls, 15% infill.gcode",
            "Robin+Coloured+17cm.3mf",
            "model (copy).3mf",
        ] {
            let path = format!("/Users/alex/Documents/PrinterPilot/{name}");
            let url = format!("http://127.0.0.1:8095/v1/files/thumbnail?path={}&size=small",
                              encode_query_value(&path));
            let parsed = reqwest::Url::parse(&url).expect(name);
            let got = parsed
                .query_pairs()
                .find(|(k, _)| k == "path")
                .map(|(_, v)| v.to_string())
                .expect(name);
            assert_eq!(got, path, "{name} did not survive the round trip");
        }
    }

    /// THE HUB'S WORDS, KEPT. This is the exact body the live hub returned for a G-code file
    /// with no picture inside it.
    #[test]
    fn a_refusal_keeps_both_of_the_hubs_sentences() {
        let body = br#"{"reason": "That file does not have a picture inside it.",
                        "fix": "Slicing it adds one. Until then its icon shows what kind of file it is."}"#;
        match refusal(404, body) {
            HubError::Refused { status, reason, fix, .. } => {
                assert_eq!(status, 404);
                assert_eq!(reason, "That file does not have a picture inside it.");
                assert_eq!(
                    fix.unwrap(),
                    "Slicing it adds one. Until then its icon shows what kind of file it is."
                );
            }
            other => panic!("{other:?}"),
        }
    }

    /// THE HUB'S REAL SHAPE for a slice it would not start (`slicer/service.py`: 422, `rejected=[Rejection.to_dict()]`).
    /// Each rejected setting's sentence survives verbatim and in the hub's order, under the headline.
    #[test]
    fn a_refusal_keeps_the_hubs_rejected_lines_verbatim_and_in_order() {
        let body = br#"{"error": "unprocessable", "reason": "Some requested changes were refused.",
                        "fix": "Fix or remove them and try again.",
                        "rejected": [
                          {"key": "wall_loops", "reason": "Wall loops is locked, so it cannot be changed. Unlock it first if you want it to change.", "kind": "locked"},
                          {"key": "sparse_infill_density", "reason": "No reason was given for changing Sparse infill density; every change needs one.", "kind": "no_reason"}]}"#;
        let e = refusal(422, body);
        match &e {
            HubError::Refused { status, reason, fix, rejected, .. } => {
                assert_eq!(*status, 422);
                assert_eq!(reason, "Some requested changes were refused.");
                assert_eq!(fix.as_deref(), Some("Fix or remove them and try again."));
                assert_eq!(
                    rejected,
                    &vec![
                        "Wall loops is locked, so it cannot be changed. Unlock it first if you want it to change.".to_string(),
                        "No reason was given for changing Sparse infill density; every change needs one.".to_string(),
                    ]
                );
            }
            other => panic!("{other:?}"),
        }
        assert_eq!(
            e.to_string(),
            "Some requested changes were refused. Fix or remove them and try again.\n\
             Wall loops is locked, so it cannot be changed. Unlock it first if you want it to change.\n\
             No reason was given for changing Sparse infill density; every change needs one."
        );
    }

    /// THE HUB'S REAL SHAPE for a slice whose per-object settings it would not take (`slicer/object_settings.py`: 422 with
    /// `refused=[{key, where, reason}]`, not `rejected`). Each line names the object and says why, in the hub's sentence.
    /// MUTANT: read only `rejected`, and the customer sees a headline listing keys with no reasons.
    #[test]
    fn a_refusal_of_object_settings_keeps_each_refused_line_with_where_it_was() {
        let e = refusal(
            422,
            br#"{"reason": "Some per-object settings were refused: skirt_loops. Nothing was sliced.", "fix": "Remove them.",
                "refused": [{"key": "skirt_loops", "where": "b.stl", "reason": "Skirt loops applies to the whole plate."},
                            {"key": "wall_loops", "where": "b.stl, 5 to 9 mm", "reason": "Wall loops is locked."},
                            {"key": "x", "reason": "No place named."}, {"key": "y", "reason": " "}]}"#,
        );
        match e {
            HubError::Refused { rejected, .. } => assert_eq!(
                rejected,
                vec!["b.stl: Skirt loops applies to the whole plate.", "b.stl, 5 to 9 mm: Wall loops is locked.", "No place named."]
            ),
            other => panic!("{other:?}"),
        }
    }

    #[test]
    fn a_refusal_with_no_rejected_list_reads_exactly_as_before() {
        let e = refusal(422, br#"{"reason": "path is required.", "fix": "Say which file."}"#);
        assert_eq!(e.to_string(), "path is required. Say which file.");
        assert!(matches!(&e, HubError::Refused { rejected, .. } if rejected.is_empty()));
        // A rejected list that is not the hub's shape is ignored, never shown as blanks.
        let odd = refusal(422, br#"{"reason": "No.", "rejected": "wall_loops", "fix": ""}"#);
        assert_eq!(odd.to_string(), "No.");
        let blank = refusal(422, br#"{"reason": "No.", "rejected": [{"key": "a", "reason": " "}, {"key": "b"}]}"#);
        assert_eq!(blank.to_string(), "No.");
    }

    #[test]
    fn a_refusal_with_an_empty_fix_does_not_show_a_dangling_space() {
        let e = refusal(422, br#"{"reason": "path is required.", "fix": ""}"#);
        assert_eq!(e.to_string(), "path is required.");
    }

    #[test]
    fn a_refusal_shows_both_sentences_as_one_readable_line() {
        let e = refusal(
            412,
            br#"{"reason": "X-axis move lands outside the printer's travel limits.",
                 "fix": "Re-slice the model for this printer."}"#,
        );
        assert_eq!(
            e.to_string(),
            "X-axis move lands outside the printer's travel limits. Re-slice the model for this printer."
        );
    }

    /// A body that is not the hub's shape must still produce something honest rather than an
    /// empty message, which on screen is a blank error box.
    #[test]
    fn an_unrecognisable_error_body_still_says_something() {
        for body in [&b"<html>502 Bad Gateway</html>"[..], &b""[..], &b"null"[..]] {
            let e = refusal(502, body);
            assert_eq!(e.to_string(), HUB_HIT_A_SNAG);
            assert!(!e.to_string().contains("502"), "no raw HTTP code on screen");
            assert_eq!(refusal(404, body).to_string(), HUB_ROUTE_MISSING);
            assert_eq!(refusal(400, body).to_string(), HUB_REFUSED_PLAIN);
        }
    }

    /// "THE HUB IS NOT RUNNING" MUST BE REACHED BY A REAL CLOSED PORT, not just spelled nicely.
    ///
    /// The revert-check found that the message test below pinned nothing about
    /// `classify_transport`: replacing `if e.is_connect()` with `if false` left it green, because
    /// it only ever checked the enum's `Display` strings and never made a request. A well-worded
    /// message for a branch that is never taken is not a working error path.
    ///
    /// So this makes a real request to a port nothing is listening on. Loopback refuses
    /// immediately — no network, no timeout, a few milliseconds — and the result has to be
    /// `NotRunning` and not a generic error, because that is the one hub failure the customer can
    /// actually act on ("the hub is not running on this computer").
    #[tokio::test]
    async fn a_closed_port_really_does_come_back_as_the_hub_not_running() {
        // Bind a port, learn its number, then drop the listener so nothing is listening on it.
        // Asking the OS for a free port beats hardcoding one that something else may own.
        let port = {
            let l = std::net::TcpListener::bind("127.0.0.1:0").expect("bind a loopback port");
            l.local_addr().unwrap().port()
        };
        let h = Hub::new(format!("http://127.0.0.1:{port}"), "pp_x").unwrap();
        match h.printers().await {
            Err(HubError::NotRunning) => {}
            other => panic!("a closed port must be NotRunning, got {other:?}"),
        }
        // And the sentence the customer reads says so, with no socket jargon.
        assert!(HubError::NotRunning.to_string().contains("not running"));
    }

    /// 401 is its own case and must never be shown as a generic refusal: the fix is different
    /// (pair again), and it is the one error this app can resolve by itself.
    #[test]
    fn the_not_paired_and_not_running_messages_name_the_real_problem() {
        assert!(HubError::NotPaired.to_string().contains("no longer signed in"));
        let nr = HubError::NotRunning.to_string();
        assert!(nr.contains("not running"), "{nr}");
        assert!(!nr.contains("refused"), "no socket jargon in front of the customer: {nr}");
        assert!(!nr.contains("8095"), "a port number is not a sentence: {nr}");
    }

    #[test]
    fn urls_are_built_without_a_double_slash() {
        let h = Hub::new("http://127.0.0.1:8095/", "pp_x").unwrap();
        assert_eq!(h.url("/v1/printers"), "http://127.0.0.1:8095/v1/printers");
        let h2 = Hub::new(DEFAULT_BASE, "pp_x").unwrap();
        assert_eq!(h2.url("/v1/folder/files"), "http://127.0.0.1:8095/v1/folder/files");
    }

    /// The route strings, pinned. They were read out of `server.py`'s registration table and
    /// confirmed against the live hub; a typo in one of them is a 404 with no other symptom.
    #[test]
    fn the_four_routes_are_the_ones_the_hub_registers() {
        let h = Hub::new(DEFAULT_BASE, "pp_x").unwrap();
        assert_eq!(h.url("/v1/printers"), "http://127.0.0.1:8095/v1/printers");
        assert_eq!(h.url("/v1/folder/files"), "http://127.0.0.1:8095/v1/folder/files");
        assert_eq!(h.url("/v1/files/thumbnail"), "http://127.0.0.1:8095/v1/files/thumbnail");
        assert_eq!(h.url("/v1/queue"), "http://127.0.0.1:8095/v1/queue");
    }

    /// THE GUARD MUST STILL BE ABLE TO SAY NO, asserted on the REAL body-building function.
    ///
    /// Rewritten after the second review round. The previous version of this test built its own
    /// JSON in a local closure and compared it against its own simplified rule, so it never
    /// touched `queue_add` and stayed green when `queue_add` was wrong -- twice over. It is now
    /// `queue_add_body`, the function the request actually uses, checked against a FAITHFUL port
    /// of the hub's `compatible()` including the `target_printer` short-circuit that was the
    /// whole of finding 1. A faithful port is what would have caught it the first time.
    #[test]
    fn the_body_lets_the_hub_refuse_a_file_made_for_another_printer() {
        // `compatible()` from print_queue.py:195-207, ported line for line. Reimplemented rather
        // than shared, so this cannot pass for the same wrong reason the app would fail for.
        //
        //   target = entry.get("target_printer")
        //   if target: return printer.get("id") == target
        //   pf = entry.get("prepared_for") or {}
        //   if pf.get("printer_id") and pf["printer_id"] == printer.get("id"): return True
        //   brand, model = ...; return brand and model and brand == ... and model == ...
        fn compatible(entry: &serde_json::Value, printer_id: &str, prepared_for_id: &str) -> bool {
            // The short-circuit. `server.py:2138` reads the body's `printer` as `target`, and
            // `QueueStore.add` stores it as `target_printer`.
            if let Some(target) = entry.get("printer").and_then(|v| v.as_str()) {
                return printer_id == target;
            }
            // Fallthrough: the file's own `prepared_for` versus the destination. Both his Klipper
            // machines are different brands and models, so an id comparison stands in for the
            // brand/model one here.
            entry
                .get("prepared_for")
                .and_then(|v| v.as_str())
                .map(|_| prepared_for_id == printer_id)
                .unwrap_or(false)
        }

        // THE BODY THIS APP REALLY SENDS.
        let body = queue_add_body("/f/16x_Wyverns_60pct_SV08Max.gcode", "sv08-max");

        // It must NOT carry `printer`. With it present, `compatible()` never reaches
        // `prepared_for` and the check is a tautology.
        assert!(
            body.get("printer").is_none(),
            "queue_add must not send `printer`: it becomes target_printer and short-circuits the \
             hub's compatibility check into an id match against the destination. Body was {body}"
        );
        assert_eq!(body["prepared_for"], "sv08-max");
        assert_eq!(body["path"], "/f/16x_Wyverns_60pct_SV08Max.gcode");

        // The honest pairing is accepted.
        assert!(compatible(&body, "sv08-max", "sv08-max"));

        // THE CASE THAT MATTERS: an SV08 file aimed at the U1 must be REFUSED. In the hub this is
        // `422 "<file> was prepared for <X>, not for <Y>."` from QueueService.start.
        assert!(
            !compatible(&body, "snapmaker-u1", "sv08-max"),
            "the hub must be able to refuse an SV08 file sent to the U1"
        );

        // And the regression itself: if `printer` ever comes back, the refusal above stops
        // working, so this asserts the mechanism and not just today's output.
        let mut with_target = body.clone();
        with_target["printer"] = serde_json::json!("snapmaker-u1");
        assert!(
            compatible(&with_target, "snapmaker-u1", "sv08-max"),
            "this is what the bug looked like: with `printer` set, the wrong printer is accepted"
        );
    }

    /// THE SCREENS ARE TRANSPORT-AGNOSTIC, and this is the test that keeps them so.
    ///
    /// `Hub` holds a base URL and a token and knows nothing else. Nothing in it assumes loopback,
    /// so pointing this app at a hub reached over the relay is a matter of supplying a different
    /// base and a differently-obtained token -- `PRINTERPILOT_HUB_URL` already does the first
    /// half today. That is why "remote pairing is not built" is a gap in ONE file (`enrol.rs`)
    /// and not a property of the three screens.
    #[test]
    fn the_client_works_against_any_base_url_not_just_loopback() {
        for base in [
            "http://127.0.0.1:8095",
            "http://192.168.50.21:8095",
            "https://other-relay.example.com/hub/abc123",
            "https://other-relay.example.com/hub/abc123/", // a trailing slash must not double up
        ] {
            let h = Hub::new(base, "pp_x").expect(base);
            let got = h.url("/v1/printers");
            assert!(got.ends_with("/v1/printers"), "{got}");
            assert!(!got.contains("//v1"), "a double slash would 404: {got}");
            assert!(got.starts_with(base.trim_end_matches('/')), "{got}");
        }
    }

    /// NEVER A SIGN-IN, ENFORCED RATHER THAN REMEMBERED.
    ///
    /// The user's rule is hard: the desktop must never require a sign-in. The hub's only unauthenticated
    /// route is `POST /v1/pair`, and it takes an Apple or Google **identity_token** -- it IS a sign-in. So
    /// it is exactly the route a future change would reach for to "fix" pairing on a machine that has no
    /// hub, and reaching for it would break the rule while looking like progress.
    ///
    /// This test reads the app's own source and asserts no call site exists. A grep-the-source
    /// test is a blunt instrument, but it is the only one that catches the mistake at the moment
    /// it is written rather than after it ships.
    ///
    /// COMMENTS ARE STRIPPED BEFORE THE CHECK, and that is not a loophole — it is the fix for
    /// one. The first version scanned raw text and failed on the paragraph above this test, which
    /// has to name `/v1/pair` and `identity_token` in order to explain why they are forbidden. A
    /// guard that cannot survive being documented gets deleted by whoever it blocks next, so it
    /// reads code and lets prose say what it likes.
    #[test]
    fn this_app_never_calls_the_hubs_sign_in_route() {
        let src_dir = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("src");
        let mut checked = 0;
        // RECURSIVE. The first version read only `src/*.rs`, and the relay code lives in
        // `src/relay/`: the one place a sign-in would be reached for, because that is where
        // pairing is, was the one place the guard could not see.
        let mut files = Vec::new();
        let mut stack = vec![src_dir.clone()];
        while let Some(dir) = stack.pop() {
            for entry in std::fs::read_dir(&dir).expect("the source directory must be readable") {
                let path = entry.unwrap().path();
                if path.is_dir() {
                    stack.push(path);
                } else if path.extension().and_then(|e| e.to_str()) == Some("rs") {
                    files.push(path);
                }
            }
        }
        for path in files {
            let text = std::fs::read_to_string(&path).unwrap();
            checked += 1;
            let code = strip_line_comments(&text);
            // THE NEEDLES ARE ASSEMBLED, NOT WRITTEN. A test that searches for a literal cannot
            // contain that literal: the first version listed them plainly and then found itself,
            // in its own file, and failed. Joining the halves at runtime means the forbidden text
            // appears nowhere in the crate, including here.
            let route = format!("\"/v1/{}\"", ["pa", "ir"].concat());
            let field = ["identity", "_", "token"].concat();
            for forbidden in [route.as_str(), field.as_str()] {
                assert!(
                    !code.contains(forbidden),
                    "{} reaches for the hub's sign-in route ({forbidden}). Pairing off the hub's \
                     own machine is a twelve-character code over the relay, never a sign-in.",
                    path.display()
                );
            }
        }
        assert!(checked >= 14, "only {checked} source files were checked -- the walk is wrong");
    }

    /// Drop everything from `//` to end of line. Crude — it would also blank a `//` inside a
    /// string literal — and crude in the SAFE direction: it can only ever hide text from the
    /// check, and the only strings this app builds with `//` in them are URLs, which are asserted
    /// by the route tests above.
    fn strip_line_comments(src: &str) -> String {
        src.lines()
            .map(|l| match l.find("//") {
                Some(i) => &l[..i],
                None => l,
            })
            .collect::<Vec<_>>()
            .join("\n")
    }

    /// `HTTPHubClient.pathKey` ported byte for byte. The colon survives (so a key reads as the hub's own id); the characters
    /// that could add a segment, a query or a fragment do not.
    #[test]
    fn a_print_key_is_one_path_segment_and_the_colon_travels_as_the_phone_sends_it() {
        assert_eq!(path_key("moonraker:00A11D"), "moonraker:00A11D");
        assert_eq!(path_key("bambu:1200000032:1200000032"), "bambu:1200000032:1200000032");
        assert_eq!(path_key("hub:01JABC"), "hub:01JABC");
        assert_eq!(path_key("a/b"), "a%2Fb", "a slash would add a segment");
        assert_eq!(path_key("a?b#c"), "a%3Fb%23c", "a query or fragment would end the path");
        assert_eq!(path_key("100%"), "100%25");
        assert_eq!(path_key("a b"), "a%20b");
        assert_eq!(path_key("h\u{e9}"), "h%C3%A9");
    }

    #[test]
    fn the_photo_part_is_named_file_and_carries_the_bytes_between_the_boundaries() {
        let body = multipart_photo_body("B", &[0xFF, 0xD8, 0xFF, 7]);
        let mut want = b"--B\r\nContent-Disposition: form-data; name=\"file\"; filename=\"print.jpg\"\r\nContent-Type: image/jpeg\r\n\r\n".to_vec();
        want.extend_from_slice(&[0xFF, 0xD8, 0xFF, 7]);
        want.extend_from_slice(b"\r\n--B--\r\n");
        assert_eq!(body, want);
    }
}
