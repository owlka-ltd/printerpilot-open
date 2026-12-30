//! THE UX SWEEP'S BRIDGE: the real Rust commands, reachable over loopback HTTP, so the real React app in headless Chrome
//! can drive the real hub of the made-up workshop (`tools/madeup_workshop.py`). Built only with the non-default
//! `sweep-bridge` feature (`cargo run --features sweep-bridge --example sweep_bridge`); the shipped app has none of it.
//!
//! How: Tauri's own test runtime (`tauri::test::mock_builder`) with the app's OWN command list (`app_commands!`, the same
//! macro `run()` registers) and a real `AppState` pointed at the workshop hub. Each `POST /invoke/<command>` with the
//! JSON arguments the window would have sent goes through `get_ipc_response`, which is the same dispatch the webview's
//! IPC uses: argument decoding, state injection, async commands on Tauri's runtime. The answer is
//! `{"ok":true,"value":...}` or `{"ok":false,"error":...}` (the command's own error value).
//!
//! STUBS. A few commands cannot or must not run here. Each is answered by `stub()` WITHOUT running the command, and the
//! answer says so; `GET /stubs` lists them. Never a silent fake:
//!   * the four link-openers would open a browser or Owlka on this Mac: they succeed and the URL is appended to
//!     `<out>/bridge_opened.jsonl`, so a sweep can assert which page the click would have opened;
//!   * `site_session_fetch` / `site_sign_in` open MakerWorld web pages: refused;
//!
//! PAIRING BY CODE runs the REAL `pair_with_code_in` against the workshop's stand-in relay on loopback
//! (`tools/workshop/fake_relay.py`, address in `<workshop>/relay_address`), never the relay on the internet, saving the
//! pairing in this bridge's app folder: the two things the shipped command reads from the environment and the home
//! folder instead. The workshop hub is connected to that relay, so a code from its Settings pairs this "computer" with
//! the real workshop hub through it. Relay waits are shortened (`SWEEP_RELAY_TIMING`) so three silent answers in a row
//! (the app's "the hub has removed this computer" rule) take seconds, not two minutes.
//!
//! SWEEP CONTROLS (test-only, not the app's): `POST /__sweep/connection {"mode": "here"|"none"|"broken", "forget": bool}`
//! puts this computer in a state the pairing screen honestly comes from: the hub on this computer (`here`), no hub on this
//! computer (`none`: its config folder is gone, so the app asks for a code), or a hub whose token store cannot be read
//! (`broken`); `forget` also removes a saved relay pairing. It only re-points a link the app's token path goes through.
//! `POST /__sweep/delay {"cmd": name, "ms": n}` holds every later call of that command for `n` ms before running it (0
//! removes it): a slow hub or a slow scan, so a sweep can press Back or Close while a screen is still loading.
//! `POST /__sweep/absent {"cmd": "open_owlka", "on": bool}` makes "Open in Owlka" answer as on a Mac with no Owlka (the real
//! command's own words), still recorded in bridge_opened.jsonl.
//! `POST /__sweep/pick {"paths": [..]}` is what the next system Open panel (`chat_pick_files`) answers with, once.
//! `POST /__sweep/outside {"link": url}` / `{"drop": [paths]}` runs the shell's own `on_link` / `on_drop` (what the OS
//! hands the app for a `printerpilot://` link or a file dropped on the window); the page is then woken with the event
//! the app listens for (`window.__sweep.emit('outside-wake')` in the harness).
//!
//! THE LIVE CAMERA is not a stub: `camera_live_open` runs the real command, with a Rust `Channel` whose messages queue here
//! and are fetched by the page from `GET /channel/<id>` (the page's poller hands them to its Tauri `Channel` in order, as
//! Tauri's own IPC does). A channel nobody has fetched for `CHANNEL_IDLE` is refused, which stops the camera, so a closed
//! browser does not leave cameras running in the bridge.
//!
//! THREAT MODEL: accidents (a sweep wandering onto the real hub, the real config or the internet). Loopback only; the hub
//! address must be loopback and must not be the live hub's 8095; HOME is expected to be a scratch folder.

