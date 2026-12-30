//! IS A PRINT ACTUALLY RUNNING? (the SV08 restart cards.)
//!
//! `owlka_decider4::Effect::PhysicalStop` is one of the seven members of the
//! fixed catastrophe list, and its whole concern is "this stops your printer
//! mid-print, which ruins the print". decider4 decides it from the command TEXT
//! alone: an HTTP client carrying `FIRMWARE_RESTART`, `M112`, `CANCEL_PRINT`
//! and the like. It never asks whether a print is running.
//!
//! The SV08 had already shut itself down at 01:04 (a dead hotend fan). The reviewer approved twice
//! ("the printer is already stopped, so restarting loses nothing"), and because a fixed-list member
//! ignores an Approve, both steps were refused back to the agent, carded through `owlka-ask-owner`,
//! and reached the user minutes late as the "AI check failed" card. The same command produced four
//! more cards. That is the over-carding the card bar §0 forbids: the claimed harm was checkable and
//! false.
//!
//! So before the member counts, ask the printer. A read-only Moonraker query
//! (`GET /printer/objects/query?webhooks&print_stats`) answers it:
//!
//! * Klipper `shutdown` / `error`: nothing can be printing. Moot.
//! * `ready` and `print_stats.state` is `standby` / `complete` / `cancelled` /
//!   `error`: no print to stop. Moot.
//! * `printing`, `paused`, anything else, no answer, a non-200, unparseable
//!   JSON: NOT moot. The member stands, exactly as before.
//!
//! WHAT "MOOT" CHANGES: only that a reviewer Approve may now win, as it already
//! does for every other floored action that is not one of the seven. The
//! reviewer still runs and still sees the action; an Escalate is still an
//! escalation. Nothing here auto-approves anything.
//!
//! SCOPE, to keep a gate from making network calls it has no business making:
//! the probe runs only when decider4 already named `PhysicalStop`, only for a
//! literal private, loopback or link-local IPv4 address (a printer on the LAN;
//! no DNS, so no resolver stall on the blocking gate path), only when every URL
//! in the command points at that one host, and with a short connect + read
//! budget. It is a GET; it changes nothing on the printer.
//!
//! THREAT MODEL: accidents. The printer could start a print between this check and the command; nobody
//! starts a print in that second by accident, and an agent that wanted to stop a print would be
//! refused by the printer-safety hook on the user's Mac in any case.
//!
//! THE PROBE NEVER REACHED THE PRINTER (steps 5fb5d4a5 + c4c3d9d1). The gate hook runs inside an Owlka
//! session, so macOS treats Owlka.app as the responsible app, and Owlka.app declares no Local Network
//! use. macOS's Local Network privacy then refuses a third-party binary's LAN connect with
//! `EHOSTUNREACH` ("No route to host") — measured from an Owlka session the same morning: Homebrew
//! `python3` got errno 65 to the SV08 on every try while `/usr/bin/curl` from the same shell
//! succeeded. Apple's own binaries are exempt. The raw `TcpStream` probe below was therefore always
//! "no answer", the member always stood, and a reviewer-approved restart of a SHUT-DOWN printer was
//! denied to the agent and carded to the user twice. So the probe now asks through `/usr/bin/curl`
//! (the route the private tooling printer-safety hook already uses), and keeps the socket only where that
//! binary does not exist.
//!
//! A SHELL VARIABLE FOR THE ADDRESS (same morning, step 5fb5d4a5): agents write
//! `ip=192.168.50.24; curl "http://$ip:7125/..."`. A `$name` / `${name}` host
//! is resolved when the command assigns that name exactly one literal value;
//! anything else (two assignments, a non-literal value) stays unprobed.

use std::collections::HashMap;
use std::io::{Read, Write};
use std::net::{Ipv4Addr, SocketAddr, SocketAddrV4, TcpStream};
use std::path::Path;
use std::process::{Command, Stdio};
use std::time::Duration;

use once_cell::sync::Lazy;
use regex::Regex;
use serde_json::Value;

/// Connect budget for the printer probe. A LAN printer answers in milliseconds.
pub(crate) const PROBE_CONNECT_TIMEOUT: Duration = Duration::from_millis(1500);
/// Read budget for the printer probe.
pub(crate) const PROBE_READ_TIMEOUT: Duration = Duration::from_millis(2500);

static URL_HOST: Lazy<Regex> =
    Lazy::new(|| Regex::new(r"(?i)\bhttps?://([^/\s'\x22:?#]+)(?::(\d{1,5}))?").unwrap());