use std::io::{BufRead, BufReader, Read, Write};
use std::net::{TcpListener, TcpStream};
use std::path::{Path, PathBuf};

use tauri::ipc::{CallbackFn, InvokeBody, InvokeResponseBody};
use tauri::test::{get_ipc_response, MockRuntime, INVOKE_KEY};
use tauri::webview::InvokeRequest;
use tauri::WebviewWindow;

use crate::AppState;

/// Commands answered without being run, and why. `GET /stubs` serves this list; the README repeats it.
pub const STUBBED: &[(&str, &str)] = &[
    ("open_in_browser", "would open a browser on this computer; recorded in bridge_opened.jsonl and answered ok"),
    ("ask_open_link", "would open a browser on this computer; recorded in bridge_opened.jsonl and answered ok"),
    ("settings_open_link", "would open a browser on this computer; recorded in bridge_opened.jsonl and answered ok"),
    ("open_owlka", "would open Owlka on this computer; recorded in bridge_opened.jsonl and answered ok"),
    ("site_session_fetch", "would load MakerWorld in a web page; refused"),
    ("site_sign_in", "would open a site's sign-in page; refused"),
    ("chat_pick_files", "would show the system Open panel; answered with the files named by `/__sweep/pick`, staged by the real `chat::stage_paths`"),
    ("chat_file_open", "would open the file in its own app; recorded in bridge_opened.jsonl and answered ok"),
    ("chat_file_reveal", "would show the file in Finder; recorded in bridge_opened.jsonl and answered ok"),
    ("chat_file_save", "would show the system Save panel; recorded in bridge_opened.jsonl and answered as cancelled"),
    ("chat_file_share", "would show the system Share menu; recorded in bridge_opened.jsonl and answered ok"),
];

pub struct Config {
    /// The workshop hub, e.g. `http://127.0.0.1:18495`.
    pub hub: String,
    /// The workshop hub's token (`<workshop>/hub_token`).
    pub token: String,
    /// The workshop hub's config folder, holding `tokens.json` (`<workshop>/hub/config`).
    pub hub_config: PathBuf,
    /// Scratch folder for this app's own state (saved token, chat drafts, alerts read, shapes, downloads, opened links).
    pub out: PathBuf,
    /// Address to listen on; must be loopback.
    pub listen: String,
    /// Built harness to serve at `/` (so the page and the bridge share an origin), if any.
    pub static_dir: Option<PathBuf>,
}

/// Relay waits for the sweep: a request is given up after 6 s instead of 40, so "three silent answers in a row" is seconds.
pub const SWEEP_RELAY_TIMING: crate::relay::client::Timing = crate::relay::client::Timing {
    request_timeout: std::time::Duration::from_secs(6),
    offline_grace: std::time::Duration::from_secs(3),
    reconnect_pause: std::time::Duration::from_millis(300),
    settle_margin: std::time::Duration::from_secs(1),
};

/// The folder the app's token path goes through: a link to the workshop hub's config folder, re-pointed by
/// `/__sweep/connection`.
fn hub_link(cfg: &Config) -> PathBuf {
    cfg.out.join("hub-config-link")
}

fn point_link(link: &Path, to: Option<&Path>) -> std::io::Result<()> {
    if std::fs::symlink_metadata(link).is_ok() {
        std::fs::remove_file(link)?;
    }
    match to {
        Some(t) => std::os::unix::fs::symlink(t, link),
        None => Ok(()),
    }
}

fn is_loopback_url(u: &str) -> bool {
    let rest = u.trim_start_matches("http://");
    rest.starts_with("127.0.0.1:") || rest.starts_with("localhost:")
}

/// The app's state as the shipped app builds it, but every folder in `out` and the hub the workshop's.
fn state_for(cfg: &Config) -> Result<AppState, String> {
    if !is_loopback_url(&cfg.hub) {
        return Err(format!("the sweep bridge only talks to a hub on loopback, not {}", cfg.hub));
    }
    if crate::hub::DEFAULT_BASE.trim_end_matches('/') == cfg.hub.trim_end_matches('/') || cfg.hub.ends_with(":8095") {
        return Err("that is the LIVE hub's address; the sweep uses the made-up workshop".into());
    }
    let tokens = cfg.hub_config.join("tokens.json");
    if !tokens.is_file() {
        return Err(format!("no workshop token store at {}", tokens.display()));
    }
    let app_dir = cfg.out.join("app");
    std::fs::create_dir_all(&app_dir).map_err(|e| e.to_string())?;
    let link = hub_link(cfg);
    point_link(&link, Some(&cfg.hub_config)).map_err(|e| e.to_string())?;
    let tokens = link.join("tokens.json");
    // The workshop's own token: `ensure_token` finds it known to the hub's store and mints nothing.
    std::fs::write(app_dir.join("token"), cfg.token.trim()).map_err(|e| e.to_string())?;
    let mut s = AppState::with_base_unscratched(cfg.hub.trim_end_matches('/').to_string()).with_relay_timing(SWEEP_RELAY_TIMING);
    s.paths = Some((tokens, app_dir.clone()));
    s.chat_dir = Some(app_dir.clone());
    s.shapes_dir = Some(app_dir.clone());
    // The workbench's "Save a file" writes here (his Downloads folder in the app). It must exist, as Downloads does on a Mac.
    let downloads = cfg.out.join("downloads");
    std::fs::create_dir_all(&downloads).map_err(|e| format!("cannot make {}: {e}", downloads.display()))?;
    s.cad_dir = Some(downloads);
    s.alerts = crate::alerts::Store::at(Some(app_dir.clone()));
    s.notify_prefs = crate::notify::PrefsStore::at(Some(app_dir));
    Ok(s)
}

/// A channel not fetched for this long is refused (its camera then stops).
const CHANNEL_IDLE: std::time::Duration = std::time::Duration::from_secs(10);

#[derive(Default)]
struct Queue {
    next: u64,
    waiting: Vec<serde_json::Value>,
    fetched: Option<std::time::Instant>,
}

type Channels = std::sync::Arc<std::sync::Mutex<std::collections::HashMap<u32, Queue>>>;

/// What a connection thread needs. The `tauri::App` itself is not `Sync`, so `serve` keeps it on its own thread.
pub struct Bridge {
    window: WebviewWindow<MockRuntime>,
    out: PathBuf,
    channels: Channels,
    hub_config: PathBuf,
    link: PathBuf,
    delays: std::sync::Mutex<std::collections::HashMap<String, u64>>,
    /// Stubbed openers whose app is "not on this computer" (`/__sweep/absent`).
    absent: std::sync::Mutex<std::collections::HashSet<String>>,
    /// What the next `chat_pick_files` answers with (`/__sweep/pick`).
    pick: std::sync::Mutex<Vec<PathBuf>>,
}

impl Bridge {
    /// The app (keep it alive for as long as the bridge is used) and the bridge into it.
    pub fn new(cfg: &Config) -> Result<(tauri::App<MockRuntime>, Bridge), String> {
        let state = state_for(cfg)?;
        let app = crate::sweep_bridge_app(state).map_err(|e| e.to_string())?;
        let window = tauri::WebviewWindowBuilder::new(&app, "main", Default::default()).build().map_err(|e| e.to_string())?;
        Ok((app, Bridge { window, out: cfg.out.clone(), channels: Default::default(), hub_config: cfg.hub_config.clone(), link: hub_link(cfg), delays: Default::default(), absent: Default::default(), pick: Default::default() }))
    }