/// `name=value` shell assignments at the start of a word (`ip=1.2.3.4`,
/// `ip="1.2.3.4"`, `export ip=1.2.3.4`). Values are taken literally.
static ASSIGNMENT: Lazy<Regex> = Lazy::new(|| {
    Regex::new(r#"(?:^|[\s;&|(])([A-Za-z_][A-Za-z0-9_]*)=["']?([^\s;&|"')]*)["']?"#).unwrap()
});

/// A URL host written as a shell variable: `$ip` or `${ip}`.
static VAR_HOST: Lazy<Regex> =
    Lazy::new(|| Regex::new(r"^\$(?:\{([A-Za-z_][A-Za-z0-9_]*)\}|([A-Za-z_][A-Za-z0-9_]*))$").unwrap());

/// The printer-status probe binary. Apple-signed, so exempt from macOS Local
/// Network privacy (see the module doc).
pub(crate) const PROBE_CURL: &str = "/usr/bin/curl";

/// PURE: every variable the command assigns exactly ONE distinct value to.
fn single_valued_assignments(command: &str) -> HashMap<String, String> {
    let mut seen: HashMap<String, Option<String>> = HashMap::new();
    for cap in ASSIGNMENT.captures_iter(command) {
        let name = cap[1].to_string();
        let value = cap[2].to_string();
        seen.entry(name)
            .and_modify(|v| {
                if v.as_deref() != Some(value.as_str()) {
                    *v = None;
                }
            })
            .or_insert(Some(value));
    }
    seen.into_iter().filter_map(|(k, v)| v.map(|v| (k, v))).collect()
}

/// What the printer said about whether a print is running.
#[derive(Debug, Clone, PartialEq, Eq)]
pub(crate) enum PrinterState {
    /// No print can be interrupted. Carries the state words, for the reviewer.
    NotPrinting(String),
    /// A print is running or paused, or the answer was anything else.
    PrintingOrUnknown,
}

/// PURE: the one printer a command talks to, when it is a literal LAN IPv4
/// address. `None` for no URL, a hostname, a public address, or URLs to more
/// than one host.
pub(crate) fn lan_printer_target(command: &str) -> Option<SocketAddrV4> {
    let mut target: Option<SocketAddrV4> = None;
    let vars = single_valued_assignments(command);
    for cap in URL_HOST.captures_iter(command) {
        let host = cap.get(1)?.as_str();
        let host = match VAR_HOST.captures(host) {
            Some(v) => {
                let name = v.get(1).or_else(|| v.get(2))?.as_str();
                vars.get(name)?.as_str()
            }
            None => host,
        };
        let ip: Ipv4Addr = host.parse().ok()?;
        if !(ip.is_private() || ip.is_loopback() || ip.is_link_local()) {
            return None;
        }
        let port: u16 = match cap.get(2) {
            Some(p) => p.as_str().parse().ok()?,
            None => 80,
        };
        let addr = SocketAddrV4::new(ip, port);
        match target {
            None => target = Some(addr),
            Some(t) if t == addr => {}
            Some(_) => return None,
        }
    }
    target
}

/// PURE: read a Moonraker `objects/query?webhooks&print_stats` body.
pub(crate) fn state_from_query(body: &Value) -> PrinterState {
    let status = &body["result"]["status"];
    let klippy = status["webhooks"]["state"].as_str().unwrap_or("");
    if matches!(klippy, "shutdown" | "error") {
        return PrinterState::NotPrinting(format!(
            "the printer's controller is in its {klippy} state"
        ));
    }
    if klippy != "ready" {
        return PrinterState::PrintingOrUnknown;
    }
    match status["print_stats"]["state"].as_str().unwrap_or("") {
        s @ ("standby" | "complete" | "cancelled" | "error") => {
            PrinterState::NotPrinting(format!("the printer is ready and its print state is {s}"))
        }
        _ => PrinterState::PrintingOrUnknown,
    }
}

/// I/O: ask the printer. Any failure is `PrintingOrUnknown`.
pub(crate) fn probe_printer(addr: SocketAddrV4) -> PrinterState {
    let path = "/printer/objects/query?webhooks&print_stats";
    let answer = match MOONRAKER_ANSWER.with(|o| o.borrow().clone()) {
        Some(stub) => stub(addr),
        None => http_get_json(addr, path),
    };
    let Some(body) = answer else {
        return PrinterState::PrintingOrUnknown;
    };
    state_from_query(&body)
}

// ── THE PRINTER'S ANSWER, INJECTABLE FOR TESTS ─────────────────
//
// WHY. `full_auto_policy::a_printer_hard_stop_never_auto_runs_however_its_payload_is_quoted`
// addresses `192.168.50.23` — an SV08 Max — and the CI runner is the Mac on the same
// LAN. So the gate's probe really asked that printer, and the test's verdict depended on whether he
// was printing: it passed and failed on the same commit, because the SV08 had gone idle and an idle
// printer correctly makes the stop moot. A test that reads a live machine is not deterministic, and
// it should never have been touching the LAN at all.
//
// WHAT. A per-THREAD override of the printer's Moonraker answer. While one is
// installed, `probe_printer` hands the address to the stub and never opens a
// socket or runs curl; the stub's body then goes through the SAME
// `state_from_query` as a real answer, so the parsing under test is production.
// `None` from the stub is "no answer" (unreachable / non-200 / bad JSON).
//
// WHY THREAD-LOCAL, NOT AN ENVIRONMENT VARIABLE. An env var could be set on a
// customer's machine and would make the gate believe a printer is idle; a
// thread-local can only be set by code compiled into the same process. It is
// also per test thread, so parallel tests cannot see each other's printer. The
// gate's `pre_judge` runs on the calling thread, which is what makes this reach
// it: nothing between `decide` and `probe_printer` hops threads.
//
// PRODUCTION NEVER CALLS IT. Nothing outside tests names
// `with_moonraker_answer`; with no override installed the probe is exactly what
// it was.

type MoonrakerStub = std::rc::Rc<dyn Fn(SocketAddrV4) -> Option<Value>>;

thread_local! {
    static MOONRAKER_ANSWER: std::cell::RefCell<Option<MoonrakerStub>> =
        const { std::cell::RefCell::new(None) };
}

/// TEST SEAM: run `f` with the printer probe answered by `answer` instead of the
/// network, on this thread only. `answer` receives the address the gate would
/// have asked and returns the Moonraker `objects/query?webhooks&print_stats`
/// body, or `None` for "no answer". The previous override (if any) is restored
/// when `f` returns or panics. See the block comment above for why this exists.
#[doc(hidden)]
pub fn with_moonraker_answer<R>(
    answer: impl Fn(SocketAddrV4) -> Option<Value> + 'static,
    f: impl FnOnce() -> R,
) -> R {
    struct Restore(Option<MoonrakerStub>);
    impl Drop for Restore {
        fn drop(&mut self) {
            let prev = self.0.take();
            MOONRAKER_ANSWER.with(|o| *o.borrow_mut() = prev);
        }
    }
    let prev = MOONRAKER_ANSWER.with(|o| o.borrow_mut().replace(std::rc::Rc::new(answer)));
    let _restore = Restore(prev);
    f()
}

fn http_get_json(addr: SocketAddrV4, path: &str) -> Option<Value> {
    if Path::new(PROBE_CURL).exists() {
        curl_get_json(addr, path)
    } else {
        socket_get_json(addr, path)
    }
}

/// PURE: the exact curl invocation for the probe. A GET only (no `-X`, no
/// `-d`), no config file (`-q`), no proxy, bounded by the same budgets.
pub(crate) fn probe_command(addr: SocketAddrV4, path: &str) -> Command {
    let mut c = owlka_spawn::cmd(PROBE_CURL);
    c.arg("-q")
        .arg("-s")
        .arg("--noproxy")
        .arg("*")
        .arg("--connect-timeout")
        .arg(format!("{:.1}", PROBE_CONNECT_TIMEOUT.as_secs_f64()))
        .arg("--max-time")
        .arg(format!("{:.1}", (PROBE_CONNECT_TIMEOUT + PROBE_READ_TIMEOUT).as_secs_f64()))
        .arg("--max-filesize")
        .arg("262144")
        .arg("-w")
        .arg("\n%{http_code}")
        .arg(format!("http://{addr}{path}"))
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::null());
    c
}