    /// One command, as the window would call it. `Ok(json)` / `Err(json)` are the command's own answer.
    pub fn invoke(&self, cmd: &str, args: serde_json::Value) -> Result<serde_json::Value, serde_json::Value> {
        let held = self.delays.lock().unwrap().get(cmd).copied().unwrap_or(0);
        if held > 0 {
            std::thread::sleep(std::time::Duration::from_millis(held));
        }
        if let Some(answer) = self.stub(cmd, &args) {
            return answer;
        }
        if cmd == "camera_live_open" {
            return self.camera_live_open(&args);
        }
        if cmd == "pair_with_code" {
            return self.pair_with_code(&args);
        }
        let req = InvokeRequest {
            cmd: cmd.to_string(),
            callback: CallbackFn(0),
            error: CallbackFn(1),
            url: "tauri://localhost".parse().expect("static url"),
            body: InvokeBody::Json(args),
            headers: Default::default(),
            invoke_key: INVOKE_KEY.to_string(),
        };
        match get_ipc_response(&self.window, req) {
            Ok(InvokeResponseBody::Json(s)) => Ok(serde_json::from_str(&s).unwrap_or(serde_json::Value::String(s))),
            Ok(InvokeResponseBody::Raw(b)) => Ok(serde_json::json!({ "__raw_bytes": b.len() })),
            Err(e) => Err(e),
        }
    }

    fn camera_live_open(&self, args: &serde_json::Value) -> Result<serde_json::Value, serde_json::Value> {
        use tauri::Manager;
        let bad = |m: &str| serde_json::Value::String(m.to_string());
        let id: u32 = args["onEvent"]
            .as_str()
            .and_then(|s| s.strip_prefix("__CHANNEL__:"))
            .and_then(|n| n.parse().ok())
            .ok_or_else(|| bad("camera_live_open needs onEvent, a channel"))?;
        let camera_id = args["cameraId"].as_str().ok_or_else(|| bad("camera_live_open needs cameraId"))?.to_string();
        let note = args["note"].as_str().map(str::to_string);
        self.channels.lock().unwrap().insert(id, Queue { fetched: Some(std::time::Instant::now()), ..Default::default() });
        let channels = self.channels.clone();
        let on_event = tauri::ipc::Channel::<crate::live_camera::LiveEvent>::new(move |body| {
            let mut all = channels.lock().unwrap();
            let q = all.entry(id).or_default();
            if q.fetched.map(|t| t.elapsed() > CHANNEL_IDLE).unwrap_or(true) {
                all.remove(&id);
                return Err(tauri::Error::FailedToReceiveMessage);
            }
            let message = match body {
                InvokeResponseBody::Json(s) => serde_json::from_str(&s).unwrap_or(serde_json::Value::String(s)),
                InvokeResponseBody::Raw(b) => serde_json::json!({ "__raw_bytes": b.len() }),
            };
            q.waiting.push(serde_json::json!({ "index": q.next, "message": message }));
            q.next += 1;
            Ok(())
        });
        crate::sweep_bridge_camera_live_open(self.window.app_handle().clone(), camera_id, note, on_event)
            .map(|n| serde_json::json!(n))
            .map_err(serde_json::Value::String)
    }

    /// The real `pair_with_code_in`, with the workshop's loopback relay and this bridge's app folder (see the module note).
    fn pair_with_code(&self, args: &serde_json::Value) -> Result<serde_json::Value, serde_json::Value> {
        use tauri::Manager;
        let bad = |m: String| serde_json::Value::String(m);
        let code = args["code"].as_str().ok_or_else(|| bad("pair_with_code needs code".into()))?.to_string();
        let workshop = self.hub_config.parent().and_then(Path::parent).ok_or_else(|| bad("no workshop folder".into()))?;
        let addr = std::fs::read_to_string(workshop.join("relay_address")).map_err(|e| bad(format!("the workshop has no relay: {e}")))?;
        let relay = format!("http://{}", addr.trim());
        if !is_loopback_url(&relay) {
            return Err(bad(format!("the sweep bridge only pairs through a relay on loopback, not {relay}")));
        }
        let state = self.window.state::<AppState>();
        let app_dir = self.out.join("app");
        tauri::async_runtime::block_on(crate::pair_with_code_in(&state, &code, &relay, &app_dir, Default::default()))
            .map(|c| serde_json::to_value(c).unwrap_or_default())
            .map_err(serde_json::Value::String)
    }

    /// `/__sweep/connection`: see the module note.
    fn set_connection(&self, body: &serde_json::Value) -> Result<serde_json::Value, String> {
        let mode = body["mode"].as_str().unwrap_or("");
        match mode {
            "here" => point_link(&self.link, Some(&self.hub_config)),
            "none" => point_link(&self.link, None),
            "broken" => {
                let dir = self.out.join("broken-hub-config");
                std::fs::create_dir_all(&dir).map_err(|e| e.to_string())?;
                std::fs::write(dir.join("tokens.json"), "this is not the hub's token file").map_err(|e| e.to_string())?;
                point_link(&self.link, Some(&dir))
            }
            other => return Err(format!("unknown mode {other:?}")),
        }
        .map_err(|e| e.to_string())?;
        if body["forget"].as_bool() == Some(true) {
            let _ = std::fs::remove_file(self.out.join("app").join("relay_pairing.json"));
        }
        Ok(serde_json::json!({ "mode": mode }))
    }

    /// `/__sweep/delay`: see the module note.
    fn set_delay(&self, body: &serde_json::Value) -> Result<serde_json::Value, String> {
        let cmd = body["cmd"].as_str().ok_or("give cmd")?.to_string();
        let ms = body["ms"].as_u64().unwrap_or(0);
        let mut d = self.delays.lock().unwrap();
        if ms == 0 {
            d.remove(&cmd);
        } else {
            d.insert(cmd.clone(), ms);
        }
        Ok(serde_json::json!({ "cmd": cmd, "ms": ms }))
    }

    /// `/__sweep/absent {"cmd": "open_owlka", "on": bool}`: the app that stubbed opener would open is not on this computer.
    fn set_absent(&self, body: &serde_json::Value) -> Result<serde_json::Value, String> {
        let cmd = body["cmd"].as_str().ok_or("give cmd")?.to_string();
        if cmd != "open_owlka" {
            return Err(format!("{cmd} cannot be made absent"));
        }
        let on = body["on"].as_bool().unwrap_or(true);
        let mut a = self.absent.lock().unwrap();
        if on {
            a.insert(cmd.clone());
        } else {
            a.remove(&cmd);
        }
        Ok(serde_json::json!({ "cmd": cmd, "absent": on }))
    }

    /// `/__sweep/pick {"paths": [..]}`: the files the next Open panel answers with.
    fn set_pick(&self, body: &serde_json::Value) -> Result<serde_json::Value, String> {
        let paths: Vec<PathBuf> = body["paths"].as_array().ok_or("give paths")?.iter().filter_map(|p| p.as_str()).map(PathBuf::from).collect();
        let n = paths.len();
        *self.pick.lock().unwrap() = paths;
        Ok(serde_json::json!({ "paths": n }))
    }

    /// `/__sweep/outside`: the shell's own handlers for a link or a drop.
    fn outside(&self, body: &serde_json::Value) -> Result<serde_json::Value, String> {
        use tauri::Manager;
        let app = self.window.app_handle();
        if let Some(url) = body["link"].as_str() {
            crate::desktop_shell::on_link(app, url);
        } else if let Some(paths) = body["drop"].as_array() {
            let paths = paths.iter().filter_map(|p| p.as_str()).map(PathBuf::from).collect();
            crate::desktop_shell::on_drop(app, paths);
        } else {
            return Err("give link or drop".into());
        }
        Ok(serde_json::json!({ "ok": true }))
    }

    /// Everything the channel received since the last fetch, oldest first.
    fn fetch_channel(&self, id: u32) -> serde_json::Value {
        let mut all = self.channels.lock().unwrap();
        match all.get_mut(&id) {
            Some(q) => {
                q.fetched = Some(std::time::Instant::now());
                serde_json::Value::Array(std::mem::take(&mut q.waiting))
            }
            None => serde_json::json!({ "closed": true }),
        }
    }