/// PURE: split curl's output (body, then a final line carrying the status).
pub(crate) fn parse_curl_output(out: &str) -> Option<Value> {
    let (body, code) = out.trim_end().rsplit_once('\n')?;
    if code.trim() != "200" {
        return None;
    }
    serde_json::from_str(body.trim()).ok()
}

fn curl_get_json(addr: SocketAddrV4, path: &str) -> Option<Value> {
    let out = probe_command(addr, path).output().ok()?;
    if !out.status.success() {
        return None;
    }
    parse_curl_output(&String::from_utf8_lossy(&out.stdout))
}

fn socket_get_json(addr: SocketAddrV4, path: &str) -> Option<Value> {
    let mut stream =
        TcpStream::connect_timeout(&SocketAddr::V4(addr), PROBE_CONNECT_TIMEOUT).ok()?;
    stream.set_read_timeout(Some(PROBE_READ_TIMEOUT)).ok()?;
    stream.set_write_timeout(Some(PROBE_READ_TIMEOUT)).ok()?;
    let req = format!(
        "GET {path} HTTP/1.0\r\nHost: {}\r\nAccept: application/json\r\nConnection: close\r\n\r\n",
        addr.ip()
    );
    stream.write_all(req.as_bytes()).ok()?;
    let mut buf = Vec::new();
    // Cap what we will read: a status answer is a few hundred bytes.
    stream.take(256 * 1024).read_to_end(&mut buf).ok()?;
    let text = String::from_utf8_lossy(&buf);
    let (head, body) = text.split_once("\r\n\r\n")?;
    let status: u16 = head
        .lines()
        .next()?
        .split_whitespace()
        .nth(1)?
        .parse()
        .ok()?;
    if status != 200 {
        return None;
    }
    serde_json::from_str(body.trim()).ok()
}

/// Is a `PhysicalStop` finding on this command moot because the printer it
/// targets is not printing? `Some(reason)` only on a positive answer.
pub(crate) fn physical_stop_is_moot(command: &str) -> Option<String> {
    let addr = lan_printer_target(command)?;
    match probe_printer(addr) {
        PrinterState::NotPrinting(why) => Some(format!(
            "Checked just now (read-only): {why}, so no print is running on the printer at {} \
             and this cannot interrupt one.",
            addr.ip()
        )),
        PrinterState::PrintingOrUnknown => None,
    }
}