    fn stub(&self, cmd: &str, args: &serde_json::Value) -> Option<Result<serde_json::Value, serde_json::Value>> {
        let (_, why) = STUBBED.iter().find(|(c, _)| *c == cmd)?;
        Some(match cmd {
            // Owlka not installed on this Mac (`/__sweep/absent`): the real command's own refusal, recorded all the same.
            "open_owlka" if self.absent.lock().unwrap().contains(cmd) => {
                let line = serde_json::json!({ "cmd": cmd, "args": args, "absent": true, "ts": chrono::Utc::now().to_rfc3339() });
                let _ = append(&self.out.join("bridge_opened.jsonl"), &line.to_string());
                Err(serde_json::Value::String(crate::OWLKA_NOT_HERE.to_string()))
            }
            "chat_pick_files" => {
                let paths = std::mem::take(&mut *self.pick.lock().unwrap());
                serde_json::to_value(crate::chat::stage_paths(&paths)).map_err(|e| serde_json::Value::String(e.to_string()))
            }
            "chat_file_save" => {
                let line = serde_json::json!({ "cmd": cmd, "args": args, "ts": chrono::Utc::now().to_rfc3339() });
                let _ = append(&self.out.join("bridge_opened.jsonl"), &line.to_string());
                Ok(serde_json::Value::Null)
            }
            "open_in_browser" | "ask_open_link" | "settings_open_link" | "open_owlka" | "chat_file_open" | "chat_file_reveal" | "chat_file_share" => {
                let line = serde_json::json!({ "cmd": cmd, "args": args, "ts": chrono::Utc::now().to_rfc3339() });
                let _ = append(&self.out.join("bridge_opened.jsonl"), &line.to_string());
                Ok(serde_json::Value::Null)
            }
            _ => Err(serde_json::Value::String(format!("Not available in the UX sweep: {cmd} {why}."))),
        })
    }
}

fn append(p: &Path, line: &str) -> std::io::Result<()> {
    let mut f = std::fs::OpenOptions::new().create(true).append(true).open(p)?;
    writeln!(f, "{line}")
}

/// Serve until killed. One thread per connection; every answer closes its connection.
pub fn serve(cfg: Config) -> Result<(), String> {
    let host = cfg.listen.split(':').next().unwrap_or("");
    if host != "127.0.0.1" && host != "localhost" {
        return Err(format!("the sweep bridge listens on loopback only, not {}", cfg.listen));
    }
    let (_app, bridge) = Bridge::new(&cfg)?;
    let bridge = std::sync::Arc::new(bridge);
    let listener = TcpListener::bind(&cfg.listen).map_err(|e| format!("{}: {e}", cfg.listen))?;
    println!("SWEEP BRIDGE READY http://{} hub={}", listener.local_addr().map_err(|e| e.to_string())?, cfg.hub);
    let statics = std::sync::Arc::new(cfg.static_dir.clone());
    for conn in listener.incoming() {
        let Ok(conn) = conn else { continue };
        let (bridge, statics) = (bridge.clone(), statics.clone());
        std::thread::spawn(move || {
            let _ = handle(conn, &bridge, statics.as_ref().as_deref());
        });
    }
    Ok(())
}

fn handle(mut conn: TcpStream, bridge: &Bridge, statics: Option<&Path>) -> std::io::Result<()> {
    let mut reader = BufReader::new(conn.try_clone()?);
    let mut first = String::new();
    reader.read_line(&mut first)?;
    let mut parts = first.split_whitespace();
    let (method, target) = (parts.next().unwrap_or("").to_string(), parts.next().unwrap_or("/").to_string());
    let mut len = 0usize;
    loop {
        let mut h = String::new();
        if reader.read_line(&mut h)? == 0 || h == "\r\n" || h == "\n" {
            break;
        }
        if let Some((k, v)) = h.split_once(':') {
            if k.eq_ignore_ascii_case("content-length") {
                len = v.trim().parse().unwrap_or(0);
            }
        }
    }
    let mut body = vec![0u8; len];
    reader.read_exact(&mut body)?;
    let path = target.split('?').next().unwrap_or("/");

    let (status, ctype, bytes): (u16, &str, Vec<u8>) = if method == "POST" && path.starts_with("/invoke/") {
        let cmd = &path["/invoke/".len()..];
        let args: serde_json::Value = if body.is_empty() { serde_json::json!({}) } else { serde_json::from_slice(&body).unwrap_or(serde_json::json!({})) };
        let answer = match bridge.invoke(cmd, args) {
            Ok(v) => serde_json::json!({ "ok": true, "value": v }),
            Err(e) => serde_json::json!({ "ok": false, "error": e }),
        };
        (200, "application/json", answer.to_string().into_bytes())
    } else if let Some(id) = path.strip_prefix("/channel/").and_then(|n| n.parse::<u32>().ok()) {
        (200, "application/json", bridge.fetch_channel(id).to_string().into_bytes())
    } else if method == "POST" && matches!(path, "/__sweep/connection" | "/__sweep/outside" | "/__sweep/delay" | "/__sweep/absent" | "/__sweep/pick") {
        let args: serde_json::Value = serde_json::from_slice(&body).unwrap_or(serde_json::json!({}));
        let r = match path {
            "/__sweep/connection" => bridge.set_connection(&args),
            "/__sweep/delay" => bridge.set_delay(&args),
            "/__sweep/absent" => bridge.set_absent(&args),
            "/__sweep/pick" => bridge.set_pick(&args),
            _ => bridge.outside(&args),
        };
        let answer = match r {
            Ok(v) => serde_json::json!({ "ok": true, "value": v }),
            Err(e) => serde_json::json!({ "ok": false, "error": e }),
        };
        (200, "application/json", answer.to_string().into_bytes())
    } else if path == "/stubs" {
        let list: Vec<_> = STUBBED.iter().map(|(c, w)| serde_json::json!({ "command": c, "why": w })).collect();
        (200, "application/json", serde_json::Value::Array(list).to_string().into_bytes())
    } else if path == "/health" {
        (200, "text/plain", b"ok".to_vec())
    } else if let Some(root) = statics.filter(|_| method == "GET") {
        static_file(root, path)
    } else {
        (404, "text/plain", b"not found".to_vec())
    };
    let head = format!(
        "HTTP/1.1 {status} {}\r\nContent-Type: {ctype}\r\nContent-Length: {}\r\nCache-Control: no-store\r\nConnection: close\r\n\r\n",
        if status == 200 { "OK" } else { "Not Found" },
        bytes.len()
    );
    conn.write_all(head.as_bytes())?;
    conn.write_all(&bytes)?;
    conn.flush()
}

fn static_file(root: &Path, path: &str) -> (u16, &'static str, Vec<u8>) {
    let rel = path.trim_start_matches('/');
    let rel = if rel.is_empty() { "sweep.html" } else { rel };
    if rel.split('/').any(|c| c == "..") {
        return (404, "text/plain", b"not found".to_vec());
    }
    let ctype = match rel.rsplit('.').next().unwrap_or("") {
        "html" => "text/html; charset=utf-8",
        "js" | "mjs" => "text/javascript",
        "css" => "text/css",
        "svg" => "image/svg+xml",
        "png" => "image/png",
        "jpg" | "jpeg" => "image/jpeg",
        "woff2" => "font/woff2",
        "woff" => "font/woff",
        "ttf" => "font/ttf",
        "json" => "application/json",
        "wasm" => "application/wasm",
        _ => "application/octet-stream",
    };
    match std::fs::read(root.join(rel)) {
        Ok(b) => (200, ctype, b),
        Err(_) => (404, "text/plain", b"not found".to_vec()),
    }
}
